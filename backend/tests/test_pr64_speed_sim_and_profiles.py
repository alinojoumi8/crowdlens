"""Regression and unit tests for PR #64 speed optimizations:
- Compact batched personas (<= 180 words + prepended forecast_clause) & rule-based fast mode
- Parallel Step 2 profile + config preparation with contextvars propagation
- Skipped time-config LLM call, bounded initial_posts/scheduled_events, fast rule agent config
- Peak resolve_simulation_start_hour() & short-run parallel agent activation
- Pure-Python Twitter recsys_type="random" (zero twhin-bert, zero KeyError: 'post_id')
- --no-wait flag, COMPLETED preservation, and in-process FastTwitterSimRunner E2E
- Compact small-doc ontology & single-pass ontology+graph fast path preserving provenance
"""

from __future__ import annotations

import ast
import asyncio
from contextvars import ContextVar
from datetime import datetime
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from app import create_app
from app.config import Config
from app.models.case import CaseManager
from app.models.project import ProjectManager
from app.models.task import TaskManager
from app.services.entity_reader import EntityNode
from app.services.fast_sim_runner import FastTwitterSimRunner, run_fast_twitter_simulation
from app.services.oasis_profile_generator import OasisProfileGenerator
from app.services.ontology_generator import OntologyGenerator
from app.services.simulation_activity import read_activity, summarize_activity
from app.services.simulation_config_generator import (
    SimulationConfigGenerator,
    SimulationParameters,
)
from app.services.simulation_manager import SimulationManager, SimulationStatus
from app.services.simulation_runner import (
    RunnerStatus,
    SimulationRunner,
    SimulationRunState,
)
from app.storage.ner_extractor import NERExtractor
from app.storage.sqlite_graph_storage import SqliteGraphStorage
from app.services.workflow_execution import WorkflowHalt

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import forecast_runtime  # noqa: E402


def _make_entities(count: int = 8) -> list[EntityNode]:
    entities = []
    for i in range(count):
        stance_edge = (
            [{"edge_name": "SUPPORTS", "fact": f"Stakeholder {i} supports advancing the $12 peak toll.", "direction": "outgoing"}]
            if i % 2 == 0
            else [{"edge_name": "OPPOSES", "fact": f"Stakeholder {i} opposes the $12 peak toll.", "direction": "outgoing"}]
        )
        entities.append(
            EntityNode(
                uuid=f"ent-{i}",
                name=f"Stakeholder {i}",
                labels=["Entity", "Organization" if i % 2 == 0 else "Person"],
                summary=f"Stakeholder {i} is active in regional transit debates.",
                attributes={"role": f"Role {i}"},
                related_edges=stance_edge,
            )
        )
    return entities


def test_batched_persona_generation_compact_words_prepended_forecast_and_fallback():
    long_prose = " ".join(f"word{i}" for i in range(320))
    batch_calls = []
    single_calls = []

    class FakeBatchLLM:
        def chat_json(self, messages, **kwargs):
            batch_calls.append(messages)
            # Deliberately omit entity_index 7 to verify safe per-entity fallback.
            return {
                "profiles": [
                    {
                        "entity_index": i,
                        "name": f"Stakeholder {i}",
                        "bio": f"Bio for Stakeholder {i}",
                        "persona": long_prose,
                        "age": 30 if i % 2 == 0 else 42,
                        "gender": "other" if i % 2 == 0 else "female",
                        "mbti": "INTJ",
                        "country": "US",
                        "profession": "Policy Lead",
                        "interested_topics": ["Transit", "Pricing"],
                    }
                    for i in range(7)
                ]
            }

        def chat(self, messages, **kwargs):
            single_calls.append(messages)
            return json.dumps({
                "bio": "Fallback bio for Stakeholder 7",
                "persona": "Grounded fallback persona for Stakeholder 7 opposing the peak toll due to commuter costs.",
                "age": 39,
                "gender": "male",
                "mbti": "ENTP",
                "country": "US",
                "profession": "Commuter Advocate",
                "interested_topics": ["Commuting"],
            })

    gen = OasisProfileGenerator(
        api_key="test-key",
        base_url="http://127.0.0.1:1/v1",
        model_name="fake-model",
        forecast_settings={
            "forecast_mode": "general",
            "prediction_target": {"question": "Will the $12 peak toll hold?"},
        },
    )
    gen.client = FakeBatchLLM()

    # Prompts must no longer request 2000 words
    ind_prompt = gen._build_individual_persona_prompt("Alice", "Person", "Summary", {}, "Ctx")
    grp_prompt = gen._build_group_persona_prompt("MTA", "Organization", "Summary", {}, "Ctx")
    assert "2000 words" not in ind_prompt
    assert "2000 words" not in grp_prompt
    assert "120-180 words" in ind_prompt
    assert "120-180 words" in grp_prompt

    entities = _make_entities(8)
    profiles = gen.generate_profiles_batch(entities, use_llm=True, batch_size=8)

    assert len(profiles) == 8
    assert len(batch_calls) == 1  # 8 entities batched into 1 chat_json call
    assert len(single_calls) == 1  # Only omitted Stakeholder 7 fell back per entity

    for idx, profile in enumerate(profiles):
        assert profile.user_id == idx
        assert profile.name == f"Stakeholder {idx}"
        # forecast_clause must be prepended so CAMEL prompt truncation cannot drop it
        assert profile.persona.startswith("Forecast role:")
        marker = "Never produce generic greetings; every action should add forecast signal."
        assert marker in profile.persona
        prose_after_clause = profile.persona.split(marker, 1)[1].strip()
        assert len(prose_after_clause.split()) <= 180

    # Rule-based fast path needs zero LLM calls and still prepends forecast_clause
    gen_rule = OasisProfileGenerator(
        api_key=None,
        forecast_settings={
            "forecast_mode": "general",
            "prediction_target": {"question": "Will the $12 peak toll hold?"},
        },
    )
    rule_profiles = gen_rule.generate_profiles_batch(entities[:3], use_llm=False)
    assert len(rule_profiles) == 3
    assert all(p.persona.startswith("Forecast role:") for p in rule_profiles)


