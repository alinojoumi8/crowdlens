"""
Counterfactual Scenario Branching & Side-by-Side Diff Service ("Git for Scenarios").

Allows users to fork any prepared or completed simulation while preserving exact
persona profiles (`reddit_profiles.json`, `twitter_profiles.json`), `agent_configs`,
and base `graph_id` memory, injecting a counterfactual policy/event change at
round 0 (`initial_posts`) or any scheduled round (`scheduled_events`).

Also computes deterministic, provenance-backed Branch A vs. Branch B diffs:
- Scenario intervention & config deltas
- Model-generated action accounting (strictly separated from seed/scheduled inputs)
- Per-stakeholder stance shifts (`opposing -> supportive`, etc.) with verbatim quotes
  and supporting knowledge-graph citations
- Objections resolved vs. new risks emerged vs. persistent objections
- Forecast probability / point-estimate deltas when reports carry forecasts
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import logging
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

from .quota_io import open, write_text
from .report_agent import ReportManager
from .simulation_manager import SimulationManager, SimulationState, SimulationStatus
from .stance import _OPPOSE_LEXICAL_RE, _SUPPORT_LEXICAL_RE
from .workspace import register, visible

logger = logging.getLogger("crowdlens.counterfactual_service")

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_MAX_BRANCH_LABEL_CHARS = 120
_MAX_INJECTED_EVENT_CHARS = 2000
_MAX_NARRATIVE_CHARS = 2000
_MAX_HOT_TOPICS = 20
_MAX_ACTIONS_PER_PLATFORM = 5000
_MAX_QUOTES_PER_AGENT = 2
_MAX_PROVENANCE_CITATIONS = 3
_MAX_OBJECTIONS_PER_BUCKET = 25

_PROFILE_FILES = (
    "reddit_profiles.json",
    "twitter_profiles.json",
    "reddit_profiles.csv",
    "twitter_profiles.csv",
)

# Supplemental conversational cues for realistic forum/social posts where participants
# express approval, relief, concern, risk, or pushback without formal voting phrasing.
_EXTRA_SUPPORT_RE = re.compile(
    r"\b(?:"
    r"welcome[sd]?|welcoming|relief|relieved|helpful|reassur(?:ed|ing)|"
    r"fair(?:er)?|reasonable|promising|glad|appreciate[sd]?|great\s+(?:move|step|news|idea)|"
    r"good\s+(?:move|step|compromise|policy)|makes\s+sense|win[\s-]win|"
    r"upgrade|renew(?:ing)?|stay(?:ing)?\s+with|back\s+on\s+board|solves?\s+(?:our|the|my)"
    r")\b",
    re.IGNORECASE,
)
_EXTRA_OPPOSE_RE = re.compile(
    r"\b(?:"
    r"concern(?:ed|s|ing)?|worri(?:ed|es)|risk(?:s|y)?|backlash|outrage(?:d)?|"
    r"cancel(?:ling|ing|ed)?|churn(?:ing)?|switch(?:ing)?\s+(?:away|to)|"
    r"unacceptable|broken|shortfall|deficit|bottleneck|delay(?:s|ed)?|"
    r"punish(?:es|ing)?|penaliz(?:e[sd]?|ing)|alienat(?:e[sd]?|ing)|"
    r"too\s+expensive|price\s+hike|cannot\s+afford|can't\s+afford|won't\s+work|"
    r"skeptic(?:al)?|pushback|objection(?:s)?|flaw(?:ed|s)?|harmful|dangerous"
    r")\b",
    re.IGNORECASE,
)

_SEED_ORIGINS = {"initial_post", "scheduled_event", "system_seed", "injected_event"}
_TEXT_ACTION_TYPES = {
    "CREATE_POST",
    "CREATE_COMMENT",
    "QUOTE_POST",
    "REPLY",
    "COMMENT",
    "POST",
}
_STOPWORDS = {
    "about", "after", "again", "against", "their", "there", "these", "those",
    "would", "could", "should", "which", "where", "while", "being", "under",
    "still", "other", "really", "very", "just", "with", "from", "this", "that",
    "they", "them", "have", "will", "into", "over", "more", "most", "some",
    "such", "only", "also", "because", "without", "through", "between",
}


class CounterfactualError(ValueError):
    """Raised when a counterfactual branch or comparison request is invalid."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_sim_id(sim_id: Any, label: str = "simulation_id") -> str:
    if not isinstance(sim_id, str) or not _SAFE_ID_RE.fullmatch(sim_id.strip()):
        raise CounterfactualError(f"Invalid {label}")
    return sim_id.strip()


def _resolve_poster_agent_id(config: Dict[str, Any], requested: Any) -> int:
    agent_configs = config.get("agent_configs") if isinstance(config.get("agent_configs"), list) else []
    valid_ids = [
        int(c["agent_id"])
        for c in agent_configs
        if isinstance(c, dict) and isinstance(c.get("agent_id"), int) and not isinstance(c.get("agent_id"), bool)
    ]
    if requested is not None and requested != "":
        try:
            parsed = int(requested)
        except (TypeError, ValueError) as exc:
            raise CounterfactualError("poster_agent_id must be an integer") from exc
        if parsed < 0:
            raise CounterfactualError("poster_agent_id must be non-negative")
        if valid_ids and parsed not in valid_ids:
            raise CounterfactualError(f"poster_agent_id {parsed} does not exist in baseline agent_configs")
        return parsed
    return valid_ids[0] if valid_ids else 0


