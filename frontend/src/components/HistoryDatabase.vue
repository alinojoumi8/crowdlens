<template>
  <div 
    class="history-database"
    :class="{ 'no-projects': projects.length === 0 && !loading }"
    ref="historyContainer"
  >
    <!-- Background decoration: technical grid lines (only shown when there are projects) -->
    <div v-if="projects.length > 0 || loading" class="tech-grid-bg">
      <div class="grid-pattern"></div>
      <div class="gradient-overlay"></div>
    </div>

    <!-- Title section -->
    <div class="section-header">
      <div class="section-line"></div>
      <span class="section-title">Simulation Records</span>
      <div class="section-line"></div>
    </div>

    <!-- Card container (only shown when there are projects) -->
    <div v-if="projects.length > 0" class="cards-container" :class="{ expanded: isExpanded }" :style="containerStyle">
      <div 
        v-for="(project, index) in projects" 
        :key="project.simulation_id"
        class="project-card"
        role="button"
        tabindex="0"
        :aria-label="`Open simulation ${getSimulationTitle(project.simulation_requirement)}`"
        :class="{ expanded: isExpanded, hovering: hoveringCard === index }"
        :style="getCardStyle(index)"
        @mouseenter="hoveringCard = index"
        @mouseleave="hoveringCard = null"
        @click="navigateToProject(project)"
        @keydown.enter.prevent="navigateToProject(project)"
        @keydown.space.prevent="navigateToProject(project)"
      >
        <!-- Card header: simulation_id and feature availability status -->
        <div class="card-header">
          <div class="card-id-group">
            <span class="card-id">{{ formatSimulationId(project.simulation_id) }}</span>
            <span
              v-if="project.branch_metadata?.is_counterfactual"
              class="card-fork-badge"
              :title="project.branch_metadata?.branch_label || 'Counterfactual fork'"
            >FORK</span>
          </div>
          <div class="card-status-icons">
            <span
              class="status-icon"
              :class="{ available: project.project_id, unavailable: !project.project_id }"
              title="Graph Construction"
            >◇</span>
            <span
              class="status-icon available"
              title="Environment Setup"
            >◈</span>
            <span
              class="status-icon"
              :class="{ available: project.report_id, unavailable: !project.report_id }"
              title="Analysis Report"
            >◆</span>
          </div>
        </div>

        <!-- File list area -->
        <div class="card-files-wrapper">
          <!-- Corner decoration - viewfinder style -->
          <div class="corner-mark top-left-only"></div>

          <!-- File list -->
          <div class="files-list" v-if="project.files && project.files.length > 0">
            <div 
              v-for="(file, fileIndex) in project.files.slice(0, 3)" 
              :key="fileIndex"
              class="file-item"
            >
              <span class="file-tag" :class="getFileType(file.filename)">{{ getFileTypeLabel(file.filename) }}</span>
              <span class="file-name">{{ truncateFilename(file.filename, 20) }}</span>
            </div>
            <!-- If there are more files, show indicator -->
            <div v-if="project.files.length > 3" class="files-more">
              +{{ project.files.length - 3 }} files
            </div>
          </div>
          <!-- Placeholder when no files -->
          <div class="files-empty" v-else>
            <span class="empty-file-icon">◇</span>
            <span class="empty-file-text">No Files</span>
          </div>
        </div>

        <!-- Card title (first 20 characters of simulation requirement used as title) -->
        <h3 class="card-title">{{ getSimulationTitle(project.simulation_requirement) }}</h3>

        <!-- Card description (full simulation requirement display) -->
        <p class="card-desc">{{ truncateText(project.simulation_requirement, 55) }}</p>

        <!-- Card footer -->
        <div class="card-footer">
          <div class="card-datetime">
            <span class="card-date">{{ formatDate(project.created_at) }}</span>
            <span class="card-time">{{ formatTime(project.created_at) }}</span>
          </div>
          <span class="card-progress" :class="getProgressClass(project)">
            <span class="status-dot">●</span> {{ formatRounds(project) }}
          </span>
        </div>

        <!-- Bottom decoration line (expands on hover) -->
        <div class="card-bottom-line"></div>
      </div>
    </div>

    <!-- Loading state -->
    <div v-if="loading" class="loading-state">
      <span class="loading-spinner"></span>
      <span class="loading-text">Loading...</span>
    </div>
    <div v-else-if="historyError" class="history-message" role="alert">
      <p>Unable to load simulation records.</p>
      <button @click="loadHistory">Retry history</button>
    </div>
    <p v-else-if="projects.length === 0" class="history-message" role="status">No simulation records yet. Upload a document to start a scenario.</p>

    <!-- Portable .crowdlens bundle import bar -->
    <div v-if="!staticDemoMode" class="bundle-toolbar">
      <input
        ref="bundleFileInput"
        type="file"
        accept=".crowdlens,.zip"
        class="bundle-file-input"
        aria-label="Choose a portable .crowdlens bundle file"
        @change="handleBundleSelected"
      />
      <button
        type="button"
        class="bundle-import-btn"
        :disabled="importingBundle"
        @click="triggerBundleImport"
      >
        {{ importingBundle ? 'Importing bundle...' : 'Import .crowdlens bundle' }}
      </button>
      <p v-if="bundleStatus" class="bundle-feedback bundle-feedback-ok" role="status">
        {{ bundleStatus.message }}
        <button
          v-if="bundleStatus.projectId"
          type="button"
          class="bundle-open-link"
          @click="openImportedBundle"
        >
          Open imported project
        </button>
      </p>
      <p v-if="bundleError" class="bundle-feedback bundle-feedback-err" role="alert">
        {{ bundleError }}
      </p>
    </div>

    <!-- Simulation playback details modal -->
    <Teleport to="body">
      <Transition name="modal">
        <div v-if="selectedProject" class="modal-overlay" @click.self="closeModal">
          <div class="modal-content" ref="dialog" role="dialog" aria-modal="true" aria-label="Simulation details" @keydown="handleDialogKey">
            <!-- Modal header -->
            <div class="modal-header">
              <div class="modal-title-section">
                <span class="modal-id">{{ formatSimulationId(selectedProject.simulation_id) }}</span>
                <span class="modal-progress" :class="getProgressClass(selectedProject)">
                  <span class="status-dot">●</span> {{ formatRounds(selectedProject) }}
                </span>
                <span class="modal-create-time">{{ formatDate(selectedProject.created_at) }} {{ formatTime(selectedProject.created_at) }}</span>
              </div>
              <button class="modal-close" aria-label="Close simulation details" @click="closeModal">×</button>
            </div>

            <!-- Modal content -->
            <div class="modal-body">
              <!-- Simulation requirement -->
              <div class="modal-section">
                <div class="modal-label">Simulation Requirement</div>
                <div class="modal-requirement">{{ selectedProject.simulation_requirement || 'None' }}</div>
              </div>

              <!-- File list -->
              <div class="modal-section">
                <div class="modal-label">Associated Files</div>
                <div class="modal-files" v-if="selectedProject.files && selectedProject.files.length > 0">
                  <div v-for="(file, index) in selectedProject.files" :key="index" class="modal-file-item">
                    <span class="file-tag" :class="getFileType(file.filename)">{{ getFileTypeLabel(file.filename) }}</span>
                    <span class="modal-file-name">{{ file.filename }}</span>
                  </div>
                </div>
                <div class="modal-empty" v-else>No Associated Files</div>
              </div>
            </div>

            <!-- Simulation playback divider -->
            <div class="modal-divider">
              <span class="divider-line"></span>
              <span class="divider-text">Simulation Playback</span>
              <span class="divider-line"></span>
            </div>

            <!-- Navigation buttons -->
            <div class="phase-status-grid">
              <div class="phase-status" :class="phaseStatusClass('graph')">Graph: {{ phaseStatusLabel('graph') }}</div>
              <div class="phase-status" :class="phaseStatusClass('setup')">Setup: {{ phaseStatusLabel('setup') }}</div>
              <div class="phase-status" :class="phaseStatusClass('simulation')">Simulation: {{ phaseStatusLabel('simulation') }}</div>
              <div class="phase-status" :class="phaseStatusClass('report')">Report: {{ phaseStatusLabel('report') }}</div>
            </div>
            <div class="modal-actions">
              <button
                class="modal-btn btn-project"
                @click="goToProject"
                :disabled="!selectedProject.project_id"
              >
                <span class="btn-step">Step1</span>
                <span class="btn-icon">◇</span>
                <span class="btn-text">Graph Construction</span>
              </button>
              <button
                class="modal-btn btn-simulation"
                @click="goToSimulation"
              >
                <span class="btn-step">Step2</span>
                <span class="btn-icon">◈</span>
                <span class="btn-text">Environment Setup</span>
              </button>
              <button
                class="modal-btn btn-run"
                @click="goToSimulationRun"
                :disabled="!selectedProject.simulation_id"
              >
                <span class="btn-step">Step3</span>
                <span class="btn-icon">◇</span>
                <span class="btn-text">Simulation Run</span>
              </button>
              <button
                class="modal-btn btn-report"
                @click="goToReport"
                :disabled="!selectedProject.report_id"
              >
                <span class="btn-step">Step4</span>
                <span class="btn-icon">◆</span>
                <span class="btn-text">Analysis Report</span>
              </button>
            </div>
            <!-- Counterfactual branching & portable bundle actions -->
            <div v-if="!staticDemoMode && selectedProject.simulation_id" class="modal-bundle-row">
              <button
                type="button"
                class="modal-branch-btn modal-fork-btn"
                @click="toggleModalFork"
              >
                {{ showModalFork ? 'Cancel Fork' : 'Fork & Inject Event' }}
              </button>
              <button
                type="button"
                class="modal-branch-btn"
                @click="goToBranchCompare"
              >
                Compare Branches
              </button>
              <button
                type="button"
                class="modal-branch-btn modal-arena-btn"
                @click="goToArenas"
              >
                Domain Arenas
              </button>
              <button
                v-if="selectedProject.report_id"
                type="button"
                class="modal-branch-btn"
                @click="goToModelCompare"
              >
                Model Diff
              </button>
              <a
                v-if="selectedProject.project_id"
                class="modal-bundle-export"
                :href="getProjectBundleExportUrl(selectedProject.project_id, apiBase)"
              >
                Export .crowdlens bundle (.zip)
              </a>
            </div>
            <!-- Inline Fork & Inject Event form -->
            <div v-if="!staticDemoMode && showModalFork && selectedProject.simulation_id" class="modal-fork-panel">
              <div class="modal-fork-fields">
                <label class="modal-fork-field">
                  <span>Branch label</span>
                  <input
                    v-model="modalForkLabel"
                    type="text"
                    maxlength="120"
                    placeholder="e.g., Exempt morning deliveries"
                  />
                </label>
                <label class="modal-fork-field modal-fork-round">
                  <span>Round</span>
                  <input
                    v-model.number="modalForkRound"
                    type="number"
                    min="0"
                    max="1000"
                  />
                </label>
              </div>
              <label class="modal-fork-field">
                <span>Counterfactual policy change / injected event</span>
                <textarea
                  v-model="modalForkEvent"
                  rows="2"
                  maxlength="2000"
                  placeholder="Describe the assumption change or shock to inject into this branch…"
                ></textarea>
              </label>
              <div class="modal-fork-actions">
                <button
                  type="button"
                  class="modal-fork-submit"
                  :disabled="modalForking || !modalForkLabel.trim() || !modalForkEvent.trim()"
                  @click="submitModalFork"
                >
                  {{ modalForking ? 'Creating fork…' : 'Create Branch' }}
                </button>
                <span v-if="modalForkError" class="modal-fork-err" role="alert">{{ modalForkError }}</span>
              </div>
              <div v-if="modalCreatedFork" class="modal-fork-ok" role="status">
                <span>Created <strong>{{ modalCreatedFork.branch_metadata?.branch_label }}</strong> ({{ modalCreatedFork.simulation_id }}).</span>
                <div class="modal-fork-ok-links">
                  <button type="button" class="bundle-open-link" @click="openCreatedForkRun">Run Fork (Step 3)</button>
                  <button type="button" class="bundle-open-link" @click="openCreatedForkCompare">Compare vs. Baseline</button>
                </div>
              </div>
            </div>
            <!-- Playback unavailable notice -->
            <div class="modal-playback-hint">
              <span class="hint-text">{{ selectedProject.report_id ? 'Open the report to continue analysis, retry failed sections, or enter deep interaction.' : 'No report has been completed yet. Open Step3 to continue simulation or Step4 after a report starts.' }}</span>
            </div>
          </div>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, onActivated, watch, nextTick } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { forkSimulation, getSimulationHistory } from '../api/simulation'
