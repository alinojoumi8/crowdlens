"""Derive an agent's stance toward the prediction target from graph relationships.

For a realistic simulation each agent must embody its real-world position
(supportive / opposing / mixed / neutral) instead of a generic "neutral"
forecaster. That position is already present in the knowledge graph as
SUPPORTS / OPPOSES-style edges extracted from the source document, so we read it
directly rather than guessing. The result feeds three places:
  - persona text + LLM persona prompt (oasis_profile_generator)
  - the agent_config `stance` / `sentiment_bias` (simulation_config_generator)
  - the simulation-grounded forecast aggregation (forecasting)
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# Relationship names (edge_name) that signal an explicit direction of support or opposition.
_SUPPORT_RELATIONS = {
    "SUPPORTS", "SUPPORT", "ENDORSES", "ENDORSE", "FAVORS", "FAVOR",
    "APPROVES", "APPROVE", "CHAMPIONS", "CHAMPION", "PROMOTES", "PROMOTE", "ADVOCATES",
    "ADVOCATE", "PRAISES", "PRAISE", "DEFENDS", "DEFEND",
    "ALLIES_WITH", "VOTES_FOR", "APPROVED",
}
_OPPOSE_RELATIONS = {
    "OPPOSES", "OPPOSE", "REJECTS", "REJECT", "CRITICIZES", "CRITICIZE", "WARNS", "WARN",
    "BLOCKS", "BLOCK", "RESISTS", "RESIST", "CONDEMNS", "CONDEMN", "FIGHTS", "FIGHT",
    "CHALLENGES", "CHALLENGE", "DISPUTES", "DISPUTE", "SUES", "PROTESTS", "PROTEST",
    "VETOES", "VETO", "VOTES_AGAINST",
}

# Word-boundary lexical cues for free-text facts on generic relations
# (e.g. VOTES_ON, ANNOUNCES, MONITORS), avoiding technical/commercial false positives
# like "customer support", "supports USB-C", "Kickstarter backer", or "award-winning".
_SUPPORT_LEXICAL_RE = re.compile(
    r"\b(?:"
    r"endorse[sd]?|endorsing"
    r"|in favou?r(?:\s+of)?"
    r"|approve[sd]?|approving"
    r"|champion(?:s|ed|ing)?"
    r"|praise[sd]?|praising"
    r"|advocate[sd]?|advocating"
    r"|applaud(?:s|ed|ing)?"
    r"|celebrate[sd]?|celebrating"
    r"|voted\s+(?:in\s+favou?r|for)|yes\s+vote"
    r"|(?:strongly\s+)?support(?:s|ed|ing)?\s+(?:the|this|that|our|their|a|an|passing|approving|keeping|adopting|expanding|implementing|advancing|accelerating|enacting|launching|introducing|continuing|maintaining|retaining|raising|increasing|funding|moving|establishing|instituting|extending|updating|plan|proposal|policy|bill|measure|decision|campaign|project)"
    r"|(?:is|are|was|were|remains?)\s+supportive\s+of"
    r"|back(?:s|ed)?\s+(?:the|this|that|advancing|passing|approving|plan|proposal|policy|bill|measure|decision|toll)"
    r")\b",
    re.IGNORECASE,
)
_OPPOSE_LEXICAL_RE = re.compile(
    r"\b(?:"
    r"oppose[sd]?|opposing|opposition\s+to"
    r"|reject(?:s|ed|ing)?"
    r"|criticiz(?:e[sd]?|ing)|criticis(?:e[sd]?|ing)"
    r"|warn(?:s|ed|ing)?\s+(?:against|that|it|about)"
    r"|against\s+(?:the|this|that|passing|approving|adopting|plan|proposal|policy|bill|measure|decision|campaign|project)"
    r"|block(?:s|ed|ing)?"
    r"|resist(?:s|ed|ing)?"
    r"|condemn(?:s|ed|ing)?"
    r"|hurt(?:s|ing)?|harm(?:s|ed|ing)?"
    r"|burden(?:s|ed|ing)?"
    r"|protest(?:s|ed|ing)?"
    r"|overturn(?:s|ed|ing)?|repeal(?:s|ed|ing)?"
    r"|dissent(?:s|ed|ing)?"
    r"|voted\s+against|no\s+vote|unfair"
    r")\b",
    re.IGNORECASE,
)

_ROLE_ATTR_KEYS = ("title", "role", "position", "occupation", "job", "office")

_STANCE_VERB = {
    "supportive": "supports",
    "opposing": "opposes",
    "mixed": "has a mixed position on",
    "neutral": "is neutral on",
}


def entity_role(entity: Any) -> str:
    """Best-effort human role/title for an entity, falling back to its type."""
    attributes = getattr(entity, "attributes", None) or {}
    for key in _ROLE_ATTR_KEYS:
        value = attributes.get(key)
        if value and str(value).strip():
            return str(value).strip()
    etype = entity.get_entity_type() if hasattr(entity, "get_entity_type") else None
    return etype or "participant"


def stance_verb(stance: str) -> str:
    return _STANCE_VERB.get(stance, "is engaged with")


def _keywords(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 3}


def infer_stance(entity: Any, prediction_target: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Infer an agent's stance toward the prediction target from its graph edges.

    Returns ``{stance, sentiment_bias, rationale, support_score, oppose_score}``
    where stance ∈ {supportive, opposing, mixed, neutral} and
    sentiment_bias ∈ [-1.0, 1.0].
    """
    edges: List[Dict[str, Any]] = list(getattr(entity, "related_edges", None) or [])
    target_kw = _keywords((prediction_target or {}).get("question", "")) if prediction_target else set()

    support_score = 0.0
    oppose_score = 0.0
    best_support = ("", 0.0)
    best_oppose = ("", 0.0)

    for edge in edges:
        # Incoming edges describe another entity's stance toward this node, not this node's own stance.
        if str(edge.get("direction") or "").strip().lower() == "incoming":
            continue
        name = str(edge.get("edge_name", "")).upper().strip()
        fact = str(edge.get("fact", "")).strip()
        fact_l = fact.lower()

        # Edges whose fact overlaps the prediction target are weighted higher.
        overlaps_target = bool(target_kw and (_keywords(fact) & target_kw))
        relevance = 1.5 if overlaps_target else 1.0

        direction = 0
        weight = 0.0
        if name in _SUPPORT_RELATIONS:
            direction, weight = 1, 1.0
        elif name in _OPPOSE_RELATIONS:
            direction, weight = -1, 1.0
        elif not target_kw or overlaps_target:
            has_sup = bool(_SUPPORT_LEXICAL_RE.search(fact_l))
            has_opp = bool(_OPPOSE_LEXICAL_RE.search(fact_l))
            if has_sup and not has_opp:
                direction, weight = 1, 0.5
            elif has_opp and not has_sup:
                direction, weight = -1, 0.5

        if direction == 0:
            continue

        score = weight * relevance
        if direction > 0:
            support_score += score
            if score > best_support[1]:
                best_support = (fact or name, score)
        else:
            oppose_score += score
            if score > best_oppose[1]:
                best_oppose = (fact or name, score)

    total = support_score + oppose_score
    if total <= 0:
        return {
            "stance": "neutral", "sentiment_bias": 0.0, "rationale": "",
            "support_score": 0.0, "oppose_score": 0.0,
        }

    net = support_score - oppose_score
    sentiment_bias = round(max(-1.0, min(1.0, net / total)), 2)

    if support_score > 0 and oppose_score > 0 and abs(net) / total < 0.34:
        stance = "mixed"
    elif net > 0:
        stance = "supportive"
    elif net < 0:
        stance = "opposing"
    else:
        stance = "mixed"

    if stance == "supportive":
        rationale = best_support[0]
    elif stance == "opposing":
        rationale = best_oppose[0]
    else:
        rationale = "; ".join(f for f in (best_support[0], best_oppose[0]) if f)

    return {
        "stance": stance,
        "sentiment_bias": sentiment_bias,
        "rationale": rationale[:300],
        "support_score": round(support_score, 2),
        "oppose_score": round(oppose_score, 2),
    }
