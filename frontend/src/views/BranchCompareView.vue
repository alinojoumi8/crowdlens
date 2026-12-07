<template>
  <div class="branch-compare">
    <header class="compare-header">
      <div class="header-left">
        <button type="button" class="brand-btn" @click="router.push('/')">CrowdLens</button>
        <span class="divider">/</span>
        <span class="page-title">Counterfactual Branch Diff</span>
      </div>
      <div class="header-right">
        <button type="button" class="btn-outline" @click="router.push('/')">← Home</button>
        <button
          v-if="!staticDemoMode && activeForkSourceId"
          type="button"
          class="btn-accent"
          @click="showForkDrawer = !showForkDrawer"
        >
          {{ showForkDrawer ? 'Hide Fork Form' : 'Fork & Inject Event' }}
        </button>
      </div>
    </header>

    <main class="compare-main">
      <!-- Branch Picker Bar -->
      <section class="picker-card" aria-label="Branch selection">
        <div class="picker-grid">
          <label class="picker-field">
            <span class="field-label">Branch A (Baseline)</span>
            <select v-model="baselineId" aria-label="Branch A Baseline">
              <option value="" disabled>Select baseline simulation…</option>
              <option v-for="sim in availableSims" :key="sim.simulation_id" :value="sim.simulation_id">
                {{ formatSimOption(sim) }}
              </option>
            </select>
          </label>

          <button
            type="button"
            class="swap-btn"
            title="Swap Branch A and Branch B"
            :disabled="!baselineId || !branchId"
            @click="swapBranches"
          >
            ⇄
          </button>

          <label class="picker-field">
            <span class="field-label">Branch B (Counterfactual)</span>
            <select v-model="branchId" aria-label="Branch B Counterfactual">
              <option value="" disabled>Select branch to compare…</option>
              <option v-for="sim in availableSims" :key="sim.simulation_id" :value="sim.simulation_id">
                {{ formatSimOption(sim) }}
              </option>
            </select>
          </label>

          <button
            type="button"
            class="btn-primary compare-submit"
            :disabled="!canCompare || comparing"
            @click="runCompare"
          >
            {{ comparing ? 'Comparing…' : 'Compare Branches' }}
          </button>
        </div>

        <p v-if="baselineId && branchId && baselineId === branchId" class="inline-warn" role="status">
          Pick two different simulations to compare Branch A against Branch B.
        </p>
      </section>

      <!-- Inline Fork & Inject Event Drawer -->
      <section v-if="showForkDrawer && !staticDemoMode" class="fork-card" aria-label="Fork counterfactual branch">
        <div class="section-head">
          <h2>Fork &amp; Inject Counterfactual Event</h2>
          <span class="mono-tag">Source: {{ activeForkSourceId }}</span>
        </div>
        <p class="muted-note">
          Creates a new simulation branch keeping exact persona identities, profiles, and base graph memory intact,
          while injecting your policy change or shock at Round 0 or a scheduled round.
        </p>
        <div class="fork-form-grid">
          <label class="picker-field">
            <span class="field-label">Branch label</span>
            <input
              v-model="forkLabel"
              type="text"
              maxlength="120"
              placeholder="e.g., Add 2-year legacy price lock"
            />
          </label>
          <label class="picker-field round-field">
            <span class="field-label">Inject at round</span>
            <input
              v-model.number="forkTriggerRound"
              type="number"
              min="0"
              max="1000"
            />
            <span class="field-hint">{{ forkTriggerRound === 0 ? 'Round 0 = immediate opening event' : `Scheduled at round ${forkTriggerRound}` }}</span>
          </label>
        </div>
        <label class="picker-field full-width">
          <span class="field-label">Counterfactual policy change / injected event</span>
          <textarea
            v-model="forkEventText"
            rows="3"
            maxlength="2000"
            placeholder="Describe the concrete intervention or shock (e.g., City waives morning delivery tolls and funds 15% more express buses)."
          ></textarea>
        </label>
        <div class="fork-actions">
          <button
            type="button"
            class="btn-primary"
            :disabled="forking || !forkLabel.trim() || !forkEventText.trim()"
            @click="submitFork"
          >
            {{ forking ? 'Creating branch…' : 'Create Counterfactual Branch' }}
          </button>
          <span v-if="forkError" class="error-inline" role="alert">{{ forkError }}</span>
        </div>
        <div v-if="createdFork" class="fork-success" role="status">
          <span>
            Created branch <strong>{{ createdFork.branch_metadata?.branch_label }}</strong>
            (<code>{{ createdFork.simulation_id }}</code>, ready to run with {{ createdFork.copied_profiles?.length || 0 }} copied profile files).
          </span>
          <div class="fork-success-actions">
            <button
              type="button"
              class="btn-accent-sm"
              @click="router.push({ name: 'SimulationRun', params: { simulationId: createdFork.simulation_id } })"
            >
              Run Fork (Step 3)
            </button>
            <button
              type="button"
              class="btn-outline-sm"
              @click="compareWithCreatedFork"
            >
              Compare vs. Baseline
            </button>
          </div>
        </div>
      </section>

      <!-- Loading / Errors -->
      <div v-if="loadingList" class="state-box">Loading available simulations…</div>
      <div v-else-if="loadError" class="state-box error" role="alert">{{ loadError }}</div>
      <div v-else-if="compareError" class="state-box error" role="alert">{{ compareError }}</div>

      <!-- Diff Results -->
      <template v-if="diff">
        <!-- Intervention Summary Banner -->
        <section class="intervention-card">
          <div class="intervention-head">
            <div class="branch-pill-pair">
              <span class="branch-badge badge-a">A · {{ diff.baseline.label }}</span>
              <span class="arrow-sep">→</span>
              <span class="branch-badge badge-b">B · {{ diff.branch.label }}</span>
            </div>
            <div class="intervention-tags">
              <span v-if="diff.intervention.is_direct_fork" class="meta-chip chip-accent">Direct Fork</span>
              <span v-if="diff.intervention.same_graph" class="meta-chip">Shared Graph Memory</span>
              <span v-if="diff.intervention.trigger_round !== null && diff.intervention.trigger_round !== undefined" class="meta-chip">
                Round {{ diff.intervention.trigger_round }}
              </span>
            </div>
          </div>

          <div v-if="diff.intervention.injected_event" class="injected-box">
            <span class="injected-label">Injected Counterfactual Event</span>
            <p class="injected-text">{{ diff.intervention.injected_event }}</p>
          </div>
          <p v-else class="muted-note">
            Comparing two saved runs without a recorded fork intervention event.
          </p>

          <div class="branch-links">
            <button
              type="button"
              class="text-link"
              @click="router.push({ name: 'SimulationRun', params: { simulationId: diff.baseline.simulation_id } })"
            >
              Open Branch A Run ({{ diff.baseline.status }}, round {{ diff.baseline.current_round }})
            </button>
            <button
              v-if="diff.baseline.report_id"
              type="button"
              class="text-link"
              @click="router.push({ name: 'Report', params: { reportId: diff.baseline.report_id } })"
            >
              Branch A Report
            </button>
            <button
              type="button"
              class="text-link"
              @click="router.push({ name: 'SimulationRun', params: { simulationId: diff.branch.simulation_id } })"
            >
              Open Branch B Run ({{ diff.branch.status }}, round {{ diff.branch.current_round }})
            </button>
            <button
              v-if="diff.branch.report_id"
              type="button"
              class="text-link"
              @click="router.push({ name: 'Report', params: { reportId: diff.branch.report_id } })"
            >
              Branch B Report
            </button>
          </div>
        </section>

        <!-- Summary KPI Strip -->
        <section class="kpi-grid" aria-label="Comparison summary metrics">
          <div class="kpi-card">
            <span class="kpi-label">Stakeholders Flipped</span>
            <span class="kpi-value">{{ diff.stance_summary.flipped_count }} <small>/ {{ diff.stance_summary.total_stakeholders }}</small></span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Net Support Shift</span>
            <span class="kpi-value" :class="deltaTone(diff.stance_summary.net_support_delta)">
              {{ signedInt(diff.stance_summary.net_support_delta) }}
            </span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Objections Resolved</span>
            <span class="kpi-value tone-pos">{{ diff.objection_diff.counts.resolved }}</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">New Risks Emerged</span>
            <span class="kpi-value" :class="diff.objection_diff.counts.new_risks > 0 ? 'tone-neg' : ''">
              {{ diff.objection_diff.counts.new_risks }}
            </span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">Model Actions (A → B)</span>
            <span class="kpi-value">{{ diff.activity_diff.baseline_model_actions }} → {{ diff.activity_diff.branch_model_actions }}</span>
            <span class="kpi-sub">
              Seed inputs kept separate: {{ diff.activity_diff.baseline_seed_inputs }} / {{ diff.activity_diff.branch_seed_inputs }}
            </span>
          </div>
        </section>

        <!-- Forecast Delta Section -->
        <section class="panel-card">
          <div class="section-head">
            <h2>Forecast Outcome Delta</h2>
            <span class="mono-tag">{{ diff.forecast_diff.available ? 'Report forecasts compared' : 'No paired forecast yet' }}</span>
          </div>
          <p v-if="!diff.forecast_diff.available" class="muted-note">
            Forecast delta is unavailable until both Branch A ({{ diff.forecast_diff.baseline_status }}) and
            Branch B ({{ diff.forecast_diff.branch_status }}) have completed non-evidence-only reports with numerical outcomes.
          </p>
          <div v-else class="table-wrap">
            <table class="diff-table">
              <thead>
                <tr>
                  <th>Outcome Metric</th>
                  <th class="num">Branch A</th>
                  <th class="num">Branch B</th>
                  <th class="num">Δ Shift</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in diff.forecast_diff.rows" :key="row.metric">
                  <td>{{ row.metric }}</td>
                  <td class="num mono">{{ formatMetric(row.metric, row.baseline) }}</td>
                  <td class="num mono">{{ formatMetric(row.metric, row.branch) }}</td>
                  <td class="num mono" :class="deltaTone(row.delta)">{{ formatMetricDelta(row.metric, row.delta) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- Stakeholder Stance Shifts -->
        <section class="panel-card">
          <div class="section-head">
            <h2>Stakeholder Stance Shifts</h2>
            <div class="filter-pills" role="group" aria-label="Filter stakeholders">
              <button
                type="button"
                class="filter-btn"
                :class="{ active: stanceFilter === 'all' }"
                @click="stanceFilter = 'all'"
              >
                All ({{ diff.stance_shifts.length }})
              </button>
              <button
                type="button"
                class="filter-btn"
                :class="{ active: stanceFilter === 'flipped' }"
                @click="stanceFilter = 'flipped'"
              >
                Flipped only ({{ diff.stance_summary.flipped_count }})
              </button>
            </div>
          </div>

          <p v-if="!filteredStances.length" class="muted-note">
            No stakeholders match the selected filter.
          </p>

          <div v-else class="stance-list">
            <article
              v-for="row in filteredStances"
              :key="row.stakeholder"
              class="stance-row"
              :class="{ 'is-flipped': row.flipped }"
            >
              <div class="stance-row-top">
                <div class="stakeholder-id">
                  <strong>{{ row.stakeholder }}</strong>
                  <span class="entity-chip">{{ row.entity_type }}</span>
                </div>
                <div class="stance-transition">
                  <span class="stance-pill" :class="`stance-${row.baseline_stance}`">{{ row.baseline_stance }}</span>
                  <span class="arrow-sep">→</span>
                  <span class="stance-pill" :class="`stance-${row.branch_stance}`">{{ row.branch_stance }}</span>
                  <span class="mono delta-badge" :class="deltaTone(row.sentiment_delta)">
                    {{ signedFloat(row.sentiment_delta) }}
                  </span>
                </div>
              </div>

              <div class="evidence-meta">
                <span>A evidence: {{ formatSource(row.baseline_evidence_source) }} ({{ row.baseline_action_count }} actions)</span>
                <span>B evidence: {{ formatSource(row.branch_evidence_source) }} ({{ row.branch_action_count }} actions)</span>
              </div>

              <div v-if="row.baseline_quotes.length || row.branch_quotes.length" class="quotes-grid">
                <div class="quote-col">
                  <span class="quote-col-label">Branch A quote</span>
                  <p v-if="row.baseline_quotes.length" class="quote-text">
                    “{{ row.baseline_quotes[0].text }}”
                    <span class="quote-meta">R{{ row.baseline_quotes[0].round }} · {{ row.baseline_quotes[0].platform }}</span>
                  </p>
                  <p v-else class="quote-empty">No model post recorded in Branch A.</p>
                </div>
                <div class="quote-col">
                  <span class="quote-col-label">Branch B quote</span>
                  <p v-if="row.branch_quotes.length" class="quote-text">
                    “{{ row.branch_quotes[0].text }}”
                    <span class="quote-meta">R{{ row.branch_quotes[0].round }} · {{ row.branch_quotes[0].platform }}</span>
                  </p>
                  <p v-else class="quote-empty">No model post recorded in Branch B.</p>
                </div>
              </div>

              <div v-if="row.source_citations.length" class="citations-box">
                <span class="citations-label">Graph Source Provenance</span>
                <ul class="citations-list">
                  <li v-for="(cit, idx) in row.source_citations" :key="idx">
                    <code>{{ cit.relation }}</code> {{ cit.fact }}
                    <span v-if="cit.filename" class="cit-file">({{ cit.filename }})</span>
                  </li>
                </ul>
              </div>
            </article>
          </div>
        </section>

        <!-- Objections Resolved vs. New Risks Emerged -->
        <section class="objections-grid">
          <div class="panel-card">
            <div class="section-head">
              <h2>Objections Resolved</h2>
              <span class="mono-tag tone-pos">{{ diff.objection_diff.counts.resolved }}</span>
            </div>
            <p v-if="!diff.objection_diff.resolved_objections.length" class="muted-note">
              No baseline objections resolved in Branch B yet.
            </p>
            <ul v-else class="objection-list">
              <li v-for="(item, idx) in diff.objection_diff.resolved_objections" :key="idx" class="objection-item item-resolved">
                <div class="obj-head">
                  <strong>{{ item.stakeholder }}</strong>
                  <span class="mono-tag">Now {{ item.branch_stance }} · R{{ item.round }}</span>
                </div>
                <p class="obj-text">“{{ item.text }}”</p>
              </li>
            </ul>
          </div>

          <div class="panel-card">
            <div class="section-head">
              <h2>New Risks Emerged</h2>
              <span class="mono-tag tone-neg">{{ diff.objection_diff.counts.new_risks }}</span>
            </div>
            <p v-if="!diff.objection_diff.new_risks.length" class="muted-note">
              No newly emerged opposing risks detected in Branch B.
            </p>
            <ul v-else class="objection-list">
              <li v-for="(item, idx) in diff.objection_diff.new_risks" :key="idx" class="objection-item item-risk">
                <div class="obj-head">
                  <strong>{{ item.stakeholder }}</strong>
                  <span class="mono-tag">Was {{ item.baseline_stance }} · R{{ item.round }}</span>
                </div>
                <p class="obj-text">“{{ item.text }}”</p>
              </li>
            </ul>
          </div>
        </section>

        <section v-if="diff.objection_diff.persistent_objections.length" class="panel-card">
          <div class="section-head">
            <h2>Persistent Objections (Unchanged Across Both Branches)</h2>
            <span class="mono-tag">{{ diff.objection_diff.counts.persistent }}</span>
          </div>
          <ul class="objection-list">
            <li v-for="(item, idx) in diff.objection_diff.persistent_objections" :key="idx" class="objection-item">
              <div class="obj-head">
                <strong>{{ item.stakeholder }}</strong>
                <span class="mono-tag">R{{ item.round }} · {{ item.platform }}</span>
              </div>
              <p class="obj-text">“{{ item.text }}”</p>
            </li>
          </ul>
        </section>
      </template>

      <div v-else-if="!loadingList && !loadError && !comparing" class="state-box">
        Select Branch A and Branch B above and click <strong>Compare Branches</strong> to inspect stakeholder stance shifts,
        objections resolved, new risks, and source provenance.
      </div>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  compareSimulations,
  forkSimulation,
  getSimulationBranches,
  getSimulationHistory
} from '../api/simulation'
import { isDemoMode } from '../demo/demoConfig'

const route = useRoute()
const router = useRouter()
const staticDemoMode = isDemoMode(import.meta.env)

const availableSims = ref([])
const loadingList = ref(true)
const loadError = ref('')

const baselineId = ref('')
const branchId = ref('')
const comparing = ref(false)
const compareError = ref('')
const diff = ref(null)
const stanceFilter = ref('all')

const isForkRequested = (query) => ['1', 'true'].includes(String(query?.fork || '').toLowerCase())
const showForkDrawer = ref(!staticDemoMode && isForkRequested(route.query))
watch(() => route.query.fork, (val) => {
  if (!staticDemoMode && ['1', 'true'].includes(String(val || '').toLowerCase())) {
    showForkDrawer.value = true
  }
})
const forkLabel = ref('')
const forkEventText = ref('')
const forkTriggerRound = ref(0)
const forking = ref(false)
const forkError = ref('')
const createdFork = ref(null)

const canCompare = computed(() => Boolean(baselineId.value && branchId.value && baselineId.value !== branchId.value))
const activeForkSourceId = computed(() => baselineId.value || branchId.value || availableSims.value[0]?.simulation_id || '')

const filteredStances = computed(() => {
  const rows = diff.value?.stance_shifts || []
  if (stanceFilter.value === 'flipped') {
    return rows.filter(r => r.flipped)
  }
  return rows
})

const formatSimOption = (sim) => {
  const label = sim.branch_label || sim.branch_metadata?.branch_label || (sim.is_counterfactual ? 'Fork' : 'Baseline')
  const tag = sim.is_counterfactual || sim.branch_metadata?.is_counterfactual ? '[FORK] ' : ''
  return `${tag}${label} (${sim.simulation_id})`
}

const mergeUniqueSims = (lists) => {
  const byId = new Map()
  for (const list of lists) {
    for (const item of list || []) {
      if (item?.simulation_id && !byId.has(item.simulation_id)) {
        byId.set(item.simulation_id, item)
      }
    }
  }
  return Array.from(byId.values())
}

const loadSimulations = async () => {
  loadingList.value = true
  loadError.value = ''
  try {
    const queryBase = String(route.query.baseline || '').trim()
    const queryBranch = String(route.query.branch || '').trim()
    const anchor = queryBranch || queryBase

    const collected = []
    if (anchor) {
      try {
        const branchRes = await getSimulationBranches(anchor)
        if (branchRes?.success && branchRes.data?.project_simulations) {
          collected.push(branchRes.data.project_simulations)
        }
      } catch {
        // Fall through to full simulation history.
      }
    }

    const histRes = await getSimulationHistory(50)
    if (histRes?.success && Array.isArray(histRes.data)) {
      collected.push(histRes.data)
    }

    availableSims.value = mergeUniqueSims(collected)
    baselineId.value = queryBase || availableSims.value[0]?.simulation_id || ''
    branchId.value = queryBranch || availableSims.value.find(s => s.simulation_id !== baselineId.value)?.simulation_id || ''

    if (canCompare.value) {
      await runCompare()
    }
  } catch (err) {
    loadError.value = err?.response?.data?.error || err?.message || 'Failed to load simulations.'
  } finally {
    loadingList.value = false
  }
}

const runCompare = async () => {
  if (!canCompare.value) return
  comparing.value = true
  compareError.value = ''
  try {
    const res = await compareSimulations(baselineId.value, branchId.value)
    if (res?.success && res.data) {
      diff.value = res.data
    } else {
      compareError.value = res?.error || 'Could not compare branches.'
    }
  } catch (err) {
    compareError.value = err?.response?.data?.error || err?.message || 'Could not compare branches.'
  } finally {
    comparing.value = false
  }
}

const swapBranches = async () => {
  const prev = baselineId.value
  baselineId.value = branchId.value
  branchId.value = prev
  if (canCompare.value) {
    await runCompare()
  }
}

const submitFork = async () => {
  if (!activeForkSourceId.value || !forkLabel.value.trim() || !forkEventText.value.trim()) return
  forking.value = true
  forkError.value = ''
  createdFork.value = null
  try {
    const res = await forkSimulation(activeForkSourceId.value, {
      branch_label: forkLabel.value.trim(),
      injected_event: forkEventText.value.trim(),
      trigger_round: Number.isFinite(forkTriggerRound.value) ? Math.max(0, Math.floor(forkTriggerRound.value)) : 0
    })
    if (!res?.success || !res.data) {
      forkError.value = res?.error || 'Failed to create counterfactual branch.'
      return
    }
    createdFork.value = res.data
    const newSim = res.data.simulation || {
      simulation_id: res.data.simulation_id,
      branch_label: res.data.branch_metadata?.branch_label,
      is_counterfactual: true,
      branch_metadata: res.data.branch_metadata
    }
    availableSims.value = mergeUniqueSims([[newSim], availableSims.value])
    forkLabel.value = ''
    forkEventText.value = ''
    forkTriggerRound.value = 0
  } catch (err) {
    forkError.value = err?.response?.data?.error || err?.message || 'Failed to create counterfactual branch.'
  } finally {
    forking.value = false
  }
}

const compareWithCreatedFork = async () => {
  if (!createdFork.value?.simulation_id) return
  baselineId.value = createdFork.value.parent_simulation_id || baselineId.value
  branchId.value = createdFork.value.simulation_id
  showForkDrawer.value = false
  await runCompare()
}

const deltaTone = (val) => {
  if (typeof val !== 'number' || val === 0) return ''
  return val > 0 ? 'tone-pos' : 'tone-neg'
}

const signedInt = (val) => {
  if (typeof val !== 'number') return '—'
  return val > 0 ? `+${val}` : String(val)
}

const signedFloat = (val) => {
  if (typeof val !== 'number') return '0.00'
  return `${val > 0 ? '+' : ''}${val.toFixed(2)}`
}

const formatMetric = (name, val) => {
  if (val === null || val === undefined) return '—'
  if (name !== 'point_estimate' && name !== 'expected_value' && val >= 0 && val <= 1) {
    return `${Math.round(val * 100)}%`
  }
  return Number.isInteger(val) ? String(val) : val.toFixed(2)
}

const formatMetricDelta = (name, delta) => {
  if (delta === null || delta === undefined) return '—'
  if (name !== 'point_estimate' && name !== 'expected_value' && Math.abs(delta) <= 1) {
    const pct = Math.round(delta * 100)
    return `${pct >= 0 ? '+' : ''}${pct}%`
  }
  return `${delta >= 0 ? '+' : ''}${delta.toFixed(2)}`
}

const formatSource = (src) => {
  if (src === 'model_actions') return 'model posts'
  if (src === 'config_prior') return 'config prior (no model posts yet)'
  return 'not present'
}

onMounted(loadSimulations)
</script>

<style scoped>
.branch-compare {
  min-height: 100vh;
  background: #FAFAFA;
  color: #171717;
  font-family: 'Space Grotesk', system-ui, -apple-system, sans-serif;
}

.compare-header {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 14px 24px;
  background: #FFFFFF;
  border-bottom: 1px solid #E5E7EB;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 10px;
}

.brand-btn {
  border: none;
  background: transparent;
  padding: 0;
  font-family: 'JetBrains Mono', monospace;
  font-size: 1rem;
  font-weight: 800;
  color: #171717;
  cursor: pointer;
}

.divider { color: #9CA3AF; }
.page-title { font-weight: 700; font-size: 0.95rem; }

.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.compare-main {
  max-width: 1120px;
  margin: 0 auto;
  padding: 24px 20px 64px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.picker-card,
.fork-card,
.intervention-card,
.panel-card {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 10px;
  padding: 20px;
}

.picker-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto;
  gap: 12px;
  align-items: end;
}

.picker-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.picker-field.full-width {
  margin-top: 12px;
}

.field-label {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.4px;
  color: #4B5563;
}

.field-hint {
  font-size: 0.72rem;
  color: #6B7280;
}

.picker-field select,
.picker-field input,
.picker-field textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 9px 11px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  font-family: inherit;
  font-size: 0.88rem;
  color: #171717;
  background: #FFFFFF;
}

.swap-btn {
  height: 38px;
  width: 38px;
  border: 1px solid #D1D5DB;
  border-radius: 6px;
  background: #F9FAFB;
  color: #171717;
  font-size: 1rem;
  cursor: pointer;
}

.btn-primary,
.btn-accent,
.btn-outline,
.btn-accent-sm,
.btn-outline-sm {
  border-radius: 6px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.76rem;
  font-weight: 600;
  cursor: pointer;
  transition: opacity 0.15s ease, background-color 0.15s ease;
}

.btn-primary {
  padding: 10px 16px;
  border: 1px solid #171717;
  background: #171717;
  color: #FFFFFF;
}

.btn-accent {
  padding: 8px 14px;
  border: 1px solid #FF4500;
  background: #FF4500;
  color: #FFFFFF;
}

.btn-outline {
  padding: 8px 12px;
  border: 1px solid #D1D5DB;
  background: #FFFFFF;
  color: #171717;
}

.btn-accent-sm {
  padding: 6px 12px;
  border: 1px solid #FF4500;
  background: #FF4500;
  color: #FFFFFF;
}

.btn-outline-sm {
  padding: 6px 12px;
  border: 1px solid #D1D5DB;
  background: #FFFFFF;
  color: #171717;
}

button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.fork-form-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 12px;
  margin-top: 12px;
}