import { getProjectBundleExportUrl, importProjectBundle } from '../api/graph'
import { resolveApiBaseUrl } from '../api/baseUrl'
import { isDemoMode } from '../demo/demoConfig'

const apiBase = resolveApiBaseUrl(import.meta.env)
const staticDemoMode = isDemoMode(import.meta.env)

const router = useRouter()
const route = useRoute()

// State
const projects = ref([])
const loading = ref(true)
const historyError = ref(false)
const isExpanded = ref(false)
const hoveringCard = ref(null)
const historyContainer = ref(null)
const selectedProject = ref(null)  // Currently selected project (for modal)
const dialog = ref(null)
const bundleFileInput = ref(null)
const importingBundle = ref(false)
const bundleStatus = ref(null)
const bundleError = ref('')
const showModalFork = ref(false)
const modalForkLabel = ref('')
const modalForkEvent = ref('')
const modalForkRound = ref(0)
const modalForking = ref(false)
const modalForkError = ref('')
const modalCreatedFork = ref(null)
let dialogTrigger = null
let observer = null
let isAnimating = false  // Animation lock to prevent flickering
let expandDebounceTimer = null  // Debounce timer
let pendingState = null  // Records the target state to be executed

// Responsive card layout configuration (prevents horizontal overflow on mobile viewports)
const CARD_HEIGHT = 280
const CARD_GAP = 24
const viewportWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1280)

