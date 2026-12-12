"""Explicit local operator authorization and read/Stop controls; no polling retry."""
from functools import wraps
from urllib.parse import urlparse
from flask import Blueprint, g, jsonify, request
from ..config import Config, LOCAL_OPEN_PROVIDERS, normalize_provider_name
from ..services import readiness
from ..services.runtime_estimator import estimate_workflow_runtime
from ..services.workflow_execution import WorkflowLedger, WorkflowHalt, ExecutionScope, _SCOPE, without_execution_scope
from ..services import administrator_quotas as quotas
from ..services.workspace import current_workspace
from ..utils.logger import get_logger

logger = get_logger('crowdlens.api.execution')

GENERATION_ENDPOINTS = {
    'graph.generate_ontology': 'ontology', 'graph.build_graph': 'graph',
    'simulation.prepare_simulation': 'preparation', 'simulation.generate_profiles': 'simulation_prepare',
    'simulation.start_simulation': 'simulation',
    'simulation.run_ensemble': 'simulation', 'simulation.interview_agent': 'interview',
    'simulation.interview_agents_batch': 'interview', 'simulation.interview_all_agents': 'interview',
    'report.generate_report': 'report', 'report.resume_report': 'report',
    'report.regenerate_report_section': 'report', 'report.chat_with_report_agent': 'report_chat',
    'report.create_evidence_proposal': 'proposal',
    'report.continue_evidence_proposal': 'proposal',
    'report.retry_evidence_audit': 'proposal',
}


def control_response(exc):
    shared = exc.reason.startswith('quota_')
    response = jsonify(success=False, error=exc.reason, error_code=exc.reason,
        workflow_id=exc.workflow_id, terminal=True, recovery_requires_action=True,
        **({'next_action': 'Contact the administrator to review shared quotas; wait for the next UTC day for a daily limit. Starting or renewing a workflow does not reset shared usage.'} if shared else {}))
    if shared:
        response.headers['Retry-After'] = '60'
    return response, 429 if shared else 409 if exc.workflow_id else 428


