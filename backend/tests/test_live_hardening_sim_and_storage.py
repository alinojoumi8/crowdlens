"""Focused regression tests for Slice B live-test hardening:
1. OASIS subprocess provider adapter & error visibility
2. Stop / lifecycle / state.json sync & fast runner tracking
3. Explicit runtime_mode="realistic" vs report_depth="fast" & fast_sim_runner resilience
4. Step 5 stateless persona interview fallback, env-status, history & DB cleanup
5. Ensemble forwarding/shutdown/status & Economic twin config/coordinator safety
6. SQLite & Neo4j storage parity + embedding benchmark under SQLite
"""

from __future__ import annotations

import ast
import asyncio
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import threading
from types import SimpleNamespace

from flask import Flask
import pytest

from app.api.simulation import simulation_bp
from app.config import Config
from app.models.project import ProjectManager
from app.models.task import TaskManager, TaskStatus
from app.services.economy import EconomyRuntime, EconomyTickCoordinator
from app.services.embedding_benchmark import benchmark_provider, run_embedding_benchmark
from app.services.ensemble_runner import EnsembleRunner
from app.services.fast_sim_runner import FastTwitterSimRunner, run_fast_twitter_simulation
from app.services.graph_memory_updater import GraphMemoryManager
from app.services.simulation_manager import SimulationManager, SimulationStatus
from app.services.simulation_runner import RunnerStatus, SimulationRunner, SimulationRunState
from app.services.workflow_execution import WorkflowHalt, WorkflowLedger, execution_scope
from app.storage.embedding_service import EmbeddingProviderInfo, EmbeddingService
from app.storage.neo4j_storage import Neo4jStorage
from app.storage.sqlite_graph_storage import SqliteGraphStorage

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from llm_provider_adapter import (  # noqa: E402
    AnthropicMessagesModel,
    CountedOpenAIModel,
    DEFAULT_OPENAI_BASE_URL,
    _normalise_base_url,
    _openai_chat_completions_url,
    resolve_oasis_llm_config,
)


class _FakeHTTPResponse:
    def __init__(self, payload, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


# =====================================================================
# 1. OASIS Subprocess Adapter & Error Visibility
# =====================================================================


def test_counted_openai_model_defaults_blank_base_url_and_handles_non_v1_endpoints(monkeypatch):
    posted_urls = []
    posted_bodies = []

    def fake_post(url, headers, json, timeout):
        posted_urls.append(url)
        posted_bodies.append(json)
        return _FakeHTTPResponse(
            {
                "id": "chatcmpl_1",
                "object": "chat.completion",
                "created": 123,
                "model": json["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            }
        )

    monkeypatch.setattr("llm_provider_adapter.requests.post", fake_post)

    # Blank base URL (standard OpenAI) must NOT raise Anthropic base URL ValueError
    openai_model = CountedOpenAIModel(model_type="gpt-4o-mini", api_key="sk-test", url="")
    assert openai_model._url == DEFAULT_OPENAI_BASE_URL
    openai_model.run([{"role": "user", "content": "hi"}])
    assert posted_urls[-1] == "https://api.openai.com/v1/chat/completions"

    # Gemini OpenAI-compatible endpoint (/v1beta/openai) must append /chat/completions, not /v1/chat/completions
    gemini_model = CountedOpenAIModel(
        model_type="gemini-2.5-flash",
        api_key="gm-key",
        url="https://generativelanguage.googleapis.com/v1beta/openai",
    )
    gemini_model.run([{"role": "user", "content": "hi"}])
    assert posted_urls[-1] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

    # Zhipu /v4 endpoint must append /chat/completions, not /v1/chat/completions
    zhipu_model = CountedOpenAIModel(
        model_type="glm-4-plus",
        api_key="zp-key",
        url="https://open.bigmodel.cn/api/paas/v4",
    )
    zhipu_model.run([{"role": "user", "content": "hi"}])
    assert posted_urls[-1] == "https://open.bigmodel.cn/api/paas/v4/chat/completions"

    # Bare host without path still appends /v1/chat/completions
    assert _openai_chat_completions_url("http://localhost:11434") == "http://localhost:11434/v1/chat/completions"


def test_anthropic_v1_suffixed_base_urls_do_not_duplicate_v1(monkeypatch):
    posted_urls = []

    def fake_post(url, headers, json, timeout):
        posted_urls.append(url)
        return _FakeHTTPResponse(
            {
                "id": "msg_1",
                "model": json["model"],
                "usage": {"input_tokens": 4, "output_tokens": 2},
                "content": [{"type": "text", "text": "hello"}],
            }
        )

    monkeypatch.setattr("llm_provider_adapter.requests.post", fake_post)

    assert _normalise_base_url("https://api.anthropic.com/v1") == "https://api.anthropic.com"
    assert _normalise_base_url("https://api.anthropic.com/v1/messages") == "https://api.anthropic.com"
    assert _normalise_base_url("https://api.minimax.io/anthropic/v1") == "https://api.minimax.io/anthropic"

    for raw_url, expected in (
        ("https://api.anthropic.com/v1", "https://api.anthropic.com/v1/messages"),
        ("https://api.anthropic.com/v1/messages", "https://api.anthropic.com/v1/messages"),
        ("https://api.minimax.io/anthropic/v1", "https://api.minimax.io/anthropic/v1/messages"),
        ("https://proxy.example.com/v1", "https://proxy.example.com/v1/messages"),
    ):
        model = AnthropicMessagesModel(model_type="claude-sonnet-4-5", api_key="ant-key", url=raw_url)
        model.run([{"role": "user", "content": "test"}])
        assert posted_urls[-1] == expected


def test_counted_openai_model_gpt5_o_series_max_completion_tokens_and_ollama_num_ctx(monkeypatch):
    monkeypatch.setenv("OLLAMA_NUM_CTX", "16384")

    gpt5 = CountedOpenAIModel(
        model_type="gpt-5-mini",
        api_key="sk-test",
        url="",
        model_config_dict={"max_tokens": 1024, "temperature": 0.7},
    )
    gpt5_body = gpt5._build_request_body([{"role": "user", "content": "hi"}], None, None)
    assert "max_tokens" not in gpt5_body
    assert gpt5_body["max_completion_tokens"] == 1024
    assert "temperature" not in gpt5_body
    assert "options" not in gpt5_body

    o3 = CountedOpenAIModel(
        model_type="o3-mini",
        api_key="sk-test",
        url="https://api.openai.com/v1",
        model_config_dict={"max_tokens": 2048, "temperature": 0.5},
    )
    o3_body = o3._build_request_body([{"role": "user", "content": "hi"}], None, None)
    assert "max_tokens" not in o3_body
    assert o3_body["max_completion_tokens"] == 2048
    assert "temperature" not in o3_body

    ollama = CountedOpenAIModel(
        model_type="qwen2.5:7b",
        api_key="ollama",
        url="http://localhost:11434/v1",
        model_config_dict={"max_tokens": 512, "temperature": 0.6},
    )
    ollama_body = ollama._build_request_body([{"role": "user", "content": "hi"}], None, None)
    assert ollama_body["max_tokens"] == 512
    assert ollama_body["temperature"] == 0.6
    assert ollama_body["options"] == {"num_ctx": 16384}


def test_anthropic_convert_messages_preserves_tool_use_and_tool_result_blocks():
    model = AnthropicMessagesModel(
        model_type="claude-sonnet-4-5",
        api_key="ant-key",
        url="https://api.anthropic.com/v1",
    )
    system, converted = model._convert_messages(
        [
            {"role": "system", "content": "You are a simulated agent."},
            {"role": "user", "content": "Choose an action."},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_post_1",
                        "type": "function",
                        "function": {
                            "name": "create_post",
                            "arguments": '{"content": "Support the transit funding bill."}',
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_post_1",
                "content": '{"success": true, "post_id": 42}',
            },
            {"role": "user", "content": "What next?"},
        ]
    )

    assert system == "You are a simulated agent."
    assert len(converted) == 3
    assert converted[0] == {"role": "user", "content": "Choose an action."}
    assert converted[1] == {
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "id": "call_post_1",
                "name": "create_post",
                "input": {"content": "Support the transit funding bill."},
            }
        ],
    }
    assert converted[2] == {
        "role": "user",
        "content": [
            {
                "type": "tool_result",
                "tool_use_id": "call_post_1",
                "content": '{"success": true, "post_id": 42}',
            },
            {"type": "text", "text": "What next?"},
        ],
    }


def test_disable_oasis_logging_keeps_social_agent_errors_visible(tmp_path):
    tree = ast.parse((SCRIPTS_DIR / "run_parallel_simulation.py").read_text(encoding="utf-8"))
    fn_node = next(n for n in tree.body if getattr(n, "name", "") == "disable_oasis_logging")
    ns = {"logging": logging, "sys": sys, "Optional": __import__("typing").Optional}
    exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "run_parallel_simulation.py", "exec"), ns)

    sim_log = tmp_path / "simulation.log"
    sim_logger = logging.getLogger("test_sim_oasis_visibility")
    sim_logger.handlers.clear()
    fh = logging.FileHandler(sim_log, encoding="utf-8")
    sim_logger.addHandler(fh)

    try:
        ns["disable_oasis_logging"](sim_logger)
        agent_logger = logging.getLogger("social.agent")
        assert agent_logger.level == logging.WARNING
        assert agent_logger.handlers
        agent_logger.error("synthetic LLM failure in social.agent")
        fh.flush()
        assert "synthetic LLM failure in social.agent" in sim_log.read_text(encoding="utf-8")
    finally:
        for name in ("social.agent", "social.twitter", "social.rec", "oasis.env", "table"):
            lg = logging.getLogger(name)
            if fh in lg.handlers:
                lg.removeHandler(fh)
        fh.close()
        sim_logger.handlers.clear()


