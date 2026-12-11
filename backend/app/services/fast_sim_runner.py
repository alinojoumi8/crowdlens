"""Lightweight in-process Twitter simulation runner for fast mode.

Eliminates the ~47s OASIS/CAMEL/PyTorch subprocess cold-start for small
fast-mode Twitter runs (<= 15 agents) while writing the exact same
``twitter/actions.jsonl``, ``twitter_simulation.db`` (``user``, ``post``,
``trace``), and ``run_state.json`` artifacts consumed by monitoring,
activity accounting, diagnostics, forecasting, and report grounding.
"""

from __future__ import annotations

from .quota_io import open

import concurrent.futures
import csv
import importlib.util
import json
import os
import random
import sqlite3
import tempfile
import threading
from contextvars import copy_context
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..utils.llm_client import LLMClient
from ..utils.logger import get_logger
from .task_execution import OwnershipLost, current_attempt
from .workflow_execution import WorkflowHalt, current_scope, workflow_stage

logger = get_logger("crowdlens.fast_sim_runner")

_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
_FORECAST_RUNTIME_MODULE = None
_FORECAST_RUNTIME_LOCK = threading.Lock()

_VALID_ACTIONS = {"CREATE_POST", "QUOTE_POST", "LIKE_POST", "REPOST", "DO_NOTHING"}


