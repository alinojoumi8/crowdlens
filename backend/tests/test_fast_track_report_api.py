"""Fast-track report API tests: create zero-LLM shell -> direct evidence-only report."""

from __future__ import annotations

import os
from types import SimpleNamespace

from flask import Flask

from app.api import report as report_api
from app.api import report_bp, simulation as simulation_api, simulation_bp
from app.config import Config
from app.models.task import TaskManager
from app.services.report_agent import Report, ReportManager, ReportStatus
from app.services.simulation_manager import SimulationManager
from app.services.task_execution import TaskRuntime
from app.storage.control_db import ControlDatabase


def _build_fast_track_app(tmp_path, monkeypatch, *, simulation_requirement, safe_to_report=True):
    db = ControlDatabase(tmp_path / "control.db")
    runtime = TaskRuntime(db)
    monkeypatch.setattr(TaskManager, "_repository", db)
    monkeypatch.setattr(TaskManager, "_runtime", runtime)

    sim_dir = str(tmp_path / "simulations")
    reports_dir = str(tmp_path / "reports")
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", sim_dir)
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", sim_dir)
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", reports_dir)

    project = SimpleNamespace(
        project_id="proj_fasttrack",
        graph_id="graph_fasttrack",
        simulation_requirement=simulation_requirement,
        prediction_settings={},
    )
    monkeypatch.setattr(simulation_api.ProjectManager, "get_project", lambda pid: project if pid == project.project_id else None)
    monkeypatch.setattr(report_api.ProjectManager, "get_project", lambda pid: project if pid == project.project_id else None)
    monkeypatch.setattr(report_api, "GraphToolsService", lambda **kw: SimpleNamespace(storage=kw.get("storage")))

    dispatched = []

    def capture_start(self, task_id, fn, *args, **kwargs):
        dispatched.append((task_id, fn))

    monkeypatch.setattr(TaskManager, "start_task", capture_start)

    captured_agent_kwargs = []

    class StubReportAgent:
        def __init__(self, **kwargs):
            captured_agent_kwargs.append(kwargs)
            self.kwargs = kwargs

        def generate_report(self, progress_callback=None, report_id=None):
            return Report(
                report_id=report_id,
                simulation_id=self.kwargs["simulation_id"],
                graph_id=self.kwargs["graph_id"],
                simulation_requirement=self.kwargs["simulation_requirement"],
                status=ReportStatus.COMPLETED,
                report_mode=self.kwargs["report_mode"],
                report_depth=self.kwargs["report_depth"],
                evidence_only=self.kwargs["evidence_only"],
                markdown_content="## Direct Evidence Summary\n\nSource-grounded synthesis.",
                forecast={"status": "unavailable", "reason": "evidence_only", "probabilities": []},
            )

    monkeypatch.setattr(report_api, "ReportAgent", StubReportAgent)

    app = Flask(__name__)
    app.extensions["neo4j_storage"] = SimpleNamespace(
        get_embedding_status=lambda _gid: {"safe_to_report": safe_to_report}
    )
    app.register_blueprint(simulation_bp, url_prefix="/api/simulation")
    app.register_blueprint(report_bp, url_prefix="/api/report")
    return app, runtime, sim_dir, dispatched, captured_agent_kwargs


