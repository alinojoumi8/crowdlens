"""Reproducible offline retrieval evaluation harness (Baseline vs. Graph-Reranked + Temporal Decay).

Evaluates hybrid knowledge-graph edge retrieval against fixed multi-era,
multi-stakeholder benchmark cases measuring MRR@5, Recall@5, and NDCG@5
with zero external API calls.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .retrieval_reranker import rerank_edges


def _build_fixed_cases(reference_time: datetime) -> List[Dict[str, Any]]:
    """Construct fixed deterministic retrieval cases testing temporal freshness + graph centrality."""
    old_ts = (reference_time - timedelta(days=540)).isoformat()
    recent_ts = (reference_time - timedelta(days=5)).isoformat()
    expired_ts = (reference_time - timedelta(days=120)).isoformat()

    nodes = {
        "e_acme": {"uuid": "e_acme", "name": "Acme Cloud"},
        "e_pricing": {"uuid": "e_pricing", "name": "Enterprise Pricing Tier"},
        "e_churn": {"uuid": "e_churn", "name": "Enterprise Buyers"},
        "e_bsl": {"uuid": "e_bsl", "name": "BSL 1.1 License"},
        "e_maint": {"uuid": "e_maint", "name": "Core Maintainers"},
        "e_hyper": {"uuid": "e_hyper", "name": "Cloud Hyperscalers"},
        "e_misc": {"uuid": "e_misc", "name": "Legacy Forum Thread"},
        "e_blog": {"uuid": "e_blog", "name": "Side Blog Comment"},
    }
    degrees = {
        "e_acme": 14,
        "e_pricing": 10,
        "e_churn": 9,
        "e_bsl": 12,
        "e_maint": 11,
        "e_hyper": 8,
        "e_misc": 1,
        "e_blog": 1,
    }

    return [
        {
            "case_id": "temporal_pricing_supersession",
            "query": "Acme Cloud Enterprise Pricing Tier annual seat rate",
            "expected_uuids": ["edge_pricing_current"],
            "nodes": nodes,
            "degrees": degrees,
            "candidates": [
                {
                    "uuid": "edge_pricing_expired",
                    "source_node_uuid": "e_acme",
                    "target_node_uuid": "e_pricing",
                    "name": "PRICED_AT",
                    "fact": "Acme Cloud Enterprise Pricing Tier annual seat rate was $29/seat in 2024.",
                    "created_at": old_ts,
                    "valid_at": old_ts,
                    "expired_at": expired_ts,
                    "score": 1.00,
                },
                {
                    "uuid": "edge_pricing_current",
                    "source_node_uuid": "e_acme",
                    "target_node_uuid": "e_pricing",
                    "name": "PRICED_AT",
                    "fact": "Acme Cloud updated Enterprise Pricing Tier annual seat rate to $49/seat.",
                    "created_at": recent_ts,
                    "valid_at": recent_ts,
                    "expired_at": None,
                    "score": 0.94,
                },
                {
                    "uuid": "edge_pricing_noise",
                    "source_node_uuid": "e_misc",
                    "target_node_uuid": "e_blog",
                    "name": "MENTIONS",
                    "fact": "Legacy thread speculated about annual seat rate rumors.",
                    "created_at": old_ts,
                    "valid_at": old_ts,
                    "expired_at": None,
                    "score": 0.80,
                },
            ],
        },
        {
            "case_id": "graph_entity_pair_disambiguation",
            "query": "Core Maintainers reaction to BSL 1.1 License change date",
            "expected_uuids": ["edge_bsl_maintainers"],
            "nodes": nodes,
            "degrees": degrees,
            "candidates": [
                {
                    "uuid": "edge_bsl_noise",
                    "source_node_uuid": "e_misc",
                    "target_node_uuid": "e_blog",
                    "name": "COMMENTS_ON",
                    "fact": "Forum comment discussed license change date reactions in passing.",
                    "created_at": recent_ts,
                    "valid_at": recent_ts,
                    "expired_at": None,
                    "score": 1.00,
                },
                {
                    "uuid": "edge_bsl_maintainers",
                    "source_node_uuid": "e_maint",
                    "target_node_uuid": "e_bsl",
                    "name": "EVALUATES",
                    "fact": "Core Maintainers conditionally accepted the 4-year change date once written in the Additional Use Grant.",
                    "created_at": recent_ts,
                    "valid_at": recent_ts,
                    "expired_at": None,
                    "_score": 0.92,
                },
                {
                    "uuid": "edge_bsl_hyper_old",
                    "source_node_uuid": "e_hyper",
                    "target_node_uuid": "e_bsl",
                    "name": "FORKS",
                    "fact": "Old cloud managed fork draft from two years ago.",
                    "created_at": old_ts,
                    "valid_at": old_ts,
                    "expired_at": expired_ts,
                    "_score": 0.85,
                },
            ],
        },
        {
            "case_id": "recency_with_hub_authority",
            "query": "Enterprise Buyers procurement pause and migration threshold",
            "expected_uuids": ["edge_buyer_recent"],
            "nodes": nodes,
            "degrees": degrees,
            "candidates": [
                {
                    "uuid": "edge_buyer_old",
                    "source_node_uuid": "e_misc",
                    "target_node_uuid": "e_churn",
                    "name": "NOTES",
                    "fact": "Outdated 2024 survey on procurement pause and migration threshold.",
                    "created_at": old_ts,
                    "valid_at": old_ts,
                    "expired_at": None,
                    "score": 1.00,
                },
                {
                    "uuid": "edge_buyer_recent",
                    "source_node_uuid": "e_churn",
                    "target_node_uuid": "e_acme",
                    "name": "PAUSES_PROCUREMENT",
                    "fact": "Enterprise Buyers triggered a 90-day legal review and migration threshold check.",
                    "created_at": recent_ts,
                    "valid_at": recent_ts,
                    "expired_at": None,
                    "_score": 0.90,
                },
            ],
        },
    ]


def _metrics_at_k(ranked_uuids: List[str], expected: List[str], k: int = 5) -> Dict[str, float]:
    top = ranked_uuids[:k]
    expected_set = set(expected)
    mrr = 0.0
    dcg = 0.0
    hits = 0
    for idx, uid in enumerate(top, start=1):
        if uid in expected_set:
            if mrr == 0.0:
                mrr = 1.0 / idx
            dcg += 1.0 / math.log2(idx + 1)
            hits += 1
    ideal_hits = min(len(expected_set), k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1)) or 1.0
    recall = hits / len(expected_set) if expected_set else 1.0
    return {
        "mrr@5": round(mrr, 4),
        "recall@5": round(recall, 4),
        "ndcg@5": round(dcg / idcg, 4),
    }


def run_retrieval_benchmark(
    *,
    graph_weight: float = 0.18,
    decay_half_life_days: float = 180.0,
    expired_penalty: float = 0.55,
    reference_time: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compare baseline hybrid scores against graph-aware + temporal-decay reranking."""
    ref = reference_time or datetime(2026, 12, 11, tzinfo=timezone.utc)
    cases = _build_fixed_cases(ref)
    rows: List[Dict[str, Any]] = []

    for case in cases:
        baseline_ranked = sorted(
            case["candidates"],
            key=lambda x: x["score"] if x.get("score") is not None else x.get("_score", 0.0),
            reverse=True,
        )
        reranked = rerank_edges(
            case["query"],
            case["candidates"],
            limit=5,
            nodes_by_uuid=case["nodes"],
            entity_degrees=case["degrees"],
            reference_time=ref,
            graph_weight=graph_weight,
            decay_half_life_days=decay_half_life_days,
            expired_penalty=expired_penalty,
        )
        base_m = _metrics_at_k([c["uuid"] for c in baseline_ranked], case["expected_uuids"])
        rerank_m = _metrics_at_k([c["uuid"] for c in reranked], case["expected_uuids"])
        rows.append({
            "case_id": case["case_id"],
            "query": case["query"],
            "baseline_top1": baseline_ranked[0]["uuid"],
            "reranked_top1": reranked[0]["uuid"],
            "expected": case["expected_uuids"],
            "baseline": base_m,
            "reranked": rerank_m,
            "improved": rerank_m["mrr@5"] >= base_m["mrr@5"] and rerank_m["ndcg@5"] >= base_m["ndcg@5"],
        })

    n = len(rows) or 1
    base_avg = {
        k: round(sum(r["baseline"][k] for r in rows) / n, 4)
        for k in ("mrr@5", "recall@5", "ndcg@5")
    }
    rerank_avg = {
        k: round(sum(r["reranked"][k] for r in rows) / n, 4)
        for k in ("mrr@5", "recall@5", "ndcg@5")
    }
    deltas = {
        k: round(rerank_avg[k] - base_avg[k], 4)
        for k in ("mrr@5", "recall@5", "ndcg@5")
    }
    return {
        "config": {
            "graph_weight": graph_weight,
            "decay_half_life_days": decay_half_life_days,
            "expired_penalty": expired_penalty,
        },
        "cases": rows,
        "summary": {
            "total_cases": len(rows),
            "baseline": base_avg,
            "reranked": rerank_avg,
            "delta": deltas,
            "all_non_regressing": all(r["improved"] for r in rows),
        },
    }