def test_step2_runs_profiles_and_config_concurrently_with_contextvars(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("app.services.simulation_config_generator.Config.LLM_API_KEY", "unit-test-key")

    trace_var: ContextVar[str] = ContextVar("pr64_test_workflow_scope", default="unset")
    barrier = threading.Barrier(2, timeout=3.0)
    observed = {}

    class FakeGraphStorage:
        def get_all_nodes(self, graph_id):
            return [
                {
                    "uuid": "ent-1",
                    "name": "Transit Riders Union",
                    "labels": ["Entity", "Organization"],
                    "summary": "Supports reliable transit funding.",
                    "attributes": {},
                }
            ]

        def get_all_edges(self, graph_id):
            return []

    def fake_profiles(self, entities, **kwargs):
        observed["profiles_scope"] = trace_var.get()
        observed["profiles_use_llm"] = kwargs.get("use_llm")
        barrier.wait()  # Would deadlock if profiles & config did not run concurrently!
        return [
            self.generate_profile_from_entity(entity, user_id=idx, use_llm=False)
            for idx, entity in enumerate(entities)
        ]

    def fake_config(self, **kwargs):
        observed["config_scope"] = trace_var.get()
        observed["config_runtime_mode"] = (kwargs.get("prediction_settings") or {}).get("runtime_mode")
        barrier.wait()
        return SimulationParameters(
            simulation_id=kwargs["simulation_id"],
            project_id=kwargs["project_id"],
            graph_id=kwargs["graph_id"],
            simulation_requirement=kwargs["simulation_requirement"],
            prediction_settings=kwargs["prediction_settings"],
        )

    monkeypatch.setattr(OasisProfileGenerator, "generate_profiles_from_entities", fake_profiles)
    monkeypatch.setattr(SimulationConfigGenerator, "generate_config", fake_config)

    manager = SimulationManager()
    pred = {
        "preset": "quick_legal_read",
        "runtime_mode": "fast",
        "agent_count": 1,
        "use_llm_for_profiles": False,
    }
    state = manager.create_simulation(
        project_id="proj-parallel",
        graph_id="graph-parallel",
        prediction_settings=pred,
    )

    token = trace_var.set("wf_scope_propagated")
    try:
        prepared = manager.prepare_simulation(
            state.simulation_id,
            simulation_requirement="Evaluate toll launch reactions.",
            document_text="Transit Riders Union supports reliable transit funding.",
            use_llm_for_profiles=True,  # overridden cleanly when prediction_settings explicitly sets False
            storage=FakeGraphStorage(),
            prediction_settings=pred,
        )
    finally:
        trace_var.reset(token)

    assert prepared.status == SimulationStatus.READY
    assert observed["profiles_scope"] == "wf_scope_propagated"
    assert observed["config_scope"] == "wf_scope_propagated"
    assert observed["profiles_use_llm"] is False
    assert observed["config_runtime_mode"] == "fast"
    saved_cfg = json.loads((tmp_path / state.simulation_id / "simulation_config.json").read_text())
    assert saved_cfg["runtime_mode"] == "fast"


def test_simulation_config_skips_time_llm_bounds_events_and_uses_fast_rule_agents():
    gen = object.__new__(SimulationConfigGenerator)
    gen.model_name = "fake-model"
    gen.base_url = "http://127.0.0.1:1/v1"
    llm_prompts = []

    def fake_llm(prompt, system_prompt):
        llm_prompts.append(prompt)
        return {
            "hot_topics": ["congestion toll", "transit funding"],
            "narrative_direction": "Stakeholders debate the $12 peak toll.",
            "initial_posts": [
                {"poster_name": f"Stakeholder {i}", "poster_type": "Organization", "content": f"Initial post {i}"}
                for i in range(9)
            ],
            "scheduled_events": [
                {"round": r, "hour": 10, "event_type": "news", "title": f"Event {r}", "content": f"Shock {r}", "poster_type": "Organization"}
                for r in (1, 2, 4, 8, 12, 18)
            ],
            "reasoning": "Synthetic events",
        }

    gen._call_llm_with_retry = fake_llm
    gen._generate_time_config = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("_generate_time_config LLM call must be skipped when duration & minutes_per_round are set")
    )
    gen._generate_agent_configs_batch = lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("_generate_agent_configs_batch LLM call must be skipped in fast mode")
    )

    entities = _make_entities(7)
    params = gen.generate_config(
        simulation_id="sim-fast-cfg",
        project_id="proj-1",
        graph_id="graph-1",
        simulation_requirement="Evaluate stakeholder reaction to the $12 peak toll.",
        document_text="Regional transit policy brief.",
        entities=entities,
        forecast_settings={"forecast_mode": "general", "prediction_target": {"question": "Will the $12 peak toll hold?"}},
        prediction_settings={
            "preset": "quick_legal_read",
            "runtime_mode": "fast",
            "simulation_duration": 2,
            "minutes_per_round": 60,
            "max_rounds": 2,
            "active_agents_per_round": 5,
            "report_depth": "fast",
        },
    )

    # Exactly 1 LLM call (events only: 0 for time, 0 for agents)
    assert len(llm_prompts) == 1
    assert "2 rounds" in llm_prompts[0]
    assert len(params.event_config.initial_posts) <= min(len(entities), 5)
    assert len(params.event_config.scheduled_events) <= min(2, 3)
    assert all(1 <= int(ev["round"]) <= 2 for ev in params.event_config.scheduled_events)
    assert len(params.agent_configs) == 7
    # Authoritative graph-derived stances preserved in deterministic fast mode
    assert params.agent_configs[0].stance == "supportive"
    assert params.agent_configs[1].stance == "opposing"


