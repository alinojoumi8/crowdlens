<template>
  <div class="main-view">
    <!-- Header -->
    <header class="app-header">
      <div class="header-left">
        <a class="brand" href="/" @click.prevent="router.push('/')">CrowdLens</a>
      </div>
      
      <div class="header-center">
        <div class="view-switcher">
          <button 
            v-for="mode in ['graph', 'split', 'workbench']" 
            :key="mode"
            class="switch-btn"
            :class="{ active: viewMode === mode }"
            @click="viewMode = mode"
          >
            {{ { graph: 'Graph', split: 'Split', workbench: 'Workbench' }[mode] }}
          </button>
        </div>
      </div>

      <div class="header-right">
        <div class="workflow-step">
          <span class="step-num">Step {{ currentStep }}/5</span>
          <span class="step-name">{{ stepNames[currentStep - 1] }}</span>
        </div>
        <div class="step-divider"></div>
        <span class="status-indicator" :class="statusClass">
          <span class="dot"></span>
          {{ statusText }}
        </span>
      </div>
    </header>

    <!-- Main Content Area -->
    <main class="content-area">
      <!-- Left Panel: Graph -->
      <div class="panel-wrapper left" :style="leftPanelStyle" :inert="viewMode === 'workbench'">
        <GraphPanel 
          :graphData="graphData"
          :loading="graphLoading"
          :currentPhase="currentPhase"
          @refresh="refreshGraph"
          @toggle-maximize="toggleMaximize('graph')"
        />
      </div>

      <!-- Right Panel: Step Components -->
      <div class="panel-wrapper right" :style="rightPanelStyle" :inert="viewMode === 'graph'">
        <div v-if="error" class="workflow-error" role="alert">
          <p>{{ error }}</p>
          <button v-if="canRetryGraph" :disabled="startingGraph" @click="startBuildGraph">Retry graph build</button>
          <button v-else-if="missingPendingUpload" type="button" @click="router.push('/')">Return to Upload</button>
          <button v-else-if="currentProjectId === 'new'" :disabled="loading" @click="handleNewProject">Retry upload</button>
        </div>
        <!-- Step 1: Graph Build -->
        <Step1GraphBuild 
          v-if="currentStep === 1"
          :currentPhase="currentPhase"
          :projectData="projectData"
          :ontologyProgress="ontologyProgress"
          :buildProgress="buildProgress"
          :graphData="graphData"
          :systemLogs="systemLogs"
          @next-step="handleNextStep"
          @update-build-settings="graphBuildSettings = $event"
        />
        <!-- Step 2: Env Setup -->
        <Step2EnvSetup
          v-else-if="currentStep === 2"
          :projectData="projectData"
          :graphData="graphData"
          :systemLogs="systemLogs"
          @go-back="handleGoBack"
          @next-step="handleNextStep"
          @add-log="addLog"
        />
      </div>
    </main>
  </div>
</template>

<script setup>
import { noOverlap } from '../utils/poller'
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import GraphPanel from '../components/GraphPanel.vue'
import Step1GraphBuild from '../components/Step1GraphBuild.vue'
import Step2EnvSetup from '../components/Step2EnvSetup.vue'
import { generateOntology, getProject, buildGraph, getTaskStatus, getGraphData } from '../api/graph'
import { subscribeProgressStream } from '../api/stream'
import { isDemoMode } from '../demo/demoConfig'
import { getPendingUpload, clearPendingUpload } from '../store/pendingUpload'

const route = useRoute()
const router = useRouter()

// Layout State
const viewMode = ref('split') // graph | split | workbench

// Step State
const currentStep = ref(1) // 1: Graph Build, 2: Env Setup, 3: Simulation, 4: Report, 5: Interaction
const stepNames = ['Graph Build', 'Env Setup', 'Simulation', 'Report', 'Interaction']

