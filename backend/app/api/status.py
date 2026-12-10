"""Application status: liveness is separate from non-generation readiness."""
import json
import os
from pathlib import Path
from flask import current_app, g, jsonify, request

from ..config import Config, LOCAL_OPEN_PROVIDERS, normalize_provider_name
from ..utils.build_identity import runtime_identity
from ..services.jev_policy import decision_configuration
from ..services import readiness
from ..services.readiness import disk_readiness, model_metadata
from . import status_bp


def _is_oidc_mode() -> bool:
    app_mode = current_app.config.get('AUTH_MODE')
    cfg_mode = getattr(Config, 'AUTH_MODE', 'local')
    return (app_mode == 'oidc') or (cfg_mode == 'oidc')


def _can_select_local_model() -> bool:
    if _is_oidc_mode():
        user = getattr(g, 'auth_user', None)
        return isinstance(user, dict) and user.get('role') == 'admin'
    return True


def _attach_llm_status_fields(llm: dict, provider: str) -> dict:
    llm['base_url'] = Config.LLM_BASE_URL
    installed = llm.get('installed_models') if isinstance(llm.get('installed_models'), list) else []
    llm['local_selectable'] = bool(
        provider in LOCAL_OPEN_PROVIDERS
        and len(installed) > 0
        and _can_select_local_model()
    )
    return llm


def storage_readiness(app):
    from ..services.report_agent import ReportManager
    paths = {'uploads': app.config.get('UPLOAD_FOLDER', Config.UPLOAD_FOLDER),
             'reports': ReportManager._get_reports_dir()}
    db_path = app.config.get('CONTROL_DB_PATH')
    if db_path:
        paths['saved_data'] = Path(db_path).parent
    if str(app.config.get('GRAPH_BACKEND', Config.GRAPH_BACKEND) or 'neo4j').strip().lower() == 'sqlite':
        graph_db_path = app.config.get('GRAPH_DB_PATH', Config.GRAPH_DB_PATH)
        if graph_db_path:
            paths['graph_data'] = Path(graph_db_path).parent
    return disk_readiness(paths, warning_bytes=app.config.get('DISK_WARNING_BYTES', 2 * 1024**3),
                          critical_bytes=app.config.get('DISK_CRITICAL_BYTES', 512 * 1024**2))


def readiness_state(neo4j, embedding, control, disk, llm):
    if not neo4j.get('healthy') or not control.get('healthy') or disk.get('state') in {'critical','unavailable'}:
        return 'unavailable'
    providers = [embedding, llm]
    if any(row.get('state') in {'unconfigured','missing_model','unavailable'} for row in providers):
        return 'unavailable'
    if any(row.get('state') == 'checking' for row in providers) or disk.get('state') == 'checking':
        return 'checking'
    if any(not row.get('healthy') for row in providers):
        return 'unverified'
    return 'warning' if disk.get('state') == 'warning' else 'ready'


@status_bp.route('/status', methods=['GET'])
def get_status():
    storage = current_app.extensions.get('neo4j_storage')
    control_db = current_app.extensions.get('control_db')
    control = control_db.health_status() if control_db else {'healthy':False,'error':'Control database not initialized'}
    control['migration'] = current_app.extensions.get('control_db_migration', {})
    control['runner_reconciliation'] = current_app.extensions.get('simulation_reconciliation', {'checked':0,'alive':0,'interrupted':0})
    provider = normalize_provider_name(Config.LLM_DEFAULT_PROVIDER)
    llm = model_metadata(
        provider,
        Config.LLM_BASE_URL,
        Config.LLM_MODEL_NAME,
        Config.LLM_API_KEY,
        'chat',
    )
    _attach_llm_status_fields(llm, provider)
    graph_backend = str(current_app.config.get('GRAPH_BACKEND', Config.GRAPH_BACKEND) or 'neo4j').strip().lower()
    neo4j = storage.health_status() if storage else {'healthy':False,'backend':graph_backend,'error':'GraphStorage not initialized','uri':Config.NEO4J_URI}
    embedding = neo4j.get('embedding', {'healthy':False, 'state':'unavailable','error':'GraphStorage not initialized'})
    disk = storage_readiness(current_app)
    state = readiness_state(neo4j, embedding, control, disk, llm)
    graph_summary = {k:v for k,v in neo4j.items() if k != 'embedding'}
    graph_summary.setdefault('backend', graph_backend)
    data = dict(service='CrowdLens Backend', build=runtime_identity(), healthy=state in {'ready','warning'},
                readiness=state, graph_backend=graph_summary['backend'], llm=llm, decisions=decision_configuration(),
                neo4j=graph_summary, graph_storage=graph_summary, embedding=embedding,
                vector_search_usable=bool(neo4j.get('vector_search_usable')), control_db=control, disk=disk,
                inference_verified=False)
    response = jsonify(success=True,data=data)
    response.headers['Cache-Control'] = 'no-store'
    return response


@status_bp.route('/status/select-local-model', methods=['POST'])
def select_local_model():
    """Safely switch the active in-process model to an already-installed local model."""
    if not _can_select_local_model():
        return jsonify(success=False, error='administrator_required'), 403

    provider = normalize_provider_name(Config.LLM_DEFAULT_PROVIDER)
    if provider not in LOCAL_OPEN_PROVIDERS:
        return jsonify(success=False, error='local_provider_required'), 400

    payload = request.get_json(silent=True)
    raw_model = payload.get('model') if isinstance(payload, dict) else None
    if not isinstance(raw_model, str) or not raw_model.strip():
        return jsonify(success=False, error='model_not_installed'), 400
    model = raw_model.strip()

    readiness.MODEL_CACHE.clear()
    probe = model_metadata(
        provider,
        Config.LLM_BASE_URL,
        Config.LLM_MODEL_NAME or model,
        Config.LLM_API_KEY,
        'chat',
    )
    installed = probe.get('installed_models') if isinstance(probe, dict) else None
    if not isinstance(installed, list) or model not in installed:
        return jsonify(success=False, error='model_not_installed'), 400

    if model != Config.LLM_MODEL_NAME:
        ledger = current_app.extensions.get('workflow_ledger')
        if ledger is not None:
            with ledger.transaction() as db:
                for row in db.execute('SELECT payload FROM workflow_requests').fetchall():
                    req = json.loads(row[0])
                    if req.get('finished_at') is None:
                        return jsonify(
                            success=False,
                            error='active_workflow_in_flight',
                            message='Cannot switch local models while a workflow request is in flight. Wait for it to finish or stop the active workflow first.',
                        ), 409

    # In-process update only: never modify .env or pull models.
    Config.LLM_MODEL_NAME = model
    os.environ['LLM_MODEL_NAME'] = model
    readiness.MODEL_CACHE.clear()
    fresh_llm = model_metadata(
        provider,
        Config.LLM_BASE_URL,
        model,
        Config.LLM_API_KEY,
        'chat',
    )
    if isinstance(fresh_llm, dict):
        _attach_llm_status_fields(fresh_llm, provider)

    response = jsonify(
        success=True,
        data={
            'provider': provider,
            'model': model,
            'llm': fresh_llm,
        },
    )
    response.headers['Cache-Control'] = 'no-store'
    return response, 200
