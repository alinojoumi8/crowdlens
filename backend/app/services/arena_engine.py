"""
Domain-Native Arenas Engine (Phase 3 — Decision Flight Simulator).

Moves beyond passive social-feed roleplay by providing structured, deterministic,
zero-local-model-compatible decision arenas grounded directly in CrowdLens's
knowledge graph provenance and double-entry `EconomyStore` ledger:

1. Red-Team War Room (`red_team_war_room`):
   Structured adversarial debate between grounded personas (Blue Team advocates,
   Red Team challengers, and Cross-Examiner arbiters). Every turn — plus any
   user-injected live challenge — passes through a deterministic source-citation
   guard (`audit_statement_against_graph`) that live-flags arguments lacking
   graph/source provenance as `[UNSUPPORTED BY SOURCES]`.

2. Pricing & Market Adoption Lab (`pricing_adoption_lab`):
   Connects `backend/app/services/economy.py` (`EconomyStore`) double-entry
   wallets, budgets, switching costs, and competitor pricing to grounded
   stakeholder actions (`keep`, `upgrade`, `downgrade`, `churn`, `switch`) across
   billing periods, enforcing `EconomyStore.assert_invariants()` and producing
   reproducible retention/adoption/revenue curves alongside qualitative objections.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set, Tuple
import uuid

from .economy import EconomyStore, normalize_economy_settings
from .evidence_radar import _classify_edge_stance, analyze_missing_evidence
from .quota_io import open, write_text
from .simulation_manager import SimulationManager
from .stance import infer_stance

logger = logging.getLogger("crowdlens.arena_engine")

SCHEMA_VERSION = "crowdlens-arena-run-v1"
SUPPORTED_ARENA_TYPES = ("red_team_war_room", "pricing_adoption_lab", "negotiation_arena")
UNSUPPORTED_FLAG = "[UNSUPPORTED BY SOURCES]"

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_WORD_RE = re.compile(r"[a-z0-9]+")
_NUMERIC_CLAIM_RE = re.compile(
    r"(?:\$\s*\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[kmb])?"
    r"|\b\d+(?:\.\d+)?\s*%"
    r"|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b"
    r"|\b\d+(?:\.\d+)?\s*(?:million|billion|thousand|usd|eur|gbp|dollars?|cents?|hours?|days?|weeks?|months?|years?)\b"
    r"|\b\d{3,}\b)",
    re.IGNORECASE,
)
_STOPWORDS: Set[str] = {
    "about", "after", "again", "against", "their", "there", "these", "those",
    "would", "could", "should", "which", "where", "while", "being", "under",
    "still", "other", "really", "very", "just", "with", "from", "this", "that",
    "they", "them", "have", "will", "into", "over", "more", "most", "some",
    "such", "only", "also", "because", "without", "through", "between", "claim",
    "proposal", "plan", "policy", "shows", "show", "states", "state", "argues",
    "argue", "based", "source", "sources", "evidence", "round", "team",
}

_MAX_MOTION_CHARS = 1000
_MAX_CHALLENGES = 5
_MAX_CHALLENGE_CHARS = 600
_MAX_WAR_ROOM_ROUNDS = 6
_MAX_PRICING_ROUNDS = 12
_MAX_NEGOTIATION_ROUNDS = 12


class ArenaError(ValueError):
    """Raised when a domain arena request is invalid."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_safe_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID_RE.fullmatch(value.strip()):
        raise ArenaError(f"Invalid {label}")
    return value.strip()


def _tokens(text: str) -> Set[str]:
    return {
        tok
        for tok in _WORD_RE.findall(str(text or "").lower())
        if len(tok) >= 3 and tok not in _STOPWORDS
    }


def _normalize_numeric_token(raw: str) -> str:
    cleaned = re.sub(r"[\s,]+", "", str(raw or "").lower())
    return cleaned


def _extract_numeric_tokens(text: str) -> List[str]:
    found = []
    seen: Set[str] = set()
    for match in _NUMERIC_CLAIM_RE.finditer(str(text or "")):
        raw = match.group(0).strip()
        norm = _normalize_numeric_token(raw)
        if norm and norm not in seen:
            seen.add(norm)
            found.append(raw)
    return found


def _deterministic_unit(seed_text: str) -> float:
    """Stable float in [0.0, 1.0] derived from SHA-256 (zero randomness)."""
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / float(0xFFFFFFFF)


def _format_currency(cents: int, currency: str = "USD") -> str:
    sign = "-" if cents < 0 else ""
    amt = abs(int(cents)) / 100.0
    if currency == "USD":
        return f"{sign}${amt:,.2f}"
    return f"{sign}{amt:,.2f} {currency}"


def _build_graph_index(graph_data: Dict[str, Any]) -> Dict[str, Any]:
    nodes = [n for n in (graph_data.get("nodes") or []) if isinstance(n, dict)]
    edges = [e for e in (graph_data.get("edges") or []) if isinstance(e, dict)]

    node_by_uuid: Dict[str, Dict[str, Any]] = {}
    node_names: List[Tuple[str, str, Set[str]]] = []
    corpus_numbers: Set[str] = set()

    for node in nodes:
        uid = str(node.get("uuid") or "")
        name = str(node.get("name") or "").strip()
        summary = str(node.get("summary") or "").strip()
        if uid:
            node_by_uuid[uid] = node
        if name:
            node_names.append((uid, name, _tokens(name)))
        for raw_num in _extract_numeric_tokens(f"{name} {summary}"):
            corpus_numbers.add(_normalize_numeric_token(raw_num))

    fact_records: List[Dict[str, Any]] = []
    facts_by_node: Dict[str, List[Dict[str, Any]]] = {}
    for idx, edge in enumerate(edges):
        src_uid = str(edge.get("source_node_uuid") or "")
        tgt_uid = str(edge.get("target_node_uuid") or "")
        src_name = str(node_by_uuid.get(src_uid, {}).get("name") or edge.get("source_node_name") or "").strip()
        tgt_name = str(node_by_uuid.get(tgt_uid, {}).get("name") or edge.get("target_node_name") or "").strip()
        rel = str(edge.get("name") or edge.get("fact_type") or "RELATES_TO").strip()
        fact = str(edge.get("fact") or "").strip()
        if not fact and src_name and tgt_name:
            fact = f"{src_name} {rel.lower().replace('_', ' ')} {tgt_name}"
        episodes = [str(ep) for ep in (edge.get("episodes") or []) if ep]
        combined = f"{src_name} {rel} {tgt_name} {fact}"
        rec = {
            "edge_uuid": str(edge.get("uuid") or f"edge_{idx}"),
            "source_uuid": src_uid,
            "target_uuid": tgt_uid,
            "source_name": src_name,
            "target_name": tgt_name,
            "relation": rel,
            "fact": fact,
            "episodes": episodes,
            "stance": _classify_edge_stance(edge),
            "tokens": _tokens(combined),
            "numbers": {_normalize_numeric_token(n) for n in _extract_numeric_tokens(combined)},
        }
        corpus_numbers.update(rec["numbers"])
        fact_records.append(rec)
        if src_uid:
            facts_by_node.setdefault(src_uid, []).append(rec)
        if tgt_uid and tgt_uid != src_uid:
            facts_by_node.setdefault(tgt_uid, []).append(rec)

    return {
        "nodes": nodes,
        "edges": edges,
        "node_by_uuid": node_by_uuid,
        "node_names": node_names,
        "fact_records": fact_records,
        "facts_by_node": facts_by_node,
        "corpus_numbers": corpus_numbers,
    }


