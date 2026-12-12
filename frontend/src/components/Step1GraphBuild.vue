<template>
  <div class="workbench-panel">
    <div class="scroll-container">
      <!-- Step 01: Ontology -->
      <div class="step-card" :class="{ 'active': currentPhase === 0, 'completed': currentPhase > 0 }">
        <div class="card-header">
          <div class="step-info">
            <span class="step-num">01</span>
            <span class="step-title">Ontology Generation</span>
          </div>
          <div class="step-status">
            <span v-if="currentPhase > 0" class="badge success">Completed</span>
            <span v-else-if="currentPhase === 0" class="badge processing">Generating</span>
            <span v-else class="badge pending">Waiting</span>
          </div>
        </div>
        
        <div class="card-content">
          <p class="api-note">POST /api/graph/ontology/generate</p>
          <p class="description">
            LLM analyzes document content and simulation requirements, extracts reality seeds, and automatically generates appropriate ontology structures
          </p>

          <!-- Loading / Progress -->
          <div v-if="currentPhase === 0 && ontologyProgress" class="progress-section">
            <div class="spinner-sm"></div>
            <span>{{ ontologyProgress.message || 'Analyzing documents...' }}</span>
          </div>

          <!-- Detail Overlay -->
          <div v-if="selectedOntologyItem" class="ontology-detail-overlay">
            <div class="detail-header">
               <div class="detail-title-group">
                  <span class="detail-type-badge">{{ selectedOntologyItem.itemType === 'entity' ? 'ENTITY' : 'RELATION' }}</span>
                  <span class="detail-name">{{ selectedOntologyItem.name }}</span>
               </div>
               <button class="close-btn" @click="selectedOntologyItem = null">×</button>
            </div>
            <div class="detail-body">
               <div class="detail-desc">{{ selectedOntologyItem.description }}</div>
               
               <!-- Attributes -->
               <div class="detail-section" v-if="selectedOntologyItem.attributes?.length">
                  <span class="section-label">ATTRIBUTES</span>
                  <div class="attr-list">
                     <div v-for="attr in selectedOntologyItem.attributes" :key="attr.name" class="attr-item">
                        <span class="attr-name">{{ attr.name }}</span>
                        <span class="attr-type">({{ attr.type }})</span>
                        <span class="attr-desc">{{ attr.description }}</span>
                     </div>
                  </div>
               </div>

               <!-- Examples (Entity) -->
               <div class="detail-section" v-if="selectedOntologyItem.examples?.length">
                  <span class="section-label">EXAMPLES</span>
                  <div class="example-list">
                     <span v-for="ex in selectedOntologyItem.examples" :key="ex" class="example-tag">{{ ex }}</span>
                  </div>
               </div>

               <!-- Source/Target (Relation) -->
               <div class="detail-section" v-if="selectedOntologyItem.source_targets?.length">
                  <span class="section-label">CONNECTIONS</span>
                  <div class="conn-list">
                     <div v-for="(conn, idx) in selectedOntologyItem.source_targets" :key="idx" class="conn-item">
                        <span class="conn-node">{{ conn.source }}</span>
                        <span class="conn-arrow">→</span>
                        <span class="conn-node">{{ conn.target }}</span>
                     </div>
                  </div>
               </div>
            </div>
          </div>

          <!-- Generated Entity Tags -->
          <div v-if="projectData?.ontology?.entity_types" class="tags-container" :class="{ 'dimmed': selectedOntologyItem }">
            <span class="tag-label">GENERATED ENTITY TYPES</span>
            <div class="tags-list">
              <span 
                v-for="entity in projectData.ontology.entity_types" 
                :key="entity.name" 
                class="entity-tag clickable"
                @click="selectOntologyItem(entity, 'entity')"
              >
                {{ entity.name }}
              </span>
            </div>
          </div>

          <!-- Generated Relation Tags -->
          <div v-if="projectData?.ontology?.edge_types" class="tags-container" :class="{ 'dimmed': selectedOntologyItem }">
            <span class="tag-label">GENERATED RELATION TYPES</span>
            <div class="tags-list">
              <span 
                v-for="rel in projectData.ontology.edge_types" 
                :key="rel.name" 
                class="entity-tag clickable"
                @click="selectOntologyItem(rel, 'relation')"
              >
                {{ rel.name }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <!-- Step 02: Graph Build -->
      <div class="step-card" :class="{ 'active': currentPhase === 1, 'completed': currentPhase > 1 }">
        <div class="card-header">
          <div class="step-info">
            <span class="step-num">02</span>
            <span class="step-title">GraphRAG Build</span>
          </div>
          <div class="step-status">
            <span v-if="currentPhase > 1" class="badge success">Completed</span>
            <span v-else-if="currentPhase === 1" class="badge processing">{{ buildProgress?.progress || 0 }}%</span>
            <span v-else class="badge pending">Waiting</span>
          </div>
        </div>

        <div class="card-content">
          <p class="api-note">POST /api/graph/build</p>
          <p class="description">
            Based on the generated ontology, automatically chunk documents, extract entities and relationships, persist them to the graph store, and form temporal memory and community summaries
          </p>

          <div class="graph-build-controls">
            <div class="controls-header">
              <span>Build controls</span>
              <span>{{ graphSettings.build_preset }}</span>
            </div>
            <div class="controls-grid">
              <label>
                <span>Preset</span>
                <select v-model="graphSettings.build_preset" :disabled="currentPhase >= 1">
                  <option value="fast_scan">Fast scan</option>
                  <option value="balanced">Balanced</option>
                  <option value="deep_evidence">Deep evidence</option>
                </select>
              </label>
              <label>
                <span>Chunk</span>
                <input v-model.number="graphSettings.chunk_size" :disabled="currentPhase >= 1" type="number" min="500" />
              </label>
              <label>
                <span>Overlap</span>
                <input v-model.number="graphSettings.chunk_overlap" :disabled="currentPhase >= 1" type="number" min="0" />
              </label>
              <label>
                <span>Batch</span>
                <input v-model.number="graphSettings.batch_size" :disabled="currentPhase >= 1" type="number" min="1" />
              </label>
              <label>
                <span>LLM x</span>
                <input v-model.number="graphSettings.llm_concurrency" :disabled="currentPhase >= 1" type="number" min="1" placeholder="auto" />
              </label>
              <label>
                <span>Incremental</span>
                <select v-model="graphSettings.incremental" :disabled="currentPhase >= 1">
                  <option :value="true">On</option>
                  <option :value="false">Off</option>
                </select>
              </label>
            </div>
          </div>

          <div v-if="currentPhase === 1 && buildProgress" class="graph-progress">
            <div class="graph-progress-row">
              <span class="graph-progress-message">{{ buildProgress.message || 'Processing graph...' }}</span>
              <span class="graph-progress-percent">{{ buildProgress.progress || 0 }}%</span>
            </div>
            <div class="graph-progress-bar">
              <div class="graph-progress-fill" :style="{ width: `${buildProgress.progress || 0}%` }"></div>
            </div>
            <div v-if="hasChunkProgress" class="graph-progress-metrics">
              <span>Chunk {{ progressDetail.current_chunk }}/{{ progressDetail.total_chunks }}</span>
              <span>Avg {{ progressDetail.avg_seconds_per_chunk }}s</span>
              <span>ETA {{ formatDuration(progressDetail.eta_seconds) }}</span>
              <span v-if="progressDetail.llm_concurrency">LLM x{{ progressDetail.llm_concurrency }}</span>
            </div>
            <div v-if="hasProfile" class="graph-progress-profile">
              <span>LLM {{ formatDuration(profileDetail.llm_extraction_seconds) }}</span>
              <span>Embed {{ formatDuration(profileDetail.embedding_seconds) }}</span>
              <span>Graph store {{ formatDuration(profileDetail.neo4j_write_seconds) }}</span>
              <span v-if="profileDetail.cache_hits !== undefined">Cache {{ profileDetail.cache_hits }}/{{ profileDetail.cache_hits + (profileDetail.cache_misses || 0) }}</span>
            </div>
            <div v-if="hasTiming" class="graph-progress-profile">
              <span>Total {{ formatDuration(timingDetail.total_seconds) }}</span>
              <span v-if="activeTimingPhase">Now {{ activeTimingPhase }}</span>
            </div>
          </div>
          
          <!-- Stats Cards -->
          <div class="stats-grid">
            <div class="stat-card">
              <span class="stat-value">{{ graphStats.nodes }}</span>
              <span class="stat-label">Entity Nodes</span>
            </div>
            <div class="stat-card">
              <span class="stat-value">{{ graphStats.edges }}</span>
              <span class="stat-label">Relation Edges</span>
            </div>
            <div class="stat-card">
              <span class="stat-value">{{ graphStats.types }}</span>
              <span class="stat-label">SCHEMA Types</span>
            </div>
          </div>
        </div>
      </div>

      <!-- Step 03: Complete -->
      <div class="step-card" :class="{ 'active': currentPhase === 2, 'completed': currentPhase >= 2 }">
        <div class="card-header">
          <div class="step-info">
            <span class="step-num">03</span>
            <span class="step-title">Build Complete</span>
          </div>
          <div class="step-status">
            <span v-if="currentPhase >= 2" class="badge accent">Ready</span>
          </div>
        </div>

        <div class="card-content">
          <p class="api-note">POST /api/simulation/create</p>
          <p class="description">Graph build is complete. Launch instant zero-LLM Decision Arenas, jump straight to a source-grounded Evidence Report, or enter full social simulation setup.</p>
          <div class="launcher-lanes" aria-label="Post-build launch lanes">
            <div v-if="!staticDemoMode" class="launcher-lane featured">
              <div class="lane-header">
                <span class="lane-title">Decision Arenas</span>
                <span class="lane-badge instant">Instant · 0 LLM calls</span>
              </div>
              <p class="lane-desc">Run Red-Team War Room, Pricing Lab, or Negotiation Arena directly from this graph.</p>
              <button
                type="button"
                class="action-btn lane-btn accent"
                :disabled="currentPhase < 2 || isLaunching"
                @click="handleOpenArenas"
              >
                <span v-if="launchingLane === 'arenas'" class="spinner-sm"></span>
                {{ launchingLane === 'arenas' ? 'Opening Arenas...' : 'Open Decision Arenas ➝' }}
              </button>
            </div>

            <div class="launcher-lane">
              <div class="lane-header">
                <span class="lane-title">Direct Evidence Report</span>
                <span class="lane-badge fast-track">Fast-Track · Skip Social Feed</span>
              </div>
              <p class="lane-desc">Generate a fast source-grounded evidence report directly from the graph without social rounds.</p>
              <button
                type="button"
                class="action-btn lane-btn"
                :disabled="currentPhase < 2 || isLaunching"
                @click="handleDirectEvidenceReport"
              >
                <span v-if="launchingLane === 'report'" class="spinner-sm"></span>
                {{ launchingLane === 'report' ? 'Starting Report...' : 'Generate Evidence Report ➝' }}
              </button>
            </div>

            <div class="launcher-lane">
              <div class="lane-header">
                <span class="lane-title">Full Social Simulation</span>
                <span class="lane-badge optional">Optional</span>
              </div>
              <p class="lane-desc">Configure agent personas, scenario packs, and social feed rounds in Environment Setup.</p>
              <button
                type="button"
                class="action-btn lane-btn secondary"
                :disabled="currentPhase < 2 || isLaunching"
                @click="handleEnterEnvSetup"
              >
                <span v-if="launchingLane === 'env'" class="spinner-sm"></span>
                {{ launchingLane === 'env' ? 'Creating...' : 'Enter Environment Setup ➝' }}
              </button>
            </div>
          </div>
          <p v-if="launchError" class="launch-error" role="alert">{{ launchError }}</p>
        </div>
      </div>
    </div>

    <!-- Bottom Info / Logs -->
    <div class="system-logs">
      <div class="log-header">
        <span class="log-title">SYSTEM DASHBOARD</span>
        <span class="log-id">{{ projectData?.project_id || 'NO_PROJECT' }}</span>
      </div>
      <div class="log-content" ref="logContent" tabindex="0" role="region" aria-label="System log">
        <div class="log-line" v-for="(log, idx) in systemLogs" :key="idx">
          <span class="log-time">{{ log.time }}</span>
          <span class="log-msg">{{ log.msg }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { createSimulation } from '../api/simulation'
import { generateReport } from '../api/report'
import { isDemoMode } from '../demo/demoConfig'

const router = useRouter()
const staticDemoMode = isDemoMode(import.meta.env)

const props = defineProps({
  currentPhase: { type: Number, default: 0 },
  projectData: Object,
  ontologyProgress: Object,
  buildProgress: Object,
  graphData: Object,
  systemLogs: { type: Array, default: () => [] }
})

const emit = defineEmits(['next-step', 'update-build-settings'])

const selectedOntologyItem = ref(null)
const logContent = ref(null)
const launchingLane = ref('')
const launchError = ref('')
const createdShellKey = ref('')
const createdSimulationId = ref('')
const isLaunching = computed(() => Boolean(launchingLane.value))
const GRAPH_BUILD_PRESETS = {
  fast_scan: { chunk_size: 3600, chunk_overlap: 100, batch_size: 8 },
  balanced: { chunk_size: 2500, chunk_overlap: 150, batch_size: 6 },
  deep_evidence: { chunk_size: 1400, chunk_overlap: 200, batch_size: 4 }
}

const graphSettings = ref({
  build_preset: 'fast_scan',
  chunk_size: 3600,
  chunk_overlap: 100,
  batch_size: 8,
  llm_concurrency: null,
  incremental: true
})

let syncingFromProject = false

watch(() => props.projectData?.graph_build_settings, (settings) => {
  if (!settings) return
  syncingFromProject = true
  graphSettings.value = {
    ...graphSettings.value,
    ...settings,
    build_preset: settings.build_preset || graphSettings.value.build_preset
  }
  syncingFromProject = false
}, { immediate: true, flush: 'sync' })

watch(() => graphSettings.value.build_preset, (preset) => {
  if (syncingFromProject) return
  const defaults = GRAPH_BUILD_PRESETS[preset]
  if (!defaults) return
  graphSettings.value.chunk_size = defaults.chunk_size
  graphSettings.value.chunk_overlap = defaults.chunk_overlap
  graphSettings.value.batch_size = defaults.batch_size
}, { flush: 'sync' })

watch(graphSettings, (settings) => {
  emit('update-build-settings', { ...settings })
}, { deep: true, immediate: true })

const ensureSimulationShell = async () => {
  if (!props.projectData?.project_id || !props.projectData?.graph_id) {
    throw new Error('Missing project or graph information')
  }
  const key = `${props.projectData.project_id}:${props.projectData.graph_id}`
  if (createdSimulationId.value && createdShellKey.value === key) {
    return createdSimulationId.value
  }
  const res = await createSimulation({
    project_id: props.projectData.project_id,
    graph_id: props.projectData.graph_id,
    enable_twitter: true,
    enable_reddit: true
  })
  if (res?.success && res.data?.simulation_id) {
    createdShellKey.value = key
    createdSimulationId.value = res.data.simulation_id
    return res.data.simulation_id
  }
  throw new Error(res?.error || 'Failed to create simulation')
}

const handleOpenArenas = async () => {
  if (staticDemoMode || isLaunching.value) return
  launchingLane.value = 'arenas'
  launchError.value = ''
  try {
    const simulationId = await ensureSimulationShell()
    await router.push({
      name: 'SimulationArena',
      params: { simulationId }
    })
  } catch (err) {
    console.error('Failed to open Decision Arenas:', err)
    launchError.value = err?.response?.data?.error || err?.message || 'Failed to open Decision Arenas'
  } finally {
    launchingLane.value = ''
  }
}

const handleDirectEvidenceReport = async () => {
  if (isLaunching.value) return
  launchingLane.value = 'report'
  launchError.value = ''
  try {
    const simulationId = await ensureSimulationShell()
    const reportRes = await generateReport({
      simulation_id: simulationId,
      evidence_only: true,
      report_depth: 'fast'
    })
    if (reportRes?.success && reportRes.data?.report_id) {
      await router.push({
        name: 'Report',
        params: { reportId: reportRes.data.report_id }
      })
    } else {
      throw new Error(reportRes?.error || 'Failed to start evidence report')
    }
  } catch (err) {
    console.error('Direct evidence report exception:', err)
    launchError.value = err?.response?.data?.error || err?.message || 'Failed to start evidence report'
  } finally {
    launchingLane.value = ''
  }
}

// Enter environment setup - create simulation and navigate
const handleEnterEnvSetup = async () => {
  if (isLaunching.value) return
  launchingLane.value = 'env'
  launchError.value = ''
  try {
    const simulationId = await ensureSimulationShell()
    await router.push({
      name: 'Simulation',
      params: { simulationId }
    })
  } catch (err) {
    console.error('Simulation creation exception:', err)
    launchError.value = err?.response?.data?.error || err?.message || 'Failed to create simulation'
  } finally {
    launchingLane.value = ''
  }
}

const selectOntologyItem = (item, type) => {
  selectedOntologyItem.value = { ...item, itemType: type }
}

const graphStats = computed(() => {
  const nodes = props.graphData?.node_count || props.graphData?.nodes?.length || 0
  const edges = props.graphData?.edge_count || props.graphData?.edges?.length || 0
  const types = props.projectData?.ontology?.entity_types?.length || 0
  return { nodes, edges, types }
})

const progressDetail = computed(() => props.buildProgress?.detail || props.buildProgress?.progress_detail || {})
const profileDetail = computed(() => progressDetail.value.profile || props.buildProgress?.result?.profile || {})
const timingDetail = computed(() => (
  progressDetail.value.timing
  || profileDetail.value.timing
  || props.buildProgress?.result?.timing
  || {}
))

const hasChunkProgress = computed(() => {
  return progressDetail.value.current_chunk !== undefined && progressDetail.value.total_chunks
})

const hasProfile = computed(() => {
  return profileDetail.value.llm_extraction_seconds !== undefined
    || profileDetail.value.embedding_seconds !== undefined
    || profileDetail.value.neo4j_write_seconds !== undefined
})

const hasTiming = computed(() => timingDetail.value.total_seconds !== undefined)

const activeTimingPhase = computed(() => {
  const active = timingDetail.value.active_phases?.[0]
  return active?.label || active?.name || ''
})

const formatDuration = (seconds) => {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return '--'
  const totalSeconds = Math.max(0, Math.round(Number(seconds)))
  const minutes = Math.floor(totalSeconds / 60)
  const remainingSeconds = totalSeconds % 60
  const hours = Math.floor(minutes / 60)
  const remainingMinutes = minutes % 60
  if (hours > 0) return `${hours}h ${remainingMinutes}m`
  if (minutes > 0) return `${minutes}m ${remainingSeconds}s`
  return `${remainingSeconds}s`
}

const formatDate = (dateStr) => {
  if (!dateStr) return '--:--:--'
  const d = new Date(dateStr)
  return d.toLocaleTimeString('en-US', { hour12: false }) + '.' + d.getMilliseconds()
}

// Auto-scroll logs section
watch(() => props.systemLogs.length, () => {
  nextTick(() => {
    if (logContent.value) {
      logContent.value.scrollTop = logContent.value.scrollHeight
    }
  })
})
</script>

<style scoped>
.workbench-panel {
  height: 100%;
  background-color: #FAFAFA;
  display: flex;
  flex-direction: column;
  position: relative;
  overflow: hidden;
}

.scroll-container {
  flex: 1;
  overflow-y: auto;
  padding: 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.step-card {
  background: #FFF;
  border-radius: 8px;
  padding: 20px;
  box-shadow: 0 2px 8px rgba(0,0,0,0.04);
  border: 1px solid #EAEAEA;
  transition: all 0.3s ease;
  position: relative; /* For absolute overlay */
}

.step-card.active {
  border-color: #FF5722;
  box-shadow: 0 4px 12px rgba(255, 87, 34, 0.08);
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.step-info {
  display: flex;
  align-items: center;
  gap: 12px;
}

.step-num {
  font-family: 'JetBrains Mono', monospace;
  font-size: 20px;
  font-weight: 700;
  color: #E0E0E0;
}

.step-card.active .step-num,
.step-card.completed .step-num {
  color: #000;
}

.step-title {
  font-weight: 600;
  font-size: 14px;
  letter-spacing: 0.5px;
}

.badge {
  font-size: 10px;
  padding: 4px 8px;
  border-radius: 4px;
  font-weight: 600;
  text-transform: uppercase;
}

.badge.success { background: #E8F5E9; color: #2E7D32; }
.badge.processing { background: #FF5722; color: #FFF; }
.badge.accent { background: #FF5722; color: #FFF; }
.badge.pending { background: #F5F5F5; color: #999; }

.api-note {
  font-family: 'JetBrains Mono', monospace;
  font-size: 10px;
  color: #999;
  margin-bottom: 8px;
}

.description {
  font-size: 12px;
  color: #666;
  line-height: 1.5;
  margin-bottom: 16px;
}

/* Step 01 Tags */
.tags-container {
  margin-top: 12px;
  transition: opacity 0.3s;
}

.tags-container.dimmed {
    opacity: 0.3;
    pointer-events: none;
}

.tag-label {
  display: block;
  font-size: 10px;
  color: #AAA;
  margin-bottom: 8px;
  font-weight: 600;
}

.tags-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.entity-tag {
  background: #F5F5F5;
  border: 1px solid #EEE;
  padding: 4px 10px;
  border-radius: 4px;
  font-size: 11px;
  color: #333;
  font-family: 'JetBrains Mono', monospace;
  transition: all 0.2s;
}

.entity-tag.clickable {
    cursor: pointer;
}

.entity-tag.clickable:hover {
    background: #E0E0E0;
    border-color: #CCC;
}

/* Ontology Detail Overlay */
.ontology-detail-overlay {
    position: absolute;
    top: 60px; /* Below header roughly */
    left: 20px;
    right: 20px;
    bottom: 20px;
    background: rgba(255, 255, 255, 0.98);
    backdrop-filter: blur(4px);
    z-index: 10;
    border: 1px solid #EAEAEA;
    box-shadow: 0 4px 20px rgba(0,0,0,0.05);
    border-radius: 6px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    animation: fadeIn 0.2s ease-out;
}

@keyframes fadeIn { from { opacity: 0; transform: translateY(5px); } to { opacity: 1; transform: translateY(0); } }

.detail-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 12px 16px;
    border-bottom: 1px solid #EAEAEA;
    background: #FAFAFA;
}

.detail-title-group {
    display: flex;
    align-items: center;
    gap: 8px;
}

.detail-type-badge {
    font-size: 9px;
    font-weight: 700;
    color: #FFF;
    background: #000;
    padding: 2px 6px;
    border-radius: 2px;
    text-transform: uppercase;
}

.detail-name {
    font-size: 14px;
    font-weight: 700;
    font-family: 'JetBrains Mono', monospace;
}

.close-btn {
    background: none;
    border: none;
    font-size: 18px;
    color: #999;
    cursor: pointer;
    line-height: 1;
}

.close-btn:hover {
    color: #333;
}

.detail-body {
    flex: 1;
    overflow-y: auto;
    padding: 16px;
}

.detail-desc {
    font-size: 12px;
    color: #444;
    line-height: 1.5;
    margin-bottom: 16px;
    padding-bottom: 12px;
    border-bottom: 1px dashed #EAEAEA;
}

.detail-section {
    margin-bottom: 16px;
}

.section-label {
    display: block;
    font-size: 10px;
    font-weight: 600;
    color: #AAA;
    margin-bottom: 8px;
}

.attr-list, .conn-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
}

.attr-item {
    font-size: 11px;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: baseline;
    padding: 4px;
    background: #F9F9F9;
    border-radius: 4px;
}

.attr-name {
    font-family: 'JetBrains Mono', monospace;
    font-weight: 600;
    color: #000;
}

.attr-type {
    color: #999;
    font-size: 10px;
}

.attr-desc {
    color: #555;
    flex: 1;
    min-width: 150px;
}

.example-list {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}

.example-tag {
    font-size: 11px;
    background: #FFF;
    border: 1px solid #E0E0E0;
    padding: 3px 8px;
    border-radius: 12px;
    color: #555;
}

.conn-item {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 11px;
    padding: 6px;
    background: #F5F5F5;
    border-radius: 4px;
    font-family: 'JetBrains Mono', monospace;
}

.conn-node {
    font-weight: 600;
    color: #333;
}

.conn-arrow {
    color: #BBB;
}

/* Step 02 Stats */
.graph-build-controls {
  margin-bottom: 14px;
  padding: 12px;
  border: 1px solid #E5E7EB;
  border-radius: 6px;
  background: #FBFBFB;
}

.controls-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  color: #111827;
}

.controls-header span:last-child {
  color: #047857;
  background: #ECFDF5;
  border: 1px solid #A7F3D0;
  border-radius: 4px;
  padding: 2px 7px;
}

.controls-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.controls-grid label {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.controls-grid label span {
  font-size: 10px;
  font-weight: 700;
  color: #6B7280;
  text-transform: uppercase;
}

.controls-grid input,
.controls-grid select {
  width: 100%;
  min-width: 0;
  border: 1px solid #D1D5DB;
  border-radius: 5px;
  background: #FFFFFF;
  color: #111827;
  font-size: 12px;
  padding: 8px;
}

.graph-progress {
  margin-bottom: 14px;
  padding: 12px;
  background: #FFF7F3;
  border: 1px solid #FFE0D2;
  border-radius: 6px;
}

.graph-progress-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
}

.graph-progress-message {
  color: #333;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.graph-progress-percent {
  color: #FF5722;
  font-family: 'JetBrains Mono', monospace;
  font-weight: 700;
  flex-shrink: 0;
}

.graph-progress-bar {
  height: 6px;
  background: #FFE7DE;
  border-radius: 999px;
  overflow: hidden;
  margin-top: 10px;
}

.graph-progress-fill {
  height: 100%;
  background: #FF5722;
  border-radius: inherit;
  transition: width 0.3s ease;
}

.graph-progress-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin-top: 10px;
  color: #666;
  font-size: 11px;
  font-family: 'JetBrains Mono', monospace;
}

.graph-progress-profile {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin-top: 8px;
  color: #777;
  font-size: 10px;
  font-family: 'JetBrains Mono', monospace;
}

.stats-grid {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 12px;
  background: #F9F9F9;
  padding: 16px;
  border-radius: 6px;
}

.stat-card {
  text-align: center;
}

.stat-value {
  display: block;
  font-size: 20px;
  font-weight: 700;
  color: #000;
  font-family: 'JetBrains Mono', monospace;
}

.stat-label {
  font-size: 9px;
  color: #999;
  text-transform: uppercase;
  margin-top: 4px;
  display: block;
}

/* Step 03 3-Lane Launcher */
.launcher-lanes {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.launcher-lane {
  border: 1px solid #E5E7EB;
  border-radius: 6px;
  padding: 14px;
  background: #FBFBFB;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.launcher-lane.featured {
  background: #FFF8F5;
  border-color: #FFD5C5;
}

.lane-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.lane-title {
  font-size: 13px;
  font-weight: 700;
  color: #111827;
}

.lane-badge {
  font-family: 'JetBrains Mono', monospace;
  font-size: 10px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 4px;
  text-transform: uppercase;
}

.lane-badge.instant {
  background: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.lane-badge.fast-track {
  background: #FFF3ED;
  color: #C2410C;
  border: 1px solid #FDBA74;
}

.lane-badge.optional {
  background: #F3F4F6;
  color: #4B5563;
  border: 1px solid #E5E7EB;
}

.lane-desc {
  margin: 0;
  font-size: 12px;
  color: #555;
  line-height: 1.45;
}

.action-btn {
  width: 100%;
  background: #000;
  color: #FFF;
  border: none;
  padding: 12px 14px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  transition: opacity 0.2s, background-color 0.2s;
}

.action-btn.accent {
  background: #FF5722;
  color: #FFF;
}

.action-btn.accent .spinner-sm {
  border-color: rgba(255, 255, 255, 0.35);
  border-top-color: #FFFFFF;
}

.action-btn.secondary {
  background: #FFFFFF;
  color: #111827;
  border: 1px solid #D1D5DB;
}

.action-btn.secondary:hover:not(:disabled) {
  background: #F3F4F6;
  opacity: 1;
}

.action-btn:hover:not(:disabled) {
  opacity: 0.85;
}

.action-btn:disabled {
  background: #CCC;
  color: #FFF;
  border-color: transparent;
  cursor: not-allowed;
}

.launch-error {
  margin: 12px 0 0;
  padding: 8px 10px;
  border-radius: 4px;
  border: 1px solid #FECACA;
  background: #FEF2F2;
  color: #991B1B;
  font-size: 12px;
}

.progress-section {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: #FF5722;
  margin-bottom: 12px;
}

.spinner-sm {
  width: 14px;
  height: 14px;
  border: 2px solid #FFCCBC;
  border-top-color: #FF5722;
  border-radius: 50%;
  animation: spin 1s linear infinite;
}

@keyframes spin { to { transform: rotate(360deg); } }

/* System Logs */
.system-logs {
  background: #000;
  color: #DDD;
  padding: 16px;
  font-family: 'JetBrains Mono', monospace;
  border-top: 1px solid #222;
  flex-shrink: 0;
}

.log-header {
  display: flex;
  justify-content: space-between;
  border-bottom: 1px solid #333;
  padding-bottom: 8px;
  margin-bottom: 8px;
  font-size: 10px;
  color: #888;
}

.log-content {
  display: flex;
  flex-direction: column;
  gap: 4px;
  height: 80px; /* Approx 4 lines visible */
  overflow-y: auto;
  padding-right: 4px;
}

.log-content::-webkit-scrollbar {
  width: 4px;
}

.log-content::-webkit-scrollbar-thumb {
  background: #333;
  border-radius: 2px;
}

.log-line {
  font-size: 11px;
  display: flex;
  gap: 12px;
  line-height: 1.5;
}

.log-time {
  color: #666;
  min-width: 75px;
}

.log-msg {
  color: #CCC;
  word-break: break-all;
}
</style>
