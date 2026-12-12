<template>
  <div class="model-compare">
    <header class="compare-header">
      <div class="header-left">
        <button type="button" class="brand-btn" @click="router.push('/')">CrowdLens</button>
        <span class="divider">/</span>
        <span class="page-title">Cross-Model Diff</span>
      </div>
      <div class="header-right">
        <button type="button" class="btn-outline" @click="router.push('/')">← Home</button>
        <button type="button" class="btn-outline" @click="router.push('/simulation/compare')">
          Branch Diff
        </button>
        <button
          v-if="!staticDemoMode && providers.length > 0 && leftId"
          type="button"
          class="btn-accent"
          @click="showRunDrawer = !showRunDrawer"
        >
          {{ showRunDrawer ? 'Hide Runner' : '+ Run Second Model' }}
        </button>
      </div>
    </header>

    <main class="compare-main">
      <!-- Report Picker Bar -->
      <section class="picker-card" aria-label="Report selection">
        <div class="picker-grid">
          <label class="picker-field">
            <span class="field-label">Report A (Baseline / Model 1)</span>
            <select v-model="leftId" aria-label="Report A">
              <option value="" disabled>Select first report…</option>
              <option v-for="item in candidates" :key="item.report_id" :value="item.report_id">
                {{ formatCandidateOption(item) }}
              </option>
            </select>
          </label>

          <button
            type="button"
            class="swap-btn"
            title="Swap Report A and Report B"
            :disabled="!leftId || !rightId"
            @click="swapReports"
          >
            ⇄
          </button>

          <label class="picker-field">
            <span class="field-label">Report B (Comparison / Model 2)</span>
            <select v-model="rightId" aria-label="Report B">
              <option value="" disabled>Select second report…</option>
              <option v-for="item in candidates" :key="item.report_id" :value="item.report_id">
                {{ formatCandidateOption(item) }}
              </option>
            </select>
          </label>

          <button
            type="button"
            class="btn-primary compare-submit"
            :disabled="!canCompare || comparing"
            @click="runCompare"
          >
            {{ comparing ? 'Comparing…' : 'Compare Reports' }}
          </button>
        </div>

        <p v-if="leftId && rightId && leftId === rightId" class="inline-warn" role="status">
          Pick two different reports to compare across models or runs.
        </p>
      </section>

      <!-- 1-Click Run Second Model Drawer -->
      <section v-if="showRunDrawer && !staticDemoMode && leftId" class="runner-card" aria-label="Run second model comparison">
        <div class="section-head">
          <h2>Run Second Model on Same Simulation</h2>
          <span class="meta-chip">Baseline: {{ leftId }}</span>
        </div>
        <p class="muted-note">
          Generate a fresh report on the exact same simulation and knowledge graph using another configured provider/model,
          streaming live progress via SSE and opening the Cross-Model Diff automatically on completion.
        </p>

        <div class="runner-grid">
          <label class="picker-field">
            <span class="field-label">Provider</span>
            <select v-model="runProvider" aria-label="Comparison Provider" @change="onProviderChange">
              <option v-for="p in providers" :key="p.provider" :value="p.provider">
                {{ p.label }}{{ p.is_default ? ' (Active Default)' : '' }}
              </option>
            </select>
          </label>

          <label class="picker-field">
            <span class="field-label">Model</span>
            <input
              v-model="runModel"
              type="text"
              list="compare-model-suggestions"
              aria-label="Comparison Model"
              placeholder="Model identifier"
            />
            <datalist id="compare-model-suggestions">
              <option v-for="m in activeSuggestedModels" :key="m" :value="m" />
            </datalist>
          </label>

          <label class="picker-field">
            <span class="field-label">Depth</span>
            <select v-model="runDepth" aria-label="Comparison Depth">
              <option value="fast">Fast (recommended)</option>
              <option value="standard">Standard</option>
            </select>
          </label>

          <label class="picker-field">
            <span class="field-label">Max Requests</span>
            <input v-model.number="runMaxRequests" type="number" min="3" max="60" aria-label="Max Requests" />
          </label>

          <label class="picker-field">
            <span class="field-label">Max Seconds</span>
            <input v-model.number="runMaxSeconds" type="number" min="30" max="900" aria-label="Max Seconds" />
          </label>
        </div>

        <label class="confirm-row">
          <input v-model="runConfirmed" type="checkbox" />
          <span>
            I explicitly authorize up to <strong>{{ runMaxRequests }}</strong> requests /
            <strong>{{ runMaxSeconds }}s</strong> on <strong>{{ activeProviderLabel }}</strong>
            (<code>{{ runModel || 'default' }}</code>).
          </span>
        </label>

        <div class="runner-actions">
          <button
            type="button"
            class="btn-primary"
            :disabled="!canLaunchComparison"
            @click="launchComparisonRun"
          >
            {{ launchingRun ? 'Launching Comparison Run…' : activeRun ? 'Generating Comparison Report…' : 'Launch Comparison Run' }}
          </button>
          <span v-if="runError" class="error-inline" role="alert">{{ runError }}</span>
        </div>

        <div v-if="activeRun" class="run-progress-box" role="status">
          <div class="run-progress-head">
            <span>
              <strong>{{ activeRun.label || activeRun.provider }}</strong> · <code>{{ activeRun.model }}</code>
              (<code>{{ activeRun.report_id }}</code>)
            </span>
            <span class="meta-chip chip-accent">{{ activeRun.progress }}% · {{ activeRun.status }}</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill fill-b" :style="{ width: `${Math.min(100, Math.max(4, activeRun.progress || 4))}%` }"></div>
          </div>
          <p class="muted-note">{{ activeRun.message || 'Streaming live progress…' }}</p>
        </div>
      </section>

      <!-- States -->
      <div v-if="loadingCandidates" class="state-box">Loading completed reports…</div>
      <div v-else-if="loadError" class="state-box error" role="alert">{{ loadError }}</div>
      <div v-else-if="candidates.length < 2" class="state-box">
        At least two completed reports are needed for Cross-Model Diff.
        <template v-if="!staticDemoMode && providers.length > 0 && leftId">
          Use <strong>+ Run Second Model</strong> above to generate a second-model comparison report right here.
        </template>
        <template v-else>
          Generate a second report (for example, using another model or provider) and return here.
        </template>
      </div>
      <div v-else-if="compareError" class="state-box error" role="alert">{{ compareError }}</div>

      <!-- Diff Results -->
      <template v-if="diff">
        <!-- Consensus & Model Overview -->
        <section class="summary-card" aria-label="Consensus overview">
          <div class="summary-top">
            <div class="consensus-gauge" :class="`band-${diff.consensus.band}`">
              <span class="gauge-score">{{ diff.consensus.score }}</span>
              <span class="gauge-caption">/ 100 Consensus</span>
              <span class="gauge-band">{{ formatBand(diff.consensus.band) }}</span>
            </div>

            <div class="scope-pills">
              <span class="meta-chip" :class="{ 'chip-accent': diff.scope_match.same_simulation }">
                {{ diff.scope_match.same_simulation ? 'Same Simulation' : 'Cross-Simulation' }}
              </span>
              <span class="meta-chip" :class="{ 'chip-accent': isVerifiedCrossModel }">
                {{ modelComparisonLabel }}
              </span>
              <span class="meta-chip">
                {{ diff.consensus.signals_used }} Signals Compared
              </span>
            </div>
          </div>

          <div class="side-cards">
            <article class="run-card run-left">
              <div class="run-card-head">
                <span class="side-badge badge-a">Report A</span>
                <button
                  type="button"
                  class="text-link"
                  @click="router.push({ name: 'Report', params: { reportId: diff.left.report_id } })"
                >
                  Open Report ↗
                </button>
              </div>
              <h2 class="run-title">{{ diff.left.title }}</h2>
              <div class="run-model-row">
                <span class="model-pill">{{ formatModelBadge(diff.left) }}</span>
                <span class="meta-chip">{{ diff.left.report_mode }}</span>
                <span class="meta-chip">{{ diff.left.report_depth }}</span>
              </div>
              <dl class="run-stats">
                <div>
                  <dt>Quality</dt>
                  <dd>{{ formatNullable(diff.left.quality_score, '/100') }}</dd>
                </div>
                <div>
                  <dt>Runtime</dt>
                  <dd>{{ formatRuntime(diff.left.elapsed_seconds) }}</dd>
                </div>
                <div>
                  <dt>Sections</dt>
                  <dd>{{ diff.left.section_count }}</dd>
                </div>
                <div>
                  <dt>Words</dt>
                  <dd>{{ diff.left.word_count.toLocaleString() }}</dd>
                </div>
                <div>
                  <dt>Issues</dt>
                  <dd>{{ diff.left.validation_issue_count }}</dd>
                </div>
              </dl>
            </article>

            <article class="run-card run-right">
              <div class="run-card-head">
                <span class="side-badge badge-b">Report B</span>
                <button
                  type="button"
                  class="text-link"
                  @click="router.push({ name: 'Report', params: { reportId: diff.right.report_id } })"
                >
                  Open Report ↗
                </button>
              </div>
              <h2 class="run-title">{{ diff.right.title }}</h2>
              <div class="run-model-row">
                <span class="model-pill">{{ formatModelBadge(diff.right) }}</span>
                <span class="meta-chip">{{ diff.right.report_mode }}</span>
                <span class="meta-chip">{{ diff.right.report_depth }}</span>
              </div>
              <dl class="run-stats">
                <div>
                  <dt>Quality</dt>
                  <dd>{{ formatNullable(diff.right.quality_score, '/100') }}</dd>
                </div>
                <div>
                  <dt>Runtime</dt>
                  <dd>{{ formatRuntime(diff.right.elapsed_seconds) }}</dd>
                </div>
                <div>
                  <dt>Sections</dt>
                  <dd>{{ diff.right.section_count }}</dd>
                </div>
                <div>
                  <dt>Words</dt>
                  <dd>{{ diff.right.word_count.toLocaleString() }}</dd>
                </div>
                <div>
                  <dt>Issues</dt>
                  <dd>{{ diff.right.validation_issue_count }}</dd>
                </div>
              </dl>
            </article>
          </div>
        </section>

        <!-- Model-Sensitivity Alerts -->
        <section v-if="diff.alerts?.length" class="alerts-stack" aria-label="Model sensitivity alerts">
          <div
            v-for="alert in diff.alerts"
            :key="alert.code"
            class="alert-banner"
            :class="`alert-${alert.severity}`"
            role="status"
          >
            <strong>{{ alert.title }}</strong>
            <span>{{ alert.detail }}</span>
          </div>
        </section>

        <!-- Forecast Probability Deltas -->
        <section class="panel-card" aria-label="Forecast probability comparison">
          <div class="section-head">
            <h2>Forecast Outcome Deltas</h2>
            <div v-if="diff.forecast_comparison.available" class="head-badges">
              <span
                class="meta-chip"
                :class="diff.forecast_comparison.modal_agreement ? 'chip-ok' : 'chip-warn'"
              >
                {{ diff.forecast_comparison.modal_agreement ? 'Modal Outcome Agrees' : 'Modal Outcome Flipped' }}
              </span>
              <span class="meta-chip">
                Max Δ {{ diff.forecast_comparison.max_abs_delta_pp.toFixed(1) }} pp
              </span>
            </div>
            <span v-else class="meta-chip">Evidence-Only / No Probabilities</span>
          </div>

          <div v-if="!diff.forecast_comparison.available" class="muted-note">
            At least one report ran in qualitative / evidence-only mode without synthesized probabilities, so numeric probability deltas are omitted.
          </div>

          <div v-else class="outcome-list">
            <div
              v-for="row in diff.forecast_comparison.outcomes"
              :key="row.key"
              class="outcome-row"
            >
              <div class="outcome-header">
                <span class="outcome-label">{{ row.label }}</span>
                <span class="delta-badge" :class="deltaClass(row.delta_pp)">
                  {{ formatSignedPp(row.delta_pp) }}
                </span>
              </div>
              <div class="bar-pair">
                <div class="bar-line">
                  <span class="bar-tag">A</span>
                  <div class="bar-track">
                    <div class="bar-fill fill-a" :style="{ width: `${Math.min(100, row.left_probability)}%` }"></div>
                  </div>
                  <span class="bar-val">{{ row.left_probability.toFixed(1) }}%</span>
                </div>
                <div class="bar-line">
                  <span class="bar-tag">B</span>
                  <div class="bar-track">
                    <div class="bar-fill fill-b" :style="{ width: `${Math.min(100, row.right_probability)}%` }"></div>
                  </div>
                  <span class="bar-val">{{ row.right_probability.toFixed(1) }}%</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- Stakeholder Stance Comparison -->
        <section class="panel-card" aria-label="Stakeholder stance comparison">
          <div class="section-head">
            <h2>Stakeholder Stance Shifts</h2>
            <div class="head-badges">
              <span class="meta-chip">{{ diff.stance_comparison.evaluated_count }} Evaluated</span>
              <span
                class="meta-chip"
                :class="diff.stance_comparison.flipped_count > 0 ? 'chip-warn' : 'chip-ok'"
              >
                {{ diff.stance_comparison.flipped_count }} Shifted
              </span>
            </div>
          </div>

          <p v-if="!diff.stance_comparison.stakeholders.length" class="muted-note">
            No named simulation stakeholder profiles were matched in both reports.
          </p>

          <div v-else class="stance-table-wrap">
            <table class="stance-table">
              <thead>
                <tr>
                  <th>Stakeholder</th>
                  <th>Report A Stance</th>
                  <th>Report B Stance</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in diff.stance_comparison.stakeholders"
                  :key="row.entity"
                  :class="{ 'row-flipped': row.flipped }"
                >
                  <td>
                    <div class="entity-name">{{ row.entity }}</div>
                    <div v-if="row.left_excerpt || row.right_excerpt" class="entity-excerpts">
                      <span v-if="row.left_excerpt"><strong>A:</strong> {{ row.left_excerpt }}</span>
                      <span v-if="row.right_excerpt"><strong>B:</strong> {{ row.right_excerpt }}</span>
                    </div>
                  </td>
                  <td>
                    <span class="stance-pill" :class="`stance-${row.left_stance}`">{{ row.left_stance }}</span>
                  </td>
                  <td>
                    <span class="stance-pill" :class="`stance-${row.right_stance}`">{{ row.right_stance }}</span>
                  </td>
                  <td>
                    <span class="status-pill" :class="row.flipped ? 'status-shift' : 'status-match'">
                      {{ row.flipped ? 'SHIFTED' : 'ALIGNED' }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- Grounding & Citation Overlap -->
        <section class="panel-card" aria-label="Grounding and citation overlap">
          <div class="section-head">
            <h2>Grounding &amp; Citation Overlap</h2>
            <div class="head-badges">
              <span class="meta-chip chip-accent">
                Jaccard {{ formatPercent(diff.grounding_comparison.citation_jaccard) }}
              </span>
              <span class="meta-chip">
                Shared {{ diff.grounding_comparison.shared_citations.length }}
              </span>
              <span class="meta-chip">
                A: {{ diff.grounding_comparison.left_citation_count }} · B: {{ diff.grounding_comparison.right_citation_count }}
              </span>
            </div>
          </div>

          <div class="cite-columns">
            <div class="cite-col">
              <h3>Shared Citations ({{ diff.grounding_comparison.shared_citations.length }})</h3>
              <div v-if="diff.grounding_comparison.shared_citations.length" class="chip-wrap">
                <span v-for="c in diff.grounding_comparison.shared_citations" :key="c" class="cite-chip chip-shared">
                  {{ c }}
                </span>
              </div>
              <p v-else class="muted-note">No shared citation IDs detected.</p>
            </div>
            <div class="cite-col">
              <h3>Report A Only ({{ diff.grounding_comparison.left_only_citations.length }})</h3>
              <div v-if="diff.grounding_comparison.left_only_citations.length" class="chip-wrap">
                <span v-for="c in diff.grounding_comparison.left_only_citations" :key="c" class="cite-chip">
                  {{ c }}
                </span>
              </div>
              <p v-else class="muted-note">None</p>
            </div>
            <div class="cite-col">
              <h3>Report B Only ({{ diff.grounding_comparison.right_only_citations.length }})</h3>
              <div v-if="diff.grounding_comparison.right_only_citations.length" class="chip-wrap">
                <span v-for="c in diff.grounding_comparison.right_only_citations" :key="c" class="cite-chip chip-b">
                  {{ c }}
                </span>
              </div>
              <p v-else class="muted-note">None</p>
            </div>
          </div>
        </section>

        <!-- Section & Theme Divergence -->
        <section class="panel-card" aria-label="Section and theme divergence">
          <div class="section-head">
            <h2>Outline &amp; Theme Divergence</h2>
            <span class="meta-chip">
              Lexical Overlap {{ formatPercent(diff.section_comparison.lexical_jaccard) }}
            </span>
          </div>

          <div class="theme-block">
            <h3>Shared Key Themes</h3>
            <div class="chip-wrap">
              <span v-for="term in diff.section_comparison.shared_themes" :key="term" class="cite-chip chip-shared">
                {{ term }}
              </span>
            </div>
          </div>

          <div class="outline-columns">
            <div>
              <h3>Report A Sections ({{ diff.section_comparison.left_sections.length }})</h3>
              <ul class="section-list">
                <li v-for="sec in diff.section_comparison.left_sections" :key="`l-${sec}`">{{ sec }}</li>
              </ul>
            </div>
            <div>
              <h3>Report B Sections ({{ diff.section_comparison.right_sections.length }})</h3>
              <ul class="section-list">
                <li v-for="sec in diff.section_comparison.right_sections" :key="`r-${sec}`">{{ sec }}</li>
              </ul>
            </div>
          </div>
        </section>
      </template>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  compareModels,
  getModelDiffCandidates,
  getModelDiffProviders,
  getReportProgress,
  runModelDiffComparison,
} from '../api/report'
import { subscribeProgressStream } from '../api/stream'
import { isDemoMode } from '../demo/demoConfig'