// Data State
const currentProjectId = ref(route.params.projectId)
const loading = ref(false)
const startingGraph = ref(false)
const graphLoading = ref(false)
const error = ref('')
const missingPendingUpload = ref(false)
const projectData = ref(null)
const canRetryGraph = computed(() => {
  const status = projectData.value?.status
  return !!projectData.value?.ontology && (status === 'failed' || (status === 'ontology_generated' && !!error.value))
})
const graphData = ref(null)
const currentPhase = ref(-1) // -1: Upload, 0: Ontology, 1: Build, 2: Complete
const graphBuildSettings = ref({
  build_preset: 'fast_scan',
  chunk_size: 3600,
  chunk_overlap: 100,
  batch_size: 8,
  incremental: true
})
const ontologyProgress = ref(null)
const buildProgress = ref(null)
const systemLogs = ref([])

// Polling timers
let pollTimer = null
let taskStreamUnsub = null
let graphPollTimer = null
let isUnmounted = false

// --- Computed Layout Styles ---
const leftPanelStyle = computed(() => {
  if (viewMode.value === 'graph') return { width: '100%', opacity: 1, transform: 'translateX(0)' }
  if (viewMode.value === 'workbench') return { width: '0%', opacity: 0, transform: 'translateX(-20px)' }
  return { width: '50%', opacity: 1, transform: 'translateX(0)' }
})

const rightPanelStyle = computed(() => {
  if (viewMode.value === 'workbench') return { width: '100%', opacity: 1, transform: 'translateX(0)' }
  if (viewMode.value === 'graph') return { width: '0%', opacity: 0, transform: 'translateX(20px)' }
  return { width: '50%', opacity: 1, transform: 'translateX(0)' }
})

// --- Status Computed ---
const statusClass = computed(() => {
  if (error.value) return 'error'
  if (currentPhase.value >= 2) return 'completed'
  return 'processing'
})

const statusText = computed(() => {
  if (error.value) return 'Error'
  if (currentPhase.value >= 2) return 'Ready'
  if (currentPhase.value === 1) return 'Building Graph'
  if (currentPhase.value === 0) return 'Generating Ontology'
  return 'Initializing'
})

// --- Helpers ---
const addLog = (msg) => {
  const time = new Date().toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' }) + '.' + new Date().getMilliseconds().toString().padStart(3, '0')
  systemLogs.value.push({ time, msg })
  // Keep last 100 logs
  if (systemLogs.value.length > 100) {
    systemLogs.value.shift()
  }
}

// --- Layout Methods ---
const toggleMaximize = (target) => {
  if (viewMode.value === target) {
    viewMode.value = 'split'
  } else {
    viewMode.value = target
  }
}

const handleNextStep = (params = {}) => {
  if (currentStep.value < 5) {
    currentStep.value++
    addLog(`Entering Step ${currentStep.value}: ${stepNames[currentStep.value - 1]}`)

    // If entering Step 3 from Step 2, log simulation round config
    if (currentStep.value === 3 && params.maxRounds) {
      addLog(`Custom simulation rounds: ${params.maxRounds}`)
    }
  }
}

const handleGoBack = () => {
  if (currentStep.value > 1) {
    currentStep.value--
    addLog(`Back to Step ${currentStep.value}: ${stepNames[currentStep.value - 1]}`)
  }
}

// --- Data Logic ---

const initProject = async () => {
  addLog('Project view initialized.')
  if (currentProjectId.value === 'new') {
    await handleNewProject()
  } else {
    await loadProject()
  }
}

