import service from './index'
import { resolveApiBaseUrl } from './baseUrl'

/**
 * Build the URL for the diagnostics JSON export (a file download / send_file attachment).
 * Returned as a URL rather than an axios call so the browser handles the download directly.
 * @param {String} simulationId
 */
export const getDiagnosticsExportUrl = (simulationId) => {
  const base = resolveApiBaseUrl(import.meta.env)
  return `${base}/api/simulation/${simulationId}/diagnostics/export`
}

/**
 * Create simulation
 * @param {Object} data - { project_id, graph_id?, enable_twitter?, enable_reddit? }
 */
export const createSimulation = (data) => {
  return service.post('/api/simulation/create', data)
}

/**
 * Prepare simulation environment (async task)
 * @param {Object} data - { simulation_id, entity_types?, use_llm_for_profiles?, parallel_profile_count?, force_regenerate? }
 */
export const prepareSimulation = (data) => {
  return service.post('/api/simulation/prepare', data)
}

/**
 * Query prepare task progress
 * @param {Object} data - { task_id?, simulation_id? }
 */
export const getPrepareStatus = (data) => {
  return service.post('/api/simulation/prepare/status', data)
}

/**
 * Get simulation status
 * @param {string} simulationId
 */
export const getSimulation = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}`)
}

/**
 * Get Agent Profiles for simulation
 * @param {string} simulationId
 * @param {string} platform - 'reddit' | 'twitter'
 */
export const getSimulationProfiles = (simulationId, platform = 'reddit') => {
  return service.get(`/api/simulation/${simulationId}/profiles`, { params: { platform } })
}

/**
 * Get Agent Profiles being generated in real-time
 * @param {string} simulationId
 * @param {string} platform - 'reddit' | 'twitter'
 */
export const getSimulationProfilesRealtime = (simulationId, platform = 'reddit') => {
  return service.get(`/api/simulation/${simulationId}/profiles/realtime`, { params: { platform } })
}

/**
 * Get simulation configuration
 * @param {string} simulationId
 */
export const getSimulationConfig = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/config`)
}

/**
 * Get simulation configuration being generated in real-time
 * @param {string} simulationId
 * @returns {Promise} Returns configuration information containing metadata and config content
 */
export const getSimulationConfigRealtime = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/config/realtime`)
}

/**
 * List all simulations
 * @param {string} projectId - Optional, filter by project ID
 */
export const listSimulations = (projectId) => {
  const params = projectId ? { project_id: projectId } : {}
  return service.get('/api/simulation/list', { params })
}

/**
 * Start simulation
 * @param {Object} data - { simulation_id, platform?, max_rounds?, enable_graph_memory_update? }
 */
export const startSimulation = (data) => {
  return service.post('/api/simulation/start', data)
}

export const getEconomySummary = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/economy/summary`)
}

export const getEconomyAgents = (simulationId, params = {}) => {
  return service.get(`/api/simulation/${simulationId}/economy/agents`, { params })
}

export const getEconomyJobs = (simulationId, params = {}) => {
  return service.get(`/api/simulation/${simulationId}/economy/jobs`, { params })
}

export const getEconomyEvents = (simulationId, params = {}) => {
  return service.get(`/api/simulation/${simulationId}/economy/events`, { params })
}

export const getEconomyLedger = (simulationId, params = {}) => {
  return service.get(`/api/simulation/${simulationId}/economy/ledger`, { params })
}

/**
 * Stop simulation
 * @param {Object} data - { simulation_id }
 */
export const stopSimulation = (data) => {
  return service.post('/api/simulation/stop', data)
}

/**
 * Get simulation real-time run status
 * @param {string} simulationId
 */
export const getRunStatus = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/run-status`)
}

/**
 * Get simulation detailed run status (including recent actions)
 * @param {string} simulationId
 */
export const getRunStatusDetail = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/run-status/detail`)
}

/**
 * Get posts from simulation
 * @param {string} simulationId
 * @param {string} platform - 'reddit' | 'twitter'
 * @param {number} limit - Number of results
 * @param {number} offset - Offset
 */
export const getSimulationPosts = (simulationId, platform = 'reddit', limit = 50, offset = 0) => {
  return service.get(`/api/simulation/${simulationId}/posts`, {
    params: { platform, limit, offset }
  })
}

/**
 * Get simulation timeline (summarized by rounds)
 * @param {string} simulationId
 * @param {number} startRound - Start round
 * @param {number} endRound - End round
 */
export const getSimulationTimeline = (simulationId, startRound = 0, endRound = null) => {
  const params = { start_round: startRound }
  if (endRound !== null) {
    params.end_round = endRound
  }
  return service.get(`/api/simulation/${simulationId}/timeline`, { params })
}

/**
 * Get Agent statistics
 * @param {string} simulationId
 */
