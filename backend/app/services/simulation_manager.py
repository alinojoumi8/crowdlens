"""
OASIS Simulation Manager
Manage Twitter and Reddit dual-platform parallel simulations
Use preset scripts + LLM intelligent generation of config parameters
"""

from .quota_io import open, write_text

from ..services.workspace import owned, require, register, visible

import concurrent.futures
import os
import json
import shutil
import threading
from contextlib import contextmanager
from contextvars import copy_context
from typing import TYPE_CHECKING, Dict, Any, List, Optional
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

if TYPE_CHECKING:
    from ..storage.neo4j_storage import GraphStorage

from ..config import Config
from .task_execution import OwnershipLost, simulation_write, publication_guard
from .workflow_execution import WorkflowHalt
from ..utils.logger import get_logger
from ..utils.timing import PhaseTimer
from .entity_reader import EntityReader, FilteredEntities
from .oasis_profile_generator import OasisProfileGenerator, OasisAgentProfile
from .simulation_config_generator import SimulationConfigGenerator, SimulationParameters
from .forecasting import ForecastSettings, normalize_forecast_settings
from ..models.case import normalize_prediction_settings

logger = get_logger('crowdlens.simulation')


class SimulationStatus(str, Enum):
    """Simulation status"""
    CREATED = "created"
    PREPARING = "preparing"
    READY = "ready"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"      # Simulation manually stopped
    COMPLETED = "completed"  # Simulation completed naturally
    FAILED = "failed"


class PlatformType(str, Enum):
    """Platform type"""
    TWITTER = "twitter"
    REDDIT = "reddit"


