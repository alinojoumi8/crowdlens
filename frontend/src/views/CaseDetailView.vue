<template>
  <div class="case-detail">
    <header class="app-header">
      <div class="brand" @click="router.push('/')">CrowdLens</div>
      <button class="link-btn" @click="router.push('/cases')">← Cases</button>
      <div class="spacer"></div>
      <button v-if="canCompare" class="btn-ghost" @click="goCompare">Compare versions</button>
      <button v-if="caseData" class="btn-accent open-outcome-btn" @click="openOutcomeModal">Record actual outcome</button>
      <button class="btn-primary" @click="showAdd = true">+ Add version</button>
    </header>

    <main class="content">
      <div v-if="loading" class="state-msg">Loading case…</div>
      <div v-else-if="error" class="state-msg error">{{ error }}</div>

      <template v-else-if="caseData">
        <div class="case-head">
          <h1>{{ caseData.name }}</h1>
          <p class="case-req">{{ caseData.simulation_requirement || 'No prediction goal set.' }}</p>
        </div>

        <div v-if="!versions.length" class="state-msg">
          No versions yet. Add a document batch to build the first version.
        </div>

        <div v-else class="version-timeline">
          <div v-for="v in versions" :key="v.version_id" class="version-row">
            <div class="version-badge mono">v{{ v.version_number }}</div>
            <div class="version-body">
              <div class="version-top">
                <span class="version-status" :class="statusClass(v.status)">{{ v.status }}</span>
                <span class="version-date mono">{{ formatDate(v.created_at) }}</span>
                <span v-if="v.documents?.length" class="version-docs">{{ v.documents.length }} doc(s)</span>
              </div>

              <div v-if="prediction(v)" class="version-prediction">
                <div class="pred-head">
                  <span class="pred-confidence">{{ prediction(v).confidence || '—' }} confidence</span>
                  <span v-if="prediction(v).pointEstimate !== null" class="pred-point mono">
                    est {{ prediction(v).pointEstimate }}
                  </span>
                </div>
                <div class="pred-bars">
                  <div v-for="p in prediction(v).top" :key="p.outcome" class="pred-bar-row">
                    <span class="pred-outcome">{{ p.outcome }}</span>
                    <span class="pred-pct mono">{{ p.pct }}%</span>
                  </div>
                </div>
              </div>
              <div v-else class="version-nopred">No prediction recorded for this version yet.</div>

              <div class="version-actions">
                <button v-if="v.project_id" class="mini-btn" @click="openProject(v.project_id)">Open project</button>
                <button v-if="v.report_ids?.length" class="mini-btn" @click="openReport(v.report_ids[v.report_ids.length - 1])">
                  View report
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Phase 4: Outcome Calibration & Postmortems -->
        <section class="calibration-section" aria-label="Outcome calibration and postmortems">
          <div class="cal-head">
            <div>
              <h2>Outcome Calibration &amp; Postmortem Ledger</h2>
              <p class="cal-sub">
                Record what actually happened 30, 60, or 90 days later to compute Brier calibration scores
                and attribute which personas predicted reality vs. which missing documents caused misses.
              </p>
            </div>
            <button type="button" class="btn-accent" @click="openOutcomeModal">+ Record outcome</button>
          </div>

          <div v-if="calibrationSummary?.total_scored_outcomes" class="cal-kpi-grid">
            <div class="cal-kpi">
              <span class="cal-kpi-label mono">MEAN BRIER SCORE</span>
              <span class="cal-kpi-value mono">{{ formatBrier(calibrationSummary.mean_brier_score) }}</span>
              <span class="cal-kpi-hint">0.000 = perfect · 0.250 = coin flip</span>
            </div>
            <div class="cal-kpi">
              <span class="cal-kpi-label mono">BRIER SKILL SCORE</span>
              <span class="cal-kpi-value mono" :class="(calibrationSummary.mean_brier_skill_score ?? 0) >= 0 ? 'ok' : 'danger'">
                {{ formatSkill(calibrationSummary.mean_brier_skill_score) }}
              </span>
              <span class="cal-kpi-hint">Positive beats uniform guessing</span>
            </div>
            <div class="cal-kpi">
              <span class="cal-kpi-label mono">TOP-OUTCOME HIT RATE</span>
              <span class="cal-kpi-value mono">{{ calibrationSummary.hit_rate_pct }}%</span>
            </div>
            <div class="cal-kpi">
              <span class="cal-kpi-label mono">RESOLVED OUTCOMES</span>
              <span class="cal-kpi-value mono">{{ calibrationSummary.total_recorded_outcomes }}</span>
            </div>
          </div>

          <div v-if="!recordedOutcomes.length" class="cal-empty">
            No actual outcomes recorded yet. When reality resolves (30 / 60 / 90 days later), log the outcome
            to grade forecast calibration and inspect persona/evidence attribution.
          </div>

          <div v-else class="outcome-list">
            <article v-for="rec in recordedOutcomes" :key="rec.outcome_id" class="outcome-card">
              <div class="outcome-top">
                <div class="outcome-badges">
                  <span class="horizon-pill mono">{{ (rec.horizon || '30d').toUpperCase() }}</span>
                  <span v-if="rec.version_number" class="ver-pill mono">v{{ rec.version_number }}</span>
                  <span
                    class="hit-pill mono"
                    :class="rec.scored ? (rec.metrics?.hit ? 'hit-ok' : 'hit-miss') : 'hit-unscored'"
                  >
                    {{ rec.scored ? (rec.metrics?.hit ? 'HIT' : 'MISS') : 'UNSCORED' }}
                  </span>
                  <span v-if="rec.scored" class="band-pill mono" :class="`band-${rec.metrics?.calibration_band}`">
                    BRIER {{ formatBrier(rec.metrics?.brier_score) }} · {{ (rec.metrics?.calibration_band || '').toUpperCase() }}
                  </span>
                </div>
                <span class="version-date mono">{{ formatDate(rec.observed_at || rec.recorded_at) }}</span>
              </div>

              <h3 class="outcome-title">{{ rec.metrics?.actual_outcome }}</h3>
              <p class="outcome-headline">{{ rec.postmortem?.headline }}</p>
              <p v-if="rec.observed_summary" class="outcome-observed">{{ rec.observed_summary }}</p>

              <div v-if="rec.scored" class="outcome-compare mono">
                <span>
                  Top forecast: <strong>{{ rec.metrics?.top_predicted_outcome }}</strong>
                  ({{ Math.round((rec.metrics?.top_predicted_probability || 0) * 100) }}%)
                </span>
                <span>
                  Assigned to actual: <strong>{{ Math.round((rec.metrics?.predicted_probability_for_actual || 0) * 100) }}%</strong>
                </span>
                <span v-if="rec.metrics?.numeric_abs_error !== undefined">
                  Numeric error: <strong>{{ rec.metrics.numeric_abs_error }}</strong>
                  (est {{ rec.metrics.point_estimate }} vs actual {{ rec.metrics.actual_numeric_value }})
                </span>
              </div>

              <div class="postmortem-grid">
                <div class="pm-col">
                  <h4>Personas Predicting Reality ({{ rec.postmortem?.aligned_personas?.length || 0 }})</h4>
                  <ul v-if="rec.postmortem?.aligned_personas?.length" class="pm-list">
                    <li v-for="(p, idx) in rec.postmortem.aligned_personas" :key="idx">
                      <strong>{{ p.name }}</strong> <span class="mono-sm">({{ p.stance }})</span>
                      <span v-if="p.rationale"> — {{ p.rationale }}</span>
                    </li>
                  </ul>
                  <p v-else class="pm-empty">No linked personas matched this direction.</p>
                </div>

                <div class="pm-col">
                  <h4>Assumptions That Missed ({{ rec.postmortem?.missed_personas?.length || 0 }})</h4>
                  <ul v-if="rec.postmortem?.missed_personas?.length" class="pm-list">
                    <li v-for="(p, idx) in rec.postmortem.missed_personas" :key="idx">
                      <strong>{{ p.name }}</strong> <span class="mono-sm">({{ p.stance }})</span>
                      <span v-if="p.rationale"> — {{ p.rationale }}</span>
                    </li>
                  </ul>
                  <p v-else class="pm-empty">No opposing persona assumptions recorded.</p>
                </div>
              </div>

              <div v-if="rec.postmortem?.root_cause_gaps?.length" class="pm-gaps">
                <h4>Missing Evidence &amp; Root-Cause Blind Spots</h4>
                <ul class="pm-list">
                  <li v-for="(gap, idx) in rec.postmortem.root_cause_gaps" :key="idx">{{ gap }}</li>
                </ul>
              </div>
            </article>
          </div>

          <p v-if="calibrationSummary?.honest_note" class="cal-note">{{ calibrationSummary.honest_note }}</p>
        </section>
      </template>
    </main>

    <!-- Record actual outcome modal -->
    <div v-if="showOutcomeModal" class="modal-overlay" @click.self="showOutcomeModal = false">
      <div class="modal modal-wide" role="dialog" aria-label="Record actual outcome">
        <h3>Record Actual Outcome</h3>
        <p class="modal-note">
          Log what actually occurred at your 30 / 60 / 90-day checkpoint. CrowdLens computes the Brier calibration
          score and attributes persona accuracy vs. missing document blind spots automatically.
        </p>

        <div class="modal-row-2">
          <label class="modal-field">
            <span>Case version</span>
            <select v-model="outcomeVersionId" @change="syncOutcomeChoiceFromVersion">
              <option v-for="v in versions" :key="v.version_id" :value="v.version_id">
                v{{ v.version_number }} ({{ v.status }}{{ prediction(v) ? ' · forecast' : '' }})
              </option>
              <option v-if="!versions.length" value="">No versions yet (unscored)</option>
            </select>
          </label>
          <label class="modal-field">
            <span>Horizon checkpoint</span>
            <select v-model="outcomeHorizon">
              <option value="30d">30 days (30d)</option>
              <option value="60d">60 days (60d)</option>
              <option value="90d">90 days (90d)</option>
              <option value="custom">Custom checkpoint</option>
            </select>
          </label>
        </div>

        <label v-if="availableForecastOutcomes.length" class="modal-field">
          <span>Actual outcome observed</span>
          <select v-model="selectedOutcomeOption">
            <option v-for="opt in availableForecastOutcomes" :key="opt.outcome" :value="opt.outcome">
              {{ opt.outcome }} (forecast {{ opt.pct }}%)
            </option>
            <option value="__custom__">Other / unpredicted outcome…</option>
          </select>
        </label>

        <label v-if="!availableForecastOutcomes.length || selectedOutcomeOption === '__custom__'" class="modal-field">
          <span>Actual outcome label</span>
          <input v-model="customOutcomeText" type="text" maxlength="240" placeholder="e.g., Proposal rejected in committee" />
        </label>

        <div class="modal-row-2">
          <label class="modal-field">
            <span>Outcome direction (for persona attribution)</span>
            <select v-model="outcomePolarity">
              <option value="auto">Auto-infer from outcome label</option>
              <option value="supportive">Supportive / favorable</option>
              <option value="opposing">Opposing / adverse</option>
              <option value="neutral">Neutral / mixed</option>
            </select>
          </label>
          <label class="modal-field">
            <span>Actual numeric value (optional)</span>
            <input v-model="outcomeNumericValue" type="number" step="any" placeholder="e.g., 13.5" />
          </label>
        </div>

        <label class="modal-field">
          <span>What actually happened (summary)</span>
          <textarea v-model="outcomeSummary" rows="2" maxlength="2000" placeholder="Short factual summary of the observed outcome…"></textarea>
        </label>

        <label class="modal-field">
          <span>Missing document / blind spot note (optional)</span>
          <textarea v-model="outcomeMissingNotes" rows="2" maxlength="2000" placeholder="Which missing document, competitor move, or assumption explains any forecast error?"></textarea>
        </label>

        <p v-if="outcomeError" class="modal-error" role="alert">{{ outcomeError }}</p>

        <div class="modal-actions">
          <button type="button" class="btn-ghost" @click="showOutcomeModal = false">Cancel</button>
          <button
            type="button"
            class="btn-accent submit-outcome-btn"
            :disabled="submittingOutcome || !resolvedActualOutcome"
            @click="submitOutcome"
          >
            {{ submittingOutcome ? 'Scoring…' : 'Save & Score Outcome' }}
          </button>
        </div>
      </div>
    </div>

    <!-- Add version modal -->
    <div v-if="showAdd" class="modal-overlay" @click.self="showAdd = false">
      <div class="modal">
        <h3>Add version to case</h3>
        <p class="modal-note">Upload a new document batch. It runs the full analyze &amp; build pipeline as version {{ versions.length + 1 }}.</p>
        <label class="modal-field">
          <span>Documents</span>
          <input type="file" multiple @change="onFiles" />
        </label>
        <label class="modal-field">
          <span>Prediction goal (optional override)</span>
          <textarea v-model="addRequirement" rows="2" :placeholder="caseData?.simulation_requirement || 'Prediction goal'"></textarea>
        </label>
        <WorkflowControls authorize :input-description="authorizationInput" :input-fingerprint="inputFingerprint" @authorized="workflowId = $event" />
        <div class="modal-actions">
          <button class="btn-ghost" @click="showAdd = false">Cancel</button>
          <button class="btn-primary" :disabled="!addFiles.length || !workflowId" @click="startAddVersion">Build version</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { getCase, getCaseCalibration, recordCaseOutcome } from '../api/graph'