const cardsPerRow = computed(() => {
  if (viewportWidth.value <= 640) return 1
  if (viewportWidth.value <= 960) return 2
  if (viewportWidth.value <= 1200) return 3
  return 4
})

const cardWidth = computed(() => {
  if (viewportWidth.value <= 640) return Math.min(320, Math.max(220, viewportWidth.value - 40))
  if (viewportWidth.value <= 1200) return 240
  return 280
})

const handleResize = () => {
  if (typeof window !== 'undefined') {
    viewportWidth.value = window.innerWidth
  }
}

// Dynamically calculate container height style
const containerStyle = computed(() => {
  if (!isExpanded.value) {
    // Collapsed state: fixed height
    return { minHeight: '420px' }
  }

  // Expanded state: dynamically calculate height based on card count
  const total = projects.value.length
  if (total === 0) {
    return { minHeight: '280px' }
  }

  const rows = Math.ceil(total / cardsPerRow.value)
  // Calculate actual required height: rows * card height + (rows-1) * gap + small bottom spacing
  const expandedHeight = rows * CARD_HEIGHT + (rows - 1) * CARD_GAP + 30

  return { minHeight: `${expandedHeight}px` }
})

// Get card style
const getCardStyle = (index) => {
  const total = projects.value.length
  const perRow = cardsPerRow.value
  const width = cardWidth.value

  if (isExpanded.value) {
    // Expanded state: responsive grid layout
    const transition = 'transform 700ms cubic-bezier(0.23, 1, 0.32, 1), opacity 700ms cubic-bezier(0.23, 1, 0.32, 1), box-shadow 0.3s ease, border-color 0.3s ease'

    const row = Math.floor(index / perRow)

    // Calculate card count for current row, ensure each row is centered
    const currentRowStart = row * perRow
    const currentRowCards = Math.min(perRow, total - currentRowStart)

    const rowWidth = currentRowCards * width + (currentRowCards - 1) * CARD_GAP

    const startX = -(rowWidth / 2) + (width / 2)
    const colInRow = index % perRow
    const x = Math.round(startX + colInRow * (width + CARD_GAP))

    // Expand downward, increase spacing from title
    const y = 20 + row * (CARD_HEIGHT + CARD_GAP)

    return {
      transform: `translate(${x}px, ${y}px) rotate(0deg) scale(1)`,
      zIndex: 100 + index,
      opacity: 1,
      transition: transition
    }
  } else {
    // Collapsed state: fan-shaped stacking clamped within viewport width
    const transition = 'transform 700ms cubic-bezier(0.23, 1, 0.32, 1), opacity 700ms cubic-bezier(0.23, 1, 0.32, 1), box-shadow 0.3s ease, border-color 0.3s ease'

    const centerIndex = (total - 1) / 2
    const offset = index - centerIndex

    const isNarrow = viewportWidth.value <= 640
    const rawStep = isNarrow ? 10 : 35
    const maxFanX = Math.max(0, Math.floor((viewportWidth.value - width) / 2) - 12)
    const x = Math.max(-maxFanX, Math.min(maxFanX, Math.round(offset * rawStep)))
    // Adjust starting position, close to title but maintain proper spacing
    const y = 25 + Math.abs(offset) * 8
    const r = isNarrow ? offset * 1.2 : offset * 3
    const s = Math.max(0.8, 0.95 - Math.abs(offset) * 0.05)

    return {
      transform: `translate(${x}px, ${y}px) rotate(${r}deg) scale(${s})`,
      zIndex: 10 + index,
      opacity: 1,
      transition: transition
    }
  }
}

// Get style class based on round progress
const getProgressClass = (simulation) => {
  const current = simulation.current_round || 0
  const total = simulation.total_rounds || 0

  if (total === 0 || current === 0) {
    // Not started
    return 'not-started'
  } else if (current >= total) {
    // Completed
    return 'completed'
  } else {
    // In progress
    return 'in-progress'
  }
}

// Format date (only display date part)
const formatDate = (dateStr) => {
  if (!dateStr) return ''
  try {
    const date = new Date(dateStr)
    return date.toISOString().slice(0, 10)
  } catch {
    return dateStr?.slice(0, 10) || ''
  }
}

// Format time (display hours:minutes)
const formatTime = (dateStr) => {
  if (!dateStr) return ''
  try {
    const date = new Date(dateStr)
    const hours = date.getHours().toString().padStart(2, '0')
    const minutes = date.getMinutes().toString().padStart(2, '0')
    return `${hours}:${minutes}`
  } catch {
    return ''
  }
}

// Truncate text
const truncateText = (text, maxLength) => {
  if (!text) return ''
  return text.length > maxLength ? text.slice(0, maxLength) + '...' : text
}

// Generate title from simulation requirement (first 20 characters)
const getSimulationTitle = (requirement) => {
  if (!requirement) return 'Unnamed Simulation'
  const title = requirement.slice(0, 20)
  return requirement.length > 20 ? title + '...' : title
}

// Format simulation_id display (first 6 characters)
const formatSimulationId = (simulationId) => {
  if (!simulationId) return 'SIM_UNKNOWN'
  const prefix = simulationId.replace('sim_', '').slice(0, 6)
  return `SIM_${prefix.toUpperCase()}`
}

