<template>
  <div class="home-container">
    <!-- Top Navigation Bar -->
    <nav class="navbar" :style="s.navbar">
      <div class="nav-brand" :style="s.navBrand">CrowdLens</div>
      <div class="nav-links" :style="s.navLinks">
        <a href="/cases" class="cases-link" :style="s.githubLink" style="cursor: pointer;" @click.prevent="router.push('/cases')">
          Cases
        </a>
        <a href="/compare-models" class="cases-link" :style="s.githubLink" style="cursor: pointer;" @click.prevent="router.push('/compare-models')">
          Model Diff
        </a>
        <a href="https://github.com/alinojoumi8/crowdlens" target="_blank" rel="noopener noreferrer" class="github-link" :style="s.githubLink">
          Source on GitHub <span>↗</span>
        </a>
      </div>
    </nav>

    <div class="main-content" :style="s.mainContent">
      <!-- Hero Section -->
      <section class="hero-section" :style="s.heroSection">
        <div class="hero-left" :style="s.heroLeft">
          <div class="tag-row" :style="s.tagRow">
            <span class="orange-tag" :style="s.orangeTag">AI Scenario Simulation</span>
            <span class="version-text" :style="s.versionText">/ v0.2.0</span>
          </div>

          <h1 class="main-title" :style="s.mainTitle">
            Explore a scenario.<br>
            <span class="gradient-text" :style="s.gradientText">Start with your sources.</span>
          </h1>

          <div class="hero-desc" :style="s.heroDesc">
            <p :style="s.heroDescP">
              <span :style="s.highlightBold">CrowdLens</span> turns documents into a simulated world of <span :style="s.highlightOrange">autonomous AI agents</span>. Explore different perspectives, change scenario assumptions, and examine how conversations and reactions unfold.
            </p>

          </div>


        </div>

        <div class="hero-right" :style="s.heroRight">
          <div class="logo-container" :style="s.logoContainer">
            <img src="/crowdlens-mark.svg" alt="CrowdLens: a lens framing a crowd" :style="s.heroLogo" />
          </div>
          <button aria-label="Scroll to simulation setup" :style="s.scrollDownBtn" @click="scrollToBottom">↓</button>
        </div>
      </section>

      <!-- Dashboard: Two-Column Layout -->
      <section id="scenario-setup" class="dashboard-section" :style="s.dashboardSection">
        <!-- Left Column: Status & Steps -->
        <div class="left-panel" :style="s.leftPanel">
          <div class="panel-header" :style="s.panelHeader">
            <span :style="s.statusDot">■</span> System Status
          </div>

          <SystemReadiness />
          <p class="section-desc" :style="s.sectionDesc">
            Upload documents to start exploring a scenario. Simulated reactions help you examine possibilities; they are not verified forecasts.
          </p>

          <div class="metrics-row" :style="s.metricsRow">
            <div class="metric-card" :style="s.metricCard">
              <div class="metric-value" :style="s.metricValue">Local</div>
              <div class="metric-label" :style="s.metricLabel">Runs on your hardware</div>
            </div>
            <div class="metric-card" :style="s.metricCard">
              <div class="metric-value" :style="s.metricValue">Flexible</div>
              <div class="metric-label" :style="s.metricLabel">Choose local or hosted AI</div>
            </div>
          </div>

          <div class="steps-container" :style="s.stepsContainer">
            <div class="steps-header" :style="s.stepsHeader">
               <span :style="s.diamondIcon">◇</span> Workflow Sequence
            </div>
            <div :style="s.workflowList">
              <div v-for="(step, i) in steps" :key="i" :style="s.workflowItem">
                <span :style="s.stepNum">{{ step.num }}</span>
                <div :style="s.stepInfo">
                  <div :style="s.stepTitle">{{ step.title }}</div>
                  <div :style="s.stepDesc">{{ step.desc }}</div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Right Column: Interactive Console -->
        <div class="right-panel" :style="s.rightPanel">
          <div v-if="demoMode" class="console-box" :style="s.consoleBox">
            <div :style="s.consoleSection">
              <div class="console-header" :style="s.consoleHeader">
                <span>INTERACTIVE STATIC DEMO</span>
                <span>0 LLM CALLS · 100% FICTIONAL</span>
              </div>
              <h2 :style="{ fontSize: '1.35rem', fontWeight: '600', marginBottom: '10px', color: '#000' }">
                Project Atlas — $49/mo Pro Tier Pricing Change
              </h2>
              <p :style="{ color: '#444', lineHeight: '1.6', marginBottom: '16px', fontSize: '0.95rem' }">
                Explore CrowdLens&apos;s real 5-step workbench preloaded with 3 fictional source documents, 10 knowledge-graph entities, 6 graph-grounded stakeholder personas, 4 simulated rounds, and both Evidence-Only and 5-Seed Forecast reports.
              </p>
              <div :style="{ display: 'flex', flexDirection: 'column', gap: '8px', marginBottom: '18px' }">
                <div v-for="doc in demoDocs" :key="doc" :style="s.fileItem">
                  <span>📄</span>
                  <span :style="s.fileName">{{ doc }}</span>
                </div>
              </div>
              <button class="start-scenario" :style="s.startEngineBtn" @click="openDemoStep('/process/' + DEMO_IDS.projectId)">
                <span>Launch 5-Step Interactive Demo</span>
                <span>→</span>
              </button>
              <div :style="{ display: 'flex', flexWrap: 'wrap', gap: '10px', marginTop: '14px' }">
                <button type="button" class="source-picker" @click="openDemoEvidenceProposal">
                  Inspect Section 1 Evidence Diff &amp; Sources
                </button>
                <button type="button" class="source-picker" @click="openDemoStep('/report/' + DEMO_IDS.forecastReportId)">
                  View 5-Seed Forecast Mode
                </button>
                <button type="button" class="source-picker" @click="openDemoStep('/case/' + DEMO_IDS.caseId + '/compare')">
                  Compare Case Versions (v1 vs v2)
                </button>
                <button type="button" class="source-picker" @click="openDemoStep('/compare-models')">
                  Try Cross-Model Diff (Venice vs. MiniMax)
                </button>
              </div>
              <p :style="{ marginTop: '16px', fontSize: '0.82rem', color: '#555', lineHeight: '1.5' }">
                Uploading your own documents and running live simulations requires a local install with Ollama or your own API key. All edits in this demo (such as saving a human claim review or accepting a revision) stay in your browser session only.
              </p>
            </div>
          </div>
          <div v-else class="console-box" :style="s.consoleBox">
            <div :style="s.consoleSection">
              <div class="console-header" :style="s.consoleHeader">
                <span>1 / Upload documents</span>
                <span>Supported: PDF, MD, MARKDOWN, TXT</span>
              </div>
              <div
                class="upload-zone"
                :style="s.uploadZone"
                @dragover.prevent="handleDragOver"
                @dragleave.prevent="handleDragLeave"
                @drop.prevent="handleDrop"
                @click="triggerFileInput"
              >
                <input ref="fileInput" type="file" multiple accept=".pdf,.md,.markdown,.txt" @change="handleFileSelect" style="display: none" :disabled="loading" />
                <div v-if="files.length === 0" :style="s.uploadPlaceholder">
                  <div :style="s.uploadIcon">↑</div>
                  <div :style="s.uploadTitle">Drag & drop files here</div>
                  <div :style="s.uploadHint">or click to browse</div>
                </div>
                <div v-else :style="s.fileList">
                  <div v-for="(file, index) in files" :key="index" :style="s.fileItem">
                    <span>📄</span>
                    <span :style="s.fileName">{{ file.name }}</span>
                    <button @click.stop="removeFile(index)" @keydown.stop :aria-label="`Remove ${file.name}`" :style="s.removeBtn">×</button>
                  </div>
                </div>
              </div>
              <button class="source-picker" aria-label="Choose source files" :disabled="loading" @click="triggerFileInput">Choose source files</button>

              <div :style="{ marginTop: '12px' }">
                <div :style="s.urlLabel">or paste website link(s) — one per line</div>
                <textarea
                  aria-label="Website links"
                  v-model="urlText"
                  :style="s.urlInput"
                  placeholder="https://example.com/article"
                  rows="2"
                  :disabled="loading"
                ></textarea>
              </div>
            </div>

            <div :style="s.consoleDivider"></div>

            <div :style="s.consoleSection">
              <div class="console-header" :style="s.consoleHeader">
                <span>2 / Describe scenario</span>
              </div>
              <div :style="s.inputWrapper">
                <textarea aria-label="Simulation prompt" v-model="formData.simulationRequirement" :style="s.codeInput" placeholder="Describe the scenario and reactions you want to explore" rows="6" :disabled="loading"></textarea>
                <div :style="s.modelBadge">Local or hosted AI · Graph memory</div>
              </div>
            </div>

            <div :style="s.btnSection">
              <h2 class="setup-heading">3 / Authorize and start</h2>
              <WorkflowControls authorize :input-description="authorizationInput" :input-fingerprint="inputFingerprint" :estimate-context="estimateContext" @authorized="workflowId = $event" />
              <p v-if="error" class="setup-error" role="alert" :style="{ color: '#B91C1C', fontSize: '0.85rem', margin: '8px 0' }">{{ error }}</p>
              <p id="start-help" class="setup-help" role="status">{{ startHelp }}</p>
              <button class="start-scenario" aria-describedby="start-help" :style="s.startEngineBtn" @click="startSimulation" :disabled="!canSubmit || loading">
                <span v-if="!loading">Explore Scenario</span>
                <span v-else>Initializing...</span>
                <span>→</span>
              </button>
            </div>
          </div>
        </div>
      </section>

      <HistoryDatabase />
    </div>
  </div>