def test_reddit_boost_respects_active_workflow_authorization(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "primary-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_MODEL_NAME", "gpt-4o-mini")
    monkeypatch.setenv("LLM_BOOST_API_KEY", "boost-key")
    monkeypatch.setenv("LLM_BOOST_BASE_URL", "https://boost.example.com/v1")
    monkeypatch.setenv("LLM_BOOST_MODEL_NAME", "boost-fast-model")

    # 1. Unscoped: boost is allowed
    unscoped_cfg = resolve_oasis_llm_config({}, use_boost=True)
    assert unscoped_cfg.model == "boost-fast-model"
    assert unscoped_cfg.api_key == "boost-key"

    # 2. Scoped without boost authorization: falls back to authorized primary instead of halting
    ledger = WorkflowLedger(tmp_path / "control.sqlite")
    wid_primary = ledger.authorize(
        request_key="primary-only",
        provider="openai",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
        input_description="boost test",
        max_requests=10,
        max_seconds=60,
        confirmed=True,
    )["workflow_id"]
    with execution_scope(ledger, wid_primary, "simulation"):
        scoped_cfg = resolve_oasis_llm_config({}, use_boost=True)
        assert scoped_cfg.model == "gpt-4o-mini"
        assert scoped_cfg.api_key == "primary-key"

    # 3. Scoped where fallback matches boost identity: boost IS allowed
    wid_with_fallback = ledger.authorize(
        request_key="with-boost-fallback",
        provider="openai",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
        input_description="boost fallback test",
        max_requests=10,
        max_seconds=60,
        confirmed=True,
        fallback={
            "provider": "openai-compatible",
            "model": "boost-fast-model",
            "base_url": "https://boost.example.com/v1",
        },
    )["workflow_id"]
    with execution_scope(ledger, wid_with_fallback, "simulation"):
        scoped_boost_cfg = resolve_oasis_llm_config({}, use_boost=True)
        assert scoped_boost_cfg.model == "boost-fast-model"
        assert scoped_boost_cfg.api_key == "boost-key"


