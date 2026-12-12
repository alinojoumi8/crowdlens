"""
Report API Routes
Provides interfaces for simulation report generation, retrieval, and conversation
"""

import copy
import os
import hashlib
import json
import math
import re
import traceback
import threading
from flask import request, jsonify, send_file, current_app, Response

from . import report_bp
from ..config import Config
from ..services.task_execution import TaskBusy
from ..services.report_agent import ReportAgent, ReportManager, ReportStatus, normalize_report_mode, normalize_report_depth
from ..services.model_diff_service import (
    compare_reports,
    list_comparable_reports,
    list_configured_comparison_providers,
    resolve_provider_credentials,
)
from ..services.forecasting import (
    infer_report_mode_from_forecast,
    is_qualitative_only_requirement,
    load_simulation_config,
    normalize_forecast_settings,
)
from ..services.simulation_manager import SimulationManager
from ..models.project import ProjectManager
from ..models.task import TaskManager, TaskStatus
from ..services.graph_tools import GraphToolsService
from ..services.proposal_store import ProposalError
from ..utils.logger import get_logger
from ..utils.llm_client import EmptyLLMResponseError, LLMClient
from ..services.legal_authorities import normalize_legal_authorities, authority_digest

logger = get_logger('crowdlens.api.report')


class ReportRequestConflict(ValueError):
    pass


def _generation_replay(task_manager, request_key, fingerprint):
    """Called under the shared task gate; task metadata survives response loss."""
    if not request_key:
        return None
    for task in task_manager.runtime.records():
        metadata = task.get('metadata') or {}
        if task.get('task_type') != 'report_generate' or metadata.get('request_key') != request_key:
            continue
        if metadata.get('request_fingerprint') != fingerprint:
            raise ReportRequestConflict('request_key_conflict')
        result = task.get('result') or {}
        active = task['status'] in {'pending', 'processing'}
        return jsonify(success=True, data={
            **{key: metadata[key] for key in ('simulation_id', 'report_id', 'report_mode', 'report_depth')},
            'evidence_only': bool(metadata.get('evidence_only', False)),
            'task_id': task['task_id'],
            'status': 'generating' if active else result.get('status', task['status']),
            'error': task.get('error'), 'reused_task': True,
            'already_generated': task['status'] == 'completed',
            'message': 'Existing generation request; no new work dispatched',
        })
    return None


def _json_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _record_case_snapshot(report):
    """Persist a prediction snapshot onto the report's case version (if the report's
    simulation belongs to a case) so cross-version prediction comparison has real data.

    Best-effort: a storage error here must never fail an otherwise-successful report.
    """
    try:
        if not report or getattr(report, "evidence_only", False):
            return
        forecast = getattr(report, "forecast", None)
        if not isinstance(forecast, dict) or not forecast:
            return
        if forecast.get("status") == "unavailable":
            return
        raw_probs = forecast.get("probabilities")
        has_probs = isinstance(raw_probs, list) and any(
            isinstance(row, dict)
            and str(row.get("outcome") or "").strip()
            and isinstance(row.get("probability"), (int, float))
            and not isinstance(row.get("probability"), bool)
            and math.isfinite(float(row.get("probability")))
            for row in raw_probs
        )
        numeric = forecast.get("numeric") if isinstance(forecast.get("numeric"), dict) else {}
        pe = numeric.get("point_estimate")
        has_numeric = (
            isinstance(pe, (int, float))
            and not isinstance(pe, bool)
            and math.isfinite(float(pe))
        )
        if not has_probs and not has_numeric:
            return
        state = SimulationManager().get_simulation(report.simulation_id)
        if not state or not getattr(state, "project_id", None):
            return
        project = ProjectManager.get_project(state.project_id)
        if not project or not project.case_id or not project.case_version_id:
            return
        from ..models.case import CaseManager, build_prediction_snapshot
        snapshot = build_prediction_snapshot(
            forecast,
            report_id=report.report_id,
            simulation_id=report.simulation_id,
        )
        CaseManager.record_prediction_snapshot(
            project.case_id,
            project.case_version_id,
            snapshot,
            report_id=report.report_id,
            simulation_id=report.simulation_id,
        )
        logger.info(
            "Recorded prediction snapshot: case=%s version=%s report=%s",
            project.case_id, project.case_version_id, report.report_id,
        )
    except Exception as exc:
        logger.warning("Failed to record case prediction snapshot: %s", exc)


# ============== Report Generation Interface ==============

