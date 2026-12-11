"""
SqliteGraphStorage — embedded zero-Neo4j implementation of GraphStorage.

Stores knowledge graphs, entities, relations, source episodes, and optional
float32 embeddings in a local WAL-mode SQLite database with FTS5 full-text
search. Supports both hybrid (vector + FTS5 BM25) search when embeddings are
enabled and zero-local-model keyword-only search when EMBEDDING_PROVIDER=none.
"""

from __future__ import annotations

from array import array
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional
import uuid

from ..config import Config
from ..services.workspace import owned, register, require
from .embedding_service import EmbeddingError, EmbeddingService
from .extraction_cache import ExtractionCache
from .graph_storage import GraphStorage
from .ner_extractor import NERExtractor

try:
    import numpy as _np
except ImportError:  # pragma: no cover - numpy is installed in backend/.venv
    _np = None

logger = logging.getLogger("crowdlens.sqlite_graph_storage")

SCHEMA_VERSION = 1
_ENTITY_LABEL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-z_]+|[\u4e00-\u9fff]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_entity_label(label: Any) -> str:
    if not isinstance(label, str) or not _ENTITY_LABEL_RE.fullmatch(label):
        raise ValueError(
            "Generated entity label must be a simple identifier of at most 64 characters."
        )
    return label


def _validate_extraction_labels(extraction: Any) -> None:
    if not isinstance(extraction, dict) or not isinstance(extraction.get("entities", []), list):
        raise ValueError("Generated entity labels require a valid extraction object.")
    for entity in extraction.get("entities", []):
        if not isinstance(entity, dict):
            raise ValueError("Generated entity label requires an entity object.")
        _validate_entity_label(entity.get("type", "Entity") or "Entity")


def _pack_vector(vector: Optional[List[float]]) -> tuple[Optional[bytes], int]:
    if not vector:
        return None, 0
    arr = array("f", (float(v) for v in vector))
    return arr.tobytes(), len(arr)


def _unpack_vector(blob: Optional[bytes]) -> Optional[List[float]]:
    if not blob:
        return None
    arr = array("f")
    arr.frombytes(blob)
    return arr.tolist()


def _cosine_similarity(query_vec: List[float], candidate_blob: bytes) -> float:
    if not query_vec or not candidate_blob:
        return 0.0
    if _np is not None:
        q = _np.asarray(query_vec, dtype=_np.float32)
        c = _np.frombuffer(candidate_blob, dtype=_np.float32)
        if q.shape != c.shape or q.size == 0:
            return 0.0
        q_norm = float(_np.linalg.norm(q))
        c_norm = float(_np.linalg.norm(c))
        if q_norm == 0.0 or c_norm == 0.0:
            return 0.0
        sim = float(_np.dot(q, c) / (q_norm * c_norm))
        # Map [-1, 1] into [0, 1] to match Neo4j cosine score range.
        return max(0.0, min(1.0, (sim + 1.0) / 2.0))

    cand = _unpack_vector(candidate_blob)
    if not cand or len(cand) != len(query_vec):
        return 0.0
    dot = sum(a * b for a, b in zip(query_vec, cand))
    q_norm = math.sqrt(sum(a * a for a in query_vec))
    c_norm = math.sqrt(sum(b * b for b in cand))
    if q_norm == 0.0 or c_norm == 0.0:
        return 0.0
    sim = dot / (q_norm * c_norm)
    return max(0.0, min(1.0, (sim + 1.0) / 2.0))


def _bm25_to_positive_score(rank_score: float) -> float:
    """Strictly decreasing positive score in (0, 1) for SQLite FTS5 bm25() values."""
    clamped = max(-20.0, min(20.0, float(rank_score) / 5.0))
    return 1.0 / (1.0 + math.exp(clamped))


def _build_fts_query(query: str) -> Optional[str]:
    """Turn arbitrary user text into a safe FTS5 MATCH expression."""
    tokens = _FTS_TOKEN_RE.findall(query or "")
    deduped = list(dict.fromkeys(tok for tok in tokens if tok))
    if not deduped:
        return None
    return " OR ".join(f'"{tok}"' for tok in deduped[:24])


def _merge_hybrid_scores(
    vector_results: List[Dict[str, Any]],
    keyword_results: List[Dict[str, Any]],
    *,
    limit: int,
    vector_weight: float = 0.7,
    keyword_weight: float = 0.3,
) -> List[Dict[str, Any]]:
    if not vector_results and not keyword_results:
        return []

    if not vector_results:
        max_kw = max((item.get("_score", 0.0) for item in keyword_results), default=1.0) or 1.0
        ranked = []
        for item in keyword_results:
            copy_item = {k: v for k, v in item.items() if k != "_score"}
            copy_item["score"] = round(item.get("_score", 0.0) / max_kw, 4)
            ranked.append(copy_item)
        ranked.sort(key=lambda x: x["score"], reverse=True)
        return ranked[:limit]

    scores: Dict[str, Dict[str, Any]] = {}
    items: Dict[str, Dict[str, Any]] = {}

    max_vec = max((r.get("_score", 0.0) for r in vector_results), default=1.0) or 1.0
    for r in vector_results:
        uid = r["uuid"]
        items[uid] = r
        scores.setdefault(uid, {"v": 0.0, "k": 0.0})["v"] = r.get("_score", 0.0) / max_vec

    max_kw = max((r.get("_score", 0.0) for r in keyword_results), default=1.0) or 1.0
    for r in keyword_results:
        uid = r["uuid"]
        items.setdefault(uid, r)
        scores.setdefault(uid, {"v": 0.0, "k": 0.0})["k"] = r.get("_score", 0.0) / max_kw

    merged = []
    for uid, s in scores.items():
        combined = vector_weight * s["v"] + keyword_weight * s["k"]
        item = {k: v for k, v in items[uid].items() if k != "_score"}
        item["score"] = round(combined, 4)
        merged.append(item)

    merged.sort(key=lambda x: x["score"], reverse=True)
    return merged[:limit]