// Format round display (current round/total rounds)
const formatRounds = (simulation) => {
  const current = simulation.current_round || 0
  const total = simulation.total_rounds || 0
  if (total === 0) return 'Not Started'
  return `${current}/${total} rounds`
}

// Get file type (for styling)
const getFileType = (filename) => {
  if (!filename) return 'other'
  const ext = filename.split('.').pop()?.toLowerCase()
  const typeMap = {
    'pdf': 'pdf',
    'doc': 'doc', 'docx': 'doc',
    'xls': 'xls', 'xlsx': 'xls', 'csv': 'xls',
    'ppt': 'ppt', 'pptx': 'ppt',
    'txt': 'txt', 'md': 'txt', 'json': 'code',
    'jpg': 'img', 'jpeg': 'img', 'png': 'img', 'gif': 'img',
    'zip': 'zip', 'rar': 'zip', '7z': 'zip'
  }
  return typeMap[ext] || 'other'
}

// Get file type label text
const getFileTypeLabel = (filename) => {
  if (!filename) return 'FILE'
  const ext = filename.split('.').pop()?.toUpperCase()
  return ext || 'FILE'
}

// Truncate filename (preserve extension)
const truncateFilename = (filename, maxLength) => {
  if (!filename) return 'Unknown File'
  if (filename.length <= maxLength) return filename

  const ext = filename.includes('.') ? '.' + filename.split('.').pop() : ''
  const nameWithoutExt = filename.slice(0, filename.length - ext.length)
  const truncatedName = nameWithoutExt.slice(0, maxLength - ext.length - 3) + '...'
  return truncatedName + ext
}

// Open project details modal
const navigateToProject = (simulation) => {
  dialogTrigger = document.activeElement
  selectedProject.value = simulation
  nextTick(() => dialog.value?.querySelector('button')?.focus())
}

// Close modal
const closeModal = () => {
  selectedProject.value = null
  showModalFork.value = false
  modalForkError.value = ''
  modalCreatedFork.value = null
  nextTick(() => dialogTrigger?.focus())
}

const toggleModalFork = () => {
  showModalFork.value = !showModalFork.value
  modalForkError.value = ''
  modalCreatedFork.value = null
}

const goToBranchCompare = () => {
  if (!selectedProject.value?.simulation_id) return
  const meta = selectedProject.value.branch_metadata || {}
  const query = meta.parent_simulation_id
    ? { baseline: meta.parent_simulation_id, branch: selectedProject.value.simulation_id }
    : { baseline: selectedProject.value.simulation_id }
  router.push({ name: 'BranchCompare', query })
  closeModal()
}

const goToArenas = () => {
  if (!selectedProject.value?.simulation_id) return
  router.push({ name: 'SimulationArena', params: { simulationId: selectedProject.value.simulation_id } })
  closeModal()
}

const goToModelCompare = () => {
  if (!selectedProject.value?.report_id) return
  router.push({ name: 'ModelCompare', query: { left: selectedProject.value.report_id } })
  closeModal()
}

const submitModalFork = async () => {
  if (!selectedProject.value?.simulation_id || !modalForkLabel.value.trim() || !modalForkEvent.value.trim()) return
  modalForking.value = true
  modalForkError.value = ''
  modalCreatedFork.value = null
  try {
    const res = await forkSimulation(selectedProject.value.simulation_id, {
      branch_label: modalForkLabel.value.trim(),
      injected_event: modalForkEvent.value.trim(),
      trigger_round: Number.isFinite(modalForkRound.value) ? Math.max(0, Math.floor(modalForkRound.value)) : 0
    })
    if (!res?.success || !res.data) {
      modalForkError.value = res?.error || 'Could not fork simulation.'
      return
    }
    modalCreatedFork.value = res.data
    modalForkLabel.value = ''
    modalForkEvent.value = ''
    modalForkRound.value = 0
    await loadHistory()
  } catch (err) {
    modalForkError.value = err?.response?.data?.error || err?.message || 'Could not fork simulation.'
  } finally {
    modalForking.value = false
  }
}

const openCreatedForkRun = () => {
  if (!modalCreatedFork.value?.simulation_id) return
  router.push({ name: 'SimulationRun', params: { simulationId: modalCreatedFork.value.simulation_id } })
  closeModal()
}

const openCreatedForkCompare = () => {
  if (!modalCreatedFork.value?.simulation_id) return
  router.push({
    name: 'BranchCompare',
    query: {
      baseline: modalCreatedFork.value.parent_simulation_id || selectedProject.value?.simulation_id || '',
      branch: modalCreatedFork.value.simulation_id
    }
  })
  closeModal()
}

const handleDialogKey = (event) => {
  if (event.key === 'Escape') { event.preventDefault(); closeModal(); return }
  if (event.key !== 'Tab') return
  const controls = [...dialog.value.querySelectorAll('button:not(:disabled), a[href], input, select, textarea, [tabindex="0"]')]
    .filter(element => element.getClientRects().length)
  const first = controls[0], last = controls.at(-1)
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
}

// Navigate to Graph Construction page (Project)
const goToProject = () => {
  if (selectedProject.value?.project_id) {
    router.push({
      name: 'Process',
      params: { projectId: selectedProject.value.project_id }
    })
    closeModal()
  }
}

// Navigate to Environment Setup page (Simulation)
const goToSimulation = () => {
  if (selectedProject.value?.simulation_id) {
    router.push({
      name: 'Simulation',
      params: { simulationId: selectedProject.value.simulation_id }
    })
    closeModal()
  }
}

// Navigate to Simulation Run page (Step3)
const goToSimulationRun = () => {
  if (selectedProject.value?.simulation_id) {
    router.push({
      name: 'SimulationRun',
      params: { simulationId: selectedProject.value.simulation_id }
    })
    closeModal()
  }
}

// Navigate to Analysis Report page (Report)
const goToReport = () => {
  if (selectedProject.value?.report_id) {
    router.push({
      name: 'Report',
      params: { reportId: selectedProject.value.report_id }
    })
    closeModal()
  }
}

const isSimulationComplete = (simulation) => {
  const total = simulation?.total_rounds || 0
  const current = simulation?.current_round || 0
  return total > 0 && current >= total
}