.fork-actions {
  margin-top: 14px;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.fork-success {
  margin-top: 14px;
  padding: 12px 14px;
  border-radius: 8px;
  background: #ECFDF5;
  border: 1px solid #A7F3D0;
  color: #065F46;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 0.85rem;
}

.fork-success-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.section-head h2 {
  margin: 0;
  font-size: 1rem;
  font-weight: 700;
}

.mono-tag {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  color: #6B7280;
}

.muted-note {
  margin: 0;
  font-size: 0.85rem;
  color: #4B5563;
  line-height: 1.5;
}

.inline-warn {
  margin: 10px 0 0;
  font-size: 0.82rem;
  color: #B45309;
}

.error-inline {
  font-size: 0.82rem;
  color: #B91C1C;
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

.intervention-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 12px;
}

.branch-pill-pair {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.branch-badge {
  padding: 4px 10px;
  border-radius: 999px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.74rem;
  font-weight: 700;
}

.badge-a { background: #F3F4F6; color: #171717; border: 1px solid #D1D5DB; }
.badge-b { background: #FFF5EF; color: #C2410C; border: 1px solid #FDBA74; }
.arrow-sep { color: #9CA3AF; font-weight: 700; }

.intervention-tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.meta-chip {
  padding: 3px 8px;
  border-radius: 4px;
  background: #F3F4F6;
  color: #374151;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
}

.chip-accent {
  background: #FFF5EF;
  color: #FF4500;
}

.injected-box {
  padding: 12px 14px;
  border-left: 3px solid #FF4500;
  background: #FFF5EF;
  border-radius: 0 6px 6px 0;
  margin-bottom: 12px;
}

.injected-label {
  display: block;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.68rem;
  font-weight: 700;
  text-transform: uppercase;
  color: #C2410C;
  margin-bottom: 4px;
}

.injected-text {
  margin: 0;
  font-size: 0.9rem;
  line-height: 1.5;
  color: #171717;
}

.branch-links {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin-top: 10px;
}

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

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
}

.kpi-card {
  background: #FFFFFF;
  border: 1px solid #E5E7EB;
  border-radius: 10px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.kpi-label {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.68rem;
  text-transform: uppercase;
  color: #6B7280;
}

.kpi-value {
  font-size: 1.35rem;
  font-weight: 800;
  color: #171717;
}

.kpi-value small {
  font-size: 0.85rem;
  font-weight: 500;
  color: #6B7280;
}

.kpi-sub {
  font-size: 0.7rem;
  color: #6B7280;
}

.tone-pos { color: #047857 !important; }
.tone-neg { color: #B91C1C !important; }

.table-wrap {
  overflow-x: auto;
}

.diff-table {
  width: 100%;
  border-collapse: collapse;
}

.diff-table th,
.diff-table td {
  padding: 10px 12px;
  border-bottom: 1px solid #F3F4F6;
  font-size: 0.86rem;
  text-align: left;
}

.diff-table th {
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  text-transform: uppercase;
  color: #6B7280;
}

.diff-table .num { text-align: right; }
.mono { font-family: 'JetBrains Mono', monospace; }

.filter-pills {
  display: flex;
  gap: 6px;
}

.filter-btn {
  padding: 5px 10px;
  border: 1px solid #D1D5DB;
  border-radius: 999px;
  background: #FFFFFF;
  color: #374151;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
  cursor: pointer;
}

.filter-btn.active {
  background: #171717;
  color: #FFFFFF;
  border-color: #171717;
}

.stance-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.stance-row {
  border: 1px solid #E5E7EB;
  border-radius: 8px;
  padding: 14px 16px;
  background: #FFFFFF;
}

.stance-row.is-flipped {
  border-left: 3px solid #FF4500;
}

.stance-row-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.stakeholder-id {
  display: flex;
  align-items: center;
  gap: 8px;
}

.entity-chip {
  padding: 2px 7px;
  border-radius: 4px;
  background: #F3F4F6;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.68rem;
  color: #4B5563;
}

.stance-transition {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.stance-pill {
  padding: 3px 8px;
  border-radius: 999px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  font-weight: 700;
  text-transform: uppercase;
}

.stance-supportive { background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; }
.stance-opposing { background: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA; }
.stance-mixed { background: #FFFBEB; color: #B45309; border: 1px solid #FDE68A; }
.stance-neutral { background: #F3F4F6; color: #4B5563; border: 1px solid #D1D5DB; }

.delta-badge {
  font-size: 0.75rem;
  font-weight: 700;
  margin-left: 4px;
}

.evidence-meta {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  margin-top: 8px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  color: #6B7280;
}

.quotes-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 10px;
}

.quote-col {
  padding: 10px 12px;
  border-radius: 6px;
  background: #F9FAFB;
  border: 1px solid #F3F4F6;
}

.quote-col-label {
  display: block;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.66rem;
  text-transform: uppercase;
  color: #6B7280;
  margin-bottom: 4px;
}

.quote-text {
  margin: 0;
  font-size: 0.82rem;
  line-height: 1.45;
  color: #171717;
}

.quote-meta {
  display: block;
  margin-top: 4px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.68rem;
  color: #6B7280;
}

.quote-empty {
  margin: 0;
  font-size: 0.78rem;
  color: #9CA3AF;
  font-style: italic;
}

.citations-box {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed #E5E7EB;
}

.citations-label {
  display: block;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.66rem;
  text-transform: uppercase;
  color: #6B7280;
  margin-bottom: 6px;
}

.citations-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 0.8rem;
  color: #374151;
}

.cit-file {
  color: #6B7280;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.72rem;
}

.objections-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.objection-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.objection-item {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #E5E7EB;
  background: #F9FAFB;
}

.item-resolved {
  border-left: 3px solid #047857;
  background: #F0FDF4;
}

.item-risk {
  border-left: 3px solid #B91C1C;
  background: #FEF2F2;
}

.obj-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 4px;
  font-size: 0.84rem;
}

.obj-text {
  margin: 0;
  font-size: 0.82rem;
  line-height: 1.45;
  color: #1F2937;
}

@media (max-width: 960px) {
  .picker-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .swap-btn {
    width: 100%;
  }
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .objections-grid,
  .quotes-grid,
  .fork-form-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 520px) {
  .compare-header {
    padding: 12px 14px;
  }
  .compare-main {
    padding: 16px 12px 48px;
  }
  .picker-card,
  .fork-card,
  .intervention-card,
  .panel-card {
    padding: 14px;
  }
}
</style>