import { setPendingUpload } from '../store/pendingUpload'
import WorkflowControls from '../components/WorkflowControls.vue'
import { workflowInputFingerprint } from '../utils/workflowInput'

const props = defineProps({ caseId: String })
const router = useRouter()

const caseData = ref(null)
const calibrationSummary = ref(null)
const recordedOutcomes = ref([])
const loading = ref(true)
const error = ref('')

// Record actual outcome modal state
const showOutcomeModal = ref(false)
const outcomeVersionId = ref('')
const outcomeHorizon = ref('30d')
const selectedOutcomeOption = ref('')
const customOutcomeText = ref('')
const outcomePolarity = ref('auto')
const outcomeNumericValue = ref('')
const outcomeSummary = ref('')
const outcomeMissingNotes = ref('')
const submittingOutcome = ref(false)
const outcomeError = ref('')

const showAdd = ref(false)
const addFiles = ref([])
const addRequirement = ref('')
const workflowId = ref(null), inputFingerprint = ref('')
const effectiveRequirement = computed(() => addRequirement.value.trim() || caseData.value?.simulation_requirement || '')
const authorizationInput = computed(() => addFiles.value.length && effectiveRequirement.value
  ? `${addFiles.value.map(file => `${file.name} (${file.size} bytes)`).join(', ')}; ${effectiveRequirement.value}`.slice(0,500) : '')