const route = useRoute()
const router = useRouter()
const staticDemoMode = isDemoMode()

const candidates = ref([])
const loadingCandidates = ref(false)
const loadError = ref('')

const leftId = ref('')
const rightId = ref('')
const comparing = ref(false)
const compareError = ref('')
const diff = ref(null)

// 1-Click Run Second Model state
const providers = ref([])
const showRunDrawer = ref(false)
const runProvider = ref('')
const runModel = ref('')
const runDepth = ref('fast')
const runMaxRequests = ref(15)
const runMaxSeconds = ref(240)
const runConfirmed = ref(false)
const runError = ref('')
const launchingRun = ref(false)
const activeRun = ref(null)
let runStreamUnsub = null
let runFallbackTimer = null
let isUnmounted = false

const activeProviderObj = computed(() => providers.value.find((p) => p.provider === runProvider.value) || null)
const activeProviderLabel = computed(() => activeProviderObj.value?.label || runProvider.value || 'provider')
const activeSuggestedModels = computed(() => activeProviderObj.value?.suggested_models || [])
const canLaunchComparison = computed(
  () =>
    Boolean(
      !launchingRun.value &&
      !activeRun.value &&
      leftId.value &&
      runProvider.value &&
      runModel.value.trim() &&
      runConfirmed.value
    )
)