def test_resolve_start_hour_avoids_off_peak_and_short_run_honors_active_agents_per_round():
    config = {
        "time_config": {
            "total_simulation_hours": 2,
            "minutes_per_round": 60,
            "agents_per_hour_min": 2,
            "agents_per_hour_max": 5,
            "peak_hours": [9, 10, 11, 19, 20],
            "work_hours": [9, 10, 11, 12, 13, 14, 15, 16, 17, 18],
            "off_peak_hours": [0, 1, 2, 3, 4, 5],
            "off_peak_activity_multiplier": 0.05,
        },
        "prediction_settings": {
            "activation_mode": "stochastic",
            "active_agents_per_round": 5,
            "max_rounds": 2,
        },
        "agent_configs": [
            {"agent_id": 0, "active_hours": [4, 5, 6, 7, 8, 9, 10, 11, 12], "activity_level": 0.4},
            {"agent_id": 1, "active_hours": [8, 9, 10, 11, 12, 13], "activity_level": 0.4},
            {"agent_id": 2, "active_hours": [9, 10, 11, 14, 15], "activity_level": 0.4},
            {"agent_id": 3, "active_hours": [9, 10, 11, 18, 19], "activity_level": 0.4},
            {"agent_id": 4, "active_hours": [9, 10, 11, 20, 21], "activity_level": 0.4},
        ],
    }

    start_hour = forecast_runtime.resolve_simulation_start_hour(config)
    assert start_hour not in {0, 1, 2, 3, 4, 5}
    assert start_hour == 9  # Peak/work hour with 5/5 active-agent overlap!

    env = SimpleNamespace(agent_graph=SimpleNamespace(get_agent=lambda aid: f"agent-{aid}"))
    active = forecast_runtime.select_active_agents_for_round(env, config, start_hour, 0)
    assert len(active) == 5
    assert {aid for aid, _ in active} == {0, 1, 2, 3, 4}