let inputGeneration = 0
watch([addFiles,effectiveRequirement],async () => {
  const token = ++inputGeneration
  workflowId.value = null; inputFingerprint.value = ''
  try {
    const fingerprint = await workflowInputFingerprint(addFiles.value,effectiveRequirement.value)
    if (token === inputGeneration) inputFingerprint.value = fingerprint
  } catch (exc) { if (token === inputGeneration) error.value = 'Could not fingerprint input: ' + exc.message }
},{deep:true})

const versions = computed(() => caseData.value?.versions || [])
const canCompare = computed(() => versions.value.filter(v => Boolean(prediction(v))).length >= 2)

const selectedOutcomeVersion = computed(() =>
  versions.value.find(v => v.version_id === outcomeVersionId.value) || null
)

const availableForecastOutcomes = computed(() => {
  const ver = selectedOutcomeVersion.value
  if (!ver) return []
  const pred = prediction(ver)
  if (!pred?.all?.length) return []
  return pred.all
})

const resolvedActualOutcome = computed(() => {
  if (availableForecastOutcomes.value.length && selectedOutcomeOption.value && selectedOutcomeOption.value !== '__custom__') {
    return selectedOutcomeOption.value.trim()
  }
  return customOutcomeText.value.trim()
})

const syncOutcomeChoiceFromVersion = () => {
  const opts = availableForecastOutcomes.value
  if (opts.length) {
    selectedOutcomeOption.value = opts[0].outcome
  } else {
    selectedOutcomeOption.value = '__custom__'
  }
}