const onProviderChange = () => {
  if (activeProviderObj.value?.default_model) {
    runModel.value = activeProviderObj.value.default_model
  }
}

const stopRunTracking = () => {
  if (runStreamUnsub) {
    const unsub = runStreamUnsub
    runStreamUnsub = null
    unsub()
  }
  if (runFallbackTimer) {
    clearInterval(runFallbackTimer)
    runFallbackTimer = null
  }
}

const refreshCandidates = async () => {
  const res = await getModelDiffCandidates({ limit: 100 })
  if (res?.success && res.data) {
    candidates.value = res.data.reports || []
  }
}

const handleRunSnapshot = async (snap, { deferTerminal = false } = {}) => {
  if (isUnmounted || !activeRun.value || !snap) return
  const status = String(snap.effective_status || snap.status || activeRun.value.status || 'generating').toLowerCase()
  const progress = Number.isFinite(Number(snap.progress)) ? Number(snap.progress) : activeRun.value.progress
  activeRun.value = {
    ...activeRun.value,
    status,
    progress,
    message: snap.message || activeRun.value.message,
  }
  if (deferTerminal) return
  if (status === 'completed' || status === 'needs_review') {
    const finishedReportId = activeRun.value.report_id
    stopRunTracking()
    activeRun.value = null
    showRunDrawer.value = false
    runConfirmed.value = false
    await refreshCandidates()
    rightId.value = finishedReportId
    if (canCompare.value) {
      await runCompare()
    }
  } else if (status === 'failed' || status === 'interrupted' || status === 'cancelled' || status === 'stopped') {
    stopRunTracking()
    runError.value = snap.message || snap.reason || `Comparison run ended with status: ${status}`
    activeRun.value = null
  }
}