export const getAgentStats = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/agent-stats`)
}

export const getRunDiagnostics = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/diagnostics`)
}

export const getAgentDiagnostics = (simulationId, params = {}) => {
  return service.get(`/api/simulation/${simulationId}/diagnostics/agents`, { params })
}

export const getTopicDiagnostics = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/diagnostics/topics`)
}

export const getOffTrackAgents = (simulationId) => {
  return service.get(`/api/simulation/${simulationId}/diagnostics/off-track`)
}

/**
 * Get simulation action history
 * @param {string} simulationId
 * @param {Object} params - { limit, offset, platform, agent_id, round_num }
 */
export const getSimulationActions = (simulationId, params = {}) => {
  return service.get(`/api/simulation/${simulationId}/actions`, { params })
}

/**
 * Close simulation environment (graceful shutdown)
 * @param {Object} data - { simulation_id, timeout? }
 */
export const closeSimulationEnv = (data) => {
  return service.post('/api/simulation/close-env', data)
}

/**
 * Get simulation environment status
 * @param {Object} data - { simulation_id }
 */
export const getEnvStatus = (data) => {
  return service.post('/api/simulation/env-status', data)
}

/**
 * Batch interview Agents
 * @param {Object} data - { simulation_id, interviews: [{ agent_id, prompt }] }
 */
export const interviewAgents = (data) => {
  return service.post('/api/simulation/interview/batch', data)
}

/**
 * Get simulation history list (with project details)
 * Used to display historical projects on home page
 * @param {number} limit - Return count limit
 */
export const getSimulationHistory = (limit = 20) => {
  return service.get('/api/simulation/history', { params: { limit } })
}

/**
 * Run the prepared simulation multiple times with different seeds and aggregate the
 * grounded forecast signal into a calibrated distribution (persisted to
 * ensemble_signal.json, which the report's forecast then prefers over a single run).
 * Returns immediately with a task_id; poll getEnsembleStatus for progress.
 * @param {Object} data - { simulation_id, runs?, max_rounds?, enable_graph_memory_update? }
 */
export const runEnsemble = (data) => {
  return service.post('/api/simulation/run-ensemble', data)
}

/**
 * Query ensemble progress by task_id (live progress) or read the latest persisted
 * ensemble_signal by simulation_id.
 * @param {Object} data - { task_id } or { simulation_id }
 */
export const getEnsembleStatus = (data) => {
  return service.post('/api/simulation/run-ensemble/status', data)
}

/**
 * Fork a baseline simulation into a counterfactual branch with an injected event.
 * @param {string} simulationId
 * @param {Object} data - { branch_label, injected_event, trigger_round?, narrative_override?, assumption_overrides?, poster_agent_id? }
 */
export const forkSimulation = (simulationId, data) => {
  return service.post(`/api/simulation/${encodeURIComponent(simulationId)}/fork`, data)
}

/**
 * List lineage branches and sibling simulations available to compare against simulationId.
 * @param {string} simulationId
 */
export const getSimulationBranches = (simulationId) => {
  return service.get(`/api/simulation/${encodeURIComponent(simulationId)}/branches`)
}

/**
 * Compare Branch A (baseline) vs. Branch B (counterfactual) side by side.
 * @param {string} baselineId
 * @param {string} branchId
 */
export const compareSimulations = (baselineId, branchId) => {
  return service.get('/api/simulation/compare', {
    params: { baseline_id: baselineId, branch_id: branchId }
  })
}

/**
 * List saved Domain-Native Arena runs for a simulation.
 * @param {string} simulationId
 */
export const listSimulationArenas = (simulationId) => {
  return service.get(`/api/simulation/${encodeURIComponent(simulationId)}/arenas`)
}

/**
 * Run a Domain-Native Arena (red_team_war_room or pricing_adoption_lab).
 * @param {string} simulationId
 * @param {Object} data - { arena_type, params }
 */
export const runSimulationArena = (simulationId, data) => {
  return service.post(`/api/simulation/${encodeURIComponent(simulationId)}/arenas/run`, data)
}

/**
 * Fetch a single saved Domain-Native Arena run.
 * @param {string} simulationId
 * @param {string} arenaRunId
 */
export const getSimulationArena = (simulationId, arenaRunId) => {
  return service.get(
    `/api/simulation/${encodeURIComponent(simulationId)}/arenas/${encodeURIComponent(arenaRunId)}`
  )
}

/**
 * Run a live source-citation check for a claim against the simulation's knowledge graph.
 * @param {string} simulationId
 * @param {Object} data - { statement }
 */
export const auditArenaClaim = (simulationId, data) => {
  return service.post(`/api/simulation/${encodeURIComponent(simulationId)}/arenas/audit-claim`, data)
}