const phaseStatusLabel = (phase) => {
  const sim = selectedProject.value || {}
  if (phase === 'graph') return sim.project_id ? 'Ready' : 'Missing'
  if (phase === 'setup') return sim.simulation_id ? 'Ready' : 'Missing'
  if (phase === 'simulation') {
    if (isSimulationComplete(sim)) return 'Complete'
    if ((sim.current_round || 0) > 0) return 'In progress'
    return 'Not run'
  }
  if (phase === 'report') {
    if (!sim.report_id) return 'Not started'
    if (sim.report_status === 'completed') return 'Complete'
    if (sim.report_status === 'needs_review') return 'Needs review'
    if (sim.report_status === 'failed') return 'Failed'
    return sim.report_status || 'In progress'
  }
  return '-'
}

const phaseStatusClass = (phase) => {
  const label = phaseStatusLabel(phase).toLowerCase()
  if (label.includes('complete') || label.includes('ready')) return 'phase-ok'
  if (label.includes('progress') || label.includes('review')) return 'phase-warn'
  if (label.includes('failed') || label.includes('missing')) return 'phase-error'
  return 'phase-idle'
}

// Load history projects
const loadHistory = async () => {
  try {
    loading.value = true
    historyError.value = false
    const response = await getSimulationHistory(20)
    if (response.success) {
      projects.value = response.data || []
    } else {
      historyError.value = true
    }
  } catch (error) {
    console.error('Failed to load history projects:', error)
    projects.value = []
    historyError.value = true
  } finally {
    loading.value = false
  }
}

const triggerBundleImport = () => {
  bundleError.value = ''
  if (bundleFileInput.value) {
    bundleFileInput.value.value = ''
    bundleFileInput.value.click()
  }
}

const handleBundleSelected = async (event) => {
  const file = event?.target?.files?.[0]
  if (!file) return
  importingBundle.value = true
  bundleError.value = ''
  bundleStatus.value = null
  try {
    const response = await importProjectBundle(file)
    if (!response?.success || !response?.data) {
      bundleError.value = response?.error || 'Could not import project bundle.'
      return
    }
    const data = response.data
    const counts = data.counts || {}
    bundleStatus.value = {
      projectId: data.project_id,
      reportId: data.report_ids?.[0] || null,
      message: `Imported "${data.name || data.project_id}" (${counts.nodes ?? 0} nodes, ${counts.reports ?? 0} reports).`
    }
    await loadHistory()
  } catch (error) {
    bundleError.value = error?.response?.data?.error || error?.message || 'Could not import project bundle.'
  } finally {
    importingBundle.value = false
  }
}

const openImportedBundle = () => {
  if (!bundleStatus.value) return
  if (bundleStatus.value.reportId) {
    router.push({ name: 'Report', params: { reportId: bundleStatus.value.reportId } })
  } else if (bundleStatus.value.projectId) {
    router.push({ name: 'Process', params: { projectId: bundleStatus.value.projectId } })
  }
}

// Determine whether the history grid should be expanded without oscillating on tall lists
const shouldExpandFromEntry = (entry, currentlyExpanded) => {
  if (!entry?.isIntersecting) return false
  const visibleHeight = entry.intersectionRect?.height
  if (currentlyExpanded) {
    return visibleHeight === undefined ? true : visibleHeight > 0
  }
  if (visibleHeight !== undefined) {
    return visibleHeight >= 120 || (entry.intersectionRatio ?? 0) >= 0.4
  }
  return (entry.intersectionRatio ?? 0) >= 0.4
}

// Initialize IntersectionObserver
const initObserver = () => {
  if (observer) {
    observer.disconnect()
  }

  observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        const currentlyExpanded = pendingState !== null ? pendingState : isExpanded.value
        const shouldExpand = shouldExpandFromEntry(entry, currentlyExpanded)

        // Update target state to execute (always record latest target state regardless of animation)
        pendingState = shouldExpand

        // Clear previous debounce timer (new scroll intent overrides old)
        if (expandDebounceTimer) {
          clearTimeout(expandDebounceTimer)
          expandDebounceTimer = null
        }

        // If animating, only record state and process after animation completes
        if (isAnimating) return

        // If target state matches current state, no need to process
        if (shouldExpand === isExpanded.value) {
          pendingState = null
          return
        }

        // Use debounce to delay state switch and prevent rapid flickering
        // Shorter delay when expanding (50ms), longer when collapsing (200ms) for stability
        const delay = shouldExpand ? 50 : 200

        expandDebounceTimer = setTimeout(() => {
          // Check if animating
          if (isAnimating) return

          // Check if pending state still needs execution (may have been overridden by subsequent scrolls)
          if (pendingState === null || pendingState === isExpanded.value) return

          // Set animation lock
          isAnimating = true
          isExpanded.value = pendingState
          pendingState = null

          // Release lock after animation completes and check for pending state changes
          setTimeout(() => {
            isAnimating = false

            // After animation, check for new pending state
            if (pendingState !== null && pendingState !== isExpanded.value) {
              // Delay slightly before executing to avoid too-quick switching
              expandDebounceTimer = setTimeout(() => {
                if (pendingState !== null && pendingState !== isExpanded.value) {
                  isAnimating = true
                  isExpanded.value = pendingState
                  pendingState = null
                  setTimeout(() => {
                    isAnimating = false
                  }, 750)
                }
              }, 100)
            }
          }, 750)
        }, delay)
      })
    },
    {
      // Include low thresholds so tall expanded single-column mobile lists stay intersecting
      // even when viewportHeight / expandedContainerHeight drops below 0.4
      threshold: [0, 0.05, 0.15, 0.3, 0.4],
      // Adjust rootMargin: shrink viewport bottom upward, require scrolling into view to expand
      rootMargin: '0px 0px -120px 0px'
    }
  )

  // Start observing
  if (historyContainer.value) {
    observer.observe(historyContainer.value)
  }
}

// Watch for route changes and reload data when returning to home page
watch(() => route.path, (newPath) => {
  if (newPath === '/') {
    loadHistory()
  }
})

onMounted(async () => {
  if (typeof window !== 'undefined') {
    window.addEventListener('resize', handleResize)
  }
  // Ensure DOM rendering is complete before loading data
  await nextTick()
  await loadHistory()

  // Initialize observer after DOM rendering
  setTimeout(() => {
    initObserver()
  }, 100)
})

// If using keep-alive, reload data when component is activated
onActivated(() => {
  loadHistory()
})

onUnmounted(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('resize', handleResize)
  }
  // Clean up Intersection Observer
  if (observer) {
    observer.disconnect()
    observer = null
  }
  // Clean up debounce timer
  if (expandDebounceTimer) {
    clearTimeout(expandDebounceTimer)
    expandDebounceTimer = null
  }
})
</script>