def test_run_parallel_simulation_joins_multiple_scheduled_events_and_calls_economy_leave(tmp_path):
    tree = ast.parse((SCRIPTS_DIR / "run_parallel_simulation.py").read_text(encoding="utf-8"))
    selected = [
        node for node in tree.body
        if getattr(node, "name", "") in {"PlatformSimulation", "fetch_new_actions_from_db", "run_twitter_simulation"}
    ]
    from action_logger import PlatformActionLogger

    injected_contexts = []
    left_platforms = []

    class FakeCoordinator:
        async def after_round(self, platform, round_num):
            return None

        async def leave(self, platform):
            left_platforms.append(platform)

    class FakeAgent:
        name = "Maya"

    agent = FakeAgent()
    graph = SimpleNamespace(get_agent=lambda _: agent, get_agents=lambda: [(0, agent)])
    db_path = str(tmp_path / "twitter_simulation.db")

    class FakeEnv:
        agent_graph = graph

        async def reset(self):
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE IF NOT EXISTS trace(user_id INTEGER, action TEXT, info TEXT)")

        async def step(self, actions):
            pass

    async def fake_gen(**kwargs):
        return graph

    (tmp_path / "twitter_profiles.csv").write_text("user_id,name,username,user_char,description\n0,Maya,maya,bio,bio\n")

    ns = dict(
        os=os, json=json, sqlite3=sqlite3, datetime=datetime,
        Dict=dict, Any=object, List=list, Tuple=tuple, Optional=__import__("typing").Optional,
        PlatformActionLogger=PlatformActionLogger, SimulationLogManager=object,
        EconomyTickCoordinator=object, FILTERED_ACTIONS=set(), ACTION_TYPE_MAP={},
        _enrich_action_context=lambda *a: None, create_model=lambda *a, **kw: None,
        generate_twitter_agent_graph=fake_gen, bind_agent_database=lambda g, p: None,
        TWITTER_ACTIONS=[], get_agent_names_from_config=lambda _: {0: "Maya"},
        oasis=SimpleNamespace(make=lambda **kw: FakeEnv(), DefaultPlatformType=SimpleNamespace(TWITTER="tw")),
        ManualAction=lambda **kw: kw, LLMAction=lambda: None,
        ActionType=SimpleNamespace(CREATE_POST="CREATE_POST"),
        _shutdown_event=None, resolve_simulation_start_hour=lambda _: 9,
        due_scheduled_events=lambda *a: [
            {"poster_agent_id": 0, "title": "Event A", "content": "Toll rate raised"},
            {"poster_agent_id": 0, "title": "Event B", "content": "Subway strike announced"},
        ],
        get_active_agents_for_round=lambda *a: [(0, agent)],
        inject_agent_forecast_memory=lambda _ag, _aid, _cfg, _dir, _plat, _r, _hr, ctx: injected_contexts.append(ctx),
        record_actions_to_short_memory=lambda *a: None,
        update_memory_summaries=lambda *a: None,
    )
    exec(compile(ast.Module(body=selected, type_ignores=[]), "run_parallel_simulation.py", "exec"), ns)

    asyncio.run(
        ns["run_twitter_simulation"](
            {"time_config": {"total_simulation_hours": 1, "minutes_per_round": 60}},
            str(tmp_path),
            PlatformActionLogger("twitter", str(tmp_path)),
            max_rounds=1,
            economy_coordinator=FakeCoordinator(),
        )
    )

    assert len(injected_contexts) == 1
    assert "Event A: Toll rate raised" in injected_contexts[0]
    assert "Event B: Subway strike announced" in injected_contexts[0]
    assert left_platforms == ["twitter"]

    # Also verify run_reddit_simulation joins multiple scheduled events, gates use_boost, and calls leave("reddit")
    selected_reddit = [
        node for node in tree.body
        if getattr(node, "name", "") in {"PlatformSimulation", "fetch_new_actions_from_db", "run_reddit_simulation"}
    ]
    reddit_contexts = []
    reddit_boost_flags = []
    reddit_left = []

    class FakeRedditCoordinator:
        async def after_round(self, platform, round_num):
            return None

        async def leave(self, platform):
            reddit_left.append(platform)

    (tmp_path / "reddit_profiles.json").write_text(json.dumps([{"user_id": 0, "name": "Maya"}]))
    reddit_db = str(tmp_path / "reddit_simulation.db")

    class FakeRedditEnv:
        agent_graph = graph

        async def reset(self):
            with sqlite3.connect(reddit_db) as db:
                db.execute("CREATE TABLE IF NOT EXISTS trace(user_id INTEGER, action TEXT, info TEXT)")

        async def step(self, actions):
            pass

    reddit_ns = dict(
        os=os, json=json, sqlite3=sqlite3, datetime=datetime,
        Dict=dict, Any=object, List=list, Tuple=tuple, Optional=__import__("typing").Optional,
        PlatformActionLogger=PlatformActionLogger, SimulationLogManager=object,
        EconomyTickCoordinator=object, FILTERED_ACTIONS=set(), ACTION_TYPE_MAP={},
        _enrich_action_context=lambda *a: None,
        _should_use_boost=lambda cfg: False,
        create_model=lambda cfg, use_boost=False: reddit_boost_flags.append(use_boost),
        generate_reddit_agent_graph=fake_gen, bind_agent_database=lambda g, p: None,
        REDDIT_ACTIONS=[], get_agent_names_from_config=lambda _: {0: "Maya"},
        oasis=SimpleNamespace(make=lambda **kw: FakeRedditEnv(), DefaultPlatformType=SimpleNamespace(REDDIT="rd")),
        ManualAction=lambda **kw: kw, LLMAction=lambda: None,
        ActionType=SimpleNamespace(CREATE_POST="CREATE_POST"),
        _shutdown_event=None, resolve_simulation_start_hour=lambda _: 9,
        due_scheduled_events=lambda *a: [
            {"poster_agent_id": 0, "title": "R1", "content": "Reddit shock one"},
            {"poster_agent_id": 0, "title": "R2", "content": "Reddit shock two"},
        ],
        get_active_agents_for_round=lambda *a: [(0, agent)],
        inject_agent_forecast_memory=lambda _ag, _aid, _cfg, _dir, _plat, _r, _hr, ctx: reddit_contexts.append(ctx),
        record_actions_to_short_memory=lambda *a: None,
        update_memory_summaries=lambda *a: None,
    )
    exec(compile(ast.Module(body=selected_reddit, type_ignores=[]), "run_parallel_simulation.py", "exec"), reddit_ns)

    asyncio.run(
        reddit_ns["run_reddit_simulation"](
            {"time_config": {"total_simulation_hours": 1, "minutes_per_round": 60}},
            str(tmp_path),
            PlatformActionLogger("reddit", str(tmp_path)),
            max_rounds=1,
            economy_coordinator=FakeRedditCoordinator(),
        )
    )
    assert reddit_boost_flags == [False]
    assert len(reddit_contexts) == 1
    assert "R1: Reddit shock one" in reddit_contexts[0]
    assert "R2: Reddit shock two" in reddit_contexts[0]
    assert reddit_left == ["reddit"]


# =====================================================================
# 2. Stop / Lifecycle / state.json Sync & Fast Runner Tracking
# =====================================================================


def test_stop_endpoint_sets_stopped_status_and_paused_is_considered_prepared(tmp_path, monkeypatch):
    from app.api.simulation import _check_simulation_prepared

    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))

    sim_dir = tmp_path / "sim_paused"
    sim_dir.mkdir()
    (sim_dir / "simulation_config.json").write_text("{}")
    (sim_dir / "reddit_profiles.json").write_text("[]")
    (sim_dir / "twitter_profiles.csv").write_text("user_id,name\n")
    (sim_dir / "state.json").write_text(
        json.dumps(
            {
                "simulation_id": "sim_paused",
                "project_id": "proj_1",
                "graph_id": "graph_1",
                "status": "paused",
                "config_generated": True,
            }
        )
    )

    prepared, info = _check_simulation_prepared("sim_paused")
    assert prepared is True
    assert info["status"] == "paused"

    # POST /api/simulation/stop sets state.json status to STOPPED (not PAUSED)
    saved_statuses = []
    fake_state = SimpleNamespace(
        simulation_id="sim_paused",
        project_id="proj_1",
        graph_id="graph_1",
        status=SimulationStatus.RUNNING,
    )
    monkeypatch.setattr(
        SimulationRunner,
        "stop_simulation",
        classmethod(lambda cls, sid: SimulationRunState(simulation_id=sid, runner_status=RunnerStatus.STOPPED)),
    )
    monkeypatch.setattr(SimulationManager, "get_simulation", lambda self, sid: fake_state)
    monkeypatch.setattr(
        SimulationManager,
        "_save_simulation_state",
        lambda self, st: saved_statuses.append(st.status),
    )

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    resp = app.test_client().post("/api/simulation/stop", json={"simulation_id": "sim_paused"})
    assert resp.status_code == 200
    assert saved_statuses == [SimulationStatus.STOPPED]