def _apply_assumption_overrides(config: Dict[str, Any], overrides: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    applied: Dict[str, Any] = {}
    if not overrides:
        return applied
    if not isinstance(overrides, dict):
        raise CounterfactualError("assumption_overrides must be an object")

    time_cfg = config.setdefault("time_config", {})
    if not isinstance(time_cfg, dict):
        time_cfg = {}
        config["time_config"] = time_cfg

    if "total_simulation_hours" in overrides and overrides["total_simulation_hours"] is not None:
        try:
            hours = int(overrides["total_simulation_hours"])
        except (TypeError, ValueError) as exc:
            raise CounterfactualError("total_simulation_hours must be an integer") from exc
        if hours < 1 or hours > 720:
            raise CounterfactualError("total_simulation_hours must be between 1 and 720")
        time_cfg["total_simulation_hours"] = hours
        applied["total_simulation_hours"] = hours

    if "minutes_per_round" in overrides and overrides["minutes_per_round"] is not None:
        try:
            mpr = int(overrides["minutes_per_round"])
        except (TypeError, ValueError) as exc:
            raise CounterfactualError("minutes_per_round must be an integer") from exc
        if mpr < 5 or mpr > 1440:
            raise CounterfactualError("minutes_per_round must be between 5 and 1440")
        time_cfg["minutes_per_round"] = mpr
        applied["minutes_per_round"] = mpr

    if "hot_topics" in overrides and overrides["hot_topics"] is not None:
        raw_topics = overrides["hot_topics"]
        if not isinstance(raw_topics, list):
            raise CounterfactualError("hot_topics must be a list of strings")
        clean_topics = [
            str(t).strip()[:100]
            for t in raw_topics
            if isinstance(t, str) and t.strip()
        ][:_MAX_HOT_TOPICS]
        if clean_topics:
            event_cfg = config.setdefault("event_config", {})
            existing = list(event_cfg.get("hot_topics") or [])
            merged = list(dict.fromkeys(existing + clean_topics))[:_MAX_HOT_TOPICS]
            event_cfg["hot_topics"] = merged
            applied["added_hot_topics"] = clean_topics

    return applied


def fork_simulation(
    source_simulation_id: str,
    *,
    branch_label: str,
    injected_event: str,
    trigger_round: int = 0,
    narrative_override: Optional[str] = None,
    assumption_overrides: Optional[Dict[str, Any]] = None,
    poster_agent_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Fork a baseline simulation into a new counterfactual branch while preserving
    exact persona profiles, agent configs, and base graph memory.
    """
    src_id = _validate_sim_id(source_simulation_id, "source_simulation_id")

    label = str(branch_label or "").strip()
    if not label:
        raise CounterfactualError("branch_label is required")
    if len(label) > _MAX_BRANCH_LABEL_CHARS:
        raise CounterfactualError(f"branch_label must be at most {_MAX_BRANCH_LABEL_CHARS} characters")

    event_text = str(injected_event or "").strip()
    if not event_text:
        raise CounterfactualError("injected_event is required")
    if len(event_text) > _MAX_INJECTED_EVENT_CHARS:
        raise CounterfactualError(f"injected_event must be at most {_MAX_INJECTED_EVENT_CHARS} characters")

    try:
        round_num = int(trigger_round if trigger_round is not None else 0)
    except (TypeError, ValueError) as exc:
        raise CounterfactualError("trigger_round must be a non-negative integer") from exc
    if round_num < 0 or round_num > 1000:
        raise CounterfactualError("trigger_round must be between 0 and 1000")

    narrative_text = ""
    if narrative_override is not None:
        narrative_text = str(narrative_override).strip()
        if len(narrative_text) > _MAX_NARRATIVE_CHARS:
            raise CounterfactualError(f"narrative_override must be at most {_MAX_NARRATIVE_CHARS} characters")

    manager = SimulationManager()
    source_state = manager.get_simulation(src_id)
    if not source_state:
        raise CounterfactualError(f"Baseline simulation does not exist: {src_id}")

    source_dir = manager._get_simulation_dir(src_id)
    config_path = os.path.join(source_dir, "simulation_config.json")
    has_config_file = os.path.isfile(config_path) and not os.path.islink(config_path)
    source_config = manager.get_simulation_config(src_id) if has_config_file else None
    has_agent_configs = bool(
        isinstance(source_config, dict)
        and isinstance(source_config.get("agent_configs"), list)
        and len(source_config.get("agent_configs")) > 0
    )
    has_profile_file = any(
        os.path.isfile(os.path.join(source_dir, filename))
        and not os.path.islink(os.path.join(source_dir, filename))
        for filename in _PROFILE_FILES
    )
    if not (isinstance(source_config, dict) and (has_agent_configs or has_profile_file)):
        raise CounterfactualError(
            "Prepare the baseline simulation in Step 2 before forking a counterfactual branch."
        )
    new_config = copy.deepcopy(source_config)

    chosen_poster_id = _resolve_poster_agent_id(new_config, poster_agent_id)
    applied_overrides = _apply_assumption_overrides(new_config, assumption_overrides)

    new_sim_id = f"sim_{uuid.uuid4().hex[:12]}"
    register("simulation", new_sim_id)

    parent_branch_meta = source_state.branch_metadata if isinstance(source_state.branch_metadata, dict) else {}
    root_sim_id = str(parent_branch_meta.get("root_simulation_id") or src_id)
    now = _utc_now()

    branch_metadata: Dict[str, Any] = {
        "is_counterfactual": True,
        "parent_simulation_id": src_id,
        "root_simulation_id": root_sim_id,
        "branch_label": label,
        "injected_event": event_text,
        "trigger_round": round_num,
        "poster_agent_id": chosen_poster_id,
        "assumption_overrides": applied_overrides,
        "created_at": now,
    }

    # Inject counterfactual event into runner-executable simulation_config.json.
    new_config["simulation_id"] = new_sim_id
    new_config["project_id"] = source_state.project_id
    new_config["graph_id"] = source_state.graph_id
    new_config["counterfactual"] = dict(branch_metadata)

    base_req = str(new_config.get("simulation_requirement") or "").strip()
    cf_clause = f"[Counterfactual Branch: {label}] {event_text}"
    new_config["simulation_requirement"] = f"{base_req}\n\n{cf_clause}" if base_req else cf_clause

    event_cfg = new_config.setdefault("event_config", {})
    if not isinstance(event_cfg, dict):
        event_cfg = {}
        new_config["event_config"] = event_cfg

    if round_num == 0:
        initial_posts = list(event_cfg.get("initial_posts") or [])
        initial_posts.append({
            "content": event_text,
            "poster_agent_id": chosen_poster_id,
            "poster_type": "CounterfactualIntervention",
            "counterfactual": True,
            "branch_label": label,
        })
        event_cfg["initial_posts"] = initial_posts
    else:
        scheduled_events = list(event_cfg.get("scheduled_events") or [])
        scheduled_events.append({
            "round": round_num,
            "platform": "both",
            "title": label,
            "content": event_text,
            "poster_agent_id": chosen_poster_id,
            "counterfactual": True,
        })
        event_cfg["scheduled_events"] = scheduled_events

    base_narrative = str(event_cfg.get("narrative_direction") or "").strip()
    if narrative_text:
        event_cfg["narrative_direction"] = narrative_text
    else:
        addition = f"Counterfactual intervention ({label}, round {round_num}): {event_text}"
        event_cfg["narrative_direction"] = f"{base_narrative}\n{addition}" if base_narrative else addition

    hot_topics = list(event_cfg.get("hot_topics") or [])
    if label not in hot_topics and len(hot_topics) < _MAX_HOT_TOPICS:
        hot_topics.append(label)
    event_cfg["hot_topics"] = hot_topics

    # Persist forked SimulationState (inherits persona count/selection & graph_id).
    forked_state = SimulationState(
        simulation_id=new_sim_id,
        project_id=source_state.project_id,
        graph_id=source_state.graph_id,
        enable_twitter=source_state.enable_twitter,
        enable_reddit=source_state.enable_reddit,
        status=SimulationStatus.READY,
        entities_count=source_state.entities_count,
        profiles_count=source_state.profiles_count,
        entity_types=list(source_state.entity_types or []),
        participant_selection=copy.deepcopy(source_state.participant_selection or {}),
        config_generated=True,
        config_reasoning=f"Forked from {src_id} with counterfactual event: {label}",
        current_round=0,
        twitter_status="not_started",
        reddit_status="not_started",
        created_at=now,
        updated_at=now,
        forecast_mode=source_state.forecast_mode,
        forecast_horizon=source_state.forecast_horizon,
        prediction_target=copy.deepcopy(source_state.prediction_target or {}),
        scenario_pack=source_state.scenario_pack,
        ensemble_runs=source_state.ensemble_runs,
        memory_mode=source_state.memory_mode,
        prediction_settings=copy.deepcopy(source_state.prediction_settings or {}),
        report_mode=source_state.report_mode,
        report_depth=source_state.report_depth,
        branch_metadata=branch_metadata,
    )
    manager._save_simulation_state(forked_state)

    dest_dir = manager._get_simulation_dir(new_sim_id)
    copied_profiles: List[str] = []
    for filename in _PROFILE_FILES:
        src_path = os.path.join(source_dir, filename)
        if os.path.isfile(src_path) and not os.path.islink(src_path):
            with open(src_path, "r", encoding="utf-8") as handle:
                content = handle.read()
            write_text(os.path.join(dest_dir, filename), content)
            copied_profiles.append(filename)

    write_text(
        os.path.join(dest_dir, "simulation_config.json"),
        json.dumps(new_config, ensure_ascii=False, indent=2),
    )

    logger.info(
        "Forked simulation %s -> %s (label=%r, trigger_round=%d, profiles=%s)",
        src_id,
        new_sim_id,
        label,
        round_num,
        copied_profiles,
    )
    return {
        "simulation_id": new_sim_id,
        "parent_simulation_id": src_id,
        "root_simulation_id": root_sim_id,
        "project_id": forked_state.project_id,
        "graph_id": forked_state.graph_id,
        "status": forked_state.status.value,
        "copied_profiles": copied_profiles,
        "branch_metadata": branch_metadata,
        "simulation": forked_state.to_dict(),
    }


def _latest_report_for_sim(simulation_id: str):
    try:
        return ReportManager.get_report_by_simulation(simulation_id)
    except Exception:
        return None


def _overlay_live_run_state(
    manager: SimulationManager,
    sim: SimulationState,
    *,
    actions_max_round: int = 0,
) -> Tuple[str, int]:
    """Overlay live SimulationRunner run_state status and round counts onto persisted SimulationState."""
    status = sim.status.value
    current_round = max(int(sim.current_round or 0), int(actions_max_round or 0))
    run_status_val = ""
    run_round = 0

    try:
        from .simulation_runner import SimulationRunner

        run_state = SimulationRunner.get_run_state(sim.simulation_id)
    except Exception:
        run_state = None

    if run_state is not None:
        raw_status = getattr(run_state, "runner_status", None)
        run_status_val = raw_status.value if hasattr(raw_status, "value") else str(raw_status or "")
        run_round = max(
            int(getattr(run_state, "current_round", 0) or 0),
            int(getattr(run_state, "twitter_current_round", 0) or 0),
            int(getattr(run_state, "reddit_current_round", 0) or 0),
        )
    else:
        run_state_path = os.path.join(manager._get_simulation_dir(sim.simulation_id), "run_state.json")
        if os.path.isfile(run_state_path) and not os.path.islink(run_state_path):
            try:
                with open(run_state_path, "r", encoding="utf-8") as handle:
                    disk_data = json.load(handle)
                if isinstance(disk_data, dict):
                    run_status_val = str(disk_data.get("runner_status") or "")
                    run_round = max(
                        int(disk_data.get("current_round") or 0),
                        int(disk_data.get("twitter_current_round") or 0),
                        int(disk_data.get("reddit_current_round") or 0),
                    )
            except (OSError, ValueError, TypeError):
                pass

    normalized = run_status_val.strip().lower()
    if normalized and normalized != "idle":
        if normalized in {"starting", "running"}:
            status = "running"
        elif normalized in {"stopping", "stopped"}:
            status = "stopped"
        elif normalized in {"paused", "completed", "failed"}:
            status = normalized

    return status, max(current_round, run_round)


def list_simulation_branches(simulation_id: str) -> Dict[str, Any]:
    """List lineage branches and project-sibling simulations available for comparison."""
    sim_id = _validate_sim_id(simulation_id)
    manager = SimulationManager()
    anchor = manager.get_simulation(sim_id)
    if not anchor:
        raise CounterfactualError(f"Simulation does not exist: {sim_id}")

    anchor_meta = anchor.branch_metadata if isinstance(anchor.branch_metadata, dict) else {}
    root_id = str(anchor_meta.get("root_simulation_id") or sim_id)

    all_sims = manager.list_simulations(project_id=anchor.project_id)
    lineage: List[Dict[str, Any]] = []
    siblings: List[Dict[str, Any]] = []

    for sim in all_sims:
        if not visible("simulation", sim.simulation_id):
            continue
        meta = sim.branch_metadata if isinstance(sim.branch_metadata, dict) else {}
        sim_root = str(meta.get("root_simulation_id") or sim.simulation_id)
        report = _latest_report_for_sim(sim.simulation_id)
        cfg = manager.get_simulation_config(sim.simulation_id) or {}
        effective_status, effective_round = _overlay_live_run_state(manager, sim)
        entry = {
            "simulation_id": sim.simulation_id,
            "project_id": sim.project_id,
            "graph_id": sim.graph_id,
            "status": effective_status,
            "current_round": effective_round,
            "created_at": sim.created_at,
            "branch_label": meta.get("branch_label") or ("Baseline" if sim.simulation_id == root_id else sim.simulation_id),
            "is_counterfactual": bool(meta.get("is_counterfactual")),
            "parent_simulation_id": meta.get("parent_simulation_id"),
            "root_simulation_id": sim_root,
            "injected_event": meta.get("injected_event") or "",
            "trigger_round": meta.get("trigger_round"),
            "report_id": report.report_id if report else None,
            "simulation_requirement": str(cfg.get("simulation_requirement") or "")[:240],
        }
        if sim_root == root_id or sim.simulation_id == root_id:
            lineage.append(entry)
        else:
            siblings.append(entry)

    lineage.sort(key=lambda item: (item["is_counterfactual"], item.get("created_at") or "", item["simulation_id"]))
    siblings.sort(key=lambda item: (item.get("created_at") or "", item["simulation_id"]), reverse=True)

    return {
        "anchor_simulation_id": sim_id,
        "root_simulation_id": root_id,
        "project_id": anchor.project_id,
        "branches": lineage,
        "project_simulations": lineage + siblings,
    }


def _read_simulation_actions(sim_dir: str) -> Dict[str, Any]:
    """Read actions from twitter/actions.jsonl and reddit/actions.jsonl cleanly."""
    model_actions: List[Dict[str, Any]] = []
    seed_actions: List[Dict[str, Any]] = []
    by_platform = {"twitter": 0, "reddit": 0}
    max_round = 0

    for platform in ("twitter", "reddit"):
        path = os.path.join(sim_dir, platform, "actions.jsonl")
        if not os.path.isfile(path) or os.path.islink(path):
            continue
        count = 0
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    if count >= _MAX_ACTIONS_PER_PLATFORM:
                        break
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        row = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    if row.get("event_type") in {"simulation_start", "simulation_end", "round_start", "round_end"}:
                        rnum = row.get("round") if row.get("round") is not None else row.get("round_num")
                        if isinstance(rnum, int) and rnum > max_round:
                            max_round = rnum
                        continue
                    action_type = str(row.get("action_type") or "").upper()
                    if not action_type or action_type == "DO_NOTHING":
                        continue
                    rnum = row.get("round") if row.get("round") is not None else row.get("round_num")
                    if isinstance(rnum, int) and rnum > max_round:
                        max_round = rnum
                    args = row.get("action_args") if isinstance(row.get("action_args"), dict) else {}
                    content = str(
                        args.get("quote_content")
                        or args.get("content")
                        or args.get("text")
                        or args.get("comment")
                        or args.get("body")
                        or row.get("content")
                        or ""
                    ).strip()
                    entry = {
                        "platform": platform,
                        "round": rnum if isinstance(rnum, int) else 0,
                        "agent_id": row.get("agent_id"),
                        "agent_name": str(row.get("agent_name") or f"Agent {row.get('agent_id', '?')}").strip(),
                        "action_type": action_type,
                        "content": content,
                        "origin": str(row.get("origin") or "model_action"),
                    }
                    if entry["origin"] in _SEED_ORIGINS or (entry["round"] == 0 and entry["origin"] != "model_action"):
                        seed_actions.append(entry)
                    else:
                        model_actions.append(entry)
                        by_platform[platform] += 1
                    count += 1
        except OSError as exc:
            logger.warning("Could not read %s: %s", path, exc)

    unique_agents = sorted({a["agent_name"] for a in model_actions if a.get("agent_name")})
    return {
        "model_actions": model_actions,
        "seed_actions": seed_actions,
        "model_action_count": len(model_actions),
        "seed_action_count": len(seed_actions),
        "by_platform": by_platform,
        "unique_active_participants": len(unique_agents),
        "max_round": max_round,
    }


def _score_text_stance(text: str) -> Tuple[float, float]:
    """Return (support_hits, oppose_hits) for a piece of participant text."""
    if not text:
        return 0.0, 0.0
    sup = len(_SUPPORT_LEXICAL_RE.findall(text)) * 1.2 + len(_EXTRA_SUPPORT_RE.findall(text)) * 0.8
    opp = len(_OPPOSE_LEXICAL_RE.findall(text)) * 1.2 + len(_EXTRA_OPPOSE_RE.findall(text)) * 0.8
    return sup, opp


def _classify_scores(sup: float, opp: float) -> Tuple[str, float]:
    total = sup + opp
    if total <= 0:
        return "neutral", 0.0
    score = round(max(-1.0, min(1.0, (sup - opp) / total)), 2)
    if sup > 0 and opp > 0 and abs(score) < 0.35:
        return "mixed", score
    if score >= 0.25:
        return "supportive", score
    if score <= -0.25:
        return "opposing", score
    return "mixed" if (sup > 0 and opp > 0) else "neutral", score


def _collect_agent_priors(config: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    priors: Dict[str, Dict[str, Any]] = {}
    if not isinstance(config, dict):
        return priors
    for cfg in config.get("agent_configs") or []:
        if not isinstance(cfg, dict):
            continue
        name = str(cfg.get("entity_name") or cfg.get("name") or f"Agent {cfg.get('agent_id', '?')}").strip()
        if not name:
            continue
        stance = str(cfg.get("stance") or "neutral").strip().lower()
        if stance not in {"supportive", "opposing", "mixed", "neutral"}:
            stance = "neutral"
        try:
            bias = round(max(-1.0, min(1.0, float(cfg.get("sentiment_bias", 0.0)))), 2)
        except (TypeError, ValueError):
            bias = 0.0
        priors[name.lower()] = {
            "name": name,
            "entity_type": str(cfg.get("entity_type") or "Participant"),
            "stance": stance,
            "score": bias,
        }
    return priors


def _analyze_branch_participants(
    actions_data: Dict[str, Any],
    config: Optional[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    priors = _collect_agent_priors(config)
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    display_names: Dict[str, str] = {k: v["name"] for k, v in priors.items()}

    for action in actions_data["model_actions"]:
        name = action["agent_name"]
        key = name.lower()
        display_names.setdefault(key, name)
        grouped.setdefault(key, []).append(action)

    results: Dict[str, Dict[str, Any]] = {}
    for key in sorted(set(priors.keys()) | set(grouped.keys())):
        agent_actions = grouped.get(key, [])
        text_actions = [a for a in agent_actions if a["content"] and a["action_type"] in _TEXT_ACTION_TYPES]
        sup_total = 0.0
        opp_total = 0.0
        quotes: List[Dict[str, Any]] = []
        opposing_posts: List[Dict[str, Any]] = []

        for act in text_actions:
            sup, opp = _score_text_stance(act["content"])
            sup_total += sup
            opp_total += opp
            if len(quotes) < _MAX_QUOTES_PER_AGENT:
                quotes.append({
                    "round": act["round"],
                    "platform": act["platform"],
                    "text": act["content"][:280],
                })
            if opp > sup and opp >= 0.8:
                opposing_posts.append({
                    "stakeholder": display_names[key],
                    "round": act["round"],
                    "platform": act["platform"],
                    "text": act["content"][:260],
                })

        prior = priors.get(key)
        if text_actions:
            stance, score = _classify_scores(sup_total, opp_total)
            evidence_source = "model_actions"
        elif prior:
            stance = prior["stance"]
            score = prior["score"]
            evidence_source = "config_prior"
        else:
            stance = "neutral"
            score = 0.0
            evidence_source = "model_actions"

        results[key] = {
            "name": display_names[key],
            "entity_type": prior["entity_type"] if prior else "Participant",
            "stance": stance,
            "score": score,
            "evidence_source": evidence_source,
            "action_count": len(agent_actions),
            "quotes": quotes,
            "opposing_posts": opposing_posts,
        }
    return results


def _topic_keywords(text: str) -> set[str]:
    tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]{4,}", (text or "").lower())
        if tok not in _STOPWORDS
    }
    return tokens


def _extract_objection_diff(
    baseline_participants: Dict[str, Dict[str, Any]],
    branch_participants: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """Identify resolved objections, newly emerged risks, and persistent objections."""
    base_items: List[Dict[str, Any]] = []
    branch_items: List[Dict[str, Any]] = []
    for p in baseline_participants.values():
        base_items.extend(p["opposing_posts"])
    for p in branch_participants.values():
        branch_items.extend(p["opposing_posts"])

    branch_by_stakeholder: Dict[str, List[Tuple[set[str], Dict[str, Any]]]] = {}
    for item in branch_items:
        branch_by_stakeholder.setdefault(item["stakeholder"].lower(), []).append(
            (_topic_keywords(item["text"]), item)
        )

    base_by_stakeholder: Dict[str, List[Tuple[set[str], Dict[str, Any]]]] = {}
    for item in base_items:
        base_by_stakeholder.setdefault(item["stakeholder"].lower(), []).append(
            (_topic_keywords(item["text"]), item)
        )

    resolved: List[Dict[str, Any]] = []
    persistent: List[Dict[str, Any]] = []
    new_risks: List[Dict[str, Any]] = []

    for item in base_items:
        sk = item["stakeholder"].lower()
        kw = _topic_keywords(item["text"])
        branch_p = branch_participants.get(sk)
        matched = False
        for b_kw, _b_item in branch_by_stakeholder.get(sk, []):
            if kw and b_kw and len(kw & b_kw) >= 2:
                matched = True
                break
        if matched:
            if len(persistent) < _MAX_OBJECTIONS_PER_BUCKET:
                persistent.append({
                    **item,
                    "branch_stance": branch_p["stance"] if branch_p else "unknown",
                })
        else:
            if len(resolved) < _MAX_OBJECTIONS_PER_BUCKET:
                resolved.append({
                    **item,
                    "branch_stance": branch_p["stance"] if branch_p else "unknown",
                })

    for item in branch_items:
        sk = item["stakeholder"].lower()
        kw = _topic_keywords(item["text"])
        matched = False
        for a_kw, _a_item in base_by_stakeholder.get(sk, []):
            if kw and a_kw and len(kw & a_kw) >= 2:
                matched = True
                break
        if not matched and len(new_risks) < _MAX_OBJECTIONS_PER_BUCKET:
            base_p = baseline_participants.get(sk)
            new_risks.append({
                **item,
                "baseline_stance": base_p["stance"] if base_p else "unknown",
            })

    return {
        "resolved_objections": resolved,
        "new_risks": new_risks,
        "persistent_objections": persistent,
        "counts": {
            "resolved": len(resolved),
            "new_risks": len(new_risks),
            "persistent": len(persistent),
        },
    }


def _collect_graph_provenance(storage, graph_id: Optional[str]) -> Dict[str, List[Dict[str, str]]]:
    """Index supporting graph facts by entity name (lowercased) for source citations."""
    citations: Dict[str, List[Dict[str, str]]] = {}
    if not storage or not graph_id or not visible("graph", graph_id):
        return citations
    try:
        graph_data = storage.get_graph_data(graph_id) or {}
    except Exception as exc:
        logger.warning("Skipping graph provenance lookup for %s: %s", graph_id, exc)
        return citations

    node_name_by_uuid = {
        str(n.get("uuid") or ""): str(n.get("name") or "").strip()
        for n in (graph_data.get("nodes") or [])
        if isinstance(n, dict)
    }
    for edge in graph_data.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        fact = str(edge.get("fact") or "").strip()
        if not fact:
            continue
        rel = str(edge.get("name") or edge.get("fact_type") or "RELATES_TO").strip()
        src_name = str(edge.get("source_node_name") or node_name_by_uuid.get(str(edge.get("source_node_uuid") or ""), "")).strip()
        tgt_name = str(edge.get("target_node_name") or node_name_by_uuid.get(str(edge.get("target_node_uuid") or ""), "")).strip()
        prov = edge.get("provenance") if isinstance(edge.get("provenance"), dict) else {}
        entry = {
            "relation": rel,
            "fact": fact[:280],
            "source_entity": src_name,
            "target_entity": tgt_name,
            "filename": str(prov.get("filename") or ""),
        }
        for participant_name in (src_name, tgt_name):
            if not participant_name:
                continue
            bucket = citations.setdefault(participant_name.lower(), [])
            if len(bucket) < _MAX_PROVENANCE_CITATIONS and entry not in bucket:
                bucket.append(entry)
    return citations


def _extract_forecast_metrics(report) -> Tuple[str, Dict[str, float]]:
    """Extract comparable numeric forecast probabilities/metrics from a saved Report."""
    if not report:
        return "missing", {}
    if getattr(report, "evidence_only", False):
        return "evidence_only", {}
    forecast = report.forecast if isinstance(getattr(report, "forecast", None), dict) else {}
    if not forecast or forecast.get("status") == "unavailable":
        return "unavailable", {}

    metrics: Dict[str, float] = {}
    outcomes = (
        forecast.get("probabilities")
        or forecast.get("outcomes")
        or forecast.get("headline_outcomes")
        or forecast.get("summary_table")
    )
    if isinstance(outcomes, list):
        for item in outcomes:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("outcome") or item.get("name") or "").strip()
            prob = item.get("probability")
            if prob is None:
                prob = item.get("p")
            if (
                label
                and isinstance(prob, (int, float))
                and not isinstance(prob, bool)
                and math.isfinite(float(prob))
            ):
                metrics[label] = round(float(prob), 4)
    elif isinstance(outcomes, dict):
        for label, val in outcomes.items():
            if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
                metrics[str(label)] = round(float(val), 4)

    numeric = forecast.get("numeric")
    if isinstance(numeric, dict):
        pe = numeric.get("point_estimate")
        if isinstance(pe, (int, float)) and not isinstance(pe, bool) and math.isfinite(float(pe)):
            metrics["point_estimate"] = round(float(pe), 4)

    for scalar_key in ("point_estimate", "expected_value", "confidence"):
        val = forecast.get(scalar_key)
        if (
            scalar_key not in metrics
            and isinstance(val, (int, float))
            and not isinstance(val, bool)
            and math.isfinite(float(val))
        ):
            metrics[scalar_key] = round(float(val), 4)

    return ("available" if metrics else "unavailable"), metrics


def _build_forecast_diff(baseline_report, branch_report) -> Dict[str, Any]:
    base_status, base_metrics = _extract_forecast_metrics(baseline_report)
    branch_status, branch_metrics = _extract_forecast_metrics(branch_report)

    rows: List[Dict[str, Any]] = []
    if base_status == "available" and branch_status == "available":
        for key in sorted(set(base_metrics.keys()) | set(branch_metrics.keys())):
            a_val = base_metrics.get(key)
            b_val = branch_metrics.get(key)
            delta = round(b_val - a_val, 4) if (a_val is not None and b_val is not None) else None
            rows.append({
                "metric": key,
                "baseline": a_val,
                "branch": b_val,
                "delta": delta,
            })

    return {
        "available": bool(rows),
        "baseline_report_id": baseline_report.report_id if baseline_report else None,
        "branch_report_id": branch_report.report_id if branch_report else None,
        "baseline_status": base_status,
        "branch_status": branch_status,
        "rows": rows,
    }


def _extract_config_delta(
    base_cfg: Optional[Dict[str, Any]],
    branch_cfg: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    base_ev = (base_cfg or {}).get("event_config") or {}
    branch_ev = (branch_cfg or {}).get("event_config") or {}

    base_init = {str(p.get("content") or "").strip() for p in (base_ev.get("initial_posts") or []) if isinstance(p, dict)}
    added_initial_posts = [
        str(p.get("content") or "").strip()[:280]
        for p in (branch_ev.get("initial_posts") or [])
        if isinstance(p, dict) and str(p.get("content") or "").strip() not in base_init
    ]

    base_sched = {
        (p.get("round"), str(p.get("content") or "").strip())
        for p in (base_ev.get("scheduled_events") or [])
        if isinstance(p, dict)
    }
    added_scheduled_events = [
        {
            "round": p.get("round"),
            "title": str(p.get("title") or ""),
            "content": str(p.get("content") or "").strip()[:280],
        }
        for p in (branch_ev.get("scheduled_events") or [])
        if isinstance(p, dict) and (p.get("round"), str(p.get("content") or "").strip()) not in base_sched
    ]

    base_topics = set(base_ev.get("hot_topics") or [])
    added_topics = [t for t in (branch_ev.get("hot_topics") or []) if t not in base_topics]

    return {
        "added_initial_posts": added_initial_posts,
        "added_scheduled_events": added_scheduled_events,
        "added_hot_topics": added_topics,
        "narrative_changed": (base_ev.get("narrative_direction") or "") != (branch_ev.get("narrative_direction") or ""),
    }


def compare_simulations(
    baseline_id: str,
    branch_id: str,
    *,
    storage=None,
) -> Dict[str, Any]:
    """
    Compute a deterministic Branch A (baseline) vs. Branch B (counterfactual) diff
    covering intervention changes, activity accounting, stakeholder stance shifts,
    graph provenance citations, objections resolved vs. new risks, and forecast deltas.
    """
    a_id = _validate_sim_id(baseline_id, "baseline_id")
    b_id = _validate_sim_id(branch_id, "branch_id")
    if a_id == b_id:
        raise CounterfactualError("Select two different simulations to compare")

    manager = SimulationManager()
    sim_a = manager.get_simulation(a_id)
    if not sim_a:
        raise CounterfactualError(f"Baseline simulation does not exist: {a_id}")
    sim_b = manager.get_simulation(b_id)
    if not sim_b:
        raise CounterfactualError(f"Branch simulation does not exist: {b_id}")

    cfg_a = manager.get_simulation_config(a_id)
    cfg_b = manager.get_simulation_config(b_id)

    actions_a = _read_simulation_actions(manager._get_simulation_dir(a_id))
    actions_b = _read_simulation_actions(manager._get_simulation_dir(b_id))

    participants_a = _analyze_branch_participants(actions_a, cfg_a)
    participants_b = _analyze_branch_participants(actions_b, cfg_b)

    provenance_map = _collect_graph_provenance(storage, sim_b.graph_id or sim_a.graph_id)

    all_keys = sorted(set(participants_a.keys()) | set(participants_b.keys()))
    stance_shifts: List[Dict[str, Any]] = []
    counts_a = {"supportive": 0, "opposing": 0, "mixed": 0, "neutral": 0}
    counts_b = {"supportive": 0, "opposing": 0, "mixed": 0, "neutral": 0}
    flipped_count = 0

    for key in all_keys:
        pa = participants_a.get(key)
        pb = participants_b.get(key)
        name = (pb or pa)["name"]
        entity_type = (pb or pa)["entity_type"]
        stance_a = pa["stance"] if pa else "neutral"
        stance_b = pb["stance"] if pb else "neutral"
        score_a = pa["score"] if pa else 0.0
        score_b = pb["score"] if pb else 0.0

        counts_a[stance_a] = counts_a.get(stance_a, 0) + 1
        counts_b[stance_b] = counts_b.get(stance_b, 0) + 1
        flipped = stance_a != stance_b
        if flipped:
            flipped_count += 1

        stance_shifts.append({
            "stakeholder": name,
            "entity_type": entity_type,
            "baseline_stance": stance_a,
            "branch_stance": stance_b,
            "baseline_score": score_a,
            "branch_score": score_b,
            "sentiment_delta": round(score_b - score_a, 2),
            "flipped": flipped,
            "shift_label": f"{stance_a} -> {stance_b}" if flipped else f"unchanged ({stance_a})",
            "baseline_evidence_source": pa["evidence_source"] if pa else "absent",
            "branch_evidence_source": pb["evidence_source"] if pb else "absent",
            "baseline_action_count": pa["action_count"] if pa else 0,
            "branch_action_count": pb["action_count"] if pb else 0,
            "baseline_quotes": pa["quotes"] if pa else [],
            "branch_quotes": pb["quotes"] if pb else [],
            "source_citations": provenance_map.get(key, []),
        })

    # Show flipped stakeholders with largest sentiment swing first.
    stance_shifts.sort(
        key=lambda row: (not row["flipped"], -abs(row["sentiment_delta"]), row["stakeholder"].lower())
    )

    objection_diff = _extract_objection_diff(participants_a, participants_b)
    report_a = _latest_report_for_sim(a_id)
    report_b = _latest_report_for_sim(b_id)
    forecast_diff = _build_forecast_diff(report_a, report_b)

    meta_a = sim_a.branch_metadata if isinstance(sim_a.branch_metadata, dict) else {}
    meta_b = sim_b.branch_metadata if isinstance(sim_b.branch_metadata, dict) else {}
    config_delta = _extract_config_delta(cfg_a, cfg_b)

    net_support_a = counts_a["supportive"] - counts_a["opposing"]
    net_support_b = counts_b["supportive"] - counts_b["opposing"]
    status_a, round_a = _overlay_live_run_state(manager, sim_a, actions_max_round=actions_a["max_round"])
    status_b, round_b = _overlay_live_run_state(manager, sim_b, actions_max_round=actions_b["max_round"])

    return {
        "schema_version": "crowdlens-branch-diff-v1",
        "compared_at": _utc_now(),
        "baseline": {
            "simulation_id": a_id,
            "project_id": sim_a.project_id,
            "graph_id": sim_a.graph_id,
            "label": meta_a.get("branch_label") or "Baseline",
            "status": status_a,
            "current_round": round_a,
            "report_id": report_a.report_id if report_a else None,
        },
        "branch": {
            "simulation_id": b_id,
            "project_id": sim_b.project_id,
            "graph_id": sim_b.graph_id,
            "label": meta_b.get("branch_label") or f"Branch {b_id}",
            "status": status_b,
            "current_round": round_b,
            "report_id": report_b.report_id if report_b else None,
        },
        "intervention": {
            "is_direct_fork": meta_b.get("parent_simulation_id") == a_id,
            "same_graph": bool(sim_a.graph_id and sim_a.graph_id == sim_b.graph_id),
            "branch_label": meta_b.get("branch_label") or "",
            "injected_event": meta_b.get("injected_event") or "",
            "trigger_round": meta_b.get("trigger_round"),
            "config_changes": config_delta,
        },
        "activity_diff": {
            "baseline_model_actions": actions_a["model_action_count"],
            "branch_model_actions": actions_b["model_action_count"],
            "model_action_delta": actions_b["model_action_count"] - actions_a["model_action_count"],
            "baseline_seed_inputs": actions_a["seed_action_count"],
            "branch_seed_inputs": actions_b["seed_action_count"],
            "baseline_active_participants": actions_a["unique_active_participants"],
            "branch_active_participants": actions_b["unique_active_participants"],
            "baseline_by_platform": actions_a["by_platform"],
            "branch_by_platform": actions_b["by_platform"],
        },
        "stance_summary": {
            "total_stakeholders": len(stance_shifts),
            "flipped_count": flipped_count,
            "baseline_counts": counts_a,
            "branch_counts": counts_b,
            "net_support_delta": net_support_b - net_support_a,
        },
        "stance_shifts": stance_shifts,
        "objection_diff": objection_diff,
        "forecast_diff": forecast_diff,
    }