const handleNewProject = async () => {
  const pending = getPendingUpload()
  const pendingUrls = pending.urls || []
  if (!pending.isPending || (pending.files.length === 0 && pendingUrls.length === 0)) {
    missingPendingUpload.value = true
    error.value = 'Pending upload was cleared (e.g. after page reload). Return to Upload to select your sources again.'
    addLog('Error: No pending files or URLs found for new project.')
    return
  }
  missingPendingUpload.value = false

  try {
    loading.value = true
    error.value = ''
    currentPhase.value = 0
    ontologyProgress.value = { message: 'Uploading and analyzing docs...' }
    const sourceSummary = [
      pending.files.length ? `${pending.files.length} file(s)` : '',
      pendingUrls.length ? `${pendingUrls.length} URL(s)` : '',
    ].filter(Boolean).join(' + ')
    addLog(`Starting ontology generation: ${sourceSummary}...`)

    const formData = new FormData()
    pending.files.forEach(f => formData.append('files', f))
    pendingUrls.forEach(u => formData.append('urls', u))
    formData.append('simulation_requirement', pending.simulationRequirement)
    if (pending.workflowId) formData.append('workflow_id', pending.workflowId)
    // Attach to an existing case (as a new version) when the upload came from a case.
    if (pending.caseId) formData.append('case_id', pending.caseId)

    const res = await generateOntology(formData)
    if (isUnmounted) return
    if (res.success) {
      clearPendingUpload()
      currentProjectId.value = res.data.project_id
      projectData.value = res.data
      
      router.replace({ name: 'Process', params: { projectId: res.data.project_id } })
      ontologyProgress.value = null
      addLog(`Ontology generated successfully for project ${res.data.project_id}`)
      await startBuildGraph()
    } else {
      error.value = res.error || 'Ontology generation failed'
      addLog(`Error generating ontology: ${error.value}`)
    }
  } catch (err) {
    if (isUnmounted) return
    error.value = err.message
    addLog(`Exception in handleNewProject: ${err.message}`)
  } finally {
    if (!isUnmounted) loading.value = false
  }
}

const loadProject = async () => {
  try {
    loading.value = true
    addLog(`Loading project ${currentProjectId.value}...`)
    const res = await getProject(currentProjectId.value)
    if (isUnmounted) return
    if (res.success) {
      projectData.value = res.data
      updatePhaseByStatus(res.data.status)
      addLog(`Project loaded. Status: ${res.data.status}`)
      
      if (res.data.status === 'ontology_generated' && !res.data.graph_id) {
        await startBuildGraph()
      } else if (res.data.status === 'graph_building' && res.data.graph_build_task_id) {
        currentPhase.value = 1
        startPollingTask(res.data.graph_build_task_id)
        startGraphPolling({ intervalMs: 60000 })
      } else if (res.data.status === 'graph_completed' && res.data.graph_id) {
        currentPhase.value = 2
        await loadGraph(res.data.graph_id)
      }
    } else {
      error.value = res.error
      addLog(`Error loading project: ${res.error}`)
    }
  } catch (err) {
    if (isUnmounted) return
    error.value = err.message
    addLog(`Exception in loadProject: ${err.message}`)
  } finally {
    if (!isUnmounted) loading.value = false
  }
}

const updatePhaseByStatus = (status) => {
  switch (status) {
    case 'created':
    case 'ontology_generated': currentPhase.value = 0; break;
    case 'graph_building': currentPhase.value = 1; break;
    case 'graph_completed': currentPhase.value = 2; break;
    case 'failed': error.value = projectData.value?.error || 'Project failed'; currentPhase.value = 0; break;
  }
}

const startBuildGraph = async () => {
  if (startingGraph.value || isUnmounted) return
  startingGraph.value = true
  error.value = ''
  try {
    currentPhase.value = 1
    buildProgress.value = { progress: 0, message: 'Starting build...', detail: {} }
    addLog('Initiating graph build...')
    
    const res = await buildGraph({
      project_id: currentProjectId.value,
      ...graphBuildSettings.value
    })
    if (isUnmounted) return
    if (res.success) {
      addLog(`Graph build task started. Task ID: ${res.data.task_id}`)
      startGraphPolling({ intervalMs: 60000 })
      startPollingTask(res.data.task_id)
    } else {
      currentPhase.value = 0
      buildProgress.value = null
      error.value = res.error || 'Failed to start graph build'
      addLog(`Error starting build: ${error.value}`)
    }
  } catch (err) {
    if (isUnmounted) return
    currentPhase.value = 0
    buildProgress.value = null
    error.value = err.message
    addLog(`Exception in startBuildGraph: ${err.message}`)
  } finally {
    if (!isUnmounted) startingGraph.value = false
  }
}