def test_oasis_twitter_scripts_use_pure_python_twitter_recsys(tmp_path, monkeypatch):
    created_platforms = []
    captured_make_kwargs = []

    class FakeChannel:
        pass

    class FakePlatform:
        def __init__(self, **kwargs):
            created_platforms.append(kwargs)
            self.db_path = kwargs.get("db_path")
            self.recsys_type = kwargs.get("recsys_type")
            self.channel = kwargs.get("channel")

    fake_channel_mod = SimpleNamespace(Channel=FakeChannel)
    fake_platform_mod = SimpleNamespace(Platform=FakePlatform)
    monkeypatch.setitem(sys.modules, "oasis.social_platform.channel", fake_channel_mod)
    monkeypatch.setitem(sys.modules, "oasis.social_platform.platform", fake_platform_mod)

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

    def fake_make(**kwargs):
        captured_make_kwargs.append(kwargs)
        return FakeEnv()

    async def fake_gen(**kwargs):
        return graph

    (tmp_path / "twitter_profiles.csv").write_text("user_id,name,username,user_char,description\n0,Maya,maya,bio,bio\n")
    tree = ast.parse((SCRIPTS_DIR / "run_parallel_simulation.py").read_text())
    selected = [
        node for node in tree.body
        if getattr(node, "name", "") in {"PlatformSimulation", "fetch_new_actions_from_db", "run_twitter_simulation"}
    ]
    from action_logger import PlatformActionLogger
    namespace = dict(
        os=os, json=json, sqlite3=sqlite3, datetime=datetime,
        Dict=dict, Any=object, List=list, Tuple=tuple, Optional=__import__("typing").Optional,
        PlatformActionLogger=PlatformActionLogger, SimulationLogManager=object,
        EconomyTickCoordinator=object, FILTERED_ACTIONS=set(), ACTION_TYPE_MAP={},
        _enrich_action_context=lambda *args: None, create_model=lambda *args, **kw: None,
        generate_twitter_agent_graph=fake_gen, bind_agent_database=lambda g, p: None,
        TWITTER_ACTIONS=[], get_agent_names_from_config=lambda _: {0: "Maya"},
        oasis=SimpleNamespace(
            __file__="/fake/oasis/__init__.py",
            make=fake_make,
            DefaultPlatformType=SimpleNamespace(TWITTER="default_twhin_bert_twitter"),
        ),
        ManualAction=lambda **kw: kw, LLMAction=lambda: None,
        ActionType=SimpleNamespace(CREATE_POST="CREATE_POST"),
        _shutdown_event=None, resolve_simulation_start_hour=lambda _: 9,
        due_scheduled_events=lambda *args: [],
        get_active_agents_for_round=lambda *args: [],
        inject_agent_forecast_memory=lambda *args: None,
        record_actions_to_short_memory=lambda *args: None,
        update_memory_summaries=lambda *args: None,
    )
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(SCRIPTS_DIR / "run_parallel_simulation.py"), "exec"), namespace)
    logger = PlatformActionLogger("twitter", str(tmp_path))
    asyncio.run(
        namespace["run_twitter_simulation"](
            {"time_config": {"total_simulation_hours": 1, "minutes_per_round": 60}},
            str(tmp_path),
            logger,
            max_rounds=1,
        )
    )

    assert len(created_platforms) == 1
    assert created_platforms[0]["recsys_type"] == "random"
    assert isinstance(captured_make_kwargs[0]["platform"], FakePlatform)

    # Standalone run_twitter_simulation.py must also configure Platform(..., recsys_type="random")
    standalone_tree = ast.parse((SCRIPTS_DIR / "run_twitter_simulation.py").read_text())
    platform_recsys_values = [
        kw.value.value
        for node in ast.walk(standalone_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Platform"
        for kw in node.keywords
        if kw.arg == "recsys_type" and isinstance(kw.value, ast.Constant)
    ]
    assert platform_recsys_values == ["random"]


def test_oasis_platform_random_recsys_update_rec_table_avoids_keyerror_and_torch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    platform_mod = pytest.importorskip("oasis.social_platform.platform")
    from oasis.social_platform.channel import Channel
    import oasis.social_platform.recsys as oasis_recsys
    from oasis.social_platform.typing import RecsysType

    monkeypatch.setattr(
        oasis_recsys,
        "get_recsys_model",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("get_recsys_model must not be called for random recsys")
        ),
    )
    monkeypatch.setattr(
        platform_mod,
        "rec_sys_personalized_with_trace",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("rec_sys_personalized_with_trace must not be called for random recsys")
        ),
    )

    db_path = str(tmp_path / "twitter_random_smoke.db")
    platform = platform_mod.Platform(
        db_path=db_path,
        channel=Channel(),
        recsys_type="random",
        refresh_rec_post_count=2,
        max_rec_post_len=2,
        following_post_count=3,
    )
    try:
        assert platform.recsys_type == RecsysType.RANDOM

        async def _exercise():
            await platform.sign_up(0, ("riders", "Riders Coalition", "Transit advocates"))
            await platform.sign_up(1, ("commuters", "Commuter Alliance", "Daily commuters"))
            await platform.create_post(0, "First post on congestion toll")
            await platform.create_post(1, "Second post on commuter costs")
            await platform.create_post(0, "Third post on bus reliability")
            # Traces in OASIS do not have a post_id column; include an explicit
            # non-post trace too to prove update_rec_table never hits KeyError('post_id').
            platform.pl_utils._record_trace(1, "do_nothing", {}, 0)
            await platform.update_rec_table()

        asyncio.run(_exercise())

        trace_cols = [row[1] for row in platform.db_cursor.execute("PRAGMA table_info(trace)").fetchall()]
        assert "post_id" not in trace_cols
        rec_rows = platform.db_cursor.execute("SELECT user_id, post_id FROM rec ORDER BY user_id, post_id").fetchall()
        assert len(rec_rows) == 4  # 2 users x max_rec_post_len=2
        assert {post_id for _, post_id in rec_rows}.issubset({1, 2, 3})
    finally:
        platform.db_cursor.close()
        platform.db.close()