def render_retrieval_eval_markdown(result: Dict[str, Any]) -> str:
    s = result["summary"]
    cfg = result["config"]
    lines = [
        "# CrowdLens Retrieval Reranking Benchmark",
        "",
        f"- **Graph Weight:** `{cfg['graph_weight']}`",
        f"- **Temporal Half-Life:** `{cfg['decay_half_life_days']} days`",
        f"- **Expired Edge Penalty:** `{cfg['expired_penalty']}`",
        "",
        "| Case | Baseline MRR@5 | Reranked MRR@5 | Baseline NDCG@5 | Reranked NDCG@5 | Top-1 Match |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in result["cases"]:
        hit = "PASS" if row["reranked_top1"] in row["expected"] else "MISS"
        lines.append(
            f"| `{row['case_id']}` | {row['baseline']['mrr@5']:.3f} | {row['reranked']['mrr@5']:.3f} "
            f"| {row['baseline']['ndcg@5']:.3f} | {row['reranked']['ndcg@5']:.3f} | {hit} |"
        )
    lines.extend([
        "",
        "## Aggregate Summary",
        "",
        f"- **MRR@5:** `{s['baseline']['mrr@5']:.3f}` -> **`{s['reranked']['mrr@5']:.3f}`** (`{s['delta']['mrr@5']:+.3f}`)",
        f"- **NDCG@5:** `{s['baseline']['ndcg@5']:.3f}` -> **`{s['reranked']['ndcg@5']:.3f}`** (`{s['delta']['ndcg@5']:+.3f}`)",
        f"- **Recall@5:** `{s['baseline']['recall@5']:.3f}` -> **`{s['reranked']['recall@5']:.3f}`** (`{s['delta']['recall@5']:+.3f}`)",
        "",
    ])
    return "\n".join(lines)