const startRunFallbackPoll = (reportId) => {
  if (isUnmounted || runFallbackTimer) return () => {}
  const tick = async () => {
    try {
      const res = await getReportProgress(reportId)
      if (res?.success && res.data) {
        await handleRunSnapshot(res.data)
      }
    } catch {
      // ignore transient poll errors while task initializes
    }
  }
  tick()
  runFallbackTimer = setInterval(tick, 2000)
  return () => {
    if (runFallbackTimer) {
      clearInterval(runFallbackTimer)
      runFallbackTimer = null
    }
  }
}

const launchComparisonRun = async () => {
  if (!canLaunchComparison.value) return
  launchingRun.value = true
  stopRunTracking()
  runError.value = ''
  try {
    const res = await runModelDiffComparison({
      source_report_id: leftId.value,
      provider: runProvider.value,
      model: runModel.value.trim(),
      report_depth: runDepth.value,
      confirmed: true,
      max_requests: Math.max(3, Math.min(60, Number(runMaxRequests.value) || 15)),
      max_seconds: Math.max(30, Math.min(900, Number(runMaxSeconds.value) || 240)),
    })
    if (!res?.success || !res.data?.report_id) {
      runError.value = res?.error || 'Could not start comparison report.'
      return
    }
    const launched = res.data
    activeRun.value = {
      report_id: launched.report_id,
      provider: launched.provider,
      label: launched.label || launched.provider,
      model: launched.model,
      status: launched.status || 'pending',
      progress: 5,
      message: `Queued ${launched.label || launched.provider} (${launched.model})…`,
    }
    runStreamUnsub = subscribeProgressStream(`/api/stream/report/${encodeURIComponent(launched.report_id)}`, {
      onProgress: (snap) => handleRunSnapshot(snap, { deferTerminal: true }),
      onDone: (info) => {
        runStreamUnsub = null
        if (isUnmounted) return
        if (info?.reason === 'timeout') {
          startRunFallbackPoll(launched.report_id)
        } else if (info?.data) {
          handleRunSnapshot(info.data)
        } else if (activeRun.value) {
          handleRunSnapshot(activeRun.value)
        }
      },
      fallbackPoll: () => startRunFallbackPoll(launched.report_id),
    })
  } catch (err) {
    runError.value = err?.response?.data?.error || err?.message || 'Failed to launch comparison run.'
  } finally {
    launchingRun.value = false
  }
}

