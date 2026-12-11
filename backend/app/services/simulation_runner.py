"""
OASIS Simulation Runner
Run simulations in the background and record actions for each Agent, supporting real-time status monitoring
"""

from .quota_io import open

from ..services.workspace import owned, require, register, visible, maintenance, child_environment

import os
import re
import sys
import json
import time
import asyncio
import threading
import subprocess
import signal
import atexit
import tempfile
import uuid
from contextvars import copy_context
from functools import wraps
from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Dict, Any, List, Optional, Union
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from queue import Queue

if TYPE_CHECKING:
    from ..storage.neo4j_storage import GraphStorage

from ..config import Config
from ..utils.logger import get_logger
from ..utils.timing import PhaseTimer, wall_clock_timing
from .graph_memory_updater import GraphMemoryManager
from .simulation_ipc import SimulationIPCClient, CommandType, IPCResponse
from .economy import normalize_economy_settings
from .workflow_execution import current_scope, WorkflowHalt, without_execution_scope
from .task_execution import current_attempt, OwnershipLost, run_state_write, recovery_context


def runner_state_gate(function):
    """Serialize local lifecycle mutations with workflow cancellation/publication."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        from ..models.task import TaskManager
        with TaskManager().runtime.gate():
            return function(*args, **kwargs)
    return wrapped


def owned_run_start(function):
    @wraps(function)
    def wrapped(cls, simulation_id, *args, **kwargs):
        from ..models.task import TaskManager, TaskStatus
        tasks = TaskManager()
        with tasks.runtime.gate():
            scope = current_scope()
            if not scope or not scope.workflow_id or current_attempt():
                return function(cls, simulation_id, *args, **kwargs)
            existing = cls.get_run_state(simulation_id)
            if existing and existing.runner_status in {RunnerStatus.RUNNING, RunnerStatus.STARTING, RunnerStatus.PAUSED}:
                raise ValueError(f'Simulation already running: {simulation_id}')
            scope.ledger.require_scheduling(scope.workflow_id, scope.epoch)
            task_id = tasks.create_task('simulation_run', metadata={'simulation_id': simulation_id},
                resources=[{'key': 'simulation-runtime:' + simulation_id, 'root': cls.RUN_STATE_DIR}])
            attempt = tasks.attempt(task_id)
            with attempt.bind():
                tasks.update_task(task_id, status=TaskStatus.PROCESSING, message='Simulation running')
                try:
                    return function(cls, simulation_id, *args, **kwargs)
                except BaseException as exc:
                    tasks.fail_task(task_id, exc.reason if isinstance(exc, WorkflowHalt) else 'simulation_start_failed')
                    raise
    return wrapped

logger = get_logger('crowdlens.simulation_runner')

# Flag whether cleanup function is registered
_cleanup_registered = False

# Platform detection
IS_WINDOWS = sys.platform == 'win32'


class RunnerStatus(str, Enum):
    """Runner status"""
    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class AgentAction:
    """Agent action record"""
    round_num: int
    timestamp: str
    platform: str  # twitter / reddit
    agent_id: int
    agent_name: str
    action_type: str  # CREATE_POST, LIKE_POST, etc.
    action_args: Dict[str, Any] = field(default_factory=dict)
    result: Optional[str] = None
    success: bool = True
    origin: str = 'unknown'
    trace_id: Optional[int] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "round_num": self.round_num,
            "timestamp": self.timestamp,
            "platform": self.platform,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "action_type": self.action_type,
            "action_args": self.action_args,
            "result": self.result,
            "success": self.success,
            "origin": self.origin,
            "trace_id": self.trace_id,
        }


@dataclass
class RoundSummary:
    """Round summary"""
    round_num: int
    start_time: str
    end_time: Optional[str] = None
    simulated_hour: int = 0
    twitter_actions: int = 0
    reddit_actions: int = 0
    active_agents: List[int] = field(default_factory=list)
    actions: List[AgentAction] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "round_num": self.round_num,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "simulated_hour": self.simulated_hour,
            "twitter_actions": self.twitter_actions,
            "reddit_actions": self.reddit_actions,
            "active_agents": self.active_agents,
            "actions_count": len(self.actions),
            "actions": [a.to_dict() for a in self.actions],
        }


@dataclass
class SimulationRunState:
    """Simulation run state (real-time)"""
    simulation_id: str
    runner_status: RunnerStatus = RunnerStatus.IDLE

    # Progress information
    current_round: int = 0
    total_rounds: int = 0
    simulated_hours: float = 0
    total_simulation_hours: int = 0
    minutes_per_round: int = 30

    # Per-platform independent rounds and simulated time (for dual-platform parallel display)
    twitter_current_round: int = 0
    reddit_current_round: int = 0
    twitter_simulated_hours: float = 0
    reddit_simulated_hours: float = 0

    # Platform status
    twitter_running: bool = False
    reddit_running: bool = False
    twitter_actions_count: int = 0
    reddit_actions_count: int = 0

    # Platform completion status (detected via simulation_end events in actions.jsonl)
    twitter_completed: bool = False
    reddit_completed: bool = False

    # Round summary
    rounds: List[RoundSummary] = field(default_factory=list)

    # Recent actions (for frontend real-time display)
    recent_actions: List[AgentAction] = field(default_factory=list)
    max_recent_actions: int = 50

    # Timestamps
    started_at: Optional[str] = None
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    completed_at: Optional[str] = None

    # Error message
    error: Optional[str] = None

    # Process ID (for stopping)
    process_pid: Optional[int] = None
    process_identity: Optional[Dict[str, Any]] = None
    timing: Dict[str, Any] = field(default_factory=dict)
    execution: Dict[str, Any] = field(default_factory=dict)
    
    def add_action(self, action: AgentAction):
        """Add action to recent actions list"""
        self.recent_actions.insert(0, action)
        if len(self.recent_actions) > self.max_recent_actions:
            self.recent_actions = self.recent_actions[:self.max_recent_actions]
        
        if action.platform == "twitter":
            self.twitter_actions_count += 1
        else:
            self.reddit_actions_count += 1
        
        self.updated_at = datetime.now().isoformat()
    
    def to_dict(self) -> Dict[str, Any]:
        timing = dict(self.timing or {})
        if self.started_at:
            timing["run"] = wall_clock_timing(
                "run",
                self.started_at,
                self.completed_at,
                status=self.runner_status.value,
            )

        return {
            "simulation_id": self.simulation_id,
            "runner_status": self.runner_status.value,
            "current_round": self.current_round,
            "total_rounds": self.total_rounds,
            "simulated_hours": self.simulated_hours,
            "total_simulation_hours": self.total_simulation_hours,
            "minutes_per_round": self.minutes_per_round,
            "progress_percent": round(self.current_round / max(self.total_rounds, 1) * 100, 1),
            # Per-platform independent rounds and time
            "twitter_current_round": self.twitter_current_round,
            "reddit_current_round": self.reddit_current_round,
            "twitter_simulated_hours": self.twitter_simulated_hours,
            "reddit_simulated_hours": self.reddit_simulated_hours,
            "twitter_running": self.twitter_running,
            "reddit_running": self.reddit_running,
            "twitter_completed": self.twitter_completed,
            "reddit_completed": self.reddit_completed,
            "twitter_actions_count": self.twitter_actions_count,
            "reddit_actions_count": self.reddit_actions_count,
            "total_actions_count": self.twitter_actions_count + self.reddit_actions_count,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
            "error": self.error,
            "process_pid": self.process_pid,
            "process_identity": self.process_identity,
            "execution": self.execution,
            "timing": timing,
        }

    def to_detail_dict(self) -> Dict[str, Any]:
        """Details with recent actions"""
        result = self.to_dict()
        result["recent_actions"] = [a.to_dict() for a in self.recent_actions]
        result["rounds_count"] = len(self.rounds)
        return result


class SimulationRunner:
    """
    Simulation Runner
    
    Responsible for:
    1. Running OASIS simulations in background processes
    2. Parsing run logs and recording actions for each Agent
    3. Providing real-time status query interfaces
    4. Supporting pause/stop/resume operations
    """
    
    # Storage directory for run state
    RUN_STATE_DIR = os.path.join(
        os.path.dirname(__file__),
        '../../uploads/simulations'
    )
    
    # Script directory
    SCRIPTS_DIR = os.path.join(
        os.path.dirname(__file__),
        '../../scripts'
    )
    
    # In-memory run state
    _run_states: Dict[str, SimulationRunState] = {}
    _processes: Dict[str, subprocess.Popen] = {}
    _fast_stop_events: Dict[str, threading.Event] = {}
    _action_queues: Dict[str, Queue] = {}
    _monitor_threads: Dict[str, threading.Thread] = {}
    _stdout_files: Dict[str, Any] = {}  # Store stdout file handles
    _stderr_files: Dict[str, Any] = {}  # Store stderr file handles
    _repository = None

    @staticmethod
    def _resolve_runtime_mode(config: Dict[str, Any]) -> str:
        pred = config.get("prediction_settings") or {}
        return str(config.get("runtime_mode") or pred.get("runtime_mode") or "").strip().lower()

    @staticmethod
    def _resolve_report_depth(config: Dict[str, Any]) -> str:
        pred = config.get("prediction_settings") or {}
        return str(config.get("report_depth") or pred.get("report_depth") or "").strip().lower()

    @classmethod
    def _effective_runtime_mode(
        cls,
        config: Dict[str, Any],
        runtime_mode: Optional[str] = None,
    ) -> str:
        explicit = str(runtime_mode or "").strip().lower()
        return explicit or cls._resolve_runtime_mode(config)

    @classmethod
    def _should_use_no_wait(
        cls,
        config: Dict[str, Any],
        runtime_mode: Optional[str] = None,
    ) -> bool:
        if config.get("disable_interviews"):
            return True
        effective_mode = cls._effective_runtime_mode(config, runtime_mode)
        if effective_mode == "fast":
            return True
        if effective_mode:
            return False
        return cls._resolve_report_depth(config) == "fast"

    @classmethod
    def _should_use_fast_runner(
        cls,
        config: Dict[str, Any],
        platform: str,
        runtime_mode: Optional[str] = None,
    ) -> bool:
        agent_count = len(config.get("agent_configs") or [])
        economy_enabled = bool((config.get("economy") or {}).get("enabled", False))
        effective_mode = cls._effective_runtime_mode(config, runtime_mode)
        if effective_mode == "fast":
            is_fast = True
        elif effective_mode:
            is_fast = False
        else:
            is_fast = cls._resolve_report_depth(config) == "fast"
        return (
            is_fast
            and platform == "twitter"
            and 0 < agent_count <= 15
            and not economy_enabled
        )

    @classmethod
    def configure_repository(cls, repository) -> None:
        cls._repository = repository
    
    # Graph memory update configuration
    _graph_memory_enabled: Dict[str, bool] = {}  # simulation_id -> enabled
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def get_run_state(cls, simulation_id: str) -> Optional[SimulationRunState]:
        """Get run state"""
        if simulation_id in cls._run_states:
            cached = cls._run_states[simulation_id]
            persisted = cls._repository.get_simulation_run(simulation_id) if cls._repository else None
            if persisted and persisted != cached.to_detail_dict():
                cls._run_states.pop(simulation_id, None)
            else:
                return cached
        
        # Try to load from file
        state = cls._load_run_state(simulation_id)
        if state:
            cls._run_states[simulation_id] = state
        return state
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def _load_run_state(cls, simulation_id: str) -> Optional[SimulationRunState]:
        """Load run state from file"""
        try:
            data = (
                cls._repository.get_simulation_run(simulation_id)
                if cls._repository is not None
                else None
            )
            if data is None:
                state_file = os.path.join(cls.RUN_STATE_DIR, simulation_id, "run_state.json")
                if not os.path.exists(state_file):
                    return None
                with open(state_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)

            state = cls._state_from_dict(simulation_id, data)
            return state
        except Exception as e:
            logger.error(f"Failed to load run state: {str(e)}")
            return None

    @classmethod
    @owned('simulation', 'simulation_id')
    def _state_from_dict(cls, simulation_id: str, data: Dict[str, Any]) -> SimulationRunState:
        state = SimulationRunState(
                simulation_id=data.get("simulation_id") or simulation_id,
                runner_status=RunnerStatus(data.get("runner_status", "idle")),
                current_round=data.get("current_round", 0),
                total_rounds=data.get("total_rounds", 0),
                simulated_hours=data.get("simulated_hours", 0),
                total_simulation_hours=data.get("total_simulation_hours", 0),
                minutes_per_round=data.get("minutes_per_round", 30),
                # Per-platform independent rounds and time
                twitter_current_round=data.get("twitter_current_round", 0),
                reddit_current_round=data.get("reddit_current_round", 0),
                twitter_simulated_hours=data.get("twitter_simulated_hours", 0),
                reddit_simulated_hours=data.get("reddit_simulated_hours", 0),
                twitter_running=data.get("twitter_running", False),
                reddit_running=data.get("reddit_running", False),
                twitter_completed=data.get("twitter_completed", False),
                reddit_completed=data.get("reddit_completed", False),
                twitter_actions_count=data.get("twitter_actions_count", 0),
                reddit_actions_count=data.get("reddit_actions_count", 0),
                started_at=data.get("started_at"),
                updated_at=data.get("updated_at", datetime.now().isoformat()),
                completed_at=data.get("completed_at"),
                execution=data.get('execution') or {},
                error=data.get("error"),
                process_pid=data.get("process_pid"),
                process_identity=data.get("process_identity"),
                timing=data.get("timing", {}),
        )

        for action_data in data.get("recent_actions", []):
            state.recent_actions.append(AgentAction(
                round_num=action_data.get("round_num", 0),
                timestamp=action_data.get("timestamp", ""),
                platform=action_data.get("platform", ""),
                agent_id=action_data.get("agent_id", 0),
                agent_name=action_data.get("agent_name", ""),
                action_type=action_data.get("action_type", ""),
                action_args=action_data.get("action_args", {}),
                origin=action_data.get("origin", "unknown"), trace_id=action_data.get("trace_id"),
                result=action_data.get("result"),
                success=action_data.get("success", True),
            ))
        return state
    
    @classmethod
    @run_state_write
    def _save_run_state(cls, state: SimulationRunState):
        """Save run state to file"""
        sim_dir = os.path.join(cls.RUN_STATE_DIR, state.simulation_id)
        os.makedirs(sim_dir, exist_ok=True)
        state_file = os.path.join(sim_dir, "run_state.json")
        
        data = state.to_detail_dict()

        if cls._repository is not None:
            cls._repository.put_simulation_run(data)

        # IPC and older installations still read this file. Write it atomically
        # so a crash cannot leave a partially serialized compatibility mirror.
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode='w',
                encoding='utf-8',
                dir=sim_dir,
                prefix='.run_state.',
                suffix='.tmp',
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
        
        cls._run_states[state.simulation_id] = state

    @classmethod
    def _sync_simulation_state(cls, run_state: SimulationRunState) -> None:
        """Sync SimulationManager's state.json when a run finishes, stops, or fails."""
        from .simulation_manager import SimulationManager, SimulationStatus
        from .quota_io import remediation

        status_map = {
            RunnerStatus.COMPLETED: SimulationStatus.COMPLETED,
            RunnerStatus.FAILED: SimulationStatus.FAILED,
            RunnerStatus.STOPPED: SimulationStatus.STOPPED,
        }
        target_status = status_map.get(run_state.runner_status)
        if target_status is None:
            return

        sim_id = run_state.simulation_id
        updated = False
        same_dir = (
            os.path.abspath(SimulationManager.SIMULATION_DATA_DIR)
            == os.path.abspath(cls.RUN_STATE_DIR)
        )
        if same_dir:
            try:
                with without_execution_scope(), remediation():
                    manager = SimulationManager()
                    sim_state = manager.get_simulation(sim_id)
                    if sim_state is not None:
                        sim_state.status = target_status
                        if run_state.current_round:
                            sim_state.current_round = max(sim_state.current_round, run_state.current_round)
                        if target_status == SimulationStatus.FAILED and run_state.error:
                            sim_state.error = run_state.error
                        elif target_status in (SimulationStatus.COMPLETED, SimulationStatus.STOPPED):
                            sim_state.error = None
                        manager._save_simulation_state(sim_state)
                        updated = True
            except Exception as exc:
                logger.debug("SimulationManager state.json sync skipped for %s: %s", sim_id, exc)

        state_file = os.path.join(cls.RUN_STATE_DIR, sim_id, "state.json")
        if not updated and os.path.exists(state_file):
            try:
                with without_execution_scope(), remediation():
                    with open(state_file, "r", encoding="utf-8") as handle:
                        data = json.load(handle)
                    data["status"] = target_status.value
                    if run_state.current_round:
                        data["current_round"] = max(int(data.get("current_round") or 0), run_state.current_round)
                    if target_status == SimulationStatus.FAILED and run_state.error:
                        data["error"] = run_state.error
                    elif target_status in (SimulationStatus.COMPLETED, SimulationStatus.STOPPED):
                        data["error"] = None
                    data["updated_at"] = datetime.now().isoformat()
                    temp_path = None
                    try:
                        with tempfile.NamedTemporaryFile(
                            mode="w",
                            encoding="utf-8",
                            dir=os.path.dirname(state_file),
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
                logger.warning("Failed to sync state.json for %s: %s", sim_id, exc)

    @classmethod
    def reconcile_persisted_runs(cls) -> Dict[str, int]:
        """Verify process birth identity; PID existence is only an unknown owner."""
        from ..utils.process_identity import process_identity
        from ..models.task import TaskManager
        from .task_execution import TaskBusy
        def save_recovery(state, observed_payload):
            # All cooperating publishers share this gate. Do not overwrite a
            # newer completed record or a resource still owned by an active task.
            with TaskManager().runtime.gate():
                if cls._repository.get_simulation_run(state.simulation_id) != observed_payload:
                    return False
                try:
                    cls._save_run_state(state)
                except TaskBusy:
                    return False
                return True
        result = {"checked": 0, "alive": 0, "interrupted": 0, "unknown": 0}
        if cls._repository is None:
            return result
        for payload in cls._repository.list_simulation_runs():
            if payload.get("runner_status") not in {
                RunnerStatus.STARTING.value, RunnerStatus.RUNNING.value,
                RunnerStatus.PAUSED.value, RunnerStatus.STOPPING.value,
            }:
                continue
            result["checked"] += 1
            try:
                pid = int(payload.get("process_pid") or 0)
                if isinstance(payload.get("process_pid"), bool): pid = 0
            except (ValueError, TypeError):
                pid = 0
            present = False
            if pid > 0:
                try:
                    os.kill(pid, 0)
                    present = True
                except ProcessLookupError:
                    pass
                except OSError:
                    present = True  # Permission/inspection failure is not proof of death.
            observed = process_identity(pid) if present else None
            recorded = payload.get('process_identity')
            if present and observed and recorded == observed:
                result['alive'] += 1
                continue
            state = cls._state_from_dict(payload['simulation_id'], payload)
            state.execution = {**(state.execution or {}), 'restart_recovery': {
                'recorded_pid': payload.get('process_pid'), 'recorded_identity': recorded,
                'observed_identity': observed,
                'reason': 'ownership_unknown' if present and (not observed or not recorded) else 'process_missing_or_replaced',
            }}
            if present and (not observed or not recorded):
                state.error = 'Simulation process ownership is unknown after restart; verify the actual worker before stopping or retrying. A PID alone is not ownership.'
                save_recovery(state, payload)
                result['unknown'] += 1
                continue
            state.runner_status = RunnerStatus.STOPPED
            state.twitter_running = False
            state.reddit_running = False
            state.process_pid = None
            state.process_identity = None
            state.completed_at = datetime.now().isoformat()
            state.updated_at = state.completed_at
            state.error = 'Simulation interrupted during backend restart; recorded process is missing or its birth identity changed'
            if save_recovery(state, payload):
                result['interrupted'] += 1
            else:
                result['unknown'] += 1
        return result

    @classmethod
    @owned_run_start
    @owned('simulation', 'simulation_id')
    def start_simulation(
        cls,
        simulation_id: str,
        platform: str = "parallel",  # twitter / reddit / parallel
        max_rounds: int = None,  # Maximum simulation rounds (optional, for truncating long simulations)
        enable_graph_memory_update: bool = False,  # Whether to update activities to the graph
        graph_id: str = None,  # Graph ID (required when enabling graph updates)
        storage: 'GraphStorage' = None,  # GraphStorage instance (required if enable_graph_memory_update)
        scenario_id: str = None,
        seed: Union[int, str, None] = None,
        memory_mode: str = None,
        economy: Optional[Dict[str, Any]] = None,
        runtime_mode: Optional[str] = None,
    ) -> SimulationRunState:
        """
        Start simulation

        Args:
            simulation_id: Simulation ID
            platform: Platform to run (twitter/reddit/parallel)
            max_rounds: Maximum simulation rounds (optional, for truncating long simulations)
            enable_graph_memory_update: Whether to dynamically update Agent activities to the graph
            graph_id: Graph ID (required when enabling graph updates)

        Returns:
            SimulationRunState
        """
        startup_timing = PhaseTimer("simulation_start", metadata={
            "simulation_id": simulation_id,
            "platform": platform,
            "max_rounds": max_rounds,
            "scenario_id": scenario_id,
            "memory_mode": memory_mode,
            "runtime_mode": runtime_mode,
            "economy_enabled": bool((economy or {}).get("enabled", False)),
        })

        # Check if already running
        existing = cls.get_run_state(simulation_id)
        if existing and existing.runner_status in [RunnerStatus.RUNNING, RunnerStatus.STARTING]:
            raise ValueError(f"Simulation already running: {simulation_id}")
        
        # Load simulation config
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        config_path = os.path.join(sim_dir, "simulation_config.json")
        
        with startup_timing.time("load_config", label="Load simulation config"):
            if not os.path.exists(config_path):
                raise ValueError(f"Simulation config does not exist, call /prepare endpoint first")

            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)

        with startup_timing.time("apply_overrides", label="Apply run overrides"):
            config_changed = False
            if scenario_id:
                config["active_scenario_id"] = scenario_id
                config_changed = True
            if seed is not None:
                try:
                    config["seed"] = int(seed)
                except (TypeError, ValueError):
                    config["seed"] = str(seed)
                config_changed = True
            if memory_mode:
                config["memory_mode"] = memory_mode
                config_changed = True
            normalized_runtime_mode = str(runtime_mode or "").strip().lower() or None
            if normalized_runtime_mode:
                config["runtime_mode"] = normalized_runtime_mode
                config_changed = True
            config["economy"] = normalize_economy_settings(
                economy or {"enabled": False},
                minutes_per_round=config.get("time_config", {}).get("minutes_per_round", 60),
            )
            config_changed = True
            if config_changed:
                with open(config_path, 'w', encoding='utf-8') as f:
                    json.dump(config, f, ensure_ascii=False, indent=2)
        
        # Initialize run state
        time_config = config.get("time_config", {})
        total_hours = time_config.get("total_simulation_hours", 72)
        minutes_per_round = time_config.get("minutes_per_round", 30)
        total_rounds = int(total_hours * 60 / minutes_per_round)
        
        # If max_rounds specified, truncate
        if max_rounds is not None and max_rounds > 0:
            original_rounds = total_rounds
            total_rounds = min(total_rounds, max_rounds)
            if total_rounds < original_rounds:
                logger.info(f"Rounds truncated: {original_rounds} -> {total_rounds} (max_rounds={max_rounds})")
        
        with startup_timing.time("initialize_run_state", label="Initialize run state"):
            state = SimulationRunState(
                simulation_id=simulation_id,
                runner_status=RunnerStatus.STARTING,
                total_rounds=total_rounds,
                total_simulation_hours=total_hours,
                minutes_per_round=minutes_per_round,
                started_at=datetime.now().isoformat(),
            )
            state.timing = {**(state.timing or {}), "startup": startup_timing.snapshot()}
            scope, owner = current_scope(), current_attempt()
            state.execution = dict(run_id=uuid.uuid4().hex,
                workflow_id=scope.workflow_id if scope else None, workflow_epoch=scope.epoch if scope else None,
                task_id=owner.task_id if owner else None, attempt_id=owner.attempt_id if owner else None)
        
        cls._save_run_state(state)
        
        # If graph memory update enabled, create updater
        with startup_timing.time("graph_memory_setup", label="Configure graph memory"):
            if enable_graph_memory_update:
                if not graph_id:
                    raise ValueError("Must provide graph_id when enabling graph memory update")

                try:
                    if not storage:
                        raise ValueError("Must provide storage (GraphStorage) when enabling graph memory update")
                    GraphMemoryManager.create_updater(simulation_id, graph_id, storage)
                    cls._graph_memory_enabled[simulation_id] = True
                    logger.info(f"Graph memory update enabled: simulation_id={simulation_id}, graph_id={graph_id}")
                except Exception as e:
                    logger.error(f"Failed to create graph memory updater: {e}")
                    cls._graph_memory_enabled[simulation_id] = False
            else:
                cls._graph_memory_enabled[simulation_id] = False
        
        # Fast in-process runner path for fast-mode Twitter runs with <= 15 agents
        if cls._should_use_fast_runner(config, platform, runtime_mode=normalized_runtime_mode):
            try:
                return cls._start_fast_simulation(
                    simulation_id=simulation_id,
                    sim_dir=sim_dir,
                    config=config,
                    state=state,
                    total_rounds=total_rounds,
                    startup_timing=startup_timing,
                )
            except Exception as fast_exc:
                logger.warning(
                    "Fast in-process runner initialization failed for %s (%s); falling back to OASIS subprocess",
                    simulation_id,
                    fast_exc,
                )

        # Determine which script to run (scripts located in backend/scripts/ directory)
        with startup_timing.time("select_script", label="Select simulation script"):
            # The shared worker emits the structured action/round events consumed
            # by the monitor, including when only one platform is enabled.
            script_name = "run_parallel_simulation.py"
            if platform == "twitter":
                state.twitter_running = True
            elif platform == "reddit":
                state.reddit_running = True
            else:
                state.twitter_running = True
                state.reddit_running = True

            script_path = os.path.join(cls.SCRIPTS_DIR, script_name)

            if not os.path.exists(script_path):
                raise ValueError(f"Script does not exist: {script_path}")
        
        # Create action queue
        action_queue = Queue()
        cls._action_queues[simulation_id] = action_queue
        
        # Start simulation process
        try:
            # Build run command with full paths
            # New log structure:
            #   twitter/actions.jsonl - Twitter action log
            #   reddit/actions.jsonl  - Reddit action log
            #   simulation.log        - Main process log
            
            cmd = [
                sys.executable,  # Python interpreter
                script_path,
                "--config", config_path,  # Use full config file path
            ]
            if platform in {"twitter", "reddit"}:
                cmd.append("--" + platform + "-only")
            
            # If max_rounds specified, add to command-line arguments
            if total_rounds > 0:
                cmd.extend(["--max-rounds", str(total_rounds)])

            if cls._should_use_no_wait(config, runtime_mode=normalized_runtime_mode):
                cmd.append("--no-wait")
            
            # Create main log file to avoid stdout/stderr pipe buffer overflow
            main_log_path = os.path.join(sim_dir, "simulation.log")
            from .quota_io import ledger_for_workspace
            quota_ledger, _ = ledger_for_workspace()
            main_log_file = None if quota_ledger else open(main_log_path, 'w', encoding='utf-8')
            
            # Set subprocess environment variables to ensure UTF-8 encoding on Windows
            # This fixes third-party libraries (like OASIS) not specifying encoding when reading files
            env = os.environ.copy()
            env.update(child_environment())
            scope = current_scope()
            if scope and scope.workflow_id:
                env.update(scope.child_env())
            if quota_ledger:
                from pathlib import Path
                bootstrap = Path(__file__).resolve().parents[2] / 'scripts' / 'quota_runner.py'
                cmd.insert(1, str(bootstrap))
                env['CROWDLENS_QUOTA_DB'] = quota_ledger.path
                env['PYTHONDONTWRITEBYTECODE'] = '1'
            env['CROWDLENS_RUN_ID'] = state.execution['run_id']
            owner = current_attempt()
            state.execution = dict(run_id=env['CROWDLENS_RUN_ID'],
                workflow_id=scope.workflow_id if scope else None, workflow_epoch=scope.epoch if scope else None,
                task_id=owner.task_id if owner else None, attempt_id=owner.attempt_id if owner else None)
            env['PYTHONUTF8'] = '1'  # Python 3.7+ support, make all open() use UTF-8 by default
            env['PYTHONIOENCODING'] = 'utf-8'  # Ensure stdout/stderr use UTF-8
            
            # Set working directory to simulation directory (database files etc. will be generated here)
            # Use start_new_session=True to create new process group, ensuring all child processes can be terminated via os.killpg
            with startup_timing.time("launch_process", label="Launch simulation process"):
                process = subprocess.Popen(
                    cmd,
                    cwd=sim_dir,
                    stdout=subprocess.PIPE if quota_ledger else main_log_file,
                    stderr=subprocess.STDOUT,  # stderr also written to same file
                    text=not bool(quota_ledger),
                    encoding=None if quota_ledger else 'utf-8',
                    bufsize=0 if quota_ledger else 1,
                    env=env,  # Pass environment variables with UTF-8 settings
                    start_new_session=True,  # Create new process group, ensure all related processes terminate when server closes
                )
            
            # Save file handle for later closing
            if main_log_file is not None:
                cls._stdout_files[simulation_id] = main_log_file
            if quota_ledger:
                from .quota_subprocess import capture_stdout
                output_context = copy_context()
                output_thread = threading.Thread(target=lambda: output_context.run(capture_stdout, process, main_log_path), daemon=True)
                process._crowdlens_output_thread = output_thread
                output_thread.start()
            cls._stderr_files[simulation_id] = None  # No longer need separate stderr
            
            from ..utils.process_identity import process_identity
            state.process_pid = process.pid
            state.process_identity = process_identity(process.pid)
            state.runner_status = RunnerStatus.RUNNING
            state.timing = {
                **(state.timing or {}),
                "startup": startup_timing.complete(metadata={"process_pid": process.pid}),
            }
            cls._processes[simulation_id] = process
            cls._save_run_state(state)
            
            # Start monitoring thread
            context = copy_context()
            def monitor():
                cls._monitor_simulation(simulation_id, process, state)
            if owner and owner.runtime.get(owner.task_id)['task_type'] == 'simulation_run':
                def owned_monitor():
                    from ..models.task import TaskManager
                    with owner.runtime.watch_child(owner, process):
                        monitor()
                    tasks = TaskManager()
                    persisted = cls.get_run_state(simulation_id)
                    completed = (
                        state.runner_status == RunnerStatus.COMPLETED
                        or (persisted is not None and persisted.runner_status == RunnerStatus.COMPLETED)
                    )
                    if completed:
                        tasks.complete_task(owner.task_id, {'simulation_id': simulation_id})
                    else:
                        tasks.fail_task(owner.task_id, state.error or state.runner_status.value)
                monitor_thread = owner.runtime.start(owner, owned_monitor, name='simulation-monitor')
            else:
                monitor_thread = threading.Thread(target=lambda: context.run(monitor), daemon=True)
                monitor_thread.start()
            cls._monitor_threads[simulation_id] = monitor_thread
            
            logger.info(f"Simulation started successfully: {simulation_id}, pid={process.pid}, platform={platform}")
            
        except WorkflowHalt as exc:
            from .quota_io import remediation
            launched = locals().get('process')
            if launched is not None:
                cls._terminate_process(launched, simulation_id)
            state.runner_status = RunnerStatus.FAILED
            state.error = exc.reason
            with without_execution_scope(), remediation():
                cls._save_run_state(state)
            raise
        except Exception as e:
            state.runner_status = RunnerStatus.FAILED
            state.error = str(e)
            state.timing = {**(state.timing or {}), "startup": startup_timing.fail(str(e))}
            cls._save_run_state(state)
            raise
        
        return state

    @classmethod
    def _start_fast_simulation(
        cls,
        simulation_id: str,
        sim_dir: str,
        config: Dict[str, Any],
        state: SimulationRunState,
        total_rounds: int,
        startup_timing: PhaseTimer,
    ) -> SimulationRunState:
        """Run a lightweight in-process Twitter simulation in a background thread."""
        from .fast_sim_runner import run_fast_twitter_simulation

        stop_event = threading.Event()
        cls._fast_stop_events[simulation_id] = stop_event
        cls._action_queues[simulation_id] = Queue()

        state.twitter_running = True
        state.reddit_running = False
        state.runner_status = RunnerStatus.RUNNING
        state.execution = {**(state.execution or {}), "runner_engine": "fast_in_process"}
        state.timing = {
            **(state.timing or {}),
            "startup": startup_timing.complete(metadata={"runner_engine": "fast_in_process"}),
        }
        cls._save_run_state(state)

        graph_updater = (
            GraphMemoryManager.get_updater(simulation_id)
            if cls._graph_memory_enabled.get(simulation_id, False)
            else None
        )
        owner = current_attempt()
        context = copy_context()

        def run_in_process():
            from ..models.task import TaskManager
            try:
                run_fast_twitter_simulation(
                    simulation_dir=sim_dir,
                    config=config,
                    max_rounds=total_rounds,
                    state=state,
                    save_state=cls._save_run_state,
                    graph_updater=graph_updater,
                    stop_event=stop_event,
                )
                with TaskManager().runtime.gate():
                    if stop_event.is_set() and state.runner_status != RunnerStatus.COMPLETED:
                        state.runner_status = RunnerStatus.STOPPED
                        state.twitter_running = False
                        state.completed_at = state.completed_at or datetime.now().isoformat()
                        cls._save_run_state(state)
                    cls._sync_simulation_state(state)
            except WorkflowHalt as exc:
                from .quota_io import remediation
                with without_execution_scope(), remediation():
                    if state.runner_status != RunnerStatus.COMPLETED:
                        state.runner_status = RunnerStatus.FAILED
                        state.error = exc.reason
                        state.twitter_running = False
                    cls._save_run_state(state)
                    cls._sync_simulation_state(state)
            except OwnershipLost:
                return
            except Exception as exc:
                logger.error(f"Fast in-process simulation failed: {simulation_id}, error={exc}")
                with TaskManager().runtime.gate():
                    if state.runner_status != RunnerStatus.COMPLETED:
                        state.runner_status = RunnerStatus.FAILED
                        state.error = str(exc)
                        state.twitter_running = False
                        cls._save_run_state(state)
                    cls._sync_simulation_state(state)
            finally:
                if cls._graph_memory_enabled.get(simulation_id, False):
                    try:
                        GraphMemoryManager.stop_updater(
                            simulation_id, drain=state.runner_status == RunnerStatus.COMPLETED
                        )
                    except Exception as exc:
                        logger.error(f"Failed to stop graph memory updater: {exc}")
                    cls._graph_memory_enabled.pop(simulation_id, None)
                cls._fast_stop_events.pop(simulation_id, None)
                cls._action_queues.pop(simulation_id, None)

        if owner and owner.runtime.get(owner.task_id)['task_type'] == 'simulation_run':
            def owned_fast_run():
                from ..models.task import TaskManager
                run_in_process()
                tasks = TaskManager()
                if state.runner_status == RunnerStatus.COMPLETED:
                    tasks.complete_task(owner.task_id, {'simulation_id': simulation_id})
                else:
                    tasks.fail_task(owner.task_id, state.error or state.runner_status.value)
            worker_thread = owner.runtime.start(owner, owned_fast_run, name='fast-simulation-runner')
        else:
            worker_thread = threading.Thread(target=lambda: context.run(run_in_process), daemon=True)
            worker_thread.start()
        cls._monitor_threads[simulation_id] = worker_thread
        logger.info(f"Fast in-process Twitter simulation started: {simulation_id}, rounds={total_rounds}")
        return state
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def _monitor_simulation(cls, simulation_id: str, expected_process=None, expected_state=None):
        """Monitor simulation process and parse action logs"""
        from ..models.task import TaskManager
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        
        # New log structure: per-platform action logs
        twitter_actions_log = os.path.join(sim_dir, "twitter", "actions.jsonl")
        reddit_actions_log = os.path.join(sim_dir, "reddit", "actions.jsonl")
        
        process = expected_process or cls._processes.get(simulation_id)
        state = expected_state or cls.get_run_state(simulation_id)
        
        if not process or not state or cls._processes.get(simulation_id) is not process:
            return
        
        twitter_position = 0
        reddit_position = 0
        
        try:
            while process.poll() is None:  # Process still running
                if cls._processes.get(simulation_id) is not process:
                    return  # A superseded monitor cannot touch replacement work.
                scope = current_scope()
                if scope and scope.workflow_id:
                    try:
                        scope.checkpoint()
                    except WorkflowHalt as exc:
                        with TaskManager().runtime.gate(), without_execution_scope():
                            if cls._processes.get(simulation_id) is not process:
                                return
                            # Drain any already-written completion events before halting so a
                            # completed simulation waiting in idle mode is never marked failed.
                            if os.path.exists(twitter_actions_log):
                                twitter_position = cls._read_action_log(
                                    twitter_actions_log, twitter_position, state, "twitter"
                                )
                            if os.path.exists(reddit_actions_log):
                                reddit_position = cls._read_action_log(
                                    reddit_actions_log, reddit_position, state, "reddit"
                                )
                            if state.runner_status in {RunnerStatus.STARTING, RunnerStatus.RUNNING, RunnerStatus.PAUSED}:
                                cls.stop_simulation(simulation_id)
                                state.error = exc.reason
                            elif process.poll() is None:
                                # Expiry also closes completed interview environments.
                                cls._terminate_process(process, simulation_id)
                            if state.runner_status not in {RunnerStatus.COMPLETED, RunnerStatus.FAILED, RunnerStatus.STOPPED}:
                                state.error = exc.reason
                        break
                owner = current_attempt()
                if owner:
                    try:
                        with owner.runtime.gate():
                            owner.runtime.validate(owner)
                    except OwnershipLost:
                        with without_execution_scope():
                            cls._terminate_process(process, simulation_id)
                        return
                # Read Twitter action log
                if os.path.exists(twitter_actions_log):
                    twitter_position = cls._read_action_log(
                        twitter_actions_log, twitter_position, state, "twitter"
                    )
                
                # Read Reddit action log
                if os.path.exists(reddit_actions_log):
                    reddit_position = cls._read_action_log(
                        reddit_actions_log, reddit_position, state, "reddit"
                    )
                
                # Update status
                cls._save_run_state(state)
                if state.runner_status in {RunnerStatus.COMPLETED, RunnerStatus.FAILED, RunnerStatus.STOPPED}:
                    cls._sync_simulation_state(state)
                time.sleep(2)
            
            output_thread = getattr(process, '_crowdlens_output_thread', None)
            if output_thread:
                output_thread.join(timeout=5)
                if output_thread.is_alive():
                    process._crowdlens_quota_error = 'quota_output_capture_incomplete'
            with TaskManager().runtime.gate():
                # After process ends, read logs one more time
                if cls._processes.get(simulation_id) is not process:
                    return
                owner = current_attempt()
                if owner:
                    owner.runtime.release_child(owner, process)
                if os.path.exists(twitter_actions_log):
                    cls._read_action_log(twitter_actions_log, twitter_position, state, "twitter")
                if os.path.exists(reddit_actions_log):
                    cls._read_action_log(reddit_actions_log, reddit_position, state, "reddit")
            
                # Process ended
                exit_code = process.returncode
            
                if getattr(process, '_crowdlens_quota_error', None):
                    if state.runner_status == RunnerStatus.COMPLETED:
                        state.execution['quota_close_reason'] = process._crowdlens_quota_error
                    else:
                        state.runner_status = RunnerStatus.FAILED
                        state.error = process._crowdlens_quota_error
                elif state.runner_status in {RunnerStatus.COMPLETED, RunnerStatus.FAILED}:
                    pass  # Closing an idle environment cannot change the recorded outcome.
                elif state.runner_status in {RunnerStatus.STOPPING, RunnerStatus.STOPPED}:
                    state.runner_status = RunnerStatus.STOPPED
                    logger.info(f"Stopped simulation exited: {simulation_id}")
                elif exit_code == 0 and (state.total_rounds <= 0 or
                        ((not state.twitter_running or state.twitter_completed or state.twitter_current_round >= state.total_rounds)
                         and (not state.reddit_running or state.reddit_completed or state.reddit_current_round >= state.total_rounds))):
                    state.runner_status = RunnerStatus.COMPLETED
                    state.completed_at = datetime.now().isoformat()
                    logger.info(f"Simulation completed: {simulation_id}")
                else:
                    state.runner_status = RunnerStatus.FAILED
                    scope = current_scope()
                    record = scope.ledger.status(scope.workflow_id) if scope and scope.workflow_id else {}
                    # Read error info from main log file
                    main_log_path = os.path.join(sim_dir, "simulation.log")
                    error_info = ""
                    try:
                        if os.path.exists(main_log_path):
                            with open(main_log_path, 'r', encoding='utf-8') as f:
                                error_info = f.read()[-2000:]  # Take last 2000 characters
                    except Exception:
                        pass
                    state.error = record.get('reason') or (f"Process exit code: {exit_code}, error: {error_info}"
                        if exit_code else 'incomplete_simulation')
                    logger.error(f"Simulation failed: {simulation_id}, error={state.error}")
            
                state.twitter_running = False
                state.reddit_running = False
                cls._save_run_state(state)
                cls._sync_simulation_state(state)
            
        except WorkflowHalt as exc:
            from .quota_io import remediation
            cls._terminate_process(process, simulation_id)
            with without_execution_scope(), remediation():
                if state.runner_status == RunnerStatus.COMPLETED:
                    state.execution['quota_close_reason'] = exc.reason
                else:
                    state.runner_status = RunnerStatus.FAILED
                    state.error = exc.reason
                cls._save_run_state(state)
                cls._sync_simulation_state(state)
        except OwnershipLost:
            if cls._processes.get(simulation_id) is process and process.poll() is None:
                cls._terminate_process(process, simulation_id)
            return  # Recovery already terminalized this attempt; never publish stale state.
        except Exception as e:
            logger.error(f"Monitor thread exception: {simulation_id}, error={str(e)}")
            with TaskManager().runtime.gate():
                if state.runner_status not in {RunnerStatus.COMPLETED, RunnerStatus.FAILED, RunnerStatus.STOPPED}:
                    state.runner_status = RunnerStatus.FAILED
                    state.error = str(e)
                    cls._save_run_state(state)
                    cls._sync_simulation_state(state)
        
        finally:
            if cls._processes.get(simulation_id) is not process:
                return
            # Stop graph memory updater
            if cls._graph_memory_enabled.get(simulation_id, False):
                try:
                    GraphMemoryManager.stop_updater(simulation_id, drain=state.runner_status == RunnerStatus.COMPLETED)
                    logger.info(f"Graph memory update stopped: simulation_id={simulation_id}")
                except WorkflowHalt as exc:
                    if state.runner_status != RunnerStatus.COMPLETED:
                        state.error = 'graph_memory_interrupted: ' + exc.reason
                    state.execution['graph_memory'] = 'interrupted'
                    try:
                        from .quota_io import remediation
                        with without_execution_scope(), remediation():
                            cls._save_run_state(state)
                    except OwnershipLost:
                        pass  # Cancellation already reconciled the persisted task.
                except Exception as e:
                    logger.error(f"Failed to stop graph memory updater: {e}")
                cls._graph_memory_enabled.pop(simulation_id, None)
            
            # Clean up process resources
            if cls._processes.get(simulation_id) is not process:
                return
            cls._processes.pop(simulation_id, None)
            cls._action_queues.pop(simulation_id, None)
            
            # Close log file handle
            if simulation_id in cls._stdout_files:
                try:
                    cls._stdout_files[simulation_id].close()
                except Exception:
                    pass
                cls._stdout_files.pop(simulation_id, None)
            if simulation_id in cls._stderr_files and cls._stderr_files[simulation_id]:
                try:
                    cls._stderr_files[simulation_id].close()
                except Exception:
                    pass
                cls._stderr_files.pop(simulation_id, None)
    
    @classmethod
    @runner_state_gate
    def _read_action_log(
        cls, 
        log_path: str, 
        position: int, 
        state: SimulationRunState,
        platform: str
    ) -> int:
        """
        Read action log file
        
        Args:
            log_path: Action log file path
            position: Last read position
            state: Run state object
            platform: Platform name (twitter/reddit)
            
        Returns:
            New read position
        """
        # Check if graph memory update is enabled
        graph_memory_enabled = cls._graph_memory_enabled.get(state.simulation_id, False)
        graph_updater = None
        if graph_memory_enabled:
            graph_updater = GraphMemoryManager.get_updater(state.simulation_id)
        
        try:
            with open(log_path, 'r', encoding='utf-8') as f:
                f.seek(position)
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            action_data = json.loads(line)
                            
                            # Handle event type entries
                            if "event_type" in action_data:
                                event_type = action_data.get("event_type")
                                
                                # Detect simulation_end event, mark platform completed
                                if (event_type == "simulation_end"
                                        and state.runner_status in {RunnerStatus.STARTING, RunnerStatus.RUNNING, RunnerStatus.PAUSED}
                                        and (state.total_rounds <= 0 or
                                             getattr(state, platform + '_current_round') >= state.total_rounds)):
                                    if platform == "twitter":
                                        state.twitter_completed = True
                                        state.twitter_running = False
                                        logger.info(f"Twitter simulation completed: {state.simulation_id}, total_rounds={action_data.get('total_rounds')}, total_actions={action_data.get('total_actions')}")
                                    elif platform == "reddit":
                                        state.reddit_completed = True
                                        state.reddit_running = False
                                        logger.info(f"Reddit simulation completed: {state.simulation_id}, total_rounds={action_data.get('total_rounds')}, total_actions={action_data.get('total_actions')}")
                                    
                                    # Check if all enabled platforms are completed
                                    # If only one platform is running, check only that platform
                                    # If both platforms are running, need both to complete
                                    all_completed = cls._check_all_platforms_completed(state)
                                    if all_completed:
                                        state.runner_status = RunnerStatus.COMPLETED
                                        state.completed_at = datetime.now().isoformat()
                                        logger.info(f"All platform simulations completed: {state.simulation_id}")
                                
                                # Update round information (from round_end event)
                                elif event_type == "round_end":
                                    round_num = action_data.get("round", 0)
                                    raw_hours = action_data.get("simulated_hours")
                                    if raw_hours is not None:
                                        simulated_hours = raw_hours
                                    else:
                                        minutes = max(1, int(getattr(state, "minutes_per_round", 30) or 30))
                                        computed_hours = (max(0, int(round_num)) * minutes) / 60.0
                                        simulated_hours = int(computed_hours) if computed_hours.is_integer() else round(computed_hours, 2)

                                    # Update per-platform independent rounds and time
                                    if platform == "twitter":
                                        if round_num > state.twitter_current_round:
                                            state.twitter_current_round = round_num
                                        state.twitter_simulated_hours = max(state.twitter_simulated_hours, simulated_hours)
                                    elif platform == "reddit":
                                        if round_num > state.reddit_current_round:
                                            state.reddit_current_round = round_num
                                        state.reddit_simulated_hours = max(state.reddit_simulated_hours, simulated_hours)

                                    # Overall rounds take maximum of both platforms
                                    if round_num > state.current_round:
                                        state.current_round = round_num
                                    # Overall time takes maximum of both platforms
                                    state.simulated_hours = max(state.twitter_simulated_hours, state.reddit_simulated_hours)
                                
                                continue
                            
                            action = AgentAction(
                                round_num=action_data.get("round", 0),
                                timestamp=action_data.get("timestamp", datetime.now().isoformat()),
                                platform=platform,
                                agent_id=action_data.get("agent_id", 0),
                                agent_name=action_data.get("agent_name", ""),
                                action_type=action_data.get("action_type", ""),
                                action_args=action_data.get("action_args", {}),
                                origin=action_data.get("origin", "unknown"), trace_id=action_data.get("trace_id"),
                                result=action_data.get("result"),
                                success=action_data.get("success", True),
                            )
                            state.add_action(action)
                            
                            # Update rounds
                            if action.round_num and action.round_num > state.current_round:
                                state.current_round = action.round_num
                            
                            # If graph memory update enabled, send activity to graph
                            if graph_updater:
                                graph_updater.add_activity_from_dict(action_data, platform)
                            
                        except json.JSONDecodeError:
                            pass
                return f.tell()
        except Exception as e:
            logger.warning(f"Failed to read action log: {log_path}, error={e}")
            return position
    
    @classmethod
    def _check_all_platforms_completed(cls, state: SimulationRunState) -> bool:
        """
        Check if all enabled platforms have completed simulation
        
        Judge whether a platform is enabled by checking if corresponding actions.jsonl file exists
        
        Returns:
            True if all enabled platforms are completed
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, state.simulation_id)
        twitter_log = os.path.join(sim_dir, "twitter", "actions.jsonl")
        reddit_log = os.path.join(sim_dir, "reddit", "actions.jsonl")
        
        # Check which platforms are enabled (by file existence)
        twitter_enabled = os.path.exists(twitter_log)
        reddit_enabled = os.path.exists(reddit_log)
        
        # If platform is enabled but not completed, return False
        if twitter_enabled and not state.twitter_completed:
            return False
        if reddit_enabled and not state.reddit_completed:
            return False
        
        # At least one platform is enabled and completed
        return twitter_enabled or reddit_enabled
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def _terminate_process(cls, process: subprocess.Popen, simulation_id: str, timeout: int = 10):
        """
        Cross-platform terminate process and its child processes
        
        Args:
            process: Process to terminate
            simulation_id: Simulation ID (for logging)
            timeout: Timeout for process exit (seconds)
        """
        if IS_WINDOWS:
            # Windows: Use taskkill command to terminate process tree
            # /F = force terminate, /T = terminate process tree (including child processes)
            logger.info(f"Terminate process tree (Windows): simulation={simulation_id}, pid={process.pid}")
            try:
                # Try graceful termination first
                subprocess.run(
                    ['taskkill', '/PID', str(process.pid), '/T'],
                    capture_output=True,
                    timeout=5
                )
                try:
                    process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    # Force terminate
                    logger.warning(f"Process not responding, force terminating: {simulation_id}")
                    subprocess.run(
                        ['taskkill', '/F', '/PID', str(process.pid), '/T'],
                        capture_output=True,
                        timeout=5
                    )
                    process.wait(timeout=5)
            except Exception as e:
                logger.warning(f"taskkill failed, trying terminate: {e}")
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
        else:
            # Unix: Use process group termination
            # Since start_new_session=True, process group ID equals main process PID
            pgid = os.getpgid(process.pid)
            logger.info(f"Terminate process group (Unix): simulation={simulation_id}, pgid={pgid}")
            
            # First send SIGTERM to the entire process group
            os.killpg(pgid, signal.SIGTERM)
            
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                # If still not ended after timeout, force send SIGKILL
                logger.warning(f"Process group not responding to SIGTERM, force terminating: {simulation_id}")
                os.killpg(pgid, signal.SIGKILL)
                process.wait(timeout=5)
    
    @classmethod
    @runner_state_gate
    @owned('simulation', 'simulation_id')
    def stop_simulation(cls, simulation_id: str) -> SimulationRunState:
        """Stop simulation"""
        state = cls.get_run_state(simulation_id)
        if not state:
            raise ValueError(f"Simulation does not exist: {simulation_id}")
        
        if (state.runner_status not in [RunnerStatus.STARTING, RunnerStatus.RUNNING, RunnerStatus.PAUSED, RunnerStatus.COMPLETED, RunnerStatus.FAILED, RunnerStatus.STOPPED]
                and simulation_id not in cls._processes
                and simulation_id not in cls._fast_stop_events):
            raise ValueError(f"Simulation not running: {simulation_id}, status={state.runner_status}")
        
        terminal = state.runner_status in {RunnerStatus.COMPLETED, RunnerStatus.FAILED, RunnerStatus.STOPPED}
        if not terminal:
            state.runner_status = RunnerStatus.STOPPING
            cls._save_run_state(state)
        
        fast_stop = cls._fast_stop_events.get(simulation_id)
        if fast_stop is not None:
            fast_stop.set()

        # Terminate process
        process = cls._processes.get(simulation_id)
        if process and process.poll() is None:
            try:
                cls._terminate_process(process, simulation_id)
            except ProcessLookupError:
                # Process no longer exists
                pass
            except Exception as e:
                logger.error(f"Failed to terminate process group: {simulation_id}, error={e}")
                # Fallback to direct process termination
                try:
                    process.terminate()
                    process.wait(timeout=5)
                except Exception:
                    process.kill()
        
        if not terminal:
            state.runner_status = RunnerStatus.STOPPED
            state.completed_at = datetime.now().isoformat()
        state.twitter_running = False
        state.reddit_running = False
        cls._save_run_state(state)
        cls._sync_simulation_state(state)
        
        # Stop graph memory updater immediately only when no in-process fast worker is still finishing a round;
        # active fast runs clean up GraphMemoryManager in their own finally block after the in-flight round exits.
        fast_worker = cls._monitor_threads.get(simulation_id) if fast_stop is not None else None
        fast_in_flight = fast_stop is not None and (fast_worker is None or fast_worker.is_alive())
        if cls._graph_memory_enabled.get(simulation_id, False) and not fast_in_flight:
            try:
                GraphMemoryManager.stop_updater(simulation_id)
                logger.info(f"Graph memory update stopped: simulation_id={simulation_id}")
            except Exception as e:
                logger.error(f"Failed to stop graph memory updater: {e}")
            cls._graph_memory_enabled.pop(simulation_id, None)
        
        logger.info(f"Simulation stopped: {simulation_id}")
        return state
    
    @classmethod
    def _read_actions_from_file(
        cls,
        file_path: str,
        default_platform: Optional[str] = None,
        platform_filter: Optional[str] = None,
        agent_id: Optional[int] = None,
        round_num: Optional[int] = None
    ) -> List[AgentAction]:
        """
        Read actions from single action file
        
        Args:
            file_path: Action log file path
            default_platform: Default platform (used when action record lacks platform field)
            platform_filter: Filter platform
            agent_id: Filter Agent ID
            round_num: Filter round
        """
        if not os.path.exists(file_path):
            return []
        
        actions = []
        
        with open(file_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                
                try:
                    data = json.loads(line)
                    
                    # Skip non-action records (such as simulation_start, round_start, round_end events)
                    if "event_type" in data:
                        continue
                    
                    # Skip records without agent_id (non-Agent actions)
                    if "agent_id" not in data:
                        continue
                    
                    # Get platform: prefer platform in record, otherwise use default platform
                    record_platform = data.get("platform") or default_platform or ""
                    
                    # Filter
                    if platform_filter and record_platform != platform_filter:
                        continue
                    if agent_id is not None and data.get("agent_id") != agent_id:
                        continue
                    if round_num is not None and data.get("round") != round_num:
                        continue
                    
                    actions.append(AgentAction(
                        round_num=data.get("round", 0),
                        timestamp=data.get("timestamp", ""),
                        platform=record_platform,
                        agent_id=data.get("agent_id", 0),
                        agent_name=data.get("agent_name", ""),
                        action_type=data.get("action_type", ""),
                        action_args=data.get("action_args", {}),
                        origin=data.get("origin", "unknown"), trace_id=data.get("trace_id"),
                        result=data.get("result"),
                        success=data.get("success", True),
                    ))
                    
                except json.JSONDecodeError:
                    continue
        
        return actions
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def get_all_actions(
        cls,
        simulation_id: str,
        platform: Optional[str] = None,
        agent_id: Optional[int] = None,
        round_num: Optional[int] = None
    ) -> List[AgentAction]:
        """
        Get complete action history for all platforms (no pagination limit)
        
        Args:
            simulation_id: Simulation ID
            platform: Filter platform (twitter/reddit)
            agent_id: Filter Agent
            round_num: Filter round
            
        Returns:
            Complete action list (sorted by timestamp, newest first)
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        actions = []
        
        # Read Twitter action file (auto-set platform to twitter based on file path)
        twitter_actions_log = os.path.join(sim_dir, "twitter", "actions.jsonl")
        if not platform or platform == "twitter":
            actions.extend(cls._read_actions_from_file(
                twitter_actions_log,
                default_platform="twitter",  # Auto-fill platform field
                platform_filter=platform,
                agent_id=agent_id, 
                round_num=round_num
            ))
        
        # Read Reddit action file (auto-set platform to reddit based on file path)
        reddit_actions_log = os.path.join(sim_dir, "reddit", "actions.jsonl")
        if not platform or platform == "reddit":
            actions.extend(cls._read_actions_from_file(
                reddit_actions_log,
                default_platform="reddit",  # Auto-fill platform field
                platform_filter=platform,
                agent_id=agent_id,
                round_num=round_num
            ))
        
        # If per-platform files do not exist, try reading old single file format
        if not actions:
            actions_log = os.path.join(sim_dir, "actions.jsonl")
            actions = cls._read_actions_from_file(
                actions_log,
                default_platform=None,  # Old format files should have platform field
                platform_filter=platform,
                agent_id=agent_id,
                round_num=round_num
            )
        
        # Sort by timestamp (newest first)
        actions.sort(key=lambda x: x.timestamp, reverse=True)
        
        return actions
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def get_actions(
        cls,
        simulation_id: str,
        limit: int = 100,
        offset: int = 0,
        platform: Optional[str] = None,
        agent_id: Optional[int] = None,
        round_num: Optional[int] = None
    ) -> List[AgentAction]:
        """
        Get action history (with pagination)
        
        Args:
            simulation_id: Simulation ID
            limit: Return count limit
            offset: Offset
            platform: Filter platform
            agent_id: Filter Agent
            round_num: Filter round
            
        Returns:
            Action list
        """
        actions = cls.get_all_actions(
            simulation_id=simulation_id,
            platform=platform,
            agent_id=agent_id,
            round_num=round_num
        )
        
        # Pagination
        return actions[offset:offset + limit]
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def get_timeline(
        cls,
        simulation_id: str,
        start_round: int = 0,
        end_round: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Get simulation timeline (summarized by rounds)
        
        Args:
            simulation_id: Simulation ID
            start_round: Start round
            end_round: End round
            
        Returns:
            Summary information for each round
        """
        actions = cls.get_actions(simulation_id, limit=10000)
        
        # Group by round
        rounds: Dict[int, Dict[str, Any]] = {}
        
        for action in actions:
            round_num = action.round_num
            
            if round_num < start_round:
                continue
            if end_round is not None and round_num > end_round:
                continue
            
            if round_num not in rounds:
                rounds[round_num] = {
                    "round_num": round_num,
                    "twitter_actions": 0,
                    "reddit_actions": 0,
                    "active_agents": set(),
                    "action_types": {},
                    "first_action_time": action.timestamp,
                    "last_action_time": action.timestamp,
                }
            
            r = rounds[round_num]
            
            if action.platform == "twitter":
                r["twitter_actions"] += 1
            else:
                r["reddit_actions"] += 1
            
            r["active_agents"].add(action.agent_id)
            r["action_types"][action.action_type] = r["action_types"].get(action.action_type, 0) + 1
            r["last_action_time"] = action.timestamp
        
        # Convert to list
        result = []
        for round_num in sorted(rounds.keys()):
            r = rounds[round_num]
            result.append({
                "round_num": round_num,
                "twitter_actions": r["twitter_actions"],
                "reddit_actions": r["reddit_actions"],
                "total_actions": r["twitter_actions"] + r["reddit_actions"],
                "active_agents_count": len(r["active_agents"]),
                "active_agents": list(r["active_agents"]),
                "action_types": r["action_types"],
                "first_action_time": r["first_action_time"],
                "last_action_time": r["last_action_time"],
            })
        
        return result
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def get_agent_stats(cls, simulation_id: str) -> List[Dict[str, Any]]:
        """
        Get statistics for each Agent
        
        Returns:
            Agent statistics list
        """
        actions = cls.get_actions(simulation_id, limit=10000)
        
        agent_stats: Dict[int, Dict[str, Any]] = {}
        
        for action in actions:
            agent_id = action.agent_id
            
            if agent_id not in agent_stats:
                agent_stats[agent_id] = {
                    "agent_id": agent_id,
                    "agent_name": action.agent_name,
                    "total_actions": 0,
                    "twitter_actions": 0,
                    "reddit_actions": 0,
                    "action_types": {},
                    "first_action_time": action.timestamp,
                    "last_action_time": action.timestamp,
                }
            
            stats = agent_stats[agent_id]
            stats["total_actions"] += 1
            
            if action.platform == "twitter":
                stats["twitter_actions"] += 1
            else:
                stats["reddit_actions"] += 1
            
            stats["action_types"][action.action_type] = stats["action_types"].get(action.action_type, 0) + 1
            stats["last_action_time"] = action.timestamp
        
        # Sort by total actions
        result = sorted(agent_stats.values(), key=lambda x: x["total_actions"], reverse=True)
        
        return result

    @classmethod
    @owned('simulation', 'simulation_id')
    def get_run_diagnostics(cls, simulation_id: str) -> Dict[str, Any]:
        """Summarize large agent runs into readable diagnostics."""
        actions = cls.get_all_actions(simulation_id)
        summary = cls._diagnostics_summary(actions)
        agents = cls._diagnostics_by_agent(actions)
        rounds = cls._diagnostics_by_round(actions)
        platforms = cls._diagnostics_by_platform(actions)
        is_legal_mode = cls._is_legal_simulation(simulation_id)
        topics = cls._diagnostics_by_topic(actions, legal_mode=is_legal_mode)
        off_track_agents = [
            agent for agent in agents
            if agent["off_topic_rate"] >= 0.5
            or agent["repetitive_action_rate"] >= 0.4
            or agent["failed_actions"] > 0
        ]
        high_impact_agents = [
            agent for agent in agents
            if agent["influence_score"] >= max(3, summary["actions_count"] * 0.25)
        ]
        quality_report = cls._diagnostics_quality_report(
            summary=summary,
            agents=agents,
            off_track_agents=off_track_agents,
            topics=topics,
        )
        return {
            "simulation_id": simulation_id,
            "summary": summary,
            "agents": agents,
            "entity_types": {},
            "stances": {},
            "rounds": rounds,
            "platforms": platforms,
            "topics": topics,
            "off_track_agents": off_track_agents,
            "high_impact_agents": high_impact_agents,
            "quality_report": quality_report,
        }

    @classmethod
    def _diagnostics_summary(cls, actions: List[AgentAction]) -> Dict[str, Any]:
        actions_count = len(actions)
        failed_actions = sum(1 for action in actions if not action.success)
        useful_actions = sum(
            1 for action in actions
            if action.success and action.action_type not in {"DO_NOTHING", "IDLE", ""}
        )
        generic = sum(1 for action in actions if cls._is_generic_or_off_topic(cls._action_content(action)))
        contradictory = sum(1 for action in actions if cls._is_contradictory(cls._action_content(action)))
        return {
            "actions_count": actions_count,
            "useful_actions_count": useful_actions,
            "failed_actions": failed_actions,
            "inactive_agents": 0,
            "repetitive_generic_action_rate": round(generic / actions_count, 4) if actions_count else 0.0,
            "off_topic_rate": round(generic / actions_count, 4) if actions_count else 0.0,
            "contradiction_rate": round(contradictory / actions_count, 4) if actions_count else 0.0,
        }

    @classmethod
    def _diagnostics_by_agent(cls, actions: List[AgentAction]) -> List[Dict[str, Any]]:
        grouped: Dict[int, List[AgentAction]] = defaultdict(list)
        for action in actions:
            grouped[action.agent_id].append(action)

        rows = []
        for agent_id, agent_actions in grouped.items():
            total = len(agent_actions)
            content_counter = Counter(cls._action_content(action).strip().lower() for action in agent_actions)
            repeated = sum(count for text, count in content_counter.items() if text and count > 1)
            generic = sum(1 for action in agent_actions if cls._is_generic_or_off_topic(cls._action_content(action)))
            failed = sum(1 for action in agent_actions if not action.success)
            useful = sum(
                1 for action in agent_actions
                if action.success and action.action_type not in {"DO_NOTHING", "IDLE", ""}
            )
            platforms = Counter(action.platform for action in agent_actions)
            rounds = {action.round_num for action in agent_actions if action.round_num}
            content = " ".join(cls._action_content(action) for action in agent_actions)
            rows.append({
                "agent_id": agent_id,
                "agent_name": next((a.agent_name for a in agent_actions if a.agent_name), f"Agent {agent_id}"),
                "entity_type": "",
                "stance": cls._infer_stance(content),
                "actions_count": total,
                "useful_actions_count": useful,
                "failed_actions": failed,
                "platforms": dict(platforms),
                "rounds_active": sorted(rounds),
                "action_types": dict(Counter(action.action_type for action in agent_actions)),
                "repetitive_action_rate": round(repeated / total, 4) if total else 0.0,
                "generic_action_rate": round(generic / total, 4) if total else 0.0,
                "off_topic_rate": round(generic / total, 4) if total else 0.0,
                "contradiction_rate": round(
                    sum(1 for action in agent_actions if cls._is_contradictory(cls._action_content(action))) / total,
                    4,
                ) if total else 0.0,
                "sentiment_stance_drift": cls._infer_sentiment_drift(agent_actions),
                "influence_score": round(useful + len(rounds) + max(platforms.values() or [0]) * 0.5, 4),
                "evidence_relevance_score": cls._evidence_relevance_score(content),
            })

        rows.sort(key=lambda row: (row["actions_count"], row["failed_actions"], row["off_topic_rate"]), reverse=True)
        return rows

    @classmethod
    def _diagnostics_by_round(cls, actions: List[AgentAction]) -> List[Dict[str, Any]]:
        grouped: Dict[int, List[AgentAction]] = defaultdict(list)
        for action in actions:
            grouped[action.round_num].append(action)
        return [
            {
                "round_num": round_num,
                "actions_count": len(round_actions),
                "failed_actions": sum(1 for action in round_actions if not action.success),
                "active_agents": sorted({action.agent_id for action in round_actions}),
                "platforms": dict(Counter(action.platform for action in round_actions)),
                "action_types": dict(Counter(action.action_type for action in round_actions)),
            }
            for round_num, round_actions in sorted(grouped.items())
        ]

    @classmethod
    def _diagnostics_by_platform(cls, actions: List[AgentAction]) -> Dict[str, Dict[str, Any]]:
        grouped: Dict[str, List[AgentAction]] = defaultdict(list)
        for action in actions:
            grouped[action.platform or "unknown"].append(action)
        return {
            platform: {
                "actions_count": len(platform_actions),
                "failed_actions": sum(1 for action in platform_actions if not action.success),
                "active_agents": len({action.agent_id for action in platform_actions}),
                "action_types": dict(Counter(action.action_type for action in platform_actions)),
            }
            for platform, platform_actions in grouped.items()
        }

    @classmethod
    def _is_legal_simulation(cls, simulation_id: str) -> bool:
        """Return True for litigation/legal simulations or legacy runs without simulation_config.json."""
        try:
            sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
            cfg_path = os.path.join(sim_dir, "simulation_config.json")
            if os.path.exists(cfg_path):
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                forecast_mode = str(cfg.get("forecast_mode") or "").strip().lower()
                report_mode = str(cfg.get("report_mode") or "").strip().lower()
                if forecast_mode == "litigation" or report_mode in {
                    "legal_case", "litigation_case", "motion_only", "settlement_risk", "evidence_gap"
                }:
                    return True
                if forecast_mode or report_mode:
                    return False
        except (OSError, ValueError, TypeError):
            pass
        return True

    @classmethod
    def _diagnostics_by_topic(
        cls,
        actions: List[AgentAction],
        *,
        legal_mode: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        if legal_mode:
            topics = {
                "evidence": {"evidence", "affidavit", "exhibit", "proof", "record"},
                "procedure": {"motion", "hearing", "appeal", "deadline", "order", "court"},
                "settlement": {"settlement", "offer", "without prejudice", "resolve"},
                "damages": {"damages", "loss", "quantum", "remedy"},
                "credibility": {"credibility", "inconsistent", "contradiction", "witness"},
            }
        else:
            topics = {
                "adoption": {"adopt", "adoption", "migrate", "migration", "switch", "switching"},
                "risk": {"risk", "backlash", "fork", "forks", "churn", "trust", "compliance"},
                "pricing": {"price", "pricing", "cost", "costs", "revenue", "budget", "fee", "fees"},
                "governance": {"license", "licensing", "policy", "grant", "terms", "governance", "transparency"},
                "competition": {"competitor", "competitors", "alternative", "alternatives", "hyperscaler", "hyperscalers", "rival", "rivals", "market"},
            }
        compiled = {
            topic: [re.compile(rf"\b{re.escape(term)}\b", re.IGNORECASE) for term in terms]
            for topic, terms in topics.items()
        }
        result: Dict[str, Dict[str, Any]] = {}
        for action in actions:
            if not action.success:
                continue
            content = cls._action_content(action)
            for topic, patterns in compiled.items():
                if any(pattern.search(content) for pattern in patterns):
                    row = result.setdefault(topic, {
                        "actions_count": 0,
                        "agents": set(),
                        "rounds": set(),
                        "platforms": Counter(),
                    })
                    row["actions_count"] += 1
                    row["agents"].add(action.agent_id)
                    row["rounds"].add(action.round_num)
                    row["platforms"][action.platform] += 1
        for row in result.values():
            row["agents"] = sorted(row["agents"])
            row["rounds"] = sorted(row["rounds"])
            row["platforms"] = dict(row["platforms"])
        return result

    @classmethod
    def _diagnostics_quality_report(
        cls,
        summary: Dict[str, Any],
        agents: List[Dict[str, Any]],
        off_track_agents: List[Dict[str, Any]],
        topics: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        actions_count = summary["actions_count"]
        enough_signal = actions_count >= 3 and summary["useful_actions_count"] >= 2
        off_track_ratio = len(off_track_agents) / len(agents) if agents else 0.0
        recommendation = "none"
        if not enough_signal:
            recommendation = "run_more_rounds"
        elif off_track_ratio > 0.35:
            recommendation = "rerun_with_tighter_agent_or_topic_controls"
        return {
            "agents_stayed_on_topic": off_track_ratio <= 0.35,
            "prediction_change_drivers": [
                {"agent_id": agent["agent_id"], "agent_name": agent["agent_name"], "influence_score": agent["influence_score"]}
                for agent in agents[:5]
            ],
            "enough_signal": enough_signal,
            "recommended_next_run": recommendation,
            "topic_coverage": {topic: row["actions_count"] for topic, row in topics.items()},
        }

    @staticmethod
    def _action_content(action: AgentAction) -> str:
        args = action.action_args or {}
        parts = [
            args.get("content"),
            args.get("quote_content"),
            args.get("original_content"),
            args.get("post_content"),
            args.get("query"),
            action.result,
        ]
        return " ".join(str(part) for part in parts if part)

    @staticmethod
    def _is_generic_or_off_topic(content: str) -> bool:
        lower = (content or "").lower()
        return any(term in lower for term in {
            "generic chatter",
            "unrelated",
            "hello",
            "thanks for sharing",
            "interesting point",
            "not sure",
        })

    @staticmethod
    def _is_contradictory(content: str) -> bool:
        lower = (content or "").lower()
        return any(term in lower for term in {"contradiction", "inconsistent", "conflicts with", "opposite"})

    @staticmethod
    def _infer_stance(content: str) -> str:
        lower = (content or "").lower()
        if any(term in lower for term in {"plaintiff", "moving party", "injunction should continue"}):
            return "plaintiff_favorable"
        if any(term in lower for term in {"defendant", "responding party", "motion should fail"}):
            return "defendant_favorable"
        return "neutral"

    @staticmethod
    def _infer_sentiment_drift(actions: List[AgentAction]) -> float:
        positive_terms = {"strong", "succeed", "credible", "prove", "support"}
        negative_terms = {"weak", "fail", "missing", "risk", "generic", "unrelated"}
        scores = []
        for action in sorted(actions, key=lambda item: item.timestamp):
            content = SimulationRunner._action_content(action).lower()
            scores.append(sum(term in content for term in positive_terms) - sum(term in content for term in negative_terms))
        if len(scores) < 2:
            return 0.0
        return round((scores[-1] - scores[0]) / max(len(scores), 1), 4)

    @staticmethod
    def _evidence_relevance_score(content: str) -> float:
        lower = (content or "").lower()
        terms = ["evidence", "affidavit", "exhibit", "record", "proof", "document", "testimony"]
        hits = sum(1 for term in terms if term in lower)
        return round(min(1.0, hits / 3), 4)
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def cleanup_simulation_logs(cls, simulation_id: str) -> Dict[str, Any]:
        """
        Clean up simulation run logs (for force restart)
        
        Will delete the following files:
        - run_state.json
        - twitter/actions.jsonl
        - reddit/actions.jsonl
        - simulation.log
        - stdout.log / stderr.log
        - twitter_simulation.db (simulation database)
        - reddit_simulation.db (simulation database)
        - env_status.json (environment status)
        
        Note: Does not delete config files (simulation_config.json) and profile files
        
        Args:
            simulation_id: Simulation ID
            
        Returns:
            Cleanup result information
        """
        import shutil
        
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        
        cleaned_files = []
        errors = []
        
        # Files to delete (including database files)
        files_to_delete = [
            "run_state.json",
            "ensemble_signal.json",
            "agent_short_memory.json",
            "agent_memory_summaries.json",
            "simulation.log",
            "stdout.log",
            "stderr.log",
            "twitter_simulation.db",  # Twitter platform database
            "reddit_simulation.db",   # Reddit platform database
            "economy.db",             # Economic twin ledger and state
            "economy.db-wal",         # SQLite write-ahead log
            "economy.db-shm",         # SQLite shared-memory file
            "env_status.json",        # Environment status file
        ]
        
        # Directories to delete (contains action logs)
        dirs_to_clean = ["twitter", "reddit"]
        
        # Freeze prior evidence before any reset. If archiving fails, do not delete
        # even one runtime file. A new sample has a new active directory view.
        from pathlib import Path
        import hashlib
        archive = None
        persisted = cls._repository.get_simulation_run(simulation_id) if cls._repository is not None else None
        root = Path(sim_dir)
        runtime_exists = persisted or any((root / name).exists() for name in files_to_delete)
        runtime_exists = runtime_exists or any((root / name / 'actions.jsonl').exists() for name in dirs_to_clean)
        if runtime_exists:
            archive = 'runs/run_' + uuid.uuid4().hex
            target = root / archive
            try:
                target.mkdir(parents=True, mode=0o700)
                for source in root.iterdir():
                    if source.is_file():
                        from .quota_io import charge
                        charge(source.stat().st_size)
                        shutil.copy2(source, target / source.name)
                for name in dirs_to_clean:
                    if (root / name).is_dir():
                        from .quota_io import charge
                        charge(sum(p.stat().st_size for p in (root / name).rglob('*') if p.is_file()))
                        shutil.copytree(root / name, target / name)
                if persisted:
                    with open(target / 'control-state.json', 'w', encoding='utf-8') as stream:
                        stream.write(json.dumps(persisted, ensure_ascii=False, indent=2))
                manifest = {str(path.relative_to(target)): hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in target.rglob('*') if path.is_file()}
                with open(target / 'sha256.json', 'w', encoding='utf-8') as stream:
                    stream.write(json.dumps(manifest, indent=2))
            except Exception as exc:
                return dict(success=False, cleaned_files=[], archive=archive, errors=[f'Archive failed: {exc}'])

        # Delete files
        for filename in files_to_delete:
            file_path = os.path.join(sim_dir, filename)
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                    cleaned_files.append(filename)
                except Exception as e:
                    errors.append(f"Failed to delete {filename}: {str(e)}")
        
        # Clean up action logs in platform directories
        for dir_name in dirs_to_clean:
            dir_path = os.path.join(sim_dir, dir_name)
            if os.path.exists(dir_path):
                actions_file = os.path.join(dir_path, "actions.jsonl")
                if os.path.exists(actions_file):
                    try:
                        os.remove(actions_file)
                        cleaned_files.append(f"{dir_name}/actions.jsonl")
                    except Exception as e:
                        errors.append(f"Failed to delete {dir_name}/actions.jsonl: {str(e)}")
        
        # Remove the authoritative state as well as its compatibility mirror.
        if cls._repository is not None:
            try:
                cls._repository.delete_simulation_run(simulation_id)
            except Exception as exc:
                errors.append(f"Failed to delete persisted run state: {exc}")

        # Clean up in-memory run state
        if simulation_id in cls._run_states:
            del cls._run_states[simulation_id]
        
        logger.info(f"Cleanup simulation logs completed: {simulation_id}, deleted files: {cleaned_files}")
        
        return {
            "success": len(errors) == 0,
            "cleaned_files": cleaned_files,
            "archive": archive,
            "errors": errors if errors else None
        }
    
    # Flag to prevent duplicate cleanup
    _cleanup_done = False
    
    @classmethod
    @maintenance
    def cleanup_all_simulations(cls):
        """
        Clean up all running simulation processes
        
        Called when server closes, ensures all child processes are terminated
        """
        # Prevent duplicate cleanup
        if cls._cleanup_done:
            return
        cls._cleanup_done = True
        
        # Check if there is content to clean (avoid empty process printing useless logs)
        has_processes = bool(cls._processes)
        has_fast_runs = bool(cls._fast_stop_events)
        has_updaters = bool(cls._graph_memory_enabled)
        
        if not has_processes and not has_fast_runs and not has_updaters:
            return  # No content to clean, return silently
        
        logger.info("Cleaning up all simulation processes...")

        # Signal any active in-process fast runs to stop before tearing down graph updaters
        for simulation_id, stop_event in list(cls._fast_stop_events.items()):
            try:
                stop_event.set()
                worker = cls._monitor_threads.get(simulation_id)
                if worker and worker is not threading.current_thread() and worker.is_alive():
                    worker.join(timeout=5)
                state = cls.get_run_state(simulation_id)
                if state and state.runner_status not in {RunnerStatus.COMPLETED, RunnerStatus.FAILED, RunnerStatus.STOPPED}:
                    state.runner_status = RunnerStatus.STOPPED
                    state.twitter_running = False
                    state.reddit_running = False
                    state.completed_at = datetime.now().isoformat()
                    state.error = "Server closed, simulation terminated"
                    cls._save_run_state(state)
                    cls._sync_simulation_state(state)
            except Exception as e:
                logger.error(f"Failed to clean up fast simulation: {simulation_id}, error={e}")
        cls._fast_stop_events.clear()
        
        # First stop all graph memory updaters (stop_all prints logs internally)
        try:
            GraphMemoryManager.stop_all()
        except Exception as e:
            logger.error(f"Failed to stop graph memory updater: {e}")
        cls._graph_memory_enabled.clear()
        
        # Copy dict to avoid modification during iteration
        processes = list(cls._processes.items())
        
        for simulation_id, process in processes:
            try:
                if process.poll() is None:  # Process still running
                    logger.info(f"Terminate simulation process: {simulation_id}, pid={process.pid}")
                    
                    try:
                        # Use cross-platform process termination method
                        cls._terminate_process(process, simulation_id, timeout=5)
                    except (ProcessLookupError, OSError):
                        # Process may no longer exist, try direct termination
                        try:
                            process.terminate()
                            process.wait(timeout=3)
                        except Exception:
                            process.kill()
                    
                    # Update run_state.json
                    state = cls.get_run_state(simulation_id)
                    if state:
                        state.runner_status = RunnerStatus.STOPPED
                        state.twitter_running = False
                        state.reddit_running = False
                        state.completed_at = datetime.now().isoformat()
                        state.error = "Server closed, simulation terminated"
                        cls._save_run_state(state)
                    
                    # Also update state.json, set status to stopped
                    try:
                        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
                        state_file = os.path.join(sim_dir, "state.json")
                        logger.info(f"Attempting to update state.json: {state_file}")
                        if os.path.exists(state_file):
                            with open(state_file, 'r', encoding='utf-8') as f:
                                state_data = json.load(f)
                            state_data['status'] = 'stopped'
                            state_data['updated_at'] = datetime.now().isoformat()
                            with open(state_file, 'w', encoding='utf-8') as f:
                                json.dump(state_data, f, indent=2, ensure_ascii=False)
                            logger.info(f"Updated state.json status to stopped: {simulation_id}")
                        else:
                            logger.warning(f"state.json does not exist: {state_file}")
                    except Exception as state_err:
                        logger.warning(f"Failed to update state.json: {simulation_id}, error={state_err}")
                        
            except Exception as e:
                logger.error(f"Failed to clean up process: {simulation_id}, error={e}")
        
        # Clean up file handles
        for simulation_id, file_handle in list(cls._stdout_files.items()):
            try:
                if file_handle:
                    file_handle.close()
            except Exception:
                pass
        cls._stdout_files.clear()
        
        for simulation_id, file_handle in list(cls._stderr_files.items()):
            try:
                if file_handle:
                    file_handle.close()
            except Exception:
                pass
        cls._stderr_files.clear()
        
        # Clean up in-memory state
        cls._processes.clear()
        cls._action_queues.clear()
        
        logger.info("Simulation process cleanup completed")
    
    @classmethod
    def register_cleanup(cls):
        """
        Register cleanup function
        
        Called when Flask app starts, ensures all simulation processes are cleaned when server closes
        """
        global _cleanup_registered
        
        if _cleanup_registered:
            return
        
        # In Flask debug mode, only register cleanup in reloader child process (process actually running the app)
        # WERKZEUG_RUN_MAIN=true indicates it is a reloader child process
        # If not in debug mode, no such environment variable, also need to register
        is_reloader_process = os.environ.get('WERKZEUG_RUN_MAIN') == 'true'
        is_debug_mode = os.environ.get('FLASK_DEBUG') == '1' or os.environ.get('WERKZEUG_RUN_MAIN') is not None
        
        # In debug mode, only register in reloader child process; always register in non-debug mode
        if is_debug_mode and not is_reloader_process:
            _cleanup_registered = True  # Mark as registered, prevent child process from trying again
            return
        
        # Save original signal handler
        original_sigint = signal.getsignal(signal.SIGINT)
        original_sigterm = signal.getsignal(signal.SIGTERM)
        # SIGHUP only exists on Unix systems (macOS/Linux), not on Windows
        original_sighup = None
        has_sighup = hasattr(signal, 'SIGHUP')
        if has_sighup:
            original_sighup = signal.getsignal(signal.SIGHUP)
        
        def cleanup_handler(signum=None, frame=None):
            """Signal handler: clean up simulation processes first, then call original handler"""
            # Only print logs if there are processes to clean
            if cls._processes or cls._fast_stop_events or cls._graph_memory_enabled:
                logger.info(f"Received signal {signum}, starting cleanup...")
            cls.cleanup_all_simulations()
            
            # Call original signal handler, let Flask exit normally
            if signum == signal.SIGINT and callable(original_sigint):
                original_sigint(signum, frame)
            elif signum == signal.SIGTERM and callable(original_sigterm):
                original_sigterm(signum, frame)
            elif has_sighup and signum == signal.SIGHUP:
                # SIGHUP: Sent when terminal closes
                if callable(original_sighup):
                    original_sighup(signum, frame)
                else:
                    # Default behavior: exit normally
                    sys.exit(0)
            else:
                # If original handler not callable (such as SIG_DFL), use default behavior
                raise KeyboardInterrupt
        
        # Register atexit handler (as fallback)
        atexit.register(cls.cleanup_all_simulations)
        
        # Register signal handler (only in main thread)
        try:
            # SIGTERM: default signal for kill command
            signal.signal(signal.SIGTERM, cleanup_handler)
            # SIGINT: Ctrl+C
            signal.signal(signal.SIGINT, cleanup_handler)
            # SIGHUP: terminal close (Unix only)
            if has_sighup:
                signal.signal(signal.SIGHUP, cleanup_handler)
        except ValueError:
            # Not in main thread, can only use atexit
            logger.warning("Cannot register signal handler (not in main thread), only using atexit")
        
        _cleanup_registered = True
    
    @classmethod
    def get_running_simulations(cls) -> List[str]:
        """
        Get list of all running simulation IDs
        """
        running = []
        for sim_id, process in list(cls._processes.items()):
            if visible("simulation", sim_id) and process.poll() is None:
                running.append(sim_id)
        for sim_id, stop_event in list(cls._fast_stop_events.items()):
            if sim_id not in running and visible("simulation", sim_id) and not stop_event.is_set():
                worker = cls._monitor_threads.get(sim_id)
                if worker is None or worker.is_alive():
                    running.append(sim_id)
        return running
    
    # ============== Interview functionality ==============
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def check_env_alive(cls, simulation_id: str) -> bool:
        """
        Check if simulation environment is alive (can receive Interview commands)

        Args:
            simulation_id: Simulation ID

        Returns:
            True means environment is alive, False means environment is closed
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        if not os.path.exists(sim_dir):
            return False

        ipc_client = SimulationIPCClient(sim_dir)
        return ipc_client.check_env_alive()

    @classmethod
    @owned('simulation', 'simulation_id')
    def get_env_status_detail(cls, simulation_id: str) -> Dict[str, Any]:
        """
        Get detailed status information of simulation environment

        Args:
            simulation_id: Simulation ID

        Returns:
            Status details dict, contains status, twitter_available, reddit_available, timestamp
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        status_file = os.path.join(sim_dir, "env_status.json")
        
        default_status = {
            "status": "stopped",
            "twitter_available": False,
            "reddit_available": False,
            "timestamp": None
        }
        
        if not os.path.exists(status_file):
            return default_status
        
        try:
            with open(status_file, 'r', encoding='utf-8') as f:
                status = json.load(f)
            return {
                "status": status.get("status", "stopped"),
                "twitter_available": status.get("twitter_available", False),
                "reddit_available": status.get("reddit_available", False),
                "timestamp": status.get("timestamp")
            }
        except (json.JSONDecodeError, OSError):
            return default_status

    @classmethod
    @owned('simulation', 'simulation_id')
    def interview_agent(
        cls,
        simulation_id: str,
        agent_id: int,
        prompt: str,
        platform: str = None,
        timeout: float = 60.0
    ) -> Dict[str, Any]:
        """
        Interview single Agent

        Args:
            simulation_id: Simulation ID
            agent_id: Agent ID
            prompt: Interview question
            platform: Specify platform (optional)
                - "twitter": only interview Twitter platform
                - "reddit": only interview Reddit platform
                - None: interview both platforms simultaneously in dual-platform simulations, return integrated results
            timeout: Timeout (seconds)

        Returns:
            Interview result dict

        Raises:
            ValueError: Simulation does not exist or environment not running
            TimeoutError: Timeout waiting for response
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        if not os.path.exists(sim_dir):
            raise ValueError(f"Simulation does not exist: {simulation_id}")

        ipc_client = SimulationIPCClient(sim_dir)

        if not ipc_client.check_env_alive():
            raise ValueError(f"Simulation environment not running or closed, cannot execute Interview: {simulation_id}")

        logger.info(f"Send Interview command: simulation_id={simulation_id}, agent_id={agent_id}, platform={platform}")

        response = ipc_client.send_interview(
            agent_id=agent_id,
            prompt=prompt,
            platform=platform,
            timeout=timeout
        )

        if response.status.value == "completed":
            return {
                "success": True,
                "agent_id": agent_id,
                "prompt": prompt,
                "result": response.result,
                "timestamp": response.timestamp
            }
        else:
            return {
                "success": False,
                "agent_id": agent_id,
                "prompt": prompt,
                "error": response.error,
                "timestamp": response.timestamp
            }
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def interview_agents_batch(
        cls,
        simulation_id: str,
        interviews: List[Dict[str, Any]],
        platform: str = None,
        timeout: float = 120.0
    ) -> Dict[str, Any]:
        """
        Batch interview multiple Agents

        Args:
            simulation_id: Simulation ID
            interviews: List of interviews, each element contains {"agent_id": int, "prompt": str, "platform": str(optional)}
            platform: Default platform (optional, overridden by each interview item's platform)
                - "twitter": default only interview Twitter platform
                - "reddit": default only interview Reddit platform
                - None: interview each Agent on both platforms simultaneously in dual-platform simulations
            timeout: Timeout (seconds)

        Returns:
            Batch interview result dict

        Raises:
            ValueError: Simulation does not exist or environment not running
            TimeoutError: Timeout waiting for response
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        if not os.path.exists(sim_dir):
            raise ValueError(f"Simulation does not exist: {simulation_id}")

        ipc_client = SimulationIPCClient(sim_dir)

        if not ipc_client.check_env_alive():
            raise ValueError(f"Simulation environment not running or closed, cannot execute Interview: {simulation_id}")

        logger.info(f"Send batch Interview command: simulation_id={simulation_id}, count={len(interviews)}, platform={platform}")

        response = ipc_client.send_batch_interview(
            interviews=interviews,
            platform=platform,
            timeout=timeout
        )

        if response.status.value == "completed":
            return {
                "success": True,
                "interviews_count": len(interviews),
                "result": response.result,
                "timestamp": response.timestamp
            }
        else:
            return {
                "success": False,
                "interviews_count": len(interviews),
                "error": response.error,
                "timestamp": response.timestamp
            }
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def interview_all_agents(
        cls,
        simulation_id: str,
        prompt: str,
        platform: str = None,
        timeout: float = 180.0
    ) -> Dict[str, Any]:
        """
        Interview all Agents (global interview)

        Interview all Agents in the simulation using the same question

        Args:
            simulation_id: Simulation ID
            prompt: Interview question (all Agents use the same question)
            platform: Specify platform (optional)
                - "twitter": only interview Twitter platform
                - "reddit": only interview Reddit platform
                - None: interview each Agent on both platforms simultaneously in dual-platform simulations
            timeout: Timeout (seconds)

        Returns:
            Global interview result dict
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        if not os.path.exists(sim_dir):
            raise ValueError(f"Simulation does not exist: {simulation_id}")

        # Get all Agent information from config file
        config_path = os.path.join(sim_dir, "simulation_config.json")
        if not os.path.exists(config_path):
            raise ValueError(f"Simulation config does not exist: {simulation_id}")

        with open(config_path, 'r', encoding='utf-8') as f:
            config = json.load(f)

        agent_configs = config.get("agent_configs", [])
        if not agent_configs:
            raise ValueError(f"No agents in simulation config: {simulation_id}")

        # Build batch interview list
        interviews = []
        for agent_config in agent_configs:
            agent_id = agent_config.get("agent_id")
            if agent_id is not None:
                interviews.append({
                    "agent_id": agent_id,
                    "prompt": prompt
                })

        logger.info(f"Send global Interview command: simulation_id={simulation_id}, agent_count={len(interviews)}, platform={platform}")

        return cls.interview_agents_batch(
            simulation_id=simulation_id,
            interviews=interviews,
            platform=platform,
            timeout=timeout
        )
    
    @classmethod
    @owned('simulation', 'simulation_id')
    def close_completed_run_for_ensemble(cls, simulation_id):
        """Retire a locally owned interview environment before runtime admission."""
        from ..models.task import TaskManager
        from .task_execution import ACTIVE, TaskBusy
        tasks = TaskManager()
        monitor = None
        with tasks.runtime.gate():
            binding = tasks.runtime.binding('simulation-runtime:' + simulation_id)
            task = tasks.runtime.get(binding['task_id']) if binding else None
            if not task or task['status'] not in ACTIVE or task['task_type'] != 'simulation_run':
                return
            state = cls.get_run_state(simulation_id)
            execution = (getattr(state, 'execution', None) or {})
            attempt = tasks.runtime.handles.get(task['task_id'])
            if (not state or state.runner_status != RunnerStatus.COMPLETED or not attempt
                    or execution.get('task_id') != attempt.task_id
                    or execution.get('attempt_id') != attempt.attempt_id):
                return  # Active, remote or unknown owners retain their admission fence.
            tasks.runtime.validate(attempt)
            process = cls._processes.get(simulation_id)
            monitor = cls._monitor_threads.get(simulation_id)
            if process and process.poll() is None:
                cls.close_simulation_env(simulation_id, timeout=15)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    raise TaskBusy('completed_environment_closing') from None
        # The owning monitor needs the gate to publish its final completed state.
        # Never terminalize its task ourselves or replace a still-active owner.
        if monitor and monitor is not threading.current_thread():
            monitor.join(timeout=5)

    @classmethod
    @owned('simulation', 'simulation_id')
    def close_simulation_env(
        cls,
        simulation_id: str,
        timeout: float = 30.0
    ) -> Dict[str, Any]:
        """
        Close simulation environment (not stop simulation process)
        
        Send close environment command to simulation to gracefully exit command wait mode
        
        Args:
            simulation_id: Simulation ID
            timeout: Timeout (seconds)
            
        Returns:
            Operation result dict
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        if not os.path.exists(sim_dir):
            raise ValueError(f"Simulation does not exist: {simulation_id}")
        
        ipc_client = SimulationIPCClient(sim_dir)
        
        if not ipc_client.check_env_alive():
            return {
                "success": True,
                "message": "Environment already closed"
            }
        
        logger.info(f"Send close environment command: simulation_id={simulation_id}")
        
        try:
            response = ipc_client.send_close_env(timeout=timeout)
            
            return {
                "success": response.status.value == "completed",
                "message": "Close environment command sent",
                "result": response.result,
                "timestamp": response.timestamp
            }
        except TimeoutError:
            # Timeout may be because environment is closing
            return {
                "success": True,
                "message": "Close environment command sent (timeout waiting for response, environment may be closing)"
            }
    
    @classmethod
    def _get_interview_history_from_db(
        cls,
        db_path: str,
        platform_name: str,
        agent_id: Optional[int] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """Get Interview history from single database"""
        import sqlite3
        
        if not os.path.exists(db_path):
            return []
        
        results = []
        
        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            
            if agent_id is not None:
                cursor.execute("""
                    SELECT user_id, info, created_at
                    FROM trace
                    WHERE action = 'interview' AND user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                """, (agent_id, limit))
            else:
                cursor.execute("""
                    SELECT user_id, info, created_at
                    FROM trace
                    WHERE action = 'interview'
                    ORDER BY created_at DESC
                    LIMIT ?
                """, (limit,))
            
            for user_id, info_json, created_at in cursor.fetchall():
                try:
                    info = json.loads(info_json) if info_json else {}
                except json.JSONDecodeError:
                    info = {"raw": info_json}
                
                results.append({
                    "agent_id": user_id,
                    "response": info.get("response", info),
                    "prompt": info.get("prompt", ""),
                    "timestamp": created_at,
                    "platform": platform_name
                })
            
            conn.close()
            
        except Exception as e:
            logger.error(f"Failed to read Interview history ({platform_name}): {e}")
        
        return results

    @classmethod
    @owned('simulation', 'simulation_id')
    def get_interview_history(
        cls,
        simulation_id: str,
        platform: str = None,
        agent_id: Optional[int] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Get Interview history records (read from database)
        
        Args:
            simulation_id: Simulation ID
            platform: Platform type (reddit/twitter/None)
                - "reddit": only get Reddit platform history
                - "twitter": only get Twitter platform history
                - None: get all history from both platforms
            agent_id: Specify Agent ID (optional, only get history for that Agent)
            limit: Return count limit per platform
            
        Returns:
            Interview history records list
        """
        sim_dir = os.path.join(cls.RUN_STATE_DIR, simulation_id)
        
        results = []
        
        # Determine platforms to query
        if platform in ("reddit", "twitter"):
            platforms = [platform]
        else:
            # When platform not specified, query both platforms
            platforms = ["twitter", "reddit"]
        
        for p in platforms:
            db_path = os.path.join(sim_dir, f"{p}_simulation.db")
            platform_results = cls._get_interview_history_from_db(
                db_path=db_path,
                platform_name=p,
                agent_id=agent_id,
                limit=limit
            )
            results.extend(platform_results)
        
        # Sort by time in descending order
        results.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        
        # If queried multiple platforms, limit total count
        if len(platforms) > 1 and len(results) > limit:
            results = results[:limit]
        
        return results
