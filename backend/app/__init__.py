"""
CrowdLens Backend - Flask Application Factory
"""

import os
import warnings
import time
import uuid

# Suppress multiprocessing resource_tracker warnings (from third-party libraries like transformers)
# Must be set before all other imports
warnings.filterwarnings("ignore", message=".*resource_tracker.*")

from flask import Flask, g, request
from flask_cors import CORS

from .config import Config
from .services.control_plane import initialize_control_plane, initialize_simulation_runtime
from .utils.error_handling import reject_malformed_json, sanitize_error_response
from .utils.logger import setup_logger, get_logger


from .services.workspace import maintenance


@maintenance
def create_app(config_class=Config):
    """Flask application factory function"""
    app = Flask(__name__)
    app.config.from_object(config_class)

    from .utils.response_security import install_response_security
    install_response_security(app)

    from .authentication import install_authentication
    install_authentication(app)

    # Configure JSON encoding: ensure Chinese displays directly (not as \uXXXX)
    # Flask >= 2.3 uses app.json.ensure_ascii, older versions use JSON_AS_ASCII config
    if hasattr(app, 'json') and hasattr(app.json, 'ensure_ascii'):
        app.json.ensure_ascii = False

    # Setup logging
    logger = setup_logger('crowdlens')

    # Only print startup info in reloader subprocess (avoid printing twice in debug mode)
    is_reloader_process = os.environ.get('WERKZEUG_RUN_MAIN') == 'true'
    debug_mode = app.config.get('DEBUG', False)
    should_log_startup = not debug_mode or is_reloader_process

    if should_log_startup:
        logger.info("=" * 50)
        logger.info("CrowdLens Backend starting...")
        logger.info("=" * 50)

    # Enable CORS
    if app.config.get('AUTH_MODE', 'local') == 'local':
        CORS(app, resources={r"/api/*": {"origins": app.config.get('CORS_ORIGINS', [])}})

    initialize_control_plane(app, logger, log_startup=should_log_startup)

    # --- Initialize GraphStorage singleton (DI via app.extensions) ---
    from . import storage as storage_module
    graph_backend = str(app.config.get('GRAPH_BACKEND', Config.GRAPH_BACKEND) or 'neo4j').strip().lower()
    try:
        graph_storage = storage_module.create_graph_storage(app.config)
        app.extensions['neo4j_storage'] = graph_storage
        app.extensions['graph_storage'] = graph_storage
        if should_log_startup:
            if graph_backend == 'sqlite':
                logger.info(
                    "SqliteGraphStorage initialized (path=%s)",
                    app.config.get('GRAPH_DB_PATH', Config.GRAPH_DB_PATH),
                )
            else:
                logger.info("Neo4jStorage initialized (connected to %s)", Config.NEO4J_URI)
            if Config.STARTUP_STATUS_CHECK:
                status = graph_storage.health_status()
                embedding = status.get("embedding", {})
                logger.info(
                    "Startup status: graph_backend=%s healthy=%s embedding=%s vector_search_usable=%s",
                    status.get("backend", graph_backend),
                    status.get("healthy"),
                    embedding.get("healthy"),
                    status.get("vector_search_usable"),
                )
                if not embedding.get("healthy"):
                    logger.warning("Embedding provider is not ready: %s", embedding.get("error"))
    except Exception as e:
        logger.error("GraphStorage (%s) initialization failed: %s", graph_backend, e)
        # Store None so endpoints can return 503 gracefully
        app.extensions['neo4j_storage'] = None
        app.extensions['graph_storage'] = None

    # Register process cleanup and reconcile persisted runner state.
    initialize_simulation_runtime(app, logger, log_startup=should_log_startup)
    if should_log_startup:
        logger.info("Simulation process cleanup function registered")

    # Proposal artifacts own cross-process state; only abandoned work is reconciled.
    from .services.proposal_store import ProposalStore
    from .services.report_agent import ReportManager
    proposal_store = ProposalStore(ReportManager._get_reports_dir())
    app.extensions['evidence_proposal_store'] = proposal_store
    proposal_store.reconcile()
    if should_log_startup and Config.STARTUP_STATUS_CHECK:
        from .api.status import storage_readiness
        disk = storage_readiness(app)
        logger.info('Startup storage readiness: %s', disk['state'])
        for area in disk.get('areas', []):
            if area['state'] != 'ready':
                logger.warning('Storage %s: %s', area['name'], area['message'])

    app.before_request(reject_malformed_json)

    # Request logging middleware
    @app.before_request
    def log_request():
        g.request_started_at = time.perf_counter()
        g.request_id = request.headers.get('X-Request-ID') or str(uuid.uuid4())
        logger = get_logger('crowdlens.request')
        logger.debug("Request started: %s %s", request.method, request.path)
        if request.content_type and 'json' in request.content_type:
            payload = request.get_json(silent=True)
            if isinstance(payload, dict):
                logger.debug(
                    "Request JSON keys: %s %s keys=%s",
                    request.method,
                    request.path,
                    ",".join(sorted(payload.keys())),
                )
            else:
                logger.debug("Request JSON body: %s %s body=%s", request.method, request.path, payload)

    @app.after_request
    def log_response(response):
        request_id = getattr(g, 'request_id', str(uuid.uuid4()))
        response.headers['X-Request-ID'] = request_id

        response = sanitize_error_response(app, response, request_id)

        logger = get_logger('crowdlens.request')
        started_at = getattr(g, "request_started_at", None)
        duration_ms = (time.perf_counter() - started_at) * 1000 if started_at else 0
        message = "HTTP %s %s -> %s duration_ms=%.1f"
        args = (request.method, request.path, response.status_code, duration_ms)
        if response.status_code >= 500:
            logger.error(message, *args)
        elif response.status_code >= 400:
            logger.warning(message, *args)
        else:
            logger.debug(message, *args)
        return response

    @app.teardown_request
    def log_unhandled_exception(exc):
        if exc is not None:
            logger = get_logger('crowdlens.request')
            logger.error(
                "Unhandled exception during %s %s",
                request.method,
                request.path,
                exc_info=(type(exc), exc, exc.__traceback__),
            )

    # Register blueprints
    from .api import graph_bp, simulation_bp, report_bp, status_bp, market_bp, stream_bp
    app.register_blueprint(status_bp, url_prefix='/api')
    app.register_blueprint(graph_bp, url_prefix='/api/graph')
    app.register_blueprint(simulation_bp, url_prefix='/api/simulation')
    app.register_blueprint(report_bp, url_prefix='/api/report')
    app.register_blueprint(market_bp, url_prefix='/api/market')
    app.register_blueprint(stream_bp, url_prefix='/api/stream')
    from .api.execution import install_workflow_controls
    install_workflow_controls(app)

    # Health check
    @app.route('/health')
    def health():
        from .utils.build_identity import runtime_identity
        return {'status': 'ok', 'service': 'CrowdLens Backend', 'build': runtime_identity()}

    if should_log_startup:
        logger.info("CrowdLens Backend startup complete")

    if app.config.get('FRONTEND_DIST_DIR'):
        from .frontend import install_frontend
        install_frontend(app, app.config['FRONTEND_DIST_DIR'])

    return app