const canCompare = computed(() => Boolean(leftId.value && rightId.value && leftId.value !== rightId.value))

const hasRecordedModels = computed(() => {
  if (!diff.value) return false
  const lModel = diff.value.left?.llm_model
  const rModel = diff.value.right?.llm_model
  return Boolean(lModel && lModel !== 'unrecorded' && rModel && rModel !== 'unrecorded')
})

const isVerifiedCrossModel = computed(
  () => hasRecordedModels.value && !diff.value?.scope_match?.same_model
)

const modelComparisonLabel = computed(() => {
  if (!hasRecordedModels.value) return 'Run Comparison (Model Unrecorded)'
  return diff.value?.scope_match?.same_model ? 'Same Model Rerun' : 'Cross-Model Comparison'
})

const formatModelBadge = (side) => {
  const provider = side?.llm_provider && side.llm_provider !== 'unrecorded' ? side.llm_provider : ''
  const model = side?.llm_model && side.llm_model !== 'unrecorded' ? side.llm_model : ''
  if (provider && model) return `${provider} · ${model}`
  if (model) return model
  if (provider) return provider
  return 'Model unrecorded'
}

const truncateLabel = (text, maxLen = 38) => {
  const clean = String(text || '').trim()
  if (clean.length <= maxLen) return clean
  const slice = clean.slice(0, maxLen)
  const lastSpace = slice.lastIndexOf(' ')
  return `${(lastSpace >= 16 ? slice.slice(0, lastSpace) : slice).trimEnd()}…`
}