def test_fast_stop_tracking_cleanup_and_graph_memory_preservation(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    for attr in ("_run_states", "_processes", "_fast_stop_events", "_stdout_files", "_stderr_files", "_graph_memory_enabled", "_monitor_threads"):
        monkeypatch.setattr(SimulationRunner, attr, {})
    monkeypatch.setattr(SimulationRunner, "_repository", None)
    monkeypatch.setattr(SimulationRunner, "_cleanup_done", False)

    sim_id = "sim_fast_stop"
    sim_dir = tmp_path / sim_id
    sim_dir.mkdir()
    (sim_dir / "state.json").write_text(
        json.dumps(
            {
                "simulation_id": sim_id,
                "project_id": "proj_1",
                "graph_id": "graph_1",
                "status": "running",
                "config_generated": True,
            }
        )
    )

    stop_event = threading.Event()
    in_flight_gate = threading.Event()
    worker = threading.Thread(target=in_flight_gate.wait, args=(5.0,), daemon=True)
    worker.start()

    try:
        run_state = SimulationRunState(
            simulation_id=sim_id,
            runner_status=RunnerStatus.RUNNING,
            twitter_running=True,
        )
        SimulationRunner._run_states[sim_id] = run_state
        SimulationRunner._fast_stop_events[sim_id] = stop_event
        SimulationRunner._monitor_threads[sim_id] = worker
        SimulationRunner._graph_memory_enabled[sim_id] = True

        # Active fast runs appear in get_running_simulations()
        assert sim_id in SimulationRunner.get_running_simulations()

        stopped_updaters = []
        monkeypatch.setattr(GraphMemoryManager, "stop_updater", classmethod(lambda cls, sid, **kw: stopped_updaters.append(sid)))

        # stop_simulation() signals stop_event, updates state.json to stopped,
        # and does NOT prematurely tear down GraphMemoryManager while worker is in flight!
        res = SimulationRunner.stop_simulation(sim_id)
        assert stop_event.is_set()
        assert res.runner_status == RunnerStatus.STOPPED
        assert json.loads((sim_dir / "state.json").read_text())["status"] == "stopped"
        assert stopped_updaters == []
        assert sim_id not in SimulationRunner.get_running_simulations()
    finally:
        in_flight_gate.set()
        worker.join(timeout=2)

    # cleanup_all_simulations also signals and cleans up _fast_stop_events
    sim2 = "sim_fast_cleanup"
    sim2_dir = tmp_path / sim2
    sim2_dir.mkdir()
    (sim2_dir / "state.json").write_text(
        json.dumps({"simulation_id": sim2, "project_id": "p", "graph_id": "g", "status": "running", "config_generated": True})
    )
    ev2 = threading.Event()
    SimulationRunner._fast_stop_events[sim2] = ev2
    SimulationRunner._run_states[sim2] = SimulationRunState(simulation_id=sim2, runner_status=RunnerStatus.RUNNING)
    SimulationRunner._cleanup_done = False
    SimulationRunner.cleanup_all_simulations()
    assert ev2.is_set()
    assert json.loads((sim2_dir / "state.json").read_text())["status"] == "stopped"
    assert SimulationRunner._fast_stop_events == {}


def test_monitor_simulation_syncs_state_json_on_completion_and_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    for attr in ("_run_states", "_processes", "_fast_stop_events", "_stdout_files", "_stderr_files", "_graph_memory_enabled", "_monitor_threads"):
        monkeypatch.setattr(SimulationRunner, attr, {})
    monkeypatch.setattr(SimulationRunner, "_repository", None)

    sim_id = "sim_mon_complete"
    sim_dir = tmp_path / sim_id
    (sim_dir / "twitter").mkdir(parents=True)
    (sim_dir / "state.json").write_text(
        json.dumps({"simulation_id": sim_id, "project_id": "p", "graph_id": "g", "status": "running", "config_generated": True})
    )
    (sim_dir / "twitter" / "actions.jsonl").write_text(
        json.dumps({"round": 1, "event_type": "round_end", "actions_count": 1, "simulated_hours": 1}) + "\n"
        + json.dumps({"event_type": "simulation_end", "platform": "twitter", "total_rounds": 1, "total_actions": 1}) + "\n"
    )

    class ExitedProc:
        pid = 11111
        returncode = 0

        def poll(self):
            return 0

    proc = ExitedProc()
    SimulationRunner._processes[sim_id] = proc
    state = SimulationRunState(simulation_id=sim_id, runner_status=RunnerStatus.RUNNING, total_rounds=1, twitter_running=True)
    SimulationRunner._monitor_simulation(sim_id, proc, state)
    assert state.runner_status == RunnerStatus.COMPLETED
    assert json.loads((sim_dir / "state.json").read_text())["status"] == "completed"

    # Failure sync
    fail_id = "sim_mon_fail"
    fail_dir = tmp_path / fail_id
    fail_dir.mkdir()
    (fail_dir / "state.json").write_text(
        json.dumps({"simulation_id": fail_id, "project_id": "p", "graph_id": "g", "status": "running", "config_generated": True})
    )

    class FailedProc:
        pid = 11112
        returncode = 1

        def poll(self):
            return 1

    fproc = FailedProc()
    SimulationRunner._processes[fail_id] = fproc
    fstate = SimulationRunState(simulation_id=fail_id, runner_status=RunnerStatus.RUNNING, total_rounds=2, twitter_running=True)
    SimulationRunner._monitor_simulation(fail_id, fproc, fstate)
    assert fstate.runner_status == RunnerStatus.FAILED
    assert json.loads((fail_dir / "state.json").read_text())["status"] == "failed"


# =====================================================================
# 3. Fast Runner Resilience & Explicit runtime_mode="realistic"
# =====================================================================


def test_fast_sim_runner_reasoning_budget_poster_name_fallback_multi_event_and_state_sync(tmp_path):
    sim_dir = tmp_path / "sim_fast_resilience"
    sim_dir.mkdir()
    (sim_dir / "state.json").write_text(
        json.dumps({"simulation_id": "sim_fast_resilience", "project_id": "p", "graph_id": "g", "status": "running", "config_generated": True})
    )
    (sim_dir / "twitter_profiles.csv").write_text(
        "user_id,name,username,user_char,description\n"
        "0,Riders Coalition,riders,Advocates for transit,Riders\n"
        "1,MTA,mta_official,Transit agency,Agency\n",
        encoding="utf-8",
    )

    llm_calls = []

    class RecordingLLM:
        def chat_json(self, messages, **kwargs):
            llm_calls.append({"messages": messages, "kwargs": kwargs})
            return {"action": "CREATE_POST", "content": "Grounded response.", "target_post_id": None}

    config = {
        "simulation_id": "sim_fast_resilience",
        "time_config": {"total_simulation_hours": 1, "minutes_per_round": 60, "peak_hours": [9]},
        "prediction_settings": {"runtime_mode": "fast", "active_agents_per_round": 2, "max_rounds": 1},
        "agent_configs": [
            {"agent_id": 0, "entity_name": "Riders Coalition", "active_hours": [9]},
            {"agent_id": 1, "entity_name": "MTA", "active_hours": [9]},
        ],
        "event_config": {
            "initial_posts": [
                {"poster_agent_id": "MTA", "content": "Initial post via non-numeric entity name."},
            ],
            "scheduled_events": [
                {"round": 1, "hour": 9, "title": "Shock 1", "content": "Budget revised", "poster_agent_id": "bad", "poster_name": "MTA"},
                {"round": 1, "hour": 9, "title": "Shock 2", "content": "Hearing moved up", "poster_agent_id": None, "poster_name": "Riders Coalition"},
            ],
        },
    }

    state = SimulationRunState(simulation_id="sim_fast_resilience", runner_status=RunnerStatus.RUNNING, total_rounds=1)
    summary = run_fast_twitter_simulation(str(sim_dir), config, llm_client=RecordingLLM(), max_rounds=1, state=state)

    assert summary["completed_rounds"] == 1
    assert json.loads((sim_dir / "state.json").read_text())["status"] == "completed"
    assert llm_calls
    for call in llm_calls:
        assert call["kwargs"]["max_tokens"] == 1536
        assert call["kwargs"]["disable_reasoning"] is True
        user_msg = call["messages"][1]["content"]
        assert "Shock 1: Budget revised" in user_msg
        assert "Shock 2: Hearing moved up" in user_msg

    # Verify non-numeric poster_agent_id resolved to MTA (agent_id=1) for initial post
    lines = [json.loads(line) for line in (sim_dir / "twitter" / "actions.jsonl").read_text().splitlines() if line.strip()]
    initial_actions = [row for row in lines if row.get("origin") == "initial_post"]
    assert len(initial_actions) == 1
    assert initial_actions[0]["agent_id"] == 1
    assert initial_actions[0]["agent_name"] == "MTA"


# =====================================================================
# 4. Step 5 Stateless Persona Interviews, env-status, History & DB Close
# =====================================================================


def test_env_status_get_and_post_and_stateless_interviews_enforce_workflow_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(tmp_path))

    sim_id = "sim_step5_stateless"
    sim_dir = tmp_path / sim_id
    (sim_dir / "twitter").mkdir(parents=True)
    (sim_dir / "reddit_profiles.json").write_text(
        json.dumps(
            [
                {"user_id": 0, "name": "Maya Chen", "username": "maya_c", "bio": "Transit economist", "persona": "Supports congestion pricing."},
                {"user_id": 1, "name": "Dan Ortiz", "username": "dan_o", "bio": "Delivery fleet owner", "persona": "Opposes peak tolls."},
            ]
        )
    )
    (sim_dir / "simulation_config.json").write_text(
        json.dumps(
            {
                "simulation_requirement": "Evaluate toll launch reactions.",
                "agent_configs": [
                    {"agent_id": 0, "entity_name": "Maya Chen", "stance": "supportive"},
                    {"agent_id": 1, "entity_name": "Dan Ortiz", "stance": "opposing"},
                ],
            }
        )
    )
    (sim_dir / "twitter" / "actions.jsonl").write_text(
        json.dumps(
            {
                "round": 1,
                "timestamp": "2026-01-01T09:00:00",
                "agent_id": 0,
                "agent_name": "Maya Chen",
                "action_type": "CREATE_POST",
                "action_args": {"content": "Peak tolls fund cleaner buses."},
                "origin": "model_action",
            }
        )
        + "\n"
    )

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    client = app.test_client()

    # 1. GET & POST /env-status report stateless mode when env_alive=False and profiles exist
    for resp in (
        client.get(f"/api/simulation/env-status?simulation_id={sim_id}"),
        client.post("/api/simulation/env-status", json={"simulation_id": sim_id}),
    ):
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        assert data["env_alive"] is False
        assert data["interview_available"] is True
        assert data["interview_mode"] == "stateless"

    # 2. Missing profiles -> unavailable & 400 on /interview
    empty_dir = tmp_path / "sim_no_profiles"
    empty_dir.mkdir()
    unavail = client.get("/api/simulation/env-status?simulation_id=sim_no_profiles").get_json()["data"]
    assert unavail["interview_available"] is False
    assert unavail["interview_mode"] == "unavailable"
    err_resp = client.post("/api/simulation/interview", json={"simulation_id": "sim_no_profiles", "agent_id": 0, "prompt": "Hello?"})
    assert err_resp.status_code == 400

    # 3. Mock LLMClient.chat to verify persona + recent actions are injected and scope is honored
    captured_prompts = []

    class FakeInterviewLLM:
        def chat(self, messages, **kwargs):
            captured_prompts.append(messages)
            return "As Maya Chen, I still back peak tolls for bus funding."

    monkeypatch.setattr("app.utils.llm_client.LLMClient", lambda *a, **kw: FakeInterviewLLM())

    # Single /interview
    single_resp = client.post(
        "/api/simulation/interview",
        json={"simulation_id": sim_id, "agent_id": 0, "prompt": "Will you support phase 2?"},
    )
    assert single_resp.status_code == 200, single_resp.get_json()
    single_data = single_resp.get_json()["data"]
    assert single_data["interview_mode"] == "stateless"
    assert single_data["agent_id"] == 0
    assert "bus funding" in single_data["response"]
    assert "Maya Chen" in captured_prompts[0][0]["content"]
    assert "Peak tolls fund cleaner buses." in captured_prompts[0][1]["content"]

    # Batch /interview/batch (used by Step 5 Chat & Survey)
    batch_resp = client.post(
        "/api/simulation/interview/batch",
        json={
            "simulation_id": sim_id,
            "interviews": [
                {"agent_id": 0, "prompt": "Your view?"},
                {"agent_id": 1, "prompt": "Your view?"},
            ],
        },
    )
    assert batch_resp.status_code == 200
    batch_data = batch_resp.get_json()["data"]
    assert batch_data["interview_mode"] == "stateless"
    results = batch_data["result"]["results"]
    assert "twitter_0" in results and "twitter_1" in results
    assert results["twitter_0"]["interview_mode"] == "stateless"

    # Global /interview/all
    all_resp = client.post(
        "/api/simulation/interview/all",
        json={"simulation_id": sim_id, "prompt": "Final survey question?"},
    )
    assert all_resp.status_code == 200
    all_data = all_resp.get_json()["data"]
    assert all_data["interview_mode"] == "stateless"
    assert all_data["interviews_count"] == 2

    # 4. Workflow scope enforcement: WorkflowHalt propagates cleanly from stateless LLM call
    class HaltingLLM:
        def chat(self, messages, **kwargs):
            raise WorkflowHalt("request_limit", "wf_test")

    monkeypatch.setattr("app.utils.llm_client.LLMClient", lambda *a, **kw: HaltingLLM())
    with pytest.raises(WorkflowHalt, match="request_limit"):
        client.post(
            "/api/simulation/interview",
            json={"simulation_id": sim_id, "agent_id": 0, "prompt": "Over budget?"},
        )