<style scoped>
/* Container */
.history-database {
  position: relative;
  width: 100%;
  min-height: 280px;
  margin-top: 40px;
  padding: 35px 0 40px;
  overflow-x: clip;
  overflow-y: visible;
}

/* Simplified display when no projects */
.history-database.no-projects {
  min-height: auto;
  padding: 40px 0 20px;
}

/* Technical grid background */
.tech-grid-bg {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  overflow: hidden;
  pointer-events: none;
}

/* Use CSS background pattern to create fixed-spacing square grid */
.grid-pattern {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background-image:
    linear-gradient(to right, rgba(0, 0, 0, 0.05) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(0, 0, 0, 0.05) 1px, transparent 1px);
  background-size: 50px 50px;
  /* Position from top-left, height changes extend only to bottom without affecting existing grid */
  background-position: top left;
}

.gradient-overlay {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: 
    linear-gradient(to right, rgba(255, 255, 255, 0.9) 0%, transparent 15%, transparent 85%, rgba(255, 255, 255, 0.9) 100%),
    linear-gradient(to bottom, rgba(255, 255, 255, 0.8) 0%, transparent 20%, transparent 80%, rgba(255, 255, 255, 0.8) 100%);
  pointer-events: none;
}

/* Title section */
.section-header {
  position: relative;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 24px;
  margin-bottom: 24px;
  font-family: 'JetBrains Mono', 'SF Mono', monospace;
  padding: 0 40px;
}

.section-line {
  flex: 1;
  height: 1px;
  background: linear-gradient(90deg, transparent, #E5E7EB, transparent);
  max-width: 300px;
}

.section-title {
  font-size: 0.8rem;
  font-weight: 500;
  color: #9CA3AF;
  letter-spacing: 3px;
  text-transform: uppercase;
}

/* Card container */
.cards-container {
  position: relative;
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding: 0 40px;
  transition: min-height 700ms cubic-bezier(0.23, 1, 0.32, 1);
  /* min-height dynamically calculated by JS, auto-adapts based on card count */
}

/* Project card */
.project-card {
  position: absolute;
  width: 280px;
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 0;
  padding: 14px;
  cursor: pointer;
  box-shadow: 0 1px 2px 0 rgba(0, 0, 0, 0.05);
  transition: box-shadow 0.3s ease, border-color 0.3s ease, transform 700ms cubic-bezier(0.23, 1, 0.32, 1), opacity 700ms cubic-bezier(0.23, 1, 0.32, 1);
}

.project-card:hover {
  box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.1), 0 4px 6px -2px rgba(0, 0, 0, 0.05);
  border-color: rgba(0, 0, 0, 0.4);
  z-index: 1000 !important;
}

.project-card.hovering {
  z-index: 1000 !important;
}

/* Card header */
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid #F3F4F6;
  font-family: 'JetBrains Mono', 'SF Mono', monospace;
  font-size: 0.7rem;
}

.card-id {
  color: #6B7280;
  letter-spacing: 0.5px;
  font-weight: 500;
}

/* Feature status icon group */
.card-status-icons {
  display: flex;
  align-items: center;
  gap: 6px;
}

.status-icon {
  font-size: 0.75rem;
  transition: all 0.2s ease;
  cursor: default;
}

.status-icon.available {
  opacity: 1;
}

