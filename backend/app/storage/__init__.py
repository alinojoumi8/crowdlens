"""
CrowdLens Storage Layer

Local graph storage backends:
- Neo4j CE (default, GRAPH_BACKEND=neo4j)
- Embedded SQLite + FTS5 + optional vectors (opt-in, GRAPH_BACKEND=sqlite)
- Ollama, Gemini, or disabled keyword-only embeddings (EMBEDDING_PROVIDER=ollama|gemini|none)
- LLM-based NER/RE extraction
- Hybrid search (vector + keyword)
"""

from .graph_storage import GraphStorage
from .neo4j_storage import Neo4jStorage
from .sqlite_graph_storage import SqliteGraphStorage
from .control_db import ControlDatabase
from .embedding_service import EmbeddingService, EmbeddingError
from .ner_extractor import NERExtractor
from .search_service import SearchService


def create_graph_storage(app_config=None, *, embedding_service=None, ner_extractor=None) -> GraphStorage:
    """Instantiate the configured GraphStorage backend (neo4j default or sqlite embedded)."""
    from ..config import Config

    if isinstance(app_config, dict):
        backend = str(app_config.get("GRAPH_BACKEND", Config.GRAPH_BACKEND) or "neo4j").strip().lower()
        db_path = app_config.get("GRAPH_DB_PATH", Config.GRAPH_DB_PATH)
        emb_provider = app_config.get("EMBEDDING_PROVIDER")
    elif app_config is not None:
        backend = str(getattr(app_config, "GRAPH_BACKEND", Config.GRAPH_BACKEND) or "neo4j").strip().lower()
        db_path = getattr(app_config, "GRAPH_DB_PATH", Config.GRAPH_DB_PATH)
        emb_provider = getattr(app_config, "EMBEDDING_PROVIDER", None)
    else:
        backend = str(Config.GRAPH_BACKEND or "neo4j").strip().lower()
        db_path = Config.GRAPH_DB_PATH
        emb_provider = None

    if backend == "sqlite":
        if embedding_service is None and emb_provider is not None:
            embedding_service = EmbeddingService(provider=emb_provider)
        return SqliteGraphStorage(
            db_path=db_path,
            embedding_service=embedding_service,
            ner_extractor=ner_extractor,
        )
    if backend == "neo4j":
        kwargs = {}
        if embedding_service is not None:
            kwargs["embedding_service"] = embedding_service
        if ner_extractor is not None:
            kwargs["ner_extractor"] = ner_extractor
        return Neo4jStorage(**kwargs)
    raise ValueError(f"Unsupported GRAPH_BACKEND: {backend} (expected 'neo4j' or 'sqlite')")


__all__ = [
    "GraphStorage",
    "Neo4jStorage",
    "SqliteGraphStorage",
    "ControlDatabase",
    "EmbeddingService",
    "EmbeddingError",
    "NERExtractor",
    "SearchService",
    "create_graph_storage",
]