def test_simulation_history_falls_back_to_project_requirement_and_returns_all_files(monkeypatch):
    fake_sim = SimpleNamespace(
        simulation_id="sim_hist_1",
        project_id="proj_hist_1",
        to_dict=lambda: {"simulation_id": "sim_hist_1", "project_id": "proj_hist_1", "created_at": "2026-01-02T10:00:00"},
    )
    fake_project = SimpleNamespace(
        simulation_requirement="Fallback project requirement",
        files=[{"filename": f"doc_{i}.pdf"} for i in range(5)],
    )
    monkeypatch.setattr(SimulationManager, "list_simulations", lambda self: [fake_sim])
    monkeypatch.setattr(SimulationManager, "get_simulation_config", lambda self, sid: None)
    monkeypatch.setattr(SimulationRunner, "get_run_state", classmethod(lambda cls, sid: None))
    monkeypatch.setattr(ProjectManager, "get_project", staticmethod(lambda pid: fake_project))
    monkeypatch.setattr("app.api.simulation._get_report_id_for_simulation", lambda sid: None)

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    resp = app.test_client().get("/api/simulation/history")
    assert resp.status_code == 200
    row = resp.get_json()["data"][0]
    assert row["simulation_requirement"] == "Fallback project requirement"
    assert len(row["files"]) == 5


