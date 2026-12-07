"""Regression tests for initial_posts attribution, manual action list accumulation,
synchronous GENERATING status on report resume, and BytesIO diagnostics export.
"""

from __future__ import annotations

import ast
import asyncio
from contextlib import nullcontext
import json
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from app.api import report_bp, simulation_bp
from app.services.report_agent import (
    Report,
    ReportManager,
    ReportOutline,
    ReportSection,
    ReportStatus,
    _GROUNDING_CORRECTION_FAILED,
)
from app.services.simulation_config_generator import (
    AgentActivityConfig,
    EventConfig,
    SimulationConfigGenerator,
)
from app.services.simulation_runner import SimulationRunner


def _make_mta_agents() -> list[AgentActivityConfig]:
    return [
        AgentActivityConfig(
            agent_id=0, entity_uuid="u0",
            entity_name="Commercial Delivery & Trucking Association",
            entity_type="AdvocacyOrganization", influence_weight=0.74,
        ),
        AgentActivityConfig(
            agent_id=1, entity_uuid="u1",
            entity_name="Manhattan Small Business & Restaurant Guild",
            entity_type="AdvocacyOrganization", influence_weight=0.68,
        ),
        AgentActivityConfig(
            agent_id=2, entity_uuid="u2",
            entity_name="MTA",
            entity_type="TransitAgency", influence_weight=0.95,
        ),
        AgentActivityConfig(
            agent_id=3, entity_uuid="u3",
            entity_name="New Jersey & Outer-Borough Commuter Alliance",
            entity_type="AdvocacyOrganization", influence_weight=0.78,
        ),
        AgentActivityConfig(
            agent_id=4, entity_uuid="u4",
            entity_name="NYC Taxi & Rideshare Drivers Union",
            entity_type="AdvocacyOrganization", influence_weight=0.82,
        ),
    ]


def test_assign_initial_post_agents_matches_entity_names_and_rotates_fallback():
    gen = object.__new__(SimulationConfigGenerator)
    agents = _make_mta_agents()

    event_config = EventConfig(
        initial_posts=[
            {"poster_type": "TransitAgency", "content": "MTA confirms the statutory $12 peak toll advances."},
            {"poster_type": "New Jersey & Outer-Borough Commuter Alliance", "content": "Our objection is on the record."},
            {"poster_type": "Commercial Delivery & Trucking Association", "content": "Warning to freight members."},
            {"poster_type": "Manhattan Small Business & Restaurant Guild", "content": "Our position is conditional."},
            {"poster_type": "NYC Taxi & Rideshare Drivers Union", "content": "Members: the $12 toll stacks on trip fees."},
        ],
        scheduled_events=[
            {"poster_name": "NYC Taxi & Rideshare Drivers Union", "poster_type": "AdvocacyOrganization", "content": "Driver rally notice."},
            {"poster_type": "NJ Commuter Alliance", "content": "Suburban rail demand."},
            {"poster_type": "AdvocacyOrganization", "content": "Commercial Delivery & Trucking Association urges MTA to publish freight data."},
            {"poster_type": "AdvocacyOrganization", "content": "We urge the MTA to pause the toll until credits arrive."},
            {"poster_type": "UnmatchedRoleA", "content": "Unattributed bulletin 1."},
            {"poster_type": "UnmatchedRoleB", "content": "Unattributed bulletin 2."},
            {"poster_type": "UnmatchedRoleC", "content": "Unattributed bulletin 3."},
        ],
    )

    assigned = gen._assign_initial_post_agents(event_config, agents)

    # All 5 initial posts map cleanly to their exact stakeholder instead of all pinning to MTA (agent 2)
    assert [p["poster_agent_id"] for p in assigned.initial_posts] == [2, 3, 0, 1, 4]

    # Scheduled events cover explicit poster_name, unambiguous token overlap, type-scoped content
    # mention, non-hijacked AdvocacyOrganization fallback, and influence-sorted round-robin fallback.
    sched_ids = [e["poster_agent_id"] for e in assigned.scheduled_events]
    assert sched_ids[0] == 4  # explicit poster_name
    assert sched_ids[1] == 3  # unambiguous token match ("Commuter")
    assert sched_ids[2] == 0  # type-scoped content match (Commercial Delivery, not MTA)
    assert sched_ids[3] in {0, 1, 3, 4}  # AdvocacyOrganization type match, not hijacked by mid-sentence MTA
    assert sched_ids[4:7] == [2, 4, 3]  # round-robin by influence_weight (0.95, 0.82, 0.78), not [2, 2, 2]


def test_event_config_prompt_includes_optional_poster_name():
    gen = object.__new__(SimulationConfigGenerator)
    captured = {}

    def fake_call(prompt, system_prompt):
        captured["prompt"] = prompt
        return {"hot_topics": [], "narrative_direction": "", "initial_posts": [], "scheduled_events": []}

    gen._call_llm_with_retry = fake_call
    gen._generate_event_config("context", "requirement", [], {"forecast_mode": "general"})
    assert "poster_name" in captured["prompt"]


