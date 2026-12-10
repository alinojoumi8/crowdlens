<template>
  <div class="cases-view">
    <header class="app-header">
      <div class="brand" @click="router.push('/')">CrowdLens</div>
      <div class="header-title">Cases</div>
      <button class="new-case-btn" @click="showCreate = true">+ New Case</button>
    </header>

    <main class="content">
      <!-- Workspace Calibration Ledger Banner -->
      <section v-if="ledgerSummary" class="ledger-card" aria-label="Workspace calibration ledger">
        <div class="ledger-head">
          <div>
            <h2>Calibration Ledger</h2>
            <p class="ledger-sub">{{ ledgerSummary.honest_note }}</p>
          </div>
          <span class="ledger-tag mono">
            {{ ledgerSummary.resolved_cases_count || 0 }}/{{ ledgerSummary.total_cases || cases.length }} CASES RESOLVED
          </span>
        </div>

        <div v-if="ledgerSummary.total_scored_outcomes" class="ledger-body">
          <div class="ledger-kpis">
            <div class="ledger-kpi">
              <span class="kpi-lbl mono">MEAN BRIER</span>
              <span class="kpi-val mono">{{ Number(ledgerSummary.mean_brier_score).toFixed(3) }}</span>
            </div>
            <div class="ledger-kpi">
              <span class="kpi-lbl mono">SKILL SCORE</span>
              <span class="kpi-val mono" :class="(ledgerSummary.mean_brier_skill_score ?? 0) >= 0 ? 'ok' : 'danger'">
                {{ (ledgerSummary.mean_brier_skill_score ?? 0) >= 0 ? '+' : '' }}{{ Number(ledgerSummary.mean_brier_skill_score ?? 0).toFixed(2) }}
              </span>
            </div>
            <div class="ledger-kpi">
              <span class="kpi-lbl mono">HIT RATE</span>
              <span class="kpi-val mono">{{ ledgerSummary.hit_rate_pct }}%</span>
            </div>
            <div class="ledger-kpi">
              <span class="kpi-lbl mono">SCORED OUTCOMES</span>
              <span class="kpi-val mono">{{ ledgerSummary.total_scored_outcomes }}</span>
            </div>
          </div>

          <div class="ledger-visuals">
            <div class="reliability-box">
              <div class="box-title mono">RELIABILITY DIAGRAM (PREDICTED VS. OBSERVED)</div>
              <svg class="reliability-svg" viewBox="0 0 280 150" role="img" aria-label="Calibration reliability diagram">
                <line x1="34" y1="126" x2="254" y2="16" stroke="#D1D5DB" stroke-dasharray="4 3" stroke-width="1.5" />
                <line x1="34" y1="126" x2="254" y2="126" stroke="#E5E7EB" />
                <line x1="34" y1="16" x2="34" y2="126" stroke="#E5E7EB" />
                <text x="6" y="20" class="rel-axis">100%</text>
                <text x="16" y="130" class="rel-axis">0%</text>
                <text x="234" y="142" class="rel-axis">100%</text>
                <polyline
                  v-if="reliabilityLine"
                  :points="reliabilityLine"
                  fill="none"
                  stroke="#FF4500"
                  stroke-width="2"
                />
                <circle
                  v-for="pt in reliabilityPoints"
                  :key="pt.label"
                  :cx="pt.x"
                  :cy="pt.y"
                  r="4.5"
                  fill="#FF4500"
                  stroke="#FFF"
                  stroke-width="1.5"
                />
              </svg>
            </div>

            <div class="gaps-box">
              <div class="box-title mono">RECURRING BLIND SPOTS ON MISSES</div>
              <ul v-if="ledgerSummary.top_recurring_blind_spots?.length" class="gaps-list">
                <li v-for="(g, i) in ledgerSummary.top_recurring_blind_spots" :key="i">
                  <span>{{ g.title }}</span>
                  <span class="gap-cnt mono">{{ g.miss_count }}×</span>
                </li>
              </ul>
              <p v-else class="gaps-empty">No missed forecasts attributed to recurring blind spots yet.</p>
            </div>
          </div>
        </div>
      </section>

      <div v-if="loading" class="state-msg">Loading cases…</div>
      <div v-else-if="error" class="state-msg error">{{ error }}</div>
      <div v-else-if="!cases.length" class="state-msg">
        No cases yet. Create one to track predictions across document versions.
      </div>

      <div v-else class="case-grid">
        <div
          v-for="c in cases"
          :key="c.case_id"
          class="case-card"
          @click="openCase(c.case_id)"
        >
          <div class="case-card-head">
            <span class="case-name">{{ c.name }}</span>
            <span class="case-versions mono">v{{ c.versions?.length || 0 }}</span>
          </div>
          <p class="case-req">{{ c.simulation_requirement || 'No requirement set.' }}</p>
          <div class="case-card-foot">
            <div class="case-foot-left">
              <span class="case-status" :class="statusClass(c.latest_version?.status)">
                {{ c.latest_version?.status || 'empty' }}
              </span>
              <span v-if="latestBrier(c) !== null" class="case-brier mono">
                Brier {{ latestBrier(c).toFixed(3) }}
              </span>
            </div>
            <span class="case-date mono">{{ formatDate(c.updated_at) }}</span>
          </div>
        </div>
      </div>
    </main>

    <!-- Create case modal -->
    <div v-if="showCreate" class="modal-overlay" @click.self="showCreate = false">
      <div class="modal">
        <h3>New Case</h3>
        <label class="modal-field">
          <span>Case name</span>
          <input v-model="newName" placeholder="e.g. Smith v Jones" />
        </label>
        <label class="modal-field">
          <span>Prediction goal</span>
          <textarea v-model="newRequirement" rows="3" placeholder="What outcome should the case predict?"></textarea>
        </label>
        <div v-if="createError" class="state-msg error">{{ createError }}</div>
        <div class="modal-actions">
          <button class="btn-ghost" @click="showCreate = false">Cancel</button>
          <button class="btn-primary" :disabled="creating || !newName.trim()" @click="createNewCase">
            {{ creating ? 'Creating…' : 'Create' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { listCases, createCase, getCalibrationLedger } from '../api/graph'

const router = useRouter()

const cases = ref([])
const ledgerSummary = ref(null)
const loading = ref(true)
const error = ref('')

const showCreate = ref(false)
const newName = ref('')
const newRequirement = ref('')
const creating = ref(false)
const createError = ref('')

const loadCases = async () => {
  loading.value = true
  error.value = ''
  try {
    const [res, ledgerRes] = await Promise.all([
      listCases(100),
      getCalibrationLedger(200).catch(() => null),
    ])
    if (res.success) {
      cases.value = res.data?.cases || res.data || []
    } else {
      error.value = res.error || 'Failed to load cases'
    }
    if (ledgerRes?.success && ledgerRes.data?.summary) {
      ledgerSummary.value = ledgerRes.data.summary
    }
  } catch (err) {
    error.value = err.message || 'Failed to load cases'
  } finally {
    loading.value = false
  }
}

const latestBrier = (c) => {
  const outcomes = Array.isArray(c?.outcomes) ? c.outcomes : []
  for (let i = outcomes.length - 1; i >= 0; i -= 1) {
    const score = outcomes[i]?.metrics?.brier_score
    if (typeof score === 'number') return score
  }
  return null
}

const reliabilityPoints = computed(() => {
  const buckets = ledgerSummary.value?.calibration_buckets || []
  return buckets
    .filter((b) => b.count > 0 && b.mean_predicted_pct !== null && b.observed_rate_pct !== null)
    .map((b) => ({
      label: b.label,
      x: Math.round(34 + (Number(b.mean_predicted_pct) / 100) * 220),
      y: Math.round(126 - (Number(b.observed_rate_pct) / 100) * 110),
    }))
})

const reliabilityLine = computed(() =>
  reliabilityPoints.value.map((p) => `${p.x},${p.y}`).join(' ')
)

const openCase = (caseId) => {
  router.push({ name: 'CaseDetail', params: { caseId } })
}

const createNewCase = async () => {
  creating.value = true
  createError.value = ''
  try {
    const res = await createCase({
      name: newName.value.trim(),
      simulation_requirement: newRequirement.value.trim()
    })
    if (res.success && res.data?.case_id) {
      showCreate.value = false
      router.push({ name: 'CaseDetail', params: { caseId: res.data.case_id } })
    } else {
      createError.value = res.error || 'Failed to create case'
    }
  } catch (err) {
    createError.value = err.message || 'Failed to create case'
  } finally {
    creating.value = false
  }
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
    return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
  } catch {
    return '—'
  }
}

onMounted(loadCases)
</script>

<style scoped>
.cases-view {
  min-height: 100vh;
  background: #FFF;
  font-family: 'Space Grotesk', 'Noto Sans SC', system-ui, sans-serif;
  color: #111;
}
.app-header {
  height: 60px;
  border-bottom: 1px solid #EAEAEA;
  display: flex;
  align-items: center;
  gap: 20px;
  padding: 0 24px;
}
.brand { font-family: 'JetBrains Mono', monospace; font-weight: 800; font-size: 18px; letter-spacing: 1px; cursor: pointer; }
.header-title { font-weight: 700; color: #333; flex: 1; }
.new-case-btn {
  padding: 8px 16px; border: none; background: #111; color: #FFF;
  border-radius: 6px; font-size: 13px; font-weight: 600; cursor: pointer;
}
.new-case-btn:hover { background: #333; }

.content { max-width: 1100px; margin: 0 auto; padding: 32px 24px; }
.ledger-card { border: 1px solid #E5E7EB; border-radius: 12px; padding: 18px 20px; background: #FAFAFA; margin-bottom: 24px; display: flex; flex-direction: column; gap: 14px; }
.ledger-head { display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 10px; }
.ledger-head h2 { margin: 0 0 4px; font-size: 17px; }
.ledger-sub { margin: 0; font-size: 12px; color: #6B7280; max-width: 660px; }
.ledger-tag { padding: 3px 8px; border-radius: 5px; background: #111; color: #FFF; font-size: 10px; font-weight: 700; }
.ledger-body { display: flex; flex-direction: column; gap: 14px; }
.ledger-kpis { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.ledger-kpi { background: #FFF; border: 1px solid #E5E7EB; border-radius: 8px; padding: 10px 12px; display: flex; flex-direction: column; gap: 3px; }
.kpi-lbl { font-size: 10px; font-weight: 700; color: #6B7280; }
.kpi-val { font-size: 19px; font-weight: 700; color: #111; }
.kpi-val.ok { color: #15803D; }
.kpi-val.danger { color: #DC2626; }
.ledger-visuals { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
.reliability-box, .gaps-box { background: #FFF; border: 1px solid #E5E7EB; border-radius: 8px; padding: 12px 14px; }
.box-title { font-size: 10px; font-weight: 700; color: #6B7280; margin-bottom: 8px; }
.reliability-svg { width: 100%; max-width: 280px; height: auto; display: block; }
.rel-axis { font-family: 'JetBrains Mono', monospace; font-size: 9px; fill: #6B7280; }
.gaps-list { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 6px; font-size: 12px; }
.gaps-list li { display: flex; justify-content: space-between; gap: 8px; padding-bottom: 5px; border-bottom: 1px solid #F3F4F6; }
.gap-cnt { font-weight: 700; color: #C2410C; }
.gaps-empty { margin: 0; font-size: 12px; color: #6B7280; }
.case-foot-left { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.case-brier { font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 4px; background: #FFF1EB; color: #C2410C; }
@media (max-width: 720px) {
  .content { padding: 20px 14px; }
  .ledger-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .ledger-visuals { grid-template-columns: 1fr; }
}
.state-msg { color: #6B7280; font-size: 14px; padding: 24px 0; text-align: center; }
.state-msg.error { color: #B91C1C; }

.case-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 16px; }
.case-card {
  border: 1px solid #E5E7EB; border-radius: 10px; padding: 16px;
  cursor: pointer; transition: box-shadow 0.15s ease, border-color 0.15s ease; background: #FFF;
}
.case-card:hover { border-color: #111; box-shadow: 0 4px 16px rgba(0,0,0,0.06); }
.case-card-head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
.case-name { font-weight: 700; font-size: 15px; color: #111; }
.case-versions { font-size: 12px; font-weight: 700; color: #6B7280; }
.case-req {
  margin: 10px 0 14px; font-size: 12px; color: #6B7280; line-height: 1.5;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.case-card-foot { display: flex; justify-content: space-between; align-items: center; }
.case-status { font-size: 10px; font-weight: 700; text-transform: uppercase; padding: 2px 8px; border-radius: 999px; }
.case-status.reported { color: #065F46; background: #D1FAE5; }
.case-status.ready { color: #1E40AF; background: #DBEAFE; }
.case-status.failed { color: #991B1B; background: #FEE2E2; }
.case-status.pending { color: #92400E; background: #FEF3C7; }
.case-date { font-size: 11px; color: #9CA3AF; }

.modal-overlay {
  position: fixed; inset: 0; background: rgba(0,0,0,0.4);
  display: flex; align-items: center; justify-content: center; z-index: 100;
}
.modal { background: #FFF; border-radius: 12px; padding: 24px; width: 420px; max-width: 90vw; }
.modal h3 { margin: 0 0 16px; font-size: 16px; }
.modal-field { display: flex; flex-direction: column; gap: 6px; margin-bottom: 14px; font-size: 12px; font-weight: 600; color: #374151; }
.modal-field input, .modal-field textarea {
  padding: 9px 11px; border: 1px solid #D1D5DB; border-radius: 6px; font-size: 13px; font-family: inherit;
}
.modal-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 8px; }
.btn-ghost { padding: 9px 16px; border: 1px solid #D1D5DB; background: #FFF; border-radius: 6px; cursor: pointer; font-size: 13px; }
.btn-primary { padding: 9px 16px; border: none; background: #111; color: #FFF; border-radius: 6px; cursor: pointer; font-size: 13px; font-weight: 600; }
.btn-primary:disabled { opacity: 0.4; cursor: not-allowed; }
</style>
