"""Runtime helpers for forecast-aware OASIS simulations."""

from __future__ import annotations

import json
import hashlib
import logging
import os
import random
import sqlite3
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

try:
    from camel.messages import BaseMessage
    from camel.types import OpenAIBackendRole
except Exception:  # pragma: no cover - scripts may import before camel is installed
    BaseMessage = None
    OpenAIBackendRole = None


SHORT_MEMORY_FILE = "agent_short_memory.json"
SUMMARY_MEMORY_FILE = "agent_memory_summaries.json"
MAX_MEMORY_ITEMS = 8
SUMMARY_INTERVAL_ROUNDS = 5
logger = logging.getLogger('crowdlens.forecast_memory')


def _validate_memory(data: Any, *, summary: bool) -> None:
    if not isinstance(data, dict):
        raise ValueError('Memory must be an agent mapping')
    for agent_id, entry in data.items():
        if not isinstance(agent_id, str) or not agent_id:
            raise ValueError('Memory agent IDs must be nonempty strings')
        records = [entry] if summary else entry
        if not isinstance(records, list):
            raise ValueError('Short memory must contain lists of records')
        for record in records:
            if not isinstance(record, dict):
                raise ValueError('Memory records must be objects')
            fields = ('summary', 'updated_at') if summary else ('content', 'action_type', 'platform', 'recorded_at')
            for field in fields:
                if record.get(field) is not None and not isinstance(record[field], str):
                    raise ValueError('Memory text fields must be strings')
            if 'round' in record and (type(record['round']) is not int or record['round'] < 0):
                raise ValueError('Memory round must be a nonnegative integer')


def _decode_memory(raw: bytes, *, summary: bool) -> dict:
    def reject_constant(value):
        raise ValueError('Non-finite value in memory')
    data = json.loads(raw.decode('utf-8'), parse_constant=reject_constant)
    _validate_memory(data, summary=summary)
    return data


