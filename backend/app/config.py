"""
Configuration Management
Loads configuration from .env file in project root directory
"""

import os
from dotenv import load_dotenv

# Load .env file from project root
# Path: CrowdLens/.env (relative to backend/app/config.py)
project_root_env = os.path.join(os.path.dirname(__file__), '../../.env')

if os.path.exists(project_root_env):
    load_dotenv(project_root_env, override=False)
else:
    # If no .env in root, try to load environment variables (for production)
    load_dotenv(override=False)


def _csv_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(',') if item.strip()]


LOCAL_OPEN_PROVIDERS = {'ollama', 'vllm', 'llamacpp'}
VENICE_DEFAULT_BASE_URL = 'https://api.venice.ai/api/v1'
_PROVIDER_ALIASES = {
    'llama.cpp': 'llamacpp',
    'llama-cpp': 'llamacpp',
    'llama_cpp': 'llamacpp',
    'llama-server': 'llamacpp',
    'venice-ai': 'venice',
    'venice.ai': 'venice',
}


def normalize_provider_name(provider) -> str:
    """Normalize provider identifiers and local open-weight aliases."""
    normalized = (provider or '').strip().lower()
    return _PROVIDER_ALIASES.get(normalized, normalized)


class Config:
    """Flask configuration class"""

    # Optional JSON structured logging & SSE live progress streaming
    LOG_FORMAT = os.environ.get('LOG_FORMAT', 'text')
    SSE_MAX_STREAM_SECONDS = int(os.environ.get('SSE_MAX_STREAM_SECONDS', '300'))

    # Flask configuration
    SECRET_KEY = os.environ.get('SECRET_KEY')
    # Local mode preserves the single-operator loopback deployment. Never expose it publicly.
    AUTH_MODE = os.environ.get('AUTH_MODE', 'local')
    AUTH_BASE_URL = os.environ.get('AUTH_BASE_URL', '')
    AUTH_ISSUER = os.environ.get('AUTH_ISSUER', '')
    AUTH_CLIENT_ID = os.environ.get('AUTH_CLIENT_ID', '')
    AUTH_CLIENT_SECRET = os.environ.get('AUTH_CLIENT_SECRET', '')
    AUTH_ADMIN_EMAIL = os.environ.get('AUTH_ADMIN_EMAIL', '')
    AUTH_DB_PATH = os.environ.get('AUTH_DB_PATH') or os.path.join(os.path.dirname(__file__), '../uploads/auth.db')
    AUTH_ALLOW_HTTP_LOOPBACK = os.environ.get('AUTH_ALLOW_HTTP_LOOPBACK', 'false').lower() == 'true'
    DEBUG = os.environ.get('FLASK_DEBUG', 'False').lower() == 'true'
    FRONTEND_DIST_DIR = os.environ.get('FRONTEND_DIST_DIR', '')
    CORS_ORIGINS = _csv_list(os.environ.get(
        'CORS_ORIGINS',
        'http://127.0.0.1:3000,http://localhost:3000',
    ))
    EXPOSE_INTERNAL_ERRORS = os.environ.get('EXPOSE_INTERNAL_ERRORS', 'False').lower() == 'true'

    # JSON configuration - disable ASCII escaping to display Chinese directly (not as \uXXXX)
    JSON_AS_ASCII = False

    # LLM configuration (unified OpenAI format)
    LLM_DEFAULT_PROVIDER = os.environ.get('LLM_DEFAULT_PROVIDER', 'ollama')
    VENICE_API_KEY = os.environ.get('VENICE_API_KEY', '')
    VENICE_BASE_URL = os.environ.get('VENICE_BASE_URL', VENICE_DEFAULT_BASE_URL)
    VENICE_INCLUDE_SYSTEM_PROMPT = os.environ.get('VENICE_INCLUDE_SYSTEM_PROMPT', 'false').lower() == 'true'
    VENICE_DISABLE_THINKING = os.environ.get('VENICE_DISABLE_THINKING', 'true').lower() == 'true'
    LLM_API_KEY = (
        os.environ.get('LLM_API_KEY')
        or (VENICE_API_KEY if normalize_provider_name(LLM_DEFAULT_PROVIDER) == 'venice' else None)
    )
    LLM_BASE_URL = (
        os.environ.get('LLM_BASE_URL')
        or (VENICE_BASE_URL if normalize_provider_name(LLM_DEFAULT_PROVIDER) == 'venice' else 'http://localhost:11434/v1')
    )
    LLM_MODEL_NAME = os.environ.get('LLM_MODEL_NAME', 'qwen2.5:32b')

    # Optional per-task model routing (empty falls back to LLM_MODEL_NAME on the same provider/endpoint)
    LLM_MODEL_ONTOLOGY = os.environ.get('LLM_MODEL_ONTOLOGY', '')
    LLM_MODEL_GRAPH = os.environ.get('LLM_MODEL_GRAPH', '')
    LLM_MODEL_PROFILES = os.environ.get('LLM_MODEL_PROFILES', '')
    LLM_MODEL_SIMULATION = os.environ.get('LLM_MODEL_SIMULATION', '')
    LLM_MODEL_REPORT = os.environ.get('LLM_MODEL_REPORT', '')
    LLM_MODEL_CHAT = os.environ.get('LLM_MODEL_CHAT', '')

    # Hybrid retrieval tuning, graph-aware reranking, and temporal edge decay
    RETRIEVAL_RERANK_ENABLED = os.environ.get('RETRIEVAL_RERANK_ENABLED', 'True').lower() == 'true'
    RETRIEVAL_VECTOR_WEIGHT = float(os.environ.get('RETRIEVAL_VECTOR_WEIGHT', '0.60'))
    RETRIEVAL_KEYWORD_WEIGHT = float(os.environ.get('RETRIEVAL_KEYWORD_WEIGHT', '0.40'))
    RETRIEVAL_GRAPH_WEIGHT = float(os.environ.get('RETRIEVAL_GRAPH_WEIGHT', '0.18'))
    RETRIEVAL_TEMPORAL_DECAY_DAYS = float(os.environ.get('RETRIEVAL_TEMPORAL_DECAY_DAYS', '180'))
    RETRIEVAL_EXPIRED_PENALTY = float(os.environ.get('RETRIEVAL_EXPIRED_PENALTY', '0.55'))

    # Optional TypeSafe decision services; text generation stays with the LLM.
    TYPESAFE_API_KEY = os.environ.get('TYPESAFE_API_KEY', '')
    TYPESAFE_MODEL = os.environ.get('TYPESAFE_MODEL', 'jev-1.13.0')
    TYPESAFE_TIMEOUT_SECONDS = float(os.environ.get('TYPESAFE_TIMEOUT_SECONDS', '3'))
    JEV_INTERVIEW_MODE = os.environ.get('JEV_INTERVIEW_MODE', 'off').lower()
    JEV_RERANK_MODE = os.environ.get('JEV_RERANK_MODE', 'off').lower()
    JEV_EVIDENCE_MODE = os.environ.get('JEV_EVIDENCE_MODE', 'off').lower()

    # Graph storage backend: 'neo4j' (default) or 'sqlite' (embedded zero-Neo4j store)
    GRAPH_BACKEND = os.environ.get('GRAPH_BACKEND', 'neo4j').strip().lower()

    # Neo4j configuration (used when GRAPH_BACKEND=neo4j)
    NEO4J_URI = os.environ.get('NEO4J_URI', 'bolt://localhost:7687')
    NEO4J_USER = os.environ.get('NEO4J_USER', 'neo4j')
    NEO4J_PASSWORD = os.environ.get('NEO4J_PASSWORD')

    # Embedding configuration
    EMBEDDING_PROVIDER = os.environ.get('EMBEDDING_PROVIDER', 'ollama').strip().lower()
    EMBEDDING_MODEL = os.environ.get('EMBEDDING_MODEL', 'nomic-embed-text')
    EMBEDDING_BASE_URL = os.environ.get('EMBEDDING_BASE_URL', 'http://localhost:11434')
    EMBEDDING_DIMENSIONS = int(os.environ.get('EMBEDDING_DIMENSIONS', '768'))
    EMBEDDING_AUTO_PULL = os.environ.get('EMBEDDING_AUTO_PULL', 'True').lower() == 'true'
    EMBEDDING_CIRCUIT_BREAKER_SECONDS = int(os.environ.get('EMBEDDING_CIRCUIT_BREAKER_SECONDS', '60'))
    GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY')
    GEMINI_EMBEDDING_MODEL = os.environ.get('GEMINI_EMBEDDING_MODEL', 'gemini-embedding-2')
    GEMINI_EMBEDDING_BASE_URL = os.environ.get(
        'GEMINI_EMBEDDING_BASE_URL',
        'https://generativelanguage.googleapis.com/v1beta'
    )
    STARTUP_STATUS_CHECK = os.environ.get('STARTUP_STATUS_CHECK', 'True').lower() == 'true'

    # Metadata-only readiness checks; low disk is reported without a restart loop.
    DISK_CRITICAL_BYTES = max(1, int(os.environ.get('DISK_CRITICAL_BYTES', str(512 * 1024**2))))
    DISK_WARNING_BYTES = max(DISK_CRITICAL_BYTES, int(os.environ.get('DISK_WARNING_BYTES', str(2 * 1024**3))))

    # File upload configuration
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50MB, including multipart overhead
    MAX_FORM_MEMORY_SIZE = 64 * 1024
    MAX_FORM_PARTS = 32
    UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), '../uploads')
    CONTROL_DB_PATH = os.environ.get(
        'CONTROL_DB_PATH',
        os.path.join(UPLOAD_FOLDER, 'crowdlens.db'),
    )
    GRAPH_DB_PATH = os.environ.get(
        'GRAPH_DB_PATH',
        os.path.join(UPLOAD_FOLDER, 'graph.db'),
    )
    ALLOWED_EXTENSIONS = {'pdf', 'md', 'txt', 'markdown'}

    # Text processing configuration
    DEFAULT_CHUNK_SIZE = int(os.environ.get('GRAPH_BUILD_CHUNK_SIZE', '3000'))
    DEFAULT_CHUNK_OVERLAP = int(os.environ.get('GRAPH_BUILD_CHUNK_OVERLAP', '200'))
    GRAPH_BUILD_BATCH_SIZE = int(os.environ.get('GRAPH_BUILD_BATCH_SIZE', '8'))
    GRAPH_BUILD_MODE = os.environ.get('GRAPH_BUILD_MODE', 'accurate_fast')
    GRAPH_BUILD_MAX_BATCH_CHARS = int(os.environ.get('GRAPH_BUILD_MAX_BATCH_CHARS', '18000'))
    # 0 means auto: local Ollama stays conservative, cloud providers use more concurrency.
    GRAPH_BUILD_LLM_CONCURRENCY = int(os.environ.get('GRAPH_BUILD_LLM_CONCURRENCY', '0'))
    GRAPH_BUILD_LOCAL_LLM_CONCURRENCY = int(os.environ.get('GRAPH_BUILD_LOCAL_LLM_CONCURRENCY', '1'))
    GRAPH_BUILD_CLOUD_LLM_CONCURRENCY = int(os.environ.get('GRAPH_BUILD_CLOUD_LLM_CONCURRENCY', '5'))
    GRAPH_BUILD_BATCH_RETRIES = int(os.environ.get('GRAPH_BUILD_BATCH_RETRIES', '2'))
    GRAPH_BUILD_BATCH_RETRY_BASE_SECONDS = float(os.environ.get('GRAPH_BUILD_BATCH_RETRY_BASE_SECONDS', '2'))
    GRAPH_EXTRACTION_CACHE_ENABLED = os.environ.get('GRAPH_EXTRACTION_CACHE_ENABLED', 'True').lower() == 'true'
    GRAPH_EXTRACTION_CACHE_DIR = os.environ.get(
        'GRAPH_EXTRACTION_CACHE_DIR',
        os.path.join(UPLOAD_FOLDER, 'cache', 'ner_extractions')
    )
    GRAPH_EMBEDDING_CACHE_ENABLED = os.environ.get('GRAPH_EMBEDDING_CACHE_ENABLED', 'True').lower() == 'true'
    GRAPH_EMBEDDING_CACHE_DIR = os.environ.get(
        'GRAPH_EMBEDDING_CACHE_DIR',
        os.path.join(UPLOAD_FOLDER, 'cache', 'embeddings')
    )

    # Market data configuration (for macroeconomic / price forecasting)
    # External market lookups are opt-in so the default runtime remains offline.
    # Set to 'auto' to use Yahoo for prices and FRED for indicators.
    MARKET_DATA_PROVIDER = os.environ.get('MARKET_DATA_PROVIDER', 'none').strip().lower()
    FRED_API_KEY = os.environ.get('FRED_API_KEY', '')
    MARKET_DATA_CACHE_DIR = os.environ.get(
        'MARKET_DATA_CACHE_DIR',
        os.path.join(UPLOAD_FOLDER, 'cache', 'market')
    )
    MARKET_DATA_CACHE_TTL = int(os.environ.get('MARKET_DATA_CACHE_TTL', '3600'))  # seconds

    # OASIS simulation configuration
    OASIS_DEFAULT_MAX_ROUNDS = int(os.environ.get('OASIS_DEFAULT_MAX_ROUNDS', '10'))
    OASIS_SIMULATION_DATA_DIR = os.path.join(os.path.dirname(__file__), '../uploads/simulations')

    # OASIS platform available actions configuration
    OASIS_TWITTER_ACTIONS = [
        'CREATE_POST', 'LIKE_POST', 'REPOST', 'FOLLOW', 'DO_NOTHING', 'QUOTE_POST'
    ]
    OASIS_REDDIT_ACTIONS = [
        'LIKE_POST', 'DISLIKE_POST', 'CREATE_POST', 'CREATE_COMMENT',
        'LIKE_COMMENT', 'DISLIKE_COMMENT', 'SEARCH_POSTS', 'SEARCH_USER',
        'TREND', 'REFRESH', 'DO_NOTHING', 'FOLLOW', 'MUTE'
    ]

    # Report Agent configuration
    REPORT_AGENT_MAX_TOOL_CALLS = int(os.environ.get('REPORT_AGENT_MAX_TOOL_CALLS', '5'))
    REPORT_AGENT_MAX_REFLECTION_ROUNDS = int(os.environ.get('REPORT_AGENT_MAX_REFLECTION_ROUNDS', '2'))
    REPORT_AGENT_TEMPERATURE = float(os.environ.get('REPORT_AGENT_TEMPERATURE', '0.5'))
    REPORT_AGENT_INTERVIEW_TIMEOUT = float(os.environ.get('REPORT_AGENT_INTERVIEW_TIMEOUT', '240'))

    @classmethod
    def resolve_model_for_task(cls, task: str | None) -> str:
        """Resolve configured model for a pipeline stage, falling back to LLM_MODEL_NAME."""
        key = (task or '').strip().lower()
        task_attr = {
            'ontology': 'LLM_MODEL_ONTOLOGY',
            'graph': 'LLM_MODEL_GRAPH',
            'ner': 'LLM_MODEL_GRAPH',
            'profiles': 'LLM_MODEL_PROFILES',
            'simulation': 'LLM_MODEL_SIMULATION',
            'report': 'LLM_MODEL_REPORT',
            'chat': 'LLM_MODEL_CHAT',
        }.get(key)
        if task_attr:
            override = (getattr(cls, task_attr, '') or '').strip()
            if override:
                return override
        return cls.LLM_MODEL_NAME

    @classmethod
    def task_model_routes(cls) -> dict[str, str]:
        """Return explicitly overridden task-to-model routes differing from LLM_MODEL_NAME."""
        routes: dict[str, str] = {}
        for task_name in ('ontology', 'graph', 'profiles', 'simulation', 'report', 'chat'):
            resolved = cls.resolve_model_for_task(task_name)
            if resolved and resolved != cls.LLM_MODEL_NAME:
                routes[task_name] = resolved
        return routes

    @classmethod
    def validate(cls):
        """Validate required configuration"""
        errors = []
        provider = normalize_provider_name(cls.LLM_DEFAULT_PROVIDER)
        if not (cls.LLM_API_KEY or '').strip() and provider not in LOCAL_OPEN_PROVIDERS:
            errors.append("LLM_API_KEY not configured (set to any non-empty value, e.g. 'ollama')")
        if cls.GRAPH_BACKEND not in {'neo4j', 'sqlite'}:
            errors.append(f"Unsupported GRAPH_BACKEND '{cls.GRAPH_BACKEND}' (expected 'neo4j' or 'sqlite')")
        if cls.GRAPH_BACKEND == 'neo4j':
            if not cls.NEO4J_URI:
                errors.append("NEO4J_URI not configured")
            if not cls.NEO4J_PASSWORD:
                errors.append("NEO4J_PASSWORD not configured")
        return errors
