"""Graph-aware reranking and temporal edge decay for hybrid knowledge-graph retrieval.

Deterministic, zero-LLM reranker applied on top of hybrid (vector + lexical)
candidate edges. Combines:
1. Normalized base hybrid relevance score (vector + keyword/BM25).
2. Graph-aware structural signal: query-token overlap with connected source/target
   entity names + gentle log-degree centrality boost.
3. Smooth exponential temporal decay on edge timestamps (`valid_at` / `created_at`)
   plus an explicit penalty on superseded/expired/invalidated facts (`expired_at` /
   `invalid_at`), ensuring current facts outrank stale historical claims without
   erasing foundational older records.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set

from ..config import Config

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "over",
    "what", "when", "where", "which", "about", "after", "before", "under",
    "have", "has", "had", "are", "was", "were", "will", "would", "could",
    "should", "their", "there", "they", "them", "been", "being", "than",
})


def _tokenize(text: str) -> Set[str]:
    return {
        tok.lower()
        for tok in _TOKEN_RE.findall(text or "")
        if tok.lower() not in _STOPWORDS
    }


def _parse_iso_datetime(value: Any) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        try:
            dt = datetime.strptime(raw[:10], "%Y-%m-%d")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def temporal_decay_factor(
    edge: Dict[str, Any],
    *,
    reference_time: Optional[datetime] = None,
    half_life_days: float = 180.0,
    expired_penalty: float = 0.55,
    min_floor: float = 0.35,
) -> float:
    """Compute multiplicative temporal freshness factor in [min_floor * expired_penalty, 1.0]."""
    factor = 1.0
    if edge.get("expired_at") or edge.get("invalid_at"):
        factor *= max(0.1, min(1.0, float(expired_penalty)))

    if half_life_days and half_life_days > 0:
        ts = _parse_iso_datetime(edge.get("valid_at")) or _parse_iso_datetime(edge.get("created_at"))
        if ts is not None:
            ref = reference_time or datetime.now(timezone.utc)
            if ref.tzinfo is None:
                ref = ref.replace(tzinfo=timezone.utc)
            age_days = max(0.0, (ref - ts).total_seconds() / 86400.0)
            decay = math.pow(0.5, age_days / float(half_life_days))
            factor *= max(min_floor, min(1.0, decay))

    return round(factor, 6)


def graph_structural_boost(
    query_tokens: Set[str],
    edge: Dict[str, Any],
    *,
    nodes_by_uuid: Optional[Dict[str, Dict[str, Any]]] = None,
    entity_degrees: Optional[Dict[str, int]] = None,
    max_degree: int = 1,
) -> float:
    """Compute [0.0, 1.0] graph-aware structural relevance boost for an edge."""
    nodes_map = nodes_by_uuid or {}
    degrees = entity_degrees or {}
    src_uuid = edge.get("source_node_uuid") or edge.get("source_uuid") or ""
    tgt_uuid = edge.get("target_node_uuid") or edge.get("target_uuid") or ""

    src_node = nodes_map.get(src_uuid) or {}
    tgt_node = nodes_map.get(tgt_uuid) or {}
    src_name = edge.get("source_node_name") or src_node.get("name") or ""
    tgt_name = edge.get("target_node_name") or tgt_node.get("name") or ""

    # 1. Entity-name overlap with query tokens (up to 0.70 of structural signal)
    entity_signal = 0.0
    if query_tokens:
        src_tokens = _tokenize(src_name)
        tgt_tokens = _tokenize(tgt_name)
        src_hit = bool(src_tokens and (src_tokens & query_tokens))
        tgt_hit = bool(tgt_tokens and (tgt_tokens & query_tokens))
        if src_hit and tgt_hit:
            entity_signal = 1.0
        elif src_hit or tgt_hit:
            entity_signal = 0.65

    # 2. Normalized log-degree centrality (up to 0.30 of structural signal)
    deg = max(degrees.get(src_uuid, 0), degrees.get(tgt_uuid, 0))
    denom = math.log1p(max(1, max_degree))
    centrality = (math.log1p(max(0, deg)) / denom) if denom > 0 else 0.0

    return round(min(1.0, 0.70 * entity_signal + 0.30 * centrality), 6)


def rerank_edges(
    query: str,
    edges: Iterable[Dict[str, Any]],
    *,
    limit: Optional[int] = None,
    nodes_by_uuid: Optional[Dict[str, Dict[str, Any]]] = None,
    entity_degrees: Optional[Dict[str, int]] = None,
    reference_time: Optional[datetime] = None,
    graph_weight: Optional[float] = None,
    decay_half_life_days: Optional[float] = None,
    expired_penalty: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Rerank candidate hybrid-search edges with graph structure + temporal decay."""
    candidates = [dict(e) for e in edges]
    if not candidates:
        return []

    g_weight = (
        float(Config.RETRIEVAL_GRAPH_WEIGHT)
        if graph_weight is None
        else max(0.0, min(1.0, float(graph_weight)))
    )
    half_life = (
        float(Config.RETRIEVAL_TEMPORAL_DECAY_DAYS)
        if decay_half_life_days is None
        else float(decay_half_life_days)
    )
    exp_pen = (
        float(Config.RETRIEVAL_EXPIRED_PENALTY)
        if expired_penalty is None
        else float(expired_penalty)
    )

    raw_scores = [
        float(e["score"]) if e.get("score") is not None else float(e.get("_score") or 0.0)
        for e in candidates
    ]
    max_raw = max(raw_scores) if raw_scores else 0.0
    query_tokens = _tokenize(query)
    max_deg = max(entity_degrees.values()) if entity_degrees else 1

    for idx, edge in enumerate(candidates):
        base_norm = (raw_scores[idx] / max_raw) if max_raw > 0 else 0.5
        g_boost = graph_structural_boost(
            query_tokens,
            edge,
            nodes_by_uuid=nodes_by_uuid,
            entity_degrees=entity_degrees,
            max_degree=max_deg,
        )
        t_factor = temporal_decay_factor(
            edge,
            reference_time=reference_time,
            half_life_days=half_life,
            expired_penalty=exp_pen,
        )
        combined = ((1.0 - g_weight) * base_norm + g_weight * g_boost) * t_factor
        final_score = round(combined, 6)
        edge["score"] = final_score
        if "_score" in edge:
            edge["_score"] = final_score
        edge["_rerank_details"] = {
            "base_score": round(base_norm, 6),
            "graph_boost": g_boost,
            "temporal_factor": t_factor,
            "final_score": final_score,
        }

    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates[:limit] if limit is not None else candidates