</template>

<script setup>
import { ref, computed, reactive, watch } from 'vue'
import WorkflowControls from '../components/WorkflowControls.vue'
import SystemReadiness from '../components/SystemReadiness.vue'
import { workflowInputFingerprint } from '../utils/workflowInput'
import { useRouter } from 'vue-router'
import HistoryDatabase from '../components/HistoryDatabase.vue'
import { DEMO_IDS, isDemoMode } from '../demo/demoConfig'

const demoMode = isDemoMode(import.meta.env)
const demoDocs = [
  'atlas-pricing-memo-v2.md (fictional)',
  'customer-advisory-notes.txt (fictional)',
  'community-forum-digest.md (fictional)',
]

const mono = 'JetBrains Mono, monospace'
const sans = 'Space Grotesk, Noto Sans SC, system-ui, sans-serif'

const s = reactive({
  navbar: { height: '60px', background: '#000', color: '#fff', display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '0 40px' },
  navBrand: { fontFamily: mono, fontWeight: '800', letterSpacing: '1px', fontSize: '1.2rem' },
  navLinks: { display: 'flex', alignItems: 'center', gap: '24px' },
  githubLink: { color: '#fff', textDecoration: 'none', fontFamily: mono, fontSize: '0.9rem', fontWeight: '500', display: 'flex', alignItems: 'center', gap: '8px' },
  mainContent: { maxWidth: '1400px', margin: '0 auto', padding: '32px 40px' },
  heroSection: { display: 'flex', justifyContent: 'space-between', marginBottom: '32px', position: 'relative' },
  heroLeft: { flex: '1', paddingRight: '60px' },
  tagRow: { display: 'flex', alignItems: 'center', gap: '15px', marginBottom: '25px', fontFamily: mono, fontSize: '0.8rem' },
  orangeTag: { background: '#C73500', color: '#fff', padding: '4px 10px', fontWeight: '700', letterSpacing: '1px', fontSize: '0.75rem' },
  versionText: { color: '#656565', fontWeight: '500', letterSpacing: '0.5px' },
  mainTitle: { fontSize: 'clamp(2rem, 3.5vw, 3.2rem)', lineHeight: '1.2', fontWeight: '500', margin: '0 0 18px 0', letterSpacing: '-2px', color: '#000' },
  gradientText: { background: 'linear-gradient(90deg, #000 0%, #444 100%)', WebkitBackgroundClip: 'text', WebkitTextFillColor: 'transparent', display: 'inline-block' },
  heroDesc: { fontSize: '1.05rem', lineHeight: '1.8', color: '#666', maxWidth: '640px', marginBottom: '0', fontWeight: '400', textAlign: 'left' },
  heroDescP: { marginBottom: '0' },
  highlightBold: { color: '#000', fontWeight: '700' },
  highlightOrange: { color: '#C73500', fontWeight: '700', fontFamily: mono },
  highlightCode: { background: 'rgba(0,0,0,0.05)', padding: '2px 6px', borderRadius: '2px', fontFamily: mono, fontSize: '0.9em', color: '#000', fontWeight: '600' },
  sloganText: { fontSize: '1.2rem', fontWeight: '520', color: '#000', letterSpacing: '1px', borderLeft: '3px solid #FF4500', paddingLeft: '15px', marginTop: '20px' },
  blinkingCursor: { color: '#FF4500', fontWeight: '700' },
  decorationSquare: { width: '16px', height: '16px', background: '#FF4500' },
  heroRight: { flex: '0 0 160px', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', alignItems: 'flex-end' },
  logoContainer: { width: '100%', display: 'flex', justifyContent: 'flex-end', paddingRight: '0' },
  heroLogo: { maxWidth: '140px', width: '100%' },
  scrollDownBtn: { width: '40px', height: '40px', border: '1px solid #E5E5E5', background: 'transparent', display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', color: '#FF4500', fontSize: '1.2rem' },
  dashboardSection: { display: 'flex', gap: '32px', borderTop: '1px solid #E5E5E5', paddingTop: '24px', alignItems: 'flex-start' },
  leftPanel: { flex: '0.8', display: 'flex', flexDirection: 'column' },
  panelHeader: { fontFamily: mono, fontSize: '0.8rem', color: '#656565', display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '20px' },
  statusDot: { color: '#FF4500', fontSize: '0.8rem' },
  sectionTitle: { fontSize: '2rem', fontWeight: '520', margin: '0 0 15px 0' },
  sectionDesc: { color: '#666', marginBottom: '25px', lineHeight: '1.6' },
  metricsRow: { display: 'flex', gap: '20px', marginBottom: '15px' },
  metricCard: { border: '1px solid #E5E5E5', padding: '20px 30px', minWidth: '150px' },
  metricValue: { fontFamily: mono, fontSize: '1.8rem', fontWeight: '520', marginBottom: '5px' },
  metricLabel: { fontSize: '0.85rem', color: '#656565' },
  stepsContainer: { border: '1px solid #E5E5E5', padding: '30px', position: 'relative' },
  stepsHeader: { fontFamily: mono, fontSize: '0.8rem', color: '#656565', marginBottom: '25px', display: 'flex', alignItems: 'center', gap: '8px' },
  diamondIcon: { fontSize: '1.2rem', lineHeight: '1' },
  workflowList: { display: 'flex', flexDirection: 'column', gap: '20px' },
  workflowItem: { display: 'flex', alignItems: 'flex-start', gap: '20px' },
  stepNum: { fontFamily: mono, fontWeight: '700', color: '#000', opacity: '0.65' },
  stepInfo: { flex: '1' },
  stepTitle: { fontWeight: '520', fontSize: '1rem', marginBottom: '4px' },
  stepDesc: { fontSize: '0.85rem', color: '#666' },
  rightPanel: { flex: '1.2', display: 'flex', flexDirection: 'column' },
  consoleBox: { border: '1px solid #CCC', padding: '8px' },
  consoleSection: { padding: '20px' },
  consoleHeader: { display: 'flex', justifyContent: 'space-between', marginBottom: '15px', fontFamily: mono, fontSize: '0.75rem', color: '#666' },
  uploadZone: { border: '1px dashed #CCC', height: '140px', overflowY: 'auto', display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', background: '#FAFAFA' },
  uploadPlaceholder: { textAlign: 'center' },
  uploadIcon: { width: '40px', height: '40px', border: '1px solid #DDD', display: 'flex', alignItems: 'center', justifyContent: 'center', margin: '0 auto 15px', color: '#656565' },
  uploadTitle: { fontWeight: '500', fontSize: '0.9rem', marginBottom: '5px' },
  uploadHint: { fontFamily: mono, fontSize: '0.75rem', color: '#656565' },
  fileList: { width: '100%', padding: '15px', display: 'flex', flexDirection: 'column', gap: '10px' },
  fileItem: { display: 'flex', alignItems: 'center', background: '#fff', padding: '8px 12px', border: '1px solid #EEE', fontFamily: mono, fontSize: '0.85rem' },
  fileName: { flex: '1', margin: '0 10px' },
  removeBtn: { background: 'none', border: 'none', cursor: 'pointer', fontSize: '1.2rem', color: '#656565' },
  urlLabel: { fontFamily: mono, fontSize: '0.72rem', color: '#656565', marginBottom: '6px' },
  urlInput: { width: '100%', border: '1px solid #DDD', background: '#FAFAFA', padding: '10px 12px', fontFamily: mono, fontSize: '0.82rem', lineHeight: '1.5', resize: 'vertical', outline: 'none', boxSizing: 'border-box' },
  consoleDivider: { display: 'flex', alignItems: 'center', margin: '10px 0', borderTop: '1px solid #EEE' },
  consoleDividerText: { padding: '0 15px', fontFamily: mono, fontSize: '0.7rem', color: '#656565', letterSpacing: '1px' },
  inputWrapper: { position: 'relative', border: '1px solid #DDD', background: '#FAFAFA' },
  codeInput: { width: '100%', border: 'none', background: 'transparent', padding: '20px', fontFamily: mono, fontSize: '0.9rem', lineHeight: '1.6', resize: 'vertical', outline: 'none', minHeight: '150px' },
  modelBadge: { position: 'absolute', bottom: '10px', right: '15px', fontFamily: mono, fontSize: '0.7rem', color: '#656565' },
  btnSection: { padding: '0 20px 20px' },
  startEngineBtn: { width: '100%', background: '#000', color: '#fff', border: 'none', padding: '20px', fontFamily: mono, fontWeight: '700', fontSize: '1.1rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center', cursor: 'pointer', letterSpacing: '1px' },
})

const steps = [
  { num: '01', title: 'Connect your sources', desc: 'Organize people, topics, and relationships from your documents.' },
  { num: '02', title: 'Set up participants', desc: 'Create simulated participants and choose scenario settings.' },
  { num: '03', title: 'Explore reactions', desc: 'Watch simulated conversations and responses unfold.' },
  { num: '04', title: 'Review the report', desc: 'Examine the scenario analysis and check its supporting evidence.' },
  { num: '05', title: 'Ask follow-up questions', desc: 'Discuss results with simulated participants or the report assistant.' },
]

const router = useRouter()

const formData = ref({ simulationRequirement: '' })
const files = ref([])
const urlText = ref('')
const loading = ref(false)
const workflowId = ref(null)
const inputFingerprint = ref('')
let inputGeneration = 0
const truncateAtWordBoundary = (text, maxLength = 500) => {
  if (!text || text.length <= maxLength) return text
  const cut = text.slice(0, maxLength - 1)
  const lastSpace = cut.lastIndexOf(' ')
  const clean = (lastSpace > Math.floor(maxLength * 0.6) ? cut.slice(0, lastSpace) : cut).replace(/[.,;:!?\s]+$/, '')
  return `${clean}…`
}
const authorizationInput = computed(() => formData.value.simulationRequirement.trim() && (files.value.length || parsedUrls.value.length)
  ? truncateAtWordBoundary(`${[...files.value.map(f => `${f.name} (${f.size} bytes)`), ...parsedUrls.value].join(', ')}; ${formData.value.simulationRequirement.trim()}`, 500) : '')
const error = ref('')
const isDragOver = ref(false)
const fileInput = ref(null)

const parsedUrls = computed(() =>
  urlText.value.split(/[\s,]+/).map(u => u.trim()).filter(Boolean)
)
const estimateContext = computed(() => ({
  file_bytes: files.value.reduce((s, f) => s + (f.size || 0), 0),
  file_count: files.value.length,
  url_count: parsedUrls.value.length,
}))
watch([files, () => formData.value.simulationRequirement, parsedUrls], async () => {
  const token = ++inputGeneration
  workflowId.value = null; inputFingerprint.value = ''
  try {
    const value = await workflowInputFingerprint(files.value, formData.value.simulationRequirement, parsedUrls.value)
    if (token === inputGeneration) {
      inputFingerprint.value = value
      if (error.value.startsWith('Could not fingerprint')) error.value = ''
    }
  } catch (exc) { if (token === inputGeneration) error.value = 'Could not fingerprint this input: ' + exc.message }
}, { deep:true })

const canSubmit = computed(() => {
  return !!workflowId.value && formData.value.simulationRequirement.trim() !== '' &&
    (files.value.length > 0 || parsedUrls.value.length > 0)
})

const startHelp = computed(() => {
  if (loading.value) return 'Preparing your scenario…'
  if (!files.value.length && !parsedUrls.value.length) return 'Add a document or website link in step 1 to continue.'
  if (!formData.value.simulationRequirement.trim()) return 'Describe the scenario in step 2 to continue.'
  if (!workflowId.value) return 'Authorize this workflow in step 3 before starting.'
  return 'Your sources and scenario are authorized. Ready to start.'
})
const triggerFileInput = () => { if (!loading.value) fileInput.value?.click() }
const handleFileSelect = (event) => { addFiles(Array.from(event.target.files)) }
const handleDragOver = (e) => { isDragOver.value = true }
const handleDragLeave = (e) => { isDragOver.value = false }
const handleDrop = (e) => { isDragOver.value = false; addFiles(Array.from(e.dataTransfer.files)) }

const addFiles = (newFiles) => {
  const allowed = ['.pdf', '.md', '.markdown', '.txt']
  const valid = newFiles.filter(f => allowed.some(ext => f.name.toLowerCase().endsWith(ext)))
  if (valid.length < newFiles.length) {
    error.value = 'Some files were skipped. Supported formats: PDF, MD, MARKDOWN, TXT.'
  } else {
    error.value = ''
  }
  files.value = [...files.value, ...valid]
}

const removeFile = (index) => { files.value.splice(index, 1) }

const openDemoStep = (path) => {
  window.scrollTo(0, 0)
  router.push(path)
}
const openDemoEvidenceProposal = () => {
  window.scrollTo(0, 0)
  router.push({
    name: 'Report',
    params: { reportId: DEMO_IDS.evidenceReportId },
    query: { section: '1', proposal: DEMO_IDS.proposalId },
  })
}

const scrollToBottom = () => { document.getElementById('scenario-setup')?.scrollIntoView({ behavior: 'smooth' }) }

const startSimulation = () => {
  if (!canSubmit.value || loading.value) return
  import('../store/pendingUpload.js').then(({ setPendingUpload }) => {
    setPendingUpload(files.value, formData.value.simulationRequirement, parsedUrls.value, null, workflowId.value)
    router.push({ name: 'Process', params: { projectId: 'new' } })
  })
}
</script>

<!-- Styles loaded from Home.css via import -->