const openOutcomeModal = () => {
  outcomeError.value = ''
  const withSnap = [...versions.value].reverse().find(v => Boolean(prediction(v)))
  const targetVer = withSnap || versions.value[versions.value.length - 1]
  outcomeVersionId.value = targetVer?.version_id || ''
  syncOutcomeChoiceFromVersion()
  showOutcomeModal.value = true
}

const loadCalibration = async () => {
  try {
    const res = await getCaseCalibration(props.caseId)
    if (res?.success && res.data) {
      calibrationSummary.value = res.data.summary || null
      recordedOutcomes.value = res.data.outcomes || []
    }
  } catch {
    // Keep case page usable even if calibration endpoint is absent
  }
}

const loadCase = async () => {
  loading.value = true
  error.value = ''
  try {
    const [caseRes, calRes] = await Promise.all([
      getCase(props.caseId),
      getCaseCalibration(props.caseId).catch(() => null),
    ])
    if (caseRes.success) {
      caseData.value = caseRes.data
      if (calRes?.success && calRes.data) {
        calibrationSummary.value = calRes.data.summary || null
        recordedOutcomes.value = calRes.data.outcomes || []
      } else if (Array.isArray(caseRes.data?.outcomes)) {
        recordedOutcomes.value = [...caseRes.data.outcomes].reverse()
      }
    } else {
      error.value = caseRes.error || 'Failed to load case'
    }
  } catch (err) {
    error.value = err.message || 'Failed to load case'
  } finally {
    loading.value = false
  }
}