def _load_forecast_runtime():
    """Load backend/scripts/forecast_runtime.py without importing oasis/torch."""
    global _FORECAST_RUNTIME_MODULE
    if _FORECAST_RUNTIME_MODULE is not None:
        return _FORECAST_RUNTIME_MODULE
    with _FORECAST_RUNTIME_LOCK:
        if _FORECAST_RUNTIME_MODULE is not None:
            return _FORECAST_RUNTIME_MODULE
        script_path = _SCRIPTS_DIR / "forecast_runtime.py"
        spec = importlib.util.spec_from_file_location("crowdlens_forecast_runtime", str(script_path))
        if spec is None or spec.loader is None:
            raise ImportError(f"Unable to load forecast_runtime from {script_path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _FORECAST_RUNTIME_MODULE = module
        return module


class _FastAgentGraph:
    """Minimal agent-graph adapter for forecast_runtime.select_active_agents_for_round."""

    def __init__(self, agents_by_id: Dict[int, Dict[str, Any]]):
        self._agents = agents_by_id

    def get_agent(self, agent_id: int) -> Dict[str, Any]:
        return self._agents[agent_id]

    def get_agents(self) -> List[Tuple[int, Dict[str, Any]]]:
        return list(self._agents.items())


class _FastEnvAdapter:
    """Minimal env wrapper exposing agent_graph for shared round selection."""

    def __init__(self, agents_by_id: Dict[int, Dict[str, Any]]):
        self.agent_graph = _FastAgentGraph(agents_by_id)


def _init_simulation_db(db_path: str, agents: Dict[int, Dict[str, Any]]) -> sqlite3.Connection:
    """Create twitter_simulation.db with OASIS-compatible user, post, and trace tables."""
    if os.path.exists(db_path):
        os.remove(db_path)

    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id INTEGER,
            user_name TEXT,
            name TEXT,
            bio TEXT,
            created_at DATETIME,
            num_followings INTEGER DEFAULT 0,
            num_followers INTEGER DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS post (
            post_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            original_post_id INTEGER,
            content TEXT DEFAULT '',
            quote_content TEXT,
            created_at DATETIME,
            num_likes INTEGER DEFAULT 0,
            num_dislikes INTEGER DEFAULT 0,
            num_shares INTEGER DEFAULT 0,
            num_reports INTEGER DEFAULT 0,
            FOREIGN KEY(user_id) REFERENCES user(user_id),
            FOREIGN KEY(original_post_id) REFERENCES post(post_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS trace (
            user_id INTEGER,
            created_at DATETIME,
            action TEXT,
            info TEXT,
            FOREIGN KEY(user_id) REFERENCES user(user_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS comment (
            comment_id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER,
            user_id INTEGER,
            content TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            num_likes INTEGER DEFAULT 0,
            num_dislikes INTEGER DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS like (
            like_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            post_id INTEGER,
            created_at DATETIME
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS follow (
            follow_id INTEGER PRIMARY KEY AUTOINCREMENT,
            follower_id INTEGER,
            followee_id INTEGER,
            created_at DATETIME
        )
        """
    )

    now = datetime.now().isoformat()
    for agent_id in sorted(agents.keys()):
        agent = agents[agent_id]
        conn.execute(
            """
            INSERT INTO user (user_id, agent_id, user_name, name, bio, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                int(agent_id),
                int(agent_id),
                agent.get("username") or f"agent_{agent_id}",
                agent.get("name") or f"Agent_{agent_id}",
                agent.get("bio") or "",
                now,
            ),
        )
    conn.commit()
    return conn


def _load_agents(simulation_dir: str, config: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """Build agent directory by combining simulation_config.json and twitter_profiles.csv."""
    agents: Dict[int, Dict[str, Any]] = {}
    for idx, cfg in enumerate(config.get("agent_configs") or []):
        raw_id = cfg.get("agent_id", idx)
        try:
            agent_id = int(raw_id)
        except (TypeError, ValueError):
            agent_id = idx
        name = str(cfg.get("entity_name") or f"Agent_{agent_id}")
        agents[agent_id] = {
            "agent_id": agent_id,
            "name": name,
            "username": f"agent_{agent_id}",
            "bio": str(cfg.get("entity_type") or ""),
            "persona": f"{name} ({cfg.get('entity_type') or 'Participant'}).",
            "stance": str(cfg.get("stance") or "neutral"),
            "stance_rationale": str(cfg.get("stance_rationale") or ""),
            "sentiment_bias": float(cfg.get("sentiment_bias", 0.0) or 0.0),
            "influence_weight": float(cfg.get("influence_weight", 1.0) or 1.0),
        }

    csv_path = os.path.join(simulation_dir, "twitter_profiles.csv")
    if os.path.exists(csv_path):
        try:
            with open(csv_path, "r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                for row_idx, row in enumerate(reader):
                    try:
                        agent_id = int(row.get("user_id", row_idx))
                    except (TypeError, ValueError):
                        agent_id = row_idx
                    entry = agents.setdefault(
                        agent_id,
                        {
                            "agent_id": agent_id,
                            "name": row.get("name") or f"Agent_{agent_id}",
                            "username": row.get("username") or f"agent_{agent_id}",
                            "bio": row.get("description") or "",
                            "persona": row.get("user_char") or "",
                            "stance": "neutral",
                            "stance_rationale": "",
                            "sentiment_bias": 0.0,
                            "influence_weight": 1.0,
                        },
                    )
                    if row.get("name"):
                        entry["name"] = row["name"]
                    if row.get("username"):
                        entry["username"] = row["username"]
                    if row.get("description"):
                        entry["bio"] = row["description"]
                    if row.get("user_char"):
                        entry["persona"] = row["user_char"]
        except Exception as exc:
            logger.warning("Failed to read twitter_profiles.csv (%s); using agent_configs", exc)

    return agents


def _append_jsonl(log_path: str, entry: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _write_run_state_atomic(sim_dir: str, payload: Dict[str, Any]) -> None:
    state_file = os.path.join(sim_dir, "run_state.json")
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=sim_dir,
            prefix=".run_state.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, state_file)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)


def _resolve_poster_agent_id(item: Dict[str, Any], agents: Dict[int, Dict[str, Any]]) -> int:
    """Safely resolve poster_agent_id with entity-name lookup fallback."""
    raw_id = item.get("poster_agent_id")
    if raw_id is not None and not isinstance(raw_id, bool):
        try:
            parsed = int(raw_id)
            if parsed in agents:
                return parsed
        except (TypeError, ValueError):
            pass

    candidates = []
    for key in ("poster_name", "entity_name", "author_name"):
        val = str(item.get(key) or "").strip().lower()
        if val:
            candidates.append(val)
    if isinstance(raw_id, str) and raw_id.strip():
        candidates.append(raw_id.strip().lower())

    for candidate in candidates:
        for aid, agent in agents.items():
            if str(agent.get("name") or "").strip().lower() == candidate:
                return aid
            if str(agent.get("username") or "").strip().lower() == candidate:
                return aid

    if agents:
        return next(iter(agents.keys()))
    return 0


def _sync_state_json_status(
    simulation_dir: str,
    status_value: str,
    *,
    current_round: Optional[int] = None,
    error: Optional[str] = None,
) -> None:
    """Sync state.json in simulation_dir when FastTwitterSimRunner reaches a terminal state."""
    state_file = os.path.join(simulation_dir, "state.json")
    if not os.path.exists(state_file):
        return
    try:
        with open(state_file, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        data["status"] = status_value
        if current_round is not None:
            data["current_round"] = max(int(data.get("current_round") or 0), int(current_round))
        if status_value == "failed" and error:
            data["error"] = error
        elif status_value in ("completed", "stopped"):
            data["error"] = None
        data["updated_at"] = datetime.now().isoformat()
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=simulation_dir,
                prefix=".state.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temp_path = handle.name
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, state_file)
        finally:
            if temp_path and os.path.exists(temp_path):
                os.unlink(temp_path)
    except Exception as exc:
        logger.warning("FastSim failed to sync state.json in %s: %s", simulation_dir, exc)


def _elapsed_hours(completed_round: int, minutes_per_round: int) -> float:
    raw = (completed_round * max(1, int(minutes_per_round))) / 60.0
    return int(raw) if raw.is_integer() else round(raw, 2)


class FastTwitterSimRunner:
    """Lightweight in-process Twitter simulation runner backed directly by LLMClient."""

    def __init__(
        self,
        simulation_dir: str,
        config: Dict[str, Any],
        *,
        llm_client: Optional[LLMClient] = None,
        max_rounds: Optional[int] = None,
        state: Any = None,
        save_state: Optional[Callable[[Any], None]] = None,
        graph_updater: Any = None,
        stop_event: Optional[threading.Event] = None,
        max_workers: int = 8,
    ):
        self.simulation_dir = simulation_dir
        self.config = config
        self.llm_client = llm_client
        self.max_rounds = max_rounds
        self.state = state
        self.save_state = save_state
        self.graph_updater = graph_updater
        self.stop_event = stop_event or threading.Event()
        self.max_workers = max(1, int(max_workers or 8))
        self.actions_log_path = os.path.join(simulation_dir, "twitter", "actions.jsonl")
        self.db_path = os.path.join(simulation_dir, "twitter_simulation.db")
        self.main_log_path = os.path.join(simulation_dir, "simulation.log")
        self._runtime = _load_forecast_runtime()
        self._posts_by_id: Dict[int, Dict[str, Any]] = {}
        self._recent_feed: List[Dict[str, Any]] = []

    def _get_llm(self) -> LLMClient:
        if self.llm_client is None:
            self.llm_client = LLMClient(task='simulation')
        return self.llm_client

    def _log_line(self, message: str) -> None:
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} - INFO - [FastSim] {message}\n"
        try:
            with open(self.main_log_path, "a", encoding="utf-8") as handle:
                handle.write(line)
        except Exception:
            pass

    def _insert_post(
        self,
        conn: sqlite3.Connection,
        agent_id: int,
        author_name: str,
        content: str,
        *,
        original_post_id: Optional[int] = None,
        quote_content: Optional[str] = None,
    ) -> int:
        now = datetime.now().isoformat()
        cursor = conn.execute(
            """
            INSERT INTO post (user_id, original_post_id, content, quote_content, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (int(agent_id), original_post_id, content, quote_content, now),
        )
        post_id = int(cursor.lastrowid)
        conn.commit()
        record = {
            "post_id": post_id,
            "agent_id": int(agent_id),
            "author_name": author_name,
            "content": quote_content or content,
            "original_post_id": original_post_id,
        }
        self._posts_by_id[post_id] = record
        self._recent_feed.append(record)
        self._recent_feed = self._recent_feed[-12:]
        return post_id

    def _insert_trace(
        self,
        conn: sqlite3.Connection,
        agent_id: int,
        action: str,
        info: Dict[str, Any],
    ) -> int:
        now = datetime.now().isoformat()
        cursor = conn.execute(
            "INSERT INTO trace (user_id, created_at, action, info) VALUES (?, ?, ?, ?)",
            (int(agent_id), now, action, json.dumps(info, ensure_ascii=False)),
        )
        trace_id = int(cursor.lastrowid)
        conn.commit()
        return trace_id

    def _record_action_event(
        self,
        *,
        round_num: int,
        agent_id: int,
        agent_name: str,
        action_type: str,
        action_args: Dict[str, Any],
        origin: str,
        trace_id: Optional[int] = None,
        success: bool = True,
        result: Optional[str] = None,
    ) -> Dict[str, Any]:
        timestamp = datetime.now().isoformat()
        entry = {
            "round": round_num,
            "timestamp": timestamp,
            "agent_id": int(agent_id),
            "agent_name": agent_name,
            "action_type": action_type,
            "action_args": action_args,
            "result": result,
            "success": success,
            "origin": origin,
            "trace_id": trace_id,
        }
        _append_jsonl(self.actions_log_path, entry)

        if self.state is not None:
            from .simulation_runner import AgentAction

            self.state.add_action(
                AgentAction(
                    round_num=round_num,
                    timestamp=timestamp,
                    platform="twitter",
                    agent_id=int(agent_id),
                    agent_name=agent_name,
                    action_type=action_type,
                    action_args=action_args,
                    result=result,
                    success=success,
                    origin=origin,
                    trace_id=trace_id,
                )
            )
            if round_num > self.state.current_round:
                self.state.current_round = round_num

        if self.graph_updater is not None:
            try:
                self.graph_updater.add_activity_from_dict(entry, "twitter")
            except Exception as exc:
                logger.warning("FastSim graph memory update skipped: %s", exc)

        return entry

    def _persist_state(self) -> None:
        if self.state is None:
            return
        if self.save_state is not None:
            self.save_state(self.state)
        else:
            _write_run_state_atomic(self.simulation_dir, self.state.to_detail_dict())

    def _check_control_boundaries(self) -> None:
        if self.stop_event.is_set():
            return
        scope = current_scope()
        if scope and scope.workflow_id:
            scope.checkpoint()
        owner = current_attempt()
        if owner:
            with owner.runtime.gate():
                owner.runtime.validate(owner)

    @workflow_stage("simulation")
    def _decide_agent_action(
        self,
        agent: Dict[str, Any],
        round_num: int,
        simulated_hour: int,
        feed_snapshot: List[Dict[str, Any]],
        event_context: Optional[str],
        short_memories: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        target = self.config.get("prediction_target") or {}
        question = target.get("question") or self.config.get("simulation_requirement") or "the forecast topic"
        outcomes = target.get("outcomes") or []

        feed_lines = [
            f"[post_id={item['post_id']}] {item['author_name']}: {item['content'][:280]}"
            for item in feed_snapshot[-6:]
        ]
        feed_text = "\n".join(feed_lines) if feed_lines else "(No posts yet.)"

        memory_lines = [
            f"R{m.get('round')} {m.get('action_type')}: {str(m.get('content') or '')[:140]}"
            for m in short_memories[-3:]
            if m.get("content")
        ]
        memory_text = " | ".join(memory_lines) if memory_lines else "None yet."

        system_prompt = (
            f"You are simulating {agent['name']} on a public discourse feed.\n"
            f"Persona: {str(agent.get('persona') or '')[:1400]}\n"
            f"Stance: {agent.get('stance', 'neutral')} (sentiment_bias={agent.get('sentiment_bias', 0.0)}). "
            + (f"Rationale: {agent['stance_rationale']} " if agent.get("stance_rationale") else "")
            + "Stay strictly in character. Ground every claim in the provided context and feed; "
            "never invent statistics or generic greetings. Return ONLY valid JSON."
        )

        user_prompt = (
            f"Forecast question: {question}\n"
            + (f"Candidate outcomes: {'; '.join(str(o) for o in outcomes)}\n" if outcomes else "")
            + f"Round {round_num} (simulated hour {simulated_hour:02d}:00).\n"
            + (f"New event this round: {event_context}\n" if event_context else "")
            + f"Your recent actions: {memory_text}\n"
            + f"Recent feed:\n{feed_text}\n\n"
            + "Choose ONE action for this round and return JSON:\n"
            + '{"action": "CREATE_POST" | "QUOTE_POST" | "LIKE_POST" | "REPOST" | "DO_NOTHING", '
            + '"content": "concise 1-3 sentence grounded statement if CREATE_POST or QUOTE_POST", '
            + '"target_post_id": <integer post_id from recent feed if QUOTE_POST/LIKE_POST/REPOST, else null>}'
        )

        llm = self._get_llm()
        return llm.chat_json(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.6,
            max_tokens=1536,
            disable_reasoning=True,
        )

    def _apply_decision(
        self,
        conn: sqlite3.Connection,
        agent: Dict[str, Any],
        round_num: int,
        decision: Optional[Dict[str, Any]],
        error: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        agent_id = int(agent["agent_id"])
        agent_name = str(agent["name"])

        if error or not isinstance(decision, dict):
            return self._record_action_event(
                round_num=round_num,
                agent_id=agent_id,
                agent_name=agent_name,
                action_type="DO_NOTHING",
                action_args={},
                origin="model_action",
                trace_id=self._insert_trace(conn, agent_id, "do_nothing", {"error": error or "invalid_decision"}),
                success=False,
                result=error or "invalid_decision",
            )

        raw_action = str(decision.get("action") or decision.get("action_type") or "CREATE_POST").strip().upper()
        if raw_action not in _VALID_ACTIONS:
            raw_action = "CREATE_POST" if str(decision.get("content") or "").strip() else "DO_NOTHING"

        content = str(decision.get("content") or decision.get("quote_content") or "").strip()
        target_post_id = decision.get("target_post_id")
        try:
            target_post_id = int(target_post_id) if target_post_id is not None else None
        except (TypeError, ValueError):
            target_post_id = None

        if raw_action == "QUOTE_POST":
            target_post = self._posts_by_id.get(target_post_id) if target_post_id is not None else None
            if not content:
                raw_action = "DO_NOTHING"
            elif target_post is None:
                raw_action = "CREATE_POST"
            else:
                new_post_id = self._insert_post(
                    conn,
                    agent_id,
                    agent_name,
                    target_post["content"],
                    original_post_id=target_post["post_id"],
                    quote_content=content,
                )
                conn.execute("UPDATE post SET num_shares = num_shares + 1 WHERE post_id = ?", (target_post["post_id"],))
                conn.commit()
                trace_info = {"quoted_id": target_post["post_id"], "new_post_id": new_post_id, "quote_content": content}
                trace_id = self._insert_trace(conn, agent_id, "quote_post", trace_info)
                return self._record_action_event(
                    round_num=round_num,
                    agent_id=agent_id,
                    agent_name=agent_name,
                    action_type="QUOTE_POST",
                    action_args={
                        "quoted_id": target_post["post_id"],
                        "new_post_id": new_post_id,
                        "quote_content": content,
                        "original_content": target_post["content"],
                        "original_author_name": target_post["author_name"],
                    },
                    origin="model_action",
                    trace_id=trace_id,
                    success=True,
                )

        if raw_action == "CREATE_POST":
            if not content:
                raw_action = "DO_NOTHING"
            else:
                post_id = self._insert_post(conn, agent_id, agent_name, content)
                trace_id = self._insert_trace(conn, agent_id, "create_post", {"content": content, "post_id": post_id})
                return self._record_action_event(
                    round_num=round_num,
                    agent_id=agent_id,
                    agent_name=agent_name,
                    action_type="CREATE_POST",
                    action_args={"content": content, "post_id": post_id},
                    origin="model_action",
                    trace_id=trace_id,
                    success=True,
                )

        if raw_action == "LIKE_POST":
            target_post = self._posts_by_id.get(target_post_id) if target_post_id is not None else None
            if target_post is None:
                raw_action = "DO_NOTHING"
            else:
                now = datetime.now().isoformat()
                cur = conn.execute(
                    "INSERT INTO like (user_id, post_id, created_at) VALUES (?, ?, ?)",
                    (agent_id, target_post["post_id"], now),
                )
                like_id = int(cur.lastrowid)
                conn.execute("UPDATE post SET num_likes = num_likes + 1 WHERE post_id = ?", (target_post["post_id"],))
                conn.commit()
                trace_id = self._insert_trace(
                    conn,
                    agent_id,
                    "like_post",
                    {"post_id": target_post["post_id"], "like_id": like_id},
                )
                return self._record_action_event(
                    round_num=round_num,
                    agent_id=agent_id,
                    agent_name=agent_name,
                    action_type="LIKE_POST",
                    action_args={
                        "post_id": target_post["post_id"],
                        "like_id": like_id,
                        "post_content": target_post["content"],
                        "post_author_name": target_post["author_name"],
                    },
                    origin="model_action",
                    trace_id=trace_id,
                    success=True,
                )

        if raw_action == "REPOST":
            target_post = self._posts_by_id.get(target_post_id) if target_post_id is not None else None
            if target_post is None:
                raw_action = "DO_NOTHING"
            else:
                new_post_id = self._insert_post(
                    conn,
                    agent_id,
                    agent_name,
                    target_post["content"],
                    original_post_id=target_post["post_id"],
                )
                conn.execute("UPDATE post SET num_shares = num_shares + 1 WHERE post_id = ?", (target_post["post_id"],))
                conn.commit()
                trace_id = self._insert_trace(conn, agent_id, "repost", {"new_post_id": new_post_id})
                return self._record_action_event(
                    round_num=round_num,
                    agent_id=agent_id,
                    agent_name=agent_name,
                    action_type="REPOST",
                    action_args={
                        "new_post_id": new_post_id,
                        "original_content": target_post["content"],
                        "original_author_name": target_post["author_name"],
                    },
                    origin="model_action",
                    trace_id=trace_id,
                    success=True,
                )

        trace_id = self._insert_trace(conn, agent_id, "do_nothing", {})
        return self._record_action_event(
            round_num=round_num,
            agent_id=agent_id,
            agent_name=agent_name,
            action_type="DO_NOTHING",
            action_args={},
            origin="model_action",
            trace_id=trace_id,
            success=True,
        )

    def run(self) -> Dict[str, Any]:
        """Execute the full fast Twitter simulation in-process and persist all artifacts."""
        if self.config.get("seed") is not None:
            try:
                random.seed(int(self.config["seed"]))
            except (TypeError, ValueError):
                random.seed(str(self.config["seed"]))

        os.makedirs(os.path.dirname(self.actions_log_path), exist_ok=True)
        # Fresh run log files
        with open(self.actions_log_path, "w", encoding="utf-8") as handle:
            handle.write("")
        with open(self.main_log_path, "w", encoding="utf-8") as handle:
            handle.write("")

        agents = _load_agents(self.simulation_dir, self.config)
        env = _FastEnvAdapter(agents)

        time_config = self.config.get("time_config") or {}
        total_hours = int(time_config.get("total_simulation_hours", 24) or 24)
        minutes_per_round = max(1, int(time_config.get("minutes_per_round", 60) or 60))
        total_rounds = max(1, (total_hours * 60) // minutes_per_round)
        if self.max_rounds is not None and self.max_rounds > 0:
            total_rounds = min(total_rounds, int(self.max_rounds))

        effective_config = dict(self.config)
        effective_settings = dict(effective_config.get("effective_settings") or {})
        effective_settings["round_limit"] = total_rounds
        effective_config["effective_settings"] = effective_settings

        conn = _init_simulation_db(self.db_path, agents)
        total_actions = 0
        completed_rounds = 0

        try:
            self._log_line(
                f"Starting in-process fast Twitter simulation: agents={len(agents)}, rounds={total_rounds}"
            )
            _append_jsonl(
                self.actions_log_path,
                {
                    "timestamp": datetime.now().isoformat(),
                    "event_type": "simulation_start",
                    "platform": "twitter",
                    "total_rounds": total_rounds,
                    "agents_count": len(agents),
                },
            )

            # Round 0: initial posts
            _append_jsonl(
                self.actions_log_path,
                {
                    "round": 0,
                    "timestamp": datetime.now().isoformat(),
                    "event_type": "round_start",
                    "simulated_hour": 0,
                },
            )
            initial_count = 0
            for post in (self.config.get("event_config") or {}).get("initial_posts") or []:
                agent_id = _resolve_poster_agent_id(post, agents)
                agent = agents.get(agent_id, {"agent_id": agent_id, "name": f"Agent_{agent_id}"})
                content = str(post.get("content") or "").strip()
                if not content:
                    continue
                post_id = self._insert_post(conn, agent_id, agent["name"], content)
                trace_id = self._insert_trace(conn, agent_id, "create_post", {"content": content, "post_id": post_id})
                self._record_action_event(
                    round_num=0,
                    agent_id=agent_id,
                    agent_name=agent["name"],
                    action_type="CREATE_POST",
                    action_args={"content": content, "post_id": post_id},
                    origin="initial_post",
                    trace_id=trace_id,
                    success=True,
                )
                initial_count += 1
                total_actions += 1

            _append_jsonl(
                self.actions_log_path,
                {
                    "round": 0,
                    "timestamp": datetime.now().isoformat(),
                    "event_type": "round_end",
                    "actions_count": initial_count,
                    "simulated_hours": 0,
                },
            )
            self._persist_state()

            start_hour = self._runtime.resolve_simulation_start_hour(effective_config)
            start_minutes = start_hour * 60

            for round_idx in range(total_rounds):
                if self.stop_event.is_set():
                    self._log_line(f"Stop requested before round {round_idx + 1}")
                    break
                self._check_control_boundaries()

                round_num = round_idx + 1
                simulated_minutes = start_minutes + round_idx * minutes_per_round
                simulated_hour = (simulated_minutes // 60) % 24

                event_context = None
                scheduled_events = self._runtime.due_scheduled_events(
                    effective_config, round_num, simulated_hour, "twitter"
                )
                if scheduled_events:
                    event_context_parts: List[str] = []
                    for event in scheduled_events:
                        agent_id = _resolve_poster_agent_id(event, agents)
                        agent = agents.get(agent_id, {"agent_id": agent_id, "name": f"Agent_{agent_id}"})
                        content = str(event.get("content") or "").strip()
                        if not content:
                            continue
                        event_context_parts.append(f"{event.get('title', 'Scheduled event')}: {content}")
                        self._record_action_event(
                            round_num=round_num,
                            agent_id=agent_id,
                            agent_name=agent["name"],
                            action_type="SCHEDULED_EVENT",
                            action_args={
                                "content": content,
                                "event_type": event.get("event_type"),
                                "title": event.get("title"),
                            },
                            origin="scheduled_event",
                            success=True,
                        )
                        post_id = self._insert_post(conn, agent_id, agent["name"], content)
                        trace_id = self._insert_trace(
                            conn, agent_id, "create_post", {"content": content, "post_id": post_id}
                        )
                        self._record_action_event(
                            round_num=round_num,
                            agent_id=agent_id,
                            agent_name=agent["name"],
                            action_type="CREATE_POST",
                            action_args={"content": content, "post_id": post_id},
                            origin="scheduled_event",
                            trace_id=trace_id,
                            success=True,
                        )
                        total_actions += 1
                    if event_context_parts:
                        event_context = " | ".join(event_context_parts)

                _append_jsonl(
                    self.actions_log_path,
                    {
                        "round": round_num,
                        "timestamp": datetime.now().isoformat(),
                        "event_type": "round_start",
                        "simulated_hour": simulated_hour,
                    },
                )

                active_agents = self._runtime.select_active_agents_for_round(
                    env, effective_config, simulated_hour, round_idx
                )
                round_action_count = 0
                round_recorded_actions: List[Dict[str, Any]] = []

                if active_agents:
                    memory_mode = str(
                        self.config.get("memory_mode")
                        or self.config.get("forecast_memory_mode")
                        or "practical"
                    ).lower()
                    short_mem_all = (
                        {}
                        if memory_mode in {"off", "none", "disabled"}
                        else self._runtime.load_short_memory(self.simulation_dir)
                    )
                    feed_snapshot = list(self._recent_feed)
                    workers = max(1, min(self.max_workers, len(active_agents)))
                    decisions: Dict[int, Tuple[Optional[Dict[str, Any]], Optional[str]]] = {}

                    executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
                    halted = False
                    try:
                        future_to_agent = {
                            executor.submit(
                                copy_context().run,
                                self._decide_agent_action,
                                agent_obj,
                                round_num,
                                simulated_hour,
                                feed_snapshot,
                                event_context,
                                short_mem_all.get(str(agent_id), []),
                            ): (agent_id, agent_obj)
                            for agent_id, agent_obj in active_agents
                        }
                        for future in concurrent.futures.as_completed(future_to_agent):
                            agent_id, _ = future_to_agent[future]
                            try:
                                decisions[agent_id] = (future.result(), None)
                            except (OwnershipLost, WorkflowHalt):
                                halted = True
                                raise
                            except Exception as exc:
                                logger.warning("FastSim agent %s failed in round %s: %s", agent_id, round_num, exc)
                                decisions[agent_id] = (None, str(exc))
                    finally:
                        executor.shutdown(wait=not halted, cancel_futures=halted)

                    # Persist SQLite + JSONL in deterministic activation order
                    for agent_id, agent_obj in active_agents:
                        decision, err = decisions.get(agent_id, (None, "missing_decision"))
                        entry = self._apply_decision(conn, agent_obj, round_num, decision, error=err)
                        if entry is not None:
                            round_recorded_actions.append(entry)
                            round_action_count += 1
                            total_actions += 1

                if round_recorded_actions:
                    self._runtime.record_actions_to_short_memory(
                        self.simulation_dir, "twitter", round_num, round_recorded_actions
                    )
                self._runtime.update_memory_summaries(self.simulation_dir, round_num)

                elapsed_hrs = _elapsed_hours(round_num, minutes_per_round)
                _append_jsonl(
                    self.actions_log_path,
                    {
                        "round": round_num,
                        "timestamp": datetime.now().isoformat(),
                        "event_type": "round_end",
                        "actions_count": round_action_count,
                        "simulated_hours": elapsed_hrs,
                    },
                )
                completed_rounds = round_num

                if self.state is not None:
                    self.state.twitter_current_round = max(self.state.twitter_current_round, round_num)
                    self.state.current_round = max(self.state.current_round, round_num)
                    self.state.twitter_simulated_hours = max(self.state.twitter_simulated_hours, elapsed_hrs)
                    self.state.simulated_hours = max(self.state.simulated_hours, elapsed_hrs)
                    self._persist_state()

                self._log_line(
                    f"Round {round_num}/{total_rounds} ({simulated_hour:02d}:00) complete: {round_action_count} actions"
                )

            if not self.stop_event.is_set():
                _append_jsonl(
                    self.actions_log_path,
                    {
                        "timestamp": datetime.now().isoformat(),
                        "event_type": "simulation_end",
                        "platform": "twitter",
                        "total_rounds": total_rounds,
                        "total_actions": total_actions,
                    },
                )
                if self.state is not None:
                    from .simulation_runner import RunnerStatus

                    self.state.twitter_completed = True
                    self.state.twitter_running = False
                    self.state.runner_status = RunnerStatus.COMPLETED
                    self.state.completed_at = datetime.now().isoformat()
                    self._persist_state()
                self._check_control_boundaries()
                _sync_state_json_status(
                    self.simulation_dir,
                    "completed",
                    current_round=completed_rounds,
                )
                self._log_line(
                    f"Completed in-process fast Twitter simulation: rounds={total_rounds}, actions={total_actions}"
                )
            else:
                if self.state is not None:
                    from .simulation_runner import RunnerStatus

                    if self.state.runner_status != RunnerStatus.COMPLETED:
                        self.state.twitter_running = False
                        self.state.runner_status = RunnerStatus.STOPPED
                        self.state.completed_at = self.state.completed_at or datetime.now().isoformat()
                        self._persist_state()
                self._check_control_boundaries()
                _sync_state_json_status(
                    self.simulation_dir,
                    "stopped",
                    current_round=completed_rounds,
                )

            return {
                "completed_rounds": completed_rounds,
                "total_rounds": total_rounds,
                "total_actions": total_actions,
                "stopped": self.stop_event.is_set(),
                "db_path": self.db_path,
                "actions_log_path": self.actions_log_path,
            }
        except OwnershipLost:
            raise
        except Exception as exc:
            try:
                self._check_control_boundaries()
            except OwnershipLost:
                raise exc
            _sync_state_json_status(
                self.simulation_dir,
                "failed",
                current_round=completed_rounds,
                error=str(exc),
            )
            raise
        finally:
            conn.close()


def run_fast_twitter_simulation(
    simulation_dir: str,
    config: Dict[str, Any],
    *,
    llm_client: Optional[LLMClient] = None,
    max_rounds: Optional[int] = None,
    state: Any = None,
    save_state: Optional[Callable[[Any], None]] = None,
    graph_updater: Any = None,
    stop_event: Optional[threading.Event] = None,
    max_workers: int = 8,
) -> Dict[str, Any]:
    """Convenience entry point to run the in-process fast Twitter simulation."""
    runner = FastTwitterSimRunner(
        simulation_dir=simulation_dir,
        config=config,
        llm_client=llm_client,
        max_rounds=max_rounds,
        state=state,
        save_state=save_state,
        graph_updater=graph_updater,
        stop_event=stop_event,
        max_workers=max_workers,
    )
    return runner.run()