def test_fast_sim_runner_e2e_writes_valid_actions_sqlite_run_state_and_activity(tmp_path):
    sim_dir = tmp_path / "sim_fast_e2e"
    sim_dir.mkdir(parents=True)

    (sim_dir / "twitter_profiles.csv").write_text(
        "user_id,name,username,user_char,description\n"
        "0,Riders Coalition,riders_1,Forecast role: advocate. Supports the $12 peak toll.,Transit riders group\n"
        "1,Commuter Alliance,commuter_2,Forecast role: opponent. Opposes the $12 peak toll.,Outer-borough commuters\n"
        "2,MTA,mta_3,Forecast role: agency. Operates regional transit.,Transit agency\n",
        encoding="utf-8",
    )

    config = {
        "simulation_id": "sim_fast_e2e",
        "runtime_mode": "fast",
        "simulation_requirement": "Evaluate stakeholder responses to the $12 peak toll.",
        "prediction_target": {"question": "Will the $12 peak toll survive pushback?"},
        "time_config": {
            "total_simulation_hours": 2,
            "minutes_per_round": 60,
            "agents_per_hour_min": 2,
            "agents_per_hour_max": 3,
            "peak_hours": [9, 10, 11],
            "work_hours": [9, 10, 11, 12],
            "off_peak_hours": [0, 1, 2, 3, 4, 5],
        },
        "prediction_settings": {
            "runtime_mode": "fast",
            "report_depth": "fast",
            "active_agents_per_round": 3,
            "max_rounds": 2,
        },
        "agent_configs": [
            {"agent_id": 0, "entity_name": "Riders Coalition", "entity_type": "Organization", "active_hours": [9, 10, 11], "stance": "supportive", "sentiment_bias": 0.7, "influence_weight": 1.2},
            {"agent_id": 1, "entity_name": "Commuter Alliance", "entity_type": "Organization", "active_hours": [9, 10, 11], "stance": "opposing", "sentiment_bias": -0.7, "influence_weight": 1.2},
            {"agent_id": 2, "entity_name": "MTA", "entity_type": "TransitAgency", "active_hours": [9, 10, 11], "stance": "neutral", "sentiment_bias": 0.0, "influence_weight": 2.0},
        ],
        "event_config": {
            "initial_posts": [
                {"poster_agent_id": 2, "content": "MTA releases year-one congestion relief figures."},
            ],
            "scheduled_events": [
                {"round": 2, "hour": 10, "event_type": "hearing", "title": "Hearing", "content": "Regional board opens public comment.", "poster_agent_id": 2},
            ],
        },
    }

    ctx_var: ContextVar[str] = ContextVar("fast_sim_scope", default="unset")
    seen_scopes = []
    call_counter = [0]
    counter_lock = threading.Lock()

    class FakeFastSimLLM:
        def chat_json(self, messages, **kwargs):
            seen_scopes.append(ctx_var.get())
            with counter_lock:
                call_counter[0] += 1
                idx = call_counter[0]
            if idx % 3 == 0:
                return {
                    "action": "QUOTE_POST",
                    "content": f"Quoting feed update #{idx} with our stakeholder position.",
                    "target_post_id": 1,
                }
            if idx % 4 == 0:
                return {"action": "LIKE_POST", "target_post_id": 1}
            return {
                "action": "CREATE_POST",
                "content": f"Grounded forecast response #{idx} on the $12 peak toll.",
                "target_post_id": None,
            }

    state = SimulationRunState(
        simulation_id="sim_fast_e2e",
        runner_status=RunnerStatus.RUNNING,
        total_rounds=2,
        total_simulation_hours=2,
        minutes_per_round=60,
        twitter_running=True,
        started_at=datetime.now().isoformat(),
    )

    token = ctx_var.set("wf_fast_sim_ok")
    try:
        summary = run_fast_twitter_simulation(
            simulation_dir=str(sim_dir),
            config=config,
            llm_client=FakeFastSimLLM(),
            max_rounds=2,
            state=state,
        )
    finally:
        ctx_var.reset(token)

    assert summary["completed_rounds"] == 2
    assert summary["stopped"] is False
    assert state.runner_status == RunnerStatus.COMPLETED
    assert state.twitter_completed is True
    assert state.current_round == 2
    assert all(scope == "wf_fast_sim_ok" for scope in seen_scopes)
    assert len(seen_scopes) == 6  # 3 agents x 2 rounds in parallel!

    # Verify run_state.json schema
    run_state_disk = json.loads((sim_dir / "run_state.json").read_text(encoding="utf-8"))
    assert run_state_disk["runner_status"] == "completed"
    assert run_state_disk["twitter_completed"] is True
    assert run_state_disk["current_round"] == 2

    # Verify twitter_simulation.db tables (user, post, trace)
    with sqlite3.connect(sim_dir / "twitter_simulation.db") as conn:
        users = conn.execute("SELECT user_id, agent_id, name FROM user ORDER BY user_id").fetchall()
        posts = conn.execute("SELECT post_id, user_id, content, quote_content FROM post").fetchall()
        traces = conn.execute("SELECT rowid, user_id, action, info FROM trace").fetchall()
    assert len(users) == 3
    assert len(posts) >= 5  # initial + scheduled + model posts/quotes
    assert len(traces) >= 8

    # Verify twitter/actions.jsonl & ActivityAccounting
    rows = read_activity(sim_dir)
    activity = summarize_activity(rows)
    assert activity["activity_outcome"] == "responses_recorded"
    assert activity["initial_posts"] == 1
    assert activity["scheduled_posts"] == 1
    assert activity["model_actions"] == 6
    assert activity["autonomous_written_responses"] >= 4
    assert activity["unknown_origin_actions"] == 0


