"""
Pre-Run Missing Evidence Radar.

Inspects an extracted knowledge graph (entities, relations, source provenance)
against the scenario requirement BEFORE a simulation runs and surfaces
deterministic structural blind spots — unrepresented stakeholder sides,
missing financial/competitor/timeline/regulatory evidence requested by the
scenario, isolated entities, single-source concentration, and sparse coverage.

Zero LLM calls and zero external network requests. Passing structural checks
does not certify factual truth; the radar flags coverage gaps early so users
can upload missing documents before spending simulation rounds.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Set

from .stance import (
    _OPPOSE_LEXICAL_RE,
    _OPPOSE_RELATIONS,
    _SUPPORT_LEXICAL_RE,
    _SUPPORT_RELATIONS,
)

logger = logging.getLogger("crowdlens.evidence_radar")

_FINANCIAL_REQ_RE = re.compile(
    r"\b(?:pric(?:e|es|ing)|revenue|budget|cost|costs|margin|tariff|fare|toll|tax|funding|churn|arpu|discount|rebate|salary|wage|profit)\b",
    re.IGNORECASE,
)
_FINANCIAL_EVIDENCE_RE = re.compile(
    r"(?:\$\s*\d|\d+(?:\.\d+)?\s*%|\b\d+(?:,\d{3})*(?:\.\d+)?\s*(?:million|billion|thousand|usd|eur|gbp|dollars?)\b|\b(?:price|pricing|cost|revenue|budget|margin|fare|toll|fee|discount|rebate|funding)\b)",
    re.IGNORECASE,
)
_COMPETITOR_REQ_RE = re.compile(
    r"\b(?:competit(?:or|ors|ion|ive)|rival|rivals|incumbent|incumbents|alternative|alternatives|switching|market\s+share|churn)\b",
    re.IGNORECASE,
)
_COMPETITOR_EVIDENCE_RE = re.compile(
    r"\b(?:competit(?:or|ors|ion|ive)|rival|incumbent|alternative|substitute|switch(?:ing)?|market\s+share)\b",
    re.IGNORECASE,
)
_TIMELINE_REQ_RE = re.compile(
    r"\b(?:timeline|schedule|rollout|launch|deadline|milestone|quarter|q[1-4]|month|months|year|years|phase|date|effective)\b",
    re.IGNORECASE,
)
_TIMELINE_EVIDENCE_RE = re.compile(
    r"(?:\b(?:20\d{2}|q[1-4]\s*20\d{2}|january|february|march|april|may|june|july|august|september|october|november|december)\b|\b\d+\s*(?:days?|weeks?|months?|years?|hours?)\b|\b(?:deadline|rollout|phase\s*\d|launch\s+date|schedule|timeline|effective)\b)",
    re.IGNORECASE,
)
_REGULATORY_REQ_RE = re.compile(
    r"\b(?:regulat(?:or|ors|ory|ion)|legal|law|statute|compliance|court|litigation|ordinance|council|policy|permit|antitrust|privacy|gdpr)\b",
    re.IGNORECASE,
)
_REGULATORY_EVIDENCE_RE = re.compile(
    r"\b(?:regulat(?:or|ors|ory|ion)|legal|law|statute|compliance|court|judge|plaintiff|defendant|council|government|ordinance|policy|permit|agency|authority)\b",
    re.IGNORECASE,
)


def _classify_edge_stance(edge: Dict[str, Any]) -> str:
    rel = str(edge.get("name") or edge.get("fact_type") or "").upper().strip()
    fact = str(edge.get("fact") or "")
    if rel in _SUPPORT_RELATIONS:
        return "supportive"
    if rel in _OPPOSE_RELATIONS:
        return "opposing"
    has_sup = bool(_SUPPORT_LEXICAL_RE.search(fact))
    has_opp = bool(_OPPOSE_LEXICAL_RE.search(fact))
    if has_sup and not has_opp:
        return "supportive"
    if has_opp and not has_sup:
        return "opposing"
    return "neutral"


def _add_blind_spot(
    spots: List[Dict[str, Any]],
    *,
    spot_id: str,
    severity: str,
    category: str,
    title: str,
    detail: str,
    recommendation: str,
    affected_entities: Optional[List[str]] = None,
) -> None:
    spots.append({
        "id": spot_id,
        "severity": severity,
        "category": category,
        "title": title,
        "detail": detail,
        "recommendation": recommendation,
        "affected_entities": list(affected_entities or [])[:8],
    })


def analyze_missing_evidence(
    graph_id: str,
    storage,
    *,
    simulation_requirement: str = "",
    project=None,
) -> Dict[str, Any]:
    """
    Analyze a knowledge graph for pre-run structural evidence gaps.

    Args:
        graph_id: Target graph ID (workspace ownership enforced by storage.get_graph_data).
        storage: Active GraphStorage backend (SqliteGraphStorage or Neo4jStorage).
        simulation_requirement: Optional scenario question/prompt to cross-check coverage against.
        project: Optional Project record supplying fallback requirement and source file list.
    """
    graph_data = storage.get_graph_data(graph_id) or {}
    nodes = [n for n in (graph_data.get("nodes") or []) if isinstance(n, dict)]
    edges = [e for e in (graph_data.get("edges") or []) if isinstance(e, dict)]

    requirement = (simulation_requirement or "").strip()
    if not requirement and project is not None:
        requirement = str(getattr(project, "simulation_requirement", None) or "").strip()

    node_count = len(nodes)
    edge_count = len(edges)

    degree: Dict[str, int] = {}
    node_name_by_uuid: Dict[str, str] = {}
    entity_types: Set[str] = set()
    for node in nodes:
        uid = str(node.get("uuid") or "")
        name = str(node.get("name") or "").strip()
        if uid:
            degree[uid] = 0
            node_name_by_uuid[uid] = name or uid
        for lbl in node.get("labels") or []:
            if isinstance(lbl, str) and lbl and lbl != "Entity":
                entity_types.add(lbl)

    stance_counts = {"supportive": 0, "opposing": 0, "neutral": 0}
    distinct_sources: Set[str] = set()
    corpus_parts: List[str] = []

    for node in nodes:
        name = str(node.get("name") or "").strip()
        summary = str(node.get("summary") or "").strip()
        if name:
            corpus_parts.append(name)
        if summary:
            corpus_parts.append(summary)
        for lbl in node.get("labels") or []:
            if isinstance(lbl, str) and lbl:
                corpus_parts.append(lbl)

    for edge in edges:
        src = str(edge.get("source_node_uuid") or "")
        tgt = str(edge.get("target_node_uuid") or "")
        if src in degree:
            degree[src] += 1
        if tgt in degree:
            degree[tgt] += 1

        stance = _classify_edge_stance(edge)
        stance_counts[stance] += 1

        fact = str(edge.get("fact") or "").strip()
        rel = str(edge.get("name") or edge.get("fact_type") or "").strip()
        if fact:
            corpus_parts.append(fact)
        if rel:
            corpus_parts.append(rel)

        prov = edge.get("provenance") if isinstance(edge.get("provenance"), dict) else {}
        source_label = str(prov.get("filename") or prov.get("document_id") or "").strip()
        if source_label:
            distinct_sources.add(source_label)

    if not distinct_sources and project is not None:
        for file_row in getattr(project, "files", None) or []:
            if isinstance(file_row, dict):
                fname = str(file_row.get("filename") or file_row.get("original_filename") or "").strip()
                if fname:
                    distinct_sources.add(fname)

    corpus_text = "\n".join(corpus_parts)

    isolated_names = [
        node_name_by_uuid[uid]
        for uid, deg in degree.items()
        if deg == 0 and node_name_by_uuid.get(uid)
    ]
    connected_ratio = round(((node_count - len(isolated_names)) / node_count), 3) if node_count > 0 else 0.0

    blind_spots: List[Dict[str, Any]] = []
    penalty = 0

    # 1. Sparse graph check
    if node_count < 4 or edge_count < 3:
        penalty += 30
        _add_blind_spot(
            blind_spots,
            spot_id="sparse_graph",
            severity="high",
            category="graph_coverage",
            title="Sparse knowledge graph",
            detail=(
                f"Only {node_count} entities and {edge_count} relationships were extracted. "
                "Simulations built on thin graphs fall back on generic LLM priors instead of your sources."
            ),
            recommendation="Upload fuller background briefings, stakeholder statements, or policy details before running.",
        )

    # 2. Stakeholder viewpoint balance check
    sup = stance_counts["supportive"]
    opp = stance_counts["opposing"]
    if edge_count >= 2:
        if sup >= 1 and opp == 0:
            penalty += 22
            _add_blind_spot(
                blind_spots,
                spot_id="missing_opposing_side",
                severity="high",
                category="stakeholder_balance",
                title="No opposing or critical stakeholder evidence",
                detail=(
                    f"Extracted {sup} supportive relationship(s) and 0 opposing/critical relationships. "
                    "Without counterarguments in the graph, simulated critics may be weak or ungrounded."
                ),
                recommendation="Add critic statements, customer objections, risk memos, or rival perspectives.",
            )
        elif opp >= 1 and sup == 0:
            penalty += 22
            _add_blind_spot(
                blind_spots,
                spot_id="missing_supporting_side",
                severity="high",
                category="stakeholder_balance",
                title="No supporting stakeholder evidence",
                detail=(
                    f"Extracted {opp} opposing relationship(s) and 0 supportive relationships. "
                    "Proponents lack source-backed arguments to defend the proposal."
                ),
                recommendation="Add the proposal's benefits case, sponsor statements, or favorable evidence.",
            )
        elif sup == 0 and opp == 0:
            penalty += 14
            _add_blind_spot(
                blind_spots,
                spot_id="no_explicit_stances",
                severity="medium",
                category="stakeholder_balance",
                title="No explicit stakeholder positions extracted",
                detail=(
                    "Relationships describe neutral links without clear support or opposition cues. "
                    "Participants may default to neutral commentary."
                ),
                recommendation="Include source passages stating who supports, opposes, or questions the proposal and why.",
            )

    # 3. Scenario requirement cross-checks (pricing, competitors, timeline, regulatory)
    if requirement:
        if _FINANCIAL_REQ_RE.search(requirement) and not _FINANCIAL_EVIDENCE_RE.search(corpus_text):
            penalty += 18
            _add_blind_spot(
                blind_spots,
                spot_id="missing_financial_figures",
                severity="high",
                category="requirement_gap",
                title="Missing pricing or financial evidence",
                detail=(
                    "Your scenario requirement asks about pricing, costs, fees, or budget impact, "
                    "but extracted graph facts contain no concrete figures, rates, or financial terms."
                ),
                recommendation="Upload a pricing table, cost breakdown, revenue split, or budget memo.",
            )

        if _COMPETITOR_REQ_RE.search(requirement) and not _COMPETITOR_EVIDENCE_RE.search(corpus_text):
            penalty += 12
            _add_blind_spot(
                blind_spots,
                spot_id="missing_competitor_context",
                severity="medium",
                category="requirement_gap",
                title="Missing competitor or switching alternatives",
                detail=(
                    "Your scenario mentions competitors, alternatives, or switching behavior, "
                    "but no competitor offerings or substitutes appear in the graph."
                ),
                recommendation="Add competitor pages, comparison sheets, or alternative options customers could choose.",
            )

        if _TIMELINE_REQ_RE.search(requirement) and not _TIMELINE_EVIDENCE_RE.search(corpus_text):
            penalty += 10
            _add_blind_spot(
                blind_spots,
                spot_id="missing_timeline_milestones",
                severity="medium",
                category="requirement_gap",
                title="Missing rollout timeline or milestones",
                detail=(
                    "Your scenario references launch timing or rollout phases, "
                    "but graph facts do not record concrete dates, durations, or milestones."
                ),
                recommendation="Include rollout dates, phase schedules, or implementation deadlines.",
            )

        if _REGULATORY_REQ_RE.search(requirement) and not _REGULATORY_EVIDENCE_RE.search(corpus_text):
            penalty += 12
            _add_blind_spot(
                blind_spots,
                spot_id="missing_regulatory_constraints",
                severity="medium",
                category="requirement_gap",
                title="Missing regulatory or governance constraints",
                detail=(
                    "Your scenario touches legal, policy, or compliance questions, "
                    "but no regulators, statutes, or governance bodies appear in the graph."
                ),
                recommendation="Upload relevant policy rules, legal filings, or regulatory guidance.",
            )

    # 4. Isolated entities check
    if node_count >= 3 and (len(isolated_names) >= 2 or (len(isolated_names) / node_count) > 0.25):
        penalty += 10
        _add_blind_spot(
            blind_spots,
            spot_id="isolated_entities",
            severity="medium",
            category="graph_connectivity",
            title="Disconnected stakeholders or entities",
            detail=(
                f"{len(isolated_names)} of {node_count} entities have no extracted relationships, "
                "limiting how well they ground agent interactions."
            ),
            recommendation="Add context explaining how these entities relate to the core proposal or to each other.",
            affected_entities=isolated_names,
        )

    # 5. Single-source concentration check
    source_count = len(distinct_sources)
    if edge_count >= 1 and source_count <= 1:
        penalty += 8
        _add_blind_spot(
            blind_spots,
            spot_id="single_source_concentration",
            severity="info" if source_count == 1 else "medium",
            category="source_diversity",
            title="Single-source evidence base" if source_count == 1 else "No recorded source document provenance",
            detail=(
                "All extracted graph facts originate from a single document."
                if source_count == 1
                else "Graph relationships do not record source document filenames."
            ),
            recommendation="Upload at least one additional independent document (e.g., third-party analysis or stakeholder response).",
        )

    severity_rank = {"high": 0, "medium": 1, "info": 2}
    blind_spots.sort(key=lambda item: (severity_rank.get(item["severity"], 9), item["id"]))

    score = max(0, min(100, 100 - penalty))
    high_count = sum(1 for b in blind_spots if b["severity"] == "high")
    if high_count > 0 or score < 60:
        readiness_level = "gaps_detected"
    elif blind_spots or score < 85:
        readiness_level = "moderate"
    else:
        readiness_level = "strong"

    return {
        "schema_version": "crowdlens-evidence-radar-v1",
        "graph_id": graph_id,
        "readiness_level": readiness_level,
        "score": score,
        "summary": {
            "node_count": node_count,
            "edge_count": edge_count,
            "isolated_node_count": len(isolated_names),
            "connected_node_ratio": connected_ratio,
            "entity_types_count": len(entity_types),
            "distinct_sources": source_count,
            "source_names": sorted(distinct_sources)[:10],
            "stance_balance": stance_counts,
        },
        "blind_spots": blind_spots,
        "counts": {
            "total": len(blind_spots),
            "high": high_count,
            "medium": sum(1 for b in blind_spots if b["severity"] == "medium"),
            "info": sum(1 for b in blind_spots if b["severity"] == "info"),
        },
        "honest_note": (
            "Structural radar checks graph coverage, balance, and requirement alignment before simulation. "
            "Passing checks do not certify factual truth."
        ),
    }