const submitOutcome = async () => {
  if (!resolvedActualOutcome.value) return
  submittingOutcome.value = true
  outcomeError.value = ''
  try {
    const payload = {
      actual_outcome: resolvedActualOutcome.value,
      horizon: outcomeHorizon.value,
      version_id: outcomeVersionId.value || undefined,
      actual_polarity: outcomePolarity.value,
      observed_summary: outcomeSummary.value.trim(),
      missing_evidence_notes: outcomeMissingNotes.value.trim(),
    }
    if (outcomeNumericValue.value !== '' && outcomeNumericValue.value !== null) {
      payload.actual_numeric_value = Number(outcomeNumericValue.value)
    }
    const res = await recordCaseOutcome(props.caseId, payload)
    if (res?.success && res.data) {
      calibrationSummary.value = res.data.calibration || calibrationSummary.value
      recordedOutcomes.value = [res.data.outcome, ...recordedOutcomes.value]
      showOutcomeModal.value = false
      outcomeSummary.value = ''
      outcomeMissingNotes.value = ''
      customOutcomeText.value = ''
      outcomeNumericValue.value = ''
    } else {
      outcomeError.value = res?.error || 'Failed to record outcome'
    }
  } catch (err) {
    outcomeError.value = err?.response?.data?.error || err?.message || 'Failed to record outcome'
  } finally {
    submittingOutcome.value = false
  }
}

const formatBrier = (val) => (val === null || val === undefined ? '—' : Number(val).toFixed(3))
const formatSkill = (val) => {
  if (val === null || val === undefined) return '—'
  const n = Number(val)
  return `${n >= 0 ? '+' : ''}${n.toFixed(2)}`
}