@pytest.mark.parametrize("platform", ["twitter", "reddit"])
def test_parallel_runner_accumulates_multiple_manual_actions_for_same_agent(tmp_path, monkeypatch, platform):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    from action_logger import PlatformActionLogger

    (tmp_path / f'{platform}_profiles.{"csv" if platform == "twitter" else "json"}').write_text("fixture")

    class Agent:
        name = "MTA"

    agent = Agent()
    graph = SimpleNamespace(get_agent=lambda _: agent, get_agents=lambda: [(2, agent)])

    class Manual:
        def __init__(self, action_type, action_args):
            self.action_type = action_type
            self.action_args = action_args

    class ModelAction:
        pass

    step_calls = []
    db_path = str(tmp_path / f"{platform}_simulation.db")

    class Environment:
        agent_graph = graph

        async def reset(self):
            with sqlite3.connect(db_path) as db:
                db.execute("CREATE TABLE trace(user_id INTEGER, action TEXT, info TEXT)")

        async def step(self, actions):
            step_calls.append(actions)
            with sqlite3.connect(db_path) as db:
                for action in actions.values():
                    for item in (action if isinstance(action, list) else [action]):
                        rowid = db.execute("SELECT COUNT(*) FROM trace").fetchone()[0] + 1
                        content = item.action_args["content"] if isinstance(item, Manual) else "Model reply"
                        db.execute(
                            "INSERT INTO trace VALUES(2, ?, ?)",
                            ("create_post", json.dumps({"content": content, "post_id": rowid})),
                        )

    async def generate(**kwargs):
        return graph

    tree = ast.parse((scripts / "run_parallel_simulation.py").read_text())
    selected = [
        node for node in tree.body
        if getattr(node, "name", "") in {"PlatformSimulation", "fetch_new_actions_from_db", f"run_{platform}_simulation"}
    ]
    namespace = dict(
        os=os, json=json, sqlite3=sqlite3, datetime=datetime,
        Dict=dict, Any=object, List=list, Tuple=tuple, Optional=__import__("typing").Optional,
        PlatformActionLogger=PlatformActionLogger, SimulationLogManager=object,
        EconomyTickCoordinator=object, FILTERED_ACTIONS=set(), ACTION_TYPE_MAP={"create_post": "CREATE_POST"},
        _enrich_action_context=lambda *args: None, create_model=lambda *args, **kw: None,
        generate_twitter_agent_graph=generate, generate_reddit_agent_graph=generate,
        bind_agent_database=lambda g, p: None,
        TWITTER_ACTIONS=[], REDDIT_ACTIONS=[], get_agent_names_from_config=lambda _: {2: "MTA"},
        oasis=SimpleNamespace(
            make=lambda **kw: Environment(),
            DefaultPlatformType=SimpleNamespace(TWITTER="twitter", REDDIT="reddit"),
        ),
        ManualAction=Manual, LLMAction=ModelAction, ActionType=SimpleNamespace(CREATE_POST="CREATE_POST"),
        _shutdown_event=None, resolve_simulation_start_hour=lambda _: 0,
        due_scheduled_events=lambda *args: [
            {"poster_agent_id": 2, "content": "Scheduled 1", "title": "S1"},
            {"poster_agent_id": 2, "content": "Scheduled 2", "title": "S2"},
        ],
        get_active_agents_for_round=lambda *args: [],
        inject_agent_forecast_memory=lambda *args: None,
        record_actions_to_short_memory=lambda *args: None,
        update_memory_summaries=lambda *args: None,
    )
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(scripts / "run_parallel_simulation.py"), "exec"), namespace)

    logger = PlatformActionLogger(platform, str(tmp_path))
    config = {
        "time_config": {"total_simulation_hours": 1, "minutes_per_round": 60},
        "event_config": {
            "initial_posts": [
                {"poster_agent_id": 2, "content": "Initial 1"},
                {"poster_agent_id": 2, "content": "Initial 2"},
                {"poster_agent_id": 2, "content": "Initial 3"},
            ]
        },
    }
    asyncio.run(namespace[f"run_{platform}_simulation"](config, str(tmp_path), logger, max_rounds=1))

    assert len(step_calls) == 2
    assert isinstance(step_calls[0][agent], list)
    assert [m.action_args["content"] for m in step_calls[0][agent]] == ["Initial 1", "Initial 2", "Initial 3"]
    assert isinstance(step_calls[1][agent], list)
    assert [m.action_args["content"] for m in step_calls[1][agent]] == ["Scheduled 1", "Scheduled 2"]

    rows = [json.loads(line) for line in (tmp_path / platform / "actions.jsonl").read_text().splitlines()]
    init_contents = [r["action_args"]["content"] for r in rows if r.get("origin") == "initial_post"]
    sched_contents = [
        r["action_args"]["content"]
        for r in rows
        if r.get("origin") == "scheduled_event" and r.get("action_type") == "CREATE_POST"
    ]
    assert init_contents == ["Initial 1", "Initial 2", "Initial 3"]
    assert sched_contents == ["Scheduled 1", "Scheduled 2"]