class SqliteGraphStorage(GraphStorage):
    """Embedded SQLite + FTS5 (+ optional vector) implementation of GraphStorage."""

    VECTOR_WEIGHT = 0.7
    KEYWORD_WEIGHT = 0.3

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        embedding_service: Optional[EmbeddingService] = None,
        ner_extractor: Optional[NERExtractor] = None,
    ):
        raw_path = db_path or Config.GRAPH_DB_PATH
        self.path = Path(raw_path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._embedding = embedding_service or EmbeddingService()
        self._ner = ner_extractor or NERExtractor()
        self._extraction_cache = (
            ExtractionCache() if Config.GRAPH_EXTRACTION_CACHE_ENABLED else None
        )
        self._fts5_enabled = False
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def _transaction(self):
        with self._lock:
            connection = self._connect()
            try:
                with connection:
                    yield connection
            finally:
                connection.close()

    def _initialize(self) -> None:
        with self._transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS graphs (
                    graph_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    ontology_json TEXT NOT NULL DEFAULT '{}',
                    embedding_provider TEXT NOT NULL DEFAULT '',
                    embedding_model TEXT NOT NULL DEFAULT '',
                    embedding_dimensions INTEGER NOT NULL DEFAULT 0,
                    embedding_provider_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS episodes (
                    uuid TEXT PRIMARY KEY,
                    graph_id TEXT NOT NULL REFERENCES graphs(graph_id) ON DELETE CASCADE,
                    data TEXT NOT NULL DEFAULT '',
                    processed INTEGER NOT NULL DEFAULT 1,
                    origin TEXT,
                    case_id TEXT,
                    case_version_id TEXT,
                    document_id TEXT,
                    filename TEXT,
                    document_type TEXT,
                    chunk_index INTEGER,
                    page INTEGER,
                    paragraph INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_episodes_graph_case
                ON episodes(graph_id, case_id, case_version_id, document_id, page, chunk_index)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS entities (
                    uuid TEXT PRIMARY KEY,
                    graph_id TEXT NOT NULL REFERENCES graphs(graph_id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    name_lower TEXT,
                    labels_json TEXT NOT NULL DEFAULT '["Entity"]',
                    summary TEXT NOT NULL DEFAULT '',
                    attributes_json TEXT NOT NULL DEFAULT '{}',
                    embedding_blob BLOB,
                    embedding_dim INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_graph_name
                ON entities(graph_id, name_lower)
                WHERE name_lower IS NOT NULL
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_entities_graph_created
                ON entities(graph_id, created_at DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS relations (
                    uuid TEXT PRIMARY KEY,
                    graph_id TEXT NOT NULL REFERENCES graphs(graph_id) ON DELETE CASCADE,
                    source_uuid TEXT NOT NULL REFERENCES entities(uuid) ON DELETE CASCADE,
                    target_uuid TEXT NOT NULL REFERENCES entities(uuid) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    fact TEXT NOT NULL DEFAULT '',
                    attributes_json TEXT NOT NULL DEFAULT '{}',
                    episode_ids_json TEXT NOT NULL DEFAULT '[]',
                    fact_embedding_blob BLOB,
                    fact_embedding_dim INTEGER NOT NULL DEFAULT 0,
                    case_id TEXT,
                    case_version_id TEXT,
                    document_id TEXT,
                    filename TEXT,
                    document_type TEXT,
                    chunk_index INTEGER,
                    page INTEGER,
                    paragraph INTEGER,
                    created_at TEXT NOT NULL,
                    valid_at TEXT,
                    invalid_at TEXT,
                    expired_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_relations_graph
                ON relations(graph_id, created_at DESC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_relations_src
                ON relations(graph_id, source_uuid)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_relations_tgt
                ON relations(graph_id, target_uuid)
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS entities_fts USING fts5(
                        uuid UNINDEXED,
                        graph_id UNINDEXED,
                        name,
                        summary,
                        tokenize='unicode61'
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS relations_fts USING fts5(
                        uuid UNINDEXED,
                        graph_id UNINDEXED,
                        name,
                        fact,
                        tokenize='unicode61'
                    )
                    """
                )
                self._fts5_enabled = True
            except sqlite3.OperationalError as exc:  # pragma: no cover - fallback if SQLite lacks FTS5
                logger.warning("SQLite FTS5 unavailable, using LIKE keyword search fallback: %s", exc)
                self._fts5_enabled = False

            conn.execute(
                """
                INSERT INTO schema_meta(key, value)
                VALUES('schema_version', ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
                """,
                (str(SCHEMA_VERSION),),
            )

    def close(self) -> None:
        """Close storage (connections are short-lived per transaction)."""
        return None

    def health_status(self) -> Dict[str, Any]:
        """Readiness status matching Neo4jStorage's status envelope."""
        embedding_status = self._embedding.health_status()
        status: Dict[str, Any] = {
            "healthy": False,
            "backend": "sqlite",
            "uri": f"sqlite://{self.path}",
            "path": str(self.path),
            "edition": "sqlite-embedded",
            "version": sqlite3.sqlite_version,
            "fts5_enabled": self._fts5_enabled,
            "error": None,
            "embedding": embedding_status,
            "vector_search_usable": False,
        }
        try:
            with self._transaction() as conn:
                conn.execute("SELECT 1").fetchone()
            status["healthy"] = True
            status["vector_search_usable"] = bool(
                self._embedding.enabled and embedding_status.get("healthy") is True
            )
        except Exception as exc:
            status["error"] = str(exc)
        return status

    # ----------------------------------------------------------------
    # Graph lifecycle
    # ----------------------------------------------------------------

    def create_graph(self, name: str, description: str = "") -> str:
        graph_id = str(uuid.uuid4())
        register("graph", graph_id)
        now = _utc_now()
        embedding_info = self._embedding.info

        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO graphs (
                    graph_id, name, description, ontology_json,
                    embedding_provider, embedding_model, embedding_dimensions,
                    embedding_provider_id, created_at
                ) VALUES (?, ?, ?, '{}', ?, ?, ?, ?, ?)
                """,
                (
                    graph_id,
                    name,
                    description,
                    embedding_info.provider,
                    embedding_info.model,
                    embedding_info.dimensions,
                    embedding_info.provider_id,
                    now,
                ),
            )

        logger.info("Created SQLite graph '%s' with id %s", name, graph_id)
        return graph_id

    @owned("graph", "graph_id")
    def delete_graph(self, graph_id: str) -> None:
        with self._transaction() as conn:
            if self._fts5_enabled:
                conn.execute("DELETE FROM entities_fts WHERE graph_id = ?", (graph_id,))
                conn.execute("DELETE FROM relations_fts WHERE graph_id = ?", (graph_id,))
            conn.execute("DELETE FROM graphs WHERE graph_id = ?", (graph_id,))
        logger.info("Deleted SQLite graph %s", graph_id)

    @owned("graph", "graph_id")
    def set_ontology(self, graph_id: str, ontology: Dict[str, Any]) -> None:
        with self._transaction() as conn:
            conn.execute(
                "UPDATE graphs SET ontology_json = ? WHERE graph_id = ?",
                (json.dumps(ontology, ensure_ascii=False), graph_id),
            )

    @owned("graph", "graph_id")
    def get_ontology(self, graph_id: str) -> Dict[str, Any]:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT ontology_json FROM graphs WHERE graph_id = ?",
                (graph_id,),
            ).fetchone()
            if row and row["ontology_json"]:
                return json.loads(row["ontology_json"])
            return {}

    @owned("graph", "graph_id")
    def get_graph_embedding_info(self, graph_id: str) -> Dict[str, Any]:
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT embedding_provider, embedding_model,
                       embedding_dimensions, embedding_provider_id
                FROM graphs WHERE graph_id = ?
                """,
                (graph_id,),
            ).fetchone()
            if not row:
                raise ValueError(f"Graph does not exist: {graph_id}")
            return {
                "provider": row["embedding_provider"],
                "model": row["embedding_model"],
                "dimensions": row["embedding_dimensions"],
                "provider_id": row["embedding_provider_id"],
            }

    def _is_graph_embedding_compatible(self, graph_info: Dict[str, Any]) -> bool:
        current = self._embedding.info
        if current.provider == "none":
            return True
        stored_id = graph_info.get("provider_id")
        if not stored_id:
            return True
        if graph_info.get("provider") == "none":
            return False
        return stored_id == current.provider_id

    def _assert_embedding_compatible(self, graph_id: str) -> None:
        graph_info = self.get_graph_embedding_info(graph_id)
        if not self._is_graph_embedding_compatible(graph_info):
            raise EmbeddingError(
                "Graph embedding provider mismatch: "
                f"graph uses {graph_info.get('provider_id')}, "
                f"active provider is {self._embedding.provider_id()}. "
                "Re-embed or rebuild the graph before continuing."
            )

    @owned("graph", "graph_id")
    def get_embedding_status(self, graph_id: str) -> Dict[str, Any]:
        graph_info = self.get_graph_embedding_info(graph_id)
        current = self._embedding.info
        compatible = self._is_graph_embedding_compatible(graph_info)
        keyword_only = current.provider == "none"

        with self._transaction() as conn:
            node_row = conn.execute(
                """
                SELECT count(*) AS total,
                       coalesce(sum(CASE WHEN embedding_blob IS NOT NULL AND embedding_dim = ?
                                         THEN 1 ELSE 0 END), 0) AS embedded
                FROM entities WHERE graph_id = ?
                """,
                (current.dimensions, graph_id),
            ).fetchone()
            rel_row = conn.execute(
                """
                SELECT count(*) AS total,
                       coalesce(sum(CASE WHEN fact_embedding_blob IS NOT NULL AND fact_embedding_dim = ?
                                         THEN 1 ELSE 0 END), 0) AS embedded
                FROM relations WHERE graph_id = ?
                """,
                (current.dimensions, graph_id),
            ).fetchone()

        node_count = int(node_row["total"] or 0)
        nodes_embedded = 0 if keyword_only else int(node_row["embedded"] or 0)
        relationship_count = int(rel_row["total"] or 0)
        relationships_embedded = 0 if keyword_only else int(rel_row["embedded"] or 0)
        nodes_missing = 0 if keyword_only else (node_count - nodes_embedded)
        relationships_missing = 0 if keyword_only else (relationship_count - relationships_embedded)
        total_items = node_count + relationship_count
        embedded_items = nodes_embedded + relationships_embedded

        issues: List[str] = []
        if not compatible:
            issues.append(
                "Graph embedding provider does not match the active provider; rebuild or re-embed before reporting."
            )
        if total_items == 0:
            issues.append("Graph has no entities or relationships to report on.")
        if not keyword_only and (nodes_missing or relationships_missing):
            issues.append(
                f"Missing embeddings: {nodes_missing}/{node_count} nodes and "
                f"{relationships_missing}/{relationship_count} relationships."
            )

        safe_to_report = compatible and total_items > 0 and (
            keyword_only or (not nodes_missing and not relationships_missing)
        )
        return {
            "graph_id": graph_id,
            "provider": graph_info.get("provider"),
            "model": graph_info.get("model"),
            "dimensions": graph_info.get("dimensions"),
            "provider_id": graph_info.get("provider_id"),
            "current_provider_id": current.provider_id,
            "mode": "keyword_only" if keyword_only else "hybrid",
            "compatible": compatible,
            "node_count": node_count,
            "nodes_embedded": nodes_embedded,
            "nodes_missing": nodes_missing,
            "relationship_count": relationship_count,
            "relationships_embedded": relationships_embedded,
            "relationships_missing": relationships_missing,
            "vector_coverage": embedded_items / total_items if total_items else 0.0,
            "safe_to_report": safe_to_report,
            "issues": issues,
        }

    @owned("graph", "graph_id")
    def get_graph_quality(self, graph_id: str) -> Dict[str, Any]:
        embedding_status = self.get_embedding_status(graph_id)

        with self._transaction() as conn:
            node_row = conn.execute(
                """
                SELECT count(*) AS total,
                       coalesce(sum(CASE WHEN trim(coalesce(summary, '')) = '' THEN 1 ELSE 0 END), 0) AS empty_summaries
                FROM entities WHERE graph_id = ?
                """,
                (graph_id,),
            ).fetchone()
            isolated_row = conn.execute(
                """
                SELECT count(*) AS isolated
                FROM entities e
                WHERE e.graph_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM relations r
                      WHERE r.graph_id = e.graph_id
                        AND (r.source_uuid = e.uuid OR r.target_uuid = e.uuid)
                  )
                """,
                (graph_id,),
            ).fetchone()
            rel_row = conn.execute(
                """
                SELECT count(*) AS total,
                       count(DISTINCT coalesce(name, '')) AS relation_type_count,
                       coalesce(sum(CASE WHEN trim(coalesce(fact, '')) = '' THEN 1 ELSE 0 END), 0) AS empty_facts
                FROM relations WHERE graph_id = ?
                """,
                (graph_id,),
            ).fetchone()
            label_rows = conn.execute(
                "SELECT labels_json FROM entities WHERE graph_id = ?",
                (graph_id,),
            ).fetchall()
            dup_row = conn.execute(
                """
                SELECT count(*) AS duplicate_name_groups,
                       coalesce(sum(cnt), 0) AS duplicate_nodes
                FROM (
                    SELECT lower(coalesce(name, '')) AS key, count(*) AS cnt
                    FROM entities
                    WHERE graph_id = ? AND trim(coalesce(name, '')) <> ''
                    GROUP BY lower(coalesce(name, ''))
                    HAVING count(*) > 1
                )
                """,
                (graph_id,),
            ).fetchone()
            ep_row = conn.execute(
                "SELECT count(*) AS episode_count FROM episodes WHERE graph_id = ?",
                (graph_id,),
            ).fetchone()
            uncited_rows = conn.execute(
                "SELECT episode_ids_json FROM relations WHERE graph_id = ?",
                (graph_id,),
            ).fetchall()

        distinct_labels = set()
        for row in label_rows:
            for lbl in self._decode_json_list(row["labels_json"]):
                if lbl and lbl != "Entity":
                    distinct_labels.add(lbl)

        uncited_facts = sum(
            1 for row in uncited_rows if not self._decode_json_list(row["episode_ids_json"])
        )

        node_count = int(node_row["total"] or 0)
        edge_count = int(rel_row["total"] or 0)
        empty_summaries = int(node_row["empty_summaries"] or 0)
        empty_facts = int(rel_row["empty_facts"] or 0)
        isolated_nodes = int(isolated_row["isolated"] or 0)
        entity_type_count = len(distinct_labels)
        relation_type_count = int(rel_row["relation_type_count"] or 0)
        duplicate_name_groups = int(dup_row["duplicate_name_groups"] or 0)
        duplicate_nodes = int(dup_row["duplicate_nodes"] or 0)
        episode_count = int(ep_row["episode_count"] or 0)

        relation_density = edge_count / node_count if node_count else 0.0
        isolated_ratio = isolated_nodes / node_count if node_count else 0.0
        empty_summary_ratio = empty_summaries / node_count if node_count else 0.0
        empty_fact_ratio = empty_facts / edge_count if edge_count else 0.0

        deductions: List[Dict[str, Any]] = []

        def deduct(points: int, code: str, message: str):
            deductions.append({"points": points, "code": code, "message": message})

        if node_count == 0:
            deduct(40, "no_entities", "Graph has no entities.")
        elif node_count < 5:
            deduct(18, "low_entity_count", f"Only {node_count} entities were extracted.")

        if edge_count == 0:
            deduct(32, "no_relationships", "Graph has no relationships.")
        elif edge_count < 3:
            deduct(14, "low_relationship_count", f"Only {edge_count} relationships were extracted.")

        if node_count and relation_density < 0.5:
            deduct(12, "low_relation_density", f"Relation density is {relation_density:.2f} edges per entity.")

        if isolated_ratio > 0.35:
            deduct(12, "high_isolated_nodes", f"{isolated_nodes}/{node_count} entities are isolated.")

        if empty_summary_ratio > 0:
            deduct(8, "empty_entity_summaries", f"{empty_summaries}/{node_count} entities have empty summaries.")

        if empty_fact_ratio > 0:
            deduct(8, "empty_relationship_facts", f"{empty_facts}/{edge_count} relationships have empty facts.")

        if node_count >= 5 and entity_type_count < 2:
            deduct(6, "low_entity_type_diversity", "Graph uses fewer than two entity types.")

        if edge_count >= 3 and relation_type_count < 2:
            deduct(6, "low_relation_type_diversity", "Graph uses fewer than two relationship types.")

        if duplicate_name_groups:
            deduct(6, "duplicate_entity_names", f"{duplicate_nodes} entities share duplicate normalized names.")

        score = max(0, 100 - sum(item["points"] for item in deductions))
        status = "pass"
        if score < 50:
            status = "fail"
        elif score < 75:
            status = "warn"

        return {
            "graph_id": graph_id,
            "score": score,
            "status": status,
            "safe_to_report": bool(embedding_status.get("safe_to_report") and score >= 50),
            "node_count": node_count,
            "edge_count": edge_count,
            "episode_count": episode_count,
            "entity_type_count": entity_type_count,
            "relation_type_count": relation_type_count,
            "relation_density": relation_density,
            "isolated_nodes": isolated_nodes,
            "isolated_ratio": isolated_ratio,
            "empty_summaries": empty_summaries,
            "empty_facts": empty_facts,
            "duplicate_name_groups": duplicate_name_groups,
            "duplicate_nodes": duplicate_nodes,
            "duplicate_entities": duplicate_nodes,
            "orphan_facts": empty_facts,
            "uncited_facts": uncited_facts,
            "search_readiness": {
                "ready": bool(embedding_status.get("safe_to_report")),
                "vector_coverage": embedding_status.get("vector_coverage", 0.0),
                "issues": embedding_status.get("issues", []),
            },
            "embedding": embedding_status,
            "deductions": deductions,
        }

    @owned("graph", "graph_id")
    def reembed_graph(self, graph_id: str, batch_size: int = 32) -> Dict[str, Any]:
        if not self._embedding.enabled:
            raise EmbeddingError(
                "Embeddings are disabled (EMBEDDING_PROVIDER=none). Configure an embedding provider before re-embedding."
            )

        # Validate graph exists; allow migrating from any previous provider/model
        # (including keyword-only or a different vector provider) to the active provider.
        self.get_graph_embedding_info(graph_id)

        with self._transaction() as conn:
            node_rows = conn.execute(
                "SELECT uuid, name, summary FROM entities WHERE graph_id = ?",
                (graph_id,),
            ).fetchall()
            rel_rows = conn.execute(
                "SELECT uuid, name, fact FROM relations WHERE graph_id = ?",
                (graph_id,),
            ).fetchall()

        nodes = [{"uuid": r["uuid"], "text": (r["summary"] or r["name"] or "").strip()} for r in node_rows]
        rels = [{"uuid": r["uuid"], "text": (r["fact"] or r["name"] or "").strip()} for r in rel_rows]
        texts = [item["text"] for item in nodes] + [item["text"] for item in rels]
        vectors = self._embedding.embed_batch(texts, batch_size=batch_size) if texts else []

        node_vectors = vectors[: len(nodes)]
        rel_vectors = vectors[len(nodes) :]
        info = self._embedding.info

        with self._transaction() as conn:
            for item, vec in zip(nodes, node_vectors):
                blob, dim = _pack_vector(vec)
                conn.execute(
                    "UPDATE entities SET embedding_blob = ?, embedding_dim = ? WHERE uuid = ? AND graph_id = ?",
                    (blob, dim, item["uuid"], graph_id),
                )
            for item, vec in zip(rels, rel_vectors):
                blob, dim = _pack_vector(vec)
                conn.execute(
                    "UPDATE relations SET fact_embedding_blob = ?, fact_embedding_dim = ? WHERE uuid = ? AND graph_id = ?",
                    (blob, dim, item["uuid"], graph_id),
                )
            conn.execute(
                """
                UPDATE graphs
                SET embedding_provider = ?, embedding_model = ?,
                    embedding_dimensions = ?, embedding_provider_id = ?
                WHERE graph_id = ?
                """,
                (info.provider, info.model, info.dimensions, info.provider_id, graph_id),
            )

        after = self.get_embedding_status(graph_id)
        return {
            "graph_id": graph_id,
            "embedded_nodes": len(nodes),
            "embedded_relationships": len(rels),
            "status": after,
        }

    # ----------------------------------------------------------------
    # Add data
    # ----------------------------------------------------------------

    def add_text(self, graph_id: str, text: str) -> str:
        self._assert_embedding_compatible(graph_id)
        ontology = self.get_ontology(graph_id)
        extraction = self._ner.extract(text, ontology)
        if extraction.pop("failed", False):
            raise RuntimeError("Entity extraction failed; see the NER log for the provider error")
        return self._write_extractions_batch(graph_id, [text], [extraction])[0]

    @owned("graph", "graph_id")
    def add_text_batch(
        self,
        graph_id: str,
        chunks: List[str],
        batch_size: int = 3,
        progress_callback: Optional[Callable] = None,
        cache_context: Optional[Dict[str, Any]] = None,
        profile_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        chunk_metadata: Optional[List[Dict[str, Any]]] = None,
    ) -> List[str]:
        batch_started = time.perf_counter()
        profile: Dict[str, Any] = {
            "llm_extraction_seconds": 0.0,
            "embedding_seconds": 0.0,
            "neo4j_write_seconds": 0.0,
            "cache_hits": 0,
            "cache_misses": 0,
        }
        self._assert_embedding_compatible(graph_id)
        ontology = self.get_ontology(graph_id)
        ontology_hash = (cache_context or {}).get("ontology_hash") or ExtractionCache.hash_ontology(ontology)
        file_hash = (cache_context or {}).get("file_hash") or ExtractionCache.hash_text("\n".join(chunks))

        extractions: Dict[int, Dict[str, Any]] = {}
        missing: List[tuple[int, str, str]] = []

        for idx, chunk in enumerate(chunks):
            if not chunk or not chunk.strip():
                extractions[idx] = {"entities": [], "relations": []}
                continue
            chunk_hash = ExtractionCache.hash_text(chunk)
            cached = (
                self._extraction_cache.get(file_hash, chunk_hash, ontology_hash)
                if self._extraction_cache
                else None
            )
            if cached is not None:
                try:
                    _validate_extraction_labels(cached)
                except ValueError:
                    cached = None
            if cached is not None:
                extractions[idx] = cached
                profile["cache_hits"] += 1
            else:
                profile["cache_misses"] += 1
                missing.append((idx, chunk, chunk_hash))

        if missing:
            miss_chunks = [chunk for _, chunk, _ in missing]
            llm_started = time.perf_counter()
            if hasattr(self._ner, "extract_batch"):
                miss_extractions = self._ner.extract_batch(miss_chunks, ontology)
            else:
                miss_extractions = [self._ner.extract(chunk, ontology) for chunk in miss_chunks]
            profile["llm_extraction_seconds"] += time.perf_counter() - llm_started

            failed = [extraction.pop("failed", False) for extraction in miss_extractions]
            for (idx, _chunk, chunk_hash), extraction, chunk_failed in zip(missing, miss_extractions, failed):
                if chunk_failed:
                    continue
                _validate_extraction_labels(extraction)
                extractions[idx] = extraction
                if self._extraction_cache:
                    self._extraction_cache.set(file_hash, chunk_hash, ontology_hash, extraction)
            if any(failed):
                raise RuntimeError(
                    f"Entity extraction failed for {sum(failed)} of {len(failed)} chunks; "
                    "see the NER log for the provider error, then build again"
                )

        ordered_extractions = [extractions.get(i, {"entities": [], "relations": []}) for i in range(len(chunks))]
        episode_ids = self._write_extractions_batch(
            graph_id,
            chunks,
            ordered_extractions,
            profile=profile,
            chunk_metadata=chunk_metadata,
        )

        if progress_callback:
            progress_callback(1.0)

        profile["total_seconds"] = time.perf_counter() - batch_started
        for key, value in list(profile.items()):
            if isinstance(value, float):
                profile[key] = round(value, 4)
        if profile_callback:
            profile_callback(profile)

        return episode_ids

    @owned("graph", "graph_id")
    def _write_extractions_batch(
        self,
        graph_id: str,
        chunks: List[str],
        extractions: List[Dict[str, Any]],
        profile: Optional[Dict[str, Any]] = None,
        chunk_metadata: Optional[List[Dict[str, Any]]] = None,
    ) -> List[str]:
        now = _utc_now()
        episode_rows = []
        entity_rows_by_key: Dict[str, Dict[str, Any]] = {}
        relation_specs = []
        embed_texts: List[str] = []

        metadata_rows = chunk_metadata or [{} for _ in chunks]
        for chunk_index, (chunk, extraction) in enumerate(zip(chunks, extractions)):
            _validate_extraction_labels(extraction)
            metadata = metadata_rows[chunk_index] if chunk_index < len(metadata_rows) else {}
            for key, kind in [("case_id", "case"), ("version_id", "version"), ("case_version_id", "version")]:
                if metadata.get(key):
                    require(kind, metadata[key])
            episode_id = str(uuid.uuid4())
            episode_origin = metadata.get("origin")
            if episode_origin is None and metadata.get("document_id"):
                episode_origin = "source_document"
            episode_rows.append({
                "uuid": episode_id,
                "graph_id": graph_id,
                "data": chunk,
                "created_at": now,
                "origin": episode_origin,
                "case_id": metadata.get("case_id"),
                "case_version_id": metadata.get("version_id") or metadata.get("case_version_id"),
                "document_id": metadata.get("document_id"),
                "filename": metadata.get("filename"),
                "document_type": metadata.get("document_type"),
                "chunk_index": metadata.get("chunk_index"),
                "page": metadata.get("page"),
                "paragraph": metadata.get("paragraph"),
            })

            for entity in extraction.get("entities", []):
                name = str(entity.get("name", "")).strip()
                etype = _validate_entity_label(entity.get("type", "Entity") or "Entity")
                if not name:
                    continue
                name_lower = name.lower()
                if name_lower not in entity_rows_by_key:
                    summary = f"{name} ({etype})"
                    labels = ["Entity"] if etype == "Entity" else ["Entity", etype]
                    entity_rows_by_key[name_lower] = {
                        "uuid": str(uuid.uuid4()),
                        "graph_id": graph_id,
                        "name_lower": name_lower,
                        "name": name,
                        "labels": labels,
                        "summary": summary,
                        "attributes_json": json.dumps(entity.get("attributes", {}) or {}, ensure_ascii=False),
                        "embedding_index": len(embed_texts),
                        "embedding": [],
                        "created_at": now,
                    }
                    embed_texts.append(summary)
                elif etype != "Entity" and etype not in entity_rows_by_key[name_lower]["labels"]:
                    entity_rows_by_key[name_lower]["labels"].append(etype)

            for relation in extraction.get("relations", []):
                source_key = str(relation.get("source", "")).strip().lower()
                target_key = str(relation.get("target", "")).strip().lower()
                if not source_key or not target_key:
                    continue
                fact = str(
                    relation.get("fact")
                    or f"{relation.get('source', '')} {relation.get('type', '')} {relation.get('target', '')}"
                ).strip()
                relation_specs.append({
                    "uuid": str(uuid.uuid4()),
                    "graph_id": graph_id,
                    "source_key": source_key,
                    "target_key": target_key,
                    "name": str(relation.get("type", "RELATED_TO") or "RELATED_TO"),
                    "fact": fact,
                    "embedding_index": len(embed_texts),
                    "episode_id": episode_id,
                    "created_at": now,
                    "case_id": metadata.get("case_id"),
                    "case_version_id": metadata.get("version_id") or metadata.get("case_version_id"),
                    "document_id": metadata.get("document_id"),
                    "filename": metadata.get("filename"),
                    "document_type": metadata.get("document_type"),
                    "chunk_index": metadata.get("chunk_index"),
                    "page": metadata.get("page"),
                    "paragraph": metadata.get("paragraph"),
                })
                embed_texts.append(fact)

        embedding_start = time.perf_counter()
        embeddings: List[List[float]] = []
        if embed_texts and self._embedding.enabled:
            try:
                embeddings = self._embedding.embed_batch(embed_texts)
            except Exception as exc:
                raise EmbeddingError(
                    "Batch embedding failed. Graph build stopped to avoid storing empty vectors. "
                    f"Provider={self._embedding.provider_id()} Error={exc}"
                ) from exc
        if profile is not None:
            profile["embedding_seconds"] = profile.get("embedding_seconds", 0.0) + (
                time.perf_counter() - embedding_start
            )

        for row in entity_rows_by_key.values():
            idx = row.pop("embedding_index")
            row["embedding"] = embeddings[idx] if idx < len(embeddings) else []
        for row in relation_specs:
            idx = row.pop("embedding_index")
            row["fact_embedding"] = embeddings[idx] if idx < len(embeddings) else []

        write_start = time.perf_counter()
        with self._transaction() as conn:
            for ep in episode_rows:
                conn.execute(
                    """
                    INSERT INTO episodes (
                        uuid, graph_id, data, processed, origin, case_id, case_version_id,
                        document_id, filename, document_type, chunk_index, page, paragraph, created_at
                    ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ep["uuid"],
                        ep["graph_id"],
                        ep["data"],
                        ep["origin"],
                        ep["case_id"],
                        ep["case_version_id"],
                        ep["document_id"],
                        ep["filename"],
                        ep["document_type"],
                        ep["chunk_index"],
                        ep["page"],
                        ep["paragraph"],
                        ep["created_at"],
                    ),
                )

            entity_uuid_by_key: Dict[str, str] = {}
            for row in entity_rows_by_key.values():
                existing = conn.execute(
                    """
                    SELECT uuid, summary, labels_json
                    FROM entities
                    WHERE graph_id = ? AND name_lower = ?
                    """,
                    (graph_id, row["name_lower"]),
                ).fetchone()
                blob, dim = _pack_vector(row["embedding"])

                if existing:
                    actual_uuid = existing["uuid"]
                    merged_summary = existing["summary"] if (existing["summary"] or "").strip() else row["summary"]
                    merged_labels = list(dict.fromkeys(
                        self._decode_json_list(existing["labels_json"]) + row["labels"]
                    ))
                    conn.execute(
                        """
                        UPDATE entities
                        SET summary = ?, labels_json = ?, attributes_json = ?,
                            embedding_blob = COALESCE(?, embedding_blob),
                            embedding_dim = CASE WHEN ? > 0 THEN ? ELSE embedding_dim END
                        WHERE uuid = ?
                        """,
                        (
                            merged_summary,
                            json.dumps(merged_labels, ensure_ascii=False),
                            row["attributes_json"],
                            blob,
                            dim,
                            dim,
                            actual_uuid,
                        ),
                    )
                    if self._fts5_enabled:
                        conn.execute("DELETE FROM entities_fts WHERE uuid = ?", (actual_uuid,))
                        conn.execute(
                            "INSERT INTO entities_fts(uuid, graph_id, name, summary) VALUES (?, ?, ?, ?)",
                            (actual_uuid, graph_id, row["name"], merged_summary),
                        )
                    entity_uuid_by_key[row["name_lower"]] = actual_uuid
                else:
                    actual_uuid = row["uuid"]
                    conn.execute(
                        """
                        INSERT INTO entities (
                            uuid, graph_id, name, name_lower, labels_json, summary,
                            attributes_json, embedding_blob, embedding_dim, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            actual_uuid,
                            graph_id,
                            row["name"],
                            row["name_lower"],
                            json.dumps(row["labels"], ensure_ascii=False),
                            row["summary"],
                            row["attributes_json"],
                            blob,
                            dim,
                            row["created_at"],
                        ),
                    )
                    if self._fts5_enabled:
                        conn.execute(
                            "INSERT INTO entities_fts(uuid, graph_id, name, summary) VALUES (?, ?, ?, ?)",
                            (actual_uuid, graph_id, row["name"], row["summary"]),
                        )
                    entity_uuid_by_key[row["name_lower"]] = actual_uuid

            for rel in relation_specs:
                source_uuid = entity_uuid_by_key.get(rel["source_key"])
                target_uuid = entity_uuid_by_key.get(rel["target_key"])
                if not source_uuid or not target_uuid:
                    # Also resolve against entities previously persisted in earlier batches.
                    if not source_uuid:
                        src_row = conn.execute(
                            "SELECT uuid FROM entities WHERE graph_id = ? AND name_lower = ?",
                            (graph_id, rel["source_key"]),
                        ).fetchone()
                        source_uuid = src_row["uuid"] if src_row else None
                    if not target_uuid:
                        tgt_row = conn.execute(
                            "SELECT uuid FROM entities WHERE graph_id = ? AND name_lower = ?",
                            (graph_id, rel["target_key"]),
                        ).fetchone()
                        target_uuid = tgt_row["uuid"] if tgt_row else None
                if not source_uuid or not target_uuid:
                    logger.warning(
                        "Skipping relation %s->%s: entity not found in graph",
                        rel["source_key"],
                        rel["target_key"],
                    )
                    continue

                blob, dim = _pack_vector(rel["fact_embedding"])
                conn.execute(
                    """
                    INSERT INTO relations (
                        uuid, graph_id, source_uuid, target_uuid, name, fact,
                        attributes_json, episode_ids_json, fact_embedding_blob, fact_embedding_dim,
                        case_id, case_version_id, document_id, filename, document_type,
                        chunk_index, page, paragraph, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rel["uuid"],
                        graph_id,
                        source_uuid,
                        target_uuid,
                        rel["name"],
                        rel["fact"],
                        json.dumps([rel["episode_id"]]),
                        blob,
                        dim,
                        rel["case_id"],
                        rel["case_version_id"],
                        rel["document_id"],
                        rel["filename"],
                        rel["document_type"],
                        rel["chunk_index"],
                        rel["page"],
                        rel["paragraph"],
                        rel["created_at"],
                    ),
                )
                if self._fts5_enabled:
                    conn.execute(
                        "INSERT INTO relations_fts(uuid, graph_id, name, fact) VALUES (?, ?, ?, ?)",
                        (rel["uuid"], graph_id, rel["name"], rel["fact"]),
                    )

        if profile is not None:
            profile["neo4j_write_seconds"] = profile.get("neo4j_write_seconds", 0.0) + (
                time.perf_counter() - write_start
            )

        return [row["uuid"] for row in episode_rows]

    @owned("graph", "graph_id")
    def add_agent_memories(self, graph_id: str, memories: List[Dict[str, Any]]) -> List[str]:
        clean_memories = [
            memory for memory in memories
            if memory.get("text") and str(memory.get("text")).strip()
        ]
        if not clean_memories:
            return []

        texts = [str(memory["text"])[:2000] for memory in clean_memories]
        embeddings = (
            self._embedding.embed_batch(texts)
            if self._embedding.enabled
            else [[] for _ in texts]
        )
        now = _utc_now()
        written_ids: List[str] = []

        with self._transaction() as conn:
            for memory, text, embedding in zip(clean_memories, texts, embeddings):
                memory_uuid = memory.get("memory_id") or str(uuid.uuid4())
                attrs = {
                    "agent_id": memory.get("agent_id"),
                    "agent_name": memory.get("agent_name"),
                    "platform": memory.get("platform"),
                    "action_type": memory.get("action_type"),
                    "round_num": memory.get("round_num"),
                    "importance": memory.get("importance", 0.25),
                    "recency": memory.get("recency") or memory.get("timestamp") or now,
                    "source": memory.get("source", "simulation"),
                    "visibility": memory.get("visibility", "public"),
                }
                name = f"Memory: {attrs.get('agent_name') or attrs.get('agent_id')} {attrs.get('action_type')}"
                blob, dim = _pack_vector(embedding)
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO entities (
                        uuid, graph_id, name, name_lower, labels_json, summary,
                        attributes_json, embedding_blob, embedding_dim, created_at
                    ) VALUES (?, ?, ?, NULL, '["Entity","AgentMemory"]', ?, ?, ?, ?, ?)
                    """,
                    (
                        memory_uuid,
                        graph_id,
                        name,
                        text,
                        json.dumps(attrs, ensure_ascii=False),
                        blob,
                        dim,
                        now,
                    ),
                )
                if cursor.rowcount and self._fts5_enabled:
                    conn.execute(
                        "INSERT INTO entities_fts(uuid, graph_id, name, summary) VALUES (?, ?, ?, ?)",
                        (memory_uuid, graph_id, name, text),
                    )
                written_ids.append(memory_uuid)

        logger.info("[agent_memory] Wrote %s memory records to SQLite graph %s", len(written_ids), graph_id)
        return written_ids

    def wait_for_processing(
        self,
        episode_ids: List[str],
        progress_callback: Optional[Callable] = None,
        timeout: int = 600,
    ) -> None:
        if progress_callback:
            progress_callback(1.0)

    # ----------------------------------------------------------------
    # Read nodes & edges
    # ----------------------------------------------------------------

    @owned("graph", "graph_id")
    def get_all_nodes(self, graph_id: str, limit: int = 2000, include_memories: bool = False) -> List[Dict[str, Any]]:
        memory_clause = "" if include_memories else 'AND labels_json NOT LIKE \'%"AgentMemory"%\''
        with self._transaction() as conn:
            rows = conn.execute(
                f"""
                SELECT uuid, name, labels_json, summary, attributes_json, created_at
                FROM entities
                WHERE graph_id = ?
                {memory_clause}
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (graph_id, limit),
            ).fetchall()
            nodes = [self._row_to_node_dict(row) for row in rows]
            if not include_memories:
                nodes = [node for node in nodes if "AgentMemory" not in (node.get("labels") or [])]
            return nodes

    def get_node(self, uuid: str) -> Optional[Dict[str, Any]]:
        with self._transaction() as conn:
            row = conn.execute(
                """
                SELECT uuid, graph_id, name, labels_json, summary, attributes_json, created_at
                FROM entities WHERE uuid = ?
                """,
                (uuid,),
            ).fetchone()
            if not row:
                return None
            require("graph", row["graph_id"])
            return self._row_to_node_dict(row)

    def get_node_edges(self, node_uuid: str) -> List[Dict[str, Any]]:
        node = self.get_node(node_uuid)
        if node is None:
            return []
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT r.*
                FROM relations r
                JOIN entities e ON e.uuid = ?
                WHERE r.graph_id = e.graph_id
                  AND (r.source_uuid = ? OR r.target_uuid = ?)
                """,
                (node_uuid, node_uuid, node_uuid),
            ).fetchall()
            return [self._row_to_edge_dict(row) for row in rows]

    @owned("graph", "graph_id")
    def get_nodes_by_label(self, graph_id: str, label: str) -> List[Dict[str, Any]]:
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT uuid, name, labels_json, summary, attributes_json, created_at
                FROM entities WHERE graph_id = ?
                """,
                (graph_id,),
            ).fetchall()
            matched = []
            for row in rows:
                labels = self._decode_json_list(row["labels_json"])
                if label in labels:
                    matched.append(self._row_to_node_dict(row))
            return matched

    @owned("graph", "graph_id")
    def get_all_edges(self, graph_id: str) -> List[Dict[str, Any]]:
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM relations
                WHERE graph_id = ?
                ORDER BY created_at DESC
                """,
                (graph_id,),
            ).fetchall()
            return [self._row_to_edge_dict(row) for row in rows]

    @owned("graph", "graph_id")
    def get_source_chunks(self, graph_id: str, case_id: str, case_version_id: str) -> List[Dict[str, Any]]:
        if not case_id or not case_version_id:
            return []
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM episodes
                WHERE graph_id = ? AND case_id = ? AND case_version_id = ?
                  AND document_id IS NOT NULL
                ORDER BY document_id, page IS NULL, page, chunk_index, uuid
                LIMIT 2001
                """,
                (graph_id, case_id, case_version_id),
            ).fetchall()
            return [self._row_to_episode_dict(row) for row in rows]

    @owned("graph", "graph_id")
    def get_source_inventory(self, graph_id: str, case_id: str, case_version_id: str):
        from ..models.case import CaseManager
        case = CaseManager.get_case(case_id)
        matches = (
            [v for v in case.versions if v.version_id == case_version_id and v.graph_id == graph_id]
            if case
            else []
        )
        if len(matches) != 1:
            return None
        version = matches[0]
        profile = version.build_profile if isinstance(version.build_profile, dict) else {}
        profiles = profile.get("per_document", [])
        profiles = profiles if isinstance(profiles, list) else []
        inventory = []
        for document in version.documents:
            matching = [
                p for p in profiles
                if isinstance(p, dict)
                and p.get("document_id") == document.document_id
                and p.get("hash") == document.hash
                and p.get("text_length") == document.text_length
            ]
            count = matching[0].get("chunk_count") if len(matching) == 1 else None
            inventory.append({
                "document_id": document.document_id,
                "filename": document.filename,
                "text_length": document.text_length,
                "source_hash": document.hash,
                "chunk_count": count,
                "chunk_indices": list(range(count)) if type(count) is int and 0 <= count <= 2000 else None,
            })
        return inventory

    @owned("graph", "graph_id")
    def get_document_covers(self, graph_id: str, case_id: str, case_version_id: str) -> List[Dict[str, Any]]:
        if not case_id or not case_version_id:
            return []
        with self._transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM episodes
                WHERE graph_id = ? AND case_id = ? AND case_version_id = ?
                  AND page = 1 AND document_id IS NOT NULL
                ORDER BY document_id, chunk_index
                LIMIT 25
                """,
                (graph_id, case_id, case_version_id),
            ).fetchall()
            return [self._row_to_episode_dict(row) for row in rows]

    # ----------------------------------------------------------------
    # Hybrid / Keyword Search
    # ----------------------------------------------------------------

    @owned("graph", "graph_id")
    def search(
        self,
        graph_id: str,
        query: str,
        limit: int = 10,
        scope: str = "edges",
    ) -> Dict[str, Any]:
        self._assert_embedding_compatible(graph_id)
        result: Dict[str, Any] = {"edges": [], "nodes": [], "query": query}
        query_vector: List[float] = []
        if self._embedding.enabled and query and query.strip():
            query_vector = self._embedding.embed(query)

        with self._transaction() as conn:
            vec_weight = float(getattr(Config, "RETRIEVAL_VECTOR_WEIGHT", self.VECTOR_WEIGHT))
            kw_weight = float(getattr(Config, "RETRIEVAL_KEYWORD_WEIGHT", self.KEYWORD_WEIGHT))
            if scope in ("edges", "both"):
                candidate_limit = max(limit * 3, 15) if getattr(Config, "RETRIEVAL_RERANK_ENABLED", True) else limit * 2
                vec_hits = (
                    self._vector_search_edges(conn, graph_id, query_vector, candidate_limit)
                    if query_vector
                    else []
                )
                kw_hits = self._keyword_search_edges(conn, graph_id, query, candidate_limit)
                merged_edges = _merge_hybrid_scores(
                    vec_hits,
                    kw_hits,
                    limit=candidate_limit if getattr(Config, "RETRIEVAL_RERANK_ENABLED", True) else limit,
                    vector_weight=vec_weight,
                    keyword_weight=kw_weight,
                )
                if getattr(Config, "RETRIEVAL_RERANK_ENABLED", True) and merged_edges:
                    from ..services.retrieval_reranker import rerank_edges

                    node_rows = conn.execute(
                        "SELECT uuid, name FROM entities WHERE graph_id = ?",
                        (graph_id,),
                    ).fetchall()
                    nodes_by_uuid = {r["uuid"]: {"uuid": r["uuid"], "name": r["name"]} for r in node_rows}
                    deg_rows = conn.execute(
                        """
                        SELECT entity_uuid, COUNT(*) AS deg FROM (
                            SELECT source_uuid AS entity_uuid FROM relations WHERE graph_id = ?
                            UNION ALL
                            SELECT target_uuid AS entity_uuid FROM relations WHERE graph_id = ?
                        ) GROUP BY entity_uuid
                        """,
                        (graph_id, graph_id),
                    ).fetchall()
                    entity_degrees = {r["entity_uuid"]: int(r["deg"]) for r in deg_rows}
                    result["edges"] = rerank_edges(
                        query,
                        merged_edges,
                        limit=limit,
                        nodes_by_uuid=nodes_by_uuid,
                        entity_degrees=entity_degrees,
                    )
                else:
                    result["edges"] = merged_edges[:limit]

            if scope in ("nodes", "both"):
                vec_hits = (
                    self._vector_search_nodes(conn, graph_id, query_vector, limit * 2)
                    if query_vector
                    else []
                )
                kw_hits = self._keyword_search_nodes(conn, graph_id, query, limit * 2)
                result["nodes"] = _merge_hybrid_scores(
                    vec_hits,
                    kw_hits,
                    limit=limit,
                    vector_weight=vec_weight,
                    keyword_weight=kw_weight,
                )

            edges = result.get("edges", [])
            episode_ids = list(dict.fromkeys(
                eid for edge in edges for eid in edge.get("episode_ids", [])
            ))
            if episode_ids:
                placeholders = ",".join("?" for _ in episode_ids)
                ep_rows = conn.execute(
                    f"SELECT * FROM episodes WHERE graph_id = ? AND uuid IN ({placeholders})",
                    (graph_id, *episode_ids),
                ).fetchall()
                episodes = {row["uuid"]: self._row_to_episode_dict(row) for row in ep_rows}
                for edge in edges:
                    sources = []
                    for eid in edge.get("episode_ids", []):
                        episode = episodes.get(eid)
                        if not episode or not isinstance(episode.get("data"), str):
                            continue
                        excerpt = episode["data"]
                        ep_origin = episode.get("origin")
                        if ep_origin is None:
                            ep_origin = "source_document" if episode.get("document_id") else "unknown"
                        sources.append({
                            "evidence_id": f"episode:{eid}",
                            "episode_id": eid,
                            "origin": ep_origin,
                            "excerpt": excerpt,
                            "source_hash": hashlib.sha256(excerpt.encode()).hexdigest(),
                            "graph_id": graph_id,
                            "case_id": episode.get("case_id"),
                            "case_version_id": episode.get("case_version_id"),
                            "document_id": episode.get("document_id"),
                            "filename": episode.get("filename"),
                            "locator": {
                                "page": episode.get("page"),
                                "paragraph": episode.get("paragraph"),
                                "chunk_index": episode.get("chunk_index"),
                                "char_start": 0,
                                "char_end": len(excerpt),
                                "offset_basis": "stored_chunk",
                            },
                        })
                    edge["source_evidence"] = sources

        return result

    def _vector_search_edges(
        self, conn: sqlite3.Connection, graph_id: str, query_vector: List[float], limit: int
    ) -> List[Dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM relations WHERE graph_id = ? AND fact_embedding_blob IS NOT NULL",
            (graph_id,),
        ).fetchall()
        scored = []
        for row in rows:
            score = _cosine_similarity(query_vector, row["fact_embedding_blob"])
            if score > 0.0:
                edge = self._row_to_search_edge_dict(row)
                edge["_score"] = score
                scored.append(edge)
        scored.sort(key=lambda item: item["_score"], reverse=True)
        return scored[:limit]

    def _vector_search_nodes(
        self, conn: sqlite3.Connection, graph_id: str, query_vector: List[float], limit: int
    ) -> List[Dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM entities WHERE graph_id = ? AND embedding_blob IS NOT NULL",
            (graph_id,),
        ).fetchall()
        scored = []
        for row in rows:
            score = _cosine_similarity(query_vector, row["embedding_blob"])
            if score > 0.0:
                node = self._row_to_node_dict(row)
                node["graph_id"] = row["graph_id"]
                node["_score"] = score
                scored.append(node)
        scored.sort(key=lambda item: item["_score"], reverse=True)
        return scored[:limit]

    def _keyword_search_edges(
        self, conn: sqlite3.Connection, graph_id: str, query: str, limit: int
    ) -> List[Dict[str, Any]]:
        fts_query = _build_fts_query(query)
        if self._fts5_enabled and fts_query:
            try:
                rows = conn.execute(
                    """
                    SELECT r.*, bm25(relations_fts) AS rank_score
                    FROM relations_fts f
                    JOIN relations r ON r.uuid = f.uuid
                    WHERE f.graph_id = ? AND relations_fts MATCH ?
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    (graph_id, fts_query, limit),
                ).fetchall()
                if rows:
                    hits = []
                    for row in rows:
                        edge = self._row_to_search_edge_dict(row)
                        edge["_score"] = _bm25_to_positive_score(row["rank_score"])
                        hits.append(edge)
                    return hits
            except sqlite3.OperationalError as exc:
                logger.warning("SQLite FTS5 edge search fell back to LIKE: %s", exc)

        return self._like_search_edges(conn, graph_id, query, limit)

    def _like_search_edges(
        self, conn: sqlite3.Connection, graph_id: str, query: str, limit: int
    ) -> List[Dict[str, Any]]:
        cleaned = (query or "").strip().lower()
        if not cleaned:
            return []
        terms = list(dict.fromkeys([cleaned, *(t for t in _FTS_TOKEN_RE.findall(cleaned) if len(t) > 1)]))[:8]
        rows = conn.execute(
            "SELECT * FROM relations WHERE graph_id = ?",
            (graph_id,),
        ).fetchall()
        hits = []
        for row in rows:
            haystack = f"{row['name'] or ''} {row['fact'] or ''}".lower()
            score = 0.0
            if cleaned in haystack:
                score += 10.0
            for term in terms[1:]:
                if term in haystack:
                    score += 2.0
            if score > 0.0:
                edge = self._row_to_search_edge_dict(row)
                edge["_score"] = score
                hits.append(edge)
        hits.sort(key=lambda item: item["_score"], reverse=True)
        return hits[:limit]

    def _keyword_search_nodes(
        self, conn: sqlite3.Connection, graph_id: str, query: str, limit: int
    ) -> List[Dict[str, Any]]:
        fts_query = _build_fts_query(query)
        if self._fts5_enabled and fts_query:
            try:
                rows = conn.execute(
                    """
                    SELECT e.*, bm25(entities_fts) AS rank_score
                    FROM entities_fts f
                    JOIN entities e ON e.uuid = f.uuid
                    WHERE f.graph_id = ? AND entities_fts MATCH ?
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    (graph_id, fts_query, limit),
                ).fetchall()
                if rows:
                    hits = []
                    for row in rows:
                        node = self._row_to_node_dict(row)
                        node["graph_id"] = row["graph_id"]
                        node["_score"] = _bm25_to_positive_score(row["rank_score"])
                        hits.append(node)
                    return hits
            except sqlite3.OperationalError as exc:
                logger.warning("SQLite FTS5 node search fell back to LIKE: %s", exc)

        return self._like_search_nodes(conn, graph_id, query, limit)

    def _like_search_nodes(
        self, conn: sqlite3.Connection, graph_id: str, query: str, limit: int
    ) -> List[Dict[str, Any]]:
        cleaned = (query or "").strip().lower()
        if not cleaned:
            return []
        terms = list(dict.fromkeys([cleaned, *(t for t in _FTS_TOKEN_RE.findall(cleaned) if len(t) > 1)]))[:8]
        rows = conn.execute(
            "SELECT * FROM entities WHERE graph_id = ?",
            (graph_id,),
        ).fetchall()
        hits = []
        for row in rows:
            haystack = f"{row['name'] or ''} {row['summary'] or ''}".lower()
            score = 0.0
            if cleaned in haystack:
                score += 10.0
            for term in terms[1:]:
                if term in haystack:
                    score += 2.0
            if score > 0.0:
                node = self._row_to_node_dict(row)
                node["graph_id"] = row["graph_id"]
                node["_score"] = score
                hits.append(node)
        hits.sort(key=lambda item: item["_score"], reverse=True)
        return hits[:limit]

    # ----------------------------------------------------------------
    # Graph info & dump
    # ----------------------------------------------------------------

    @owned("graph", "graph_id")
    def get_graph_info(self, graph_id: str) -> Dict[str, Any]:
        with self._transaction() as conn:
            node_count = int(
                conn.execute("SELECT count(*) FROM entities WHERE graph_id = ?", (graph_id,)).fetchone()[0]
            )
            edge_count = int(
                conn.execute("SELECT count(*) FROM relations WHERE graph_id = ?", (graph_id,)).fetchone()[0]
            )
            label_rows = conn.execute(
                "SELECT labels_json FROM entities WHERE graph_id = ?",
                (graph_id,),
            ).fetchall()
        entity_types = sorted({
            lbl
            for row in label_rows
            for lbl in self._decode_json_list(row["labels_json"])
            if lbl and lbl != "Entity"
        })
        return {
            "graph_id": graph_id,
            "node_count": node_count,
            "edge_count": edge_count,
            "entity_types": entity_types,
        }

    @owned("graph", "graph_id")
    def get_graph_data(self, graph_id: str, include_memories: bool = False) -> Dict[str, Any]:
        node_memory_clause = "" if include_memories else 'AND labels_json NOT LIKE \'%"AgentMemory"%\''
        edge_memory_clause = (
            ""
            if include_memories
            else 'AND src.labels_json NOT LIKE \'%"AgentMemory"%\' AND tgt.labels_json NOT LIKE \'%"AgentMemory"%\''
        )
        with self._transaction() as conn:
            node_rows = conn.execute(
                f"""
                SELECT uuid, name, labels_json, summary, attributes_json, created_at
                FROM entities WHERE graph_id = ?
                {node_memory_clause}
                """,
                (graph_id,),
            ).fetchall()
            edge_rows = conn.execute(
                f"""
                SELECT r.*, src.name AS src_name, tgt.name AS tgt_name
                FROM relations r
                JOIN entities src ON src.uuid = r.source_uuid
                JOIN entities tgt ON tgt.uuid = r.target_uuid
                WHERE r.graph_id = ?
                {edge_memory_clause}
                """,
                (graph_id,),
            ).fetchall()

        nodes = [self._row_to_node_dict(row) for row in node_rows]
        if not include_memories:
            nodes = [node for node in nodes if "AgentMemory" not in (node.get("labels") or [])]
        edges = []
        for row in edge_rows:
            ed = self._row_to_edge_dict(row)
            ed["fact_type"] = ed["name"]
            ed["source_node_name"] = row["src_name"] or ""
            ed["target_node_name"] = row["tgt_name"] or ""
            ed["episodes"] = ed.get("episode_ids", [])
            edges.append(ed)

        return {
            "graph_id": graph_id,
            "nodes": nodes,
            "edges": edges,
            "node_count": len(nodes),
            "edge_count": len(edges),
        }

    # ----------------------------------------------------------------
    # Row conversion helpers
    # ----------------------------------------------------------------

    @staticmethod
    def _decode_json_dict(raw: Any) -> Dict[str, Any]:
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}

    @staticmethod
    def _decode_json_list(raw: Any) -> List[Any]:
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, list) else []
        except (json.JSONDecodeError, TypeError):
            return []

    @classmethod
    def _row_to_node_dict(cls, row: sqlite3.Row) -> Dict[str, Any]:
        labels = [lbl for lbl in cls._decode_json_list(row["labels_json"]) if lbl != "Entity"]
        return {
            "uuid": row["uuid"] or "",
            "name": row["name"] or "",
            "labels": labels,
            "summary": row["summary"] or "",
            "attributes": cls._decode_json_dict(row["attributes_json"]),
            "created_at": row["created_at"],
        }

    @classmethod
    def _row_to_edge_dict(cls, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "uuid": row["uuid"] or "",
            "name": row["name"] or "",
            "fact": row["fact"] or "",
            "source_node_uuid": row["source_uuid"] or "",
            "target_node_uuid": row["target_uuid"] or "",
            "attributes": cls._decode_json_dict(row["attributes_json"]),
            "provenance": {
                "case_id": row["case_id"],
                "version_id": row["case_version_id"],
                "document_id": row["document_id"],
                "filename": row["filename"],
                "document_type": row["document_type"],
                "chunk_index": row["chunk_index"],
                "page": row["page"],
                "paragraph": row["paragraph"],
            },
            "created_at": row["created_at"],
            "valid_at": row["valid_at"],
            "invalid_at": row["invalid_at"],
            "expired_at": row["expired_at"],
            "episode_ids": cls._decode_json_list(row["episode_ids_json"]),
        }

    @classmethod
    def _row_to_search_edge_dict(cls, row: sqlite3.Row) -> Dict[str, Any]:
        edge = cls._row_to_edge_dict(row)
        edge["graph_id"] = row["graph_id"]
        edge["case_id"] = row["case_id"]
        edge["case_version_id"] = row["case_version_id"]
        edge["document_id"] = row["document_id"]
        edge["filename"] = row["filename"]
        edge["document_type"] = row["document_type"]
        edge["chunk_index"] = row["chunk_index"]
        edge["page"] = row["page"]
        edge["paragraph"] = row["paragraph"]
        return edge

    @owned("graph", "graph_id")
    def export_graph_snapshot(self, graph_id: str) -> Dict[str, Any]:
        """Export a portable JSON-serializable snapshot of a SQLite graph."""
        with self._transaction() as conn:
            graph_row = conn.execute(
                """
                SELECT graph_id, name, description, ontology_json, created_at
                FROM graphs
                WHERE graph_id = ?
                """,
                (graph_id,),
            ).fetchone()
            if not graph_row:
                raise ValueError(f"Graph not found: {graph_id}")

            node_rows = conn.execute(
                """
                SELECT uuid, name, labels_json, summary, attributes_json, created_at
                FROM entities
                WHERE graph_id = ?
                ORDER BY created_at ASC, uuid ASC
                """,
                (graph_id,),
            ).fetchall()
            edge_rows = conn.execute(
                """
                SELECT *
                FROM relations
                WHERE graph_id = ?
                ORDER BY created_at ASC, uuid ASC
                """,
                (graph_id,),
            ).fetchall()
            episode_rows = conn.execute(
                """
                SELECT *
                FROM episodes
                WHERE graph_id = ?
                ORDER BY created_at ASC, uuid ASC
                """,
                (graph_id,),
            ).fetchall()

        return {
            "graph_id": graph_row["graph_id"],
            "name": graph_row["name"] or "",
            "description": graph_row["description"] or "",
            "created_at": graph_row["created_at"] or "",
            "ontology": self._decode_json_dict(graph_row["ontology_json"]),
            "nodes": [self._row_to_node_dict(row) for row in node_rows],
            "edges": [self._row_to_edge_dict(row) for row in edge_rows],
            "episodes": [self._row_to_episode_dict(row) for row in episode_rows],
        }

    def import_graph_snapshot(
        self,
        snapshot: Dict[str, Any],
        *,
        name: Optional[str] = None,
    ) -> str:
        """Import a portable graph snapshot atomically into a new SQLite graph."""
        if not isinstance(snapshot, dict):
            raise ValueError("Graph snapshot must be a JSON object")

        graph_id = str(uuid.uuid4())
        register("graph", graph_id)
        now = _utc_now()
        embedding_info = self._embedding.info

        graph_name = str(name or snapshot.get("name") or "Imported Graph").strip() or "Imported Graph"
        description = str(snapshot.get("description") or "")
        ontology = snapshot.get("ontology") if isinstance(snapshot.get("ontology"), dict) else {}
        nodes = snapshot.get("nodes") if isinstance(snapshot.get("nodes"), list) else []
        edges = snapshot.get("edges") if isinstance(snapshot.get("edges"), list) else []
        episodes = snapshot.get("episodes") if isinstance(snapshot.get("episodes"), list) else []

        episode_uuid_map: Dict[str, str] = {}
        node_uuid_map: Dict[str, str] = {}
        seen_names: Dict[str, str] = {}

        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO graphs (
                    graph_id, name, description, ontology_json,
                    embedding_provider, embedding_model, embedding_dimensions,
                    embedding_provider_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    graph_id,
                    graph_name,
                    description,
                    json.dumps(ontology, ensure_ascii=False),
                    embedding_info.provider,
                    embedding_info.model,
                    embedding_info.dimensions,
                    embedding_info.provider_id,
                    now,
                ),
            )

            for ep in episodes:
                if not isinstance(ep, dict):
                    continue
                old_ep_id = str(ep.get("uuid") or "")
                new_ep_id = str(uuid.uuid4())
                if old_ep_id:
                    episode_uuid_map[old_ep_id] = new_ep_id
                ep_origin = ep.get("origin")
                if ep_origin is None and ep.get("document_id"):
                    ep_origin = "source_document"
                conn.execute(
                    """
                    INSERT INTO episodes (
                        uuid, graph_id, data, processed, origin,
                        case_id, case_version_id, document_id, filename,
                        document_type, chunk_index, page, paragraph, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_ep_id,
                        graph_id,
                        str(ep.get("data") or ""),
                        1 if ep.get("processed", True) else 0,
                        ep_origin,
                        ep.get("case_id"),
                        ep.get("case_version_id"),
                        ep.get("document_id"),
                        ep.get("filename"),
                        ep.get("document_type"),
                        ep.get("chunk_index"),
                        ep.get("page"),
                        ep.get("paragraph"),
                        str(ep.get("created_at") or now),
                    ),
                )

            for node in nodes:
                if not isinstance(node, dict):
                    continue
                node_name = str(node.get("name") or "").strip()
                if not node_name:
                    continue
                old_uuid = str(node.get("uuid") or "")
                name_lower = node_name.lower()
                if name_lower in seen_names:
                    if old_uuid:
                        node_uuid_map[old_uuid] = seen_names[name_lower]
                    continue

                new_uuid = str(uuid.uuid4())
                seen_names[name_lower] = new_uuid
                if old_uuid:
                    node_uuid_map[old_uuid] = new_uuid

                raw_labels = node.get("labels") if isinstance(node.get("labels"), list) else []
                clean_labels = ["Entity"]
                for lbl in raw_labels:
                    if isinstance(lbl, str) and lbl != "Entity" and _ENTITY_LABEL_RE.fullmatch(lbl):
                        if lbl not in clean_labels:
                            clean_labels.append(lbl)
                summary = str(node.get("summary") or "")
                attrs = node.get("attributes") if isinstance(node.get("attributes"), dict) else {}
                created_at = str(node.get("created_at") or now)

                conn.execute(
                    """
                    INSERT INTO entities (
                        uuid, graph_id, name, name_lower, labels_json,
                        summary, attributes_json, embedding_blob, embedding_dim, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 0, ?)
                    """,
                    (
                        new_uuid,
                        graph_id,
                        node_name,
                        name_lower,
                        json.dumps(clean_labels, ensure_ascii=False),
                        summary,
                        json.dumps(attrs, ensure_ascii=False),
                        created_at,
                    ),
                )
                if self._fts5_enabled:
                    conn.execute(
                        "INSERT INTO entities_fts(uuid, graph_id, name, summary) VALUES (?, ?, ?, ?)",
                        (new_uuid, graph_id, node_name, summary),
                    )

            for edge in edges:
                if not isinstance(edge, dict):
                    continue
                src_uuid = node_uuid_map.get(str(edge.get("source_node_uuid") or ""))
                tgt_uuid = node_uuid_map.get(str(edge.get("target_node_uuid") or ""))
                if not src_uuid or not tgt_uuid:
                    continue
                rel_uuid = str(uuid.uuid4())
                rel_name = str(edge.get("name") or "RELATES_TO").strip() or "RELATES_TO"
                fact = str(edge.get("fact") or "")
                attrs = edge.get("attributes") if isinstance(edge.get("attributes"), dict) else {}
                prov = edge.get("provenance") if isinstance(edge.get("provenance"), dict) else {}
                raw_ep_ids = edge.get("episode_ids") if isinstance(edge.get("episode_ids"), list) else []
                mapped_ep_ids = [
                    episode_uuid_map.get(str(eid), str(eid))
                    for eid in raw_ep_ids
                    if eid
                ]
                created_at = str(edge.get("created_at") or now)

                conn.execute(
                    """
                    INSERT INTO relations (
                        uuid, graph_id, source_uuid, target_uuid, name, fact,
                        attributes_json, episode_ids_json,
                        fact_embedding_blob, fact_embedding_dim,
                        case_id, case_version_id, document_id, filename,
                        document_type, chunk_index, page, paragraph,
                        created_at, valid_at, invalid_at, expired_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rel_uuid,
                        graph_id,
                        src_uuid,
                        tgt_uuid,
                        rel_name,
                        fact,
                        json.dumps(attrs, ensure_ascii=False),
                        json.dumps(mapped_ep_ids, ensure_ascii=False),
                        prov.get("case_id"),
                        prov.get("version_id"),
                        prov.get("document_id"),
                        prov.get("filename"),
                        prov.get("document_type"),
                        prov.get("chunk_index"),
                        prov.get("page"),
                        prov.get("paragraph"),
                        created_at,
                        edge.get("valid_at"),
                        edge.get("invalid_at"),
                        edge.get("expired_at"),
                    ),
                )
                if self._fts5_enabled:
                    conn.execute(
                        "INSERT INTO relations_fts(uuid, graph_id, name, fact) VALUES (?, ?, ?, ?)",
                        (rel_uuid, graph_id, rel_name, fact),
                    )

        logger.info("Imported portable SQLite graph '%s' with id %s", graph_name, graph_id)
        return graph_id

    @staticmethod
    def _row_to_episode_dict(row: sqlite3.Row) -> Dict[str, Any]:
        origin = row["origin"]
        if origin is None and row["document_id"]:
            origin = "source_document"
        return {
            "uuid": row["uuid"],
            "graph_id": row["graph_id"],
            "data": row["data"],
            "processed": bool(row["processed"]),
            "origin": origin,
            "case_id": row["case_id"],
            "case_version_id": row["case_version_id"],
            "document_id": row["document_id"],
            "filename": row["filename"],
            "document_type": row["document_type"],
            "chunk_index": row["chunk_index"],
            "page": row["page"],
            "paragraph": row["paragraph"],
            "created_at": row["created_at"],
        }