// Latest non-empty prediction snapshot summarized for display, preferring the ordered
// `_meta.probabilities` list, falling back to the flat outcome→probability keys.
const extractSnapshotPrediction = (snap) => {
  if (!snap || typeof snap !== 'object') return null
  const meta = snap._meta || {}
  let rows = []
  if (Array.isArray(meta.probabilities) && meta.probabilities.length) {
    rows = meta.probabilities
      .filter(p => p && p.outcome !== undefined && Number.isFinite(Number(p.probability)))
      .map(p => ({ outcome: p.outcome, prob: Number(p.probability) }))
  } else {
    rows = Object.entries(snap)
      .filter(([k, val]) => !k.startsWith('_') && k !== 'confidence' && k !== 'point_estimate' && typeof val === 'number' && Number.isFinite(val))
      .map(([outcome, prob]) => ({ outcome, prob: Number(prob) }))
  }
  const hasPointEstimate = snap.point_estimate !== null
    && snap.point_estimate !== undefined
    && snap.point_estimate !== ''
    && Number.isFinite(Number(snap.point_estimate))
  if (rows.length === 0 && !hasPointEstimate) return null
  rows.sort((a, b) => b.prob - a.prob)
  return {
    confidence: snap.confidence,
    pointEstimate: hasPointEstimate ? Number(snap.point_estimate) : null,
    all: rows.map(r => ({ outcome: r.outcome, pct: Math.round(r.prob * 100) })),
    top: rows.slice(0, 3).map(r => ({ outcome: r.outcome, pct: Math.round(r.prob * 100) }))
  }
}

const prediction = (version) => {
  const snaps = Array.isArray(version?.prediction_snapshots) ? version.prediction_snapshots : []
  for (let i = snaps.length - 1; i >= 0; i -= 1) {
    const parsed = extractSnapshotPrediction(snaps[i])
    if (parsed) return parsed
  }
  return null
}

const goCompare = () => router.push({ name: 'CaseCompare', params: { caseId: props.caseId } })
const openProject = (projectId) => router.push({ name: 'Process', params: { projectId } })
const openReport = (reportId) => router.push({ name: 'Report', params: { reportId } })

const onFiles = (e) => { addFiles.value = Array.from(e.target.files || []) }

const startAddVersion = () => {
  if (!addFiles.value.length || !workflowId.value) return
  const requirement = addRequirement.value.trim() || caseData.value?.simulation_requirement || ''
  setPendingUpload(addFiles.value, requirement, [], props.caseId, workflowId.value)
  showAdd.value = false
  router.push({ name: 'Process', params: { projectId: 'new' } })
}

const statusClass = (status) => {
  if (status === 'reported') return 'reported'
  if (status === 'graph_completed' || status === 'built' || status === 'ready') return 'ready'
  if (status === 'failed') return 'failed'
  if (status === 'ontology_generated') return 'pending'
  return 'pending'
}
const formatDate = (iso) => {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
  } catch {
    return '—'
  }
}

onMounted(loadCase)
</script>