const startGraphPolling = ({ intervalMs = 60000, fetchImmediately = false } = {}) => {
  stopGraphPolling()
  if (isUnmounted) return
  addLog(`Started slow graph data polling every ${Math.round(intervalMs / 1000)}s during build...`)
  const poll = noOverlap(fetchGraphData)
  if (fetchImmediately) {
    poll()
  }
  graphPollTimer = setInterval(poll, intervalMs)
}

const fetchGraphData = async () => {
  if (isUnmounted) return
  try {
    // Refresh project info to check for graph_id
    const projRes = await getProject(currentProjectId.value)
    if (isUnmounted) return
    if (projRes.success && projRes.data.graph_id) {
      const gRes = await getGraphData(projRes.data.graph_id)
      if (isUnmounted) return
      if (gRes.success) {
        graphData.value = gRes.data
        const nodeCount = gRes.data.node_count || gRes.data.nodes?.length || 0
        const edgeCount = gRes.data.edge_count || gRes.data.edges?.length || 0
        addLog(`Graph data refreshed. Nodes: ${nodeCount}, Edges: ${edgeCount}`)
      }
    }
  } catch (err) {
    console.warn('Graph fetch error:', err)
  }
}

const applyTaskSnapshot = async (task) => {
  if (isUnmounted || !task) return
  if (task.message && task.message !== buildProgress.value?.message) {
    addLog(task.message)
  }

  buildProgress.value = {
    progress: task.progress || 0,
    message: task.message,
    detail: {
      ...(task.progress_detail || {}),
      profile: task.result?.profile || task.progress_detail?.profile
    }
  }

  if (task.status === 'completed') {
    addLog('Graph build task completed.')
    stopPolling()
    stopGraphPolling() // Stop polling, do final load
    currentPhase.value = 2

    // Final load
    const projRes = await getProject(currentProjectId.value)
    if (isUnmounted) return
    if (projRes.success && projRes.data.graph_id) {
      projectData.value = projRes.data
      await loadGraph(projRes.data.graph_id)
    }
  } else if (task.status === 'failed' || task.status === 'cancelled') {
    stopPolling()
    stopGraphPolling()
    error.value = task.message || task.error || 'Graph build failed'
    currentPhase.value = 0
    const project = await getProject(currentProjectId.value)
    if (isUnmounted) return
    if (project.success) projectData.value = project.data
    addLog(`Graph build task failed: ${task.error || task.status}`)
  }
}

const startTaskFallbackPoll = (taskId) => {
  if (isUnmounted || pollTimer) return () => {}
  // One wrapper for the first call and the timer, so a slow first call is not overtaken.
  const poll = noOverlap(() => pollTaskStatus(taskId))
  poll()
  pollTimer = setInterval(poll, 2000)
  return () => {
    if (pollTimer) {
      clearInterval(pollTimer)
      pollTimer = null
    }
  }
}

const startPollingTask = (taskId) => {
  stopPolling()
  if (isUnmounted) return
  if (isDemoMode()) {
    startTaskFallbackPoll(taskId)
    return
  }
  taskStreamUnsub = subscribeProgressStream(`/api/stream/task/${encodeURIComponent(taskId)}`, {
    onProgress: (task) => {
      applyTaskSnapshot(task)
    },
    onDone: (info) => {
      taskStreamUnsub = null
      if (isUnmounted) return
      if (info?.reason === 'timeout') {
        startTaskFallbackPoll(taskId)
      } else if (info?.data) {
        applyTaskSnapshot(info.data)
      }
    },
    fallbackPoll: () => startTaskFallbackPoll(taskId)
  })
}