const formatCandidateOption = (item) => {
  const title = truncateLabel(item.title || item.report_id || '', 38)
  const badge = formatModelBadge(item)
  const parts = []
  if (badge !== 'Model unrecorded') parts.push(badge)
  if (item.quality_score != null) parts.push(`Q${item.quality_score}`)
  const suffix = parts.length ? ` [${parts.join(' · ')}]` : ''
  return `${title}${suffix} (${item.report_id})`
}

const formatBand = (band) => {
  if (band === 'high') return 'High Consensus'
  if (band === 'moderate') return 'Moderate Divergence'
  return 'High Model Sensitivity'
}

const formatNullable = (val, suffix = '') => (val == null ? '—' : `${val}${suffix}`)
const formatRuntime = (sec) => (sec == null ? '—' : `${Number(sec).toFixed(1)}s`)
const formatPercent = (ratio) => (ratio == null ? '—' : `${Math.round(Number(ratio) * 100)}%`)
const formatSignedPp = (delta) => `${delta > 0 ? '+' : ''}${Number(delta).toFixed(1)} pp`

const deltaClass = (delta) => {
  if (Math.abs(delta) >= 15) return 'delta-high'
  if (delta > 0) return 'delta-up'
  if (delta < 0) return 'delta-down'
  return 'delta-flat'
}

const syncQuery = () => {
  const query = {}
  if (leftId.value) query.left = leftId.value
  if (rightId.value) query.right = rightId.value
  router.replace({ name: 'ModelCompare', query }).catch(() => {})
}

const runCompare = async () => {
  if (!canCompare.value) return
  comparing.value = true
  compareError.value = ''
  syncQuery()
  try {
    const res = await compareModels(leftId.value, rightId.value)
    if (!res?.success || !res.data) {
      compareError.value = res?.error || 'Could not compare the selected reports.'
      diff.value = null
      return
    }
    diff.value = res.data
  } catch (err) {
    compareError.value = err?.response?.data?.error || err?.message || 'Comparison request failed.'
    diff.value = null
  } finally {
    comparing.value = false
  }
}

const swapReports = () => {
  if (!leftId.value || !rightId.value) return
  const prevLeft = leftId.value
  leftId.value = rightId.value
  rightId.value = prevLeft
  if (diff.value) {
    runCompare()
  }
}

const pickDefaultPair = (list, queryLeft, queryRight) => {
  const ids = new Set(list.map((c) => c.report_id))
  const chosenLeft = queryLeft && ids.has(queryLeft) ? queryLeft : ''
  const chosenRight = queryRight && ids.has(queryRight) && queryRight !== chosenLeft ? queryRight : ''

  if (chosenLeft && chosenRight) return [chosenLeft, chosenRight]
  if (chosenLeft) {
    const leftObj = list.find((c) => c.report_id === chosenLeft)
    const sameSimPeer = list.find(
      (c) => c.report_id !== chosenLeft && leftObj && c.simulation_id === leftObj.simulation_id
    )
    return [chosenLeft, sameSimPeer?.report_id || '']
  }

  // Prefer the newest pair from the same simulation (ideal for cross-model diff)
  const bySim = new Map()
  for (const item of list) {
    if (!item.simulation_id) continue
    const arr = bySim.get(item.simulation_id) || []
    arr.push(item)
    bySim.set(item.simulation_id, arr)
    if (arr.length >= 2) {
      return [arr[0].report_id, arr[1].report_id]
    }
  }
  if (list.length >= 2) {
    return [list[0].report_id, list[1].report_id]
  }
  return [list[0]?.report_id || '', '']
}

onMounted(async () => {
  loadingCandidates.value = true
  loadError.value = ''
  try {
    const res = await getModelDiffCandidates({ limit: 100 })
    if (!res?.success || !res.data) {
      loadError.value = res?.error || 'Failed to load completed reports.'
      return
    }
    candidates.value = res.data.reports || []
    const [initLeft, initRight] = pickDefaultPair(
      candidates.value,
      typeof route.query.left === 'string' ? route.query.left : '',
      typeof route.query.right === 'string' ? route.query.right : ''
    )
    leftId.value = initLeft
    rightId.value = initRight
    if (canCompare.value) {
      await runCompare()
    }
    if (!staticDemoMode && typeof getModelDiffProviders === 'function') {
      try {
        const provRes = await getModelDiffProviders()
        if (provRes?.success && provRes.data?.providers?.length) {
          providers.value = provRes.data.providers
          const leftObj = candidates.value.find((c) => c.report_id === leftId.value)
          const alternate = providers.value.find(
            (p) => leftObj && p.provider !== leftObj.llm_provider
          )
          const chosen = alternate || providers.value[0]
          runProvider.value = chosen.provider
          runModel.value = chosen.default_model
          if (route.query.run === '1' || (leftId.value && !rightId.value)) {
            showRunDrawer.value = true
          }
        }
      } catch {
        // Optional runner metadata; comparison still works without it
      }
    }
  } catch (err) {
    loadError.value = err?.response?.data?.error || err?.message || 'Failed to load completed reports.'
  } finally {
    loadingCandidates.value = false
  }
})

onUnmounted(() => {
  isUnmounted = true
  stopRunTracking()
})
</script>

