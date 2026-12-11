"""
Simulation-related API routes
Step2: Entity reading and filtering, OASIS simulation preparation and execution (fully automated)
"""

import concurrent.futures
import csv
from contextvars import copy_context
from datetime import datetime
import os
import json
import traceback
from flask import request, jsonify, send_file, current_app

from . import simulation_bp
from ..config import Config
from ..services.task_execution import TaskBusy
from ..services.entity_reader import EntityReader
from ..services.participant_selection import ParticipantSelectionError, validate_participant_ids
from ..services.oasis_profile_generator import OasisProfileGenerator
from ..services.simulation_manager import SimulationManager, SimulationStatus
from ..services.simulation_runner import SimulationRunner, RunnerStatus
from ..services.report_agent import ReportManager
from ..services.forecasting import normalize_forecast_settings
from ..services.economy import EconomyStore
from ..services.counterfactual_service import (
    CounterfactualError,
    compare_simulations,
    fork_simulation,
    list_simulation_branches,
)
from ..services.arena_engine import (
    ArenaError,
    audit_war_room_claim,
    get_arena_run,
    list_arena_runs,
    run_arena,
)
from ..models.case import normalize_prediction_settings
from ..utils.logger import get_logger
from ..models.project import ProjectManager

logger = get_logger('crowdlens.api.simulation')


def _unsafe_path_part(value) -> bool:
    value = str(value)
    return value in {".", ".."} or any(token in value for token in ("/", "\\", "\x00"))


@simulation_bp.before_request
def _reject_path_values():
    """simulation_id and platform become file path parts, so refuse path syntax."""
    body = request.get_json(silent=True)
    for source in (request.view_args or {}, request.args, body if isinstance(body, dict) else {}):
        for key in ('simulation_id', 'baseline_id', 'branch_id', 'arena_run_id'):
            candidate = source.get(key)
            if candidate is not None and _unsafe_path_part(candidate):
                return jsonify({"success": False, "error": "Invalid simulation id"}), 400
        platform = source.get('platform')
        if platform and platform not in ('twitter', 'reddit', 'parallel'):
            return jsonify({"success": False, "error": "Invalid platform"}), 400


# Interview prompt optimization prefix
# Adding this prefix can prevent agents from calling tools and reply directly with text
INTERVIEW_PROMPT_PREFIX = "Based on your persona, all your past memories and actions, reply directly to me with text without calling any tools:"


def optimize_interview_prompt(prompt: str) -> str:
    """
    Optimize Interview questions, add prefix to avoid agent calling tools
    
    Args:
        prompt: Original question
        
    Returns:
        Optimized question
    """
    if not prompt:
        return prompt
    # Avoid adding prefix repeatedly
    if prompt.startswith(INTERVIEW_PROMPT_PREFIX):
        return prompt
    return f"{INTERVIEW_PROMPT_PREFIX}{prompt}"


# ============== Entity reading interface ==============