<style scoped>
.case-detail { min-height: 100vh; background: #FFF; font-family: 'Space Grotesk', 'Noto Sans SC', system-ui, sans-serif; color: #111; }
.app-header { min-height: 60px; border-bottom: 1px solid #EAEAEA; display: flex; align-items: center; flex-wrap: wrap; gap: 10px 14px; padding: 10px 24px; }
.brand { font-family: 'JetBrains Mono', monospace; font-weight: 800; font-size: 18px; letter-spacing: 1px; cursor: pointer; }
.link-btn { border: none; background: transparent; color: #6B7280; cursor: pointer; font-size: 13px; }
.spacer { flex: 1; }

.content { max-width: 900px; margin: 0 auto; padding: 32px 24px; }
.state-msg { color: #6B7280; font-size: 14px; padding: 24px 0; text-align: center; }
.state-msg.error { color: #B91C1C; }

.case-head h1 { margin: 0 0 8px; font-size: 24px; }
.case-req { margin: 0 0 28px; color: #6B7280; font-size: 14px; line-height: 1.55; }

.version-timeline { display: flex; flex-direction: column; gap: 14px; }
.version-row { display: flex; gap: 14px; }
.version-badge {
  flex: 0 0 auto; width: 40px; height: 40px; border-radius: 999px;
  display: flex; align-items: center; justify-content: center;
  background: #111; color: #FFF; font-size: 12px; font-weight: 800;
}
.version-body { flex: 1; border: 1px solid #E5E7EB; border-radius: 10px; padding: 14px 16px; }
.version-top { display: flex; align-items: center; gap: 12px; }
.version-status { font-size: 10px; font-weight: 700; text-transform: uppercase; padding: 2px 8px; border-radius: 999px; }
.version-status.reported { color: #065F46; background: #D1FAE5; }
.version-status.ready { color: #1E40AF; background: #DBEAFE; }
.version-status.failed { color: #991B1B; background: #FEE2E2; }
.version-status.pending { color: #92400E; background: #FEF3C7; }
.version-date { font-size: 12px; color: #9CA3AF; }
.version-docs { font-size: 12px; color: #6B7280; }

.version-prediction { margin-top: 12px; padding: 10px 12px; border: 1px solid #ECFDF5; background: #F0FDF4; border-radius: 8px; }
.pred-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 8px; }
.pred-confidence { font-size: 11px; font-weight: 700; text-transform: uppercase; color: #047857; }
.pred-point { font-size: 13px; font-weight: 700; color: #065F46; }
.pred-bars { display: flex; flex-direction: column; gap: 4px; }
.pred-bar-row { display: flex; justify-content: space-between; font-size: 12px; color: #374151; }
.pred-pct { font-weight: 700; color: #111; }

.version-nopred { margin-top: 12px; font-size: 12px; color: #9CA3AF; font-style: italic; }
.version-actions { margin-top: 12px; display: flex; gap: 8px; }
.mini-btn { padding: 5px 12px; border: 1px solid #D1D5DB; background: #FFF; border-radius: 6px; font-size: 12px; cursor: pointer; }
.mini-btn:hover { background: #F3F4F6; }

.btn-ghost { padding: 8px 16px; border: 1px solid #D1D5DB; background: #FFF; border-radius: 6px; cursor: pointer; font-size: 13px; }
.btn-accent { padding: 8px 16px; border: none; background: #FF4500; color: #FFF; border-radius: 6px; cursor: pointer; font-size: 13px; font-weight: 600; }
.btn-accent:disabled { opacity: 0.45; cursor: not-allowed; }
.btn-primary { padding: 8px 16px; border: none; background: #111; color: #FFF; border-radius: 6px; cursor: pointer; font-size: 13px; font-weight: 600; }
.btn-primary:disabled { opacity: 0.4; cursor: not-allowed; }

.calibration-section { margin-top: 36px; padding-top: 28px; border-top: 1px solid #E5E7EB; display: flex; flex-direction: column; gap: 16px; }
.cal-head { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.cal-head h2 { margin: 0 0 4px; font-size: 19px; }
.cal-sub { margin: 0; font-size: 13px; color: #6B7280; max-width: 640px; line-height: 1.5; }
.cal-kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.cal-kpi { border: 1px solid #E5E7EB; border-radius: 10px; padding: 12px 14px; background: #FAFAFA; display: flex; flex-direction: column; gap: 4px; }
.cal-kpi-label { font-size: 10px; font-weight: 700; color: #6B7280; }
.cal-kpi-value { font-size: 20px; font-weight: 700; color: #111; }
.cal-kpi-value.ok { color: #15803D; }
.cal-kpi-value.danger { color: #DC2626; }
.cal-kpi-hint { font-size: 11px; color: #6B7280; }
.cal-empty { padding: 16px; border: 1px dashed #D1D5DB; border-radius: 10px; font-size: 13px; color: #6B7280; background: #FAFAFA; }
.outcome-list { display: flex; flex-direction: column; gap: 14px; }
.outcome-card { border: 1px solid #E5E7EB; border-radius: 10px; padding: 16px 18px; background: #FFF; display: flex; flex-direction: column; gap: 10px; }
.outcome-top { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.outcome-badges { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.horizon-pill { padding: 2px 7px; border-radius: 4px; background: #111; color: #FFF; font-size: 10px; font-weight: 700; }
.ver-pill { padding: 2px 7px; border-radius: 4px; background: #F3F4F6; color: #374151; font-size: 10px; font-weight: 700; }
.hit-pill { padding: 2px 7px; border-radius: 4px; font-size: 10px; font-weight: 700; }
.hit-ok { background: #DCFCE7; color: #166534; }
.hit-miss { background: #FEE2E2; color: #991B1B; }
.hit-unscored { background: #F3F4F6; color: #4B5563; }
.band-pill { padding: 2px 7px; border-radius: 4px; font-size: 10px; font-weight: 700; background: #F3F4F6; color: #111; }
.band-excellent { background: #DCFCE7; color: #166534; }
.band-good { background: #DBEAFE; color: #1E40AF; }
.band-moderate { background: #FEF3C7; color: #92400E; }
.band-poor { background: #FEE2E2; color: #991B1B; }
.outcome-title { margin: 0; font-size: 16px; }
.outcome-headline { margin: 0; font-size: 13px; color: #1F2937; font-weight: 500; }
.outcome-observed { margin: 0; font-size: 13px; color: #4B5563; }
.outcome-compare { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; padding: 8px 10px; border-radius: 6px; background: #F9FAFB; color: #374151; }
.postmortem-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.pm-col { border: 1px solid #F3F4F6; border-radius: 8px; padding: 10px 12px; background: #FAFAFA; }
.pm-col h4, .pm-gaps h4 { margin: 0 0 6px; font-size: 12px; font-weight: 700; color: #374151; }
.pm-list { margin: 0; padding-left: 16px; font-size: 12px; color: #374151; display: flex; flex-direction: column; gap: 4px; }
.pm-empty { margin: 0; font-size: 12px; color: #9CA3AF; font-style: italic; }
.pm-gaps { border: 1px solid #FDBA74; border-radius: 8px; padding: 10px 12px; background: #FFF7ED; }
.mono-sm { font-family: 'JetBrains Mono', monospace; font-size: 11px; color: #6B7280; }
.cal-note { margin: 0; font-size: 12px; color: #6B7280; }

.modal-overlay { position: fixed; inset: 0; background: rgba(0,0,0,0.4); display: flex; align-items: center; justify-content: center; z-index: 100; padding: 16px; }
.modal { background: #FFF; border-radius: 12px; padding: 24px; width: 460px; max-width: 100%; max-height: 90vh; overflow-y: auto; }
.modal-wide { width: 560px; }
.modal-row-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.modal h3 { margin: 0 0 8px; font-size: 16px; }
.modal-note { margin: 0 0 16px; font-size: 12px; color: #6B7280; line-height: 1.5; }
.modal-field { display: flex; flex-direction: column; gap: 6px; margin-bottom: 14px; font-size: 12px; font-weight: 600; color: #374151; }
.modal-field input, .modal-field textarea, .modal-field select { width: 100%; box-sizing: border-box; padding: 9px 11px; border: 1px solid #D1D5DB; border-radius: 6px; font-size: 13px; font-family: inherit; background: #FFF; }
.modal-error { margin: 0 0 10px; font-size: 12px; color: #B91C1C; font-weight: 600; }
.modal-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 8px; }

@media (max-width: 720px) {
  .content { padding: 20px 14px; }
  .app-header { padding: 10px 14px; }
  .cal-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .postmortem-grid, .modal-row-2 { grid-template-columns: 1fr; }
}
</style>