<style scoped>
.model-compare {
  min-height: 100vh;
  background: #FAFAFA;
  color: #171717;
  font-family: 'Space Grotesk', 'Inter', system-ui, sans-serif;
}

.compare-header {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 28px;
  background: #FFFFFF;
  border-bottom: 1px solid #E5E7EB;
}

.header-left,
.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.brand-btn {
  border: none;
  background: transparent;
  font-weight: 800;
  font-size: 1rem;
  letter-spacing: -0.02em;
  color: #171717;
  cursor: pointer;
  padding: 0;
}

.divider { color: #9CA3AF; }
.page-title { font-weight: 600; font-size: 0.92rem; color: #374151; }

.compare-main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 24px 20px 64px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.picker-card,
.summary-card,
.panel-card {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 10px;
  padding: 20px;
}

.picker-grid {
  display: grid;
  grid-template-columns: 1fr auto 1fr auto;
  gap: 12px;
  align-items: end;
}

.picker-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  color: #6B7280;
}

.picker-field select {
  width: 100%;
  padding: 9px 12px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #FFFFFF;
  color: #171717;
  font-size: 0.88rem;
}

.swap-btn {
  height: 38px;
  width: 38px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #F9FAFB;
  cursor: pointer;
  font-size: 1rem;
}

.swap-btn:disabled { opacity: 0.4; cursor: not-allowed; }

.btn-primary {
  height: 38px;
  padding: 0 18px;
  border: none;
  border-radius: 6px;
  background: #171717;
  color: #FFFFFF;
  font-weight: 600;
  font-size: 0.85rem;
  cursor: pointer;
}

.btn-primary:hover:not(:disabled) { background: #FF4500; }
.btn-primary:disabled { opacity: 0.45; cursor: not-allowed; }

.btn-outline {
  padding: 7px 14px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #FFFFFF;
  color: #171717;
  font-size: 0.82rem;
  font-weight: 600;
  cursor: pointer;
}

.btn-outline:hover { border-color: #171717; }

.btn-accent {
  padding: 7px 14px;
  border: 1px solid #FF4500;
  border-radius: 6px;
  background: #FF4500;
  color: #FFFFFF;
  font-size: 0.82rem;
  font-weight: 600;
  cursor: pointer;
}

.btn-accent:hover { background: #E03E00; }

.runner-card {
  background: #FFFFFF;
  border: 1px solid #FED7AA;
  border-radius: 10px;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.runner-grid {
  display: grid;
  grid-template-columns: 1.2fr 1.6fr 1fr 0.8fr 0.8fr;
  gap: 12px;
}

.runner-grid input,
.runner-grid select {
  width: 100%;
  padding: 8px 10px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #FFFFFF;
  color: #171717;
  font-size: 0.86rem;
}

.confirm-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 0.84rem;
  color: #374151;
  cursor: pointer;
}

.runner-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.error-inline {
  font-size: 0.82rem;
  color: #B91C1C;
}

.run-progress-box {
  padding: 12px 14px;
  border-radius: 8px;
  background: #FFFBF7;
  border: 1px solid #FED7AA;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.run-progress-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 0.85rem;
}

.inline-warn {
  margin: 10px 0 0;
  font-size: 0.82rem;
  color: #B45309;
}

.state-box {
  padding: 28px 20px;
  text-align: center;
  background: #FFFFFF;
  border: 1px dashed #D1D5DB;
  border-radius: 10px;
  color: #4B5563;
  font-size: 0.9rem;
}

.state-box.error {
  color: #B91C1C;
  border-color: #FECACA;
  background: #FEF2F2;
}

.summary-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 14px;
  padding-bottom: 16px;
  border-bottom: 1px solid #F3F4F6;
  margin-bottom: 16px;
}

.consensus-gauge {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 10px 16px;
  border-radius: 8px;
  border: 1px solid #E5E7EB;
  background: #F9FAFB;
}

.consensus-gauge.band-high { background: #ECFDF5; border-color: #A7F3D0; color: #065F46; }
.consensus-gauge.band-moderate { background: #FFFBEB; border-color: #FDE68A; color: #92400E; }
.consensus-gauge.band-divergent { background: #FEF2F2; border-color: #FECACA; color: #991B1B; }

.gauge-score {
  font-family: 'JetBrains Mono', monospace;
  font-size: 1.75rem;
  font-weight: 800;
  line-height: 1;
}

.gauge-caption { font-size: 0.8rem; opacity: 0.85; }
.gauge-band {
  margin-left: 6px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
}

.scope-pills,
.head-badges,
.run-model-row,
.chip-wrap {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.meta-chip {
  padding: 3px 8px;
  border-radius: 4px;
  background: #F3F4F6;
  color: #374151;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  font-weight: 600;
}

.chip-accent { background: #FFF5EF; color: #C2410C; }
.chip-ok { background: #ECFDF5; color: #065F46; }
.chip-warn { background: #FEF2F2; color: #B91C1C; }

.side-cards {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.run-card {
  padding: 16px;
  border-radius: 8px;
  border: 1px solid #E5E7EB;
  background: #FAFAFA;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.run-right { border-color: #FED7AA; background: #FFFBF7; }

.run-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.side-badge {
  padding: 3px 10px;
  border-radius: 999px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  font-weight: 700;
}

.badge-a { background: #E5E7EB; color: #171717; }
.badge-b { background: #FFEDD5; color: #C2410C; }

.text-link {
  border: none;
  background: transparent;
  padding: 0;
  color: #171717;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.74rem;
  text-decoration: underline;
  cursor: pointer;
}

.run-title {
  margin: 0;
  font-size: 1rem;
  line-height: 1.35;
}

.model-pill {
  padding: 3px 8px;
  border-radius: 4px;
  background: #171717;
  color: #FFFFFF;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
}

.run-stats {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  margin: 4px 0 0;
  padding-top: 10px;
  border-top: 1px solid #E5E7EB;
}

.run-stats dt {
  font-size: 0.68rem;
  color: #6B7280;
  text-transform: uppercase;
  font-family: 'JetBrains Mono', monospace;
}

.run-stats dd {
  margin: 2px 0 0;
  font-weight: 700;
  font-size: 0.88rem;
  font-family: 'JetBrains Mono', monospace;
}

.alerts-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.alert-banner {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 12px 16px;
  border-radius: 8px;
  border-left: 4px solid #D1D5DB;
  background: #FFFFFF;
  font-size: 0.86rem;
}

.alert-warning {
  border-left-color: #FF4500;
  background: #FFF7ED;
  color: #7C2D12;
}

.alert-info {
  border-left-color: #4B5563;
  background: #F9FAFB;
  color: #374151;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}

.section-head h2 {
  margin: 0;
  font-size: 1.05rem;
}

.muted-note {
  margin: 0;
  font-size: 0.86rem;
  color: #4B5563;
  line-height: 1.5;
}

.outcome-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.outcome-row {
  padding: 12px 14px;
  border: 1px solid #F3F4F6;
  border-radius: 8px;
  background: #FAFAFA;
}

.outcome-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}

.outcome-label { font-weight: 600; font-size: 0.9rem; }

.delta-badge {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.74rem;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
}

.delta-high { background: #FEF2F2; color: #B91C1C; }
.delta-up { background: #ECFDF5; color: #065F46; }
.delta-down { background: #FFF7ED; color: #C2410C; }
.delta-flat { background: #F3F4F6; color: #4B5563; }

.bar-pair {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.bar-line {
  display: grid;
  grid-template-columns: 20px 1fr 56px;
  align-items: center;
  gap: 8px;
}

.bar-tag,
.bar-val {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.74rem;
  color: #4B5563;
}

.bar-val { text-align: right; font-weight: 700; color: #171717; }

.bar-track {
  height: 10px;
  background: #E5E7EB;
  border-radius: 999px;
  overflow: hidden;
}

.bar-fill { height: 100%; border-radius: 999px; transition: width 0.25s ease; }
.fill-a { background: #171717; }
.fill-b { background: #FF4500; }

.stance-table-wrap { overflow-x: auto; }

.stance-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.85rem;
}

.stance-table th,
.stance-table td {
  text-align: left;
  padding: 10px 12px;
  border-bottom: 1px solid #F3F4F6;
  vertical-align: top;
}

.stance-table th {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  text-transform: uppercase;
  color: #6B7280;
}

.row-flipped { background: #FFFBF7; }
.entity-name { font-weight: 700; margin-bottom: 4px; }

.entity-excerpts {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 0.76rem;
  color: #6B7280;
  line-height: 1.4;
}

.stance-pill,
.status-pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  font-weight: 700;
  text-transform: capitalize;
}

.stance-supportive { background: #ECFDF5; color: #065F46; }
.stance-cautious { background: #FFFBEB; color: #92400E; }
.stance-opposed { background: #FEF2F2; color: #B91C1C; }
.stance-neutral { background: #F3F4F6; color: #4B5563; }

.status-shift { background: #FFEDD5; color: #C2410C; text-transform: uppercase; }
.status-match { background: #ECFDF5; color: #065F46; text-transform: uppercase; }

.cite-columns {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}

.cite-col h3,
.theme-block h3,
.outline-columns h3 {
  margin: 0 0 8px;
  font-size: 0.8rem;
  font-family: 'JetBrains Mono', monospace;
  text-transform: uppercase;
  color: #4B5563;
}

.cite-chip {
  padding: 3px 8px;
  border-radius: 4px;
  background: #F3F4F6;
  color: #1F2937;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
}

.chip-shared { background: #ECFDF5; color: #065F46; }
.chip-b { background: #FFF5EF; color: #C2410C; }

.theme-block { margin-bottom: 16px; }

.outline-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.section-list {
  margin: 0;
  padding-left: 18px;
  font-size: 0.86rem;
  color: #374151;
  line-height: 1.65;
}

@media (max-width: 820px) {
  .picker-grid,
  .runner-grid { grid-template-columns: 1fr; }
  .side-cards,
  .cite-columns,
  .outline-columns { grid-template-columns: 1fr; }
  .run-stats { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
</style>