def audit_statement_against_graph(
    statement: str,
    graph_data: Dict[str, Any],
    *,
    graph_index: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Deterministic live source-citation guard.

    Inspects a statement against graph facts, entity summaries, and numeric values
    extracted from the project's source documents. Statements lacking graph support
    or introducing unverified quantitative figures are flagged with
    `[UNSUPPORTED BY SOURCES]`.
    """
    text = str(statement or "").strip()
    if not text:
        raise ArenaError("statement is required")
    if len(text) > _MAX_CHALLENGE_CHARS * 2:
        raise ArenaError("statement is too long")

    index = graph_index or _build_graph_index(graph_data or {})
    stmt_tokens = _tokens(text)
    stmt_lower = text.lower()
    stmt_numbers = _extract_numeric_tokens(text)
    stmt_num_norms = [_normalize_numeric_token(n) for n in stmt_numbers]

    # Match entity mentions directly by name
    matched_entities: List[str] = []
    for _uid, name, _ntoks in index["node_names"]:
        if len(name) >= 3 and name.lower() in stmt_lower:
            matched_entities.append(name)

    scored_facts: List[Tuple[float, Dict[str, Any]]] = []
    for rec in index["fact_records"]:
        overlap = stmt_tokens & rec["tokens"]
        if not overlap:
            continue
        score = len(overlap) / max(1, min(len(stmt_tokens), len(rec["tokens"])))
        entity_bonus = 0.0
        if rec["source_name"] and rec["source_name"].lower() in stmt_lower:
            entity_bonus += 0.25
        if rec["target_name"] and rec["target_name"].lower() in stmt_lower:
            entity_bonus += 0.25
        num_overlap = sum(1 for n in stmt_num_norms if n in rec["numbers"])
        if num_overlap:
            entity_bonus += 0.3 * num_overlap
        total_score = round(min(1.0, score + entity_bonus), 3)
        if len(overlap) >= 2 or (len(overlap) == 1 and entity_bonus >= 0.25):
            scored_facts.append((total_score, rec))

    scored_facts.sort(key=lambda item: (-item[0], item[1]["edge_uuid"]))
    top_matches = scored_facts[:3]

    matched_numbers: Set[str] = set()
    for _sc, rec in top_matches:
        matched_numbers.update(rec["numbers"])
    # Also accept numbers present in the broader graph corpus when entity+topic match
    unverified_numbers = [
        raw
        for raw, norm in zip(stmt_numbers, stmt_num_norms)
        if norm not in matched_numbers and norm not in index["corpus_numbers"]
    ]

    citations = [
        {
            "edge_uuid": rec["edge_uuid"],
            "relation": rec["relation"],
            "fact": rec["fact"],
            "source_name": rec["source_name"],
            "target_name": rec["target_name"],
            "episodes": rec["episodes"][:3],
            "overlap_score": score,
        }
        for score, rec in top_matches
    ]

    best_score = top_matches[0][0] if top_matches else 0.0
    if not top_matches and not matched_entities:
        status = "unsupported"
        reason = "No matching entities or source-extracted graph facts support this statement."
    elif unverified_numbers:
        if top_matches and best_score >= 0.45:
            status = "unsupported"
            reason = (
                f"Introduces quantitative figure(s) not present in source graph: "
                f"{', '.join(unverified_numbers)}."
            )
        else:
            status = "unsupported"
            reason = (
                f"Unverified figure(s) ({', '.join(unverified_numbers)}) and insufficient "
                "source fact overlap."
            )
    elif top_matches and best_score >= 0.4:
        status = "supported"
        reason = f"Backed by {len(citations)} source-extracted graph fact(s)."
    elif top_matches or matched_entities:
        status = "partial"
        reason = "Mentions known entities or topics from the graph, but lacks direct verbatim fact support."
    else:
        status = "unsupported"
        reason = "No supporting graph provenance found."

    flagged = status == "unsupported"
    if flagged and UNSUPPORTED_FLAG not in text:
        display_text = f"{text} {UNSUPPORTED_FLAG}"
    else:
        display_text = text

    return {
        "statement": text,
        "display_text": display_text,
        "citation_status": status,
        "flagged_unsupported": flagged,
        "flag_tag": UNSUPPORTED_FLAG if flagged else "",
        "matched_entities": matched_entities[:6],
        "unverified_numbers": unverified_numbers,
        "evidence_citations": citations,
        "reason": reason,
    }


def _load_profile_map(sim_dir: str) -> Dict[str, Dict[str, Any]]:
    by_key: Dict[str, Dict[str, Any]] = {}
    for filename in ("reddit_profiles.json", "twitter_profiles.json"):
        path = os.path.join(sim_dir, filename)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                rows = json.load(handle)
        except Exception:
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            for key_field in ("entity_uuid", "source_entity_uuid", "uuid", "name", "user_name"):
                val = str(row.get(key_field) or "").strip()
                if val and val not in by_key:
                    by_key[val] = row
    return by_key


def _load_arena_participants(
    simulation_id: str,
    sim_dir: str,
    config: Optional[Dict[str, Any]],
    graph_index: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Load grounded stakeholder personas from simulation_config or graph fallback."""
    profile_map = _load_profile_map(sim_dir)
    participants: List[Dict[str, Any]] = []
    seen_uuids: Set[str] = set()

    agent_configs = (config or {}).get("agent_configs") if isinstance(config, dict) else None
    if isinstance(agent_configs, list) and agent_configs:
        for idx, cfg in enumerate(agent_configs):
            if not isinstance(cfg, dict):
                continue
            uid = str(cfg.get("entity_uuid") or cfg.get("uuid") or f"agent_{idx}")
            name = str(cfg.get("entity_name") or cfg.get("name") or f"Stakeholder {idx + 1}").strip()
            entity_type = str(cfg.get("entity_type") or "Stakeholder").strip()
            stance = str(cfg.get("stance") or "neutral").strip().lower()
            if stance not in {"supportive", "opposing", "mixed", "neutral", "observer"}:
                stance = "neutral"
            prof = profile_map.get(uid) or profile_map.get(name) or {}
            facts = list(graph_index["facts_by_node"].get(uid, []))
            node_uid = uid
            if not facts:
                # Try matching node by name
                for n_uid, n_name, _ in graph_index["node_names"]:
                    if n_name.lower() == name.lower():
                        node_uid = n_uid
                        facts = list(graph_index["facts_by_node"].get(n_uid, []))
                        break
            if stance == "neutral" and facts:
                inferred = infer_stance(
                    SimpleNamespace(
                        related_edges=[
                            {
                                "edge_name": f["relation"],
                                "fact": f["fact"],
                                "direction": "outgoing" if f["source_uuid"] == node_uid else "incoming",
                            }
                            for f in facts
                        ]
                    )
                )
                if inferred.get("stance") in {"supportive", "opposing", "mixed"}:
                    stance = inferred["stance"]
            participants.append({
                "agent_id": int(cfg.get("agent_id", idx)),
                "entity_uuid": uid,
                "entity_name": name,
                "entity_type": entity_type,
                "stance": stance,
                "stance_rationale": str(cfg.get("stance_rationale") or "").strip(),
                "sentiment_bias": float(cfg.get("sentiment_bias", 0.0) or 0.0),
                "influence_weight": float(cfg.get("influence_weight", 1.0) or 1.0),
                "bio": str(prof.get("bio") or prof.get("persona") or "").strip()[:240],
                "facts": facts,
            })
            seen_uuids.add(uid)

    # Fallback directly to graph nodes if simulation_config isn't populated yet
    if not participants:
        for idx, node in enumerate(graph_index["nodes"][:20]):
            uid = str(node.get("uuid") or f"node_{idx}")
            if uid in seen_uuids:
                continue
            name = str(node.get("name") or f"Entity {idx + 1}").strip()
            labels = [lbl for lbl in (node.get("labels") or []) if isinstance(lbl, str) and lbl != "Entity"]
            entity_type = labels[0] if labels else "Stakeholder"
            facts = list(graph_index["facts_by_node"].get(uid, []))
            inferred = infer_stance(
                SimpleNamespace(
                    related_edges=[
                        {
                            "edge_name": f["relation"],
                            "fact": f["fact"],
                            "direction": "outgoing" if f["source_uuid"] == uid else "incoming",
                        }
                        for f in facts
                    ]
                )
            )
            stance = str(inferred.get("stance") or "neutral").lower()
            bias = 0.55 if stance == "supportive" else (-0.55 if stance == "opposing" else 0.0)
            participants.append({
                "agent_id": idx,
                "entity_uuid": uid,
                "entity_name": name,
                "entity_type": entity_type,
                "stance": stance,
                "stance_rationale": str(inferred.get("rationale") or "").strip(),
                "sentiment_bias": bias,
                "influence_weight": round(1.0 + min(1.0, len(facts) * 0.15), 2),
                "bio": str(node.get("summary") or "").strip()[:240],
                "facts": facts,
            })
            seen_uuids.add(uid)

    if not participants:
        raise ArenaError(
            f"Simulation {simulation_id} has no grounded personas or graph entities to run an arena."
        )
    return participants


def _pick_best_fact(participant: Dict[str, Any], preferred_stance: Optional[str] = None) -> Optional[Dict[str, Any]]:
    facts = participant.get("facts") or []
    if not facts:
        return None
    if preferred_stance:
        for f in facts:
            if f.get("stance") == preferred_stance and f.get("fact"):
                return f
    for f in facts:
        if f.get("fact"):
            return f
    return facts[0]


def _run_red_team_war_room(
    *,
    simulation_id: str,
    graph_id: str,
    motion: str,
    rounds: int,
    challenges: List[str],
    participants: List[Dict[str, Any]],
    graph_data: Dict[str, Any],
    graph_index: Dict[str, Any],
    storage,
) -> Dict[str, Any]:
    blue_team = [p for p in participants if p["stance"] == "supportive"]
    red_team = [p for p in participants if p["stance"] == "opposing"]
    arbiters = [p for p in participants if p["stance"] not in {"supportive", "opposing"}]

    balance_warnings: List[str] = []
    if not blue_team and arbiters:
        promoted = arbiters.pop(0)
        blue_team.append({**promoted, "assigned_role": "blue_devil_advocate"})
        balance_warnings.append(
            f"No graph-grounded supportive stakeholder found; assigned {promoted['entity_name']} as provisional Blue Team presenter."
        )
    if not red_team and arbiters:
        promoted = arbiters.pop(0)
        red_team.append({**promoted, "assigned_role": "red_devil_advocate"})
        balance_warnings.append(
            f"No graph-grounded opposing stakeholder found; assigned {promoted['entity_name']} as provisional Red Team challenger."
        )
    if not red_team and len(blue_team) > 1:
        promoted = blue_team.pop()
        red_team.append({**promoted, "assigned_role": "red_devil_advocate"})
        balance_warnings.append(
            f"Source graph only contains supportive stakeholders; reassigned {promoted['entity_name']} to stress-test as Red Team."
        )
    if not blue_team and len(red_team) > 1:
        promoted = red_team.pop()
        blue_team.append({**promoted, "assigned_role": "blue_devil_advocate"})
        balance_warnings.append(
            f"Source graph only contains opposing stakeholders; reassigned {promoted['entity_name']} to present the baseline motion."
        )

    # Pull pre-run blind spots so Red Team can probe real missing evidence gaps
    radar = analyze_missing_evidence(graph_id, storage, simulation_requirement=motion)
    blind_spots = radar.get("blind_spots") or []

    turns: List[Dict[str, Any]] = []
    turn_seq = 0

    def append_turn(
        *,
        round_num: int,
        phase: str,
        team: str,
        speaker: Dict[str, Any],
        statement: str,
        target_speaker: Optional[str] = None,
        origin: str = "arena_grounded",
    ) -> Dict[str, Any]:
        nonlocal turn_seq
        turn_seq += 1
        audit = audit_statement_against_graph(statement, graph_data, graph_index=graph_index)
        turn = {
            "turn_id": f"turn_{turn_seq:02d}",
            "round": round_num,
            "phase": phase,
            "team": team,
            "speaker_name": speaker["entity_name"],
            "speaker_uuid": speaker["entity_uuid"],
            "speaker_type": speaker["entity_type"],
            "speaker_stance": speaker["stance"],
            "target_speaker": target_speaker,
            "origin": origin,
            "statement": audit["statement"],
            "display_text": audit["display_text"],
            "citation_status": audit["citation_status"],
            "flagged_unsupported": audit["flagged_unsupported"],
            "flag_tag": audit["flag_tag"],
            "guard_reason": audit["reason"],
            "unverified_numbers": audit["unverified_numbers"],
            "evidence_citations": audit["evidence_citations"],
        }
        turns.append(turn)
        return turn

    # Round 1: Grounded opening briefs + live user-injected red-team challenges
    r1_blue_turns: List[Dict[str, Any]] = []
    r1_red_turns: List[Dict[str, Any]] = []

    for actor in blue_team[:3]:
        fact = _pick_best_fact(actor, "supportive")
        if fact:
            stmt = f"{actor['entity_name']} supports advancing the motion: {fact['fact']}"
        else:
            stmt = (
                f"{actor['entity_name']} argues the proposal will succeed without major disruption "
                f"under the current scenario ({motion[:140]})."
            )
        r1_blue_turns.append(
            append_turn(round_num=1, phase="opening_brief", team="blue", speaker=actor, statement=stmt)
        )

    for actor in red_team[:3]:
        fact = _pick_best_fact(actor, "opposing")
        if fact:
            stmt = f"{actor['entity_name']} challenges the motion: {fact['fact']}"
        else:
            stmt = (
                f"{actor['entity_name']} warns the proposal introduces unmitigated stakeholder backlash "
                f"and operational risk."
            )
        r1_red_turns.append(
            append_turn(round_num=1, phase="opening_objection", team="red", speaker=actor, statement=stmt)
        )

    # Inject any custom user red-team challenges into Round 1 and run the live citation guard
    challenge_speaker = (
        red_team[0]
        if red_team
        else {
            "entity_name": "Red-Team Challenger",
            "entity_uuid": "red_team_operator",
            "entity_type": "Challenger",
            "stance": "opposing",
        }
    )
    for challenge in challenges:
        r1_red_turns.append(
            append_turn(
                round_num=1,
                phase="user_challenge",
                team="red",
                speaker=challenge_speaker,
                statement=challenge,
                target_speaker=r1_blue_turns[0]["speaker_name"] if r1_blue_turns else None,
                origin="user_challenge",
            )
        )

    # Round 2..N: Structured cross-examination & stress-test probes
    for round_num in range(2, rounds + 1):
        is_final = round_num == rounds
        if not is_final or rounds == 2:
            # Red Team cross-examines Blue Team's primary point and probes missing evidence gaps
            for idx, challenger in enumerate(red_team[:2]):
                target = blue_team[idx % len(blue_team)] if blue_team else None
                alt_facts = [f for f in challenger.get("facts") or [] if f.get("fact")]
                fact = alt_facts[min(round_num - 1, len(alt_facts) - 1)] if alt_facts else None
                if fact and round_num == 2:
                    stmt = (
                        f"Cross-examining {target['entity_name'] if target else 'the proposal'}: "
                        f"source record already shows {fact['fact']}"
                    )
                elif blind_spots:
                    spot = blind_spots[(round_num + idx - 2) % len(blind_spots)]
                    stmt = (
                        f"Unverified stress-test probe on {spot['title'].lower()}: "
                        f"assuming a 35% cost overrun if this blind spot remains undocumented."
                    )
                else:
                    stmt = (
                        f"Cross-examining {target['entity_name'] if target else 'the motion'}: "
                        f"assuming an undocumented 25% attrition shock under adverse execution."
                    )
                append_turn(
                    round_num=round_num,
                    phase="cross_examination",
                    team="red",
                    speaker=challenger,
                    statement=stmt,
                    target_speaker=target["entity_name"] if target else None,
                )

            # Blue Team rebuttal citing grounded facts
            for idx, advocate in enumerate(blue_team[:2]):
                target = red_team[idx % len(red_team)] if red_team else None
                alt_facts = [f for f in advocate.get("facts") or [] if f.get("fact")]
                fact = alt_facts[min(round_num - 1, len(alt_facts) - 1)] if alt_facts else None
                if fact:
                    stmt = (
                        f"Rebuttal to {target['entity_name'] if target else 'Red Team'}: "
                        f"the documented record establishes {fact['fact']}"
                    )
                else:
                    stmt = (
                        f"Rebuttal to {target['entity_name'] if target else 'Red Team'}: "
                        f"projected mitigation gains offset stakeholder pushback by 20%."
                    )
                append_turn(
                    round_num=round_num,
                    phase="rebuttal",
                    team="blue",
                    speaker=advocate,
                    statement=stmt,
                    target_speaker=target["entity_name"] if target else None,
                )

        if is_final and rounds >= 3:
            arbiter = (
                arbiters[0]
                if arbiters
                else {
                    "entity_name": "War Room Arbiter",
                    "entity_uuid": "war_room_arbiter",
                    "entity_type": "Arbiter",
                    "stance": "neutral",
                    "facts": [],
                }
            )
            grounded_red = [t for t in turns if t["team"] == "red" and t["citation_status"] == "supported"]
            flagged_turns = [t for t in turns if t["flagged_unsupported"]]
            if grounded_red:
                top_red_fact = grounded_red[0]["evidence_citations"][0]["fact"] if grounded_red[0]["evidence_citations"] else grounded_red[0]["statement"]
                verdict_stmt = (
                    f"Arbiter synthesis: strongest source-backed objection remains {top_red_fact}"
                )
            else:
                verdict_stmt = (
                    f"Arbiter synthesis: {len(flagged_turns)} adversarial claim(s) lacked source provenance "
                    f"and require additional evidence before approving the motion."
                )
            append_turn(
                round_num=round_num,
                phase="arbiter_synthesis",
                team="arbiter",
                speaker=arbiter,
                statement=verdict_stmt,
            )

    supported_count = sum(1 for t in turns if t["citation_status"] == "supported")
    partial_count = sum(1 for t in turns if t["citation_status"] == "partial")
    unsupported_count = sum(1 for t in turns if t["flagged_unsupported"])
    grounding_rate = round((supported_count / max(1, len(turns))) * 100.0, 1)

    surviving_objections = [
        {
            "speaker": t["speaker_name"],
            "statement": t["statement"],
            "citation_status": t["citation_status"],
            "citations": t["evidence_citations"],
        }
        for t in turns
        if t["team"] == "red" and t["citation_status"] == "supported"
    ][:6]

    unsupported_flags = [
        {
            "turn_id": t["turn_id"],
            "round": t["round"],
            "team": t["team"],
            "speaker": t["speaker_name"],
            "statement": t["statement"],
            "reason": t["guard_reason"],
            "unverified_numbers": t["unverified_numbers"],
        }
        for t in turns
        if t["flagged_unsupported"]
    ]

    return {
        "motion": motion,
        "rounds": rounds,
        "teams": {
            "blue": [
                {"entity_uuid": p["entity_uuid"], "name": p["entity_name"], "entity_type": p["entity_type"], "stance": p["stance"]}
                for p in blue_team
            ],
            "red": [
                {"entity_uuid": p["entity_uuid"], "name": p["entity_name"], "entity_type": p["entity_type"], "stance": p["stance"]}
                for p in red_team
            ],
            "arbiter": [
                {"entity_uuid": p["entity_uuid"], "name": p["entity_name"], "entity_type": p["entity_type"], "stance": p["stance"]}
                for p in arbiters
            ],
        },
        "team_balance_warnings": balance_warnings,
        "summary": {
            "total_turns": len(turns),
            "supported_turns": supported_count,
            "partial_turns": partial_count,
            "unsupported_turns": unsupported_count,
            "grounding_rate_pct": grounding_rate,
            "blue_team_count": len(blue_team),
            "red_team_count": len(red_team),
            "arbiter_count": len(arbiters),
            "blind_spots_probed": len(blind_spots),
        },
        "turns": turns,
        "surviving_objections": surviving_objections,
        "unsupported_flags": unsupported_flags,
        "honest_note": (
            "Deterministic War Room audit grounded in extracted graph facts. "
            "Arguments lacking verbatim graph provenance or introducing unverified figures "
            "are live-flagged [UNSUPPORTED BY SOURCES]; passing the guard verifies source "
            "coverage, not real-world truth."
        ),
    }


def _parse_positive_int(raw: Any, field: str, *, default: int, minimum: int, maximum: int) -> int:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ArenaError(f"{field} must be an integer")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ArenaError(f"{field} must be an integer") from exc
    if val < minimum or val > maximum:
        raise ArenaError(f"{field} must be between {minimum} and {maximum}")
    return val


def _run_pricing_adoption_lab(
    *,
    run_dir: str,
    participants: List[Dict[str, Any]],
    params: Dict[str, Any],
) -> Dict[str, Any]:
    base_price_cents = _parse_positive_int(
        params.get("base_price_cents"), "base_price_cents", default=10_000, minimum=100, maximum=100_000_000
    )
    proposed_price_cents = _parse_positive_int(
        params.get("proposed_price_cents"), "proposed_price_cents", default=12_000, minimum=0, maximum=100_000_000
    )
    switching_cost_cents = _parse_positive_int(
        params.get("switching_cost_cents"), "switching_cost_cents", default=3_000, minimum=0, maximum=100_000_000
    )
    competitor_price_cents = _parse_positive_int(
        params.get("competitor_price_cents"),
        "competitor_price_cents",
        default=base_price_cents,
        minimum=0,
        maximum=100_000_000,
    )
    initial_budget_cents = _parse_positive_int(
        params.get("initial_budget_cents"), "initial_budget_cents", default=100_000, minimum=100, maximum=1_000_000_000
    )
    rounds = _parse_positive_int(
        params.get("rounds"), "rounds", default=6, minimum=1, maximum=_MAX_PRICING_ROUNDS
    )
    currency = str(params.get("currency") or "USD").strip().upper()
    if not 3 <= len(currency) <= 8 or not currency.isalnum():
        raise ArenaError("currency must be a 3-8 character alphanumeric code")

    upgrade_price_cents = int(round(proposed_price_cents * 1.35))
    downgrade_price_cents = int(round(proposed_price_cents * 0.65))

    # Initialize a real double-entry EconomyStore for this Pricing Lab run
    os.makedirs(run_dir, exist_ok=True)
    economy_db_path = os.path.join(run_dir, "economy.db")
    store = EconomyStore(economy_db_path)
    econ_settings = normalize_economy_settings(
        {
            "enabled": True,
            "initial_balance_cents": initial_budget_cents,
            "currency": currency,
            "max_decisions_per_tick": max(50, len(participants) + 5),
        },
        minutes_per_round=60,
    )
    store.configure(econ_settings)

    # Assign unique oasis_agent_ids for stakeholders + Vendor + Competitor
    used_ids: Set[int] = set()
    reg_profiles: List[Dict[str, Any]] = []
    stakeholder_meta: List[Dict[str, Any]] = []
    for idx, p in enumerate(participants):
        aid = p["agent_id"]
        while aid in used_ids:
            aid += 1000 + idx
        used_ids.add(aid)
        uid = p["entity_uuid"]
        reg_profiles.append({
            "agent_id": aid,
            "entity_uuid": uid,
            "entity_name": p["entity_name"],
            "entity_type": p["entity_type"],
            "stance": p["stance"],
        })
        stakeholder_meta.append({**p, "_oasis_id": aid})

    vendor_oasis_id = max(used_ids, default=0) + 10_001
    competitor_oasis_id = vendor_oasis_id + 1
    reg_profiles.append({
        "agent_id": vendor_oasis_id,
        "entity_uuid": "arena:vendor_plan",
        "entity_name": "Vendor / Proposed Plan",
        "entity_type": "Provider",
        "stance": "supportive",
    })
    reg_profiles.append({
        "agent_id": competitor_oasis_id,
        "entity_uuid": "arena:competitor_alt",
        "entity_name": "Competitor Alternative",
        "entity_type": "Competitor",
        "stance": "neutral",
    })

    registered = store.register_agents(
        reg_profiles,
        initial_balance_cents=initial_budget_cents,
        currency=currency,
    )
    econ_id_by_uuid = {row["source_entity_uuid"]: row["economic_agent_id"] for row in registered}
    vendor_econ_id = econ_id_by_uuid["arena:vendor_plan"]
    competitor_econ_id = econ_id_by_uuid["arena:competitor_alt"]

    # Deterministic willingness-to-pay calibration grounded in persona stance + entity spread
    stance_wtp_mult = {
        "supportive": 1.38,
        "neutral": 1.08,
        "observer": 1.02,
        "mixed": 0.96,
        "opposing": 0.74,
    }
    state_by_uuid: Dict[str, Dict[str, Any]] = {}
    for p in stakeholder_meta:
        uid = p["entity_uuid"]
        unit = _deterministic_unit(f"{uid}:{p['entity_name']}")
        base_mult = stance_wtp_mult.get(p["stance"], 1.0)
        # +/- 15% deterministic individual budget sensitivity
        spread = (unit - 0.5) * 0.30
        bias_adj = max(-0.18, min(0.18, float(p.get("sentiment_bias", 0.0)) * 0.2))
        wtp_cents = max(100, int(round(base_price_cents * (base_mult + spread + bias_adj))))
        state_by_uuid[uid] = {
            "participant": p,
            "economic_agent_id": econ_id_by_uuid[uid],
            "wtp_cents": wtp_cents,
            "status": "active",  # active | switched | churned
            "last_action": "keep",
            "total_paid_vendor_cents": 0,
            "total_paid_competitor_cents": 0,
            "action_history": [],
            "reason": "",
        }

    timeline: List[Dict[str, Any]] = []
    cumulative_revenue_cents = 0
    prior_defection_rate = 0.0
    total_stakeholders = len(stakeholder_meta)

    for tick in range(1, rounds + 1):
        store.claim_tick(tick, tick)
        balances = {row["economic_agent_id"]: int(row["balance_cents"]) for row in store.list_agents(limit=1000)}
        round_counts = {"keep": 0, "upgrade": 0, "downgrade": 0, "churn": 0, "switch": 0}
        round_revenue_cents = 0

        for p in stakeholder_meta:
            uid = p["entity_uuid"]
            st = state_by_uuid[uid]
            econ_id = st["economic_agent_id"]
            wallet = balances.get(econ_id, 0)

            # Contagion erodes perceived willingness-to-pay slightly as peers defect
            contagion_factor = max(0.75, 1.0 - prior_defection_rate * 0.22)
            effective_wtp = int(round(st["wtp_cents"] * contagion_factor))
            # Amortized switching hurdle over remaining rounds
            remaining_periods = max(1, rounds - tick + 1)
            amortized_switch = competitor_price_cents + int(round(switching_cost_cents / remaining_periods))

            if st["status"] == "churned":
                action = "churn"
                reason = "Previously churned out of the plan."
            elif st["status"] == "switched":
                if wallet >= competitor_price_cents and competitor_price_cents > 0:
                    action = "switch"
                    reason = f"Remains on competitor alternative at {_format_currency(competitor_price_cents, currency)}/period."
                else:
                    action = "churn"
                    st["status"] = "churned"
                    reason = "Wallet exhausted; exited market completely."
            else:
                # Active customer evaluates keep / upgrade / downgrade / switch / churn
                if (
                    p["stance"] == "supportive"
                    and upgrade_price_cents > 0
                    and wallet >= upgrade_price_cents
                    and effective_wtp >= upgrade_price_cents
                    and tick >= 2
                ):
                    action = "upgrade"
                    reason = (
                        f"Strong support and wallet headroom ({_format_currency(wallet, currency)}) "
                        f"justify upgrading to {_format_currency(upgrade_price_cents, currency)}."
                    )
                elif wallet >= proposed_price_cents and effective_wtp >= proposed_price_cents and (
                    proposed_price_cents <= amortized_switch + int(base_price_cents * 0.08)
                ):
                    action = "keep"
                    reason = (
                        f"Proposed price ({_format_currency(proposed_price_cents, currency)}) fits willingness-to-pay "
                        f"({_format_currency(effective_wtp, currency)}) relative to switching cost."
                    )
                elif (
                    downgrade_price_cents > 0
                    and wallet >= downgrade_price_cents
                    and effective_wtp >= downgrade_price_cents
                    and downgrade_price_cents <= amortized_switch
                ):
                    action = "downgrade"
                    reason = (
                        f"Proposed price exceeds budget comfort ({_format_currency(effective_wtp, currency)}); "
                        f"downgrades to {_format_currency(downgrade_price_cents, currency)} tier to avoid switching cost."
                    )
                elif (
                    wallet >= (switching_cost_cents + competitor_price_cents)
                    and amortized_switch < proposed_price_cents
                    and effective_wtp >= competitor_price_cents
                ):
                    action = "switch"
                    st["status"] = "switched"
                    reason = (
                        f"Switches to competitor ({_format_currency(competitor_price_cents, currency)} + "
                        f"{_format_currency(switching_cost_cents, currency)} switching cost) instead of paying "
                        f"{_format_currency(proposed_price_cents, currency)}."
                    )
                else:
                    action = "churn"
                    st["status"] = "churned"
                    if wallet < proposed_price_cents:
                        reason = (
                            f"Wallet balance ({_format_currency(wallet, currency)}) cannot cover "
                            f"{_format_currency(proposed_price_cents, currency)}."
                        )
                    else:
                        reason = (
                            f"Proposed price ({_format_currency(proposed_price_cents, currency)}) exceeds "
                            f"stakeholder willingness-to-pay ({_format_currency(effective_wtp, currency)})."
                        )

            # Settle the action on EconomyStore double-entry ledger
            idem_key = f"arena_pricing:t{tick}:{econ_id}"
            if action == "upgrade" and upgrade_price_cents > 0:
                res = store.execute_intent(
                    tick=tick,
                    actor_id=econ_id,
                    idempotency_key=idem_key,
                    intent={
                        "action": "buy_goods",
                        "payload": {
                            "seller_id": vendor_econ_id,
                            "amount_cents": upgrade_price_cents,
                            "description": f"Upgrade tier (period {tick})",
                        },
                    },
                )
                if res.get("status") == "applied":
                    round_revenue_cents += upgrade_price_cents
                    st["total_paid_vendor_cents"] += upgrade_price_cents
            elif action == "keep" and proposed_price_cents > 0:
                res = store.execute_intent(
                    tick=tick,
                    actor_id=econ_id,
                    idempotency_key=idem_key,
                    intent={
                        "action": "buy_goods",
                        "payload": {
                            "seller_id": vendor_econ_id,
                            "amount_cents": proposed_price_cents,
                            "description": f"Keep standard tier (period {tick})",
                        },
                    },
                )
                if res.get("status") == "applied":
                    round_revenue_cents += proposed_price_cents
                    st["total_paid_vendor_cents"] += proposed_price_cents
            elif action == "downgrade" and downgrade_price_cents > 0:
                res = store.execute_intent(
                    tick=tick,
                    actor_id=econ_id,
                    idempotency_key=idem_key,
                    intent={
                        "action": "buy_goods",
                        "payload": {
                            "seller_id": vendor_econ_id,
                            "amount_cents": downgrade_price_cents,
                            "description": f"Downgrade tier (period {tick})",
                        },
                    },
                )
                if res.get("status") == "applied":
                    round_revenue_cents += downgrade_price_cents
                    st["total_paid_vendor_cents"] += downgrade_price_cents
            elif action == "switch":
                first_switch = len(st["action_history"]) == 0 or st["action_history"][-1] != "switch"
                switch_charge = (switching_cost_cents if first_switch else 0) + competitor_price_cents
                if switch_charge > 0 and wallet >= switch_charge:
                    res = store.execute_intent(
                        tick=tick,
                        actor_id=econ_id,
                        idempotency_key=idem_key,
                        intent={
                            "action": "buy_goods",
                            "payload": {
                                "seller_id": competitor_econ_id,
                                "amount_cents": switch_charge,
                                "description": f"Switch to competitor (period {tick})",
                            },
                        },
                    )
                    if res.get("status") == "applied":
                        st["total_paid_competitor_cents"] += switch_charge
                else:
                    store.execute_intent(
                        tick=tick,
                        actor_id=econ_id,
                        idempotency_key=idem_key,
                        intent={"action": "do_nothing", "payload": {"reason": "switch_zero_cost"}},
                    )
            else:
                store.execute_intent(
                    tick=tick,
                    actor_id=econ_id,
                    idempotency_key=idem_key,
                    intent={"action": "do_nothing", "payload": {"reason": action}},
                )

            round_counts[action] += 1
            st["last_action"] = action
            st["action_history"].append(action)
            st["reason"] = reason

        metrics = store.record_metrics(tick)
        store.finish_tick(tick)
        cumulative_revenue_cents += round_revenue_cents

        retained_count = round_counts["keep"] + round_counts["upgrade"] + round_counts["downgrade"]
        retention_rate = round((retained_count / max(1, total_stakeholders)) * 100.0, 1)
        defected_count = round_counts["churn"] + round_counts["switch"]
        prior_defection_rate = defected_count / max(1, total_stakeholders)

        post_balances = {row["economic_agent_id"]: int(row["balance_cents"]) for row in store.list_agents(limit=1000)}
        stakeholder_wallets = [post_balances.get(st["economic_agent_id"], 0) for st in state_by_uuid.values()]
        avg_wallet = int(round(sum(stakeholder_wallets) / max(1, len(stakeholder_wallets))))

        timeline.append({
            "round": tick,
            "retained_count": retained_count,
            "retention_rate_pct": retention_rate,
            "defection_rate_pct": round(prior_defection_rate * 100.0, 1),
            "revenue_cents": round_revenue_cents,
            "cumulative_revenue_cents": cumulative_revenue_cents,
            "actions": round_counts,
            "avg_wallet_cents": avg_wallet,
            "trade_volume_cents": int(metrics.get("trade_volume_cents", 0)),
            "gini": float(metrics.get("gini", 0.0)),
        })

    # Cryptographic/algebraic double-entry ledger check
    store.assert_invariants()
    econ_summary = store.summary()
    final_balances = {row["economic_agent_id"]: int(row["balance_cents"]) for row in store.list_agents(limit=1000)}
    ledger_rows = store.list_ledger(limit=1000)

    stakeholder_outcomes: List[Dict[str, Any]] = []
    objections: List[Dict[str, Any]] = []
    for p in stakeholder_meta:
        uid = p["entity_uuid"]
        st = state_by_uuid[uid]
        ending_wallet = final_balances.get(st["economic_agent_id"], 0)
        fact = _pick_best_fact(p)
        citations = (
            [
                {
                    "edge_uuid": fact["edge_uuid"],
                    "relation": fact["relation"],
                    "fact": fact["fact"],
                    "episodes": fact["episodes"][:3],
                }
            ]
            if fact
            else []
        )
        outcome = {
            "entity_uuid": uid,
            "name": p["entity_name"],
            "entity_type": p["entity_type"],
            "stance": p["stance"],
            "final_action": st["last_action"],
            "action_history": st["action_history"],
            "wtp_cents": st["wtp_cents"],
            "balance_before_cents": initial_budget_cents,
            "balance_after_cents": ending_wallet,
            "total_paid_vendor_cents": st["total_paid_vendor_cents"],
            "total_paid_competitor_cents": st["total_paid_competitor_cents"],
            "reason": st["reason"],
            "evidence_citations": citations,
        }
        stakeholder_outcomes.append(outcome)
        if st["last_action"] in {"churn", "switch", "downgrade"}:
            objections.append({
                "stakeholder": p["entity_name"],
                "action": st["last_action"],
                "stance": p["stance"],
                "reason": st["reason"],
                "source_fact": fact["fact"] if fact else "",
            })

    final_period = timeline[-1]
    price_delta_pct = round(((proposed_price_cents - base_price_cents) / max(1, base_price_cents)) * 100.0, 1)

    return {
        "pricing_inputs": {
            "base_price_cents": base_price_cents,
            "proposed_price_cents": proposed_price_cents,
            "upgrade_price_cents": upgrade_price_cents,
            "downgrade_price_cents": downgrade_price_cents,
            "switching_cost_cents": switching_cost_cents,
            "competitor_price_cents": competitor_price_cents,
            "initial_budget_cents": initial_budget_cents,
            "currency": currency,
            "rounds": rounds,
            "price_delta_pct": price_delta_pct,
        },
        "summary": {
            "total_stakeholders": total_stakeholders,
            "final_retained_count": final_period["retained_count"],
            "final_retention_rate_pct": final_period["retention_rate_pct"],
            "final_defection_rate_pct": final_period["defection_rate_pct"],
            "cumulative_revenue_cents": cumulative_revenue_cents,
            "final_period_revenue_cents": final_period["revenue_cents"],
            "final_actions": final_period["actions"],
            "price_delta_pct": price_delta_pct,
            "currency": currency,
        },
        "timeline": timeline,
        "stakeholder_outcomes": stakeholder_outcomes,
        "objections": objections[:10],
        "economy_ledger_check": {
            "invariants_verified": True,
            "total_transactions": len(ledger_rows),
            "total_supply_cents": int((econ_summary.get("latest_metrics") or {}).get("total_supply_cents", 0)),
            "gini": float((econ_summary.get("latest_metrics") or {}).get("gini", 0.0)),
            "currency": currency,
            "db_file": "economy.db",
        },
        "honest_note": (
            "Deterministic Pricing & Market Adoption Lab backed by CrowdLens's double-entry "
            "EconomyStore wallet ledger and graph-grounded stakeholder stances. Retention and "
            "revenue curves model your pricing assumptions and wallet constraints, not observed "
            "market demand."
        ),
    }


def _run_negotiation_arena(
    *,
    issue: str,
    participants: List[Dict[str, Any]],
    params: Dict[str, Any],
) -> Dict[str, Any]:
    claimant_opening_cents = _parse_positive_int(
        params.get("claimant_opening_cents"),
        "claimant_opening_cents",
        default=50_000_000,
        minimum=0,
        maximum=100_000_000_000,
    )
    claimant_reservation_cents = _parse_positive_int(
        params.get("claimant_reservation_cents"),
        "claimant_reservation_cents",
        default=30_000_000,
        minimum=0,
        maximum=100_000_000_000,
    )
    respondent_opening_cents = _parse_positive_int(
        params.get("respondent_opening_cents"),
        "respondent_opening_cents",
        default=15_000_000,
        minimum=0,
        maximum=100_000_000_000,
    )
    respondent_reservation_cents = _parse_positive_int(
        params.get("respondent_reservation_cents"),
        "respondent_reservation_cents",
        default=36_000_000,
        minimum=0,
        maximum=100_000_000_000,
    )
    rounds = _parse_positive_int(
        params.get("rounds"), "rounds", default=6, minimum=1, maximum=_MAX_NEGOTIATION_ROUNDS
    )
    deadlock_patience = _parse_positive_int(
        params.get("deadlock_patience"), "deadlock_patience", default=2, minimum=1, maximum=6
    )
    currency = str(params.get("currency") or "USD").strip().upper()
    if not 3 <= len(currency) <= 8 or not currency.isalnum():
        raise ArenaError("currency must be a 3-8 character alphanumeric code")

    if claimant_reservation_cents > claimant_opening_cents:
        raise ArenaError("claimant_reservation_cents must be less than or equal to claimant_opening_cents")
    if respondent_reservation_cents < respondent_opening_cents:
        raise ArenaError("respondent_reservation_cents must be greater than or equal to respondent_opening_cents")

    supportive = [p for p in participants if p["stance"] == "supportive"]
    opposing = [p for p in participants if p["stance"] == "opposing"]
    neutral = [p for p in participants if p["stance"] not in {"supportive", "opposing"}]

    def _same_participant(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        return a is b or (
            a.get("entity_uuid") == b.get("entity_uuid")
            and a.get("entity_name") == b.get("entity_name")
        )

    non_opposing = [p for p in participants if p["stance"] != "opposing"]
    if supportive:
        claimant = supportive[0]
    elif opposing and non_opposing:
        claimant = non_opposing[0]
    else:
        claimant = participants[0]

    opposing_distinct = [p for p in opposing if not _same_participant(p, claimant)]
    other_distinct = [p for p in participants if not _same_participant(p, claimant)]
    if opposing_distinct:
        respondent = opposing_distinct[0]
    elif other_distinct:
        respondent = other_distinct[0]
    else:
        respondent = participants[0]

    neutral_distinct = [
        p for p in neutral
        if not _same_participant(p, claimant) and not _same_participant(p, respondent)
    ]
    mediator = neutral_distinct[0] if neutral_distinct else {
        "entity_uuid": "arena:settlement_mediator",
        "entity_name": "Settlement Mediator",
        "entity_type": "Mediator",
        "stance": "neutral",
        "facts": [],
    }

    def _citations_for(party: Dict[str, Any]) -> List[Dict[str, Any]]:
        cits = []
        for f in (party.get("facts") or [])[:2]:
            if f.get("fact"):
                cits.append({
                    "edge_uuid": f["edge_uuid"],
                    "relation": f["relation"],
                    "fact": f["fact"],
                    "episodes": f["episodes"][:3],
                })
        return cits

    claimant_cits = _citations_for(claimant)
    respondent_cits = _citations_for(respondent)
    mediator_cits = _citations_for(mediator)

    zopa_exists = respondent_reservation_cents >= claimant_reservation_cents
    zopa_width_cents = max(0, respondent_reservation_cents - claimant_reservation_cents)
    zopa_low_cents = claimant_reservation_cents if zopa_exists else None
    zopa_high_cents = respondent_reservation_cents if zopa_exists else None

    # Grounded bargaining firmness: higher influence_weight concedes slightly slower
    c_inf = max(0.6, min(1.8, float(claimant.get("influence_weight", 1.0) or 1.0)))
    r_inf = max(0.6, min(1.8, float(respondent.get("influence_weight", 1.0) or 1.0)))
    c_base_pace = max(0.22, min(0.50, 0.36 / (c_inf ** 0.4)))
    r_base_pace = max(0.22, min(0.50, 0.36 / (r_inf ** 0.4)))

    c_offer = claimant_opening_cents
    r_offer = respondent_opening_cents
    prior_gap = max(0, c_offer - r_offer)
    stalled_rounds = 0
    outcome = "deadlock_timeout"
    settlement_amount_cents: Optional[int] = None
    deadlock_reason = ""

    turns: List[Dict[str, Any]] = []
    timeline: List[Dict[str, Any]] = []
    turn_seq = 0

    def add_turn(
        *,
        round_num: int,
        side: str,
        party: Dict[str, Any],
        action: str,
        offer_cents: Optional[int],
        rationale: str,
        citations: List[Dict[str, Any]],
    ) -> None:
        nonlocal turn_seq
        turn_seq += 1
        turns.append({
            "turn_id": f"neg_{turn_seq:02d}",
            "round": round_num,
            "side": side,
            "speaker_name": party["entity_name"],
            "speaker_uuid": party["entity_uuid"],
            "speaker_type": party["entity_type"],
            "action": action,
            "offer_cents": offer_cents,
            "rationale": rationale,
            "evidence_citations": citations,
        })

    for round_num in range(1, rounds + 1):
        urgency = 1.0 + 0.65 * ((round_num - 1) / max(1, rounds - 1)) if rounds > 1 else 1.5

        if round_num == 1:
            add_turn(
                round_num=1,
                side="claimant",
                party=claimant,
                action="opening_demand",
                offer_cents=c_offer,
                rationale=(
                    f"Opens with a demand of {_format_currency(c_offer, currency)} "
                    f"(strict walk-away floor held confidentially at {_format_currency(claimant_reservation_cents, currency)})."
                ),
                citations=claimant_cits,
            )
            add_turn(
                round_num=1,
                side="respondent",
                party=respondent,
                action="opening_offer",
                offer_cents=r_offer,
                rationale=(
                    f"Counters with an opening offer of {_format_currency(r_offer, currency)} "
                    f"(strict walk-away ceiling held confidentially at {_format_currency(respondent_reservation_cents, currency)})."
                ),
                citations=respondent_cits,
            )
        else:
            # Party A concession respecting claimant_reservation_cents
            c_headroom = max(0, c_offer - claimant_reservation_cents)
            c_step = int(round(c_headroom * min(0.85, c_base_pace * urgency)))
            if c_headroom > 0 and c_step == 0:
                c_step = min(c_headroom, 100)
            next_c = max(claimant_reservation_cents, c_offer - c_step)

            # Party B concession respecting respondent_reservation_cents
            r_headroom = max(0, respondent_reservation_cents - r_offer)
            r_step = int(round(r_headroom * min(0.85, r_base_pace * urgency)))
            if r_headroom > 0 and r_step == 0:
                r_step = min(r_headroom, 100)
            next_r = min(respondent_reservation_cents, r_offer + r_step)

            # Final-round ZOPA closing push if within reservation bounds
            if round_num == rounds and zopa_exists and next_r < next_c:
                midpoint = (claimant_reservation_cents + respondent_reservation_cents) // 2
                next_c = max(claimant_reservation_cents, min(next_c, midpoint))
                next_r = min(respondent_reservation_cents, max(next_r, midpoint))

            c_offer = next_c
            r_offer = next_r

            add_turn(
                round_num=round_num,
                side="claimant",
                party=claimant,
                action="counteroffer",
                offer_cents=c_offer,
                rationale=(
                    f"Revises demand to {_format_currency(c_offer, currency)} "
                    f"({max(0, c_offer - claimant_reservation_cents) // 100:,} {currency} above floor)."
                ),
                citations=claimant_cits,
            )
            add_turn(
                round_num=round_num,
                side="respondent",
                party=respondent,
                action="counteroffer",
                offer_cents=r_offer,
                rationale=(
                    f"Raises counteroffer to {_format_currency(r_offer, currency)} "
                    f"({max(0, respondent_reservation_cents - r_offer) // 100:,} {currency} below ceiling)."
                ),
                citations=respondent_cits,
            )

        gap_cents = max(0, c_offer - r_offer)
        if r_offer >= c_offer:
            raw_mid = (c_offer + r_offer) // 2
            settlement_amount_cents = max(
                claimant_reservation_cents,
                min(respondent_reservation_cents, raw_mid),
            )
            outcome = "settled"
            add_turn(
                round_num=round_num,
                side="mediator",
                party=mediator,
                action="accept",
                offer_cents=settlement_amount_cents,
                rationale=(
                    f"Offers converged inside the ZOPA; parties settle at "
                    f"{_format_currency(settlement_amount_cents, currency)}."
                ),
                citations=mediator_cits,
            )
            timeline.append({
                "round": round_num,
                "claimant_offer_cents": c_offer,
                "respondent_offer_cents": r_offer,
                "gap_cents": 0,
                "status": "settled",
            })
            break

        gap_closure_pct = (
            ((prior_gap - gap_cents) / float(prior_gap)) * 100.0 if prior_gap > 0 else 0.0
        )
        prior_gap = gap_cents

        no_headroom_left = (
            c_offer <= claimant_reservation_cents and r_offer >= respondent_reservation_cents
        )
        if round_num > 1 and (gap_closure_pct < 2.0 or no_headroom_left):
            stalled_rounds += 1
        else:
            stalled_rounds = 0

        if stalled_rounds >= deadlock_patience and (not zopa_exists or no_headroom_left):
            outcome = "walk_away_deadlock"
            deadlock_reason = (
                f"Deadlock triggered after {stalled_rounds} stalled round(s): reservation bounds "
                f"({_format_currency(claimant_reservation_cents, currency)} floor vs. "
                f"{_format_currency(respondent_reservation_cents, currency)} ceiling) leave no ZOPA."
                if not zopa_exists
                else f"Deadlock triggered after {stalled_rounds} stalled round(s) with gap stuck at "
                f"{_format_currency(gap_cents, currency)}."
            )
            walk_party = respondent if r_offer >= respondent_reservation_cents else claimant
            walk_side = "respondent" if walk_party is respondent else "claimant"
            add_turn(
                round_num=round_num,
                side=walk_side,
                party=walk_party,
                action="walk_away",
                offer_cents=r_offer if walk_side == "respondent" else c_offer,
                rationale=deadlock_reason,
                citations=respondent_cits if walk_side == "respondent" else claimant_cits,
            )
            timeline.append({
                "round": round_num,
                "claimant_offer_cents": c_offer,
                "respondent_offer_cents": r_offer,
                "gap_cents": gap_cents,
                "status": "walk_away_deadlock",
            })
            break

        timeline.append({
            "round": round_num,
            "claimant_offer_cents": c_offer,
            "respondent_offer_cents": r_offer,
            "gap_cents": gap_cents,
            "status": "negotiating",
        })

    if outcome == "deadlock_timeout":
        final_gap = max(0, c_offer - r_offer)
        deadlock_reason = (
            f"Negotiation timed out after {rounds} round(s) with an unresolved gap of "
            f"{_format_currency(final_gap, currency)}."
        )
        add_turn(
            round_num=rounds,
            side="mediator",
            party=mediator,
            action="walk_away",
            offer_cents=None,
            rationale=deadlock_reason,
            citations=mediator_cits,
        )
        if timeline:
            timeline[-1]["status"] = "deadlock_timeout"

    final_gap_cents = 0 if outcome == "settled" else max(0, c_offer - r_offer)
    claimant_surplus_cents = (
        max(0, settlement_amount_cents - claimant_reservation_cents)
        if settlement_amount_cents is not None
        else 0
    )
    respondent_surplus_cents = (
        max(0, respondent_reservation_cents - settlement_amount_cents)
        if settlement_amount_cents is not None
        else 0
    )

    return {
        "issue": issue,
        "negotiation_inputs": {
            "claimant_opening_cents": claimant_opening_cents,
            "claimant_reservation_cents": claimant_reservation_cents,
            "respondent_opening_cents": respondent_opening_cents,
            "respondent_reservation_cents": respondent_reservation_cents,
            "rounds": rounds,
            "deadlock_patience": deadlock_patience,
            "currency": currency,
        },
        "parties": {
            "claimant": {
                "entity_uuid": claimant["entity_uuid"],
                "name": claimant["entity_name"],
                "entity_type": claimant["entity_type"],
                "stance": claimant["stance"],
            },
            "respondent": {
                "entity_uuid": respondent["entity_uuid"],
                "name": respondent["entity_name"],
                "entity_type": respondent["entity_type"],
                "stance": respondent["stance"],
            },
            "mediator": {
                "entity_uuid": mediator["entity_uuid"],
                "name": mediator["entity_name"],
                "entity_type": mediator["entity_type"],
                "stance": mediator["stance"],
            },
        },
        "zopa": {
            "exists": zopa_exists,
            "low_cents": zopa_low_cents,
            "high_cents": zopa_high_cents,
            "width_cents": zopa_width_cents,
        },
        "outcome": outcome,
        "settlement_amount_cents": settlement_amount_cents,
        "final_gap_cents": final_gap_cents,
        "rounds_completed": len(timeline),
        "deadlock_reason": deadlock_reason,
        "surplus_split": {
            "claimant_surplus_cents": claimant_surplus_cents,
            "respondent_surplus_cents": respondent_surplus_cents,
        },
        "summary": {
            "outcome": outcome,
            "settlement_amount_cents": settlement_amount_cents,
            "final_gap_cents": final_gap_cents,
            "rounds_completed": len(timeline),
            "zopa_exists": zopa_exists,
            "zopa_width_cents": zopa_width_cents,
            "currency": currency,
        },
        "timeline": timeline,
        "turns": turns,
        "honest_note": (
            "Deterministic Negotiation & Settlement Arena respecting strict confidential "
            "reservation prices and deadlock triggers. Models bargaining dynamics under your "
            "chosen BATNA constraints and grounded persona leverage, not binding legal or "
            "commercial advice."
        ),
    }


def _arenas_root(sim_dir: str) -> str:
    return os.path.join(sim_dir, "arenas")


def run_arena(
    simulation_id: str,
    *,
    arena_type: str,
    storage,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run a Domain-Native Arena for a workspace-owned simulation and persist the result."""
    sim_id = _validate_safe_id(simulation_id, "simulation_id")
    kind = str(arena_type or "").strip().lower()
    if kind not in SUPPORTED_ARENA_TYPES:
        raise ArenaError(
            f"Unsupported arena_type '{arena_type}'. Supported: {', '.join(SUPPORTED_ARENA_TYPES)}"
        )
    if params is not None and not isinstance(params, dict):
        raise ArenaError("params must be an object")
    clean_params = dict(params or {})

    manager = SimulationManager()
    state = manager.get_simulation(sim_id)
    if not state:
        raise ArenaError(f"Simulation does not exist: {sim_id}")
    if not state.graph_id:
        raise ArenaError(f"Simulation {sim_id} has no associated graph_id")

    sim_dir = manager._get_simulation_dir(sim_id)
    config = manager.get_simulation_config(sim_id)
    graph_data = storage.get_graph_data(state.graph_id) or {}
    graph_index = _build_graph_index(graph_data)
    participants = _load_arena_participants(sim_id, sim_dir, config, graph_index)

    project_requirement = ""
    if not (config or {}).get("simulation_requirement") and getattr(state, "project_id", None):
        try:
            from ..models.project import ProjectManager

            project = ProjectManager.get_project(state.project_id)
            if project and getattr(project, "simulation_requirement", None):
                project_requirement = str(project.simulation_requirement).strip()
        except Exception as exc:
            logger.debug("Could not load project simulation_requirement fallback for %s: %s", state.project_id, exc)

    arena_run_id = f"arena_{uuid.uuid4().hex[:12]}"
    run_dir = os.path.join(_arenas_root(sim_dir), arena_run_id)
    os.makedirs(run_dir, exist_ok=True)

    if kind == "red_team_war_room":
        explicit_motion = str(clean_params.get("motion") or "").strip()
        raw_motion = str(
            explicit_motion
            or (config or {}).get("simulation_requirement")
            or project_requirement
            or ""
        ).strip()
        if not raw_motion:
            raw_motion = f"Evaluate the primary decision proposal for simulation {sim_id}"
        if len(raw_motion) > _MAX_MOTION_CHARS:
            if explicit_motion:
                raise ArenaError(f"motion must be at most {_MAX_MOTION_CHARS} characters")
            raw_motion = raw_motion[:_MAX_MOTION_CHARS]
        rounds = _parse_positive_int(
            clean_params.get("rounds"), "rounds", default=3, minimum=1, maximum=_MAX_WAR_ROOM_ROUNDS
        )
        raw_challenges = clean_params.get("red_team_challenges") or []
        if not isinstance(raw_challenges, list):
            raise ArenaError("red_team_challenges must be a list of strings")
        challenges: List[str] = []
        for item in raw_challenges[:_MAX_CHALLENGES]:
            txt = str(item or "").strip()
            if not txt:
                continue
            if len(txt) > _MAX_CHALLENGE_CHARS:
                raise ArenaError(f"Each red_team_challenge must be at most {_MAX_CHALLENGE_CHARS} characters")
            challenges.append(txt)

        body = _run_red_team_war_room(
            simulation_id=sim_id,
            graph_id=state.graph_id,
            motion=raw_motion,
            rounds=rounds,
            challenges=challenges,
            participants=participants,
            graph_data=graph_data,
            graph_index=graph_index,
            storage=storage,
        )
    elif kind == "negotiation_arena":
        explicit_issue = str(clean_params.get("issue") or "").strip()
        raw_issue = str(
            explicit_issue
            or (config or {}).get("simulation_requirement")
            or project_requirement
            or ""
        ).strip()
        if not raw_issue:
            raw_issue = f"Commercial / legal settlement negotiation for simulation {sim_id}"
        if len(raw_issue) > _MAX_MOTION_CHARS:
            if explicit_issue:
                raise ArenaError(f"issue must be at most {_MAX_MOTION_CHARS} characters")
            raw_issue = raw_issue[:_MAX_MOTION_CHARS]
        body = _run_negotiation_arena(
            issue=raw_issue,
            participants=participants,
            params=clean_params,
        )
    else:
        body = _run_pricing_adoption_lab(
            run_dir=run_dir,
            participants=participants,
            params=clean_params,
        )

    result = {
        "schema_version": SCHEMA_VERSION,
        "arena_run_id": arena_run_id,
        "simulation_id": sim_id,
        "project_id": state.project_id,
        "graph_id": state.graph_id,
        "arena_type": kind,
        "created_at": _utc_now(),
        **body,
    }

    result_path = os.path.join(run_dir, "arena_result.json")
    write_text(result_path, json.dumps(result, ensure_ascii=False, indent=2))
    logger.info("Completed arena run %s (%s) for simulation %s", arena_run_id, kind, sim_id)
    return result


def list_arena_runs(simulation_id: str) -> List[Dict[str, Any]]:
    """List saved arena runs for a workspace-owned simulation, newest first."""
    sim_id = _validate_safe_id(simulation_id, "simulation_id")
    manager = SimulationManager()
    state = manager.get_simulation(sim_id)
    if not state:
        raise ArenaError(f"Simulation does not exist: {sim_id}")
    sim_dir = manager._get_simulation_dir(sim_id)
    root = _arenas_root(sim_dir)
    if not os.path.isdir(root):
        return []

    items: List[Dict[str, Any]] = []
    for entry in os.listdir(root):
        if not _SAFE_ID_RE.fullmatch(entry):
            continue
        path = os.path.join(root, entry, "arena_result.json")
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        items.append({
            "arena_run_id": data.get("arena_run_id", entry),
            "simulation_id": data.get("simulation_id", sim_id),
            "arena_type": data.get("arena_type"),
            "created_at": data.get("created_at"),
            "motion": data.get("motion"),
            "summary": data.get("summary") or {},
        })

    items.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return items


def get_arena_run(simulation_id: str, arena_run_id: str) -> Optional[Dict[str, Any]]:
    """Fetch a single saved arena run for a workspace-owned simulation."""
    sim_id = _validate_safe_id(simulation_id, "simulation_id")
    run_id = _validate_safe_id(arena_run_id, "arena_run_id")
    manager = SimulationManager()
    state = manager.get_simulation(sim_id)
    if not state:
        raise ArenaError(f"Simulation does not exist: {sim_id}")
    sim_dir = manager._get_simulation_dir(sim_id)
    path = os.path.join(_arenas_root(sim_dir), run_id, "arena_result.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def audit_war_room_claim(simulation_id: str, statement: str, *, storage) -> Dict[str, Any]:
    """Live source-citation check for any custom claim against a simulation's knowledge graph."""
    sim_id = _validate_safe_id(simulation_id, "simulation_id")
    manager = SimulationManager()
    state = manager.get_simulation(sim_id)
    if not state:
        raise ArenaError(f"Simulation does not exist: {sim_id}")
    if not state.graph_id:
        raise ArenaError(f"Simulation {sim_id} has no associated graph_id")
    graph_data = storage.get_graph_data(state.graph_id) or {}
    return audit_statement_against_graph(statement, graph_data)