def test_simulation_runner_routes_fast_twitter_passes_no_wait_and_preserves_completed(tmp_path, monkeypatch):
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    for attr in ("_run_states", "_processes", "_fast_stop_events", "_stdout_files", "_stderr_files", "_graph_memory_enabled", "_monitor_threads"):
        monkeypatch.setattr(SimulationRunner, attr, {})
    monkeypatch.setattr(SimulationRunner, "_repository", None)

    # 1. Fast mode + twitter + <= 15 agents routes to fast_sim_runner (0 subprocess spawns)
    fast_dir = tmp_path / "sim_fast_route"
    fast_dir.mkdir()
    (fast_dir / "simulation_config.json").write_text(json.dumps({
        "runtime_mode": "fast",
        "report_depth": "fast",
        "time_config": {"total_simulation_hours": 1, "minutes_per_round": 60},
        "agent_configs": [{"agent_id": 0, "entity_name": "Agent 0", "active_hours": [9, 10]}],
    }))
    fast_called = []
    monkeypatch.setattr(
        "app.services.fast_sim_runner.run_fast_twitter_simulation",
        lambda **kwargs: fast_called.append(kwargs) or {"completed_rounds": 1, "total_rounds": 1, "total_actions": 1, "stopped": False},
    )
    monkeypatch.setattr(
        "app.services.simulation_runner.subprocess.Popen",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Subprocess must not spawn for fast twitter <= 15 agents")),
    )
    fast_state = SimulationRunner.start_simulation("sim_fast_route", platform="twitter", max_rounds=1)
    SimulationRunner._monitor_threads["sim_fast_route"].join(timeout=5)
    assert fast_state.execution.get("runner_engine") == "fast_in_process"
    assert len(fast_called) == 1

    # 2. Fast mode on parallel platform uses OASIS subprocess WITH --no-wait
    par_dir = tmp_path / "sim_fast_parallel"
    par_dir.mkdir()
    (par_dir / "simulation_config.json").write_text(json.dumps({
        "runtime_mode": "fast",
        "report_depth": "fast",
        "time_config": {"total_simulation_hours": 1, "minutes_per_round": 60},
        "agent_configs": [{"agent_id": 0, "entity_name": "Agent 0"}],
    }))
    launched_cmds = []
    monkeypatch.setattr(SimulationRunner, "_monitor_simulation", lambda *args: None)
    monkeypatch.setattr(
        "app.services.simulation_runner.subprocess.Popen",
        lambda cmd, **kwargs: launched_cmds.append(cmd) or SimpleNamespace(pid=43210),
    )
    try:
        SimulationRunner.start_simulation("sim_fast_parallel", platform="parallel", max_rounds=1)
        assert "--no-wait" in launched_cmds[0]
    finally:
        for fh in SimulationRunner._stdout_files.values():
            fh.close()

    # 3. Monitor never overwrites COMPLETED simulation when WorkflowHalt closes wait-mode
    comp_dir = tmp_path / "sim_wait_completed"
    (comp_dir / "twitter").mkdir(parents=True)
    (comp_dir / "twitter" / "actions.jsonl").write_text(
        json.dumps({"round": 1, "event_type": "round_end", "actions_count": 1, "simulated_hours": 1}) + "\n"
        + json.dumps({"event_type": "simulation_end", "platform": "twitter", "total_rounds": 1, "total_actions": 1}) + "\n",
        encoding="utf-8",
    )
    terminated = []
    poll_state = {"alive": True}

    class FakeWaitProcess:
        pid = 99999
        returncode = -15

        def poll(self):
            return None if poll_state["alive"] else -15

    fake_proc = FakeWaitProcess()
    monkeypatch.setattr(SimulationRunner, "_terminate_process", lambda proc, sid: (terminated.append(sid), poll_state.update(alive=False)))
    monkeypatch.setattr(SimulationRunner, "_save_run_state", lambda s: None)
    monkeypatch.setattr(
        "app.services.simulation_runner.current_scope",
        lambda: SimpleNamespace(
            workflow_id="wf_expire",
            checkpoint=lambda: (_ for _ in ()).throw(WorkflowHalt("runtime_limit", "wf_expire")),
        ),
    )

    # Restore real _monitor_simulation for this assertion
    monkeypatch.undo()
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(SimulationRunner, "_processes", {"sim_wait_completed": fake_proc})
    monkeypatch.setattr(SimulationRunner, "_graph_memory_enabled", {})
    monkeypatch.setattr(SimulationRunner, "_action_queues", {})
    monkeypatch.setattr(SimulationRunner, "_stdout_files", {})
    monkeypatch.setattr(SimulationRunner, "_stderr_files", {})
    monkeypatch.setattr(SimulationRunner, "_save_run_state", lambda s: None)
    monkeypatch.setattr(SimulationRunner, "_terminate_process", lambda proc, sid: (terminated.append(sid), poll_state.update(alive=False)))
    monkeypatch.setattr(
        "app.services.simulation_runner.current_scope",
        lambda: SimpleNamespace(
            workflow_id="wf_expire",
            checkpoint=lambda: (_ for _ in ()).throw(WorkflowHalt("runtime_limit", "wf_expire")),
        ),
    )

    wait_state = SimulationRunState(
        simulation_id="sim_wait_completed",
        runner_status=RunnerStatus.RUNNING,
        total_rounds=1,
        twitter_running=True,
    )
    SimulationRunner._monitor_simulation("sim_wait_completed", fake_proc, wait_state)
    assert wait_state.runner_status == RunnerStatus.COMPLETED
    assert wait_state.error is None
    assert terminated == ["sim_wait_completed"]


