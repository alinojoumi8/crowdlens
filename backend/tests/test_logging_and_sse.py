"""Tests for JSON structured logging (LOG_FORMAT=json) and SSE live progress streaming (/api/stream/*)."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

from flask import Flask, g

from app.api import stream_bp
from app.models.task import TaskManager, TaskStatus
from app.services.report_agent import ReportManager
from app.services.simulation_runner import SimulationRunner
from app.services.task_execution import TaskRuntime
from app.storage.control_db import ControlDatabase
from app.utils.logger import JsonLogFormatter, configure_logger_format, resolve_log_format, setup_logger


def _parse_sse_events(body: str):
    events = []
    current_event = None
    current_data = []
    for line in body.splitlines():
        if line.startswith("event:"):
            current_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            current_data.append(line.split(":", 1)[1].strip())
        elif line == "" and current_event is not None:
            raw = "\n".join(current_data)
            events.append((current_event, json.loads(raw) if raw else None))
            current_event = None
            current_data = []
    return events


def test_json_log_formatter_enriches_request_extra_and_exception(monkeypatch):
    monkeypatch.setenv("LOG_FORMAT", "json")
    assert resolve_log_format() == "json"
    assert resolve_log_format("text") == "text"

    app = Flask(__name__)
    formatter = JsonLogFormatter()
    with app.test_request_context("/api/status"):
        g.request_id = "req_json_test_01"
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            import sys
            record = logging.LogRecord(
                name="crowdlens.test",
                level=logging.ERROR,
                pathname=__file__,
                lineno=42,
                msg="Structured log %s",
                args=("check",),
                exc_info=sys.exc_info(),
            )
            record.custom_metric = 7
            rendered = formatter.format(record)

    parsed = json.loads(rendered)
    assert parsed["level"] == "ERROR"
    assert parsed["logger"] == "crowdlens.test"
    assert parsed["message"] == "Structured log check"
    assert parsed["request_id"] == "req_json_test_01"
    assert parsed["extra"]["custom_metric"] == 7
    assert "RuntimeError: boom" in parsed["exception"]
    assert parsed["timestamp"].endswith("Z")

    # Logger setup and reconfiguration switch cleanly between json and text
    test_logger = setup_logger("crowdlens.test_format_switch", log_format="json")
    assert all(isinstance(h.formatter, JsonLogFormatter) for h in test_logger.handlers)
    configure_logger_format(test_logger, "text")
    assert all(not isinstance(h.formatter, JsonLogFormatter) for h in test_logger.handlers)


def test_sse_stream_report_simulation_and_task_endpoints(tmp_path, monkeypatch):
    repository = ControlDatabase(tmp_path / "control.sqlite")
    runtime = TaskRuntime(repository)
    monkeypatch.setattr(TaskManager, "_repository", repository)
    monkeypatch.setattr(TaskManager, "_runtime", runtime)

    app = Flask(__name__)
    app.register_blueprint(stream_bp, url_prefix="/api/stream")
    client = app.test_client()

    try:
        # 404 on missing resources (never hangs)
        assert client.get("/api/stream/report/report_nonexistent").status_code == 404
        assert client.get("/api/stream/simulation/sim_nonexistent").status_code == 404
        assert client.get("/api/stream/task/task_nonexistent").status_code == 404

        # Report stream emits live progress transition then terminal done event
        report_states = iter([
            {"report_id": "report_sse_1", "status": "generating", "progress": 35, "message": "Section 1"},
            {"report_id": "report_sse_1", "status": "generating", "progress": 70, "message": "Section 2"},
            {"report_id": "report_sse_1", "status": "completed", "progress": 100, "message": "Done"},
        ])
        last_rep = {"report_id": "report_sse_1", "status": "completed", "progress": 100, "message": "Done"}

        def fake_report_progress(rid):
            if rid != "report_sse_1":
                return None
            return next(report_states, last_rep)

        monkeypatch.setattr(ReportManager, "get_progress", classmethod(lambda cls, rid: fake_report_progress(rid)))

        resp = client.get("/api/stream/report/report_sse_1?poll_interval=0.05&max_seconds=5")
        assert resp.status_code == 200
        assert "text/event-stream" in resp.content_type
        assert "no-cache" in resp.headers.get("Cache-Control", "")
        events = _parse_sse_events(resp.get_data(as_text=True))
        progress_events = [data for ev, data in events if ev == "progress"]
        done_events = [data for ev, data in events if ev == "done"]
        assert len(progress_events) >= 2
        assert progress_events[-1]["status"] == "completed"
        assert done_events[-1]["reason"] == "terminal"

        # Simulation stream emits terminal state cleanly
        sim_state = SimpleNamespace(
            to_dict=lambda: {"simulation_id": "sim_sse_1", "runner_status": "completed", "current_round": 4}
        )
        monkeypatch.setattr(
            SimulationRunner,
            "get_run_state",
            classmethod(lambda cls, sid: sim_state if sid == "sim_sse_1" else None),
        )
        sim_resp = client.get("/api/stream/simulation/sim_sse_1?poll_interval=0.05&max_seconds=5")
        assert sim_resp.status_code == 200
        sim_events = _parse_sse_events(sim_resp.get_data(as_text=True))
        assert sim_events[0][0] == "progress"
        assert sim_events[0][1]["current_round"] == 4
        assert sim_events[-1][0] == "done"
        assert sim_events[-1][1]["reason"] == "terminal"

        # Task stream terminates cleanly on bounded timeout when still running
        tm = TaskManager()
        task_id = tm.create_task("graph_build", {"project_id": "proj_sse"})
        tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=40, message="Extracting entities")
        task_resp = client.get(f"/api/stream/task/{task_id}?poll_interval=0.05&max_seconds=0.15")
        assert task_resp.status_code == 200
        task_events = _parse_sse_events(task_resp.get_data(as_text=True))
        assert task_events[0][0] == "progress"
        assert task_events[0][1]["progress"] == 40
        assert task_events[-1][0] == "done"
        assert task_events[-1][1]["reason"] == "timeout"

        # Interrupted report status is treated as terminal immediately (not timeout)
        monkeypatch.setattr(
            ReportManager,
            "get_progress",
            classmethod(
                lambda cls, rid: {"report_id": rid, "status": "interrupted", "progress": 50}
                if rid == "report_interrupted"
                else None
            ),
        )
        int_resp = client.get("/api/stream/report/report_interrupted?poll_interval=0.05&max_seconds=2")
        assert int_resp.status_code == 200
        int_events = _parse_sse_events(int_resp.get_data(as_text=True))
        assert int_events[-1][0] == "done"
        assert int_events[-1][1]["reason"] == "terminal"

        # Task-reconciled report state: a failed bound task overlays interrupted/terminal=True
        # over a stale 'generating' progress.json snapshot, and an active recovery task overlays
        # effective_status='queued', terminal=False over an old 'failed' snapshot.
        failed_tid = tm.create_task("report_generate", {"report_id": "report_dead_worker"})
        tm.fail_task(failed_tid, "worker lost")
        monkeypatch.setattr(
            runtime,
            "binding",
            lambda key: {"task_id": failed_tid} if key == "report:report_dead_worker" else None,
        )
        monkeypatch.setattr(
            ReportManager,
            "get_progress",
            classmethod(
                lambda cls, rid: {"report_id": rid, "status": "generating", "progress": 40}
                if rid == "report_dead_worker"
                else None
            ),
        )
        dead_resp = client.get("/api/stream/report/report_dead_worker?poll_interval=0.05&max_seconds=2")
        assert dead_resp.status_code == 200
        dead_events = _parse_sse_events(dead_resp.get_data(as_text=True))
        assert dead_events[0][1]["effective_status"] == "interrupted"
        assert dead_events[-1][1]["reason"] == "terminal"

        # Quota-managed cheap_reads exemption: opening a stream does NOT call begin_operation
        from app.api.execution import install_workflow_controls
        from app.services import administrator_quotas as quotas

        qapp = Flask(__name__)
        qapp.config["CONTROL_DB_PATH"] = str(tmp_path / "control.sqlite")
        qapp.extensions["control_db"] = repository
        qapp.register_blueprint(stream_bp, url_prefix="/api/stream")
        install_workflow_controls(qapp)

        begin_calls = []
        monkeypatch.setattr(quotas, "begin_operation", lambda *a, **kw: begin_calls.append((a, kw)) or None)
        qclient = qapp.test_client()
        qresp = qclient.get(f"/api/stream/task/{task_id}?poll_interval=0.05&max_seconds=0.1")
        assert qresp.status_code == 200
        assert begin_calls == []
    finally:
        runtime.close()