@pytest.mark.parametrize("script_name", ["run_twitter_simulation.py", "run_reddit_simulation.py"])
def test_standalone_runner_add_manual_action_helper_preserves_all_actions(script_name):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    tree = ast.parse((scripts / script_name).read_text())
    fn_nodes = [node for node in tree.body if getattr(node, "name", "") == "_add_manual_action"]
    assert len(fn_nodes) == 1
    ns = {"Dict": dict, "Any": object}
    exec(compile(ast.Module(body=fn_nodes, type_ignores=[]), script_name, "exec"), ns)
    add_action = ns["_add_manual_action"]

    actions = {}
    add_action(actions, "agent_2", "post_1")
    add_action(actions, "agent_2", "post_2")
    add_action(actions, "agent_2", "post_3")
    assert actions["agent_2"] == ["post_1", "post_2", "post_3"]


def test_resume_report_persists_generating_status_synchronously_before_worker_starts(tmp_path, monkeypatch):
    from app.models.task import TaskManager

    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(tmp_path / "reports"))
    report = Report(
        report_id="report_sync_resume",
        simulation_id="sim_sync",
        graph_id="graph_sync",
        simulation_requirement="Evaluate toll impact",
        status=ReportStatus.FAILED,
        error=_GROUNDING_CORRECTION_FAILED,
        report_mode="legal_case",
        outline=ReportOutline(
            title="Test Report",
            summary="Summary",
            sections=[ReportSection(title="Section 1", description="Desc")],
        ),
    )
    ReportManager.save_report(report)

    captured_worker = {}

    class StubTaskManager:
        def create_task(self, **kwargs):
            return "task_resume_sync"

        def attempt(self, task_id):
            return SimpleNamespace(bind=nullcontext)

        def update_task(self, *args, **kwargs):
            pass

        def complete_task(self, *args, **kwargs):
            pass

        def fail_task(self, *args, **kwargs):
            pass

        def start_task(self, task_id, fn, *args, **kwargs):
            # Capture worker without executing it yet to inspect synchronous disk state
            captured_worker["fn"] = fn

    received_resume_error = {}

    class StubAgent:
        def __init__(self, **kwargs):
            pass

        def resume_report(self, incoming_report, progress_callback=None):
            received_resume_error["error"] = incoming_report.error
            incoming_report.status = ReportStatus.COMPLETED
            return incoming_report

    monkeypatch.setattr("app.api.report.TaskManager", StubTaskManager)
    monkeypatch.setattr("app.api.report.ReportAgent", StubAgent)
    monkeypatch.setattr("app.api.report.GraphToolsService", lambda **kw: object())

    app = Flask(__name__)
    app.extensions["neo4j_storage"] = object()
    app.register_blueprint(report_bp, url_prefix="/api/report")
    client = app.test_client()

    resp = client.post("/api/report/report_sync_resume/resume", json={})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["status"] == "generating"

    # Before the background worker even starts, GET /api/report/<id> and disk meta.json
    # must already reflect status=generating and error=None (never stale failed).
    persisted = ReportManager.get_report("report_sync_resume")
    assert persisted is not None
    assert persisted.status == ReportStatus.GENERATING
    assert persisted.error is None

    polled = client.get("/api/report/report_sync_resume").get_json()["data"]
    assert polled["status"] == "generating"
    assert polled["error"] is None

    # When the worker runs, legal_case still receives prior_error for correction retry checks.
    captured_worker["fn"]()
    assert received_resume_error["error"] == _GROUNDING_CORRECTION_FAILED


def test_diagnostics_export_streams_bytesio_json_without_creating_temp_files(monkeypatch):
    sample_diagnostics = {
        "simulation_id": "sim_diag_mem",
        "summary": {"actions_count": 4, "useful_actions_count": 3},
        "agents": [{"agent_id": 0, "agent_name": "MTA"}],
    }
    monkeypatch.setattr(
        SimulationRunner,
        "get_run_diagnostics",
        staticmethod(lambda sim_id: sample_diagnostics),
    )

    def forbid_tempfile(*args, **kwargs):
        raise AssertionError("NamedTemporaryFile must not be called for diagnostics export")

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", forbid_tempfile)

    app = Flask(__name__)
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    client = app.test_client()

    resp = client.get("/api/simulation/sim_diag_mem/diagnostics/export")
    assert resp.status_code == 200
    assert resp.mimetype == "application/json"
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    assert "sim_diag_mem-diagnostics.json" in resp.headers.get("Content-Disposition", "")
    assert json.loads(resp.get_data(as_text=True)) == sample_diagnostics