def install_workflow_controls(app):
    repository = app.extensions.get('control_db')
    if repository is None and app.config.get('AUTH_MODE') == 'oidc':
        raise RuntimeError('OIDC application access requires a durable control database for quotas')
    ledger = WorkflowLedger(repository.path, quotas_required=app.config.get('AUTH_MODE') == 'oidc') if repository else None
    if ledger and app.config.get('AUTH_MODE', 'local') != 'oidc':
        with ledger.transaction() as db:
            if quotas.managed(db):
                raise RuntimeError('Managed quota databases require OIDC authentication')
    if ledger:
        # Only an HTTP request holds an active slot, and teardown frees it. A process
        # killed mid-request never runs teardown, so free slots whose process has ended.
        with ledger.transaction() as db:
            freed = quotas.reclaim_abandoned_operations(db)
        if freed:
            logger.warning('Freed %s request quota slots left by an interrupted process', freed)
        reconciled = ledger.reconcile_abandoned_requests()
        if reconciled:
            logger.warning('Reconciled %s in-flight workflow requests left by an interrupted process', reconciled)
    app.extensions['workflow_ledger'] = ledger
    bp = Blueprint('execution', __name__)

    def configured_identity():
        return dict(provider=normalize_provider_name(Config.LLM_DEFAULT_PROVIDER), model=Config.LLM_MODEL_NAME,
                    base_url=Config.LLM_BASE_URL)

    def configured_fallback():
        from ..utils.llm_fallback import fallback_settings
        settings = fallback_settings()
        return settings and dict(provider=settings['provider'], model=settings['model'], base_url=settings['base_url'])

    def cancel_owned(wid, reason, epoch):
        from ..services.quota_io import remediation
        from ..models.task import TaskManager
        from ..services.simulation_runner import SimulationRunner
        from ..services.task_execution import recovery_context
        tasks = TaskManager()
        with tasks.runtime.gate(), without_execution_scope(), recovery_context(), remediation():
            tasks.runtime.cancel_workflow(wid, reason, epoch=epoch)
            for resource in ledger.resources(wid):
                if resource.startswith('simulation:'):
                    sim_id = resource.split(':', 1)[1]
                    # Never signal a merely recorded/reused PID from another process.
                    state = SimulationRunner.get_run_state(sim_id)
                    run_epoch = (getattr(state, 'execution', None) or {}).get('workflow_epoch')
                    process = SimulationRunner._processes.get(sim_id)
                    fast_stop = SimulationRunner._fast_stop_events.get(sim_id)
                    locally_running = (
                        (process is not None and getattr(process, 'poll', lambda: 0)() is None)
                        or (fast_stop is not None and not getattr(fast_stop, 'is_set', lambda: True)())
                    )
                    if ((sim_id in SimulationRunner._processes or sim_id in SimulationRunner._fast_stop_events)
                            and run_epoch == epoch
                            and ((state is not None and state.runner_status.value in {'starting', 'running', 'paused', 'completed'})
                                 or locally_running)):
                        SimulationRunner.stop_simulation(sim_id)

    def stop_owned(wid):
        from ..models.task import TaskManager
        # The transition shares publication/admission's cross-process fence.
        # Earlier guarded publication finishes before Stop can commit; admission
        # is closed before cancellation starts and before any later guard opens.
        with TaskManager().runtime.gate():
            record = ledger.stop(wid)
            cancel_owned(wid, 'stopped', record['epoch'])
            return record

    def authorization_blocker():
        embedding_provider = (Config.EMBEDDING_PROVIDER or '').strip().lower()
        embedding_host = urlparse(Config.EMBEDDING_BASE_URL).hostname
        if embedding_provider != 'none' and (
            embedding_provider != 'ollama'
            or embedding_host not in {'127.0.0.1', 'localhost', '::1', 'host.docker.internal', 'ollama'}
        ):
            return 'remote_embedding_allowance_unsupported'
        if any(getattr(Config, name, 'off') != 'off' for name in
               ('JEV_INTERVIEW_MODE', 'JEV_RERANK_MODE', 'JEV_EVIDENCE_MODE')):
            return 'secondary_provider_allowance_unsupported'
        return None

    def _is_keyless_local_llm(provider=None, base_url=None):
        prov = normalize_provider_name(provider if provider is not None else Config.LLM_DEFAULT_PROVIDER)
        if prov in LOCAL_OPEN_PROVIDERS:
            return True
        parsed = urlparse(base_url if base_url is not None else (Config.LLM_BASE_URL or ''))
        return parsed.port == 11434 and parsed.hostname in {
            '127.0.0.1', 'localhost', '::1', 'host.docker.internal', 'ollama',
        }

    @bp.route('/configuration')
    def configuration():
        identity = configured_identity()
        shared, blocker = None, authorization_blocker()
        if ledger:
            with ledger.transaction() as db:
                try:
                    shared = quotas.snapshot(db, current_workspace(), ledger.clock())
                    if shared and not shared['admission_open']:
                        blocker = shared.get('reason') or 'quota_admission_closed'
                except WorkflowHalt as exc:
                    shared = dict(managed=True, admission_open=False, reason=exc.reason)
                    blocker = exc.reason
        fallback = configured_fallback()
        task_models = Config.task_model_routes()
        llm_configured = bool(
            (identity['base_url'] or '').strip()
            and (identity['model'] or '').strip()
            and ((Config.LLM_API_KEY or '').strip() or _is_keyless_local_llm(identity['provider'], identity['base_url']))
        )
        cfg_data = dict(provider=identity['provider'], model=identity['model'],
            fallback=fallback and dict(provider=fallback['provider'], model=fallback['model']),
            controls_available=ledger is not None, configured=llm_configured,
            embeddings=Config.EMBEDDING_PROVIDER, authorization_blocker=blocker, quotas=shared)
        if task_models:
            cfg_data['task_models'] = task_models
        return jsonify(success=True, data=cfg_data)

    @bp.route('/estimate', methods=['POST'])
    def estimate():
        raw_payload = request.get_json(silent=True)
        if raw_payload is None:
            raw_payload = {}
        elif not isinstance(raw_payload, dict):
            return jsonify(success=False, error='invalid_payload'), 400
        identity = configured_identity()
        llm_meta = None
        try:
            if identity['provider'] in LOCAL_OPEN_PROVIDERS:
                llm_meta = readiness.model_metadata(
                    identity['provider'],
                    identity['base_url'],
                    identity['model'],
                    Config.LLM_API_KEY,
                    'chat',
                )
            else:
                llm_meta = readiness.peek_model_metadata(
                    identity['provider'],
                    identity['base_url'],
                    identity['model'],
                    Config.LLM_API_KEY,
                    'chat',
                )
        except Exception:
            llm_meta = None
        try:
            result = estimate_workflow_runtime(
                raw_payload,
                provider=identity['provider'],
                model=identity['model'],
                base_url=identity['base_url'],
                llm_metadata=llm_meta if isinstance(llm_meta, dict) else None,
            )
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400
        response = jsonify(success=True, data=result)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.route('/quotas')
    def own_quotas():
        if ledger is None:
            return jsonify(success=False, error='durable_controls_unavailable'), 503
        with ledger.transaction() as db:
            return jsonify(success=True, data=quotas.snapshot(db, current_workspace(), ledger.clock()))

    @bp.route('/quotas/<account_id>', methods=['GET', 'PUT'])
    def administrator_quotas(account_id):
        user = getattr(g, 'auth_user', None)
        if not user or user['role'] != 'admin':
            return jsonify(success=False, error='administrator_required'), 403
        if ledger is None:
            return jsonify(success=False, error='durable_controls_unavailable'), 503
        if account_id != 'global' and account_id not in {a['id'] for a in app.extensions['auth_store'].accounts()}:
            return jsonify(success=False, error='account_not_found'), 404
        try:
            with ledger.transaction() as db:
                if request.method == 'PUT':
                    policy = quotas.update_policy(db, account_id, request.get_json(silent=True), user['id'],
                        ledger.clock(), identity=configured_identity())
                else:
                    row = db.execute('SELECT payload FROM quota_policies WHERE scope=?', (account_id,)).fetchone()
                    import json
                    policy = json.loads(row[0]) if row else None
                return jsonify(success=True, data=dict(policy=quotas.public_policy(policy),
                    provider_identity=policy.get('identity') if policy else None,
                    usage=quotas.usage(db, account_id, ledger.clock())))
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400

    @bp.route('/quotas/reconciliation', methods=['GET', 'POST'])
    def quota_reconciliation():
        user = getattr(g, 'auth_user', None)
        if not user or user['role'] != 'admin':
            return jsonify(success=False, error='administrator_required'), 403
        if ledger is None:
            return jsonify(success=False, error='durable_controls_unavailable'), 503
        try:
            with ledger.transaction() as db:
                if request.method == 'POST':
                    data = quotas.reconcile(db, request.get_json(silent=True), user['id'], ledger.clock())
                else:
                    import json
                    data = [json.loads(row[0]) for row in db.execute(
                        'SELECT payload FROM quota_reconciliations ORDER BY at DESC LIMIT 20')]
                return jsonify(success=True, data=data)
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400

    @bp.route('/authorize', methods=['POST'])
    def authorize():
        if ledger is None:
            return jsonify(success=False, error='durable_controls_unavailable'), 503
        data = request.get_json() or {}
        identity = configured_identity()
        if data.get('provider') != identity['provider'] or data.get('model') != identity['model']:
            return jsonify(success=False, error='provider_identity_changed'), 409
        fallback = configured_fallback()
        shown = fallback and dict(provider=fallback['provider'], model=fallback['model'])
        if (data.get('fallback') or None) != shown:
            return jsonify(success=False, error='provider_identity_changed'), 409
        blocker = authorization_blocker()
        if blocker:
            return jsonify(success=False, error=blocker), 400
        try:
            resources = data.get('resources', [])
            if not isinstance(resources, list):
                raise ValueError('invalid_resources')
            for resource in resources:
                if not isinstance(resource, str) or ':' not in resource:
                    raise ValueError('invalid_resource')
                kind, identifier = resource.split(':', 1)
                if kind == 'project':
                    from ..models.project import ProjectManager
                    exists = ProjectManager.get_project(identifier)
                elif kind == 'simulation':
                    from ..services.simulation_manager import SimulationManager
                    exists = SimulationManager().get_simulation(identifier)
                elif kind == 'report':
                    from ..services.report_agent import ReportManager
                    exists = ReportManager.get_report(identifier)
                else:
                    raise ValueError('invalid_resource')
                if not exists:
                    raise ValueError('resource_not_found')
            task_models = Config.task_model_routes() or None
            record = ledger.authorize(**identity, request_key=data.get('request_key'),
                input_description=data.get('input_description'), max_requests=data.get('max_requests'),
                max_seconds=data.get('max_seconds'), confirmed=data.get('confirmed'),
                input_fingerprint=data.get('input_fingerprint'), resources=resources,
                consumed_requests=data.get('consumed_requests', 0), spend=data.get('spend'),
                fallback=configured_fallback(), task_models=task_models)
            return jsonify(success=True, data=ledger.status(record['workflow_id'])), 201
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400

    @bp.route('/resolve')
    def resolve():
        wid = ledger.resolve(request.args.get('resource', '')) if ledger else None
        return jsonify(success=True, data=dict(workflow_id=wid))

    @bp.route('/<wid>')
    def status(wid):
        try:
            if ledger is None:
                return jsonify(success=False, error='durable_controls_unavailable'), 503
            record = ledger.status(wid)
            if record['state'] in ('stopped', 'runtime_limit'):
                cancel_owned(wid, record['reason'], record['epoch'])
            return jsonify(success=True, data=record)
        except WorkflowHalt as exc:
            return control_response(exc)

    @bp.route('/<wid>/stop', methods=['POST'])
    def stop(wid):
        try:
            if ledger is None:
                return jsonify(success=False, error='durable_controls_unavailable'), 503
            record = stop_owned(wid)
            return jsonify(success=True, data=record)
        except WorkflowHalt as exc:
            return control_response(exc)

    @bp.route('/<wid>/reauthorize', methods=['POST'])
    def reauthorize(wid):
        if ledger is None:
            return jsonify(success=False, error='durable_controls_unavailable'), 503
        data = request.get_json() or {}
        try:
            from ..models.task import TaskManager
            with TaskManager().runtime.gate():
                old_epoch = ledger.status(wid)['epoch']
                record = ledger.reauthorize(wid, max_requests=data.get('max_requests'), max_seconds=data.get('max_seconds'),
                    confirmed=data.get('confirmed'), acknowledge_unknown=data.get('acknowledge_unknown', False),
                    request_key=data.get('request_key'), budget_usd=data.get('budget_usd'))
                if record['epoch'] > old_epoch:
                    cancel_owned(wid, 'authorization_superseded', old_epoch)
            return jsonify(success=True, data=ledger.status(wid))
        except ValueError as exc:
            return jsonify(success=False, error=str(exc)), 400
        except WorkflowHalt as exc:
            return control_response(exc)

    app.register_blueprint(bp, url_prefix='/api/execution')

    @app.before_request
    def bind_request():
        if ledger is None or not request.path.startswith('/api/') or request.path.startswith('/api/execution/'):
            return
        data = request.get_json(silent=True) if request.is_json else request.form
        data = data if isinstance(data, dict) or hasattr(data, 'get') else {}
        values = {**data, **(request.view_args or {})}
        bound = {ledger.resolve(kind + ':' + str(values[key])) for kind, key in
                 [('project', 'project_id'), ('simulation', 'simulation_id'), ('report', 'report_id'), ('graph', 'graph_id')]
                 if values.get(key)} - {None}
        explicit = request.headers.get('X-Workflow-ID') or data.get('workflow_id')
        if len(bound) > 1 or (bound and explicit and explicit not in bound):
            return jsonify(success=False, error='workflow_identity_conflict'), 409
        wid = next(iter(bound), explicit)
        stage = GENERATION_ENDPOINTS.get(request.endpoint)
        g.workflow_id = wid
        try:
            record = ledger.status(wid) if wid else None
            if request.endpoint == 'graph.generate_ontology' and record:
                import hashlib, json
                inputs = []
                for file in request.files.getlist('files'):
                    inputs.append(dict(name=file.filename, sha256=hashlib.sha256(file.read()).hexdigest()))
                    file.stream.seek(0)
                packet = dict(
                    files=inputs,
                    requirement=request.form.get('simulation_requirement', '').replace('\r\n', '\n').replace('\r', '\n'),
                    urls=request.form.getlist('urls'),
                )
                digest = hashlib.sha256(json.dumps(packet, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
                if digest != record.get('input_fingerprint'):
                    return jsonify(success=False, error='authorized_input_mismatch'), 409
            if stage:
                with ledger.transaction() as db:
                    if record and quotas.managed(db) and not record.get('administrator_quotas'):
                        quotas.halt('legacy_workflow_requires_new_authorization')
                blocker = authorization_blocker()
                if blocker:
                    return jsonify(success=False, error=blocker), 400
                from ..models.case import normalize_prediction_settings
                if data.get('prediction_settings'):
                    raw = data.get('prediction_settings')
                    if isinstance(raw, str):
                        import json
                        raw = json.loads(raw)
                    normalize_prediction_settings(raw)
                if data.get('report_mode') and data['report_mode'] not in {'prediction', 'legal_case', 'market_prediction', 'product_risk',
                        'litigation_case', 'motion_only', 'settlement_risk', 'evidence_gap'}:
                    raise ValueError('unsupported_report_mode')
                if data.get('report_depth') and data['report_depth'] not in {'fast', 'standard', 'deep'}:
                    raise ValueError('unsupported_report_depth')
            if stage and (record is None or record['admission_closed']):
                return control_response(WorkflowHalt(record['reason'] if record else 'authorization_required', wid))
            if request.endpoint == 'simulation.stop_simulation' and wid:
                stopped = stop_owned(wid)
                from ..services.simulation_runner import SimulationRunner
                state = SimulationRunner.get_run_state(data.get('simulation_id'))
                return jsonify(success=True, data={**(state.to_dict() if state else {}), 'workflow': stopped})
            # Charge potentially expensive POST/PUT work, including non-model
            # operations. Stop and deletion remain available at an exhausted quota.
            cheap_reads = {'status.get_status', 'graph.get_task', 'report.get_report_progress',
                           'report.get_evidence_proposal', 'simulation.get_run_status',
                           'simulation.get_prepare_status', 'simulation.get_ensemble_status',
                           'stream.stream_report_progress', 'stream.stream_simulation_progress',
                           'stream.stream_task_progress', 'report.list_model_diff_candidates',
                           'report.compare_models_endpoint', 'report.list_model_diff_providers'}
            expensive = request.endpoint not in cheap_reads and request.method in {'GET', 'POST', 'PUT', 'PATCH'}
            if request.endpoint and expensive and not (request.endpoint or '').endswith(('.stop_simulation', '.stop')):
                from ..models.task import TaskManager
                with TaskManager().runtime.gate(), ledger.transaction() as db:
                    identifier = quotas.begin_operation(db, current_workspace(), ledger.clock(), admission=request.method != 'GET')
                if identifier:
                    g.quota_operation = identifier
                    g.quota_operation_token = quotas._OPERATION.set(identifier)
            # Non-generation endpoints may review existing artifacts, even after
            # Stop. Any unexpected model call there is denied by an empty scope.
            g.workflow_token = _SCOPE.set(ExecutionScope(ledger, wid if stage else None,
                record['epoch'] if record else 0, stage or 'unauthorized_endpoint'))
        except WorkflowHalt as exc:
            return control_response(exc)
        except (ValueError, TypeError) as exc:
            return jsonify(success=False, error=str(exc)), 400

    @app.after_request
    def bind_response(response):
        if request.method != 'POST':
            return response  # Reading an artifact never changes its allowance bindings.
        created_kinds = {
            '/api/graph/ontology/generate': ('project', 'graph'),
            '/api/graph/build': ('graph',),
            '/api/simulation/create': ('simulation',),
            '/api/report/generate': ('report',),
        }.get(
            request.path,
            ('simulation',)
            if request.endpoint == 'simulation.fork_simulation_branch'
            else ('report',)
            if request.path.endswith('/accept')
            else (),
        )
        wid = getattr(g, 'workflow_id', None)
        if ledger and wid and response.status_code < 400 and response.is_json:
            payload = response.get_json(silent=True) or {}
            data = payload.get('data')
            if isinstance(data, dict):
                for kind in created_kinds:
                    if data.get(kind + '_id'):
                        resource = kind + ':' + data[kind + '_id']
                        if ledger.resolve(resource) is None:
                            ledger.bind(wid, resource)
        return response

    @app.teardown_request
    def unbind_request(exc):
        identifier = g.pop('quota_operation', None)
        if identifier:
            with ledger.transaction() as db:
                db.execute('UPDATE quota_operations SET active=0 WHERE id=?', (identifier,))
            quotas._OPERATION.reset(g.pop('quota_operation_token'))
        token = getattr(g, 'workflow_token', None)
        if token is not None:
            _SCOPE.reset(token)
            g.workflow_token = None

    # Flask catches Exception, while the control signal must bypass model
    # fallback handlers. Catch it explicitly at each HTTP view boundary.
    def boundary(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            try:
                return view(*args, **kwargs)
            except WorkflowHalt as exc:
                return control_response(exc)
        return wrapped
    for name, view in list(app.view_functions.items()):
        app.view_functions[name] = boundary(view)