def test_posts_and_comments_routes_always_close_sqlite_connection(tmp_path, monkeypatch):
    import app.api.simulation as simulation_api

    sim_id = "sim_db_close"
    fake_api_file = tmp_path / "a" / "b" / "simulation.py"
    fake_api_file.parent.mkdir(parents=True, exist_ok=True)
    sim_dir = tmp_path / "uploads" / "simulations" / sim_id
    sim_dir.mkdir(parents=True)
    (sim_dir / "twitter_simulation.db").write_bytes(b"")
    (sim_dir / "reddit_simulation.db").write_bytes(b"")

    closed = []

    class TrackingCursor:
        def execute(self, *args, **kwargs):
            raise RuntimeError("boom during query")

    class TrackingConn:
        row_factory = None

        def cursor(self):
            return TrackingCursor()

        def close(self):
            closed.append(True)

    monkeypatch.setattr(simulation_api, "__file__", str(fake_api_file))
    monkeypatch.setattr("sqlite3.connect", lambda path: TrackingConn())

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    client = app.test_client()

    r1 = client.get(f"/api/simulation/{sim_id}/posts?platform=twitter")
    r2 = client.get(f"/api/simulation/{sim_id}/comments")
    assert r1.status_code == 500
    assert r2.status_code == 500
    assert len(closed) == 2


# =====================================================================
# 5. Ensembles & Economic Twin Fixes
# =====================================================================


def test_ensemble_forwards_platform_and_memory_mode_and_status_finds_active_task(tmp_path, monkeypatch):
    import app.api.simulation as simulation_api
    from app.services.task_execution import TaskRuntime

    runtime = TaskRuntime(None)
    monkeypatch.setattr(TaskManager, "_runtime", runtime)
    monkeypatch.setattr(TaskManager, "_repository", None)
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(simulation_api, "_check_simulation_prepared", lambda sid: (True, {}))

    sim_dir = tmp_path / "sim_ens_cfg"
    sim_dir.mkdir()
    (sim_dir / "simulation_config.json").write_text(
        json.dumps(
            {
                "simulation_requirement": "Market check",
                "memory_mode": "off",
                "prediction_settings": {"platform": "twitter"},
            }
        )
    )

    captured = {}
    done = threading.Event()

    def fake_run(simulation_id, **kwargs):
        captured.update(kwargs)
        done.set()
        return {"runs": 2, "completed_runs": 2}

    monkeypatch.setattr(EnsembleRunner, "run_ensemble", staticmethod(fake_run))

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    client = app.test_client()

    # Inherits platform="twitter" and memory_mode="off" from simulation_config.json
    resp = client.post("/api/simulation/run-ensemble", json={"simulation_id": "sim_ens_cfg", "runs": 2})
    assert resp.status_code == 200
    assert done.wait(3)
    assert captured["platform"] == "twitter"
    assert captured["memory_mode"] == "off"

    # Active running ensemble task is discovered via GET /run-ensemble/status?simulation_id=...
    active_task_id = TaskManager().create_task("ensemble_run", metadata={"simulation_id": "sim_active_ens"})
    TaskManager().update_task(active_task_id, status=TaskStatus.PROCESSING, progress=40, message="Run 1/3")

    status_get = client.get("/api/simulation/run-ensemble/status?simulation_id=sim_active_ens")
    assert status_get.status_code == 200
    status_data = status_get.get_json()["data"]
    assert status_data["task_id"] == active_task_id
    assert status_data["status"] == "processing"
    assert status_data["progress"] == 40


def test_ensemble_shutdown_waits_for_process_and_monitor_before_cleanup(monkeypatch):
    events = []

    class FakeProc:
        def __init__(self):
            self._alive = True

        def poll(self):
            return None if self._alive else 0

        def wait(self, timeout=None):
            events.append(("proc_wait", timeout))
            self._alive = False
            return 0

    class FakeMonitor:
        def is_alive(self):
            return True

        def join(self, timeout=None):
            events.append(("monitor_join", timeout))

    proc = FakeProc()
    monkeypatch.setattr(SimulationRunner, "_processes", {"sim_shut": proc})
    monkeypatch.setattr(SimulationRunner, "_monitor_threads", {"sim_shut": FakeMonitor()})
    monkeypatch.setattr(SimulationRunner, "_fast_stop_events", {})
    monkeypatch.setattr(SimulationRunner, "close_simulation_env", classmethod(lambda cls, sid, **kw: events.append(("close_env", sid))))
    monkeypatch.setattr(SimulationRunner, "get_run_state", classmethod(lambda cls, sid: None))
    monkeypatch.setattr(SimulationRunner, "cleanup_simulation_logs", classmethod(lambda cls, sid: events.append(("cleanup", sid)) or {"success": True}))

    EnsembleRunner._reset("sim_shut")
    order = [item[0] for item in events]
    assert order.index("proc_wait") < order.index("cleanup")
    assert order.index("monitor_join") < order.index("cleanup")


