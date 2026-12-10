"""
Phase 4 — "Record Actual Outcome" & Calibration Ledger.

Allows users to record what actually happened 30 / 60 / 90 days later (or at a
custom checkpoint) on any Case, automatically computing:
  - Proper Brier score (0.000 = perfect, lower is better) & Brier Skill Score
    against a uniform random baseline
  - Optional numeric point-estimate error (absolute & percentage)
  - Deterministic postmortem attributing which grounded personas / stances
    aligned with reality vs. missed, and which Missing Evidence Radar blind
    spots or undocumented inputs contributed to forecast error
  - Workspace-wide Calibration Ledger aggregating mean Brier score, hit rate,
    reliability diagram buckets, horizon breakdown, and recurring evidence gaps

Zero local models and zero external network calls required.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

from ..models.case import Case, CaseManager, CaseVersion, _serialized_case_mutation
from .evidence_radar import analyze_missing_evidence
from .simulation_manager import SimulationManager

logger = logging.getLogger("crowdlens.calibration_ledger")

SCHEMA_VERSION = "crowdlens-calibration-ledger-v1"
SUPPORTED_HORIZONS = ("30d", "60d", "90d", "custom")
SUPPORTED_POLARITIES = ("auto", "supportive", "opposing", "neutral")

_MAX_OUTCOME_CHARS = 240
_MAX_SUMMARY_CHARS = 2000
_MAX_MISSING_NOTES_CHARS = 2000

_SUPPORTIVE_OUTCOME_RE = re.compile(
    r"\b(?:approv(?:ed|al)|pass(?:ed)?|adopt(?:ed|ion)|favorable|plaintiff|grant(?:ed)?|"
    r"succeed(?:ed)?|success|retain(?:ed|tion)|expand(?:ed)?|accept(?:ed)?|bull(?:ish)?|up|gain|win|won|settle(?:d|ment))\b",
    re.IGNORECASE,
)
_OPPOSING_OUTCOME_RE = re.compile(
    r"\b(?:reject(?:ed|ion)?|fail(?:ed|ure)?|oppos(?:ed|ition)|adverse|defendant|dismiss(?:ed|al)?|"
    r"deny|denied|block(?:ed)?|churn(?:ed)?|backlash|repeal(?:ed)?|bear(?:ish)?|down|loss|lost|deadlock|cancel(?:led|ed)?)\b",
    re.IGNORECASE,
)


class CalibrationError(ValueError):
    """Raised when an outcome-recording or calibration request is invalid."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _infer_polarity(outcome_label: str, requested_polarity: str = "auto") -> str:
    pol = str(requested_polarity or "auto").strip().lower()
    if pol not in SUPPORTED_POLARITIES:
        raise CalibrationError(
            f"Unsupported actual_polarity '{requested_polarity}'. Supported: {', '.join(SUPPORTED_POLARITIES)}"
        )
    if pol != "auto":
        return pol
    has_sup = bool(_SUPPORTIVE_OUTCOME_RE.search(outcome_label or ""))
    has_opp = bool(_OPPOSING_OUTCOME_RE.search(outcome_label or ""))
    if has_sup and not has_opp:
        return "supportive"
    if has_opp and not has_sup:
        return "opposing"
    return "neutral"