def test_fast_runner_triggers_for_explicit_runtime_mode_or_report_depth_and_start_api(tmp_path, monkeypatch):
    base_agents = [{"agent_id": i, "entity_name": f"Agent {i}", "active_hours": [9, 10]} for i in range(5)]

    # 1. Direct helper checks
    standard_cfg = {
        "report_depth": "standard",
        "prediction_settings": {"report_depth": "standard", "platform": "twitter"},
        "agent_configs": base_agents,
    }
    depth_fast_cfg = {
        "report_depth": "fast",
        "prediction_settings": {"report_depth": "fast", "platform": "twitter"},
        "agent_configs": base_agents,
    }
    nested_depth_fast_cfg = {
        "prediction_settings": {"report_depth": "fast", "platform": "twitter"},
        "agent_configs": base_agents,
    }

    assert SimulationRunner._should_use_fast_runner(standard_cfg, "twitter") is False
    assert SimulationRunner._should_use_fast_runner(standard_cfg, "twitter", runtime_mode="fast") is True
    assert SimulationRunner._should_use_no_wait(standard_cfg, runtime_mode="fast") is True
    assert SimulationRunner._should_use_fast_runner(depth_fast_cfg, "twitter") is True
    assert SimulationRunner._should_use_fast_runner(depth_fast_cfg, "twitter", runtime_mode="realistic") is False
    assert SimulationRunner._should_use_no_wait(depth_fast_cfg, runtime_mode="realistic") is False
    assert SimulationRunner._should_use_fast_runner(nested_depth_fast_cfg, "twitter") is True
    assert SimulationRunner._should_use_fast_runner(depth_fast_cfg, "parallel", runtime_mode="fast") is False
    assert SimulationRunner._should_use_fast_runner(
        {**depth_fast_cfg, "economy": {"enabled": True}}, "twitter", runtime_mode="fast"
    ) is False
    assert SimulationRunner._should_use_fast_runner(
        {**depth_fast_cfg, "agent_configs": [{"agent_id": i} for i in range(16)]},
        "twitter",
        runtime_mode="fast",
    ) is False

    # 2. SimulationRunner.start_simulation routes to fast_sim_runner on explicit runtime_mode="fast"
    #    OR report_depth="fast" in simulation_config.json (0 OASIS subprocess spawns)
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(tmp_path))
    for attr in ("_run_states", "_processes", "_fast_stop_events", "_stdout_files", "_stderr_files", "_graph_memory_enabled", "_monitor_threads"):
        monkeypatch.setattr(SimulationRunner, attr, {})
    monkeypatch.setattr(SimulationRunner, "_repository", None)

    fast_calls = []
    monkeypatch.setattr(
        "app.services.fast_sim_runner.run_fast_twitter_simulation",
        lambda **kwargs: fast_calls.append(kwargs) or {"completed_rounds": 1, "total_rounds": 1, "total_actions": 1, "stopped": False},
    )
    monkeypatch.setattr(
        "app.services.simulation_runner.subprocess.Popen",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("OASIS subprocess must not spawn in fast mode")),
    )

    sim_runtime = tmp_path / "sim_runtime_arg"
    sim_runtime.mkdir()
    (sim_runtime / "simulation_config.json").write_text(json.dumps({
        **standard_cfg,
        "time_config": {"total_simulation_hours": 1, "minutes_per_round": 60},
    }))
    state_runtime = SimulationRunner.start_simulation(
        "sim_runtime_arg", platform="twitter", max_rounds=1, runtime_mode="fast"
    )
    SimulationRunner._monitor_threads["sim_runtime_arg"].join(timeout=5)
    assert state_runtime.execution.get("runner_engine") == "fast_in_process"
    assert json.loads((sim_runtime / "simulation_config.json").read_text())["runtime_mode"] == "fast"

    sim_depth = tmp_path / "sim_depth_fast"
    sim_depth.mkdir()
    (sim_depth / "simulation_config.json").write_text(json.dumps({
        **nested_depth_fast_cfg,
        "time_config": {"total_simulation_hours": 1, "minutes_per_round": 60},
    }))
    state_depth = SimulationRunner.start_simulation("sim_depth_fast", platform="twitter", max_rounds=1)
    SimulationRunner._monitor_threads["sim_depth_fast"].join(timeout=5)
    assert state_depth.execution.get("runner_engine") == "fast_in_process"
    assert len(fast_calls) == 2

    # 3. POST /api/simulation/start forwards runtime_mode to SimulationRunner.start_simulation
    from flask import Flask
    from app.api.simulation import simulation_bp

    api_sim_dir = tmp_path / "sim_api_fast"
    api_sim_dir.mkdir()
    (api_sim_dir / "simulation_config.json").write_text(json.dumps({
        "economy": {"enabled": False},
    }))
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(tmp_path))

    fake_state = SimpleNamespace(
        simulation_id="sim_api_fast",
        project_id="proj_1",
        graph_id="graph_1",
        status=SimulationStatus.READY,
        prediction_settings={"platform": "twitter", "report_depth": "fast"},
        memory_mode="off",
    )
    monkeypatch.setattr(SimulationManager, "get_simulation", lambda self, sid: fake_state if sid == "sim_api_fast" else None)
    monkeypatch.setattr(SimulationManager, "_save_simulation_state", lambda self, st: None)

    forwarded = []
    def _fake_start(**kwargs):
        forwarded.append(kwargs)
        return SimulationRunState(
            simulation_id=kwargs["simulation_id"],
            runner_status=RunnerStatus.RUNNING,
            total_rounds=2,
            twitter_running=True,
            execution={"runner_engine": "fast_in_process"},
        )

    monkeypatch.setattr(SimulationRunner, "start_simulation", classmethod(lambda cls, **kwargs: _fake_start(**kwargs)))

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    resp = app.test_client().post(
        "/api/simulation/start",
        json={
            "simulation_id": "sim_api_fast",
            "platform": "twitter",
            "runtime_mode": "fast",
            "max_rounds": 2,
        },
    )
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["success"] is True
    assert body["data"]["runtime_mode"] == "fast"
    assert len(forwarded) == 1
    assert forwarded[0]["runtime_mode"] == "fast"
    assert forwarded[0]["platform"] == "twitter"