def test_create_shell_then_generate_evidence_only_report_succeeds_without_sim_config(tmp_path, monkeypatch):
    app, runtime, sim_dir, dispatched, captured_agent_kwargs = _build_fast_track_app(
        tmp_path,
        monkeypatch,
        simulation_requirement="Evaluate stakeholder impact of the downtown transit toll proposal.",
    )
    try:
        client = app.test_client()

        create_resp = client.post(
            "/api/simulation/create",
            json={"project_id": "proj_fasttrack", "graph_id": "graph_fasttrack"},
        )
        assert create_resp.status_code == 200, create_resp.get_json()
        sim_data = create_resp.get_json()["data"]
        simulation_id = sim_data["simulation_id"]
        assert sim_data["status"] == "created"
        assert not os.path.exists(os.path.join(sim_dir, simulation_id, "simulation_config.json"))

        gen_resp = client.post(
            "/api/report/generate",
            json={
                "simulation_id": simulation_id,
                "evidence_only": True,
                "report_depth": "fast",
                "request_key": "fast-track-ev-1",
            },
        )
        assert gen_resp.status_code == 200, gen_resp.get_json()
        gen_data = gen_resp.get_json()["data"]
        assert gen_data["simulation_id"] == simulation_id
        assert gen_data["status"] == "generating"
        assert gen_data["evidence_only"] is True
        assert gen_data["report_depth"] == "fast"
        assert gen_data["report_mode"] == "prediction"
        assert len(dispatched) == 1

        pending_resp = client.get(f"/api/report/{gen_data['report_id']}")
        assert pending_resp.status_code == 202
        assert pending_resp.get_json()["data"]["evidence_only"] is True

        # Execute worker and confirm it completes cleanly without simulation_config.json
        task_id, worker_fn = dispatched[0]
        with TaskManager().attempt(task_id).bind():
            worker_fn()
        assert len(captured_agent_kwargs) == 1
        assert captured_agent_kwargs[0]["evidence_only"] is True
        assert captured_agent_kwargs[0]["report_depth"] == "fast"
        assert captured_agent_kwargs[0]["disable_interviews"] is True

        done_resp = client.get(f"/api/report/{gen_data['report_id']}")
        assert done_resp.status_code == 200
        assert done_resp.get_json()["data"]["status"] == "completed"
        assert done_resp.get_json()["data"]["evidence_only"] is True
    finally:
        runtime.close()


def test_fast_track_infers_qualitative_and_legal_mode_from_project_when_config_missing(tmp_path, monkeypatch):
    app, runtime, _sim_dir, dispatched, captured_agent_kwargs = _build_fast_track_app(
        tmp_path,
        monkeypatch,
        simulation_requirement=(
            "Review plaintiff motion and defendant evidence in this court litigation. "
            "Qualitative-only analysis with no probabilities or percentages."
        ),
    )
    try:
        client = app.test_client()
        sim_id = client.post(
            "/api/simulation/create",
            json={"project_id": "proj_fasttrack", "graph_id": "graph_fasttrack"},
        ).get_json()["data"]["simulation_id"]

        gen_resp = client.post(
            "/api/report/generate",
            json={"simulation_id": sim_id, "request_key": "fast-track-legal-qual"},
        )
        assert gen_resp.status_code == 200, gen_resp.get_json()
        gen_data = gen_resp.get_json()["data"]
        assert gen_data["evidence_only"] is True
        assert gen_data["report_mode"] == "legal_case"

        task_id, worker_fn = dispatched[0]
        with TaskManager().attempt(task_id).bind():
            worker_fn()
        assert captured_agent_kwargs[0]["evidence_only"] is True
        assert captured_agent_kwargs[0]["report_mode"] == "legal_case"
        assert captured_agent_kwargs[0]["disable_interviews"] is True
    finally:
        runtime.close()


def test_non_evidence_only_report_preserves_existing_validation_and_defaults(tmp_path, monkeypatch):
    app, runtime, _sim_dir, dispatched, captured_agent_kwargs = _build_fast_track_app(
        tmp_path,
        monkeypatch,
        simulation_requirement="Evaluate market pricing and demand outlook.",
        safe_to_report=False,
    )
    try:
        client = app.test_client()
        sim_id = client.post(
            "/api/simulation/create",
            json={"project_id": "proj_fasttrack", "graph_id": "graph_fasttrack"},
        ).get_json()["data"]["simulation_id"]

        # Embedding guard still blocks non-degraded generation
        blocked = client.post(
            "/api/report/generate",
            json={"simulation_id": sim_id, "evidence_only": False, "request_key": "forecast-blocked"},
        )
        assert blocked.status_code == 409
        assert not dispatched

        # Non-evidence_only with allow_degraded preserves default disable_interviews=False
        allowed = client.post(
            "/api/report/generate",
            json={
                "simulation_id": sim_id,
                "evidence_only": False,
                "allow_degraded": True,
                "request_key": "forecast-degraded",
            },
        )
        assert allowed.status_code == 200, allowed.get_json()
        assert allowed.get_json()["data"]["evidence_only"] is False
        assert allowed.get_json()["data"]["report_mode"] == "market_prediction"
        task_id, worker_fn = dispatched[0]
        with TaskManager().attempt(task_id).bind():
            worker_fn()
        assert captured_agent_kwargs[0]["evidence_only"] is False
        assert captured_agent_kwargs[0]["disable_interviews"] is False
    finally:
        runtime.close()