def _is_unavailable_snapshot(snapshot: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(snapshot, dict) or not snapshot:
        return True
    if str(snapshot.get("status") or "").strip().lower() == "unavailable":
        return True
    meta = snapshot.get("_meta")
    if isinstance(meta, dict) and str(meta.get("status") or "").strip().lower() == "unavailable":
        return True
    return False


def _snapshot_point_estimate(snapshot: Optional[Dict[str, Any]]) -> Optional[float]:
    if not isinstance(snapshot, dict) or _is_unavailable_snapshot(snapshot):
        return None
    raw = snapshot.get("point_estimate")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if math.isfinite(val):
            return val
    return None


def extract_snapshot_probabilities(snapshot: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """Extract normalized {outcome: probability} mapping from a CaseVersion prediction snapshot."""
    if not isinstance(snapshot, dict) or _is_unavailable_snapshot(snapshot):
        return {}
    probs: Dict[str, float] = {}
    meta = snapshot.get("_meta") if isinstance(snapshot.get("_meta"), dict) else {}
    meta_rows = meta.get("probabilities")
    if isinstance(meta_rows, list) and meta_rows:
        for row in meta_rows:
            if not isinstance(row, dict):
                continue
            label = str(row.get("outcome") or "").strip()
            if not label:
                continue
            raw_p = row.get("probability")
            if isinstance(raw_p, bool):
                continue
            try:
                val = float(raw_p)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(val):
                continue
            probs[label] = max(0.0, min(1.0, val))

    if not probs:
        for key, raw in snapshot.items():
            if key.startswith("_") or key in {"confidence", "point_estimate"}:
                continue
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                val = float(raw)
                if math.isfinite(val):
                    probs[str(key).strip()] = max(0.0, min(1.0, val))

    total = sum(probs.values())
    if total > 0 and abs(total - 1.0) > 0.01 and len(probs) >= 2:
        probs = {k: round(v / total, 6) for k, v in probs.items()}
    else:
        probs = {k: round(v, 6) for k, v in probs.items()}
    return probs


def compute_brier_metrics(
    probabilities: Dict[str, float],
    actual_outcome: str,
    *,
    point_estimate: Optional[float] = None,
    actual_numeric_value: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Compute proper Brier score, Brier Skill Score (vs uniform baseline), hit/miss,
    and optional numeric error metrics.
    """
    actual_clean = str(actual_outcome or "").strip()
    if not actual_clean:
        raise CalibrationError("actual_outcome is required")

    working = dict(probabilities or {})
    matched_label = None
    for label in working:
        if label.lower() == actual_clean.lower():
            matched_label = label
            break

    outcome_in_forecast = matched_label is not None
    if matched_label is None:
        # Real-world outcome was omitted from the forecast distribution (predicted prob = 0.0)
        matched_label = actual_clean
        working[matched_label] = 0.0

    k = len(working)
    p_actual = float(working.get(matched_label, 0.0))

    if k == 1:
        brier_score = round((p_actual - 1.0) ** 2, 4)
        uniform_brier = 0.25
    else:
        sq_sum = 0.0
        for label, prob in working.items():
            target = 1.0 if label == matched_label else 0.0
            sq_sum += (float(prob) - target) ** 2
        # Mean squared probability error across K mutually exclusive outcomes -> in [0, 1]
        # (equals standard binary Brier score (p - y)^2 when K == 2)
        brier_score = round(sq_sum / float(k), 4)
        uniform_brier = (k - 1.0) / float(k * k)

    brier_skill_score = (
        round(1.0 - (brier_score / uniform_brier), 4) if uniform_brier > 0 else 0.0
    )

    ranked = sorted(working.items(), key=lambda kv: (-kv[1], kv[0]))
    top_label, top_prob = ranked[0] if ranked else (matched_label, p_actual)
    hit = top_label.lower() == matched_label.lower() and outcome_in_forecast and top_prob > 0.0

    if brier_score <= 0.10:
        band = "excellent"
    elif brier_score <= 0.20:
        band = "good"
    elif brier_score <= 0.30:
        band = "moderate"
    else:
        band = "poor"

    numeric_metrics: Dict[str, Any] = {}
    if point_estimate is not None and actual_numeric_value is not None:
        if isinstance(actual_numeric_value, bool):
            raise CalibrationError("actual_numeric_value must be a number")
        try:
            act_f = float(actual_numeric_value)
        except (TypeError, ValueError) as exc:
            raise CalibrationError("actual_numeric_value must be a number") from exc
        if not math.isfinite(act_f):
            raise CalibrationError("actual_numeric_value must be a finite number")
        try:
            est_f = float(point_estimate)
        except (TypeError, ValueError):
            est_f = None
        if est_f is not None and math.isfinite(est_f):
            abs_err = round(abs(act_f - est_f), 4)
            pct_err = round((abs_err / abs(act_f)) * 100.0, 2) if act_f != 0 else None
            numeric_metrics = {
                "point_estimate": est_f,
                "actual_numeric_value": act_f,
                "numeric_abs_error": abs_err,
                "numeric_pct_error": pct_err,
            }

    return {
        "actual_outcome": matched_label,
        "outcome_in_forecast": outcome_in_forecast,
        "predicted_distribution": {k_lbl: round(v, 4) for k_lbl, v in working.items()},
        "predicted_probability_for_actual": round(p_actual, 4),
        "top_predicted_outcome": top_label,
        "top_predicted_probability": round(float(top_prob), 4),
        "hit": hit,
        "brier_score": brier_score,
        "uniform_baseline_brier": round(uniform_brier, 4),
        "brier_skill_score": brier_skill_score,
        "calibration_band": band,
        "outcome_count": k,
        **numeric_metrics,
    }


def _select_usable_snapshot(version: Optional[CaseVersion]) -> Dict[str, Any]:
    """Return the latest scorable snapshot (real probabilities, then numeric estimate), skipping empty ones."""
    if not version or not version.prediction_snapshots:
        return {}
    for snap in reversed(version.prediction_snapshots):
        if extract_snapshot_probabilities(snap):
            return snap
    for snap in reversed(version.prediction_snapshots):
        if _snapshot_point_estimate(snap) is not None:
            return snap
    return {}


def _select_target_version(case: Case, version_id: Optional[str]) -> Optional[CaseVersion]:
    if not case.versions:
        return None
    if version_id:
        for v in case.versions:
            if v.version_id == version_id:
                return v
        raise CalibrationError(f"Case version does not exist: {version_id}")
    # Prefer latest version that has a real probability snapshot
    for v in reversed(case.versions):
        if any(extract_snapshot_probabilities(snap) for snap in (v.prediction_snapshots or [])):
            return v
    # Next prefer latest version with a finite numeric point estimate
    for v in reversed(case.versions):
        if any(_snapshot_point_estimate(snap) is not None for snap in (v.prediction_snapshots or [])):
            return v
    # Fallback to latest version that has any snapshot, else the newest version
    for v in reversed(case.versions):
        if v.prediction_snapshots:
            return v
    return case.versions[-1]


def build_outcome_postmortem(
    *,
    case: Case,
    version: Optional[CaseVersion],
    metrics: Dict[str, Any],
    actual_polarity: str,
    missing_evidence_notes: str,
    storage=None,
) -> Dict[str, Any]:
    """
    Deterministic postmortem linking forecast accuracy back to:
      1. Grounded stakeholder personas & stances from simulation_config.json
      2. Pre-run Missing Evidence Radar blind spots on the version's graph
      3. User-documented missing evidence / external shocks
    """
    aligned_personas: List[Dict[str, Any]] = []
    missed_personas: List[Dict[str, Any]] = []
    neutral_personas: List[Dict[str, Any]] = []

    if version and version.simulation_ids:
        sim_manager = SimulationManager()
        for sim_id in reversed(version.simulation_ids):
            try:
                cfg = sim_manager.get_simulation_config(sim_id)
            except Exception:
                cfg = None
            agent_configs = (cfg or {}).get("agent_configs") if isinstance(cfg, dict) else None
            if not isinstance(agent_configs, list) or not agent_configs:
                continue
            for ag in agent_configs:
                if not isinstance(ag, dict):
                    continue
                stance = str(ag.get("stance") or "neutral").strip().lower()
                entry = {
                    "name": str(ag.get("entity_name") or ag.get("name") or "Stakeholder"),
                    "entity_type": str(ag.get("entity_type") or "Stakeholder"),
                    "stance": stance,
                    "rationale": str(ag.get("stance_rationale") or "").strip(),
                    "simulation_id": sim_id,
                }
                if actual_polarity == "neutral" or stance in {"neutral", "observer", "mixed"}:
                    neutral_personas.append(entry)
                elif stance == actual_polarity:
                    aligned_personas.append(entry)
                else:
                    missed_personas.append(entry)
            break

    radar_blind_spots: List[Dict[str, Any]] = []
    radar_score: Optional[int] = None
    if storage is not None and version is not None and version.graph_id:
        try:
            radar = analyze_missing_evidence(
                version.graph_id,
                storage,
                simulation_requirement=case.simulation_requirement,
            )
            radar_score = radar.get("score")
            for spot in (radar.get("blind_spots") or [])[:6]:
                radar_blind_spots.append({
                    "id": spot.get("id"),
                    "severity": spot.get("severity"),
                    "category": spot.get("category"),
                    "title": spot.get("title"),
                    "recommendation": spot.get("recommendation"),
                })
        except Exception as exc:
            logger.debug("Skipping evidence radar in calibration postmortem: %s", exc)

    root_cause_gaps: List[str] = []
    if not metrics.get("outcome_in_forecast"):
        root_cause_gaps.append(
            f"Real-world outcome '{metrics['actual_outcome']}' was absent from the forecast outcome set."
        )
    if missing_evidence_notes:
        root_cause_gaps.append(f"Operator-recorded missing document/factor: {missing_evidence_notes}")
    for spot in radar_blind_spots:
        if spot.get("severity") in {"high", "medium"}:
            root_cause_gaps.append(f"Graph blind spot ({spot.get('category')}): {spot.get('title')}")

    if metrics.get("hit") and metrics.get("brier_score", 1.0) <= 0.20:
        headline = (
            f"Calibrated hit (Brier {metrics['brier_score']:.3f}, BSS {metrics['brier_skill_score']:+.2f}): "
            f"forecast correctly prioritized '{metrics['actual_outcome']}' at "
            f"{round(metrics['predicted_probability_for_actual'] * 100)}%."
        )
    elif metrics.get("hit"):
        headline = (
            f"Directional hit but under-confident (Brier {metrics['brier_score']:.3f}): "
            f"'{metrics['actual_outcome']}' led the distribution at "
            f"{round(metrics['predicted_probability_for_actual'] * 100)}%."
        )
    else:
        headline = (
            f"Forecast miss (Brier {metrics['brier_score']:.3f}): model favored "
            f"'{metrics['top_predicted_outcome']}' ({round(metrics['top_predicted_probability'] * 100)}%) "
            f"while '{metrics['actual_outcome']}' occurred "
            f"(assigned {round(metrics['predicted_probability_for_actual'] * 100)}%)."
        )

    return {
        "headline": headline,
        "actual_polarity": actual_polarity,
        "aligned_personas": aligned_personas[:8],
        "missed_personas": missed_personas[:8],
        "neutral_personas": neutral_personas[:6],
        "radar_score": radar_score,
        "radar_blind_spots": radar_blind_spots,
        "missing_evidence_notes": missing_evidence_notes,
        "root_cause_gaps": root_cause_gaps[:8],
    }


@_serialized_case_mutation
def record_case_outcome(
    case_id: str,
    *,
    actual_outcome: str,
    horizon: str = "30d",
    observed_at: Optional[str] = None,
    version_id: Optional[str] = None,
    actual_polarity: str = "auto",
    actual_numeric_value: Optional[float] = None,
    observed_summary: str = "",
    missing_evidence_notes: str = "",
    storage=None,
) -> Dict[str, Any]:
    """Record a real-world outcome on a workspace-owned Case and persist Brier + postmortem."""
    case = CaseManager.get_case(case_id)
    if not case:
        raise CalibrationError(f"Case does not exist: {case_id}")

    outcome_text = str(actual_outcome or "").strip()
    if not outcome_text:
        raise CalibrationError("actual_outcome is required")
    if len(outcome_text) > _MAX_OUTCOME_CHARS:
        raise CalibrationError(f"actual_outcome must be at most {_MAX_OUTCOME_CHARS} characters")

    horizon_clean = str(horizon or "30d").strip().lower()
    if horizon_clean not in SUPPORTED_HORIZONS:
        raise CalibrationError(
            f"Unsupported horizon '{horizon}'. Supported: {', '.join(SUPPORTED_HORIZONS)}"
        )

    summary_text = str(observed_summary or "").strip()
    if len(summary_text) > _MAX_SUMMARY_CHARS:
        raise CalibrationError(f"observed_summary must be at most {_MAX_SUMMARY_CHARS} characters")

    missing_text = str(missing_evidence_notes or "").strip()
    if len(missing_text) > _MAX_MISSING_NOTES_CHARS:
        raise CalibrationError(f"missing_evidence_notes must be at most {_MAX_MISSING_NOTES_CHARS} characters")

    parsed_numeric: Optional[float] = None
    if actual_numeric_value is not None and actual_numeric_value != "":
        if isinstance(actual_numeric_value, bool):
            raise CalibrationError("actual_numeric_value must be a number")
        try:
            parsed_numeric = float(actual_numeric_value)
        except (TypeError, ValueError) as exc:
            raise CalibrationError("actual_numeric_value must be a number") from exc
        if not math.isfinite(parsed_numeric):
            raise CalibrationError("actual_numeric_value must be a finite number")

    polarity = _infer_polarity(outcome_text, actual_polarity)
    version = _select_target_version(case, version_id)
    snapshot = _select_usable_snapshot(version)
    probs = extract_snapshot_probabilities(snapshot)
    point_estimate = _snapshot_point_estimate(snapshot)

    if probs:
        metrics = compute_brier_metrics(
            probs,
            outcome_text,
            point_estimate=point_estimate,
            actual_numeric_value=parsed_numeric,
        )
        scored = True
    else:
        # Case had no probability snapshot yet; still allow recording outcome honestly without fabricating Brier
        metrics = {
            "actual_outcome": outcome_text,
            "outcome_in_forecast": False,
            "predicted_distribution": {},
            "predicted_probability_for_actual": None,
            "top_predicted_outcome": None,
            "top_predicted_probability": None,
            "hit": None,
            "brier_score": None,
            "uniform_baseline_brier": None,
            "brier_skill_score": None,
            "calibration_band": "unscored",
            "outcome_count": 0,
        }
        scored = False

    postmortem = build_outcome_postmortem(
        case=case,
        version=version,
        metrics=metrics if scored else {**metrics, "brier_score": 1.0, "brier_skill_score": 0.0, "predicted_probability_for_actual": 0.0, "top_predicted_outcome": "None", "top_predicted_probability": 0.0},
        actual_polarity=polarity,
        missing_evidence_notes=missing_text,
        storage=storage,
    )
    if not scored:
        postmortem["headline"] = (
            f"Recorded real-world outcome '{outcome_text}' ({horizon_clean}); "
            "no probabilistic prediction snapshot was saved on this version, so Brier score is unscored."
        )

    now = _utc_now()
    outcome_record = {
        "outcome_id": f"out_{uuid.uuid4().hex[:12]}",
        "case_id": case.case_id,
        "case_name": case.name,
        "version_id": version.version_id if version else None,
        "version_number": version.version_number if version else None,
        "horizon": horizon_clean,
        "observed_at": str(observed_at or now).strip(),
        "recorded_at": now,
        "observed_summary": summary_text,
        "scored": scored,
        "metrics": metrics,
        "postmortem": postmortem,
    }

    repo = getattr(CaseManager, "_repository", None)
    if repo is not None and callable(getattr(repo, "mutate_case", None)):
        def _append_outcome(payload: Dict[str, Any]) -> Dict[str, Any]:
            outcomes = list(payload.get("outcomes") or [])
            outcomes.append(outcome_record)
            payload["outcomes"] = outcomes
            return payload

        updated_payload = repo.mutate_case(case.case_id, _append_outcome)
        if updated_payload is None:
            raise CalibrationError(f"Case does not exist: {case_id}")
        persisted_outcomes = list(updated_payload.get("outcomes") or [])
    else:
        fresh_case = CaseManager.get_case(case.case_id)
        if not fresh_case:
            raise CalibrationError(f"Case does not exist: {case_id}")
        fresh_case.outcomes.append(outcome_record)
        CaseManager.save_case(fresh_case)
        persisted_outcomes = list(fresh_case.outcomes or [])

    logger.info(
        "Recorded case outcome: case_id=%s outcome_id=%s horizon=%s scored=%s brier=%s",
        case.case_id,
        outcome_record["outcome_id"],
        horizon_clean,
        scored,
        metrics.get("brier_score"),
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "outcome": outcome_record,
        "calibration": _summarize_outcomes(persisted_outcomes, case_id=case.case_id),
    }


def _build_reliability_buckets(scored_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group (predicted_prob, observed_binary) pairs into 5 reliability diagram bins."""
    buckets = [
        {"label": "0–20%", "low": 0.0, "high": 0.2, "probs": [], "hits": []},
        {"label": "20–40%", "low": 0.2, "high": 0.4, "probs": [], "hits": []},
        {"label": "40–60%", "low": 0.4, "high": 0.6, "probs": [], "hits": []},
        {"label": "60–80%", "low": 0.6, "high": 0.8, "probs": [], "hits": []},
        {"label": "80–100%", "low": 0.8, "high": 1.01, "probs": [], "hits": []},
    ]
    for rec in scored_records:
        m = rec.get("metrics") or {}
        dist = m.get("predicted_distribution") or {}
        actual = str(m.get("actual_outcome") or "").lower()
        for label, prob in dist.items():
            p = float(prob)
            y = 1.0 if label.lower() == actual else 0.0
            for b in buckets:
                if b["low"] <= p < b["high"]:
                    b["probs"].append(p)
                    b["hits"].append(y)
                    break

    result = []
    for b in buckets:
        n = len(b["probs"])
        result.append({
            "label": b["label"],
            "count": n,
            "mean_predicted_pct": round((sum(b["probs"]) / n) * 100.0, 1) if n else None,
            "observed_rate_pct": round((sum(b["hits"]) / n) * 100.0, 1) if n else None,
        })
    return result


def _summarize_outcomes(outcomes: List[Dict[str, Any]], *, case_id: Optional[str] = None) -> Dict[str, Any]:
    scored = [o for o in outcomes if o.get("scored") and (o.get("metrics") or {}).get("brier_score") is not None]
    briers = [float(o["metrics"]["brier_score"]) for o in scored]
    skills = [float(o["metrics"].get("brier_skill_score", 0.0)) for o in scored]
    hits = [1 for o in scored if o["metrics"].get("hit") is True]

    horizon_counts: Dict[str, Dict[str, Any]] = {}
    for h in SUPPORTED_HORIZONS:
        h_scored = [o for o in scored if o.get("horizon") == h]
        if h_scored:
            h_briers = [float(o["metrics"]["brier_score"]) for o in h_scored]
            h_hits = sum(1 for o in h_scored if o["metrics"].get("hit") is True)
            horizon_counts[h] = {
                "count": len(h_scored),
                "mean_brier_score": round(sum(h_briers) / len(h_briers), 4),
                "hit_rate_pct": round((h_hits / len(h_scored)) * 100.0, 1),
            }

    miss_gap_counter: Counter = Counter()
    for o in scored:
        if o["metrics"].get("hit") is False:
            pm = o.get("postmortem") or {}
            for spot in pm.get("radar_blind_spots") or []:
                title = str(spot.get("title") or "").strip()
                if title:
                    miss_gap_counter[title] += 1
            if pm.get("missing_evidence_notes"):
                miss_gap_counter["Operator-reported missing document / shock"] += 1

    recurring_blind_spots = [
        {"title": title, "miss_count": count}
        for title, count in miss_gap_counter.most_common(5)
    ]

    mean_brier = round(sum(briers) / len(briers), 4) if briers else None
    mean_skill = round(sum(skills) / len(skills), 4) if skills else None
    hit_rate = round((len(hits) / len(scored)) * 100.0, 1) if scored else None

    if len(scored) == 0:
        sample_note = (
            "No scored outcomes yet. Record actual outcomes 30, 60, or 90 days after running a "
            "forecast to compute Brier calibration scores and postmortems."
        )
    elif len(scored) < 10:
        sample_note = (
            f"Small calibration sample (N={len(scored)} scored outcome(s)). Brier score is computed "
            "exactly, but treat aggregate calibration trends cautiously until N >= 10 resolved cases."
        )
    else:
        sample_note = (
            f"Calibration ledger across N={len(scored)} resolved forecasts. Lower Brier score is "
            "better (0.000 = perfect, 0.250 = binary 50/50 baseline)."
        )

    return {
        "case_id": case_id,
        "total_recorded_outcomes": len(outcomes),
        "total_scored_outcomes": len(scored),
        "mean_brier_score": mean_brier,
        "mean_brier_skill_score": mean_skill,
        "hit_rate_pct": hit_rate,
        "calibration_buckets": _build_reliability_buckets(scored),
        "horizon_breakdown": horizon_counts,
        "top_recurring_blind_spots": recurring_blind_spots,
        "honest_note": sample_note,
    }


def get_case_calibration(case_id: str) -> Dict[str, Any]:
    """Return all recorded outcomes, Brier progression, and postmortems for one Case."""
    case = CaseManager.get_case(case_id)
    if not case:
        raise CalibrationError(f"Case does not exist: {case_id}")
    outcomes = list(case.outcomes or [])
    outcomes_sorted = sorted(outcomes, key=lambda o: str(o.get("recorded_at") or ""), reverse=True)
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case.case_id,
        "case_name": case.name,
        "summary": _summarize_outcomes(outcomes, case_id=case.case_id),
        "outcomes": outcomes_sorted,
    }


def get_workspace_calibration_ledger(limit: int = 200) -> Dict[str, Any]:
    """Aggregate resolved outcomes and Brier calibration across all visible Cases in this workspace."""
    cases = CaseManager.list_cases(limit=limit)
    all_outcomes: List[Dict[str, Any]] = []
    resolved_case_ids = set()
    for case in cases:
        for rec in case.outcomes or []:
            enriched = {
                **rec,
                "case_id": rec.get("case_id") or case.case_id,
                "case_name": rec.get("case_name") or case.name,
            }
            all_outcomes.append(enriched)
            resolved_case_ids.add(case.case_id)

    all_outcomes.sort(key=lambda o: str(o.get("recorded_at") or ""), reverse=True)
    summary = _summarize_outcomes(all_outcomes)
    summary["total_cases"] = len(cases)
    summary["resolved_cases_count"] = len(resolved_case_ids)

    return {
        "schema_version": SCHEMA_VERSION,
        "summary": summary,
        "entries": all_outcomes[:100],
    }