@simulation_bp.route('/entities/<graph_id>', methods=['GET'])
def get_graph_entities(graph_id: str):
    """
    Get all entities from the knowledge graph (filtered)
    
    Only return nodes that match predefined entity types (nodes whose Labels are not just Entity)
    
    Query parameters:
        entity_types: comma-separated list of entity types (optional, for further filtering)
        enrich: whether to get related edge information (default true)
    """
    try:
        entity_types_str = request.args.get('entity_types', '')
        entity_types = [t.strip() for t in entity_types_str.split(',') if t.strip()] if entity_types_str else None
        enrich = request.args.get('enrich', 'true').lower() == 'true'
        
        logger.info(f"Get knowledge graph entities: graph_id={graph_id}, entity_types={entity_types}, enrich={enrich}")
        
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized")
        reader = EntityReader(storage)
        result = reader.filter_defined_entities(
            graph_id=graph_id,
            defined_entity_types=entity_types,
            enrich_with_edges=enrich
        )
        
        return jsonify({
            "success": True,
            "data": result.to_dict()
        })
        
    except Exception as e:
        logger.error(f"Failed to get knowledge graph entities: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/entities/<graph_id>/<entity_uuid>', methods=['GET'])
def get_entity_detail(graph_id: str, entity_uuid: str):
    """Get detailed information of a single entity"""
    try:
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized")
        reader = EntityReader(storage)
        entity = reader.get_entity_with_context(graph_id, entity_uuid)
        
        if not entity:
            return jsonify({
                "success": False,
                "error": f"Entity does not exist: {entity_uuid}"
            }), 404
        
        return jsonify({
            "success": True,
            "data": entity.to_dict()
        })
        
    except Exception as e:
        logger.error(f"Failed to get entity details: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/entities/<graph_id>/by-type/<entity_type>', methods=['GET'])
def get_entities_by_type(graph_id: str, entity_type: str):
    """Get all entities of specified type"""
    try:
        enrich = request.args.get('enrich', 'true').lower() == 'true'
        
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized")
        reader = EntityReader(storage)
        entities = reader.get_entities_by_type(
            graph_id=graph_id,
            entity_type=entity_type,
            enrich_with_edges=enrich
        )
        
        return jsonify({
            "success": True,
            "data": {
                "entity_type": entity_type,
                "count": len(entities),
                "entities": [e.to_dict() for e in entities]
            }
        })
        
    except Exception as e:
        logger.error(f"Failed to get entities: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


# ============== Simulation management interface ==============

@simulation_bp.route('/create', methods=['POST'])
def create_simulation():
    """
    Create new simulation
    
    Note: parameters like max_rounds are intelligently generated by LLM, no manual setting needed
    
    Request (JSON):
        {
            "project_id": "proj_xxxx",      // Required
            "graph_id": "crowdlens_xxxx",    // Optional, if not provided, get from project
            "enable_twitter": true,          // Optional, default true
            "enable_reddit": true            // Optional, default true
        }
    
    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "project_id": "proj_xxxx",
                "graph_id": "crowdlens_xxxx",
                "status": "created",
                "enable_twitter": true,
                "enable_reddit": true,
                "created_at": "2025-12-01T10:00:00"
            }
        }
    """
    try:
        data = request.get_json() or {}
        
        project_id = data.get('project_id')
        if not project_id:
            return jsonify({
                "success": False,
                "error": "Please provide project_id"
            }), 400
        
        project = ProjectManager.get_project(project_id)
        if not project:
            return jsonify({
                "success": False,
                "error": f"Project does not exist: {project_id}"
            }), 404
        
        graph_id = data.get('graph_id') or project.graph_id
        if not graph_id:
            return jsonify({
                "success": False,
                "error": "Project has not built knowledge graph yet, please call /api/graph/build first"
            }), 400
        
        if graph_id != project.graph_id:
            return jsonify(success=False, error='graph_scope_mismatch'), 409

        manager = SimulationManager()
        prediction_settings = normalize_prediction_settings(
            {
                **(project.prediction_settings or {}),
                **(data.get("prediction_settings") or {}),
                **data,
            }
        )
        state = manager.create_simulation(
            project_id=project_id,
            graph_id=graph_id,
            enable_twitter=data.get('enable_twitter', True),
            enable_reddit=data.get('enable_reddit', True),
            prediction_settings=prediction_settings,
        )
        
        return jsonify({
            "success": True,
            "data": state.to_dict()
        })
        
    except Exception as e:
        logger.error(f"Failed to create simulation: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


def _preparation_task(simulation_id: str):
    """Read the current preparation owner before interpreting leftover files."""
    from ..models.task import TaskManager

    runtime = TaskManager().runtime
    with runtime.gate():
        runtime.reconcile(raise_on_error=False)
        binding = runtime.binding('simulation:' + simulation_id)
        task = runtime.get(binding['task_id']) if binding else None
        if task and task.get('task_type') == 'simulation_prepare':
            return task
    return None


def _check_simulation_prepared(simulation_id: str) -> tuple:
    """
    Check if simulation is ready
    
    Check conditions:
    1. state.json exists and status is "ready"
    2. Required files exist: reddit_profiles.json, twitter_profiles.csv, simulation_config.json
    
    Note: run scripts (run_*.py) remain in backend/scripts/ directory, no longer copied to simulation directory
    
    Args:
        simulation_id: Simulation ID
        
    Returns:
        (is_prepared: bool, info: dict)
    """
    import os
    from ..config import Config

    task = _preparation_task(simulation_id)
    if task and task['status'] != 'completed':
        return False, {"reason": task.get('error') or 'Preparation attempt has not completed',
                       "status": task['status'], "task_id": task['task_id']}
    
    simulation_dir = os.path.join(Config.OASIS_SIMULATION_DATA_DIR, simulation_id)
    
    # Check if directory exists
    if not os.path.exists(simulation_dir):
        return False, {"reason": "Simulation directory does not exist"}
    
    # Required file list (scripts not included, scripts are in backend/scripts/)
    required_files = [
        "state.json",
        "simulation_config.json",
        "reddit_profiles.json",
        "twitter_profiles.csv"
    ]
    
    # Check if files exist
    existing_files = []
    missing_files = []
    for f in required_files:
        file_path = os.path.join(simulation_dir, f)
        if os.path.exists(file_path):
            existing_files.append(f)
        else:
            missing_files.append(f)
    
    if missing_files:
        return False, {
            "reason": "Missing required files",
            "missing_files": missing_files,
            "existing_files": existing_files
        }
    
    # Check status in state.json
    state_file = os.path.join(simulation_dir, "state.json")
    try:
        import json
        with open(state_file, 'r', encoding='utf-8') as f:
            state_data = json.load(f)
        
        status = state_data.get("status", "")
        config_generated = state_data.get("config_generated", False)
        
        # Detailed logs
        logger.debug(f"Detect simulation preparation status: {simulation_id}, status={status}, config_generated={config_generated}")
        
        # Files may belong to an earlier preparation. Only a published usable
        # state establishes readiness; status inspection never promotes it.
        prepared_statuses = ["ready", "running", "completed", "stopped", "paused"]
        if status in prepared_statuses and config_generated:
            # Get file statistics
            profiles_file = os.path.join(simulation_dir, "reddit_profiles.json")
            config_file = os.path.join(simulation_dir, "simulation_config.json")
            
            profiles_count = 0
            if os.path.exists(profiles_file):
                with open(profiles_file, 'r', encoding='utf-8') as f:
                    profiles_data = json.load(f)
                    profiles_count = len(profiles_data) if isinstance(profiles_data, list) else 0
            
            logger.info(f"Simulation {simulation_id} Detection result: HasPreparation complete (status={status}, config_generated={config_generated})")
            return True, {
                "status": status,
                "entities_count": state_data.get("entities_count", 0),
                "profiles_count": profiles_count,
                "entity_types": state_data.get("entity_types", []),
                "config_generated": config_generated,
                "created_at": state_data.get("created_at"),
                "updated_at": state_data.get("updated_at"),
                "existing_files": existing_files
            }
        else:
            logger.warning(f"Simulation {simulation_id} Detection result: Has notPreparation complete (status={status}, config_generated={config_generated})")
            return False, {
                "reason": f"Status not in prepared list or config_generated is false: status={status}, config_generated={config_generated}",
                "status": status,
                "config_generated": config_generated
            }
            
    except Exception as e:
        return False, {"reason": f"Failed to read state file: {str(e)}"}


@simulation_bp.route('/prepare', methods=['POST'])
def prepare_simulation():
    """
    Prepare simulation environment (async task with LLM intelligent configuration generation).

    This is a time-consuming operation. The interface returns immediately with a task_id.
    Use GET /api/simulation/prepare/status to query progress.

    Features:
    - Automatically detect completed preparations to avoid duplicate generation
    - If already prepared, return existing results directly
    - Support forced regeneration (force_regenerate=true)

    Steps:
    1. Check if preparation is already complete
    2. Read and filter entities from knowledge graph
    3. Generate OASIS Agent Profile for each entity (with retry mechanism)
    4. LLM intelligently generates simulation configuration (with retry mechanism)
    5. Save configuration files and preset scripts
    
    Request (JSON):
        {
            "simulation_id": "sim_xxxx",                   // Required，Simulation ID
            "entity_types": ["Student", "PublicFigure"],  // Optional，Specified entity type
            "use_llm_for_profiles": true,                 // Optional，IsOtherwise useLLMGeneratepersona
            "parallel_profile_count": 5,                  // Optional, number of personas to generate in parallel, default 5
            "force_regenerate": false                     // Optional，ForceGenerate，Defaultfalse
        }
    
    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "task_id": "task_xxxx",           // Return for new tasks
                "status": "preparing|ready",
                "message": "Preparation task started|Preparation already completed",
                "already_prepared": true|false    // Is preparation complete
            }
        }
    """
    import threading
    import os
    from ..models.task import TaskManager, TaskStatus
    from ..config import Config
    
    try:
        data = request.get_json() or {}
        
        simulation_id = data.get('simulation_id')
        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400
        
        manager = SimulationManager()
        state = manager.get_simulation(simulation_id)
        
        if not state:
            return jsonify({
                "success": False,
                "error": f"Simulation does not exist: {simulation_id}"
            }), 404
        
        # Check if forced regeneration
        force_regenerate = data.get('force_regenerate', False)
        logger.info(f"Start processing /prepare Request: simulation_id={simulation_id}, force_regenerate={force_regenerate}")
        
        # Check if already prepared（Avoid duplicatesGenerate）
        if not force_regenerate:
            logger.debug(f"Check simulation {simulation_id} Is preparation complete...")
            is_prepared, prepare_info = _check_simulation_prepared(simulation_id)
            logger.debug(f"Check result: is_prepared={is_prepared}, prepare_info={prepare_info}")
            if is_prepared:
                requested_settings = {**(data.get('prediction_settings') or {}), **data}
                if 'activation_mode' in requested_settings:
                    requested_mode = normalize_prediction_settings({'activation_mode': requested_settings['activation_mode']})['activation_mode']
                    if requested_mode != (state.prediction_settings or {}).get('activation_mode', 'stochastic'):
                        return jsonify({'success': False, 'error': 'Prepared activation mode differs; create a new simulation or explicitly regenerate preparation.'}), 409
                if 'participant_ids' in requested_settings:
                    requested_ids = validate_participant_ids(requested_settings['participant_ids'])
                    if requested_ids != (state.prediction_settings or {}).get('participant_ids', []):
                        return jsonify(success=False, error='Participant selection differs from the prepared roster. Create a new simulation or explicitly regenerate preparation.'), 409
                logger.info(f"Simulation {simulation_id} has preparation complete, no need to regenerate")
                return jsonify({
                    "success": True,
                    "data": {
                        "simulation_id": simulation_id,
                        "status": "ready",
                        "message": "Preparation already completed，No need to repeatGenerate",
                        "already_prepared": True,
                        "prepare_info": prepare_info
                    }
                })
            else:
                logger.info(f"Simulation {simulation_id} has no preparation complete, preparing now")
        
        # Get necessary information from project
        project = ProjectManager.get_project(state.project_id)
        if not project:
            return jsonify({
                "success": False,
                "error": f"Project does not exist: {state.project_id}"
            }), 404
        
        # Get simulation requirements
        simulation_requirement = project.simulation_requirement or ""
        if not simulation_requirement:
            return jsonify({
                "success": False,
                "error": "Project missing simulation requirement description (simulation_requirement)"
            }), 400
        
        # Get document text
        document_text = ProjectManager.get_extracted_text(state.project_id) or ""
        
        state_prediction_settings = normalize_prediction_settings(
            {
                **(project.prediction_settings or {}),
                **(getattr(state, "prediction_settings", {}) or {}),
                **(data.get("prediction_settings") or {}),
                **data,
            }
        )
        entity_types_list = data.get('entity_types') or state_prediction_settings.get("entity_types_include")
        use_llm_for_profiles = data.get('use_llm_for_profiles', True)
        parallel_profile_count = data.get(
            'parallel_profile_count',
            state_prediction_settings.get("profile_parallelism", 5),
        )
        raw_forecast_settings = {
            **{key: data.get(key, getattr(state, key, None))
               for key in ("forecast_mode", "forecast_horizon", "prediction_target")},
            **{key: data.get(key, state_prediction_settings.get(key, getattr(state, key, None)))
               for key in ("scenario_pack", "ensemble_runs", "memory_mode")},
        }
        
        # ========== Get GraphStorage（Capture reference before background task starts） ==========
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized — check Neo4j connection")

        # ========== Synchronously get entity count（Before background task starts） ==========
        # This way frontend when callingprepareCan immediately getExpected total agents
        try:
            logger.info(f"Synchronously get entity count: graph_id={state.graph_id}")
            reader = EntityReader(storage)
            # Quickly read entities (no edge information, only statistics required)
            filtered_preview = reader.filter_defined_entities(
                graph_id=state.graph_id,
                defined_entity_types=entity_types_list,
                enrich_with_edges=False  # No edge information，Speed up
            )
            forecast_settings = normalize_forecast_settings(
                raw_forecast_settings,
                simulation_requirement=simulation_requirement,
                entity_types=filtered_preview.entity_types,
            )
            # Save entity count to status（For frontend to get immediately）
            from ..services.participant_selection import select_participants
            preview, state.participant_selection = select_participants(
                filtered_preview.entities, state_prediction_settings,
                legal_case=forecast_settings.forecast_mode == 'legal_case' or state.report_mode == 'legal_case')
            state.entities_count = len(preview)
            state.entity_types = list(dict.fromkeys(e.get_entity_type() or 'Unknown' for e in preview))
            logger.info(f"Expected entity count: {filtered_preview.filtered_count}, [type][model]: {filtered_preview.entity_types}")
        except ParticipantSelectionError:
            raise
        except Exception as e:
            if state_prediction_settings.get('participant_ids'):
                return jsonify(success=False, error='Unable to validate selected participants; retry when the graph is available'), 503
            logger.warning(f"Synchronously get entity countFailed（Will retry in background task）: {e}")
            # Failure does not affect subsequent process，Background task will retry
            forecast_settings = normalize_forecast_settings(
                raw_forecast_settings,
                simulation_requirement=simulation_requirement,
                entity_types=entity_types_list,
            )

        state.forecast_mode = forecast_settings.forecast_mode
        state.forecast_horizon = forecast_settings.forecast_horizon
        state.prediction_target = forecast_settings.prediction_target
        state.scenario_pack = forecast_settings.scenario_pack
        state.ensemble_runs = forecast_settings.ensemble_runs
        state.memory_mode = forecast_settings.memory_mode
        state.prediction_settings = state_prediction_settings
        state.report_mode = state_prediction_settings.get("report_mode", state.report_mode)
        state.report_depth = state_prediction_settings.get("report_depth", state.report_depth)
        
        # Create async task
        task_manager = TaskManager()
        task_id = task_manager.create_task(
            task_type="simulation_prepare",
            metadata={
                "simulation_id": simulation_id,
                "project_id": state.project_id
            },
            resources=[{"key":"simulation:"+simulation_id, "root":manager.SIMULATION_DATA_DIR}]
        )
        
        # Update simulation status（Include pre-fetched entity count）
        state.status = SimulationStatus.PREPARING
        state.config_generated = False
        state.error = None
        with task_manager.attempt(task_id).bind():
            manager._save_simulation_state(state)
        
        # Define background task
        def run_prepare():
            try:
                task_manager.update_task(
                    task_id,
                    status=TaskStatus.PROCESSING,
                    progress=0,
                    message="Start preparing simulation environment..."
                )
                
                # PrepareSimulation（With progress callback）
                # Store stage progress details
                stage_details = {}
                
                def progress_callback(stage, progress, message, **kwargs):
                    # Calculate total progress
                    stage_weights = {
                        "reading": (0, 20),           # 0-20%
                        "generating_profiles": (20, 70),  # 20-70%
                        "generating_config": (70, 90),    # 70-90%
                        "copying_scripts": (90, 100)       # 90-100%
                    }
                    
                    start, end = stage_weights.get(stage, (0, 100))
                    current_progress = int(start + (end - start) * progress / 100)
                    
                    # Build detailed progress information
                    stage_names = {
                        "reading": "Read knowledge graph entities",
                        "generating_profiles": "GenerateAgentpersona",
                        "generating_config": "Generate simulation configuration",
                        "copying_scripts": "Prepare simulation scripts"
                    }
                    
                    stage_index = list(stage_weights.keys()).index(stage) + 1 if stage in stage_weights else 1
                    total_stages = len(stage_weights)
                    
                    # Update stage details
                    stage_details[stage] = {
                        "stage_name": stage_names.get(stage, stage),
                        "stage_progress": progress,
                        "current": kwargs.get("current", 0),
                        "total": kwargs.get("total", 0),
                        "item_name": kwargs.get("item_name", "")
                    }
                    
                    # Build detailed progress information
                    detail = stage_details[stage]
                    progress_detail_data = {
                        "current_stage": stage,
                        "current_stage_name": stage_names.get(stage, stage),
                        "stage_index": stage_index,
                        "total_stages": total_stages,
                        "stage_progress": progress,
                        "current_item": detail["current"],
                        "total_items": detail["total"],
                        "item_description": message,
                        "timing": kwargs.get("timing"),
                    }
                    
                    # Build concise message
                    if detail["total"] > 0:
                        detailed_message = (
                            f"[{stage_index}/{total_stages}] {stage_names.get(stage, stage)}: "
                            f"{detail['current']}/{detail['total']} - {message}"
                        )
                    else:
                        detailed_message = f"[{stage_index}/{total_stages}] {stage_names.get(stage, stage)}: {message}"
                    
                    task_manager.update_task(
                        task_id,
                        progress=current_progress,
                        message=detailed_message,
                        progress_detail=progress_detail_data
                    )
                
                result_state = manager.prepare_simulation(
                    simulation_id=simulation_id,
                    simulation_requirement=simulation_requirement,
                    document_text=document_text,
                    defined_entity_types=entity_types_list,
                    use_llm_for_profiles=use_llm_for_profiles,
                    progress_callback=progress_callback,
                    parallel_profile_count=parallel_profile_count,
                    storage=storage,
                    forecast_settings=forecast_settings,
                    prediction_settings=state_prediction_settings,
                )
                
                # Task complete
                task_manager.complete_task(
                    task_id,
                    result=result_state.to_simple_dict()
                )
                
            except Exception as e:
                logger.error(f"Failed to prepare simulation: {str(e)}")
                task_manager.fail_task(task_id, str(e))
                
                # Update simulation status to failed
                state = manager.get_simulation(simulation_id)
                if state:
                    state.status = SimulationStatus.FAILED
                    state.error = str(e)
                    manager._save_simulation_state(state)
        
        # Start background thread
        task_manager.start_task(task_id, run_prepare)
        
        return jsonify({
            "success": True,
            "data": {
                "simulation_id": simulation_id,
                "task_id": task_id,
                "status": "preparing",
                "message": "Preparation task started，Please via /api/simulation/prepare/status Query progress",
                "already_prepared": False,
                "participant_selection": state.participant_selection,
                "expected_entities_count": state.entities_count,  # Expected number of entities to process
                "entity_types": state.entity_types,  # Entity type list
                "forecast_settings": forecast_settings.to_dict(),
                "prediction_settings": state_prediction_settings,
            }
        })
        
    except ParticipantSelectionError as e:
        return jsonify(success=False, error=str(e)), 400
    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 404
        
    except TaskBusy:
        return jsonify(success=False, error='resource_has_active_task'), 409
    except Exception as e:
        logger.error(f"Failed to start preparation task: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/prepare/status', methods=['POST'])
def get_prepare_status():
    """
    Query preparation task progress
    
    Support two query methods:
    1. Query via task_id to check ongoing task progress
    2. Check via simulation_id to verify if preparation is already completed
    
    Request (JSON):
        {
            "task_id": "task_xxxx",          // Optional, from previous /prepare call
            "simulation_id": "sim_xxxx"      // Optional，Simulation ID（For checking completedPrepare）
        }
    
    Returns:
        {
            "success": true,
            "data": {
                "task_id": "task_xxxx",
                "status": "processing|completed|ready",
                "progress": 45,
                "message": "...",
                "already_prepared": true|false,  // Is there completed preparation
                "prepare_info": {...}            // Detailed information when preparation complete
            }
        }
    """
    from ..models.task import TaskManager
    
    try:
        data = request.get_json() or {}
        
        task_id = data.get('task_id')
        simulation_id = data.get('simulation_id')

        # Explicit task polling must report that attempt, even when artifacts
        # from an earlier preparation remain. Simulation-only polling also
        # surfaces its current active/failed owner so reloads retain recovery.
        task_manager = TaskManager()
        task = task_manager.get_task(task_id) if task_id else None
        task_data = task.to_dict() if task else None
        if not task_id and simulation_id:
            owned = _preparation_task(simulation_id)
            if owned and owned['status'] != 'completed':
                task_data = owned
        if task_data:
            return jsonify(success=True, data={**task_data, "already_prepared": False})
        
        # If simulation_id is provided, check if preparation is complete
        if simulation_id:
            is_prepared, prepare_info = _check_simulation_prepared(simulation_id)
            if is_prepared:
                return jsonify({
                    "success": True,
                    "data": {
                        "simulation_id": simulation_id,
                        "status": "ready",
                        "progress": 100,
                        "message": "Preparation already completed",
                        "already_prepared": True,
                        "prepare_info": prepare_info
                    }
                })
        
        # If no task_id，ReturnError
        if not task_id:
            if simulation_id:
                # Have simulation_idBut notPreparation complete
                return jsonify({
                    "success": True,
                    "data": {
                        "simulation_id": simulation_id,
                        "status": "not_started",
                        "progress": 0,
                        "message": "Preparation not started yet, please call /api/simulation/prepare",
                        "already_prepared": False
                    }
                })
            return jsonify({
                "success": False,
                "error": "Please provide task_id Or simulation_id"
            }), 400
        
        if not task:
            # Task does not exist, but if simulation_id is provided, check if preparation is complete
            if simulation_id:
                is_prepared, prepare_info = _check_simulation_prepared(simulation_id)
                if is_prepared:
                    return jsonify({
                        "success": True,
                        "data": {
                            "simulation_id": simulation_id,
                            "task_id": task_id,
                            "status": "ready",
                            "progress": 100,
                            "message": "Task complete（PrepareWork already exists）",
                            "already_prepared": True,
                            "prepare_info": prepare_info
                        }
                    })
            
            return jsonify({
                "success": False,
                "error": f"Task does not exist: {task_id}"
            }), 404
        
        task_dict = task.to_dict()
        task_dict["already_prepared"] = False
        
        return jsonify({
            "success": True,
            "data": task_dict
        })
        
    except Exception as e:
        logger.error(f"Failed to query task status: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


@simulation_bp.route('/run-ensemble', methods=['POST'])
def run_ensemble():
    """
    Run the prepared simulation multiple times with different seeds and aggregate the
    grounded forecast signal into a calibrated distribution (saved to ensemble_signal.json,
    which the report's forecast then prefers over a single run).

    Request (JSON):
        {
            "simulation_id": "sim_xxxx",          // Required
            "runs": 3,                             // Optional (default: config ensemble_runs)
            "max_rounds": 12,                      // Optional
            "enable_graph_memory_update": true     // Optional (default true)
        }
    """
    import threading
    from ..models.task import TaskManager
    from ..services.ensemble_runner import EnsembleRunner

    try:
        data = request.get_json() or {}
        simulation_id = data.get('simulation_id')
        if not simulation_id:
            return jsonify({"success": False, "error": "Please provide simulation_id"}), 400

        is_prepared, _ = _check_simulation_prepared(simulation_id)
        if not is_prepared:
            return jsonify({"success": False, "error": "Simulation not ready. Please call /prepare first"}), 400

        runs = data.get('runs')
        max_rounds = data.get('max_rounds')
        economy = data.get('economy')
        if economy is not None and not isinstance(economy, dict):
            return jsonify({'success': False, 'error': 'economy must be an object'}), 400
        sim_config = EnsembleRunner._load_config(simulation_id) or {}
        pred_cfg = sim_config.get('prediction_settings') or {}
        platform = (
            data.get('platform')
            or pred_cfg.get('platform')
            or sim_config.get('platform')
            or 'parallel'
        )
        if platform not in ('twitter', 'reddit', 'parallel'):
            return jsonify({'success': False, 'error': 'Invalid platform'}), 400
        memory_mode = (
            data.get('memory_mode')
            or sim_config.get('memory_mode')
            or pred_cfg.get('memory_mode')
            or 'practical'
        )
        storage = None
        if data.get('enable_graph_memory_update', True):
            storage = current_app.extensions.get('neo4j_storage')

        task_manager = TaskManager()
        SimulationRunner.close_completed_run_for_ensemble(simulation_id)
        task_id = task_manager.create_task('ensemble_run', metadata={'simulation_id': simulation_id},
            resources=[{'key':'ensemble:'+simulation_id, 'root':SimulationRunner.RUN_STATE_DIR},
                       {'key':'simulation-runtime:'+simulation_id, 'root':SimulationRunner.RUN_STATE_DIR}])

        def run_ensemble_task():
            from ..models.task import TaskStatus
            try:
                def progress(done, total, signal):
                    task_manager.update_task(
                        task_id,
                        status=TaskStatus.PROCESSING,
                        progress=int(done / max(total, 1) * 100),
                        message=f"Ensemble run {done}/{total} complete",
                    )
                aggregate = EnsembleRunner.run_ensemble(
                    simulation_id,
                    runs=runs,
                    max_rounds=max_rounds,
                    platform=platform,
                    memory_mode=memory_mode,
                    economy=economy,
                    storage=storage,
                    progress_callback=progress,
                )
                task_manager.complete_task(task_id, {"simulation_id": simulation_id, "ensemble": aggregate})
            except Exception as exc:
                logger.error(f"Ensemble run failed: {exc}")
                task_manager.fail_task(task_id, str(exc))

        task_manager.start_task(task_id, run_ensemble_task)

        return jsonify({
            "success": True,
            "data": {
                "simulation_id": simulation_id,
                "task_id": task_id,
                "runs": runs,
                "platform": platform,
                "memory_mode": memory_mode,
                "message": "Ensemble started. Poll progress via /api/simulation/run-ensemble/status",
            }
        })
    except TaskBusy:
        return jsonify(success=False, error='resource_has_active_task'), 409
    except Exception as e:
        logger.error(f"Failed to start ensemble: {str(e)}")
        return jsonify({"success": False, "error": str(e), "traceback": traceback.format_exc()}), 500


@simulation_bp.route('/run-ensemble/status', methods=['GET', 'POST'])
def get_ensemble_status():
    """Query ensemble progress by task_id, or locate an active task / persisted
    ensemble_signal by simulation_id."""
    from ..models.task import TaskManager
    try:
        data = request.get_json(silent=True) or {}
        task_id = data.get('task_id') or request.args.get('task_id')
        simulation_id = data.get('simulation_id') or request.args.get('simulation_id')

        if task_id:
            task = TaskManager().get_task(task_id)
            if not task:
                return jsonify({"success": False, "error": f"Task does not exist: {task_id}"}), 404
            return jsonify({"success": True, "data": task.to_dict()})

        if simulation_id:
            tasks = TaskManager().list_tasks(task_type='ensemble_run')
            active_task = next(
                (
                    item for item in tasks
                    if (item.get('metadata') or {}).get('simulation_id') == simulation_id
                    and item.get('status') in {'pending', 'processing'}
                ),
                None,
            )
            if active_task:
                return jsonify({"success": True, "data": active_task})
            path = os.path.join(Config.OASIS_SIMULATION_DATA_DIR, simulation_id, "ensemble_signal.json")
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as handle:
                    return jsonify({"success": True, "data": {"status": "completed", "ensemble": json.load(handle)}})
            return jsonify({"success": True, "data": {"status": "not_started"}})

        return jsonify({"success": False, "error": "Please provide task_id or simulation_id"}), 400
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@simulation_bp.route('/<simulation_id>', methods=['GET'])
def get_simulation(simulation_id: str):
    """Get simulation status"""
    try:
        manager = SimulationManager()
        state = manager.get_simulation(simulation_id)
        
        if not state:
            return jsonify({
                "success": False,
                "error": f"Simulation does not exist: {simulation_id}"
            }), 404
        
        result = state.to_dict()
        if state.status == SimulationStatus.RUNNING:
            run_state = SimulationRunner.get_run_state(simulation_id)
            runner_status = getattr(getattr(run_state, "runner_status", None), "value", None)
            if runner_status in {"completed", "failed", "stopped"}:
                result["status"] = runner_status
        
        # If simulation is ready，Additional runtime instructions
        if state.status == SimulationStatus.READY:
            result["run_instructions"] = manager.get_run_instructions(simulation_id)
        
        return jsonify({
            "success": True,
            "data": result
        })
        
    except Exception as e:
        logger.error(f"Failed to get simulation status: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/fork', methods=['POST'])
def fork_simulation_branch(simulation_id: str):
    """Fork a baseline simulation with a counterfactual event injection."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "JSON body is required"}), 400
    try:
        result = fork_simulation(
            simulation_id,
            branch_label=payload.get('branch_label', ''),
            injected_event=payload.get('injected_event', ''),
            trigger_round=payload.get('trigger_round', 0),
            narrative_override=payload.get('narrative_override'),
            assumption_overrides=payload.get('assumption_overrides'),
            poster_agent_id=payload.get('poster_agent_id'),
        )
    except CounterfactualError as exc:
        status_code = 404 if 'does not exist' in str(exc).lower() else 400
        return jsonify({"success": False, "error": str(exc)}), status_code
    return jsonify({"success": True, "data": result}), 201


@simulation_bp.route('/<simulation_id>/branches', methods=['GET'])
def get_simulation_branches(simulation_id: str):
    """List counterfactual lineage branches and project-sibling simulations."""
    try:
        result = list_simulation_branches(simulation_id)
    except CounterfactualError as exc:
        status_code = 404 if 'does not exist' in str(exc).lower() else 400
        return jsonify({"success": False, "error": str(exc)}), status_code
    return jsonify({"success": True, "data": result}), 200


@simulation_bp.route('/compare', methods=['GET', 'POST'])
def compare_simulation_branches():
    """Compare Branch A (baseline) vs. Branch B (counterfactual) side by side."""
    if request.method == 'POST':
        payload = request.get_json(silent=True) or {}
        baseline_id = payload.get('baseline_id') or payload.get('from_simulation_id')
        branch_id = payload.get('branch_id') or payload.get('to_simulation_id')
    else:
        baseline_id = request.args.get('baseline_id') or request.args.get('from')
        branch_id = request.args.get('branch_id') or request.args.get('to')

    if not baseline_id or not branch_id:
        return jsonify({
            "success": False,
            "error": "Both baseline_id and branch_id are required",
        }), 400

    try:
        storage = current_app.extensions.get('neo4j_storage')
        result = compare_simulations(baseline_id, branch_id, storage=storage)
    except CounterfactualError as exc:
        status_code = 404 if 'does not exist' in str(exc).lower() else 400
        return jsonify({"success": False, "error": str(exc)}), status_code
    return jsonify({"success": True, "data": result}), 200


@simulation_bp.route('/<simulation_id>/arenas', methods=['GET'])
def list_simulation_arenas(simulation_id: str):
    """List saved Domain-Native Arena runs for a simulation."""
    try:
        runs = list_arena_runs(simulation_id)
    except ArenaError as exc:
        status_code = 404 if 'does not exist' in str(exc).lower() else 400
        return jsonify({"success": False, "error": str(exc)}), status_code
    return jsonify({"success": True, "data": {"simulation_id": simulation_id, "runs": runs}}), 200


@simulation_bp.route('/<simulation_id>/arenas/run', methods=['POST'])
def run_simulation_arena(simulation_id: str):
    """Run a Domain-Native Arena (Red-Team War Room or Pricing & Market Adoption Lab)."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "JSON body is required"}), 400
    storage = current_app.extensions.get('neo4j_storage')
    if not storage:
        return jsonify({"success": False, "error": "GraphStorage not initialized"}), 503
    arena_type = payload.get('arena_type', '')
    params = payload.get('params')
    if params is None:
        params = {k: v for k, v in payload.items() if k != 'arena_type'}
    try:
        result = run_arena(
            simulation_id,
            arena_type=arena_type,
            storage=storage,
            params=params,
        )
    except ArenaError as exc:
        status_code = 404 if 'does not exist' in str(exc).lower() else 400
        return jsonify({"success": False, "error": str(exc)}), status_code
    return jsonify({"success": True, "data": result}), 201


@simulation_bp.route('/<simulation_id>/arenas/<arena_run_id>', methods=['GET'])
def get_simulation_arena(simulation_id: str, arena_run_id: str):
    """Fetch a single saved Domain-Native Arena run."""
    try:
        result = get_arena_run(simulation_id, arena_run_id)
    except ArenaError as exc:
        status_code = 404 if 'does not exist' in str(exc).lower() else 400
        return jsonify({"success": False, "error": str(exc)}), status_code
    if result is None:
        return jsonify({"success": False, "error": f"Arena run not found: {arena_run_id}"}), 404
    return jsonify({"success": True, "data": result}), 200


@simulation_bp.route('/<simulation_id>/arenas/audit-claim', methods=['POST'])
def audit_simulation_arena_claim(simulation_id: str):
    """Live source-citation guard check for a single claim against the simulation's knowledge graph."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "JSON body is required"}), 400
    storage = current_app.extensions.get('neo4j_storage')
    if not storage:
        return jsonify({"success": False, "error": "GraphStorage not initialized"}), 503
    try:
        result = audit_war_room_claim(
            simulation_id,
            payload.get('statement', ''),
            storage=storage,
        )
    except ArenaError as exc:
        status_code = 404 if 'does not exist' in str(exc).lower() else 400
        return jsonify({"success": False, "error": str(exc)}), status_code
    return jsonify({"success": True, "data": result}), 200


@simulation_bp.route('/list', methods=['GET'])
def list_simulations():
    """
    List all simulations
    
    Query parameters:
        project_id: By projectIDFilter（Optional）
    """
    try:
        project_id = request.args.get('project_id')
        
        manager = SimulationManager()
        simulations = manager.list_simulations(project_id=project_id)
        
        return jsonify({
            "success": True,
            "data": [s.to_dict() for s in simulations],
            "count": len(simulations)
        })
        
    except Exception as e:
        logger.error(f"Failed to list simulations: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


def _get_report_id_for_simulation(simulation_id: str) -> str:
    """Find the latest root report through the effective report store."""
    from ..services.report_agent import ReportManager
    try:
        report = ReportManager.get_report_by_simulation(simulation_id)
        return report.report_id if report else None
    except Exception as e:
        logger.warning(f"Failed to find report for simulation {simulation_id}: {e}")
        return None


@simulation_bp.route('/history', methods=['GET'])
def get_simulation_history():
    """
    Get historical simulation list（With project details）
    
    For homepage historical project display. Returns project name and other information about the simulation.
    
    Query parameters:
        limit: Return count limit（Default20）
    
    Returns:
        {
            "success": true,
            "data": [
                {
                    "simulation_id": "sim_xxxx",
                    "project_id": "proj_xxxx",
                    "project_name": "WDU Opinion Analysis",
                    "simulation_requirement": "If Wuhan University publishes...",
                    "status": "completed",
                    "entities_count": 68,
                    "profiles_count": 68,
                    "entity_types": ["Student", "Professor", ...],
                    "created_at": "2024-12-10",
                    "updated_at": "2024-12-10",
                    "total_rounds": 120,
                    "current_round": 120,
                    "report_id": "report_xxxx",
                    "version": "v1.0.2"
                },
                ...
            ],
            "count": 7
        }
    """
    try:
        limit = request.args.get('limit', 20, type=int)
        
        manager = SimulationManager()
        simulations = manager.list_simulations()[:limit]
        
        # Enhance simulation data，Only from Simulation FileRead
        enriched_simulations = []
        for sim in simulations:
            sim_dict = sim.to_dict()
            
            # Load associated project for fallback requirement and complete file list
            project = ProjectManager.get_project(sim.project_id)

            # Get simulation configuration information (read simulation_requirement from simulation_config.json)
            config = manager.get_simulation_config(sim.simulation_id)
            if config:
                sim_dict["simulation_requirement"] = (
                    config.get("simulation_requirement")
                    or (getattr(project, "simulation_requirement", "") if project else "")
                    or ""
                )
                time_config = config.get("time_config", {})
                sim_dict["total_simulation_hours"] = time_config.get("total_simulation_hours", 0)
                # Recommended rounds（Fallback value）
                recommended_rounds = int(
                    time_config.get("total_simulation_hours", 0) * 60 / 
                    max(time_config.get("minutes_per_round", 60), 1)
                )
            else:
                sim_dict["simulation_requirement"] = (
                    (getattr(project, "simulation_requirement", "") if project else "")
                    or ""
                )
                sim_dict["total_simulation_hours"] = 0
                recommended_rounds = 0
            
            # Get running status (from run_state.json)
            run_state = SimulationRunner.get_run_state(sim.simulation_id)
            if run_state:
                sim_dict["current_round"] = run_state.current_round
                sim_dict["runner_status"] = run_state.runner_status.value
                # Use user-set total_rounds，If not, thenUseRecommended rounds
                sim_dict["total_rounds"] = run_state.total_rounds if run_state.total_rounds > 0 else recommended_rounds
            else:
                sim_dict["current_round"] = 0
                sim_dict["runner_status"] = "idle"
                sim_dict["total_rounds"] = recommended_rounds
            
            # Get complete associated project file list
            if project and hasattr(project, 'files') and project.files:
                sim_dict["files"] = [
                    {"filename": f.get("filename", "Unknown file")} 
                    for f in project.files
                ]
            else:
                sim_dict["files"] = []
            
            # Get associated report metadata（FindThis simulation Latest report）
            latest_report_id = _get_report_id_for_simulation(sim.simulation_id)
            sim_dict["report_id"] = latest_report_id
            sim_dict["report_status"] = None
            sim_dict["report_progress"] = None
            if latest_report_id:
                try:
                    report = ReportManager.get_report(latest_report_id)
                    if report:
                        sim_dict["report_status"] = report.status.value
                        sim_dict["report_progress"] = ReportManager.get_progress(latest_report_id)
                except Exception:
                    sim_dict["report_status"] = None
                    sim_dict["report_progress"] = None
            
            # Add version number
            sim_dict["version"] = "v1.0.2"
            
            # Format date
            try:
                created_date = sim_dict.get("created_at", "")[:10]
                sim_dict["created_date"] = created_date
            except:
                sim_dict["created_date"] = ""
            
            enriched_simulations.append(sim_dict)
        
        return jsonify({
            "success": True,
            "data": enriched_simulations,
            "count": len(enriched_simulations)
        })
        
    except Exception as e:
        logger.error(f"Failed to get historical simulations: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/profiles', methods=['GET'])
def get_simulation_profiles(simulation_id: str):
    """
    Get simulation'sAgent Profile
    
    Query parameters:
        platform: Platform type（reddit/twitter，Defaultreddit）
    """
    try:
        platform = request.args.get('platform', 'reddit')
        
        manager = SimulationManager()
        profiles = manager.get_profiles(simulation_id, platform=platform)
        
        return jsonify({
            "success": True,
            "data": {
                "platform": platform,
                "count": len(profiles),
                "profiles": profiles
            }
        })
        
    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 404
        
    except Exception as e:
        logger.error(f"GetProfileFailed: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/profiles/realtime', methods=['GET'])
def get_simulation_profiles_realtime(simulation_id: str):
    """
    Real-time get simulation's Agent Profile (for viewing during generation).

    Difference from /profiles endpoint:
    - Reads file directly, bypasses SimulationManager
    - For real-time viewing during generation
    - Returns additional metadata (such as file modification time, whether generation is in progress, etc.)
    
    Query parameters:
        platform: Platform type（reddit/twitter，Defaultreddit）
    
    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "platform": "reddit",
                "count": 15,
                "total_expected": 93,  // Expected total（IfHas）
                "is_generating": true,  // Is generating
                "file_exists": true,
                "file_modified_at": "2025-12-04T18:20:00",
                "profiles": [...]
            }
        }
    """
    import json
    import csv
    from datetime import datetime
    
    try:
        platform = request.args.get('platform', 'reddit')
        
        # Get simulation directory
        sim_dir = os.path.join(Config.OASIS_SIMULATION_DATA_DIR, simulation_id)
        
        if not os.path.exists(sim_dir):
            return jsonify({
                "success": False,
                "error": f"Simulation does not exist: {simulation_id}"
            }), 404
        
        # Determine file path
        if platform == "reddit":
            profiles_file = os.path.join(sim_dir, "reddit_profiles.json")
        else:
            profiles_file = os.path.join(sim_dir, "twitter_profiles.csv")
        
        # Check if files exist
        file_exists = os.path.exists(profiles_file)
        profiles = []
        file_modified_at = None
        
        if file_exists:
            # Get file modification time
            file_stat = os.stat(profiles_file)
            file_modified_at = datetime.fromtimestamp(file_stat.st_mtime).isoformat()
            
            try:
                if platform == "reddit":
                    with open(profiles_file, 'r', encoding='utf-8') as f:
                        profiles = json.load(f)
                else:
                    with open(profiles_file, 'r', encoding='utf-8') as f:
                        reader = csv.DictReader(f)
                        profiles = list(reader)
            except (json.JSONDecodeError, Exception) as e:
                logger.warning(f"Failed to read profiles file: {e}")
                profiles = []
        
        # Check if generation is in progress (through state.json status field)
        is_generating = False
        total_expected = None
        
        state_file = os.path.join(sim_dir, "state.json")
        if os.path.exists(state_file):
            try:
                with open(state_file, 'r', encoding='utf-8') as f:
                    state_data = json.load(f)
                    status = state_data.get("status", "")
                    is_generating = status == "preparing"
                    total_expected = state_data.get("entities_count")
            except Exception:
                pass
        
        return jsonify({
            "success": True,
            "data": {
                "simulation_id": simulation_id,
                "platform": platform,
                "count": len(profiles),
                "total_expected": total_expected,
                "is_generating": is_generating,
                "file_exists": file_exists,
                "file_modified_at": file_modified_at,
                "profiles": profiles
            }
        })
        
    except Exception as e:
        logger.error(f"Real-time getProfileFailed: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/config/realtime', methods=['GET'])
def get_simulation_config_realtime(simulation_id: str):
    """
    Real-time get simulation configuration (for viewing during generation).

    Difference from /config endpoint:
    - Reads file directly, bypasses SimulationManager
    - For real-time viewing during generation
    - Returns additional metadata (such as file modification time, whether generation is in progress, etc.)
    - Returns partial information even if config not fully generated
    
    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "file_exists": true,
                "file_modified_at": "2025-12-04T18:20:00",
                "is_generating": true,  // Is generating
                "generation_stage": "generating_config",  // Current generation stage
                "config": {...}  // Configuration content（IfExists）
            }
        }
    """
    import json
    from datetime import datetime
    
    try:
        # Get simulation directory
        sim_dir = os.path.join(Config.OASIS_SIMULATION_DATA_DIR, simulation_id)
        
        if not os.path.exists(sim_dir):
            return jsonify({
                "success": False,
                "error": f"Simulation does not exist: {simulation_id}"
            }), 404
        
        # Config file path
        config_file = os.path.join(sim_dir, "simulation_config.json")
        
        # Check if files exist
        file_exists = os.path.exists(config_file)
        config = None
        file_modified_at = None
        
        if file_exists:
            # Get file modification time
            file_stat = os.stat(config_file)
            file_modified_at = datetime.fromtimestamp(file_stat.st_mtime).isoformat()
            
            try:
                with open(config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
            except (json.JSONDecodeError, Exception) as e:
                logger.warning(f"Failed to read config file: {e}")
                config = None
        
        # Check if generation is in progress (through state.json status field)
        is_generating = False
        generation_stage = None
        config_generated = False
        
        state_file = os.path.join(sim_dir, "state.json")
        if os.path.exists(state_file):
            try:
                with open(state_file, 'r', encoding='utf-8') as f:
                    state_data = json.load(f)
                    status = state_data.get("status", "")
                    is_generating = status == "preparing"
                    config_generated = state_data.get("config_generated", False)
                    
                    # Judge current stage
                    if is_generating:
                        if state_data.get("profiles_generated", False):
                            generation_stage = "generating_config"
                        else:
                            generation_stage = "generating_profiles"
                    elif status == "ready":
                        generation_stage = "completed"
            except Exception:
                pass
        
        # Build return data
        response_data = {
            "simulation_id": simulation_id,
            "file_exists": file_exists,
            "file_modified_at": file_modified_at,
            "is_generating": is_generating,
            "generation_stage": generation_stage,
            "config_generated": config_generated,
            "config": config
        }
        
        # If configuration exists，Extract key statistics
        if config:
            response_data["summary"] = {
                "total_agents": len(config.get("agent_configs", [])),
                "simulation_hours": config.get("time_config", {}).get("total_simulation_hours"),
                "initial_posts_count": len(config.get("event_config", {}).get("initial_posts", [])),
                "hot_topics_count": len(config.get("event_config", {}).get("hot_topics", [])),
                "has_twitter_config": "twitter_config" in config,
                "has_reddit_config": "reddit_config" in config,
                "generated_at": config.get("generated_at"),
                "llm_model": config.get("llm_model")
            }
        
        return jsonify({
            "success": True,
            "data": response_data
        })
        
    except Exception as e:
        logger.error(f"Real-time getConfigFailed: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/config', methods=['GET'])
def get_simulation_config(simulation_id: str):
    """
    Get simulation configuration (generated with LLM intelligence).

    Returns:
        - time_config: Time configuration (simulation duration, start time, end time, etc.)
        - agent_configs: Activity configuration for each agent (behavior patterns, interaction styles, etc.)
        - event_config: Event configuration (initial posts, event sequences, etc.)
        - platform_configs: Platform configuration
        - generation_reasoning: LLM configuration reasoning explanation
    """
    try:
        manager = SimulationManager()
        config = manager.get_simulation_config(simulation_id)
        
        if not config:
            return jsonify({
                "success": False,
                "error": f"Simulation configuration does not exist. Please call /prepare first"
            }), 404
        
        return jsonify({
            "success": True,
            "data": config
        })
        
    except Exception as e:
        logger.error(f"Failed to get configuration: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/config/download', methods=['GET'])
def download_simulation_config(simulation_id: str):
    """Download simulation configuration file"""
    try:
        manager = SimulationManager()
        sim_dir = manager._get_simulation_dir(simulation_id)
        config_path = os.path.join(sim_dir, "simulation_config.json")
        
        if not os.path.exists(config_path):
            return jsonify({
                "success": False,
                "error": "Configuration file does not exist. Please call /prepare first"
            }), 404
        
        return send_file(
            config_path,
            as_attachment=True,
            download_name="simulation_config.json"
        )
        
    except Exception as e:
        logger.error(f"Failed to download configuration: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/script/<script_name>/download', methods=['GET'])
def download_simulation_script(script_name: str):
    """
    Download simulation run script file (general scripts from backend/scripts/)
    
    script_nameOptional values：
        - run_twitter_simulation.py
        - run_reddit_simulation.py
        - run_parallel_simulation.py
        - action_logger.py
    """
    try:
        # Scripts located at backend/scripts/ Directory
        scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../scripts'))
        
        # Verify script name
        allowed_scripts = [
            "run_twitter_simulation.py",
            "run_reddit_simulation.py", 
            "run_parallel_simulation.py",
            "action_logger.py"
        ]
        
        if script_name not in allowed_scripts:
            return jsonify({
                "success": False,
                "error": f"Unknown script: {script_name}，Optional: {allowed_scripts}"
            }), 400
        
        script_path = os.path.join(scripts_dir, script_name)
        
        if not os.path.exists(script_path):
            return jsonify({
                "success": False,
                "error": f"Script file does not exist: {script_name}"
            }), 404
        
        return send_file(
            script_path,
            as_attachment=True,
            download_name=script_name
        )
        
    except Exception as e:
        logger.error(f"Failed to download script: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


# ============== ProfileGeneration interface（StandaloneUse） ==============

@simulation_bp.route('/generate-profiles', methods=['POST'])
def generate_profiles():
    """
    Generate directly from knowledge graphOASIS Agent Profile（Do not createSimulation）
    
    Request (JSON):
        {
            "graph_id": "crowdlens_xxxx",     // Required
            "entity_types": ["Student"],      // Optional
            "use_llm": true,                  // Optional
            "platform": "reddit"              // Optional
        }
    """
    try:
        data = request.get_json() or {}
        
        graph_id = data.get('graph_id')
        if not graph_id:
            return jsonify({
                "success": False,
                "error": "Please provide graph_id"
            }), 400
        
        entity_types = data.get('entity_types')
        use_llm = data.get('use_llm', True)
        platform = data.get('platform', 'reddit')
        
        storage = current_app.extensions.get('neo4j_storage')
        if not storage:
            raise ValueError("GraphStorage not initialized")
        reader = EntityReader(storage)
        filtered = reader.filter_defined_entities(
            graph_id=graph_id,
            defined_entity_types=entity_types,
            enrich_with_edges=True
        )
        
        if filtered.filtered_count == 0:
            return jsonify({
                "success": False,
                "error": "No matching entities found"
            }), 400
        
        generator = OasisProfileGenerator()
        profiles = generator.generate_profiles_from_entities(
            entities=filtered.entities,
            use_llm=use_llm
        )
        
        if platform == "reddit":
            profiles_data = [p.to_reddit_format() for p in profiles]
        elif platform == "twitter":
            profiles_data = [p.to_twitter_format() for p in profiles]
        else:
            profiles_data = [p.to_dict() for p in profiles]
        
        return jsonify({
            "success": True,
            "data": {
                "platform": platform,
                "entity_types": list(filtered.entity_types),
                "count": len(profiles_data),
                "profiles": profiles_data
            }
        })
        
    except Exception as e:
        logger.error(f"GenerateProfileFailed: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


# ============== Simulation execution control interface ==============

@simulation_bp.route('/start', methods=['POST'])
def start_simulation():
    """
    Start running simulation

    Request (JSON):
        {
            "simulation_id": "sim_xxxx",          // Required，Simulation ID
            "platform": "parallel",                // Optional: twitter / reddit / parallel (Default)
            "max_rounds": 100,                     // Optional: Maximum simulation rounds, default unlimited
            "enable_graph_memory_update": false,   // Optional: Whether to enable knowledge graph memory updates for agents
            "economy": {                           // Optional: Economic Twin (default disabled)
                "enabled": true,
                "initial_balance_cents": 1000000,
                "max_decisions_per_tick": 50,
                "currency": "USD"
            },
            "force": false                         // Optional: Force restart (stop running simulation and clean runtime files)
        }

    About force Parameters:
        - After enabling, if simulation is running or completed, clean runtime logs
        - Cleanup includes：run_state.json, actions.jsonl, simulation.log And so on
        - Will not clean configuration files（simulation_config.json）And profile File
        - For scenarios that need to rerun simulation

    About enable_graph_memory_update:
        - After enabling, all agents in the simulation will update the knowledge graph with their actions (posts, comments, follows, etc.)
        - This allows the knowledge graph to "remember" the simulation, improving context understanding and AI decision-making
        - Requires associated project to have valid graph_id
        - Uses batch update mechanism to reduce API overhead

    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "runner_status": "running",
                "process_pid": 12345,
                "twitter_running": true,
                "reddit_running": true,
                "started_at": "2025-12-01T10:00:00",
                "graph_memory_update_enabled": true,  // Whether knowledge graph memory update enabled
                "force_restarted": true               // Whether is forced restart
            }
        }
    """
    try:
        data = request.get_json() or {}

        simulation_id = data.get('simulation_id')
        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400

        platform = data.get('platform', 'parallel')
        max_rounds = data.get('max_rounds')  # Optional: Maximum simulation rounds
        enable_graph_memory_update = data.get('enable_graph_memory_update', False)  # Optional：IsFalseEnable knowledge graph memory update
        force = data.get('force', False)  # Optional：Force restart
        scenario_id = data.get('scenario_id')
        seed = data.get('seed')
        memory_mode = data.get('memory_mode')
        raw_runtime_mode = data.get('runtime_mode')
        if raw_runtime_mode is None and isinstance(data.get('prediction_settings'), dict):
            raw_runtime_mode = data['prediction_settings'].get('runtime_mode')
        runtime_mode = str(raw_runtime_mode).strip().lower() if raw_runtime_mode is not None else None
        if runtime_mode == "":
            runtime_mode = None
        economy = data.get('economy')
        if economy is not None and not isinstance(economy, dict):
            return jsonify({
                "success": False,
                "error": "economy must be an object"
            }), 400

        # Verify max_rounds Parameters
        if max_rounds is not None:
            try:
                max_rounds = int(max_rounds)
                if max_rounds <= 0:
                    return jsonify({
                        "success": False,
                        "error": "max_rounds Must be positive integer"
                    }), 400
            except (ValueError, TypeError):
                return jsonify({
                    "success": False,
                    "error": "max_rounds Must be valid integer"
                }), 400

        if platform not in ['twitter', 'reddit', 'parallel']:
            return jsonify({
                "success": False,
                "error": f"Invalid platform type: {platform}，Optional: twitter/reddit/parallel"
            }), 400

        # Check if simulation is ready
        manager = SimulationManager()
        state = manager.get_simulation(simulation_id)

        if not state:
            return jsonify({
                "success": False,
                "error": f"Simulation does not exist: {simulation_id}"
            }), 404

        existing_runtime_mode = str((getattr(state, "prediction_settings", {}) or {}).get("runtime_mode") or "").strip().lower() or None
        prediction_settings = normalize_prediction_settings(
            {
                **(getattr(state, "prediction_settings", {}) or {}),
                **(data.get("prediction_settings") or {}),
                **data,
            }
        )
        effective_runtime_mode = runtime_mode or existing_runtime_mode
        if effective_runtime_mode:
            prediction_settings["runtime_mode"] = effective_runtime_mode
        if max_rounds is None:
            max_rounds = prediction_settings.get("max_rounds")
        if scenario_id is None:
            scenario_pack = prediction_settings.get("scenario_pack") or ""
            scenario_id = str(scenario_pack).split(",")[0].strip() or None
        if memory_mode is None:
            memory_mode = prediction_settings.get("memory_mode")
        if seed is None:
            seed = prediction_settings.get("seed")
        state.prediction_settings = prediction_settings
        state.memory_mode = memory_mode or state.memory_mode
        manager._save_simulation_state(state)

        force_restarted = False
        
        # Intelligently handle status: if preparation work is complete, reset status to ready
        if state.status != SimulationStatus.READY:
            # Check if preparation is complete
            is_prepared, prepare_info = _check_simulation_prepared(simulation_id)

            if is_prepared:
                # Preparation work complete, verify if simulation is not already running
                if state.status == SimulationStatus.RUNNING:
                    # Check if simulation process is really running
                    run_state = SimulationRunner.get_run_state(simulation_id)
                    if run_state and run_state.runner_status.value == "running":
                        # Process is indeed running
                        if force:
                            # Force mode：Stop runningSimulation
                            logger.info(f"Force mode：Stop runningSimulation {simulation_id}")
                            try:
                                SimulationRunner.stop_simulation(simulation_id)
                            except Exception as e:
                                logger.warning(f"Warning when stopping simulation: {str(e)}")
                        else:
                            return jsonify({
                                "success": False,
                                "error": f"Simulation is running. Please call /stop first or use force=true to force restart."
                            }), 400

                # If force mode，Clean runtime logs
                if force:
                    logger.info(f"Force mode: cleaning simulation runtime files for {simulation_id}")
                    cleanup_result = SimulationRunner.cleanup_simulation_logs(simulation_id)
                    if not cleanup_result.get("success"):
                        logger.warning(f"Warning when cleaning logs: {cleanup_result.get('errors')}")
                    force_restarted = True

                # Process does not exist or has ended，Reset status to ready
                logger.info(f"Simulation {simulation_id} preparation complete, resetting status to ready (previous status: {state.status.value})")
                state.status = SimulationStatus.READY
                manager._save_simulation_state(state)
            else:
                # Preparation not complete
                return jsonify({
                    "success": False,
                    "error": f"Simulation not ready. Current status: {state.status.value}. Please call /prepare first"
                }), 400
        
        # Get knowledge graphID（For knowledge graph memory update）
        graph_id = None
        storage = None
        if enable_graph_memory_update:
            # Get from simulation status or project graph_id
            graph_id = state.graph_id
            if not graph_id:
                # Try to get from project
                project = ProjectManager.get_project(state.project_id)
                if project:
                    graph_id = project.graph_id
            
            if not graph_id:
                return jsonify({
                    "success": False,
                    "error": "Enable knowledge graph memory update requires valid graph_id，Please ensure project graph built"
                }), 400
            
            logger.info(f"Enable knowledge graph memory update: simulation_id={simulation_id}, graph_id={graph_id}")
            storage = current_app.extensions.get('neo4j_storage')
            if not storage:
                return jsonify({
                    "success": False,
                    "error": "Enable knowledge graph memory update requires GraphStorage/Neo4j connection"
                }), 500
        
        # Start simulation
        run_state = SimulationRunner.start_simulation(
            simulation_id=simulation_id,
            platform=platform,
            max_rounds=max_rounds,
            enable_graph_memory_update=enable_graph_memory_update,
            graph_id=graph_id,
            storage=storage,
            scenario_id=scenario_id,
            seed=seed,
            memory_mode=memory_mode,
            economy=economy,
            runtime_mode=runtime_mode,
        )
        
        # Update simulation status
        state.status = SimulationStatus.RUNNING
        manager._save_simulation_state(state)
        
        response_data = run_state.to_dict()
        if max_rounds:
            response_data['requested_max_rounds'] = max_rounds
            response_data['max_rounds_applied'] = run_state.total_rounds
        response_data['graph_memory_update_enabled'] = enable_graph_memory_update
        response_data['force_restarted'] = force_restarted
        if enable_graph_memory_update:
            response_data['graph_id'] = graph_id
        if scenario_id:
            response_data['scenario_id'] = scenario_id
        if seed is not None:
            response_data['seed'] = seed
        if memory_mode:
            response_data['memory_mode'] = memory_mode
        if runtime_mode:
            response_data['runtime_mode'] = runtime_mode
        response_data['prediction_settings'] = prediction_settings
        economy_config_path = os.path.join(
            Config.OASIS_SIMULATION_DATA_DIR, simulation_id, "simulation_config.json"
        )
        with open(economy_config_path, 'r', encoding='utf-8') as economy_config_file:
            response_data['economy'] = json.load(economy_config_file).get('economy', {"enabled": False})
        
        return jsonify({
            "success": True,
            "data": response_data
        })
        
    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 400
        
    except Exception as e:
        logger.error(f"Failed to start simulation: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/stop', methods=['POST'])
def stop_simulation():
    """
    Stop simulation
    
    Request (JSON):
        {
            "simulation_id": "sim_xxxx"  // Required，Simulation ID
        }
    
    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "runner_status": "stopped",
                "completed_at": "2025-12-01T12:00:00"
            }
        }
    """
    try:
        data = request.get_json() or {}
        
        simulation_id = data.get('simulation_id')
        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400
        
        run_state = SimulationRunner.stop_simulation(simulation_id)
        
        # Update simulation status
        manager = SimulationManager()
        state = manager.get_simulation(simulation_id)
        if state and run_state.runner_status == RunnerStatus.STOPPED:
            state.status = SimulationStatus.STOPPED
            manager._save_simulation_state(state)
        
        return jsonify({
            "success": True,
            "data": _activity_status(simulation_id, run_state.to_dict())
        })
        
    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 400
        
    except Exception as e:
        logger.error(f"Failed to stop simulation: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


# ============== Real-time status monitoring interface ==============

def _activity_status(simulation_id, result):
    from ..services.simulation_activity import read_activity, summarize_activity
    rows = read_activity(os.path.join(SimulationRunner.RUN_STATE_DIR, simulation_id))
    result['activity_summary'] = summarize_activity(rows)
    result['platform_activity'] = {platform: summarize_activity([r for r in rows if r['platform'] == platform])
                                   for platform in ('twitter', 'reddit')}
    return result


@simulation_bp.route('/<simulation_id>/run-status', methods=['GET'])
def get_run_status(simulation_id: str):
    """
    Get simulation real-time running status（For frontend polling）
    
    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "runner_status": "running",
                "current_round": 5,
                "total_rounds": 144,
                "progress_percent": 3.5,
                "simulated_hours": 2,
                "total_simulation_hours": 72,
                "twitter_running": true,
                "reddit_running": true,
                "twitter_actions_count": 150,
                "reddit_actions_count": 200,
                "total_actions_count": 350,
                "started_at": "2025-12-01T10:00:00",
                "updated_at": "2025-12-01T10:30:00"
            }
        }
    """
    try:
        run_state = SimulationRunner.get_run_state(simulation_id)
        
        if not run_state:
            return jsonify({
                "success": True,
                "data": {
                    "simulation_id": simulation_id,
                    "runner_status": "idle",
                    "current_round": 0,
                    "total_rounds": 0,
                    "progress_percent": 0,
                    "twitter_actions_count": 0,
                    "reddit_actions_count": 0,
                    "total_actions_count": 0,
                }
            })
        
        return jsonify({
            "success": True,
            "data": _activity_status(simulation_id, run_state.to_dict())
        })
        
    except Exception as e:
        logger.error(f"Failed to get running status: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/run-status/detail', methods=['GET'])
def get_run_status_detail(simulation_id: str):
    """
    Get simulation detailed running status（Include all actions）
    
    For frontend to display real-time dynamics
    
    Query parameters:
        platform: Filter platform（twitter/reddit，Optional）
    
    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "runner_status": "running",
                "current_round": 5,
                ...
                "all_actions": [
                    {
                        "round_num": 5,
                        "timestamp": "2025-12-01T10:30:00",
                        "platform": "twitter",
                        "agent_id": 3,
                        "agent_name": "Agent Name",
                        "action_type": "CREATE_POST",
                        "action_args": {"content": "..."},
                        "result": null,
                        "success": true
                    },
                    ...
                ],
                "twitter_actions": [...],  # Twitter All actions of platform
                "reddit_actions": [...]    # Reddit All actions of platform
            }
        }
    """
    try:
        run_state = SimulationRunner.get_run_state(simulation_id)
        platform_filter = request.args.get('platform')
        
        if not run_state:
            return jsonify({
                "success": True,
                "data": {
                    "simulation_id": simulation_id,
                    "runner_status": "idle",
                    "all_actions": [],
                    "twitter_actions": [],
                    "reddit_actions": []
                }
            })
        
        # Get complete action list
        all_actions = SimulationRunner.get_all_actions(
            simulation_id=simulation_id,
            platform=platform_filter
        )
        
        # Get actions by platform
        twitter_actions = SimulationRunner.get_all_actions(
            simulation_id=simulation_id,
            platform="twitter"
        ) if not platform_filter or platform_filter == "twitter" else []
        
        reddit_actions = SimulationRunner.get_all_actions(
            simulation_id=simulation_id,
            platform="reddit"
        ) if not platform_filter or platform_filter == "reddit" else []
        
        # Get current round actions（recent_actions Only show latest round）
        current_round = run_state.current_round
        recent_actions = SimulationRunner.get_all_actions(
            simulation_id=simulation_id,
            platform=platform_filter,
            round_num=current_round
        ) if current_round > 0 else []
        
        # Get basic status information
        result = _activity_status(simulation_id, run_state.to_dict())
        result["all_actions"] = [a.to_dict() for a in all_actions]
        result["twitter_actions"] = [a.to_dict() for a in twitter_actions]
        result["reddit_actions"] = [a.to_dict() for a in reddit_actions]
        result["rounds_count"] = len(run_state.rounds)
        # recent_actions Only show latest round content of two platforms
        result["recent_actions"] = [a.to_dict() for a in recent_actions]
        
        return jsonify({
            "success": True,
            "data": result
        })
        
    except Exception as e:
        logger.error(f"Failed to get detailed status: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/actions', methods=['GET'])
def get_simulation_actions(simulation_id: str):
    """
    Get from simulationAgentAction history
    
    Query parameters:
        limit: Return count（Default100）
        offset: Offset（Default0）
        platform: Filter platform（twitter/reddit）
        agent_id: FilterAgent ID
        round_num: Filter round
    
    Returns:
        {
            "success": true,
            "data": {
                "count": 100,
                "actions": [...]
            }
        }
    """
    try:
        limit = request.args.get('limit', 100, type=int)
        offset = request.args.get('offset', 0, type=int)
        platform = request.args.get('platform')
        agent_id = request.args.get('agent_id', type=int)
        round_num = request.args.get('round_num', type=int)
        
        actions = SimulationRunner.get_actions(
            simulation_id=simulation_id,
            limit=limit,
            offset=offset,
            platform=platform,
            agent_id=agent_id,
            round_num=round_num
        )
        
        return jsonify({
            "success": True,
            "data": {
                "count": len(actions),
                "actions": [a.to_dict() for a in actions]
            }
        })
        
    except Exception as e:
        logger.error(f"Failed to get action history: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/timeline', methods=['GET'])
def get_simulation_timeline(simulation_id: str):
    """
    Get simulation timeline（Summarized by round）
    
    For frontend to display progress bar and timeline view
    
    Query parameters:
        start_round: Start round（Default0）
        end_round: End round（Default all）
    
    Return summary information per round
    """
    try:
        start_round = request.args.get('start_round', 0, type=int)
        end_round = request.args.get('end_round', type=int)
        
        timeline = SimulationRunner.get_timeline(
            simulation_id=simulation_id,
            start_round=start_round,
            end_round=end_round
        )
        
        return jsonify({
            "success": True,
            "data": {
                "rounds_count": len(timeline),
                "timeline": timeline
            }
        })
        
    except Exception as e:
        logger.error(f"Failed to get timeline: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/agent-stats', methods=['GET'])
def get_agent_stats(simulation_id: str):
    """
    Get eachAgentStatistics
    
    For frontend display of agent activity ranking and statistics.
    """
    try:
        stats = SimulationRunner.get_agent_stats(simulation_id)
        
        return jsonify({
            "success": True,
            "data": {
                "agents_count": len(stats),
                "stats": stats
            }
        })
        
    except Exception as e:
        logger.error(f"Failed to get agent statistics: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


def _economy_store_or_404(simulation_id: str):
    if not simulation_id or simulation_id in {".", ".."} or any(
        token in simulation_id for token in ("/", "\\", "\x00")
    ):
        return None, (jsonify({"success": False, "error": "Invalid simulation id"}), 400)
    db_path = os.path.join(Config.OASIS_SIMULATION_DATA_DIR, simulation_id, "economy.db")
    if not os.path.isfile(db_path):
        return None, (jsonify({
            "success": False,
            "error": "Economic twin is not enabled or has not started for this simulation",
        }), 404)
    return EconomyStore(db_path, readonly=True), None


def _economy_page() -> tuple[int, int]:
    requested_limit = request.args.get("limit", 100, type=int)
    requested_offset = request.args.get("offset", 0, type=int)
    limit = min(max(requested_limit if requested_limit is not None else 100, 1), 1000)
    offset = max(requested_offset if requested_offset is not None else 0, 0)
    return limit, offset


@simulation_bp.route('/<simulation_id>/economy/summary', methods=['GET'])
def get_economy_summary(simulation_id: str):
    """Get the latest economic metrics and runtime health."""
    try:
        store, error = _economy_store_or_404(simulation_id)
        if error:
            return error
        return jsonify({"success": True, "data": store.summary()})
    except Exception as exc:
        logger.error(f"Failed to get economy summary: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


@simulation_bp.route('/<simulation_id>/economy/agents', methods=['GET'])
def get_economy_agents(simulation_id: str):
    """Get canonical cross-platform identities and wallet balances."""
    try:
        store, error = _economy_store_or_404(simulation_id)
        if error:
            return error
        limit, offset = _economy_page()
        agents = store.list_agents(limit=limit, offset=offset)
        return jsonify({"success": True, "data": {"agents": agents, "count": len(agents)}})
    except Exception as exc:
        logger.error(f"Failed to get economy agents: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


@simulation_bp.route('/<simulation_id>/economy/jobs', methods=['GET'])
def get_economy_jobs(simulation_id: str):
    """Get jobs and their validated state transitions."""
    try:
        store, error = _economy_store_or_404(simulation_id)
        if error:
            return error
        limit, offset = _economy_page()
        jobs = store.list_jobs(limit=limit, offset=offset)
        return jsonify({"success": True, "data": {"jobs": jobs, "count": len(jobs)}})
    except Exception as exc:
        logger.error(f"Failed to get economy jobs: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


@simulation_bp.route('/<simulation_id>/economy/events', methods=['GET'])
def get_economy_events(simulation_id: str):
    """Get the economic event stream."""
    try:
        store, error = _economy_store_or_404(simulation_id)
        if error:
            return error
        limit, offset = _economy_page()
        events = store.list_events(limit=limit, offset=offset)
        return jsonify({"success": True, "data": {"events": events, "count": len(events)}})
    except Exception as exc:
        logger.error(f"Failed to get economy events: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


@simulation_bp.route('/<simulation_id>/economy/ledger', methods=['GET'])
def get_economy_ledger(simulation_id: str):
    """Get transaction-level ledger evidence with balance checks."""
    try:
        store, error = _economy_store_or_404(simulation_id)
        if error:
            return error
        limit, offset = _economy_page()
        entries = store.list_ledger(limit=limit, offset=offset)
        return jsonify({"success": True, "data": {"transactions": entries, "count": len(entries)}})
    except Exception as exc:
        logger.error(f"Failed to get economy ledger: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500


# ============== Database query interface ==============

@simulation_bp.route('/<simulation_id>/posts', methods=['GET'])
def get_simulation_posts(simulation_id: str):
    """
    Get posts in simulation
    
    Query parameters:
        platform: Platform type（twitter/reddit）
        limit: Return count（Default50）
        offset: Offset
    
    Return post list (read from SQLite database)
    """
    try:
        platform = request.args.get('platform', 'reddit')
        limit = request.args.get('limit', 50, type=int)
        offset = request.args.get('offset', 0, type=int)
        
        sim_dir = os.path.join(
            os.path.dirname(__file__),
            f'../../uploads/simulations/{simulation_id}'
        )
        
        db_file = f"{platform}_simulation.db"
        db_path = os.path.join(sim_dir, db_file)
        
        if not os.path.exists(db_path):
            return jsonify({
                "success": True,
                "data": {
                    "platform": platform,
                    "count": 0,
                    "posts": [],
                    "message": "Database does not exist，SimulationMay not have run yet"
                }
            })
        
        import sqlite3
        conn = sqlite3.connect(db_path)
        try:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            try:
                cursor.execute("""
                    SELECT * FROM post 
                    ORDER BY created_at DESC 
                    LIMIT ? OFFSET ?
                """, (limit, offset))

                posts = [dict(row) for row in cursor.fetchall()]

                cursor.execute("SELECT COUNT(*) FROM post")
                total = cursor.fetchone()[0]

            except sqlite3.OperationalError:
                posts = []
                total = 0
        finally:
            conn.close()
        
        return jsonify({
            "success": True,
            "data": {
                "platform": platform,
                "total": total,
                "count": len(posts),
                "posts": posts
            }
        })
        
    except Exception as e:
        logger.error(f"Failed to get posts: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/<simulation_id>/comments', methods=['GET'])
def get_simulation_comments(simulation_id: str):
    """
    Get comments in simulation（OnlyReddit）
    
    Query parameters:
        post_id: Filter postsID（Optional）
        limit: Return count
        offset: Offset
    """
    try:
        post_id = request.args.get('post_id')
        limit = request.args.get('limit', 50, type=int)
        offset = request.args.get('offset', 0, type=int)
        
        sim_dir = os.path.join(
            os.path.dirname(__file__),
            f'../../uploads/simulations/{simulation_id}'
        )
        
        db_path = os.path.join(sim_dir, "reddit_simulation.db")
        
        if not os.path.exists(db_path):
            return jsonify({
                "success": True,
                "data": {
                    "count": 0,
                    "comments": []
                }
            })
        
        import sqlite3
        conn = sqlite3.connect(db_path)
        try:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            try:
                if post_id:
                    cursor.execute("""
                        SELECT * FROM comment 
                        WHERE post_id = ?
                        ORDER BY created_at DESC 
                        LIMIT ? OFFSET ?
                    """, (post_id, limit, offset))
                else:
                    cursor.execute("""
                        SELECT * FROM comment 
                        ORDER BY created_at DESC 
                        LIMIT ? OFFSET ?
                    """, (limit, offset))

                comments = [dict(row) for row in cursor.fetchall()]

            except sqlite3.OperationalError:
                comments = []
        finally:
            conn.close()
        
        return jsonify({
            "success": True,
            "data": {
                "count": len(comments),
                "comments": comments
            }
        })
        
    except Exception as e:
        logger.error(f"Failed to get comments: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


# ============== Stateless Persona Interview Fallback ==============

def _resolve_simulation_dir(simulation_id: str) -> str:
    from ..services.workspace import require
    require('simulation', simulation_id)
    primary = os.path.join(SimulationRunner.RUN_STATE_DIR, simulation_id)
    if os.path.isdir(primary):
        return primary
    fallback = os.path.join(Config.OASIS_SIMULATION_DATA_DIR, simulation_id)
    if os.path.isdir(fallback):
        return fallback
    return primary


def _profile_availability(simulation_id: str) -> tuple[bool, bool, bool]:
    sim_dir = _resolve_simulation_dir(simulation_id)
    has_twitter = os.path.isfile(os.path.join(sim_dir, "twitter_profiles.csv"))
    has_reddit = os.path.isfile(os.path.join(sim_dir, "reddit_profiles.json"))
    return (has_twitter or has_reddit), has_twitter, has_reddit


def _load_saved_persona_profiles(simulation_id: str) -> tuple[dict[int, dict], dict]:
    sim_dir = _resolve_simulation_dir(simulation_id)
    config: dict = {}
    config_path = os.path.join(sim_dir, "simulation_config.json")
    if os.path.isfile(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                config = loaded
        except Exception as exc:
            logger.warning("Failed to load simulation_config.json for stateless interview (%s): %s", simulation_id, exc)

    profiles: dict[int, dict] = {}
    for idx, cfg in enumerate(config.get("agent_configs") or []):
        if not isinstance(cfg, dict):
            continue
        raw_id = cfg.get("agent_id", idx)
        try:
            agent_id = int(raw_id)
        except (TypeError, ValueError):
            agent_id = idx
        profiles[agent_id] = {
            "agent_id": agent_id,
            "name": str(cfg.get("entity_name") or f"Agent_{agent_id}"),
            "username": f"agent_{agent_id}",
            "bio": str(cfg.get("entity_type") or ""),
            "persona": "",
            "profession": str(cfg.get("entity_type") or ""),
            "stance": str(cfg.get("stance") or ""),
            "stance_rationale": str(cfg.get("stance_rationale") or ""),
        }

    reddit_path = os.path.join(sim_dir, "reddit_profiles.json")
    if os.path.isfile(reddit_path):
        try:
            with open(reddit_path, "r", encoding="utf-8") as handle:
                reddit_data = json.load(handle)
            if isinstance(reddit_data, list):
                for idx, item in enumerate(reddit_data):
                    if not isinstance(item, dict):
                        continue
                    raw_id = item.get("user_id", item.get("agent_id", idx))
                    try:
                        agent_id = int(raw_id)
                    except (TypeError, ValueError):
                        agent_id = idx
                    entry = profiles.setdefault(agent_id, {"agent_id": agent_id})
                    for src_key, dst_key in (
                        ("name", "name"),
                        ("realname", "name"),
                        ("username", "username"),
                        ("bio", "bio"),
                        ("persona", "persona"),
                        ("profession", "profession"),
                        ("age", "age"),
                        ("gender", "gender"),
                        ("mbti", "mbti"),
                        ("country", "country"),
                        ("interested_topics", "interested_topics"),
                    ):
                        val = item.get(src_key)
                        if val is not None and val != "":
                            entry[dst_key] = val
        except Exception as exc:
            logger.warning("Failed to read reddit_profiles.json for stateless interview (%s): %s", simulation_id, exc)

    twitter_path = os.path.join(sim_dir, "twitter_profiles.csv")
    if os.path.isfile(twitter_path):
        try:
            with open(twitter_path, "r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                for idx, row in enumerate(reader):
                    raw_id = row.get("user_id", idx)
                    try:
                        agent_id = int(raw_id)
                    except (TypeError, ValueError):
                        agent_id = idx
                    entry = profiles.setdefault(agent_id, {"agent_id": agent_id})
                    if row.get("name") and not entry.get("name"):
                        entry["name"] = row["name"]
                    if row.get("username") and not entry.get("username"):
                        entry["username"] = row["username"]
                    if row.get("description") and not entry.get("bio"):
                        entry["bio"] = row["description"]
                    if row.get("user_char") and not entry.get("persona"):
                        entry["persona"] = row["user_char"]
        except Exception as exc:
            logger.warning("Failed to read twitter_profiles.csv for stateless interview (%s): %s", simulation_id, exc)

    return profiles, config


def _default_stateless_platform(simulation_id: str, requested_platform: str | None) -> str:
    if requested_platform in ("twitter", "reddit"):
        return requested_platform
    sim_dir = _resolve_simulation_dir(simulation_id)
    has_twitter_log = os.path.isfile(os.path.join(sim_dir, "twitter", "actions.jsonl"))
    has_reddit_log = os.path.isfile(os.path.join(sim_dir, "reddit", "actions.jsonl"))
    _, has_twitter, has_reddit = _profile_availability(simulation_id)
    if has_reddit_log and not has_twitter_log:
        return "reddit"
    if has_twitter_log and not has_reddit_log:
        return "twitter"
    if has_twitter and not has_reddit:
        return "twitter"
    return "reddit" if has_reddit else "twitter"


def _stateless_interview_one(
    simulation_id: str,
    agent_id: int,
    prompt: str,
    platform: str | None,
    profiles: dict[int, dict],
    config: dict,
) -> dict:
    from ..utils.llm_client import LLMClient

    try:
        numeric_agent_id = int(agent_id)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid agent_id: {agent_id}")

    profile = profiles.get(numeric_agent_id)
    if profile is None:
        raise ValueError(f"Agent {numeric_agent_id} not found in saved profiles for simulation {simulation_id}")

    resolved_platform = _default_stateless_platform(simulation_id, platform)
    recent_actions = SimulationRunner.get_all_actions(
        simulation_id=simulation_id,
        agent_id=numeric_agent_id,
    )
    action_lines = []
    for action in recent_actions[:12]:
        args = action.action_args or {}
        text = (
            args.get("content")
            or args.get("quote_content")
            or args.get("original_content")
            or args.get("post_content")
            or args.get("query")
            or action.result
            or ""
        )
        snippet = str(text).strip()[:280]
        if snippet:
            action_lines.append(f"- Round {action.round_num} ({action.platform} {action.action_type}): {snippet}")
        elif action.action_type:
            action_lines.append(f"- Round {action.round_num} ({action.platform} {action.action_type})")

    actions_summary = "\n".join(action_lines) if action_lines else "(No recorded simulation actions yet.)"
    target = config.get("prediction_target") or {}
    context_topic = target.get("question") or config.get("simulation_requirement") or ""
    clean_question = prompt
    if clean_question.startswith(INTERVIEW_PROMPT_PREFIX):
        clean_question = clean_question[len(INTERVIEW_PROMPT_PREFIX):].strip()

    persona_parts = [
        f"Name: {profile.get('name') or f'Agent_{numeric_agent_id}'}",
    ]
    if profile.get("username"):
        persona_parts.append(f"Handle: {profile['username']}")
    if profile.get("profession"):
        persona_parts.append(f"Role/Profession: {profile['profession']}")
    if profile.get("bio"):
        persona_parts.append(f"Bio: {profile['bio']}")
    if profile.get("stance"):
        stance_line = f"Stance: {profile['stance']}"
        if profile.get("stance_rationale"):
            stance_line += f" ({profile['stance_rationale']})"
        persona_parts.append(stance_line)
    if profile.get("persona"):
        persona_parts.append(f"Persona: {str(profile['persona'])[:2000]}")

    system_prompt = (
        "You are roleplaying a simulated participant being interviewed after a social simulation. "
        "Answer directly in first person, grounded strictly in your saved persona and your recorded simulation actions. "
        "Do not mention being an AI or call any tools.\n\n"
        + "\n".join(persona_parts)
    )
    user_prompt = (
        (f"Simulation context: {context_topic}\n\n" if context_topic else "")
        + f"Your recent actions during the simulation:\n{actions_summary}\n\n"
        + f"Interview question:\n{clean_question}"
    )

    answer = LLMClient(task="chat").chat(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.7,
        max_tokens=1024,
    )
    now = datetime.now().isoformat()
    return {
        "agent_id": numeric_agent_id,
        "response": answer,
        "platform": resolved_platform,
        "timestamp": now,
        "interview_mode": "stateless",
    }


def _stateless_interview_agent(
    simulation_id: str,
    agent_id: int,
    prompt: str,
    platform: str | None = None,
) -> dict:
    profiles, config = _load_saved_persona_profiles(simulation_id)
    single = _stateless_interview_one(simulation_id, agent_id, prompt, platform, profiles, config)
    now = single["timestamp"]
    resolved_platform = single["platform"]
    if platform in ("twitter", "reddit"):
        result_payload = single
    else:
        result_payload = {
            "agent_id": single["agent_id"],
            "prompt": prompt,
            "platform": resolved_platform,
            "response": single["response"],
            "interview_mode": "stateless",
            "platforms": {
                resolved_platform: single,
            },
        }
    return {
        "success": True,
        "agent_id": single["agent_id"],
        "prompt": prompt,
        "platform": resolved_platform,
        "response": single["response"],
        "interview_mode": "stateless",
        "result": result_payload,
        "timestamp": now,
    }


def _stateless_interview_batch(
    simulation_id: str,
    interviews: list[dict],
    platform: str | None = None,
) -> dict:
    from ..services.workflow_execution import WorkflowHalt

    profiles, config = _load_saved_persona_profiles(simulation_id)
    results: dict[str, dict] = {}

    if len(interviews) == 1:
        item = interviews[0]
        item_platform = item.get("platform") or platform
        entry = _stateless_interview_one(
            simulation_id,
            item["agent_id"],
            item.get("prompt", ""),
            item_platform,
            profiles,
            config,
        )
        results[f"{entry['platform']}_{entry['agent_id']}"] = entry
    else:
        workers = max(1, min(5, len(interviews)))
        ordered_entries: list[dict | None] = [None] * len(interviews)
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        halted = False
        try:
            future_map = {
                executor.submit(
                    copy_context().run,
                    _stateless_interview_one,
                    simulation_id,
                    item["agent_id"],
                    item.get("prompt", ""),
                    item.get("platform") or platform,
                    profiles,
                    config,
                ): idx
                for idx, item in enumerate(interviews)
            }
            for future in concurrent.futures.as_completed(future_map):
                idx = future_map[future]
                try:
                    ordered_entries[idx] = future.result()
                except WorkflowHalt:
                    halted = True
                    raise
        finally:
            executor.shutdown(wait=not halted, cancel_futures=halted)

        for entry in ordered_entries:
            if entry is not None:
                results[f"{entry['platform']}_{entry['agent_id']}"] = entry

    now = datetime.now().isoformat()
    return {
        "success": True,
        "interviews_count": len(interviews),
        "interview_mode": "stateless",
        "result": {
            "interviews_count": len(results),
            "results": results,
            "interview_mode": "stateless",
        },
        "timestamp": now,
    }


def _stateless_interview_all(
    simulation_id: str,
    prompt: str,
    platform: str | None = None,
) -> dict:
    profiles, config = _load_saved_persona_profiles(simulation_id)
    agent_ids: list[int] = []
    for cfg in config.get("agent_configs") or []:
        if isinstance(cfg, dict) and cfg.get("agent_id") is not None:
            try:
                aid = int(cfg["agent_id"])
            except (TypeError, ValueError):
                continue
            if aid in profiles and aid not in agent_ids:
                agent_ids.append(aid)
    if not agent_ids:
        agent_ids = sorted(profiles.keys())
    if not agent_ids:
        raise ValueError(f"No saved agent profiles found for simulation: {simulation_id}")

    interviews = [{"agent_id": aid, "prompt": prompt} for aid in agent_ids]
    return _stateless_interview_batch(simulation_id, interviews, platform=platform)


# ============== Interview Interview interface ==============

@simulation_bp.route('/interview', methods=['POST'])
def interview_agent():
    """
    Interview individualAgent

    Note: This feature requires simulation to be in a running or completed state (run the simulation and wait for it to progress).

    Request (JSON):
        {
            "simulation_id": "sim_xxxx",       // Required，Simulation ID
            "agent_id": 0,                     // Required，Agent ID
            "prompt": "What do you think about this？",  // Required，Interview question
            "platform": "twitter",             // Optional，Specified platform（twitter/reddit）
                                               // When not specified: Both platforms in dual-platform simulations
            "timeout": 60                      // Optional, timeout in seconds, default 60
        }

    Return (when platform not specified, returns results from both platforms):
        {
            "success": true,
            "data": {
                "agent_id": 0,
                "prompt": "What do you think about this？",
                "result": {
                    "agent_id": 0,
                    "prompt": "...",
                    "platforms": {
                        "twitter": {"agent_id": 0, "response": "...", "platform": "twitter"},
                        "reddit": {"agent_id": 0, "response": "...", "platform": "reddit"}
                    }
                },
                "timestamp": "2025-12-08T10:00:01"
            }
        }

    Return（Specifiedplatform）：
        {
            "success": true,
            "data": {
                "agent_id": 0,
                "prompt": "What do you think about this？",
                "result": {
                    "agent_id": 0,
                    "response": "I think...",
                    "platform": "twitter",
                    "timestamp": "2025-12-08T10:00:00"
                },
                "timestamp": "2025-12-08T10:00:01"
            }
        }
    """
    try:
        data = request.get_json() or {}
        
        simulation_id = data.get('simulation_id')
        agent_id = data.get('agent_id')
        prompt = data.get('prompt')
        platform = data.get('platform')  # Optional：twitter/reddit/None
        timeout = data.get('timeout', 60)
        
        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400
        
        if agent_id is None:
            return jsonify({
                "success": False,
                "error": "Please provide agent_id"
            }), 400
        
        if not prompt:
            return jsonify({
                "success": False,
                "error": "Please provide prompt（Interview question）"
            }), 400
        
        # VerifyplatformParameters
        if platform and platform not in ("twitter", "reddit"):
            return jsonify({
                "success": False,
                "error": "platform Parameter can only be 'twitter' Or 'reddit'"
            }), 400
        
        # Check environment status; fall back to stateless persona interview when profiles exist
        if not SimulationRunner.check_env_alive(simulation_id):
            has_profiles, _, _ = _profile_availability(simulation_id)
            if has_profiles:
                result = _stateless_interview_agent(
                    simulation_id=simulation_id,
                    agent_id=agent_id,
                    prompt=prompt,
                    platform=platform,
                )
                return jsonify({
                    "success": result.get("success", False),
                    "data": result
                })
            return jsonify({
                "success": False,
                "error": "Simulation environment not running or closed. Please ensure simulation is started and wait for it to progress."
            }), 400
        
        # Optimizeprompt，Add prefix to avoidAgent call tools
        optimized_prompt = optimize_interview_prompt(prompt)
        
        result = SimulationRunner.interview_agent(
            simulation_id=simulation_id,
            agent_id=agent_id,
            prompt=optimized_prompt,
            platform=platform,
            timeout=timeout
        )
        result.setdefault("interview_mode", "ipc")

        return jsonify({
            "success": result.get("success", False),
            "data": result
        })
        
    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 400
        
    except TimeoutError as e:
        return jsonify({
            "success": False,
            "error": f"WaitInterviewResponse timeout: {str(e)}"
        }), 504
        
    except Exception as e:
        logger.error(f"InterviewFailed: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/interview/batch', methods=['POST'])
def interview_agents_batch():
    """
    Batch interview multipleAgent

    Note: This feature requires simulation to be in a running or completed state.

    Request (JSON):
        {
            "simulation_id": "sim_xxxx",       // Required，Simulation ID
            "interviews": [                    // Required，Interview list
                {
                    "agent_id": 0,
                    "prompt": "Your opinion onAWhat do you think？",
                    "platform": "twitter"      // Optional, interview this agent on specified platform
                },
                {
                    "agent_id": 1,
                    "prompt": "Your opinion onBWhat do you think？"  // Not specifiedplatform[then]UseDefaultValue
                }
            ],
            "platform": "reddit",              // Optional, Default platform (overridden by each item's platform)
                                               // When not specified: Both platforms in dual-platform simulations, single platform in single-platform simulations
            "timeout": 120                     // Optional, timeout in seconds, default 120
        }

    Returns:
        {
            "success": true,
            "data": {
                "interviews_count": 2,
                "result": {
                    "interviews_count": 4,
                    "results": {
                        "twitter_0": {"agent_id": 0, "response": "...", "platform": "twitter"},
                        "reddit_0": {"agent_id": 0, "response": "...", "platform": "reddit"},
                        "twitter_1": {"agent_id": 1, "response": "...", "platform": "twitter"},
                        "reddit_1": {"agent_id": 1, "response": "...", "platform": "reddit"}
                    }
                },
                "timestamp": "2025-12-08T10:00:01"
            }
        }
    """
    try:
        data = request.get_json() or {}

        simulation_id = data.get('simulation_id')
        interviews = data.get('interviews')
        platform = data.get('platform')  # Optional：twitter/reddit/None
        timeout = data.get('timeout', 120)

        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400

        if not interviews or not isinstance(interviews, list):
            return jsonify({
                "success": False,
                "error": "Please provide interviews（Interview list）"
            }), 400

        # VerifyplatformParameters
        if platform and platform not in ("twitter", "reddit"):
            return jsonify({
                "success": False,
                "error": "platform Parameter can only be 'twitter' Or 'reddit'"
            }), 400

        # Verify each interview item
        for i, interview in enumerate(interviews):
            if 'agent_id' not in interview:
                return jsonify({
                    "success": False,
                    "error": f"Interview list item{i+1}Missing agent_id"
                }), 400
            if 'prompt' not in interview:
                return jsonify({
                    "success": False,
                    "error": f"Interview list item{i+1}Missing prompt"
                }), 400
            # Verify each item'splatform（IfHas）
            item_platform = interview.get('platform')
            if item_platform and item_platform not in ("twitter", "reddit"):
                return jsonify({
                    "success": False,
                    "error": f"Interview list item {i+1}: platform must be 'twitter' or 'reddit'"
                }), 400

        # Check environment status; fall back to stateless persona interview when profiles exist
        if not SimulationRunner.check_env_alive(simulation_id):
            has_profiles, _, _ = _profile_availability(simulation_id)
            if has_profiles:
                result = _stateless_interview_batch(
                    simulation_id=simulation_id,
                    interviews=interviews,
                    platform=platform,
                )
                return jsonify({
                    "success": result.get("success", False),
                    "data": result
                })
            return jsonify({
                "success": False,
                "error": "Simulation environment not running or closed. Please ensure simulation is started and wait for it to progress."
            }), 400

        # OptimizeEachInterview itemprompt，Add prefix to avoidAgent call tools
        optimized_interviews = []
        for interview in interviews:
            optimized_interview = interview.copy()
            optimized_interview['prompt'] = optimize_interview_prompt(interview.get('prompt', ''))
            optimized_interviews.append(optimized_interview)

        result = SimulationRunner.interview_agents_batch(
            simulation_id=simulation_id,
            interviews=optimized_interviews,
            platform=platform,
            timeout=timeout
        )
        result.setdefault("interview_mode", "ipc")

        return jsonify({
            "success": result.get("success", False),
            "data": result
        })

    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 400

    except TimeoutError as e:
        return jsonify({
            "success": False,
            "error": f"Wait for batchInterviewResponse timeout: {str(e)}"
        }), 504

    except Exception as e:
        logger.error(f"BatchInterviewFailed: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/interview/all', methods=['POST'])
def interview_all_agents():
    """
    Global interview - UseInterview all with same questionAgent

    Note: This feature requires simulation to be in a running or completed state.

    Request (JSON):
        {
            "simulation_id": "sim_xxxx",            // Required，Simulation ID
            "prompt": "What is your overall view on this?",  // Required, interview question (avoid enabling agent to use tools)
            "platform": "reddit",                   // Optional, Specified platform (twitter/reddit)
                                                    // When not specified: Both platforms in dual-platform simulations, single platform in single-platform simulations
            "timeout": 180                          // Optional, timeout in seconds, default 180
        }

    Returns:
        {
            "success": true,
            "data": {
                "interviews_count": 50,
                "result": {
                    "interviews_count": 100,
                    "results": {
                        "twitter_0": {"agent_id": 0, "response": "...", "platform": "twitter"},
                        "reddit_0": {"agent_id": 0, "response": "...", "platform": "reddit"},
                        ...
                    }
                },
                "timestamp": "2025-12-08T10:00:01"
            }
        }
    """
    try:
        data = request.get_json() or {}

        simulation_id = data.get('simulation_id')
        prompt = data.get('prompt')
        platform = data.get('platform')  # Optional：twitter/reddit/None
        timeout = data.get('timeout', 180)

        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400

        if not prompt:
            return jsonify({
                "success": False,
                "error": "Please provide prompt（Interview question）"
            }), 400

        # VerifyplatformParameters
        if platform and platform not in ("twitter", "reddit"):
            return jsonify({
                "success": False,
                "error": "platform Parameter can only be 'twitter' Or 'reddit'"
            }), 400

        # Check environment status; fall back to stateless persona interview when profiles exist
        if not SimulationRunner.check_env_alive(simulation_id):
            has_profiles, _, _ = _profile_availability(simulation_id)
            if has_profiles:
                result = _stateless_interview_all(
                    simulation_id=simulation_id,
                    prompt=prompt,
                    platform=platform,
                )
                return jsonify({
                    "success": result.get("success", False),
                    "data": result
                })
            return jsonify({
                "success": False,
                "error": "Simulation environment not running or closed. Please ensure simulation is started and wait for it to progress."
            }), 400

        # Optimizeprompt，Add prefix to avoidAgent call tools
        optimized_prompt = optimize_interview_prompt(prompt)

        result = SimulationRunner.interview_all_agents(
            simulation_id=simulation_id,
            prompt=optimized_prompt,
            platform=platform,
            timeout=timeout
        )
        result.setdefault("interview_mode", "ipc")

        return jsonify({
            "success": result.get("success", False),
            "data": result
        })

    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 400

    except TimeoutError as e:
        return jsonify({
            "success": False,
            "error": f"Wait for globalInterviewResponse timeout: {str(e)}"
        }), 504

    except Exception as e:
        logger.error(f"GlobalInterviewFailed: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/interview/history', methods=['POST'])
def get_interview_history():
    """
    GetInterviewHistorical records

    Read all from simulation databaseInterviewRecord

    Request (JSON):
        {
            "simulation_id": "sim_xxxx",  // Required，Simulation ID
            "platform": "reddit",          // Optional，Platform type（reddit/twitter）
                                           // If not specified, return all history of both platforms
            "agent_id": 0,                 // Optional, Get interview history for only this agent
            "limit": 100                   // Optional，Return count，Default100
        }

    Returns:
        {
            "success": true,
            "data": {
                "count": 10,
                "history": [
                    {
                        "agent_id": 0,
                        "response": "I think...",
                        "prompt": "What do you think about this？",
                        "timestamp": "2025-12-08T10:00:00",
                        "platform": "reddit"
                    },
                    ...
                ]
            }
        }
    """
    try:
        data = request.get_json() or {}
        
        simulation_id = data.get('simulation_id')
        platform = data.get('platform')  # If not specified, return history of both platforms
        agent_id = data.get('agent_id')
        limit = data.get('limit', 100)
        
        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400

        history = SimulationRunner.get_interview_history(
            simulation_id=simulation_id,
            platform=platform,
            agent_id=agent_id,
            limit=limit
        )

        return jsonify({
            "success": True,
            "data": {
                "count": len(history),
                "history": history
            }
        })

    except Exception as e:
        logger.error(f"Failed to get interview history: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/env-status', methods=['GET', 'POST'])
def get_env_status():
    """
    Get simulation environment status

    Check if simulation environment is alive or if stateless persona interviews
    are available from saved profiles.

    Request (JSON or query params):
        {
            "simulation_id": "sim_xxxx"  // Required, Simulation ID
        }

    Returns:
        {
            "success": true,
            "data": {
                "simulation_id": "sim_xxxx",
                "env_alive": true,
                "twitter_available": true,
                "reddit_available": true,
                "interview_available": true,
                "interview_mode": "ipc",
                "message": "Environment running, ready to receive interview requests"
            }
        }
    """
    try:
        data = request.get_json(silent=True) or {}
        simulation_id = data.get('simulation_id') or request.args.get('simulation_id')
        
        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400

        env_alive = SimulationRunner.check_env_alive(simulation_id)
        
        # Get more detailed status information
        env_status = SimulationRunner.get_env_status_detail(simulation_id)
        has_profiles, _, _ = _profile_availability(simulation_id)
        interview_available = bool(env_alive or has_profiles)
        interview_mode = "ipc" if env_alive else ("stateless" if has_profiles else "unavailable")

        if env_alive:
            message = "Environment running, ready to receive interview requests"
        elif has_profiles:
            message = "Simulation environment closed; stateless persona interviews are available from saved profiles"
        else:
            message = "Environment not running or closed"

        return jsonify({
            "success": True,
            "data": {
                "simulation_id": simulation_id,
                "env_alive": env_alive,
                "twitter_available": env_status.get("twitter_available", False),
                "reddit_available": env_status.get("reddit_available", False),
                "interview_available": interview_available,
                "interview_mode": interview_mode,
                "message": message
            }
        })

    except Exception as e:
        logger.error(f"Failed to get environment status: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500


@simulation_bp.route('/close-env', methods=['POST'])
def close_simulation_env():
    """
    Close simulation environment
    
    Send close environment command to simulation to gracefully exit and wait for completion.

    Note: This is different from /stop. /stop terminates the simulation abruptly.
    This interface lets the simulation gracefully close the environment and exit.
    
    Request (JSON):
        {
            "simulation_id": "sim_xxxx",  // Required，Simulation ID
            "timeout": 30                  // Optional, timeout in seconds, default 30
        }
    
    Returns:
        {
            "success": true,
            "data": {
                "message": "Environment close command sent",
                "result": {...},
                "timestamp": "2025-12-08T10:00:01"
            }
        }
    """
    try:
        data = request.get_json() or {}
        
        simulation_id = data.get('simulation_id')
        timeout = data.get('timeout', 30)
        
        if not simulation_id:
            return jsonify({
                "success": False,
                "error": "Please provide simulation_id"
            }), 400
        
        result = SimulationRunner.close_simulation_env(
            simulation_id=simulation_id,
            timeout=timeout
        )
        
        # Update simulation status
        manager = SimulationManager()
        state = manager.get_simulation(simulation_id)
        if state:
            state.status = SimulationStatus.COMPLETED
            manager._save_simulation_state(state)
        
        return jsonify({
            "success": result.get("success", False),
            "data": result
        })
        
    except ValueError as e:
        return jsonify({
            "success": False,
            "error": str(e)
        }), 400
        
    except Exception as e:
        logger.error(f"Failed to close environment: {str(e)}")
        return jsonify({
            "success": False,
            "error": str(e),
            "traceback": traceback.format_exc()
        }), 500