@dataclass
class SimulationState:
    """Simulation status"""
    simulation_id: str
    project_id: str
    graph_id: str
    
    # Platform enabled state
    enable_twitter: bool = True
    enable_reddit: bool = True
    
    # Status
    status: SimulationStatus = SimulationStatus.CREATED
    
    # Preparation phase data
    entities_count: int = 0
    profiles_count: int = 0
    entity_types: List[str] = field(default_factory=list)
    
    # Config generation information
    config_generated: bool = False
    participant_selection: Dict[str, Any] = field(default_factory=dict)
    config_reasoning: str = ""
    
    # Runtime data
    current_round: int = 0
    twitter_status: str = "not_started"
    reddit_status: str = "not_started"
    
    # Timestamps
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    
    # Error message
    error: Optional[str] = None

    # Forecast configuration
    forecast_mode: str = "general"
    forecast_horizon: str = "medium_term"
    prediction_target: Dict[str, Any] = field(default_factory=dict)
    scenario_pack: str = "baseline_adverse_favorable"
    ensemble_runs: int = 5
    memory_mode: str = "practical"
    prediction_settings: Dict[str, Any] = field(default_factory=dict)
    report_mode: str = "litigation_case"
    report_depth: str = "standard"
    timings: Dict[str, Any] = field(default_factory=dict)
    branch_metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Complete status dict (internal use)"""
        return {
            "simulation_id": self.simulation_id,
            "project_id": self.project_id,
            "graph_id": self.graph_id,
            "enable_twitter": self.enable_twitter,
            "enable_reddit": self.enable_reddit,
            "status": self.status.value,
            "entities_count": self.entities_count,
            "profiles_count": self.profiles_count,
            "entity_types": self.entity_types,
            "participant_selection": self.participant_selection,
            "config_generated": self.config_generated,
            "config_reasoning": self.config_reasoning,
            "current_round": self.current_round,
            "twitter_status": self.twitter_status,
            "reddit_status": self.reddit_status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "error": self.error,
            "forecast_mode": self.forecast_mode,
            "forecast_horizon": self.forecast_horizon,
            "prediction_target": self.prediction_target,
            "scenario_pack": self.scenario_pack,
            "ensemble_runs": self.ensemble_runs,
            "memory_mode": self.memory_mode,
            "prediction_settings": self.prediction_settings,
            "report_mode": self.report_mode,
            "report_depth": self.report_depth,
            "timings": self.timings,
            "branch_metadata": self.branch_metadata,
        }
    
    def to_simple_dict(self) -> Dict[str, Any]:
        """Simplified status dict (API return use)"""
        return {
            "simulation_id": self.simulation_id,
            "project_id": self.project_id,
            "graph_id": self.graph_id,
            "status": self.status.value,
            "entities_count": self.entities_count,
            "profiles_count": self.profiles_count,
            "entity_types": self.entity_types,
            "participant_selection": self.participant_selection,
            "config_generated": self.config_generated,
            "error": self.error,
            "forecast_mode": self.forecast_mode,
            "forecast_horizon": self.forecast_horizon,
            "prediction_target": self.prediction_target,
            "scenario_pack": self.scenario_pack,
            "ensemble_runs": self.ensemble_runs,
            "memory_mode": self.memory_mode,
            "prediction_settings": self.prediction_settings,
            "report_mode": self.report_mode,
            "report_depth": self.report_depth,
            "timings": self.timings,
            "branch_metadata": self.branch_metadata,
        }


class SimulationManager:
    """
    Simulation Manager
    
    Core Functions:
    1. Read entities from graph and filter
    2. Generate OASIS Agent Profile
    3. Use LLM intelligent generation of simulation config parameters
    4. Prepare all files required by preset scripts
    """
    
    # Simulation data storage directory
    SIMULATION_DATA_DIR = os.path.join(
        os.path.dirname(__file__), 
        '../../uploads/simulations'
    )
    
    def __init__(self):
        # Ensure directory exists
        os.makedirs(self.SIMULATION_DATA_DIR, exist_ok=True)
        
        # In-memory simulation state cache
        self._simulations: Dict[str, SimulationState] = {}
    
    @owned('simulation', 'simulation_id')
    def _get_simulation_dir(self, simulation_id: str) -> str:
        """Get simulation data directory"""
        sim_dir = os.path.join(self.SIMULATION_DATA_DIR, simulation_id)
        os.makedirs(sim_dir, exist_ok=True)
        return sim_dir
    
    @simulation_write
    def _save_simulation_state(self, state: SimulationState):
        """Save simulation state to file"""
        require('simulation', state.simulation_id)
        require('project', state.project_id)
        require('graph', state.graph_id)
        sim_dir = self._get_simulation_dir(state.simulation_id)
        state_file = os.path.join(sim_dir, "state.json")
        
        state.updated_at = datetime.now().isoformat()
        
        write_text(state_file, json.dumps(state.to_dict(), ensure_ascii=False, indent=2))
        
        self._simulations[state.simulation_id] = state
    
    @owned('simulation', 'simulation_id')
    def _load_simulation_state(self, simulation_id: str) -> Optional[SimulationState]:
        """Load simulation state from file"""
        # Filesystem state may have been repaired by another backend.
        
        sim_dir = self._get_simulation_dir(simulation_id)
        state_file = os.path.join(sim_dir, "state.json")
        
        if not os.path.exists(state_file):
            return None
        
        with open(state_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        state = SimulationState(
            simulation_id=simulation_id,
            project_id=data.get("project_id", ""),
            graph_id=data.get("graph_id", ""),
            enable_twitter=data.get("enable_twitter", True),
            enable_reddit=data.get("enable_reddit", True),
            status=SimulationStatus(data.get("status", "created")),
            entities_count=data.get("entities_count", 0),
            profiles_count=data.get("profiles_count", 0),
            entity_types=data.get("entity_types", []),
            participant_selection=data.get("participant_selection", {}),
            config_generated=data.get("config_generated", False),
            config_reasoning=data.get("config_reasoning", ""),
            current_round=data.get("current_round", 0),
            twitter_status=data.get("twitter_status", "not_started"),
            reddit_status=data.get("reddit_status", "not_started"),
            created_at=data.get("created_at", datetime.now().isoformat()),
            updated_at=data.get("updated_at", datetime.now().isoformat()),
            error=data.get("error"),
            forecast_mode=data.get("forecast_mode", "general"),
            forecast_horizon=data.get("forecast_horizon", "medium_term"),
            prediction_target=data.get("prediction_target", {}),
            scenario_pack=data.get("scenario_pack", "baseline_adverse_favorable"),
            ensemble_runs=data.get("ensemble_runs", 5),
            memory_mode=data.get("memory_mode", "practical"),
            prediction_settings=data.get("prediction_settings", {}),
            report_mode=data.get("report_mode", "litigation_case"),
            report_depth=data.get("report_depth", "standard"),
            timings=data.get("timings", {}),
            branch_metadata=data.get("branch_metadata") if isinstance(data.get("branch_metadata"), dict) else {},
        )
        
        self._simulations[simulation_id] = state
        return state
    
    @owned('graph', 'graph_id')
    @owned('project', 'project_id')
    def create_simulation(
        self,
        project_id: str,
        graph_id: str,
        enable_twitter: bool = True,
        enable_reddit: bool = True,
        prediction_settings: Optional[Dict[str, Any]] = None,
    ) -> SimulationState:
        """
        Create new simulation
        
        Args:
            project_id: Project ID
            graph_id: Graph ID
            enable_twitter: Whether to enable Twitter simulation
            enable_reddit: Whether to enable Reddit simulation
            
        Returns:
            SimulationState
        """
        import uuid
        simulation_id = f"sim_{uuid.uuid4().hex[:12]}"
        
        register('simulation', simulation_id, parents=[('project', project_id), ('graph', graph_id)])
        raw_pred = prediction_settings if isinstance(prediction_settings, dict) else {}
        normalized_pred = normalize_prediction_settings(prediction_settings)
        raw_runtime_mode = str(raw_pred.get("runtime_mode") or "").strip().lower()
        if raw_runtime_mode:
            normalized_pred["runtime_mode"] = raw_runtime_mode
        if "use_llm_for_profiles" in raw_pred and raw_pred["use_llm_for_profiles"] is not None:
            normalized_pred["use_llm_for_profiles"] = bool(raw_pred["use_llm_for_profiles"])
        state = SimulationState(
            simulation_id=simulation_id,
            project_id=project_id,
            graph_id=graph_id,
            enable_twitter=enable_twitter,
            enable_reddit=enable_reddit,
            status=SimulationStatus.CREATED,
            prediction_settings=normalized_pred,
        )
        state.report_mode = state.prediction_settings.get("report_mode", "litigation_case")
        state.report_depth = state.prediction_settings.get("report_depth", "standard")
        
        self._save_simulation_state(state)
        logger.info(f"Create simulation: {simulation_id}, project={project_id}, graph={graph_id}")
        
        return state
    
    @owned('simulation', 'simulation_id')
    def prepare_simulation(
        self,
        simulation_id: str,
        simulation_requirement: str,
        document_text: str,
        defined_entity_types: Optional[List[str]] = None,
        use_llm_for_profiles: bool = True,
        progress_callback: Optional[callable] = None,
        parallel_profile_count: int = None,
        storage: 'GraphStorage' = None,
        forecast_settings: Optional[ForecastSettings] = None,
        prediction_settings: Optional[Dict[str, Any]] = None,
    ) -> SimulationState:
        """
        Prepare simulation environment (fully automated)
        
        Steps:
        1. Read and filter entities from graph
        2. Generate OASIS Agent Profile for each entity (optional LLM enhancement, parallel support)
        3. Use LLM intelligent generation of simulation config parameters (time, activity, speaking frequency, etc.)
        4. Save config files and Profile files
        5. Copy preset scripts to simulation directory
        
        Args:
            simulation_id: Simulation ID
            simulation_requirement: Simulation requirement description (for LLM config generation)
            document_text: Original document content (for LLM background understanding)
            defined_entity_types: Predefined entity types (optional)
            use_llm_for_profiles: Whether to use LLM to generate detailed profiles
            progress_callback: Progress callback function (stage, progress, message)
            parallel_profile_count: Number of parallel profile generations, default 3
            
        Returns:
            SimulationState
        """
        state = self._load_simulation_state(simulation_id)
        if not state:
            raise ValueError(f"Simulation does not exist: {simulation_id}")

        timing = PhaseTimer("simulation_prepare", metadata={"simulation_id": simulation_id})
        progress_lock = threading.Lock()

        @contextmanager
        def locked_phase(name: str, label: str, metadata: Optional[Dict[str, Any]] = None):
            with progress_lock:
                timing.start(name, label=label, metadata=metadata)
            try:
                yield
            except Exception as exc:
                with progress_lock:
                    timing.finish(name, status="failed", error=str(exc))
                raise
            else:
                with progress_lock:
                    timing.finish(name)

        def emit_progress(stage: str, progress: int, message: str, **kwargs):
            if progress_callback:
                with progress_lock:
                    snap = timing.snapshot()
                    progress_callback(stage, progress, message, timing=snap, **kwargs)

        try:
            state.status = SimulationStatus.PREPARING
            if forecast_settings is None:
                forecast_settings = normalize_forecast_settings(
                    {},
                    simulation_requirement=simulation_requirement,
                    entity_types=state.entity_types,
                )
            state.forecast_mode = forecast_settings.forecast_mode
            state.forecast_horizon = forecast_settings.forecast_horizon
            state.prediction_target = forecast_settings.prediction_target
            state.scenario_pack = forecast_settings.scenario_pack
            state.ensemble_runs = forecast_settings.ensemble_runs
            state.memory_mode = forecast_settings.memory_mode
            raw_prediction_settings = prediction_settings if prediction_settings is not None else state.prediction_settings
            raw_runtime_mode = str((raw_prediction_settings or {}).get("runtime_mode") or "").strip().lower()
            raw_use_llm = (raw_prediction_settings or {}).get("use_llm_for_profiles")
            state.prediction_settings = normalize_prediction_settings(raw_prediction_settings)
            if raw_runtime_mode:
                state.prediction_settings["runtime_mode"] = raw_runtime_mode
            if raw_use_llm is not None:
                state.prediction_settings["use_llm_for_profiles"] = bool(raw_use_llm)
            state.report_mode = state.prediction_settings.get("report_mode", state.report_mode)
            state.report_depth = state.prediction_settings.get("report_depth", state.report_depth)
            state.timings = {**(state.timings or {}), "simulation_prepare": timing.snapshot()}
            self._save_simulation_state(state)
            
            sim_dir = self._get_simulation_dir(simulation_id)
            
            # ========== Phase 1: Read and filter entities ==========
            emit_progress("reading", 0, "Connecting to graph...")

            if not storage:
                raise ValueError("storage (GraphStorage) is required for prepare_simulation")
            reader = EntityReader(storage)

            emit_progress("reading", 30, "Reading node data...")

            with timing.time("read_entities", label="Read and filter graph entities"):
                filtered = reader.filter_defined_entities(
                    graph_id=state.graph_id,
                    defined_entity_types=defined_entity_types,
                    enrich_with_edges=True
                )
            from .participant_selection import select_participants
            filtered.entities, state.participant_selection = select_participants(
                filtered.entities, state.prediction_settings,
                legal_case=state.forecast_mode == "legal_case" or state.report_mode == "legal_case")
            filtered.filtered_count = len(filtered.entities)
            filtered.entity_types = {
                entity.get_entity_type() or "Unknown"
                for entity in filtered.entities
            }
            
            state.entities_count = filtered.filtered_count
            state.entity_types = list(filtered.entity_types)
            self._save_simulation_state(state)
            
            emit_progress(
                "reading", 100,
                f"Completed, total {filtered.filtered_count} entities",
                current=filtered.filtered_count,
                total=filtered.filtered_count
            )
            
            if filtered.filtered_count == 0:
                state.status = SimulationStatus.FAILED
                state.error = "No entities matching criteria found, check if graph is correctly constructed"
                state.timings = {**(state.timings or {}), "simulation_prepare": timing.fail(state.error)}
                self._save_simulation_state(state)
                return state
            
            # ========== Phase 2 & 3: Generate Agent Profiles and Simulation Config concurrently ==========
            total_entities = len(filtered.entities)
            preset_name = str(state.prediction_settings.get("preset") or "").strip().lower()
            is_fast_preset = (
                raw_runtime_mode == "fast"
                or state.report_depth == "fast"
                or preset_name.startswith("quick_")
            )
            if raw_use_llm is False:
                effective_use_llm_for_profiles = False
            elif use_llm_for_profiles is None:
                effective_use_llm_for_profiles = not is_fast_preset
            else:
                effective_use_llm_for_profiles = bool(use_llm_for_profiles)

            emit_progress(
                "generating_profiles", 0,
                "Starting generation...",
                current=0,
                total=total_entities
            )
            emit_progress(
                "generating_config", 0,
                "Analyzing simulation requirements...",
                current=0,
                total=3
            )

            forecast_dict = forecast_settings.to_dict()
            generator = OasisProfileGenerator(
                storage=storage,
                graph_id=state.graph_id,
                forecast_settings=forecast_dict,
            )

            def profile_progress(current, total, msg):
                emit_progress(
                    "generating_profiles",
                    int(current / total * 100),
                    msg,
                    current=current,
                    total=total,
                    item_name=msg
                )

            realtime_output_path = None
            realtime_platform = "reddit"
            if state.enable_reddit:
                realtime_output_path = os.path.join(sim_dir, "reddit_profiles.json")
                realtime_platform = "reddit"
            elif state.enable_twitter:
                realtime_output_path = os.path.join(sim_dir, "twitter_profiles.csv")
                realtime_platform = "twitter"

            def _run_profiles():
                with locked_phase("generate_profiles", "Generate agent profiles", {"entity_count": total_entities}):
                    return generator.generate_profiles_from_entities(
                        entities=filtered.entities,
                        use_llm=effective_use_llm_for_profiles,
                        progress_callback=profile_progress,
                        graph_id=state.graph_id,
                        parallel_count=parallel_profile_count or state.prediction_settings.get('profile_parallelism', 3),
                        realtime_output_path=realtime_output_path,
                        output_platform=realtime_platform,
                    )

            def _run_config():
                config_generator = SimulationConfigGenerator()
                emit_progress(
                    "generating_config", 30,
                    "Calling LLM to generate config...",
                    current=1,
                    total=3
                )
                with locked_phase("generate_config", "Generate simulation config", {"entity_count": total_entities}):
                    return config_generator.generate_config(
                        simulation_id=simulation_id,
                        project_id=state.project_id,
                        graph_id=state.graph_id,
                        simulation_requirement=simulation_requirement,
                        document_text=document_text,
                        entities=filtered.entities,
                        enable_twitter=state.enable_twitter,
                        enable_reddit=state.enable_reddit,
                        forecast_settings=forecast_dict,
                        prediction_settings=state.prediction_settings,
                    )

            executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)
            halted = False
            try:
                profiles_future = executor.submit(copy_context().run, _run_profiles)
                config_future = executor.submit(copy_context().run, _run_config)
                profiles = profiles_future.result()
                sim_params = config_future.result()
            except (OwnershipLost, WorkflowHalt):
                halted = True
                raise
            finally:
                executor.shutdown(wait=not halted, cancel_futures=halted)

            state.profiles_count = len(profiles)

            emit_progress(
                "generating_profiles", 95,
                "Saving Profile files...",
                current=total_entities,
                total=total_entities
            )

            with locked_phase("save_profiles", "Persist generated profiles", {"profile_count": len(profiles)}):
                if state.enable_reddit:
                    generator.save_profiles(
                        profiles=profiles,
                        file_path=os.path.join(sim_dir, "reddit_profiles.json"),
                        platform="reddit"
                    )

                if state.enable_twitter:
                    # Twitter uses CSV format! This is OASIS requirement
                    generator.save_profiles(
                        profiles=profiles,
                        file_path=os.path.join(sim_dir, "twitter_profiles.csv"),
                        platform="twitter"
                    )

            emit_progress(
                "generating_profiles", 100,
                f"Completed, total {len(profiles)} Profiles",
                current=len(profiles),
                total=len(profiles)
            )

            emit_progress(
                "generating_config", 70,
                "Saving config files...",
                current=2,
                total=3
            )

            # Save config files
            config_path = os.path.join(sim_dir, "simulation_config.json")
            with publication_guard(), locked_phase("save_config", "Persist simulation config"):
                config_data = sim_params.to_dict()
                config_data['participant_selection'] = state.participant_selection
                if raw_runtime_mode:
                    config_data['runtime_mode'] = raw_runtime_mode
                from ..models.project import ProjectManager
                project = ProjectManager.get_project(state.project_id) if state.project_id else None
                if project:
                    if project.case_id:
                        config_data.setdefault('case_id', project.case_id)
                    if project.case_version_id:
                        config_data.setdefault('case_version_id', project.case_version_id)
                write_text(config_path, json.dumps(config_data, ensure_ascii=False, indent=2))
            
            state.config_generated = True
            state.config_reasoning = sim_params.generation_reasoning
            
            emit_progress(
                "generating_config", 100,
                "Config generation completed",
                current=3,
                total=3
            )
            
            # Note: Run scripts remain in backend/scripts/ directory, no longer copy to simulation directory
            # When starting simulation, simulation_runner runs scripts from scripts/ directory
            
            # Update status
            state.status = SimulationStatus.READY
            timing_summary = timing.complete(metadata={
                "entities_count": state.entities_count,
                "profiles_count": state.profiles_count,
                "config_generated": state.config_generated,
            })
            state.timings = {**(state.timings or {}), "simulation_prepare": timing_summary}
            self._save_simulation_state(state)
            
            logger.info(f"Simulation preparation completed: {simulation_id}, "
                       f"entities={state.entities_count}, profiles={state.profiles_count}")
            
            return state
            
        except Exception as e:
            logger.error(f"Simulation preparation failed: {simulation_id}, error={str(e)}")
            import traceback
            logger.error(traceback.format_exc())
            state.status = SimulationStatus.FAILED
            state.error = str(e)
            state.timings = {**(state.timings or {}), "simulation_prepare": timing.fail(str(e))}
            self._save_simulation_state(state)
            raise
    
    @owned('simulation', 'simulation_id')
    def get_simulation(self, simulation_id: str) -> Optional[SimulationState]:
        """Get simulation state"""
        return self._load_simulation_state(simulation_id)
    
    @owned('project', 'project_id')
    def list_simulations(self, project_id: Optional[str] = None) -> List[SimulationState]:
        """List all simulations"""
        simulations = []
        
        if os.path.exists(self.SIMULATION_DATA_DIR):
            for sim_id in os.listdir(self.SIMULATION_DATA_DIR):
                if not visible('simulation', sim_id):
                    continue
                # Skip hidden files (such as .DS_Store) and non-directory files
                sim_path = os.path.join(self.SIMULATION_DATA_DIR, sim_id)
                if sim_id.startswith('.') or not os.path.isdir(sim_path):
                    continue
                
                state = self._load_simulation_state(sim_id)
                if state:
                    if project_id is None or state.project_id == project_id:
                        simulations.append(state)
        
        return simulations
    
    @owned('simulation', 'simulation_id')
    def get_profiles(self, simulation_id: str, platform: str = "reddit") -> List[Dict[str, Any]]:
        """Get Agent Profiles for simulation"""
        state = self._load_simulation_state(simulation_id)
        if not state:
            raise ValueError(f"Simulation does not exist: {simulation_id}")
        
        sim_dir = self._get_simulation_dir(simulation_id)
        profile_path = os.path.join(sim_dir, f"{platform}_profiles.json")
        
        if not os.path.exists(profile_path):
            return []
        
        with open(profile_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    @owned('simulation', 'simulation_id')
    def get_simulation_config(self, simulation_id: str) -> Optional[Dict[str, Any]]:
        """Get simulation config"""
        sim_dir = self._get_simulation_dir(simulation_id)
        config_path = os.path.join(sim_dir, "simulation_config.json")
        
        if not os.path.exists(config_path):
            return None
        
        with open(config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    @owned('simulation', 'simulation_id')
    def get_run_instructions(self, simulation_id: str) -> Dict[str, str]:
        """Get run instructions"""
        sim_dir = self._get_simulation_dir(simulation_id)
        config_path = os.path.join(sim_dir, "simulation_config.json")
        scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../scripts'))
        
        return {
            "simulation_dir": sim_dir,
            "scripts_dir": scripts_dir,
            "config_file": config_path,
            "commands": {
                "twitter": f"python {scripts_dir}/run_twitter_simulation.py --config {config_path}",
                "reddit": f"python {scripts_dir}/run_reddit_simulation.py --config {config_path}",
                "parallel": f"python {scripts_dir}/run_parallel_simulation.py --config {config_path}",
            },
            "instructions": (
                f"1. Activate conda environment: activate your backend environment (cd backend && uv run ...)\n"
                f"2. Run simulation (scripts located in {scripts_dir}):\n"
                f"   - Run Twitter alone: python {scripts_dir}/run_twitter_simulation.py --config {config_path}\n"
                f"   - Run Reddit alone: python {scripts_dir}/run_reddit_simulation.py --config {config_path}\n"
                f"   - Run both platforms in parallel: python {scripts_dir}/run_parallel_simulation.py --config {config_path}"
            )
        }