def test_economy_default_decisions_prefers_active_env_config_over_stale_sim_config(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://active-env.example.com/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "active-env-model")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key")

    seen = {}

    class FakeClient:
        def __init__(self, base_url=None, model=None, **kwargs):
            seen["base_url"] = base_url
            seen["model"] = model

        def chat_json(self, messages, **kwargs):
            return {"decisions": []}

    monkeypatch.setattr("app.utils.llm_client.LLMClient", FakeClient)

    runtime = EconomyRuntime(
        "sim_econ_cfg",
        {
            "llm_base_url": "https://stale-config.example.com/v1",
            "llm_model": "stale-model",
            "economy": {"enabled": False},
        },
    )
    assert runtime._default_decisions([]) == {"decisions": []}
    assert seen["base_url"] == "https://active-env.example.com/v1"
    assert seen["model"] == "active-env-model"


def test_economy_tick_coordinator_leave_and_abort_unblock_waiting_siblings():
    ticks_run = []

    class FakeRuntime:
        enabled = True
        halted = False
        settings = {"rounds_per_tick": 1}

        def maybe_run_tick(self, round_num):
            ticks_run.append(round_num)
            return {"tick": round_num, "results": []}

    async def _run_leave():
        coord = EconomyTickCoordinator(FakeRuntime(), {"twitter", "reddit"})
        waiter = asyncio.create_task(coord.after_round("twitter", 1))
        await asyncio.sleep(0.02)
        assert not waiter.done()
        await coord.leave("reddit")
        await asyncio.wait_for(waiter, timeout=2.0)
        # Subsequent rounds on remaining active platform settle without blocking
        outcome2 = await asyncio.wait_for(coord.after_round("twitter", 2), timeout=2.0)
        assert outcome2 is not None and outcome2["tick"] == 2

    asyncio.run(_run_leave())
    assert ticks_run == [1, 2]

    async def _run_abort():
        coord = EconomyTickCoordinator(FakeRuntime(), {"twitter", "reddit"})
        waiter = asyncio.create_task(coord.after_round("twitter", 1))
        await asyncio.sleep(0.02)
        assert not waiter.done()
        await coord.abort()
        res = await asyncio.wait_for(waiter, timeout=2.0)
        assert res is None

    asyncio.run(_run_abort())


# =====================================================================
# 6. SQLite & Neo4j Storage Parity & Embedding Benchmark
# =====================================================================


class _FakeVectorEmbedding:
    def __init__(self, provider: str = "ollama", model: str = "nomic-embed-text", dims: int = 4):
        self.enabled = True
        self.info = EmbeddingProviderInfo(
            provider=provider,
            model=model,
            dimensions=dims,
            base_url="http://localhost:11434",
        )

    def embed(self, text: str):
        return [0.5] * self.info.dimensions

    def embed_batch(self, texts, batch_size: int = 32):
        return [[0.5] * self.info.dimensions for _ in texts]


def test_sqlite_reembed_migrates_across_providers_and_filters_agent_memories(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    db_file = tmp_path / "parity.db"

    class StaticNER:
        def extract(self, text, ontology=None, **kw):
            return {
                "entities": [
                    {"name": "MTA", "type": "Organization", "summary": "Transit agency"},
                    {"name": "Riders", "type": "Group", "summary": "Transit riders"},
                ],
                "relations": [
                    {"source": "Riders", "target": "MTA", "type": "SUPPORTS", "fact": "Riders support MTA"}
                ],
            }

        def extract_batch(self, texts, ontology=None, **kw):
            return [self.extract(t, ontology=ontology) for t in texts]

    storage_a = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=_FakeVectorEmbedding(provider="ollama", model="model-a", dims=4),
        ner_extractor=StaticNER(),
    )
    graph_id = storage_a.create_graph("Migration Graph")
    storage_a.add_text(graph_id, "Riders support MTA.")
    storage_a.add_agent_memories(
        graph_id,
        [{"memory_id": "mem_1", "agent_id": 0, "agent_name": "Maya", "action_type": "CREATE_POST", "text": "Memory note"}],
    )

    # Default get_all_nodes & get_graph_data filter out AgentMemory rows
    assert len(storage_a.get_all_nodes(graph_id)) == 2
    assert len(storage_a.get_graph_data(graph_id)["nodes"]) == 2
    assert len(storage_a.get_all_nodes(graph_id, include_memories=True)) == 3
    assert len(storage_a.get_graph_data(graph_id, include_memories=True)["nodes"]) == 3
    assert len(storage_a.get_nodes_by_label(graph_id, "AgentMemory")) == 1

    # Migrating to a DIFFERENT embedding provider/model via reembed_graph succeeds (no provider_mismatch error!)
    storage_b = SqliteGraphStorage(
        db_path=db_file,
        embedding_service=_FakeVectorEmbedding(provider="gemini", model="gemini-embedding-2", dims=6),
        ner_extractor=StaticNER(),
    )
    migrated = storage_b.reembed_graph(graph_id)
    assert migrated["embedded_nodes"] == 3
    assert migrated["embedded_relationships"] == 1
    assert migrated["status"]["compatible"] is True
    assert migrated["status"]["safe_to_report"] is True
    assert storage_b.get_graph_embedding_info(graph_id)["provider"] == "gemini"


def test_neo4j_storage_import_snapshot_cross_batch_relations_and_reembed_migration():
    executed_queries = []

    class FakeTx:
        def run(self, query, **kwargs):
            executed_queries.append((query, kwargs))
            if "UNWIND $keys AS name_lower" in query:
                return [{"name_lower": "mta", "uuid": "existing-mta-uuid"}]
            if "MERGE (n:Entity" in query:
                return [{"name_lower": row["name_lower"], "uuid": row["uuid"]} for row in kwargs.get("rows", [])]
            return []

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def run(self, query, **kwargs):
            executed_queries.append((query, kwargs))
            if "MATCH (n:Entity" in query and "RETURN n.uuid AS uuid" in query:
                return [{"uuid": "n1", "text": "MTA: Agency"}]
            if "MATCH ()-[r:RELATION" in query and "RETURN r.uuid AS uuid" in query:
                return [{"uuid": "r1", "text": "Riders support MTA"}]
            return []

        def execute_write(self, fn):
            return fn(FakeTx())

        def execute_read(self, fn):
            return fn(FakeTx())

    class FakeDriver:
        def session(self):
            return FakeSession()

    storage = Neo4jStorage.__new__(Neo4jStorage)
    storage._driver = FakeDriver()
    storage._embedding = _FakeVectorEmbedding(provider="gemini", model="gemini-embedding-2", dims=4)
    storage._call_with_retry = lambda fn, *args, **kw: fn(*args, **kw)
    storage.create_graph = lambda name, description="": "graph_imported_1"
    storage.set_ontology = lambda gid, onto: None

    # 1. import_graph_snapshot uses self._driver.session() and restores episodes + provenance
    gid = storage.import_graph_snapshot(
        {
            "name": "Portable",
            "episodes": [
                {"uuid": "old-ep-1", "data": "Doc text", "document_id": "doc-1", "filename": "a.pdf", "page": 2}
            ],
            "nodes": [
                {"uuid": "old-n1", "name": "MTA", "labels": ["Organization"], "summary": "Agency"},
                {"uuid": "old-n2", "name": "Riders", "labels": ["Group"], "summary": "Group"},
            ],
            "edges": [
                {
                    "source_node_uuid": "old-n2",
                    "target_node_uuid": "old-n1",
                    "name": "SUPPORTS",
                    "fact": "Riders support MTA",
                    "episode_ids": ["old-ep-1"],
                    "provenance": {"document_id": "doc-1", "filename": "a.pdf", "page": 2},
                }
            ],
        }
    )
    assert gid == "graph_imported_1"
    ep_creates = [kw for q, kw in executed_queries if "CREATE (ep:Episode" in q]
    rel_creates = [kw for q, kw in executed_queries if "CREATE (src)-[r:RELATION" in q]
    assert len(ep_creates) == 1
    assert ep_creates[0]["filename"] == "a.pdf"
    assert len(rel_creates) == 1
    assert rel_creates[0]["filename"] == "a.pdf"
    assert rel_creates[0]["episode_ids"] == [ep_creates[0]["uuid"]]

    # 2. Cross-batch relation resolution looks up existing Neo4j entities by name_lower
    executed_queries.clear()
    storage._assert_embedding_compatible = lambda _gid: None
    storage.get_ontology = lambda _gid: None
    storage._extraction_cache = None
    storage._ner = SimpleNamespace(
        extract_batch=lambda texts, ontology=None: [
            {
                "entities": [{"name": "Riders", "type": "Group", "summary": "Group"}],
                "relations": [
                    {"source": "Riders", "target": "MTA", "type": "SUPPORTS", "fact": "Cross-batch fact"}
                ],
            }
        ]
    )
    storage.add_text_batch("graph_1", ["Riders support MTA."])
    created_rel_batches = [kw["rows"] for q, kw in executed_queries if "CREATE (src)-[r:RELATION" in q]
    assert len(created_rel_batches) == 1
    assert created_rel_batches[0][0]["target_uuid"] == "existing-mta-uuid"

    # 3. reembed_graph allows migrating across incompatible providers with force_all=True (no size filter)
    executed_queries.clear()
    written = {}
    storage.get_embedding_status = lambda _gid: {"graph_id": _gid, "compatible": False, "issues": ["provider_mismatch"]}
    storage._write_embeddings = lambda _gid, n, r: written.update({"nodes": n, "rels": r})
    storage._update_graph_embedding_metadata = lambda _gid: written.update({"meta": True})
    reembed_result = storage.reembed_graph("graph_1")
    assert reembed_result["embedded_nodes"] == 1
    assert reembed_result["embedded_relationships"] == 1
    assert written["meta"] is True
    # Confirm force_all omitted the size(n.embedding) <> $dims filter
    node_target_queries = [q for q, _ in executed_queries if "MATCH (n:Entity" in q and "RETURN n.uuid AS uuid" in q]
    assert node_target_queries and "size(n.embedding)" not in node_target_queries[0]


def test_embedding_benchmark_works_under_sqlite_without_neo4j(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    db_file = tmp_path / "bench.db"

    fake_emb = _FakeVectorEmbedding(provider="ollama", model="nomic-embed-text", dims=4)

    class BenchNER:
        def extract(self, text, ontology=None, **kw):
            return {
                "entities": [{"name": "Transit Board", "type": "Organization", "summary": "Sets fares"}],
                "relations": [],
            }

        def extract_batch(self, texts, ontology=None, **kw):
            return [self.extract(t) for t in texts]

    sqlite_storage = SqliteGraphStorage(db_path=db_file, embedding_service=fake_emb, ner_extractor=BenchNER())
    graph_id = sqlite_storage.create_graph("Bench Graph")
    sqlite_storage.add_text(graph_id, "Transit Board sets fares.")

    monkeypatch.setattr(
        "app.services.embedding_benchmark.EmbeddingService",
        lambda provider=None: fake_emb,
    )
    monkeypatch.setattr(
        "app.services.embedding_benchmark.Neo4jStorage",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Neo4jStorage must not be instantiated under SQLite")),
    )

    # 1. Via Flask app context extensions['neo4j_storage']
    app = Flask(__name__)
    app.extensions["neo4j_storage"] = sqlite_storage
    with app.app_context():
        report = run_embedding_benchmark(graph_id=graph_id, providers=["ollama"], queries=["Transit Board"], limit=5)
    assert report["query_count"] == 1
    assert report["providers"][0]["queries"][0]["error"] is None
    assert report["providers"][0]["queries"][0]["top_node_ids"]

    # 2. Via explicit storage parameter outside Flask app
    res = benchmark_provider("ollama", ["Transit Board"], graph_id, limit=5, storage=sqlite_storage)
    assert res["queries"][0]["error"] is None
    assert res["queries"][0]["top_node_ids"]


def test_get_simulation_reconciles_stale_running_status_against_terminal_run_state(monkeypatch):
    fake_state = SimpleNamespace(
        simulation_id="sim_stale_running",
        status=SimulationStatus.RUNNING,
        to_dict=lambda: {"simulation_id": "sim_stale_running", "status": "running"},
    )
    fake_run_state = SimpleNamespace(runner_status=RunnerStatus.COMPLETED)
    monkeypatch.setattr(SimulationManager, "get_simulation", lambda self, sid: fake_state)
    monkeypatch.setattr(SimulationRunner, "get_run_state", classmethod(lambda cls, sid: fake_run_state))

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    resp = app.test_client().get("/api/simulation/sim_stale_running")
    assert resp.status_code == 200
    assert resp.get_json()["data"]["status"] == "completed"


def test_fast_sim_runner_does_not_overwrite_state_json_on_ownership_lost(tmp_path):
    """Codex P1: OwnershipLost must propagate without overwriting replacement state.json."""
    from app.services.task_execution import OwnershipLost

    sim_dir = tmp_path / "sim_own_lost"
    sim_dir.mkdir()
    (sim_dir / "state.json").write_text(
        json.dumps({"simulation_id": "sim_own_lost", "project_id": "p", "graph_id": "g", "status": "ready", "config_generated": True})
    )
    (sim_dir / "twitter_profiles.csv").write_text(
        "user_id,name,username,user_char,description\n0,Alice,alice,Analyst,Bio\n",
        encoding="utf-8",
    )

    class OwnershipLosingLLM:
        def chat_json(self, messages, **kwargs):
            raise OwnershipLost("lease superseded")

    config = {
        "simulation_id": "sim_own_lost",
        "time_config": {"total_simulation_hours": 1, "minutes_per_round": 60, "peak_hours": [9]},
        "prediction_settings": {"runtime_mode": "fast", "active_agents_per_round": 1, "max_rounds": 1},
        "agent_configs": [{"agent_id": 0, "entity_name": "Alice", "active_hours": [9]}],
        "event_config": {"initial_posts": [], "scheduled_events": []},
    }
    with pytest.raises(OwnershipLost):
        run_fast_twitter_simulation(str(sim_dir), config, llm_client=OwnershipLosingLLM(), max_rounds=1)
    assert json.loads((sim_dir / "state.json").read_text())["status"] == "ready"


def test_resolve_oasis_llm_config_supports_keyless_ollama(monkeypatch):
    """Codex P2: Keyless Ollama must work in OASIS subprocess resolver too."""
    for var in ("LLM_API_KEY", "OPENAI_API_KEY", "LLM_BOOST_API_KEY", "LLM_TRANSPORT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LLM_DEFAULT_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_MODEL_NAME", "qwen3:8b")

    resolved = resolve_oasis_llm_config({})
    assert resolved.provider == "ollama"
    assert resolved.api_key == "ollama"
    assert resolved.model == "qwen3:8b"


