"""Server-Sent Events (SSE) live progress streaming endpoints.

Provides lightweight, zero-dependency real-time progress streams for reports,
simulations, and background tasks alongside the existing polling endpoints.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, Generator, Optional

from flask import Response, jsonify, request, stream_with_context

from . import stream_bp
from .report import resolve_report_progress
from ..config import Config
from ..models.task import TaskManager
from ..services.report_agent import ReportManager
from ..services.simulation_runner import SimulationRunner
from ..services.workspace import visible

_TERMINAL_REPORT_STATES = frozenset({"completed", "needs_review", "failed", "cancelled", "stopped", "interrupted"})
_TERMINAL_SIM_STATES = frozenset({"completed", "failed", "stopped", "cancelled", "interrupted"})
_TERMINAL_TASK_STATES = frozenset({"completed", "failed", "cancelled"})


def _parse_stream_bounds() -> tuple[float, float]:
    raw_poll = request.args.get("poll_interval", default=0.5, type=float)
    poll_interval = max(0.05, min(5.0, float(raw_poll if raw_poll is not None else 0.5)))

    cap = max(1.0, float(getattr(Config, "SSE_MAX_STREAM_SECONDS", 300) or 300))
    raw_max = request.args.get("max_seconds", default=min(120.0, cap), type=float)
    max_seconds = max(0.1, min(cap, float(raw_max if raw_max is not None else min(120.0, cap))))
    return poll_interval, max_seconds


def _sse_frame(event: str, payload: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _sse_response(generator: Generator[str, None, None]) -> Response:
    response = Response(stream_with_context(generator), status=200, mimetype="text/event-stream; charset=utf-8")
    response.headers["Cache-Control"] = "no-cache, no-store"
    response.headers["X-Accel-Buffering"] = "no"
    return response


def _bounded_sse_stream(
    fetch_snapshot: Callable[[], Optional[Dict[str, Any]]],
    *,
    is_terminal: Callable[[Dict[str, Any]], bool],
    poll_interval: float,
    max_seconds: float,
    heartbeat_interval: float = 15.0,
) -> Generator[str, None, None]:
    deadline = time.monotonic() + max_seconds
    last_heartbeat = time.monotonic()
    last_encoded: Optional[str] = None
    last_snapshot: Optional[Dict[str, Any]] = None

    while True:
        snapshot = fetch_snapshot()
        if snapshot is None:
            yield _sse_frame("done", {"reason": "not_found", "last": last_snapshot})
            return

        encoded = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, default=str)
        terminal = is_terminal(snapshot)
        if encoded != last_encoded:
            last_encoded = encoded
            last_snapshot = snapshot
            if terminal:
                yield (
                    _sse_frame("progress", snapshot)
                    + _sse_frame("done", {"reason": "terminal", "data": snapshot})
                )
                return
            yield _sse_frame("progress", snapshot)
            last_heartbeat = time.monotonic()
        elif terminal:
            yield _sse_frame("done", {"reason": "terminal", "data": snapshot})
            return

        now = time.monotonic()
        if now >= deadline:
            yield _sse_frame("done", {"reason": "timeout", "data": last_snapshot})
            return

        if now - last_heartbeat >= heartbeat_interval:
            yield ": heartbeat\n\n"
            last_heartbeat = now

        time.sleep(min(poll_interval, max(0.01, deadline - time.monotonic())))


@stream_bp.route("/report/<report_id>", methods=["GET"])
def stream_report_progress(report_id: str):
    """Stream live report generation progress over Server-Sent Events."""
    if not visible("report", report_id):
        return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404

    def _fetch() -> Optional[Dict[str, Any]]:
        progress = resolve_report_progress(report_id)
        if progress is not None:
            return progress
        report = ReportManager.get_report(report_id)
        if report is None:
            return None
        return {
            "report_id": report.report_id,
            "status": report.status.value,
            "progress": 100 if report.status.value in {"completed", "needs_review"} else 0,
            "message": report.error or report.status.value,
        }

    initial = _fetch()
    if initial is None:
        return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404

    poll_interval, max_seconds = _parse_stream_bounds()

    def _is_terminal(snap: Dict[str, Any]) -> bool:
        if isinstance(snap.get("terminal"), bool):
            return snap["terminal"]
        status = str(snap.get("effective_status") or snap.get("status") or "").strip().lower()
        return status in _TERMINAL_REPORT_STATES

    return _sse_response(
        _bounded_sse_stream(
            _fetch,
            is_terminal=_is_terminal,
            poll_interval=poll_interval,
            max_seconds=max_seconds,
        )
    )


@stream_bp.route("/simulation/<simulation_id>", methods=["GET"])
def stream_simulation_progress(simulation_id: str):
    """Stream live simulation round/action state over Server-Sent Events."""
    if not visible("simulation", simulation_id):
        return jsonify({"success": False, "error": f"Simulation does not exist: {simulation_id}"}), 404

    def _fetch() -> Optional[Dict[str, Any]]:
        state = SimulationRunner.get_run_state(simulation_id)
        if state is None:
            return None
        return state.to_dict() if hasattr(state, "to_dict") else dict(state)

    if _fetch() is None:
        return jsonify({"success": False, "error": f"No active or saved run state for simulation: {simulation_id}"}), 404

    poll_interval, max_seconds = _parse_stream_bounds()

    def _is_terminal(snap: Dict[str, Any]) -> bool:
        status = str(snap.get("runner_status") or snap.get("status") or "").strip().lower()
        return status in _TERMINAL_SIM_STATES

    return _sse_response(
        _bounded_sse_stream(
            _fetch,
            is_terminal=_is_terminal,
            poll_interval=poll_interval,
            max_seconds=max_seconds,
        )
    )


@stream_bp.route("/task/<task_id>", methods=["GET"])
def stream_task_progress(task_id: str):
    """Stream live background task status (graph build, ontology, prepare) over SSE."""
    tasks = TaskManager()

    def _fetch() -> Optional[Dict[str, Any]]:
        task = tasks.get_task(task_id)
        if task is None:
            return None
        return task.to_dict()

    if _fetch() is None:
        return jsonify({"success": False, "error": f"Task does not exist: {task_id}"}), 404

    poll_interval, max_seconds = _parse_stream_bounds()

    def _is_terminal(snap: Dict[str, Any]) -> bool:
        status = str(snap.get("status") or "").strip().lower()
        return status in _TERMINAL_TASK_STATES

    return _sse_response(
        _bounded_sse_stream(
            _fetch,
            is_terminal=_is_terminal,
            poll_interval=poll_interval,
            max_seconds=max_seconds,
        )
    )