def _preserve_invalid_memory(path: str, raw: bytes) -> bool:
    """Retain exact invalid bytes before permitting a replacement cache."""
    retained = path + '.corrupt-' + hashlib.sha256(raw).hexdigest()
    created = False
    try:
        try:
            fd = os.open(retained, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            with open(retained, 'rb') as stream:
                if stream.read() != raw:
                    raise OSError('Existing quarantine differs from damaged memory')
        else:
            created = True
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
        logger.warning('Invalid optional memory %s; original bytes preserved at %s; using empty memory', path, retained)
        return True
    except OSError as exc:
        if created:
            try:
                os.unlink(retained)
            except OSError:
                pass
        logger.warning('Optional memory preservation failed for %s (%s); replacement will not be saved', path, type(exc).__name__)
        return False


def _load_memory(path: str, *, summary: bool) -> dict:
    try:
        with open(path, 'rb') as stream:
            raw = stream.read()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        logger.warning('Optional memory read failed for %s (%s); using empty memory', path, type(exc).__name__)
        return {}
    try:
        return _decode_memory(raw, summary=summary)
    except (ValueError, UnicodeError):
        _preserve_invalid_memory(path, raw)
        return {}


def _save_memory(path: str, data: dict, *, summary: bool) -> None:
    temporary = None
    try:
        _validate_memory(data, summary=summary)
        encoded = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
        try:
            with open(path, 'rb') as stream:
                previous = stream.read()
        except FileNotFoundError:
            pass
        else:
            try:
                _decode_memory(previous, summary=summary)
            except (ValueError, UnicodeError):
                if not _preserve_invalid_memory(path, previous):
                    return
        fd, temporary = tempfile.mkstemp(prefix='.' + os.path.basename(path) + '.', suffix='.tmp', dir=os.path.dirname(path))
        with os.fdopen(fd, 'wb') as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except (OSError, ValueError, UnicodeError) as exc:
        logger.warning('Optional memory write failed for %s (%s); new memory not saved', path, type(exc).__name__)
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                logger.warning('Optional memory temporary file retained at %s', temporary)


def _memory_path(simulation_dir: str) -> str:
    return os.path.join(simulation_dir, SHORT_MEMORY_FILE)


def load_short_memory(simulation_dir: str) -> Dict[str, List[Dict[str, Any]]]:
    return _load_memory(_memory_path(simulation_dir), summary=False)


def save_short_memory(simulation_dir: str, memory: Dict[str, List[Dict[str, Any]]]) -> None:
    _save_memory(_memory_path(simulation_dir), memory, summary=False)


def _summary_path(simulation_dir: str) -> str:
    return os.path.join(simulation_dir, SUMMARY_MEMORY_FILE)


def load_memory_summaries(simulation_dir: str) -> Dict[str, Dict[str, Any]]:
    return _load_memory(_summary_path(simulation_dir), summary=True)


def save_memory_summaries(simulation_dir: str, summaries: Dict[str, Dict[str, Any]]) -> None:
    _save_memory(_summary_path(simulation_dir), summaries, summary=True)


def record_actions_to_short_memory(
    simulation_dir: str,
    platform: str,
    round_num: int,
    actions: List[Dict[str, Any]],
) -> None:
    if not actions:
        return
    memory = load_short_memory(simulation_dir)
    for action in actions:
        agent_id = str(action.get("agent_id"))
        if agent_id == "None":
            continue
        args = action.get("action_args") or {}
        content = (
            args.get("content")
            or args.get("quote_content")
            or args.get("original_content")
            or args.get("post_content")
            or args.get("query")
            or ""
        )
        item = {
            "round": round_num,
            "platform": platform,
            "action_type": action.get("action_type"),
            "content": str(content)[:500],
            "recorded_at": datetime.now().isoformat(),
        }
        memory.setdefault(agent_id, []).append(item)
        memory[agent_id] = memory[agent_id][-MAX_MEMORY_ITEMS:]
    save_short_memory(simulation_dir, memory)


def update_memory_summaries(simulation_dir: str, round_num: int) -> None:
    """Compact short-term memories every few rounds to avoid prompt bloat."""
    if round_num <= 0 or round_num % SUMMARY_INTERVAL_ROUNDS != 0:
        return
    short_memory = load_short_memory(simulation_dir)
    summaries = load_memory_summaries(simulation_dir)
    for agent_id, items in short_memory.items():
        if not items:
            continue
        recent = items[-MAX_MEMORY_ITEMS:]
        action_types = {}
        signals = []
        for item in recent:
            action_type = item.get("action_type") or "ACTION"
            action_types[action_type] = action_types.get(action_type, 0) + 1
            content = (item.get("content") or "").strip()
            if content:
                signals.append(content[:140])
        summary_text = (
            f"Recent behavior through round {round_num}: "
            + ", ".join(f"{count} {action}" for action, count in sorted(action_types.items()))
        )
        if signals:
            summary_text += ". Signals: " + " | ".join(signals[-3:])
        summaries[agent_id] = {
            "round": round_num,
            "summary": summary_text[:800],
            "updated_at": datetime.now().isoformat(),
        }
    save_memory_summaries(simulation_dir, summaries)


def _effective_total_rounds(config: Dict[str, Any]) -> Optional[int]:
    """Resolve effective total rounds from config when explicitly configured."""
    effective = (config.get("effective_settings") or {}).get("round_limit")
    if isinstance(effective, int) and not isinstance(effective, bool) and effective > 0:
        return effective
    time_config = config.get("time_config") or {}
    pred = config.get("prediction_settings") or {}
    total_hours = time_config.get("total_simulation_hours")
    minutes_per_round = time_config.get("minutes_per_round")
    duration_rounds = None
    if total_hours and minutes_per_round:
        try:
            duration_rounds = max(1, int(total_hours * 60) // max(1, int(minutes_per_round)))
        except (TypeError, ValueError):
            duration_rounds = None
    cap = pred.get("max_rounds")
    if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0:
        return min(duration_rounds, cap) if duration_rounds else cap
    return duration_rounds


def select_active_agents_for_round(
    env,
    config: Dict[str, Any],
    current_hour: int,
    round_num: int,
) -> List[Tuple[int, Any]]:
    """Choose active agents using time, activity, post/comment rates, and influence."""
    time_config = config.get("time_config", {})
    agent_configs = config.get("agent_configs", [])

    mode = config.get('prediction_settings', {}).get('activation_mode', 'stochastic')
    if mode not in ('stochastic', 'smoke_round_robin'):
        raise ValueError('unsupported_activation_mode')
    if mode == 'smoke_round_robin':
        # Explicit test schedule: exercise real agents without fabricating actions
        # or changing transport admission, round limits or the ordinary scheduler.
        ids = sorted({c['agent_id'] for c in agent_configs if type(c.get('agent_id')) is int and c['agent_id'] >= 0})
        count = min(len(ids), max(0, int(time_config.get('agents_per_hour_max', 1))))
        if not count:
            return []
        offset = (max(0, round_num) * count) % len(ids)
        return [(agent_id, env.agent_graph.get_agent(agent_id))
                for agent_id in (ids + ids)[offset:offset + count]]

    base_min = time_config.get("agents_per_hour_min", 5)
    base_max = time_config.get("agents_per_hour_max", 20)
    peak_hours = time_config.get("peak_hours", [9, 10, 11, 14, 15, 20, 21, 22])
    off_peak_hours = time_config.get("off_peak_hours", [0, 1, 2, 3, 4, 5])

    total_rounds = _effective_total_rounds(config)
    is_short_run = total_rounds is not None and total_rounds <= 6

    if is_short_run:
        # Short runs (<= 6 rounds) honor active_agents_per_round directly so awake
        # agents act in parallel instead of being choked to 1 agent/round.
        pred = config.get("prediction_settings") or {}
        effective = config.get("effective_settings") or {}
        desired = (
            pred.get("active_agents_per_round")
            or effective.get("active_agents_per_round")
            or base_max
        )
        try:
            desired_int = int(desired)
        except (TypeError, ValueError):
            desired_int = int(base_max)
        target_count = max(1, min(len(agent_configs), max(1, desired_int))) if agent_configs else 0
    else:
        if current_hour in peak_hours:
            multiplier = time_config.get("peak_activity_multiplier", 1.5)
        elif current_hour in off_peak_hours:
            multiplier = time_config.get("off_peak_activity_multiplier", 0.3)
        else:
            multiplier = 1.0
        target_count = max(1, int(random.uniform(base_min, base_max) * multiplier))

    weighted_candidates = []
    for cfg in agent_configs:
        agent_id = cfg.get("agent_id", 0)
        if current_hour not in cfg.get("active_hours", list(range(8, 23))):
            continue

        activity = float(cfg.get("activity_level", 0.5))
        posts = float(cfg.get("posts_per_hour", 0.5))
        comments = float(cfg.get("comments_per_hour", 1.0))
        influence = min(float(cfg.get("influence_weight", 1.0)), 4.0)
        response_boost = _recent_event_response_boost(config, cfg, round_num)
        activation_probability = min(
            0.98,
            activity * (0.55 + min(posts + comments, 4.0) * 0.12) * (0.8 + influence * 0.08) * response_boost,
        )
        if is_short_run or random.random() < activation_probability:
            weighted_candidates.append((agent_id, max(0.01, influence * max(activation_probability, 0.1))))

    selected_ids = _weighted_sample_without_replacement(weighted_candidates, target_count)
    active_agents = []
    for agent_id in selected_ids:
        try:
            active_agents.append((agent_id, env.agent_graph.get_agent(agent_id)))
        except Exception:
            pass
    return active_agents


def _parse_hour_set(raw_hours: Any) -> set:
    hours = set()
    for hour in (raw_hours or []):
        if isinstance(hour, bool):
            continue
        try:
            hours.add(int(hour) % 24)
        except (TypeError, ValueError):
            continue
    return hours


def resolve_simulation_start_hour(config: Dict[str, Any]) -> int:
    """Resolve the hour-of-day the simulation clock starts at.

    Picks the peak/work hour with maximum active-agent overlap (never choosing
    an off_peak_hours hour such as 04:00 AM unless every configured agent is
    exclusively active off-peak).
    """
    time_config = config.get("time_config", {})
    explicit = time_config.get("start_hour")
    if isinstance(explicit, (int, float)) and not isinstance(explicit, bool):
        return int(explicit) % 24

    off_peak_hours = _parse_hour_set(time_config.get("off_peak_hours") or [0, 1, 2, 3, 4, 5])
    peak_hours = _parse_hour_set(time_config.get("peak_hours") or [19, 20, 21, 22])
    work_hours = _parse_hour_set(time_config.get("work_hours") or list(range(9, 19)))

    overlap: Dict[int, int] = {}
    for cfg in config.get("agent_configs", []):
        agent_hours = _parse_hour_set(cfg.get("active_hours"))
        for hour in agent_hours:
            overlap[hour] = overlap.get(hour, 0) + 1

    if overlap:
        non_off_peak = [hour for hour in overlap if hour not in off_peak_hours]
        candidates = non_off_peak if non_off_peak else list(overlap.keys())
        return max(
            candidates,
            key=lambda hour: (
                overlap[hour],
                2 if hour in peak_hours else (1 if hour in work_hours else 0),
                -hour,
            ),
        )

    # Fall back to configured peak/work/morning windows outside off-peak hours.
    for key in ("peak_hours", "work_hours", "morning_hours"):
        hours = sorted(_parse_hour_set(time_config.get(key)) - off_peak_hours)
        if hours:
            return hours[0]
    for fallback in (9, 10, 14, 19, 8):
        if fallback not in off_peak_hours:
            return fallback
    return 9


def _recent_event_response_boost(config: Dict[str, Any], cfg: Dict[str, Any], round_num: int) -> float:
    events = config.get("event_config", {}).get("scheduled_events", [])
    if not events:
        return 1.0
    response_delay_min = int(cfg.get("response_delay_min", 5))
    response_delay_max = int(cfg.get("response_delay_max", 60))
    minutes_per_round = max(1, int(config.get("time_config", {}).get("minutes_per_round", 60)))
    for event in events:
        event_round = int(event.get("round") or event.get("trigger_round") or -999)
        if event_round <= round_num:
            delta_minutes = (round_num - event_round) * minutes_per_round
            if response_delay_min <= delta_minutes <= max(response_delay_max, response_delay_min):
                return 1.35
    return 1.0


def _weighted_sample_without_replacement(weighted: List[Tuple[int, float]], count: int) -> List[int]:
    pool = list(weighted)
    selected = []
    while pool and len(selected) < count:
        total = sum(weight for _, weight in pool)
        pick = random.random() * total
        running = 0.0
        chosen_idx = 0
        for idx, (_, weight) in enumerate(pool):
            running += weight
            if running >= pick:
                chosen_idx = idx
                break
        selected.append(pool.pop(chosen_idx)[0])
    return selected


def due_scheduled_events(
    config: Dict[str, Any],
    round_num: int,
    simulated_hour: int,
    platform: str,
) -> List[Dict[str, Any]]:
    events = config.get("event_config", {}).get("scheduled_events", [])
    due = []
    for event in events:
        event_round = event.get("round", event.get("trigger_round"))
        event_hour = event.get("hour", event.get("trigger_hour"))
        if event_round is not None and int(event_round) != round_num:
            continue
        if event_round is None and event_hour is not None and int(event_hour) != simulated_hour:
            continue
        if event.get("platform") and event["platform"] not in {platform, "both", "parallel"}:
            continue
        content = event.get("content") or event.get("title") or event.get("description")
        if content:
            # Surface numeric surprise/magnitude so agents react to the size of the
            # catalyst, not just its text (e.g. a CPI print vs consensus).
            numeric_bits = []
            if event.get("surprise_bps") is not None:
                numeric_bits.append(f"surprise {event['surprise_bps']:+g}bps vs consensus")
            if event.get("actual_vs_consensus") is not None:
                numeric_bits.append(f"actual vs consensus {event['actual_vs_consensus']:+g}")
            if event.get("actual") is not None:
                numeric_bits.append(f"actual={event['actual']}")
            if numeric_bits:
                content = f"{content} (" + "; ".join(numeric_bits) + ")"
            due.append(dict(event, content=content))
    return due


def inject_agent_forecast_memory(
    agent: Any,
    agent_id: int,
    config: Dict[str, Any],
    simulation_dir: str,
    platform: str,
    round_num: int,
    simulated_hour: int,
    event_context: Optional[str] = None,
) -> None:
    """Inject concise forecast and memory context into an agent before LLM action."""
    if BaseMessage is None or OpenAIBackendRole is None:
        return
    memory_mode = config.get("memory_mode") or config.get("forecast_memory_mode") or "practical"
    economy_enabled = bool((config.get("economy") or {}).get("enabled", False))
    if memory_mode in {"off", "none", "disabled"} and not economy_enabled:
        return

    agent_config = _agent_config(config, agent_id)
    forecast_context = _forecast_context(config)
    memories = [] if memory_mode in {"off", "none", "disabled"} else load_short_memory(simulation_dir).get(str(agent_id), [])[-4:]
    summary = {} if memory_mode in {"off", "none", "disabled"} else load_memory_summaries(simulation_dir).get(str(agent_id), {})
    economy_context = _economy_context(simulation_dir, agent_id) if economy_enabled else ""
    memory_lines = []
    for item in memories:
        content = item.get("content") or ""
        if content:
            memory_lines.append(f"R{item.get('round')} {item.get('action_type')}: {content[:180]}")

    stance_line = (
        f"Your stance: {agent_config.get('stance', 'neutral')}; "
        f"sentiment bias: {agent_config.get('sentiment_bias', 0)}; "
        f"influence weight: {agent_config.get('influence_weight', 1)}."
    )
    rationale = agent_config.get("stance_rationale")
    if rationale:
        stance_line += f" Why you hold this position: {rationale}"
    stance_line += " Stay in character — argue from your role and interests, not as a neutral observer."

    content = "\n".join([
        "[Forecast Runtime Context]",
        forecast_context,
        f"Current platform: {platform}; round: {round_num}; simulated hour: {simulated_hour}.",
        stance_line,
        f"Expected behavior: posts/hour={agent_config.get('posts_per_hour', 0.5)}, comments/hour={agent_config.get('comments_per_hour', 1.0)}, response delay={agent_config.get('response_delay_min', 5)}-{agent_config.get('response_delay_max', 60)} minutes.",
        "Longer memory summary: " + (summary.get("summary") or "No compacted summary yet."),
        "Short-term memory: " + (" | ".join(memory_lines) if memory_lines else "No recent actions yet."),
        economy_context,
        f"Current event shock: {event_context}" if event_context else "",
        "Act only if you can add forecast signal. Avoid generic greetings or public-relations filler.",
    ]).strip()

    try:
        message = BaseMessage.make_user_message(role_name="system", content=content)
        agent.update_memory(message=message, role=OpenAIBackendRole.SYSTEM)
    except Exception:
        pass


def _economy_context(simulation_dir: str, agent_id: int) -> str:
    """Load the canonical wallet, jobs, and events for the next social action."""
    db_path = os.path.join(simulation_dir, "economy.db")
    if not os.path.isfile(db_path):
        return ""
    try:
        with sqlite3.connect(db_path, timeout=2) as conn:
            conn.row_factory = sqlite3.Row
            identity = conn.execute(
                "SELECT economic_agent_id FROM economic_agents WHERE oasis_agent_id=?",
                (int(agent_id),),
            ).fetchone()
            if not identity:
                return ""
            economic_id = identity["economic_agent_id"]
            balance = conn.execute(
                """SELECT COALESCE(SUM(l.amount_cents), 0) AS balance
                   FROM accounts a LEFT JOIN ledger_entries l ON l.account_id=a.account_id
                   WHERE a.owner_agent_id=?""",
                (economic_id,),
            ).fetchone()["balance"]
            jobs = conn.execute(
                """SELECT title, status, wage_cents FROM jobs
                   WHERE employer_id=? OR worker_id=? ORDER BY updated_tick DESC LIMIT 3""",
                (economic_id, economic_id),
            ).fetchall()
            events = conn.execute(
                """SELECT event_type, amount_cents FROM economy_events
                   WHERE actor_id=? OR counterparty_id=? ORDER BY tick DESC, created_at DESC LIMIT 3""",
                (economic_id, economic_id),
            ).fetchall()
        job_text = "; ".join(
            f"{row['title']} ({row['status']}, {row['wage_cents']} cents)" for row in jobs
        ) or "none"
        event_text = "; ".join(
            f"{row['event_type']} ({row['amount_cents']} cents)" for row in events
        ) or "none"
        return (
            f"[Economic Twin] Canonical balance: {balance} cents. "
            f"Your jobs: {job_text}. Recent economic events: {event_text}. "
            "Keep social claims consistent with these settled facts."
        )
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return ""


def _agent_config(config: Dict[str, Any], agent_id: int) -> Dict[str, Any]:
    for cfg in config.get("agent_configs", []):
        if cfg.get("agent_id") == agent_id:
            return cfg
    return {}


def _forecast_context(config: Dict[str, Any]) -> str:
    mode = config.get("forecast_mode", "general")
    horizon = config.get("forecast_horizon", "medium_term")
    target = config.get("prediction_target") or {}
    outcomes = target.get("outcomes") or []
    lines = [
        f"Mode={mode}; horizon={horizon}.",
        f"Prediction target={target.get('question', config.get('simulation_requirement', 'future outcome'))}.",
    ]
    # Anchor agents to the real current value for quantitative (price/indicator) targets.
    variable = target.get("variable") or target.get("symbol")
    current_value = target.get("current_value")
    if variable and current_value is not None:
        lines.append(f"Current {variable}={current_value} (reason about the move over the {horizon} horizon).")
    if outcomes:
        lines.append("Outcomes=" + "; ".join(str(outcome) for outcome in outcomes))
    return " ".join(lines)