const pollTaskStatus = async (taskId) => {
  if (isUnmounted) return
  try {
    const res = await getTaskStatus(taskId)
    if (isUnmounted) return
    if (res.success) {
      await applyTaskSnapshot(res.data)
    }
  } catch (e) {
    console.error(e)
  }
}

const loadGraph = async (graphId) => {
  if (isUnmounted) return
  graphLoading.value = true
  addLog(`Loading full graph data: ${graphId}`)
  try {
    const res = await getGraphData(graphId)
    if (isUnmounted) return
    if (res.success) {
      graphData.value = res.data
      addLog('Graph data loaded successfully.')
    } else {
      addLog(`Failed to load graph data: ${res.error}`)
    }
  } catch (e) {
    if (!isUnmounted) addLog(`Exception loading graph: ${e.message}`)
  } finally {
    if (!isUnmounted) graphLoading.value = false
  }
}

const refreshGraph = () => {
  if (projectData.value?.graph_id) {
    addLog('Manual graph refresh triggered.')
    loadGraph(projectData.value.graph_id)
  }
}

const stopPolling = () => {
  if (taskStreamUnsub) {
    const unsub = taskStreamUnsub
    taskStreamUnsub = null
    unsub()
  }
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const stopGraphPolling = () => {
  if (graphPollTimer) {
    clearInterval(graphPollTimer)
    graphPollTimer = null
    addLog('Graph polling stopped.')
  }
}

onMounted(() => {
  initProject()
})

onUnmounted(() => {
  isUnmounted = true
  stopPolling()
  stopGraphPolling()
})
</script>

<style scoped>
.main-view {
  height: 100vh;
  display: flex;
  flex-direction: column;
  background: #FFF;
  overflow: hidden;
  font-family: 'Space Grotesk', 'Noto Sans SC', system-ui, sans-serif;
}

/* Header */
.app-header {
  height: 60px;
  border-bottom: 1px solid #EAEAEA;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  background: #FFF;
  z-index: 100;
  position: relative;
}

.header-center {
  position: absolute;
  left: 50%;
  transform: translateX(-50%);
}

.brand {
  font-family: 'JetBrains Mono', monospace;
  font-weight: 800;
  font-size: 18px;
  letter-spacing: 1px;
  cursor: pointer;
}

.view-switcher {
  display: flex;
  background: #F5F5F5;
  padding: 4px;
  border-radius: 6px;
  gap: 4px;
}

.switch-btn {
  border: none;
  background: transparent;
  padding: 6px 16px;
  font-size: 12px;
  font-weight: 600;
  color: #666;
  border-radius: 4px;
  cursor: pointer;
  transition: all 0.2s;
}

.switch-btn.active {
  background: #FFF;
  color: #000;
  box-shadow: 0 2px 4px rgba(0,0,0,0.05);
}

.status-indicator {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: #666;
  font-weight: 500;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 16px;
}

.workflow-step {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
}

.step-num {
  font-family: 'JetBrains Mono', monospace;
  font-weight: 700;
  color: #999;
}

.step-name {
  font-weight: 700;
  color: #000;
}

.step-divider {
  width: 1px;
  height: 14px;
  background-color: #E0E0E0;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #CCC;
}

.status-indicator.processing .dot { background: #FF5722; animation: pulse 1s infinite; }
.status-indicator.completed .dot { background: #4CAF50; }
.status-indicator.error .dot { background: #F44336; }

@keyframes pulse { 50% { opacity: 0.5; } }

/* Content */
.content-area {
  flex: 1;
  display: flex;
  position: relative;
  overflow: hidden;
}

.panel-wrapper {
  height: 100%;
  overflow: hidden;
  transition: width 0.4s cubic-bezier(0.25, 0.8, 0.25, 1), opacity 0.3s ease, transform 0.3s ease;
  will-change: width, opacity, transform;
}

.panel-wrapper.left {
  border-right: 1px solid #EAEAEA;
}
</style>