def test_small_doc_compact_ontology_and_single_pass_graph_build_preserves_provenance(tmp_path, monkeypatch):
    # 1. Compact ontology limits for small docs <= 4500 chars
    class VerboseOntologyLLM:
        def chat_json(self, messages, **kwargs):
            return {
                "entity_types": [{"name": f"Type{i}", "description": f"Desc {i}"} for i in range(9)],
                "edge_types": [{"name": f"REL_{i}", "description": f"Rel {i}"} for i in range(9)],
                "analysis_summary": "Compact summary.",
            }

    gen = OntologyGenerator(llm_client=VerboseOntologyLLM())
    compact_onto = gen.generate(["Short doc with MTA and Riders Coalition."], "Analyze toll")
    assert len(compact_onto["entity_types"]) <= 6
    assert len(compact_onto["edge_types"]) <= 6
    names = {e["name"] for e in compact_onto["entity_types"]}
    assert {"Person", "Organization"}.issubset(names)

    # 2. Single-pass API flow: 1 LLM call in /ontology/generate + 0 NER calls in /build
    uploads_dir = tmp_path / "uploads"
    projects_dir = uploads_dir / "projects"
    cases_dir = uploads_dir / "cases"
    for d in (uploads_dir, projects_dir, cases_dir):
        d.mkdir(parents=True, exist_ok=True)

    saved_proj_repo = ProjectManager._repository
    saved_case_repo = CaseManager._repository
    saved_task_repo = TaskManager._repository
    saved_task_runtime = TaskManager._runtime
    saved_sim_repo = SimulationRunner._repository

    monkeypatch.setattr(Config, "STARTUP_STATUS_CHECK", False)
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_DB_PATH", str(tmp_path / "graph.db"))
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "CONTROL_DB_PATH", str(tmp_path / "crowdlens.db"))
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads_dir))
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "synthetic")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "synthetic-single-pass")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr(CaseManager, "CASES_DIR", str(cases_dir))
    monkeypatch.setattr(TaskManager, "_runtime", None)

    single_pass_calls = []

    class FakeSinglePassLLM:
        def chat_json(self, messages, **kwargs):
            single_pass_calls.append(messages)
            return {
                "entity_types": [
                    {"name": "TransitAgency", "description": "Regional transit operator"},
                    {"name": "Person", "description": "Individual person"},
                    {"name": "Organization", "description": "Advocacy group"},
                ],
                "edge_types": [
                    {"name": "SUPPORTS", "description": "Supports a policy"},
                ],
                "analysis_summary": "MTA and Riders Coalition toll review.",
                "entities": [
                    {"name": "MTA", "type": "TransitAgency", "attributes": {}},
                    {"name": "Riders Coalition", "type": "Organization", "attributes": {}},
                    {"name": "Hallucinated Ghost Entity", "type": "Organization", "attributes": {}},
                ],
                "relations": [
                    {
                        "source": "Riders Coalition",
                        "target": "MTA",
                        "type": "SUPPORTS",
                        "fact": "Riders Coalition supports MTA advancing the $12 peak toll.",
                    }
                ],
            }

    monkeypatch.setattr("app.api.graph.NERExtractor", lambda: NERExtractor(llm_client=FakeSinglePassLLM()))

    class SinglePassConfig(Config):
        TESTING = True
        GRAPH_BACKEND = "sqlite"
        GRAPH_DB_PATH = str(tmp_path / "graph.db")
        EMBEDDING_PROVIDER = "none"
        CONTROL_DB_PATH = str(tmp_path / "crowdlens.db")
        UPLOAD_FOLDER = str(uploads_dir)
        AUTH_MODE = "local"
        NEO4J_URI = ""
        NEO4J_PASSWORD = ""

    app = create_app(SinglePassConfig)
    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    storage._ner = SimpleNamespace(
        extract=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("NER extract must not run when single_pass is reused")),
        extract_batch=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("NER extract_batch must not run when single_pass is reused")),
    )

    try:
        import hashlib

        client = app.test_client()
        doc_bytes = b"Riders Coalition supports MTA advancing the $12 peak toll."
        requirement = "Evaluate toll reactions."
        packet = {
            "files": [{"name": "short-brief.md", "sha256": hashlib.sha256(doc_bytes).hexdigest()}],
            "requirement": requirement,
            "urls": [],
        }
        auth_resp = client.post(
            "/api/execution/authorize",
            json={
                "provider": Config.LLM_DEFAULT_PROVIDER,
                "model": Config.LLM_MODEL_NAME,
                "request_key": "single-pass-auth",
                "input_description": "Single pass test",
                "input_fingerprint": hashlib.sha256(
                    json.dumps(packet, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                ).hexdigest(),
                "max_requests": 10,
                "max_seconds": 120,
                "confirmed": True,
            },
        )
        assert auth_resp.status_code == 201, auth_resp.get_json()
        workflow_id = auth_resp.get_json()["data"]["workflow_id"]

        onto_resp = client.post(
            "/api/graph/ontology/generate",
            data={
                "files": (io.BytesIO(doc_bytes), "short-brief.md"),
                "simulation_requirement": requirement,
                "project_name": "Single Pass Project",
                "build_preset": "fast_scan",
                "single_pass": "true",
                "workflow_id": workflow_id,
            },
            content_type="multipart/form-data",
        )
        assert onto_resp.status_code == 200, onto_resp.get_json()
        onto_data = onto_resp.get_json()["data"]
        assert onto_data["profile"]["single_pass"] is True
        assert len(single_pass_calls) == 1

        build_resp = client.post(
            "/api/graph/build",
            json={"project_id": onto_data["project_id"], "graph_name": "Single Pass Graph"},
        )
        assert build_resp.status_code == 200, build_resp.get_json()
        task_id = build_resp.get_json()["data"]["task_id"]

        deadline = time.monotonic() + 10.0
        task_data = None
        while time.monotonic() < deadline:
            poll = client.get(f"/api/graph/task/{task_id}").get_json()["data"]
            if poll["status"] in {"completed", "failed"}:
                task_data = poll
                break
            time.sleep(0.02)

        assert task_data is not None and task_data["status"] == "completed", task_data
        result = task_data["result"]
        assert result["profile"].get("single_pass_reused") is True
        assert len(result["profile"]["per_document"]) == 1
        assert result["node_count"] == 2  # Hallucinated Ghost Entity filtered out!
        assert result["edge_count"] == 1

        scope = {
            "graph_id": result["graph_id"],
            "case_id": onto_data["case_id"],
            "case_version_id": onto_data["case_version_id"],
        }
        chunks = storage.get_source_chunks(**scope)
        assert len(chunks) == 1
        assert chunks[0]["origin"] == "source_document"
        assert chunks[0]["document_id"] == onto_data["documents"][0]["document_id"]
    finally:
        runtime = TaskManager._runtime
        if runtime is not None:
            runtime.close()
        TaskManager._runtime = saved_task_runtime
        ProjectManager.configure_repository(saved_proj_repo)
        CaseManager.configure_repository(saved_case_repo)
        TaskManager.configure_repository(saved_task_repo)
        SimulationRunner.configure_repository(saved_sim_repo)
