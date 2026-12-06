"""Tests for Phase 4 Record Actual Outcome & Calibration Ledger."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import create_app
from app.config import Config
from app.models.case import CaseManager, build_prediction_snapshot
from app.models.project import ProjectManager, ProjectStatus
from app.services.calibration_ledger import CalibrationError, record_case_outcome
from app.services.simulation_manager import SimulationManager
from app.services.workspace import (
    WorkspaceDenied,
    configure as configure_workspace,
    workspace_scope,
)
from app.storage import SqliteGraphStorage


class DeterministicNER:
    def __init__(self, payload):
        self.payload = payload

    def extract(self, text, ontology):
        return dict(self.payload)

    def extract_batch(self, chunks, ontology):
        return [dict(self.payload) for _ in chunks]


def _setup_calibration_env(monkeypatch, base_dir: Path):
    uploads = base_dir / "uploads"
    projects_dir = uploads / "projects"
    sims_dir = uploads / "simulations"
    cases_dir = uploads / "cases"
    for d in (projects_dir, sims_dir, cases_dir):
        d.mkdir(parents=True, exist_ok=True)
    control_db = uploads / "crowdlens.db"
    graph_db = uploads / "graph.db"

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads))
    monkeypatch.setattr(Config, "CONTROL_DB_PATH", str(control_db))
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_DB_PATH", str(graph_db))
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "GRAPH_EMBEDDING_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "STARTUP_STATUS_CHECK", False)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "openai")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "test-model")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key-never-called")
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(CaseManager, "CASES_DIR", str(cases_dir))

    app = create_app()
    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    storage._ner = DeterministicNER({
        "entities": [
            {"name": "City Budget Office", "type": "Organization"},
            {"name": "Transit Proposal", "type": "Policy"},
            {"name": "Commuter Union", "type": "Group"},
            {"name": "Isolated Agency", "type": "Organization"},
        ],
        "relations": [
            {
                "source": "City Budget Office",
                "target": "Transit Proposal",
                "type": "SUPPORTS",
                "fact": "City Budget Office champions the Transit Proposal for morning peak hours.",
            },
            {
                "source": "Commuter Union",
                "target": "Transit Proposal",
                "type": "OPPOSES",
                "fact": "Commuter Union opposes the Transit Proposal over peak commuting burdens.",
            },
        ],
    })
    return app, storage


def _seed_case_with_prediction(storage, *, name: str, requirement: str, probs: list, point_estimate=None):
    graph_id = storage.create_graph(f"Graph for {name}")
    storage.add_text(graph_id, "City Budget Office champions the Transit Proposal while Commuter Union opposes it.")

    project = ProjectManager.create_project(f"Project {name}")
    project.graph_id = graph_id
    project.simulation_requirement = requirement
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    sim_mgr = SimulationManager()
    sim_state = sim_mgr.create_simulation(project.project_id, graph_id)
    graph_data = storage.get_graph_data(graph_id)
    uid_by_name = {n["name"]: n["uuid"] for n in graph_data["nodes"]}
    sim_dir = Path(sim_mgr._get_simulation_dir(sim_state.simulation_id))
    (sim_dir / "simulation_config.json").write_text(
        json.dumps({
            "simulation_id": sim_state.simulation_id,
            "project_id": project.project_id,
            "graph_id": graph_id,
            "simulation_requirement": requirement,
            "agent_configs": [
                {
                    "agent_id": 0,
                    "entity_uuid": uid_by_name["City Budget Office"],
                    "entity_name": "City Budget Office",
                    "entity_type": "Organization",
                    "stance": "supportive",
                    "stance_rationale": "Champions peak transit revenue funding",
                },
                {
                    "agent_id": 1,
                    "entity_uuid": uid_by_name["Commuter Union"],
                    "entity_name": "Commuter Union",
                    "entity_type": "Group",
                    "stance": "opposing",
                    "stance_rationale": "Warns riders will reject the fare increase",
                },
            ],
        }),
        encoding="utf-8",
    )

    case = CaseManager.create_case(name=name, simulation_requirement=requirement)
    snapshot = build_prediction_snapshot(
        {
            "confidence": "medium",
            "probabilities": probs,
            "numeric": {"point_estimate": point_estimate} if point_estimate is not None else {},
        },
        simulation_id=sim_state.simulation_id,
    )
    version = CaseManager.create_version(
        case.case_id,
        project_id=project.project_id,
        graph_id=graph_id,
        prediction_snapshot=snapshot,
    )
    CaseManager.update_version(case.case_id, version.version_id, simulation_ids=[sim_state.simulation_id], status="reported")
    return case, version


def test_brier_math_postmortem_and_workspace_calibration_ledger(monkeypatch, tmp_path):
    app, storage = _setup_calibration_env(monkeypatch, tmp_path / "ledger")
    client = app.test_client()

    case_a, ver_a = _seed_case_with_prediction(
        storage,
        name="Transit Peak Fare Vote",
        requirement="Predict whether the peak fare proposal passes, including competitor pricing and budget impact.",
        probs=[
            {"outcome": "Proposal approved", "probability": 0.75},
            {"outcome": "Proposal rejected", "probability": 0.25},
        ],
        point_estimate=14.0,
    )
    case_b, _ver_b = _seed_case_with_prediction(
        storage,
        name="Downtown Delivery Toll",
        requirement="Predict adoption vs rejection of delivery tolls, including competitor switching impact.",
        probs=[
            {"outcome": "Toll approved", "probability": 0.80},
            {"outcome": "Toll rejected", "probability": 0.20},
        ],
    )

    # 1. Record 30d HIT on Case A
    resp_a = client.post(
        f"/api/graph/case/{case_a.case_id}/outcomes",
        json={
            "version_id": ver_a.version_id,
            "horizon": "30d",
            "actual_outcome": "Proposal approved",
            "actual_numeric_value": 13.5,
            "observed_summary": "City council approved the peak fare update 7-4.",
        },
    )
    assert resp_a.status_code == 201, resp_a.get_data(as_text=True)
    data_a = resp_a.get_json()["data"]
    out_a = data_a["outcome"]
    assert out_a["scored"] is True
    assert out_a["metrics"]["brier_score"] == pytest.approx(0.0625, abs=1e-4)
    assert out_a["metrics"]["brier_skill_score"] == pytest.approx(0.75, abs=1e-4)
    assert out_a["metrics"]["hit"] is True
    assert out_a["metrics"]["calibration_band"] == "excellent"
    assert out_a["metrics"]["numeric_abs_error"] == pytest.approx(0.5, abs=1e-4)
    aligned_names = [p["name"] for p in out_a["postmortem"]["aligned_personas"]]
    missed_names = [p["name"] for p in out_a["postmortem"]["missed_personas"]]
    assert "City Budget Office" in aligned_names
    assert "Commuter Union" in missed_names

    # 2. Record 60d MISS on Case B with missing document explanation
    resp_b = client.post(
        f"/api/graph/case/{case_b.case_id}/outcomes",
        json={
            "horizon": "60d",
            "actual_outcome": "Toll rejected",
            "observed_summary": "Merchant coalition blocked the toll in committee.",
            "missing_evidence_notes": "Competitor courier subsidy memo was not uploaded before forecasting.",
        },
    )
    assert resp_b.status_code == 201
    out_b = resp_b.get_json()["data"]["outcome"]
    assert out_b["metrics"]["brier_score"] == pytest.approx(0.64, abs=1e-4)
    assert out_b["metrics"]["brier_skill_score"] < 0
    assert out_b["metrics"]["hit"] is False
    assert out_b["metrics"]["calibration_band"] == "poor"
    # Commuter Union (opposing) predicted the rejection; City Budget Office missed
    assert "Commuter Union" in [p["name"] for p in out_b["postmortem"]["aligned_personas"]]
    assert "City Budget Office" in [p["name"] for p in out_b["postmortem"]["missed_personas"]]
    # Both operator-recorded missing doc and automated Missing Evidence Radar blind spots surfaced
    assert len(out_b["postmortem"]["radar_blind_spots"]) >= 1
    assert any("Competitor courier subsidy" in gap for gap in out_b["postmortem"]["root_cause_gaps"])

    # 3. Single-case calibration endpoint
    cal_a = client.get(f"/api/graph/case/{case_a.case_id}/calibration")
    assert cal_a.status_code == 200
    cal_a_data = cal_a.get_json()["data"]
    assert cal_a_data["summary"]["total_scored_outcomes"] == 1
    assert cal_a_data["summary"]["mean_brier_score"] == pytest.approx(0.0625, abs=1e-4)

    # 4. Workspace-wide Calibration Ledger aggregates both cases
    ledger_resp = client.get("/api/graph/calibration/ledger")
    assert ledger_resp.status_code == 200
    ledger = ledger_resp.get_json()["data"]
    assert ledger["schema_version"] == "crowdlens-calibration-ledger-v1"
    summary = ledger["summary"]
    assert summary["total_scored_outcomes"] == 2
    assert summary["resolved_cases_count"] == 2
    assert summary["hit_rate_pct"] == 50.0
    assert summary["mean_brier_score"] == pytest.approx(0.3512, abs=1e-3)
    assert "30d" in summary["horizon_breakdown"]
    assert "60d" in summary["horizon_breakdown"]
    assert len(summary["calibration_buckets"]) == 5
    assert len(summary["top_recurring_blind_spots"]) >= 1
    assert len(ledger["entries"]) == 2


def test_calibration_validation_unscored_and_workspace_isolation(monkeypatch, tmp_path):
    app, storage = _setup_calibration_env(monkeypatch, tmp_path / "isolation")
    client = app.test_client()

    # Empty case (no prediction snapshots) -> recorded cleanly as unscored
    empty_case = CaseManager.create_case(name="Unscored Case", simulation_requirement="Track launch")
    unscored_resp = client.post(
        f"/api/graph/case/{empty_case.case_id}/outcomes",
        json={"horizon": "90d", "actual_outcome": "Launch delayed"},
    )
    assert unscored_resp.status_code == 201
    unscored_out = unscored_resp.get_json()["data"]["outcome"]
    assert unscored_out["scored"] is False
    assert unscored_out["metrics"]["brier_score"] is None

    # Validation errors -> 400
    assert client.post(f"/api/graph/case/{empty_case.case_id}/outcomes", json={"actual_outcome": ""}).status_code == 400
    assert client.post(
        f"/api/graph/case/{empty_case.case_id}/outcomes",
        json={"actual_outcome": "Done", "horizon": "180d"},
    ).status_code == 400
    assert client.post(
        f"/api/graph/case/{empty_case.case_id}/outcomes",
        json={"actual_outcome": "Done", "actual_numeric_value": "not-a-number"},
    ).status_code == 400

    # Workspace isolation
    configure_workspace(str(tmp_path / "isolation" / "uploads" / "crowdlens.db"))
    with workspace_scope("ws_alpha"):
        alpha_case = CaseManager.create_case(name="Alpha Secret Case")
    with workspace_scope("ws_beta"):
        with pytest.raises(WorkspaceDenied):
            record_case_outcome(alpha_case.case_id, actual_outcome="Approved", storage=storage)
