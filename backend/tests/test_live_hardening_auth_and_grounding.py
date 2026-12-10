"""Focused Slice A regression tests: workflow auth, fingerprints, fast-track scope,
LLM client hardening, JSON-repair retries, ReportAgent deep mode/refs, and dotenv precedence.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
import requests
from flask import Blueprint, Flask, jsonify

from app.api.evidence_proposals import proposal_source_scope
from app.api.execution import GENERATION_ENDPOINTS, install_workflow_controls
from app.api.simulation import _check_simulation_prepared
from app.config import Config
from app.models.case import CaseManager
from app.models.project import ProjectManager
from app.models.task import TaskManager
from app.services.evidence_drafting import EvidenceDraftingService
from app.services.forecasting import load_simulation_config
from app.services.proposal_store import ProposalStore
from app.services.report_agent import (
    Report,
    ReportAgent,
    ReportOutline,
    ReportSection,
    ReportStatus,
)
from app.services.report_grounding import CONTRACT, build_report_grounding
from app.services.simulation_manager import SimulationManager
from app.services.simulation_runner import RunnerStatus, SimulationRunState, SimulationRunner
from app.services.source_fidelity import source_fidelity_issues
from app.services.task_execution import TaskRuntime
from app.services.workflow_execution import WorkflowLedger, current_scope, execution_scope
from app.storage.control_db import ControlDatabase
from app.storage.embedding_service import EmbeddingService
from app.storage.sqlite_graph_storage import SqliteGraphStorage
from app.utils.draft_budget import DraftBudget
from app.utils.llm_client import LLMClient, LLMResponseError, _parse_json_object


def _fingerprint(files, requirement, urls=()):
    normalized_req = requirement.replace("\r\n", "\n").replace("\r", "\n")
    packet = {
        "files": [
            {"name": name, "sha256": hashlib.sha256(content).hexdigest()}
            for name, content in files
        ],
        "requirement": normalized_req,
        "urls": list(urls),
    }
    return hashlib.sha256(
        json.dumps(packet, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


@pytest.fixture
def controlled_app(tmp_path, monkeypatch):
    repository = ControlDatabase(tmp_path / "control.sqlite")
    runtime = TaskRuntime(repository)
    monkeypatch.setattr(TaskManager, "_repository", repository)
    monkeypatch.setattr(TaskManager, "_runtime", runtime)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "synthetic")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "synthetic")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "http://127.0.0.1:1/anthropic")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "JEV_INTERVIEW_MODE", "off")
    monkeypatch.setattr(Config, "JEV_RERANK_MODE", "off")
    monkeypatch.setattr(Config, "JEV_EVIDENCE_MODE", "off")
    monkeypatch.setattr(SimulationRunner, "_processes", {})
    monkeypatch.setattr(SimulationRunner, "_fast_stop_events", {})
    monkeypatch.setattr(SimulationRunner, "_run_states", {})

    app = Flask(__name__)
    app.extensions["control_db"] = repository

    seen = []
    graph = Blueprint("graph", __name__)

    @graph.route("/ontology/generate", methods=["POST"])
    def generate_ontology():
        seen.append(("ontology", current_scope().stage if current_scope() else None))
        payload = {"project_id": "proj_multi"}
        if request_graph := __import__("flask").request.form.get("return_graph_id"):
            payload["graph_id"] = request_graph
        return jsonify(success=True, data=payload)

    @graph.route("/build", methods=["POST"])
    def build_graph():
        seen.append(("build", current_scope().stage if current_scope() else None))
        body = __import__("flask").request.get_json(silent=True) or {}
        return jsonify(
            success=True,
            data={"project_id": body.get("project_id", "proj_multi"), "graph_id": body.get("graph_id", "graph_built_1")},
        )

    simulation = Blueprint("simulation", __name__)

    @simulation.route("/generate-profiles", methods=["POST"])
    def generate_profiles():
        seen.append(("generate_profiles", current_scope().stage if current_scope() else None))
        return jsonify(success=True, data={"count": 1, "profiles": []})

    app.register_blueprint(graph, url_prefix="/api/graph")
    app.register_blueprint(simulation, url_prefix="/api/simulation")
    install_workflow_controls(app)
    ledger = app.extensions["workflow_ledger"]
    try:
        yield app, app.test_client(), ledger, runtime, seen
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 1. Multi-line scenario requirement fingerprint normalization (real multipart)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("wire_requirement", [
    "Line one\nLine two\nLine three",
    "Line one\r\nLine two\r\nLine three",
    "Line one\rLine two\rLine three",
    "Line one\r\nLine two\rLine three",
])
def test_multiline_requirement_multipart_upload_matches_lf_fingerprint(controlled_app, wire_requirement):
    _app, client, _ledger, _runtime, seen = controlled_app
    file_bytes = b"Fictional transit brief."
    lf_requirement = "Line one\nLine two\nLine three"

    auth_resp = client.post(
        "/api/execution/authorize",
        json={
            "provider": "synthetic",
            "model": "synthetic",
            "request_key": f"multiline-{hashlib.md5(wire_requirement.encode()).hexdigest()[:8]}",
            "input_description": "multi-line fixture",
            "input_fingerprint": _fingerprint([("brief.md", file_bytes)], lf_requirement),
            "max_requests": 5,
            "max_seconds": 60,
            "confirmed": True,
        },
    )
    assert auth_resp.status_code == 201
    wid = auth_resp.json["data"]["workflow_id"]

    resp = client.post(
        "/api/graph/ontology/generate",
        data={
            "files": (io.BytesIO(file_bytes), "brief.md"),
            "simulation_requirement": wire_requirement,
            "workflow_id": wid,
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200, resp.json
    assert seen[-1] == ("ontology", "ontology")

    # Mutated requirement text must still be rejected with 409 authorized_input_mismatch.
    mismatch = client.post(
        "/api/graph/ontology/generate",
        data={
            "files": (io.BytesIO(file_bytes), "brief.md"),
            "simulation_requirement": "Line one\r\nTampered line",
            "workflow_id": wid,
        },
        content_type="multipart/form-data",
    )
    assert mismatch.status_code == 409
    assert mismatch.json["error"] == "authorized_input_mismatch"


# ---------------------------------------------------------------------------
# 2. Workflow gate, Stop fast sims, Ollama readiness/auth, graph binding, startup reconciliation
# ---------------------------------------------------------------------------


def test_generate_profiles_is_gated_and_graph_id_is_bound_on_build_and_ontology(controlled_app):
    _app, client, ledger, _runtime, seen = controlled_app
    assert GENERATION_ENDPOINTS["simulation.generate_profiles"] == "simulation_prepare"

    # Unbound & unauthorized call to /api/simulation/generate-profiles fails closed with 428.
    unauth = client.post("/api/simulation/generate-profiles", json={"graph_id": "graph_built_1"})
    assert unauth.status_code == 428

    file_bytes = b"fixture"
    auth = client.post(
        "/api/execution/authorize",
        json={
            "provider": "synthetic",
            "model": "synthetic",
            "request_key": "gate-and-bind",
            "input_description": "gate check",
            "input_fingerprint": _fingerprint([("f.md", file_bytes)], "req"),
            "max_requests": 5,
            "max_seconds": 60,
            "confirmed": True,
        },
    )
    assert auth.status_code == 201
    wid = auth.json["data"]["workflow_id"]

    # Ontology response containing graph_id binds both project and graph.
    onto = client.post(
        "/api/graph/ontology/generate",
        data={
            "files": (io.BytesIO(file_bytes), "f.md"),
            "simulation_requirement": "req",
            "workflow_id": wid,
            "return_graph_id": "graph_from_onto",
        },
        content_type="multipart/form-data",
    )
    assert onto.status_code == 200
    assert ledger.resolve("project:proj_multi") == wid
    assert ledger.resolve("graph:graph_from_onto") == wid

    # Build response containing graph_id binds graph:<graph_id> in workflow_resources.
    build = client.post("/api/graph/build", json={"project_id": "proj_multi", "graph_id": "graph_built_1"})
    assert build.status_code == 200
    assert ledger.resolve("graph:graph_built_1") == wid

    # Now /api/simulation/generate-profiles resolves workflow via bound graph_id without explicit header!
    prof = client.post("/api/simulation/generate-profiles", json={"graph_id": "graph_built_1"})
    assert prof.status_code == 200
    assert seen[-1] == ("generate_profiles", "simulation_prepare")

    # Another workflow's POST /api/graph/build must NOT steal an already-bound graph.
    auth2 = client.post(
        "/api/execution/authorize",
        json={
            "provider": "synthetic",
            "model": "synthetic",
            "request_key": "gate-and-bind-2",
            "input_description": "second workflow",
            "max_requests": 5,
            "max_seconds": 60,
            "confirmed": True,
        },
    )
    wid2 = auth2.json["data"]["workflow_id"]
    build2 = client.post(
        "/api/graph/build",
        json={"project_id": "proj_other", "graph_id": "graph_built_1", "workflow_id": wid2},
    )
    # Conflict because graph_built_1 belongs to wid while explicit workflow_id is wid2.
    assert build2.status_code == 409
    assert ledger.resolve("graph:graph_built_1") == wid


def test_cancel_owned_signals_fast_in_process_simulation_stop_event(controlled_app, monkeypatch):
    _app, client, ledger, _runtime, _seen = controlled_app
    wid = client.post(
        "/api/execution/authorize",
        json={
            "provider": "synthetic",
            "model": "synthetic",
            "request_key": "stop-fast-sim",
            "input_description": "fast stop test",
            "max_requests": 5,
            "max_seconds": 60,
            "confirmed": True,
        },
    ).json["data"]["workflow_id"]
    ledger.bind(wid, "simulation:sim_fast_1")

    # Even if cancel_workflow already set runner_status=STOPPED before the loop, an unset
    # _fast_stop_events[sim_id] means the fast thread is still locally running and must be signaled.
    stop_event = threading.Event()
    state = SimulationRunState(
        "sim_fast_1",
        runner_status=RunnerStatus.STOPPED,
        execution={"workflow_epoch": 1, "runner_engine": "fast_in_process"},
    )
    SimulationRunner._fast_stop_events["sim_fast_1"] = stop_event
    monkeypatch.setattr(SimulationRunner, "get_run_state", lambda sid: state if sid == "sim_fast_1" else None)

    stops = []

    def fake_stop(sid):
        stops.append(sid)
        stop_event.set()
        state.runner_status = RunnerStatus.STOPPED
        return state

    monkeypatch.setattr(SimulationRunner, "stop_simulation", fake_stop)

    resp = client.post(f"/api/execution/{wid}/stop", json={})
    assert resp.status_code == 200
    assert stops == ["sim_fast_1"]
    assert stop_event.is_set()

    # Second stop after event is set and status is STOPPED must not call stop_simulation again.
    resp2 = client.post(f"/api/execution/{wid}/stop", json={})
    assert resp2.status_code == 200
    assert stops == ["sim_fast_1"]

    # Wrong epoch must never signal a newer epoch's fast simulation.
    stop_event_v2 = threading.Event()
    state.execution["workflow_epoch"] = 2
    state.runner_status = RunnerStatus.RUNNING
    SimulationRunner._fast_stop_events["sim_fast_1"] = stop_event_v2
    assert client.get(f"/api/execution/{wid}").status_code == 200
    assert not stop_event_v2.is_set()
    assert stops == ["sim_fast_1"]


def test_ollama_blank_api_key_is_configured_in_execution_client_and_config(controlled_app, monkeypatch):
    _app, client, _ledger, _runtime, _seen = controlled_app

    # 1. Explicit Ollama provider with blank API key -> configured=True, LLMClient uses "ollama", Config.validate OK.
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "ollama")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "qwen2.5:14b")
    monkeypatch.setattr(Config, "LLM_API_KEY", "")
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")

    cfg = client.get("/api/execution/configuration").json["data"]
    assert cfg["configured"] is True
    assert cfg["authorization_blocker"] is None
    assert LLMClient().api_key == "ollama"
    assert Config.validate() == []

    # 2. Local Ollama base URL even with custom provider label and None API key -> configured=True.
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "local")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setattr(Config, "LLM_API_KEY", None)
    assert client.get("/api/execution/configuration").json["data"]["configured"] is True
    assert LLMClient().api_key == "ollama"

    # 3. Cloud provider with blank API key -> configured=False, LLMClient raises ValueError, Config.validate errors.
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "openai")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(Config, "LLM_API_KEY", "")
    assert client.get("/api/execution/configuration").json["data"]["configured"] is False
    with pytest.raises(ValueError, match="LLM_API_KEY not configured"):
        LLMClient()
    assert any("LLM_API_KEY" in err for err in Config.validate())


def test_startup_reconciles_orphaned_in_flight_requests_without_clobbering_live_or_refunding(tmp_path):
    now = [time.time() - 10.0]
    db_path = tmp_path / "reconcile.sqlite"
    repository = ControlDatabase(db_path)
    ledger = WorkflowLedger(db_path, clock=lambda: now[0])

    spend_terms = {
        "currency": "USD",
        "budget_usd": "0.10",
        "reserve_usd": "0.05",
        "input_usd_per_million": "1.0",
        "output_usd_per_million": "2.0",
        "price_reference": "fixture v1",
    }
    dead_wid = ledger.authorize(
        request_key="dead-proc-wf",
        provider="synthetic",
        model="synthetic",
        base_url="http://127.0.0.1:1/anthropic",
        input_description="dead process workflow",
        max_requests=5,
        max_seconds=60,
        confirmed=True,
        spend=spend_terms,
    )["workflow_id"]
    live_wid = ledger.authorize(
        request_key="live-proc-wf",
        provider="synthetic",
        model="synthetic",
        base_url="http://127.0.0.1:1/anthropic",
        input_description="live process workflow",
        max_requests=5,
        max_seconds=60,
        confirmed=True,
    )["workflow_id"]

    dead_ticket = ledger.admit(dead_wid, 1, "report", "synthetic", "http://127.0.0.1:1/anthropic")
    live_ticket = ledger.admit(live_wid, 1, "report", "synthetic", "http://127.0.0.1:1/anthropic")

    # Simulate dead process on dead_ticket (bogus PID/start_ticks) while live_ticket keeps current live process.
    with ledger.transaction() as db:
        row = json.loads(
            db.execute("SELECT payload FROM workflow_requests WHERE request_id=?", (dead_ticket["request_id"],)).fetchone()[0]
        )
        row["owner_process"] = "99999999-1-deadbeef"
        db.execute(
            "UPDATE workflow_requests SET payload=? WHERE request_id=?",
            (json.dumps(row), dead_ticket["request_id"]),
        )

    # Simulate restart ~10 seconds later via install_workflow_controls(app).
    app = Flask(__name__)
    app.extensions["control_db"] = repository
    install_workflow_controls(app)

    now[0] = time.time()
    # Dead-process workflow request is closed as delivery_or_usage_unknown, active_since settled,
    # admitted count NOT refunded, and spend reservation NOT released!
    dead_status = WorkflowLedger(db_path, clock=lambda: now[0]).status(dead_wid)
    assert dead_status["in_flight"] == 0
    assert dead_status["admitted"] == 1
    assert dead_status["active_since"] is None
    assert dead_status["attempts"][0]["status"] == "delivery_or_usage_unknown"
    assert dead_status["spend"]["reserved_micro_usd"] == 50_000
    assert dead_status["spend"]["estimated_micro_usd"] == 0
    assert 5.0 <= dead_status["active_seconds"] < 60.0

    # Because active_since was settled, subsequent idle time does NOT burn max_seconds!
    saved_active = dead_status["active_seconds"]
    now[0] += 500.0
    after_idle = WorkflowLedger(db_path, clock=lambda: now[0]).status(dead_wid)
    assert after_idle["active_seconds"] == pytest.approx(saved_active)
    assert after_idle["state"] == "authorized"

    # Live-process workflow request was untouched!
    live_status = WorkflowLedger(db_path, clock=lambda: now[0]).status(live_wid)
    assert live_status["in_flight"] == 1
    assert live_status["attempts"][0]["request_id"] == live_ticket["request_id"]
    assert live_status["attempts"][0]["status"] == "in_flight"

    # Legacy in_flight row without owner_process and with no live task is also reconciled cleanly.
    legacy_wid = ledger.authorize(
        request_key="legacy-row-wf",
        provider="synthetic",
        model="synthetic",
        base_url="http://127.0.0.1:1/anthropic",
        input_description="legacy row workflow",
        max_requests=5,
        max_seconds=60,
        confirmed=True,
    )["workflow_id"]
    legacy_ticket = ledger.admit(legacy_wid, 1, "report", "synthetic", "http://127.0.0.1:1/anthropic")
    with ledger.transaction() as db:
        row = json.loads(
            db.execute("SELECT payload FROM workflow_requests WHERE request_id=?", (legacy_ticket["request_id"],)).fetchone()[0]
        )
        row.pop("owner_process", None)
        db.execute(
            "UPDATE workflow_requests SET payload=? WHERE request_id=?",
            (json.dumps(row), legacy_ticket["request_id"]),
        )
    assert ledger.reconcile_abandoned_requests() == 1
    legacy_status = ledger.status(legacy_wid)
    assert legacy_status["in_flight"] == 0
    assert legacy_status["active_since"] is None
    assert legacy_status["attempts"][0]["status"] == "delivery_or_usage_unknown"


# ---------------------------------------------------------------------------
# 3. Fast-Track shell fallback in load_simulation_config + source scope + grounding
# ---------------------------------------------------------------------------


def test_fast_track_shell_loads_fallback_scope_and_original_sources_without_writing_config(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    projects_dir = uploads / "projects"
    cases_dir = uploads / "cases"
    sims_dir = uploads / "simulations"
    for d in (uploads, projects_dir, cases_dir, sims_dir):
        d.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads))
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr(ProjectManager, "_repository", None)
    monkeypatch.setattr(CaseManager, "CASES_DIR", str(cases_dir))
    monkeypatch.setattr(CaseManager, "_repository", None)
    monkeypatch.setattr(TaskManager, "_repository", None)
    monkeypatch.setattr(TaskManager, "_runtime", None)

    storage = SqliteGraphStorage(
        db_path=tmp_path / "graph.db",
        embedding_service=EmbeddingService(provider="none"),
    )
    graph_id = storage.create_graph("Fast-Track Graph")
    project = ProjectManager.create_project("Fast-Track Project")
    project.simulation_requirement = "Assess stakeholder impact of the downtown toll."
    case = CaseManager.create_case(name=project.name, simulation_requirement=project.simulation_requirement)
    version = CaseManager.create_version(
        case_id=case.case_id,
        project_id=project.project_id,
        graph_id=graph_id,
        documents=[{"filename": "brief.md", "text": "Subway ridership rose 9% and air pollution fell 22%."}],
    )
    project.case_id = case.case_id
    project.case_version_id = version.version_id
    project.graph_id = graph_id
    ProjectManager.save_project(project)

    # Ingest a real original source chunk into SQLite storage for this case version.
    with sqlite3.connect(tmp_path / "graph.db") as conn:
        conn.execute(
            """
            INSERT INTO episodes (
                uuid, graph_id, data, processed, origin, case_id, case_version_id,
                document_id, filename, document_type, chunk_index, page, paragraph, created_at
            ) VALUES (?, ?, ?, 1, 'source_document', ?, ?, ?, ?, 'other', 0, 1, 1, '2026-12-08T00:00:00+00:00')
            """,
            (
                "ep_fasttrack_1",
                graph_id,
                "Subway ridership rose 9% and air pollution fell 22%.",
                case.case_id,
                version.version_id,
                "doc_fasttrack_1",
                "brief.md",
            ),
        )
        conn.commit()

    # Create unprepared Fast-Track shell simulation (writes state.json ONLY, no simulation_config.json).
    sim_state = SimulationManager().create_simulation(project_id=project.project_id, graph_id=graph_id)
    sim_dir = sims_dir / sim_state.simulation_id
    assert (sim_dir / "state.json").exists()
    assert not (sim_dir / "simulation_config.json").exists()

    # Fallback config resolves project/case/version/requirement without writing simulation_config.json.
    cfg = load_simulation_config(sim_state.simulation_id)
    assert cfg["_unprepared_shell"] is True
    assert cfg["simulation_id"] == sim_state.simulation_id
    assert cfg["project_id"] == project.project_id
    assert cfg["graph_id"] == graph_id
    assert cfg["case_id"] == case.case_id
    assert cfg["case_version_id"] == version.version_id
    assert cfg["simulation_requirement"] == project.simulation_requirement
    assert not (sim_dir / "simulation_config.json").exists()

    # _check_simulation_prepared MUST still report unprepared!
    is_prepared, _info = _check_simulation_prepared(sim_state.simulation_id)
    assert is_prepared is False

    # build_report_grounding succeeds and loads verbatim original_sources!
    grounding = build_report_grounding(storage, cfg, graph_id, str(sim_dir))
    assert grounding["report_contract"] == CONTRACT
    assert grounding["status"] == "available"
    assert grounding["case_id"] == case.case_id
    assert grounding["case_version_id"] == version.version_id
    assert len(grounding["original_sources"]) == 1
    assert grounding["original_sources"][0]["document_id"] == "doc_fasttrack_1"
    assert "air pollution fell 22%" in grounding["original_sources"][0]["excerpt"]

    # proposal_source_scope succeeds for both grounded and legacy-ungrounded Fast-Track reports!
    parent = Report(
        report_id="report_fasttrack_1",
        simulation_id=sim_state.simulation_id,
        graph_id=graph_id,
        simulation_requirement=project.simulation_requirement,
        status=ReportStatus.COMPLETED,
        evidence_only=True,
        source_grounding=grounding,
    )
    expected_scope = {"graph_id": graph_id, "case_id": case.case_id, "case_version_id": version.version_id}
    assert proposal_source_scope(parent.to_dict(), load_simulation_config(parent.simulation_id)) == expected_scope

    parent_no_grounding = Report(
        report_id="report_fasttrack_2",
        simulation_id=sim_state.simulation_id,
        graph_id=graph_id,
        simulation_requirement=project.simulation_requirement,
        status=ReportStatus.COMPLETED,
        evidence_only=True,
        source_grounding={},
    )
    assert proposal_source_scope(parent_no_grounding.to_dict(), load_simulation_config(parent_no_grounding.simulation_id)) == expected_scope

    # Missing simulation must return {} without creating any stray directory.
    assert load_simulation_config("sim_does_not_exist") == {}
    assert not (sims_dir / "sim_does_not_exist").exists()

    # Mismatched graph_id on a shell simulation must fail closed rather than substituting a newer version.
    newer_version = CaseManager.create_version(
        case_id=case.case_id,
        project_id=project.project_id,
        graph_id="graph_newer_v2",
        documents=[{"filename": "v2.md", "text": "Updated filing."}],
    )
    assert newer_version.version_id != version.version_id
    # Original shell still resolves strictly to v1 (never v2!).
    assert load_simulation_config(sim_state.simulation_id)["case_version_id"] == version.version_id
    mismatched_shell = SimulationManager().create_simulation(project_id=project.project_id, graph_id="graph_unregistered")
    mismatch_cfg = load_simulation_config(mismatched_shell.simulation_id)
    assert "case_id" not in mismatch_cfg and "case_version_id" not in mismatch_cfg
    with pytest.raises(ValueError, match="scope_mismatch"):
        proposal_source_scope({"graph_id": "graph_unregistered", "source_grounding": {}}, mismatch_cfg)


# ---------------------------------------------------------------------------
# 4. LLM Client: leading prose, Anthropic /v1 & user coalescing, Ollama JSON, JSON-repair retries, ReportAgent
# ---------------------------------------------------------------------------


def test_parse_json_object_handles_leading_prose_and_rejects_multiple_or_invalid():
    assert _parse_json_object('Here is the JSON:\n{"ok": true, "n": 2}') == {"ok": True, "n": 2}
    assert _parse_json_object('Sure!\n```json\n{"items": [1, 2]}\n```\nHope this helps.') == {"items": [1, 2]}

    with pytest.raises(LLMResponseError, match="multiple JSON values"):
        _parse_json_object('Here is the JSON:\n{"a": 1}\n{"b": 2}')

    with pytest.raises(LLMResponseError, match="multiple JSON values"):
        _parse_json_object('[1, 2]\n{"a": 1}')

    with pytest.raises(LLMResponseError, match="^invalid_llm_json"):
        _parse_json_object("No JSON object at all")

    with pytest.raises(LLMResponseError, match="^invalid_llm_json"):
        _parse_json_object("Here is broken: {broken")


def test_chat_anthropic_strips_trailing_v1_and_coalesces_consecutive_user_messages(monkeypatch):
    captured = []

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "OK"}]}

    def fake_post(url, headers, json, timeout):
        captured.append((url, json))
        return FakeResp()

    monkeypatch.setattr(requests, "post", fake_post)
    client = LLMClient(
        api_key="test-key",
        base_url="https://api.anthropic.com/v1",
        model="claude-3-7-sonnet",
    )
    original_messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "First user turn."},
        {"role": "user", "content": "Second user turn."},
        {"role": "assistant", "content": "Middle assistant turn."},
        {"role": "user", "content": "Third user turn."},
        {"role": "user", "content": "Fourth user turn."},
    ]
    snapshot_before = [dict(m) for m in original_messages]

    assert client.chat(original_messages) == "OK"
    assert original_messages == snapshot_before
    url, body = captured[0]
    assert url == "https://api.anthropic.com/v1/messages"
    assert body["system"] == "Be brief."
    assert body["messages"] == [
        {"role": "user", "content": "First user turn.\n\nSecond user turn."},
        {"role": "assistant", "content": "Middle assistant turn."},
        {"role": "user", "content": "Third user turn.\n\nFourth user turn."},
    ]

    # Trailing slash after /v1 also normalizes cleanly.
    client_slash = LLMClient(
        api_key="test-key",
        base_url="https://api.anthropic.com/v1/",
        model="claude-3-7-sonnet",
    )
    assert client_slash.chat([{"role": "user", "content": "Ping"}]) == "OK"
    assert captured[1][0] == "https://api.anthropic.com/v1/messages"


def test_ollama_native_chat_json_supports_max_attempts_http_retries_done_reason_and_usage_callback(monkeypatch):
    monkeypatch.setattr("app.utils.llm_client.time.sleep", lambda _s: None)
    client = LLMClient(api_key="ollama", base_url="http://127.0.0.1:11434/v1", model="qwen3.5:4b")

    # Case 1: done_reason="length" triggers retry with max_attempts=2 and drops num_predict on retry.
    seen_options = []
    responses = iter([
        SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "model": "qwen3.5:4b",
                "done_reason": "length",
                "prompt_eval_count": 10,
                "eval_count": 5,
                "message": {"content": '{"cut":'},
            },
        ),
        SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "model": "qwen3.5:4b",
                "done_reason": "stop",
                "prompt_eval_count": 12,
                "eval_count": 8,
                "message": {"content": '{"ok": true}'},
            },
        ),
    ])

    def fake_post(url, **kwargs):
        seen_options.append(dict(kwargs["json"]["options"]))
        return next(responses)

    monkeypatch.setattr("app.utils.llm_client.requests.post", fake_post)
    usage_events = []
    parsed = client.chat_json(
        [{"role": "user", "content": "Return JSON"}],
        max_tokens=128,
        disable_reasoning=True,
        max_attempts=2,
        usage_callback=lambda *a: usage_events.append(a),
    )
    assert parsed == {"ok": True}
    assert client._last_finish_reason == "stop"
    assert seen_options[0]["num_predict"] == 128
    assert "num_predict" not in seen_options[1]
    assert len(usage_events) == 2

    # Case 2: request_max_retries=1 retries transient ConnectionError and succeeds.
    http_calls = []

    def flaky_post(url, **kwargs):
        http_calls.append(1)
        if len(http_calls) == 1:
            raise requests.exceptions.ConnectionError("transient reset")
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {"done_reason": "stop", "message": {"content": '{"retried": true}'}},
        )

    monkeypatch.setattr("app.utils.llm_client.requests.post", flaky_post)
    assert client.chat_json(
        [{"role": "user", "content": "Return JSON"}],
        disable_reasoning=True,
        request_max_retries=1,
    ) == {"retried": True}
    assert len(http_calls) == 2

    # Case 3: usage_callback is still called on HTTP failure.
    fail_usage = []
    monkeypatch.setattr(
        "app.utils.llm_client.requests.post",
        lambda *_a, **_kw: (_ for _ in ()).throw(requests.Timeout("timed out")),
    )
    with pytest.raises(requests.Timeout):
        client.chat_json(
            [{"role": "user", "content": "Return JSON"}],
            disable_reasoning=True,
            request_max_retries=0,
            usage_callback=lambda *a: fail_usage.append(a),
        )
    assert len(fail_usage) == 1
    assert fail_usage[0][0] == "ollama"
    assert fail_usage[0][2] == {}


def test_real_invalid_llm_json_with_line_column_triggers_repair_retry_in_drafting_and_fidelity(tmp_path):
    # 1. source_fidelity_issues retries when real LLMClient._parse_json_object raises invalid_llm_json (line ..., column ...)
    fidelity_calls = []

    class RealJsonFidelityLLM:
        def chat_json(self, messages, **kwargs):
            fidelity_calls.append(messages)
            if len(fidelity_calls) == 1:
                _parse_json_object("{broken json")
            return {"conflicts": [], "unsupported_legal_rules": []}

    grounding = {
        "report_contract": CONTRACT,
        "status": "available",
        "original_sources": [{"document_id": "doc_1", "excerpt": "The examiner noted a future review."}],
    }
    assert source_fidelity_issues(RealJsonFidelityLLM(), "The examiner noted a future review.", grounding) == []
    assert len(fidelity_calls) == 2

    # 2. EvidenceDraftingService retries when real _parse_json_object raises invalid_llm_json (line ..., column ...)
    from evidence_draft_samples import sample_report
    from test_evidence_drafting import FakeLLM, SourceStorage

    store = ProposalStore(tmp_path / "reports")
    parent = sample_report().to_dict()
    record, _lease = store.admit("report_root", "repair-line-col", "digest")
    store.update(
        record["proposal_id"],
        {"queued"},
        {"state": "running", "phase": "retrieving", "scope": parent["source_grounding"], "section_index": 1},
    )

    drafting_calls = []

    class RealJsonProposalLLM(FakeLLM):
        def chat_json(self, messages, **kwargs):
            drafting_calls.append(messages[0]["content"].splitlines()[0])
            kwargs["usage_callback"]("synthetic", "synthetic", {"input_tokens": 1, "output_tokens": 1}, 1)
            if len(drafting_calls) == 1:
                kwargs["response_callback"]("{broken json")
                _parse_json_object("{broken json")
            value = super().chat_json(messages, **kwargs)
            kwargs["response_callback"](json.dumps(value))
            return value

    service = EvidenceDraftingService(SourceStorage(), RealJsonProposalLLM(store, record["proposal_id"]), store)
    result = service.generate(record["proposal_id"], parent, budget=DraftBudget(seconds=60))
    assert result["state"] == "ready", result
    assert drafting_calls == ["EVIDENCE_LEDGER_V1", "EVIDENCE_LEDGER_V1", "EVIDENCE_DRAFT_V1", "EVIDENCE_AUDIT_V1"]


def test_report_agent_deep_mode_reaches_8_tool_calls_and_preserves_structured_evidence_refs(monkeypatch):
    # 1. Deep mode (MAX_TOOL_CALLS_PER_SECTION=8) executes all 8 tool calls before Final Answer.
    agent = ReportAgent.__new__(ReportAgent)
    agent.report_logger = None
    agent.simulation_requirement = "Deep analysis fixture."
    agent.report_depth = "deep"
    agent.MAX_TOOL_CALLS_PER_SECTION = 8
    agent.tools = {"quick_search": object(), "panorama_search": object()}
    agent._economy_evidence_cards = []
    agent._last_tool_evidence = []
    for name in (
        "_build_section_role",
        "_report_mode_guidance",
        "_get_tools_description",
        "_build_used_evidence_ledger",
        "_source_grounding_prompt",
        "_prefetch_economy_evidence",
    ):
        monkeypatch.setattr(agent, name, lambda *args: "")
    tool_invocations = []
    monkeypatch.setattr(
        agent,
        "_execute_tool",
        lambda tool_name, params, report_context="": (
            tool_invocations.append((tool_name, params)) or f"Result {len(tool_invocations)}"
        ),
    )

    replies = iter(
        [f'<tool_call>{{"name":"quick_search","parameters":{{"query":"q{i}"}}}}</tool_call>' for i in range(8)]
        + ["Final Answer: Completed deep section after eight tool calls."]
    )
    agent.llm = SimpleNamespace(chat=lambda **kw: next(replies))
    section = ReportSection(title="Deep Section")
    outline = ReportOutline(title="Deep Report", summary="Summary.", sections=[section])

    prose = agent._generate_section_react_once(section, outline, [])
    assert prose == "Completed deep section after eight tool calls."
    assert len(tool_invocations) == 8

    # 2. _apply_forecast_synthesis preserves structured {fact, source, section} dicts (never bare strings!).
    synth_agent = ReportAgent.__new__(ReportAgent)
    synth_agent._load_source_grounding = lambda: {"simulation_activity": {"summary": {}}}
    synth_agent._frozen_forecast = lambda: {
        "status": "available",
        "forecast_mode": "general",
        "probabilities": [{"outcome": "Base", "probability": 0.6, "rationale": "Signal"}],
        "evidence_references": [
            {"fact": "Existing structured fact from forecast.", "source": "quick_search", "section": "Overview"}
        ],
    }
    section_with_cards = ReportSection(
        title="Analysis",
        content="Section text.",
        evidence_cards=[
            {"evidence_id": "ev_1", "fact": "Subway ridership rose 9%.", "tool_name": "insight_forge", "section_title": "Analysis"},
            {"evidence_id": "ev_2", "excerpt": "Air pollution dropped 22%.", "document_id": "doc_1", "section_title": "Analysis"},
        ],
    )
    rep = Report(
        report_id="rep_refs",
        simulation_id="sim_refs",
        graph_id="graph_refs",
        simulation_requirement="Test",
        status=ReportStatus.COMPLETED,
        markdown_content="# Test",
    )
    synth_agent._apply_forecast_synthesis(rep, ReportOutline(title="Test", summary="Sum", sections=[section_with_cards]))
    refs = rep.forecast["evidence_references"]
    assert len(refs) == 3
    assert all(isinstance(item, dict) for item in refs)
    assert all(item.get("fact") and item.get("source") for item in refs)
    assert refs[0]["fact"] == "Existing structured fact from forecast."
    assert refs[0]["source"] == "quick_search"
    assert refs[1]["fact"] == "Subway ridership rose 9%."
    assert refs[1]["source"] == "insight_forge"
    assert refs[1]["section"] == "Analysis"
    assert refs[2]["fact"] == "Air pollution dropped 22%."
    assert refs[2]["source"] == "doc_1"


# ---------------------------------------------------------------------------
# 5. config.py load_dotenv(..., override=False) preserves explicit process env vars
# ---------------------------------------------------------------------------


def test_config_load_dotenv_does_not_override_explicit_process_env(tmp_path):
    fake_env = tmp_path / ".env"
    fake_env.write_text(
        "GRAPH_BACKEND=neo4j\nFRONTEND_DIST_DIR=/from/dotenv\nLLM_MODEL_NAME=from-dotenv-model\n",
        encoding="utf-8",
    )
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    script = (
        "import json, dotenv; "
        "real = dotenv.load_dotenv; "
        "calls = []; "
        f"dotenv.load_dotenv = lambda *a, **kw: (calls.append(kw.get('override')), real({str(fake_env)!r}, override=kw.get('override', False)))[1]; "
        "from app.config import Config; "
        "print(json.dumps({'overrides': calls, 'graph_backend': Config.GRAPH_BACKEND, "
        "'frontend_dist_dir': Config.FRONTEND_DIST_DIR, 'model': Config.LLM_MODEL_NAME}))"
    )
    env = {
        **os.environ,
        "PYTHONPATH": backend_dir,
        "GRAPH_BACKEND": "sqlite",
        "FRONTEND_DIST_DIR": "/explicit/cli/dist",
    }
    env.pop("LLM_MODEL_NAME", None)
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True, timeout=15)
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["overrides"] == [False]
    assert result["graph_backend"] == "sqlite"
    assert result["frontend_dist_dir"] == "/explicit/cli/dist"
    assert result["model"] == "from-dotenv-model"


def test_reconcile_abandoned_requests_queries_tasks_by_record_id_primary_key(tmp_path):
    """Codex P1: ControlDatabase tasks table uses record_id (not task_id) as primary key."""
    from app.storage.control_db import ControlDatabase
    from app.services.workflow_execution import WorkflowLedger

    db_path = tmp_path / "upgrade_control.db"
    ControlDatabase(str(db_path))  # Creates real `tasks(record_id TEXT PRIMARY KEY, payload_json ...)`
    ledger = WorkflowLedger(str(db_path))
    wf = ledger.authorize(
        request_key="rk-legacy-task-id",
        provider="openai",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
        input_description="legacy upgrade",
        max_requests=5,
        max_seconds=60,
        confirmed=True,
    )
    wid = wf["workflow_id"]
    now = ledger.clock()
    # Insert a pre-upgrade unfinished request referencing a dead task with NO owner_process
    with ledger.transaction() as db:
        db.execute(
            "INSERT INTO tasks(record_id, payload_json, created_at, updated_at) VALUES(?,?,?,?)",
            (
                "task_dead_legacy",
                json.dumps({"task_id": "task_dead_legacy", "status": "processing", "execution": {"owner": {"pid": 99999999, "process_start": 1}}}),
                "2026-01-01T00:00:00Z",
                "2026-01-01T00:00:00Z",
            ),
        )
        db.execute(
            "INSERT INTO workflow_requests(request_id, workflow_id, payload) VALUES(?,?,?)",
            (
                "req_legacy_1",
                wid,
                json.dumps({"request_id": "req_legacy_1", "workflow_id": wid, "epoch": 1, "sequence": 1, "stage": "graph_build", "task_id": "task_dead_legacy", "finished_at": None}),
            ),
        )
        row = json.loads(db.execute("SELECT payload FROM workflows WHERE workflow_id=?", (wid,)).fetchone()[0])
        row["active_since"] = now - 30.0
        db.execute("UPDATE workflows SET payload=? WHERE workflow_id=?", (json.dumps(row), wid))

    reconciled = ledger.reconcile_abandoned_requests()
    assert reconciled == 1
    assert ledger.status(wid)["active_since"] is None