/* Different colors for different features */
.status-icon:nth-child(1).available { color: #3B82F6; } /* Graph Construction - Blue */
.status-icon:nth-child(2).available { color: #F59E0B; } /* Environment Setup - Orange */
.status-icon:nth-child(3).available { color: #10B981; } /* Analysis Report - Green */

.status-icon.unavailable {
  color: #D1D5DB;
  opacity: 0.5;
}

/* Round progress display */
.card-progress {
  display: flex;
  align-items: center;
  gap: 6px;
  letter-spacing: 0.5px;
  font-weight: 600;
  font-size: 0.65rem;
}

.status-dot {
  font-size: 0.5rem;
}

/* Progress status colors */
.card-progress.completed { color: #10B981; }    /* Completed - Green */
.card-progress.in-progress { color: #F59E0B; }  /* In Progress - Orange */
.card-progress.not-started { color: #9CA3AF; }  /* Not Started - Gray */
.card-status.pending { color: #9CA3AF; }

/* File list area */
.card-files-wrapper {
  position: relative;
  width: 100%;
  min-height: 48px;
  max-height: 110px;
  margin-bottom: 12px;
  padding: 8px 10px;
  background: linear-gradient(135deg, #f8f9fa 0%, #f1f3f4 100%);
  border-radius: 4px;
  border: 1px solid #e8eaed;
  overflow: hidden;
}

.files-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

/* More files indicator */
.files-more {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 3px 6px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.6rem;
  color: #6B7280;
  background: rgba(255, 255, 255, 0.5);
  border-radius: 3px;
  letter-spacing: 0.3px;
}

.file-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 6px;
  background: rgba(255, 255, 255, 0.7);
  border-radius: 3px;
  transition: all 0.2s ease;
}

.file-item:hover {
  background: rgba(255, 255, 255, 1);
  transform: translateX(2px);
  border-color: #e5e7eb;
}

/* Minimalist file tag style */
.file-tag {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 16px;
  padding: 0 4px;
  border-radius: 2px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.55rem;
  font-weight: 600;
  line-height: 1;
  text-transform: uppercase;
  letter-spacing: 0.2px;
  flex-shrink: 0;
  min-width: 28px;
}

/* Low saturation color scheme - Morandi palette */
.file-tag.pdf { background: #f2e6e6; color: #a65a5a; }
.file-tag.doc { background: #e6eff5; color: #5a7ea6; }
.file-tag.xls { background: #e6f2e8; color: #5aa668; }
.file-tag.ppt { background: #f5efe6; color: #a6815a; }
.file-tag.txt { background: #f0f0f0; color: #555555; }
.file-tag.code { background: #eae6f2; color: #815aa6; }
.file-tag.img { background: #e6f2f2; color: #5aa6a6; }
.file-tag.zip { background: #f2f0e6; color: #a69b5a; }
.file-tag.other { background: #f3f4f6; color: #6b7280; }

.file-name {
  font-family: 'Inter', sans-serif;
  font-size: 0.7rem;
  color: #4b5563;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  letter-spacing: 0.1px;
}

/* Placeholder when no files */
.files-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 48px;
  color: #9CA3AF;
}

.empty-file-icon {
  font-size: 1rem;
  opacity: 0.5;
}

.empty-file-text {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  letter-spacing: 0.5px;
}

/* Hover effect for file area */
.project-card:hover .card-files-wrapper {
  border-color: #d1d5db;
  background: linear-gradient(135deg, #ffffff 0%, #f8f9fa 100%);
}

/* Corner decoration */
.corner-mark.top-left-only {
  position: absolute;
  top: 6px;
  left: 6px;
  width: 8px;
  height: 8px;
  border-top: 1.5px solid rgba(0, 0, 0, 0.4);
  border-left: 1.5px solid rgba(0, 0, 0, 0.4);
  pointer-events: none;
  z-index: 10;
}

/* Card title */
.card-title {
  font-family: 'Inter', -apple-system, sans-serif;
  font-size: 0.9rem;
  font-weight: 700;
  color: #111827;
  margin: 0 0 6px 0;
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: color 0.3s ease;
}

.project-card:hover .card-title {
  color: #2563EB;
}

/* Card description */
.card-desc {
  font-family: 'Inter', sans-serif;
  font-size: 0.75rem;
  color: #6B7280;
  margin: 0 0 16px 0;
  line-height: 1.5;
  height: 34px;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

/* Card footer */
.card-footer {
  position: relative;
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-top: 12px;
  border-top: 1px solid #F3F4F6;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.65rem;
  color: #9CA3AF;
  font-weight: 500;
}

/* Date-time combination */
.card-datetime {
  display: flex;
  align-items: center;
  gap: 8px;
}

/* Bottom round progress display */
.card-footer .card-progress {
  display: flex;
  align-items: center;
  gap: 6px;
  letter-spacing: 0.5px;
  font-weight: 600;
  font-size: 0.65rem;
}

.card-footer .status-dot {
  font-size: 0.5rem;
}

/* Progress status colors - bottom */
.card-footer .card-progress.completed { color: #10B981; }
.card-footer .card-progress.in-progress { color: #F59E0B; }
.card-footer .card-progress.not-started { color: #9CA3AF; }

/* Bottom decoration line */
.card-bottom-line {
  position: absolute;
  bottom: 0;
  left: 0;
  height: 2px;
  width: 0;
  background-color: #000;
  transition: width 0.5s cubic-bezier(0.23, 1, 0.32, 1);
  z-index: 20;
}

.project-card:hover .card-bottom-line {
  width: 100%;
}

/* Empty state */
.empty-state, .loading-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  padding: 48px;
  color: #9CA3AF;
}

.empty-icon {
  font-size: 2rem;
  opacity: 0.5;
}

.loading-spinner {
  width: 24px;
  height: 24px;
  border: 2px solid #E5E7EB;
  border-top-color: #6B7280;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

/* Responsive */
@media (max-width: 1200px) {
  .project-card {
    width: 240px;
  }
}

@media (max-width: 768px) {
  .cards-container {
    padding: 0 20px;
  }
  .project-card {
    width: 240px;
  }
}

@media (max-width: 640px) {
  .section-header {
    padding: 0 16px;
    gap: 12px;
  }
  .cards-container {
    padding: 0 12px;
  }
  .project-card {
    width: min(320px, calc(100vw - 40px));
  }
}

/* ===== Simulation Playback Details Modal Styles ===== */
.modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 9999;
  backdrop-filter: blur(4px);
}

.modal-content {
  background: #FFFFFF;
  width: 560px;
  max-width: 90vw;
  max-height: 85vh;
  overflow-y: auto;
  border: 1px solid #E5E7EB;
  border-radius: 8px;
  box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.1), 0 10px 10px -5px rgba(0, 0, 0, 0.04);
}

/* Animation transition */
.modal-enter-active,
.modal-leave-active {
  transition: opacity 0.3s ease;
}

.modal-enter-from,
.modal-leave-to {
  opacity: 0;
}

.modal-enter-active .modal-content {
  transition: all 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
}

.modal-leave-active .modal-content {
  transition: all 0.2s ease-in;
}

.modal-enter-from .modal-content {
  transform: scale(0.95) translateY(10px);
  opacity: 0;
}

.modal-leave-to .modal-content {
  transform: scale(0.95) translateY(10px);
  opacity: 0;
}

/* Modal header */
.modal-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 20px 32px;
  border-bottom: 1px solid #F3F4F6;
  background: #FFFFFF;
}

.modal-title-section {
  display: flex;
  align-items: center;
  gap: 16px;
}

.modal-id {
  font-family: 'JetBrains Mono', monospace;
  font-size: 1rem;
  font-weight: 600;
  color: #111827;
  letter-spacing: 0.5px;
}

.modal-progress {
  display: flex;
  align-items: center;
  gap: 6px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.75rem;
  font-weight: 600;
  padding: 4px 8px;
  border-radius: 4px;
  background: #F9FAFB;
}

.modal-progress.completed { color: #00774F; background: rgba(16, 185, 129, 0.1); }
.modal-progress.in-progress { color: #F59E0B; background: rgba(245, 158, 11, 0.1); }
.modal-progress.not-started { color: #9CA3AF; background: #F3F4F6; }

.modal-create-time {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.75rem;
  color: #626B7A;
  letter-spacing: 0.3px;
}

.modal-close {
  width: 32px;
  height: 32px;
  border: none;
  background: transparent;
  font-size: 1.5rem;
  color: #626B7A;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s ease;
  border-radius: 6px;
}

.modal-close:hover {
  background: #F3F4F6;
  color: #111827;
}

/* Modal content */
.modal-body {
  padding: 24px 32px;
}

.modal-section {
  margin-bottom: 24px;
}

.modal-section:last-child {
  margin-bottom: 0;
}

.modal-label {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.75rem;
  color: #6B7280;
  text-transform: uppercase;
  letter-spacing: 1px;
  margin-bottom: 10px;
  font-weight: 500;
}

.modal-requirement {
  font-size: 0.95rem;
  color: #374151;
  line-height: 1.6;
  padding: 16px;
  background: #F9FAFB;
  border: 1px solid #F3F4F6;
  border-radius: 8px;
}

.modal-files {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 200px;
  overflow-y: auto;
  padding-right: 4px;
}

/* Custom scrollbar style */
.modal-files::-webkit-scrollbar {
  width: 4px;
}

.modal-files::-webkit-scrollbar-track {
  background: #F3F4F6;
  border-radius: 2px;
}

.modal-files::-webkit-scrollbar-thumb {
  background: #D1D5DB;
  border-radius: 2px;
}

.modal-files::-webkit-scrollbar-thumb:hover {
  background: #9CA3AF;
}

.modal-file-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 6px;
  transition: all 0.2s ease;
}

.modal-file-item:hover {
  border-color: #D1D5DB;
  box-shadow: 0 1px 2px 0 rgba(0, 0, 0, 0.05);
}

.modal-file-name {
  font-size: 0.85rem;
  color: #4B5563;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.modal-empty {
  font-size: 0.85rem;
  color: #9CA3AF;
  padding: 16px;
  background: #F9FAFB;
  border: 1px dashed #E5E7EB;
  border-radius: 6px;
  text-align: center;
}

/* Simulation playback divider */
.modal-divider {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 32px 0;
  background: #FFFFFF;
}

.divider-line {
  flex: 1;
  height: 1px;
  background: linear-gradient(90deg, transparent, #E5E7EB, transparent);
}

.divider-text {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  color: #626B7A;
  letter-spacing: 2px;
  text-transform: uppercase;
  white-space: nowrap;
}

/* Navigation buttons */
.modal-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 20px 32px;
  background: #FFFFFF;
}

.modal-btn {
  flex: 1 1 120px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 16px;
  border: 1px solid #E5E7EB;
  border-radius: 8px;
  background: #FFFFFF;
  cursor: pointer;
  transition: all 0.2s ease;
  position: relative;
  overflow: hidden;
}

.modal-btn:hover:not(:disabled) {
  border-color: #000000;
  transform: translateY(-2px);
  box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1);
}

.modal-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
  background: #F9FAFB;
}

.btn-step {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.6rem;
  font-weight: 500;
  color: #626B7A;
  letter-spacing: 0.5px;
  text-transform: uppercase;
}

.btn-icon {
  font-size: 1.4rem;
  line-height: 1;
  transition: color 0.2s ease;
}

.btn-text {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.5px;
  color: #4B5563;
}

.modal-btn.btn-project .btn-icon { color: #3B82F6; }
.modal-btn.btn-simulation .btn-icon { color: #F59E0B; }
.modal-btn.btn-run .btn-icon { color: #6366F1; }
.modal-btn.btn-report .btn-icon { color: #10B981; }

.modal-btn:hover:not(:disabled) .btn-text {
  color: #111827;
}

/* Playback unavailable notice */
.modal-playback-hint {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0 32px 20px;
  background: #FFFFFF;
}

.hint-text {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  color: #626B7A;
  letter-spacing: 0.3px;
  text-align: center;
  line-height: 1.5;
}

.phase-status-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  padding: 18px 32px 0;
  background: #FFFFFF;
}

.phase-status {
  border: 1px solid #E5E7EB;
  border-radius: 6px;
  padding: 8px 10px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.62rem;
  line-height: 1.35;
  color: #4B5563;
  background: #F9FAFB;
  text-align: center;
}

.phase-status.phase-ok {
  color: #047857;
  border-color: #A7F3D0;
  background: #ECFDF5;
}

.phase-status.phase-warn {
  color: #B45309;
  border-color: #FCD34D;
  background: #FFFBEB;
}

.phase-status.phase-error {
  color: #B91C1C;
  border-color: #FECACA;
  background: #FEF2F2;
}

@media (max-width: 720px) {
  .phase-status-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.bundle-toolbar {
  position: relative;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  margin-top: 20px;
}

.bundle-file-input {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.bundle-import-btn {
  padding: 8px 16px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #FFFFFF;
  color: #171717;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.74rem;
  font-weight: 600;
  letter-spacing: 0.3px;
  cursor: pointer;
  transition: border-color 0.2s ease, background-color 0.2s ease;
}

.bundle-import-btn:hover:not(:disabled) {
  border-color: #FF4500;
  background: #FFF5EF;
}

.bundle-import-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.bundle-feedback {
  margin: 0;
  padding: 8px 14px;
  border-radius: 6px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 10px;
}

.bundle-feedback-ok {
  color: #047857;
  background: #ECFDF5;
  border: 1px solid #A7F3D0;
}

.bundle-feedback-err {
  color: #B91C1C;
  background: #FEF2F2;
  border: 1px solid #FECACA;
}

.bundle-open-link {
  border: none;
  background: transparent;
  color: #171717;
  font-family: inherit;
  font-size: inherit;
  font-weight: 700;
  text-decoration: underline;
  cursor: pointer;
  padding: 0;
}

.modal-bundle-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  padding: 0 32px 14px;
  background: #FFFFFF;
}

.card-id-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.card-fork-badge {
  padding: 2px 5px;
  border-radius: 4px;
  background: #FFF5EF;
  border: 1px solid #FDBA74;
  color: #C2410C;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.58rem;
  font-weight: 700;
  letter-spacing: 0.4px;
}

.modal-branch-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #FFFFFF;
  color: #171717;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 0.2s ease, background-color 0.2s ease;
}

.modal-branch-btn:hover {
  border-color: #171717;
  background: #F3F4F6;
}

.modal-fork-btn {
  border-color: #FF4500;
  background: #FFF5EF;
  color: #C2410C;
}

.modal-fork-btn:hover {
  border-color: #FF4500;
  background: #FF4500;
  color: #FFFFFF;
}

.modal-fork-panel {
  margin: 0 32px 14px;
  padding: 14px;
  border: 1px solid #FDBA74;
  border-radius: 8px;
  background: #FFFBF7;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.modal-fork-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 90px;
  gap: 10px;
}

.modal-fork-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.68rem;
  font-weight: 600;
  color: #374151;
}

.modal-fork-field input,
.modal-fork-field textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 7px 9px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #FFFFFF;
  color: #171717;
  font-family: inherit;
  font-size: 0.78rem;
}

.modal-fork-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.modal-fork-submit {
  padding: 7px 14px;
  border: 1px solid #171717;
  border-radius: 6px;
  background: #171717;
  color: #FFFFFF;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  font-weight: 600;
  cursor: pointer;
}

.modal-fork-submit:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.modal-fork-err {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  color: #B91C1C;
}

.modal-fork-ok {
  padding: 8px 10px;
  border-radius: 6px;
  background: #ECFDF5;
  border: 1px solid #A7F3D0;
  color: #065F46;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.modal-fork-ok-links {
  display: flex;
  gap: 10px;
}

.modal-bundle-export {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #F9FAFB;
  color: #171717;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  font-weight: 600;
  text-decoration: none;
  transition: border-color 0.2s ease, background-color 0.2s ease;
}

.modal-bundle-export:hover {
  border-color: #FF4500;
  background: #FFF5EF;
}
</style>