@report_bp.route('/generate', methods=['POST'])
def generate_report():
    try:
        data = request.get_json() or {}
        simulation_id = data.get('simulation_id')
        if not simulation_id:
            return jsonify({"success": False, "error": "Please provide simulation_id"}), 400

        raw_evidence_only = data.get('evidence_only')
        if raw_evidence_only is not None and type(raw_evidence_only) is not bool:
            return jsonify(success=False, error='invalid_evidence_only'), 400
        legal_authorities = data.get('legal_authorities', [])
        try:
            reference_digest = authority_digest(normalize_legal_authorities(legal_authorities))
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400
        force_regenerate = data.get('force_regenerate', False)
        requested_report_mode = data.get('report_mode')
        report_mode = normalize_report_mode(requested_report_mode)
        requested_report_depth = data.get('report_depth')
        report_depth = normalize_report_depth(requested_report_depth)
        manager = SimulationManager()
        state = manager.get_simulation(simulation_id)
        if not state:
            return jsonify({"success": False, "error": f"Simulation does not exist: {simulation_id}"}), 404

        project = ProjectManager.get_project(state.project_id) if getattr(state, "project_id", None) else None
        raw_simulation_config = load_simulation_config(simulation_id)
        simulation_config = raw_simulation_config if isinstance(raw_simulation_config, dict) else {}
        sim_requirement = (
            simulation_config.get("simulation_requirement")
            or getattr(state, "simulation_requirement", "")
            or (getattr(project, "simulation_requirement", "") if project else "")
            or ""
        )
        evidence_only = (
            raw_evidence_only
            if raw_evidence_only is not None
            else is_qualitative_only_requirement(sim_requirement)
        )
        if not requested_report_depth:
            report_depth = normalize_report_depth(
                simulation_config.get("report_depth")
                or (simulation_config.get("prediction_settings") or {}).get("report_depth")
            )
        if not requested_report_mode:
            forecast_settings = normalize_forecast_settings(
                simulation_config,
                simulation_requirement=sim_requirement,
            )
            report_mode = normalize_report_mode(
                simulation_config.get("report_mode")
                or (simulation_config.get("prediction_settings") or {}).get("report_mode")
                or infer_report_mode_from_forecast(forecast_settings.forecast_mode)
            )
        default_disable_interviews = bool(
            evidence_only and (not simulation_config or simulation_config.get("_unprepared_shell"))
        )
        disable_interviews = _json_bool(data.get("disable_interviews"), default_disable_interviews)

        request_key = data.get('request_key')
        if reference_digest and report_mode != 'legal_case':
            return jsonify(success=False, error='legal_authorities_require_legal_case_mode'), 400
        if request_key is not None and (not isinstance(request_key, str)
                or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', request_key)):
            return jsonify(success=False, error='invalid_request_key'), 400
        fingerprint = hashlib.sha256(json.dumps({
            'simulation_id': simulation_id, 'report_mode': report_mode,
            'report_depth': report_depth, 'force_regenerate': bool(force_regenerate),
            **({'evidence_only': True} if evidence_only else {}),
            **({'authority_digest': reference_digest} if reference_digest else {}),
            'disable_interviews': disable_interviews,
            **{key: _json_bool(data.get(key), False) for key in
               ('strict_antirepetition', 'allow_degraded')},
        }, sort_keys=True).encode()).hexdigest()
        task_manager = TaskManager()
        with task_manager.runtime.gate():
            task_manager.reconcile()
            replay = _generation_replay(task_manager, request_key, fingerprint)
            if replay is not None:
                return replay

        if not force_regenerate:
            existing_report = ReportManager.get_report_by_simulation(simulation_id, report_mode=report_mode, report_depth=report_depth,
                                                                     evidence_only=evidence_only, authority_digest=reference_digest)
            if (
                existing_report
                and existing_report.report_mode == report_mode
                and existing_report.report_depth == report_depth
                and existing_report.status in [ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW]
                and (existing_report.source_grounding or {}).get('authority_digest') == reference_digest
            ):
                existing_issues = ReportManager.validate_report_output(existing_report)
                blocking_issues = [issue for issue in existing_issues if issue.get("blocking")]
                if blocking_issues:
                    return jsonify({"success": False, "error": "Existing report has validation issues. Regenerate it with force_regenerate=true.", "data": {
                        "simulation_id": simulation_id,
                        "report_id": existing_report.report_id,
                        "validation_issues": existing_issues,
                    }}), 409
                return jsonify({"success": True, "data": {
                    "simulation_id": simulation_id,
                    "report_id": existing_report.report_id,
                    "status": existing_report.status.value,
                    "report_mode": existing_report.report_mode,
                    "report_depth": existing_report.report_depth,
                    "evidence_only": bool(existing_report.evidence_only),
                    "message": "Report already exists",
                    "already_generated": True
                }})

        if not project:
            return jsonify({"success": False, "error": f"Project does not exist: {state.project_id}"}), 404

        graph_id = state.graph_id or project.graph_id
        if graph_id != project.graph_id:
            return jsonify(success=False, error='graph_scope_mismatch'), 409
        if not graph_id:
            return jsonify({"success": False, "error": "Missing graph ID, please ensure graph is built"}), 400

        simulation_requirement = project.simulation_requirement
        if not simulation_requirement:
            return jsonify({"success": False, "error": "Missing simulation requirement description"}), 400

        import uuid
        report_id = f"report_{uuid.uuid4().hex[:12]}"
        from ..services.workspace import register
        register('report', report_id, parents=[('simulation', simulation_id), ('project', state.project_id), ('graph', graph_id)])

        # Initialize graph_tools in Flask context BEFORE spawning thread
        # (current_app is not available inside background threads)
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            return jsonify({"success": False, "error": "GraphStorage not initialized - check Neo4j connection"}), 500

        embedding_status = storage.get_embedding_status(graph_id)
        allow_degraded = _json_bool(data.get("allow_degraded"), False)
        project_build_settings = getattr(project, "graph_build_settings", None)
        if not isinstance(project_build_settings, dict):
            project_build_settings = {}
        keyword_only_graph = (
            embedding_status.get("mode") == "keyword_only"
            or embedding_status.get("provider") == "none"
            or project_build_settings.get("embedding_mode") == "keyword_only"
        )
        total_graph_items = int(embedding_status.get("node_count") or 0) + int(
            embedding_status.get("relationship_count") or 0
        )
        safe_to_report = bool(embedding_status.get("safe_to_report")) or (
            keyword_only_graph
            and bool(embedding_status.get("compatible", True))
            and total_graph_items > 0
        )
        if not safe_to_report and not allow_degraded:
            return jsonify({
                "success": False,
                "error": "Graph is not ready for semantic report generation. Rebuild or re-embed the graph first.",
                "data": {
                    "graph_id": graph_id,
                    "embedding_status": embedding_status,
                    "hint": f"POST /api/graph/{graph_id}/reembed or run scripts/reembed_graph.py --graph-id {graph_id}"
                }
            }), 409

        graph_tools = GraphToolsService(storage=storage)

        with task_manager.runtime.gate():
            # Recheck after preflight: another HTTP process may have admitted it.
            replay = _generation_replay(task_manager, request_key, fingerprint)
            if replay is not None:
                return replay
            task_id = task_manager.create_task(
                task_type="report_generate",
                metadata={
                    "simulation_id": simulation_id,
                    "graph_id": graph_id,
                    "report_id": report_id,
                    "report_mode": report_mode,
                    "report_depth": report_depth,
                    "evidence_only": evidence_only,
                    "request_key": request_key,
                    "request_fingerprint": fingerprint,
                },
                resources=[{"key":"report:"+report_id, "root":ReportManager._get_reports_dir()},
                           {"key":"report-generation:"+simulation_id}]
            )

        def run_generate():
            try:
                task_manager.update_task(task_id, status=TaskStatus.PROCESSING, progress=0, message="Initializing Report Agent...")
                agent = ReportAgent(
                    graph_id=graph_id,
                    simulation_id=simulation_id,
                    simulation_requirement=simulation_requirement,
                    graph_tools=graph_tools,
                    disable_interviews=disable_interviews,
                    strict_antirepetition=_json_bool(data.get("strict_antirepetition"), False),
                    report_mode=report_mode,
                    report_depth=report_depth,
                    evidence_only=evidence_only,
                    legal_authorities=legal_authorities,
                )
                def progress_callback(stage, progress, message):
                    task_manager.update_task(task_id, progress=progress, message=f"[{stage}] {message}")
                report = agent.generate_report(progress_callback=progress_callback, report_id=report_id)
                ReportManager.save_report(report)
                if report.status in [ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW]:
                    _record_case_snapshot(report)
                    task_manager.complete_task(task_id, result={
                        "report_id": report.report_id,
                        "simulation_id": simulation_id,
                        "status": report.status.value,
                        "forecast": report.forecast,
                        "timing": report.timing,
                    })
                else:
                    task_manager.fail_task(task_id, report.error or "Report generation failed")
            except Exception as e:
                logger.error(f"Report generation failed: {str(e)}")
                task_manager.fail_task(task_id, str(e))

        task_manager.start_task(task_id, run_generate)

        return jsonify({"success": True, "data": {
            "simulation_id": simulation_id,
            "report_id": report_id,
            "task_id": task_id,
            "status": "generating",
            "report_mode": report_mode,
            "report_depth": report_depth,
            "evidence_only": evidence_only,
            "message": "Report generation task started. Query progress via /api/report/generate/status",
            "already_generated": False
        }})

    except ReportRequestConflict as exc:
        return jsonify(success=False, error=str(exc)), 409
    except TaskBusy:
        return jsonify(success=False, error='resource_has_active_task'), 409
    except Exception as e:
        logger.error(f"Failed to start report generation task: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/generate/status', methods=['POST'])
def get_generate_status():
    try:
        data = request.get_json() or {}
        task_id = data.get('task_id')
        simulation_id = data.get('simulation_id')

        if simulation_id:
            existing_report = ReportManager.get_report_by_simulation(simulation_id)
            if existing_report and existing_report.status in [ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW]:
                return jsonify({"success": True, "data": {
                    "simulation_id": simulation_id,
                    "report_id": existing_report.report_id,
                    "status": existing_report.status.value,
                    "progress": 100,
                    "message": "Report generated",
                    "already_completed": True
                }})

        if not task_id:
            return jsonify({"success": False, "error": "Please provide task_id or simulation_id"}), 400

        task_manager = TaskManager()
        task = task_manager.get_task(task_id)
        if not task:
            return jsonify({"success": False, "error": f"Task does not exist: {task_id}"}), 404

        return jsonify({"success": True, "data": task.to_dict()})

    except Exception as e:
        logger.error(f"Failed to query task status: {str(e)}")
        return jsonify({"success": False, "error": str(e)}), 500


from ..services.report_semantics import current_review

# ============== Report Retrieval Interface ==============

@report_bp.route('/<report_id>', methods=['GET'])
def get_report(report_id: str):
    try:
        report = ReportManager.get_report(report_id)
        if not report:
            # Admission is durable before the worker writes its first outline.
            # Expose that pending state rather than a transient missing report.
            for task in TaskManager().list_tasks(task_type="report_generate"):
                metadata = task.get("metadata") or {}
                if (metadata.get("report_id") == report_id
                        and task.get("status") in ("pending", "processing")):
                    return jsonify(success=True, data={
                        "report_id": report_id, "simulation_id": metadata.get("simulation_id"),
                        "graph_id": metadata.get("graph_id"), "status": "planning",
                        "report_mode": metadata.get("report_mode"),
                        "report_depth": metadata.get("report_depth"),
                        "evidence_only": metadata.get("evidence_only", False),
                        "outline": None, "markdown_content": "", "pending": True,
                    }), 202
            return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404
        return jsonify({"success": True, "data": {**report.to_dict(), 'current_review': current_review(report, ReportManager._get_reports_dir())}})
    except Exception as e:
        logger.error(f"Failed to get report: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/by-simulation/<simulation_id>', methods=['GET'])
def get_report_by_simulation(simulation_id: str):
    try:
        report = ReportManager.get_report_by_simulation(simulation_id)
        if not report:
            return jsonify({"success": False, "error": f"No report available for this simulation: {simulation_id}", "has_report": False}), 404
        return jsonify({"success": True, "data": {**report.to_dict(), 'current_review': current_review(report, ReportManager._get_reports_dir())}})
    except Exception as e:
        logger.error(f"Failed to get report: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/list', methods=['GET'])
def list_reports():
    try:
        simulation_id = request.args.get('simulation_id')
        limit = request.args.get('limit', 50, type=int)
        reports = ReportManager.list_reports(simulation_id=simulation_id, limit=limit)
        return jsonify({"success": True, "data": [r.to_dict() for r in reports], "count": len(reports)})
    except Exception as e:
        logger.error(f"Failed to list reports: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/compare-models/candidates', methods=['GET'])
def list_model_diff_candidates():
    try:
        simulation_id = request.args.get('simulation_id') or None
        limit = request.args.get('limit', 100, type=int) or 100
        reports = list_comparable_reports(simulation_id=simulation_id, limit=max(1, min(limit, 200)))
        return jsonify({"success": True, "data": {"reports": reports, "total": len(reports)}})
    except Exception as e:
        logger.error(f"Failed to list comparable reports: {str(e)}")
        return jsonify({"success": False, "error": str(e)}), 500


@report_bp.route('/compare-models/providers', methods=['GET'])
def list_model_diff_providers():
    try:
        providers = list_configured_comparison_providers()
        return jsonify({"success": True, "data": {"providers": providers, "total": len(providers)}})
    except Exception as e:
        logger.error(f"Failed to list configured comparison providers: {str(e)}")
        return jsonify({"success": False, "error": str(e)}), 500


@report_bp.route('/compare-models/run', methods=['POST'])
def run_model_diff_comparison():
    """Launch a bounded second-model report run on the same simulation as an existing report."""
    import uuid
    from ..services.workflow_execution import WorkflowHalt, execution_scope
    from ..services.workspace import register

    data = request.get_json(silent=True) or {}
    source_report_id = str(data.get("source_report_id") or "").strip()
    provider = str(data.get("provider") or "").strip().lower()
    model = str(data.get("model") or "").strip()
    confirmed = data.get("confirmed") is True
    report_depth = normalize_report_depth(data.get("report_depth") or "fast")

    if not confirmed:
        return jsonify({"success": False, "error": "Explicit workflow confirmation (confirmed: true) is required."}), 400
    if not source_report_id:
        return jsonify({"success": False, "error": "source_report_id is required."}), 400

    source_report = ReportManager.get_report(source_report_id)
    if not source_report:
        return jsonify({"success": False, "error": f"Report does not exist: {source_report_id}"}), 404

    try:
        creds = resolve_provider_credentials(provider)
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400

    resolved_model = model or creds["default_model"]
    if not resolved_model or len(resolved_model) > 200:
        return jsonify({"success": False, "error": "Invalid model name."}), 400

    try:
        max_requests = int(data.get("max_requests") or 15)
        max_seconds = int(data.get("max_seconds") or 240)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "max_requests and max_seconds must be integers."}), 400
    max_requests = max(3, min(max_requests, 60))
    max_seconds = max(30, min(max_seconds, 900))

    storage = current_app.extensions.get("neo4j_storage")
    if not storage:
        return jsonify({"success": False, "error": "GraphStorage not initialized"}), 503

    new_report_id = f"report_{uuid.uuid4().hex[:12]}"
    request_key = str(data.get("request_key") or f"xmodel_{uuid.uuid4().hex[:12]}").strip()[:120]

    ledger = current_app.extensions.get("workflow_ledger")
    workflow = None
    if ledger is not None:
        try:
            workflow = ledger.authorize(
                request_key=request_key,
                provider=creds["provider"],
                model=resolved_model,
                base_url=creds["base_url"],
                input_description=f"Cross-Model Diff ({creds['provider']}/{resolved_model}) vs {source_report_id}",
                max_requests=max_requests,
                max_seconds=max_seconds,
                confirmed=True,
            )
        except WorkflowHalt as halt:
            return jsonify({"success": False, "error": halt.reason, "workflow_id": halt.workflow_id}), 409
        except ValueError as exc:
            return jsonify({"success": False, "error": str(exc)}), 400

    register("report", new_report_id)
    ReportManager.update_progress(
        new_report_id,
        "pending",
        0,
        f"Queued {creds['label']} ({resolved_model}) comparison report...",
        completed_sections=[],
    )
    baseline_authorities = (
        list((source_report.source_grounding or {}).get("authority_sources") or [])
        if source_report.report_mode == "legal_case"
        else []
    )
    task_manager = TaskManager()
    task_metadata = {
        "simulation_id": source_report.simulation_id,
        "report_id": new_report_id,
        "source_report_id": source_report_id,
        "provider": creds["provider"],
        "model": resolved_model,
        "report_depth": report_depth,
    }
    task_resources = [
        {"key": f"report:{new_report_id}", "root": str(ReportManager._get_reports_dir())},
    ]
    try:
        if ledger is not None and workflow is not None:
            with execution_scope(ledger, workflow["workflow_id"], workflow["epoch"]):
                task_id = task_manager.create_task(
                    task_type="report_generate",
                    metadata=task_metadata,
                    resources=task_resources,
                )
        else:
            task_id = task_manager.create_task(
                task_type="report_generate",
                metadata=task_metadata,
                resources=task_resources,
            )
    except WorkflowHalt as halt:
        return jsonify({"success": False, "error": halt.reason, "workflow_id": halt.workflow_id}), 409

    def _run_comparison():
        try:
            task_manager.update_task(
                task_id,
                status=TaskStatus.PROCESSING,
                progress=5,
                message=f"Starting {creds['label']} ({resolved_model}) comparison report...",
            )
            graph_tools = GraphToolsService(storage=storage)
            llm_client = LLMClient(
                api_key=creds["api_key"],
                base_url=creds["base_url"],
                model=resolved_model,
                fallback=False,
                timeout=120,
            )
            agent = ReportAgent(
                graph_id=source_report.graph_id,
                simulation_id=source_report.simulation_id,
                simulation_requirement=source_report.simulation_requirement,
                llm_client=llm_client,
                graph_tools=graph_tools,
                report_mode=source_report.report_mode,
                report_depth=report_depth,
                evidence_only=source_report.evidence_only,
                preserved_authority_sources=baseline_authorities or None,
            )

            def _progress_cb(stage, pct, msg):
                task_manager.update_task(task_id, progress=pct, message=f"[{stage}] {msg}")

            if ledger is not None and workflow is not None:
                with execution_scope(ledger, workflow["workflow_id"], workflow["epoch"]):
                    generated = agent.generate_report(progress_callback=_progress_cb, report_id=new_report_id)
            else:
                generated = agent.generate_report(progress_callback=_progress_cb, report_id=new_report_id)

            task_manager.complete_task(
                task_id,
                {
                    "report_id": generated.report_id,
                    "simulation_id": generated.simulation_id,
                    "status": generated.status.value,
                    "llm_provider": generated.llm_provider,
                    "llm_model": generated.llm_model,
                },
            )
        except Exception as exc:
            logger.error("Cross-Model Diff comparison run %s failed: %s", new_report_id, exc)
            ReportManager.update_progress(new_report_id, "failed", 0, str(exc))
            task_manager.fail_task(task_id, str(exc))

    try:
        if ledger is not None and workflow is not None:
            with execution_scope(ledger, workflow["workflow_id"], workflow["epoch"]):
                task_manager.start_task(task_id, _run_comparison, (), name=f"xmodel-{new_report_id}")
        else:
            task_manager.start_task(task_id, _run_comparison, (), name=f"xmodel-{new_report_id}")
    except TaskBusy as exc:
        return jsonify({"success": False, "error": str(exc)}), 409
    except WorkflowHalt as halt:
        return jsonify({"success": False, "error": halt.reason, "workflow_id": halt.workflow_id}), 409
    return jsonify({
        "success": True,
        "data": {
            "source_report_id": source_report_id,
            "report_id": new_report_id,
            "task_id": task_id,
            "workflow_id": workflow["workflow_id"] if workflow else None,
            "provider": creds["provider"],
            "label": creds["label"],
            "model": resolved_model,
            "report_depth": report_depth,
            "status": "pending",
        },
    }), 202


@report_bp.route('/compare-models', methods=['GET'])
def compare_models_endpoint():
    left_id = (request.args.get('left') or '').strip()
    right_id = (request.args.get('right') or '').strip()
    try:
        diff = compare_reports(left_id, right_id)
        return jsonify({"success": True, "data": diff})
    except ValueError as e:
        code = str(e)
        message = (
            "Select two different reports to compare."
            if code == "same_report_id"
            else "Both 'left' and 'right' report IDs are required."
        )
        return jsonify({"success": False, "error": message, "code": code}), 400
    except FileNotFoundError as e:
        return jsonify({"success": False, "error": str(e)}), 404
    except Exception as e:
        logger.error(f"Failed to compare reports: {str(e)}")
        return jsonify({"success": False, "error": str(e)}), 500


@report_bp.route('/<report_id>/download', methods=['GET'])
def download_report(report_id: str):
    try:
        report = ReportManager.get_report(report_id)
        if not report:
            return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404

        md_path = ReportManager._get_report_markdown_path(report_id)
        if not os.path.exists(md_path):
            import tempfile
            from ..services.quota_io import charge
            charge(len(report.markdown_content.encode('utf-8')))
            with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
                f.write(report.markdown_content)
                temp_path = f.name
            return send_file(temp_path, as_attachment=True, download_name=f"{report_id}.md")

        return send_file(md_path, as_attachment=True, download_name=f"{report_id}.md")

    except Exception as e:
        logger.error(f"Failed to download report: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>/export/web-brief', methods=['GET'])
def export_report_web_brief_route(report_id: str):
    """Export a saved report as a self-contained zero-backend Interactive Web Brief (.html or ?format=json)."""
    try:
        from ..services.web_brief_exporter import export_report_web_brief
        storage = current_app.extensions.get('neo4j_storage')
        exported = export_report_web_brief(report_id, storage=storage)
        if not exported:
            return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404
        payload, html_text, filename = exported
        fmt = (request.args.get('format') or 'html').strip().lower()
        if fmt == 'json':
            response = jsonify({"success": True, "data": payload})
            response.headers['Cache-Control'] = 'no-store'
            return response
        if fmt != 'html':
            return jsonify({"success": False, "error": "Unsupported export format (expected 'html' or 'json')"}), 400
        response = Response(html_text, status=200, mimetype='text/html; charset=utf-8')
        response.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response
    except Exception as e:
        logger.error(f"Failed to export interactive web brief: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>', methods=['DELETE'])
def delete_report(report_id: str):
    try:
        success = ReportManager.delete_report(report_id)
        if not success:
            return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404
        return jsonify({"success": True, "message": f"Report deleted: {report_id}"})
    except ProposalError as exc:
        return jsonify(success=False, error=exc.code), exc.status
    except Exception as e:
        logger.error(f"Failed to delete report: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


# ============== Report Agent Chat Interface ==============

@report_bp.route('/chat', methods=['POST'])
def chat_with_report_agent():
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(success=False, error='invalid_chat_request'), 400
        simulation_id = data.get('simulation_id')
        message = data.get('message')
        chat_history = data.get('chat_history', [])
        report_id = data.get('report_id')

        if (not isinstance(chat_history, list) or len(chat_history) > 100
                or any(not isinstance(item, dict)
                       or set(item) != {'role', 'content'}
                       or item['role'] not in {'user', 'assistant'}
                       or not isinstance(item['content'], str)
                       or len(item['content']) > 15000 for item in chat_history)):
            return jsonify(success=False, error='invalid_chat_history'), 400

        if not isinstance(simulation_id, str) or not simulation_id.strip():
            return jsonify({"success": False, "error": "Please provide simulation_id"}), 400
        if not isinstance(message, str) or not message.strip() or len(message) > 15000:
            return jsonify(success=False, error='Please provide a message of 1 to 15000 characters'), 400

        manager = SimulationManager()
        state = manager.get_simulation(simulation_id)
        if not state:
            return jsonify({"success": False, "error": f"Simulation does not exist: {simulation_id}"}), 404

        project = ProjectManager.get_project(state.project_id)
        if not project:
            return jsonify({"success": False, "error": f"Project does not exist: {state.project_id}"}), 404

        graph_id = state.graph_id or project.graph_id
        if graph_id != project.graph_id:
            return jsonify(success=False, error='graph_scope_mismatch'), 409
        if not graph_id:
            return jsonify({"success": False, "error": "Missing graph ID"}), 400

        simulation_requirement = project.simulation_requirement or ""

        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized - check Neo4j connection")
        graph_tools = GraphToolsService(storage=storage)
        if report_id is not None and (not isinstance(report_id, str) or not report_id):
            return jsonify(success=False, error='invalid_report_id'), 400
        existing_report = (ReportManager.get_report(report_id) if report_id
                           else ReportManager.get_report_by_simulation(simulation_id))
        if report_id and not existing_report:
            return jsonify(success=False, error='report_not_found'), 404
        if existing_report and (existing_report.simulation_id != simulation_id or existing_report.graph_id != graph_id):
            return jsonify(success=False, error='report_scope_mismatch'), 409

        agent = ReportAgent(
            graph_id=graph_id,
            simulation_id=simulation_id,
            simulation_requirement=simulation_requirement,
            graph_tools=graph_tools,
            report_mode=existing_report.report_mode if existing_report else "prediction",
            report_depth=existing_report.report_depth if existing_report else 'standard',
            evidence_only=existing_report.evidence_only if existing_report else False,
            llm_task='chat',
        )

        result = agent.chat(message=message, chat_history=chat_history, report=existing_report)
        return jsonify({"success": True, "data": {"response": result, "simulation_id": simulation_id}})

    except ProposalError as e:
        return jsonify(success=False, error=e.code), e.status
    except Exception as e:
        if isinstance(e, EmptyLLMResponseError):
            return jsonify(success=False, error='The model did not return a usable answer. Please retry the question.'), 502
        logger.error(f"Chat failed: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


# ============== Report Progress and Section Retrieval Interface ==============

def resolve_report_progress(report_id: str):
    """Return task-reconciled report progress shared by polling and SSE streaming."""
    progress = ReportManager.get_progress(report_id)
    if not progress or progress.get('status') not in {'completed', 'needs_review'}:
        tasks = TaskManager()
        binding = tasks.runtime.binding('report:' + report_id)
        task = tasks.get_task(binding['task_id']) if binding else None
        if task and task.status == TaskStatus.FAILED:
            progress = dict(progress or {}, status='interrupted', effective_status='interrupted', terminal=True,
                progress=(progress or {}).get('progress', task.progress), reason=task.error, recovery_requires_action=True,
                message='Partial generation interrupted; explicit recovery required')
        elif task and task.status in {TaskStatus.PENDING, TaskStatus.PROCESSING} and (
                not progress or progress.get('status') in {'interrupted', 'failed', 'cancelled'}):
            progress = dict(progress or {}, effective_status='queued', terminal=False,
                reason=None, recovery_requires_action=False, task_id=task.task_id,
                message='Explicit recovery admitted; waiting for its worker snapshot')
    return progress


@report_bp.route('/<report_id>/progress', methods=['GET'])
def get_report_progress(report_id: str):
    try:
        progress = resolve_report_progress(report_id)
        if not progress:
            return jsonify({"success": False, "error": f"Report does not exist or progress info unavailable: {report_id}"}), 404
        return jsonify({"success": True, "data": progress})
    except Exception as e:
        logger.error(f"Failed to get report progress: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>/sections', methods=['GET'])
def get_report_sections(report_id: str):
    try:
        sections = ReportManager.get_generated_sections(report_id)
        report = ReportManager.get_report(report_id)
        is_complete = report is not None and report.status in [ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW]
        return jsonify({"success": True, "data": {
            "report_id": report_id,
            "sections": sections,
            "total": len(sections),
            "is_complete": is_complete
        }})
    except Exception as e:
        logger.error(f"Failed to get section list: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>/section/<int:section_index>', methods=['GET'])
def get_single_section(report_id: str, section_index: int):
    try:
        section_path = ReportManager._get_section_path(report_id, section_index)
        if not os.path.exists(section_path):
            return jsonify({"success": False, "error": f"Section does not exist: section_{section_index:02d}.md"}), 404
        with open(section_path, 'r', encoding='utf-8') as f:
            content = f.read()
        return jsonify({"success": True, "data": {"filename": f"section_{section_index:02d}.md", "content": content}})
    except Exception as e:
        logger.error(f"Failed to get section content: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>/section/<int:section_index>/regenerate', methods=['POST'])
def regenerate_report_section(report_id: str, section_index: int):
    from ..services.proposal_store import ProposalError
    try:
        data = request.get_json() or {}
        report = ReportManager.get_report(report_id)
        if not report:
            return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404

        if report.revision.get('immutable'):
            raise ProposalError('immutable_revision')
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized - check Neo4j connection")

        disable_interviews = report.report_depth == 'fast' or _json_bool(data.get("disable_interviews"), False)
        strict_antirepetition = _json_bool(data.get("strict_antirepetition"), True)

        agent = ReportAgent(
            graph_id=report.graph_id,
            simulation_id=report.simulation_id,
            simulation_requirement=report.simulation_requirement,
            graph_tools=GraphToolsService(storage=storage),
            disable_interviews=disable_interviews,
            strict_antirepetition=strict_antirepetition,
            report_mode=report.report_mode,
            report_depth=report.report_depth,
            evidence_only=report.evidence_only,
        )
        updated_report = agent.regenerate_section(
            report=report,
            section_index=section_index,
            disable_interviews=disable_interviews,
            strict_antirepetition=strict_antirepetition,
        )
        return jsonify({"success": True, "data": updated_report.to_dict()})
    except ProposalError as e:
        return jsonify({'success': False, 'error': e.code}), e.status
    except Exception as e:
        logger.error(f"Failed to regenerate section: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>/resume', methods=['POST'])
def resume_report(report_id: str):
    from ..services.proposal_store import ProposalError
    try:
        data = request.get_json() or {}
        report = ReportManager.get_report(report_id)
        if not report:
            return jsonify({"success": False, "error": f"Report does not exist: {report_id}"}), 404
        if report.revision.get('immutable'):
            raise ProposalError('immutable_revision')
        progress = ReportManager.get_progress(report_id) or {}
        resumable_statuses = [
            ReportStatus.FAILED,
            ReportStatus.GENERATING,
            ReportStatus.PENDING,
            ReportStatus.INTERRUPTED,
            ReportStatus.STALE,
        ]
        if report.status not in resumable_statuses and not progress.get("is_stale"):
            return jsonify({"success": False, "error": f"Report cannot be resumed from status: {report.status.value}"}), 409

        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized - check Neo4j connection")

        task_manager = TaskManager()
        task_id = task_manager.create_task(
            task_type="report_resume",
            metadata={"simulation_id": report.simulation_id, "graph_id": report.graph_id, "report_id": report_id},
            resources=[{"key":"report:"+report_id, "root":ReportManager._get_reports_dir()}]
        )

        # Synchronously persist GENERATING before starting the worker so immediate
        # polling never reads stale failed/interrupted status, while keeping prior_error
        # on the worker copy for legal_case correction retry checks.
        prior_error = report.error
        report.status = ReportStatus.GENERATING
        report.error = None
        try:
            with task_manager.attempt(task_id).bind():
                ReportManager.save_report(report)
        except Exception as save_err:
            task_manager.fail_task(task_id, str(save_err))
            raise
        resume_input = copy.copy(report)
        resume_input.error = prior_error

        def run_resume():
            try:
                task_manager.update_task(task_id, status=TaskStatus.PROCESSING, progress=0, message="Resuming report...")
                agent = ReportAgent(
                    graph_id=report.graph_id,
                    simulation_id=report.simulation_id,
                    simulation_requirement=report.simulation_requirement,
                    graph_tools=GraphToolsService(storage=storage),
                    disable_interviews=_json_bool(data.get("disable_interviews"), False),
                    strict_antirepetition=_json_bool(data.get("strict_antirepetition"), True),
                    report_mode=report.report_mode,
                    report_depth=report.report_depth,
                    evidence_only=report.evidence_only,
                )

                def progress_callback(stage, progress, message):
                    task_manager.update_task(task_id, progress=progress, message=f"[{stage}] {message}")

                resumed = agent.resume_report(resume_input, progress_callback=progress_callback)
                if resumed.status in [ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW]:
                    _record_case_snapshot(resumed)
                    task_manager.complete_task(task_id, result={
                        "report_id": resumed.report_id,
                        "simulation_id": resumed.simulation_id,
                        "status": resumed.status.value,
                        "forecast": resumed.forecast,
                    })
                else:
                    task_manager.fail_task(task_id, resumed.error or "Report resume failed")
            except Exception as e:
                logger.error(f"Report resume failed: {str(e)}")
                task_manager.fail_task(task_id, str(e))

        task_manager.start_task(task_id, run_resume)

        return jsonify({"success": True, "data": {
            "simulation_id": report.simulation_id,
            "report_id": report_id,
            "task_id": task_id,
            "status": "generating",
            "message": "Report resume task started"
        }})
    except ProposalError as e:
        return jsonify({'success': False, 'error': e.code}), e.status
    except TaskBusy:
        return jsonify(success=False, error='resource_has_active_task'), 409
    except Exception as e:
        logger.error(f"Failed to resume report: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


# ============== Report Status Check Interface ==============

@report_bp.route('/check/<simulation_id>', methods=['GET'])
def check_report_status(simulation_id: str):
    try:
        report = ReportManager.get_report_by_simulation(simulation_id)
        has_report = report is not None
        report_status = report.status.value if report and hasattr(report.status, 'value') else (report.status if report else None)
        report_id = report.report_id if report else None
        interview_unlocked = has_report and report.status in [ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW]
        progress = ReportManager.get_progress(report_id) if report_id else None
        return jsonify({"success": True, "data": {
            "simulation_id": simulation_id,
            "has_report": has_report,
            "report_id": report_id,
            "report_status": report_status,
            "interview_unlocked": interview_unlocked,
            "progress": progress
        }})
    except Exception as e:
        logger.error(f"Failed to check report status: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


# ============== Agent Log Interface ==============

@report_bp.route('/<report_id>/agent-log', methods=['GET'])
def get_agent_log(report_id: str):
    try:
        from_line = request.args.get('from_line', 0, type=int)
        log_data = ReportManager.get_agent_log(report_id, from_line=from_line)
        return jsonify({"success": True, "data": log_data})
    except Exception as e:
        logger.error(f"Failed to get agent log: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>/agent-log/stream', methods=['GET'])
def stream_agent_log(report_id: str):
    try:
        logs = ReportManager.get_agent_log_stream(report_id)
        return jsonify({"success": True, "data": {"logs": logs, "count": len(logs)}})
    except Exception as e:
        logger.error(f"Failed to get agent log: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


# ============== Console Log Interface ==============

@report_bp.route('/<report_id>/console-log', methods=['GET'])
def get_console_log(report_id: str):
    try:
        from_line = request.args.get('from_line', 0, type=int)
        log_data = ReportManager.get_console_log(report_id, from_line=from_line)
        return jsonify({"success": True, "data": log_data})
    except Exception as e:
        logger.error(f"Failed to get console log: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/<report_id>/console-log/stream', methods=['GET'])
def stream_console_log(report_id: str):
    try:
        logs = ReportManager.get_console_log_stream(report_id)
        return jsonify({"success": True, "data": {"logs": logs, "count": len(logs)}})
    except Exception as e:
        logger.error(f"Failed to get console log: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


# ============== Tool Call Interface (For Debugging) ==============

@report_bp.route('/tools/search', methods=['POST'])
def search_graph_tool():
    try:
        data = request.get_json() or {}
        graph_id = data.get('graph_id')
        query = data.get('query')
        limit = data.get('limit', 10)
        if not graph_id or not query:
            return jsonify({"success": False, "error": "Please provide graph_id and query"}), 400
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized — check Neo4j connection")
        tools = GraphToolsService(storage=storage)
        result = tools.search_graph(graph_id=graph_id, query=query, limit=limit)
        return jsonify({"success": True, "data": result.to_dict()})
    except Exception as e:
        logger.error(f"Graph search failed: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@report_bp.route('/tools/statistics', methods=['POST'])
def get_graph_statistics_tool():
    try:
        data = request.get_json() or {}
        graph_id = data.get('graph_id')
        if not graph_id:
            return jsonify({"success": False, "error": "Please provide graph_id"}), 400
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized — check Neo4j connection")
        tools = GraphToolsService(storage=storage)
        result = tools.get_graph_statistics(graph_id)
        return jsonify({"success": True, "data": result})
    except Exception as e:
        logger.error(f"Failed to get graph statistics: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500
