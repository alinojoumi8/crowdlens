<template>
  <section class="workflow-controls" aria-label="Workflow allowance">
    <template v-if="authorize">
      <p>Provider: <strong>{{ configuration?.provider || 'Loading' }}</strong> · Model: <strong>{{ configuration?.model || 'Loading' }}</strong></p>
      <p v-if="displayedFallback" class="fallback-provider">Backup when rate limited: <strong>{{ displayedFallback.provider }}</strong> · Model: <strong>{{ displayedFallback.model }}</strong>. Backup calls count toward the same limits.</p>
      <p>Authorize generation for: {{ inputDescription || 'Add source documents or links and describe the scenario first.' }}</p>
      <div v-if="estimate && !workflowId" class="runtime-estimate" role="status">
        <span class="runtime-estimate-summary">
          Estimated run: ~{{ estimateRequestRange }} requests · ~{{ estimateTimeRange }}
        </span>
        <span v-if="estimateTierBadge" class="runtime-estimate-tier">{{ estimateTierBadge }}</span>
        <button
          v-if="hasRecommendedLimits"
          type="button"
          class="apply-estimate-btn"
          :disabled="busy || !!workflowId"
          @click="applySuggestedLimits"
        >
          Apply suggested limits ({{ estimate.recommended_max_requests }} reqs / {{ estimate.recommended_max_minutes }} min)
        </button>
      </div>
      <div class="allowance-inputs">
        <label>Maximum requests <input v-model.number="maxRequests" type="number" min="1" max="100000" /></label>
        <label>Maximum minutes <input v-model.number="maxMinutes" type="number" min="1" max="1440" /></label>
        <button :aria-describedby="authorizationHelpId" :disabled="busy || !inputDescription || !inputFingerprint || !configuration?.controls_available || !configuration?.configured || !!configuration?.authorization_blocker || !!workflowId || !spendValid" @click="confirmAuthorization">Authorize this workflow</button>
      </div>
      <p v-if="configuration?.quotas?.managed">Shared quotas and pricing are controlled by the administrator. These workflow limits can restrict your run; starting or renewing a workflow does not increase your shared quota.</p>
      <label v-else class="spend-toggle"><input v-model="spendEnabled" type="checkbox" :disabled="busy || !!workflowId" /> Add an estimated USD admission budget</label>
      <fieldset v-if="spendEnabled && !configuration?.quotas?.managed" :disabled="busy || !!workflowId">
        <legend>Pricing assumptions for {{ configuration?.model }}</legend>
        <div class="allowance-inputs">
          <label>Total budget (USD) <input v-model="budgetUsd" inputmode="decimal" /></label>
          <label>Reserve per request (USD) <input v-model="reserveUsd" inputmode="decimal" /></label>
          <label>Input USD per million tokens <input v-model="inputRate" inputmode="decimal" /></label>
          <label>Output USD per million tokens <input v-model="outputRate" inputmode="decimal" /></label>
          <label>Pricing source and version <input v-model="priceReference" maxlength="500" /></label>
        </div>
        <p>Enter pricing for this exact model and plan, including cache-write premiums and service tier. Rates are saved with this authorization. No model prices are assumed.</p>
        <p>Every attempt, including retries, reserves the amount above. Complete token usage replaces its reservation with an estimate; unknown usage keeps the reservation. Calls stop when the next reservation cannot fit or an estimate exceeds its reservation. This limits admission using your assumptions; it cannot cap the provider invoice or subscription quota. In-flight costs can exceed a reservation.</p>
        <p v-if="!spendValid" role="status">Enter all pricing fields with up to six decimal places. The positive reservation must fit within the total budget.</p>
      </fieldset>
      <p :id="authorizationHelpId" role="status">{{ authorizationHelp }}</p>
      <p>These are total limits across all generation stages and retries. Authorization may incur provider charges. Token usage and unknown attempts will be recorded; a request limit is not a monetary ceiling.</p>
    </template>
    <template v-if="status">
      <p v-if="!authorize && status.fallback" class="fallback-provider">Backup when rate limited: <strong>{{ status.fallback.provider }}</strong> · Model: <strong>{{ status.fallback.model }}</strong>. Backup calls count toward the same limits.</p>
      <p><strong>{{ status.state }}</strong> · {{ status.admitted }}/{{ status.max_requests }} requests · {{ status.in_flight }} in flight · <span v-if="status.unknown_usage_attempts != null">{{ status.unknown_usage_attempts }} with unknown token usage</span><span v-else>Unknown token usage count not reported</span> · <span v-if="hasMetricSeconds(status.active_seconds)">{{ Math.round(Number(status.active_seconds)) }} seconds active<template v-if="hasMetricSeconds(status.elapsed_seconds)"> ({{ Math.round(Number(status.elapsed_seconds)) }} seconds total)</template></span><span v-else>{{ hasMetricSeconds(status.elapsed_seconds) ? Math.round(Number(status.elapsed_seconds)) : 0 }} seconds elapsed</span></p>
      <p v-if="status.unknown_usage_attempts > 0">Unknown token usage can include in-flight requests and does not mean they are still running. These counts can overlap; do not add them.</p>
      <div v-if="status.quotas?.workspace" aria-label="Shared workspace quota">
        <p>Shared workspace usage: {{ status.quotas.workspace.usage.requests }}/{{ status.quotas.workspace.limits.requests }} requests total · {{ status.quotas.workspace.usage.daily_requests }}/{{ status.quotas.workspace.limits.daily_requests }} today (UTC).</p>
        <p>Shared estimated usage and unresolved reservations: {{ usd(status.quotas.workspace.usage.estimated_micro_usd) }}. Actual provider billing is unknown. Renewal does not reset these totals.</p>
        <p>Shared accounting uses administrator pricing at each request. The workflow estimate retains its saved pricing.</p>
      </div>
      <p v-if="status.quotas?.managed && !status.quotas.admission_open" role="status">{{ readableError(status.quotas.reason || 'quota_admission_closed') }}</p>
      <div v-if="status.spend" class="spend-summary" aria-label="Estimated spending">
        <p>Estimated usage: {{ usd(status.spend.estimated_micro_usd) }} · Reserved for unresolved usage: {{ usd(status.spend.reserved_micro_usd) }} · Available: {{ usd(status.spend.available_micro_usd) }} of {{ usd(status.spend.budget_micro_usd) }}</p>
        <p>{{ status.spend.unpriced_attempts }} attempts unpriced · {{ status.spend.overrun_attempts }} reservations exceeded. Actual provider billing is unknown.</p>
        <p>Saved pricing: {{ status.spend.price_reference }} · Input {{ usd(status.spend.input_rate_micro_usd) }}/million · Output {{ usd(status.spend.output_rate_micro_usd) }}/million · Reserve {{ usd(status.spend.reserve_micro_usd) }}/request.</p>
      </div>
      <p v-if="status.admission_closed" role="status">New calls are blocked: {{ status.reason }}. Partial output is retained. Recovery requires an explicit allowance authorization and a manual action.</p>
      <div v-if="status.admission_closed" class="allowance-inputs">
        <p>Renew for {{ status.provider }} · {{ status.model }}. Existing output is retained; renewal does not start or retry any generation.</p>
        <label>Total request ceiling <input v-model.number="renewRequests" type="number" :min="status.admitted + 1" max="100000" /></label>
        <label>Minutes from renewal <input v-model.number="renewMinutes" type="number" min="1" max="1440" /></label>
        <label v-if="status.spend">Total USD budget including prior usage <input v-model="renewBudget" inputmode="decimal" /></label>
        <p v-if="status.spend">Renewal retains prior estimates, unknown reservations and saved rates. It confirms the same per-request reservation; review any exceeded reservations before renewing.</p>
        <label v-if="status.in_flight"><input v-model="acknowledgeUnknown" type="checkbox" /> I acknowledge that outstanding requests may still finish and be billed.</label>
        <button :disabled="busy || !renewSpendValid || renewRequests <= status.admitted || (status.in_flight > 0 && !acknowledgeUnknown)" @click="renew">Renew workflow allowance</button>
        <p>These totals include {{ status.admitted }} requests already used. Renewal may incur provider charges; the request ceiling is not a monetary ceiling.</p>
      </div>
      <button class="workflow-stop" :disabled="busy || status.state === 'stopped' || status.state === 'runtime_limit'" @click="stop">Stop workflow</button>
      <p>Stop blocks new calls. In-flight provider requests may still finish and be billed.</p>
    </template>
    <div v-else-if="!authorize && resource" class="attach-existing">
      <div class="attach-existing-bar">
        <p>No workflow allowance is attached. Viewing artifacts does not authorize generation.</p>
        <button
          v-if="!attachingExisting"
          type="button"
          class="attach-workflow-toggle"
          :disabled="busy"
          @click="openAttachForm"
        >
          Attach workflow allowance
        </button>
      </div>
      <div v-if="attachingExisting" class="attach-workflow-form">
        <p>Provider: <strong>{{ configuration?.provider || 'Loading' }}</strong> · Model: <strong>{{ configuration?.model || 'Loading' }}</strong></p>
        <p v-if="displayedFallback" class="fallback-provider">Backup when rate limited: <strong>{{ displayedFallback.provider }}</strong> · Model: <strong>{{ displayedFallback.model }}</strong>. Backup calls count toward the same limits.</p>
        <p>Authorize generation for: {{ attachInputDescription }}</p>
        <div class="allowance-inputs">
          <label>Maximum requests <input v-model.number="maxRequests" type="number" min="1" max="100000" /></label>
          <label>Maximum minutes <input v-model.number="maxMinutes" type="number" min="1" max="1440" /></label>
        </div>
        <p v-if="configuration?.quotas?.managed">Shared quotas and pricing are controlled by the administrator. These workflow limits can restrict your run; starting or renewing a workflow does not increase your shared quota.</p>
        <label v-else class="spend-toggle"><input v-model="spendEnabled" type="checkbox" :disabled="busy || !!workflowId" /> Add an estimated USD admission budget</label>
        <fieldset v-if="spendEnabled && !configuration?.quotas?.managed" :disabled="busy || !!workflowId">
          <legend>Pricing assumptions for {{ configuration?.model }}</legend>
          <div class="allowance-inputs">
            <label>Total budget (USD) <input v-model="budgetUsd" inputmode="decimal" /></label>
            <label>Reserve per request (USD) <input v-model="reserveUsd" inputmode="decimal" /></label>
            <label>Input USD per million tokens <input v-model="inputRate" inputmode="decimal" /></label>
            <label>Output USD per million tokens <input v-model="outputRate" inputmode="decimal" /></label>
            <label>Pricing source and version <input v-model="priceReference" maxlength="500" /></label>
          </div>
          <p>Enter pricing for this exact model and plan, including cache-write premiums and service tier. Rates are saved with this authorization. No model prices are assumed.</p>
          <p>Every attempt, including retries, reserves the amount above. Complete token usage replaces its reservation with an estimate; unknown usage keeps the reservation. Calls stop when the next reservation cannot fit or an estimate exceeds its reservation. This limits admission using your assumptions; it cannot cap the provider invoice or subscription quota. In-flight costs can exceed a reservation.</p>
          <p v-if="!spendValid" role="status">Enter all pricing fields with up to six decimal places. The positive reservation must fit within the total budget.</p>
        </fieldset>
        <label class="attach-confirm">
          <input v-model="attachConfirmed" type="checkbox" :disabled="busy || !!workflowId" />
          I explicitly authorize generation for {{ resource }} within these limits.
        </label>
        <div class="allowance-inputs">
          <button
            type="button"
            class="attach-workflow-submit"
            :aria-describedby="authorizationHelpId"
            :disabled="busy || !attachConfirmed || !configuration?.controls_available || !configuration?.configured || !!configuration?.authorization_blocker || !!workflowId || !spendValid"
            @click="confirmAuthorization"
          >
            Authorize this workflow
          </button>
          <button type="button" :disabled="busy" @click="cancelAttachForm">Cancel</button>
        </div>
        <p :id="authorizationHelpId" role="status">{{ attachAuthorizationHelp }}</p>
        <p>These are total limits across all generation stages and retries. Authorization may incur provider charges. Token usage and unknown attempts will be recorded; a request limit is not a monetary ceiling.</p>
      </div>
    </div>
    <p v-if="error || pollError" role="alert">{{ error || pollError }}</p>
  </section>
</template>

<script setup>
import { ref, computed, useId, watch, onMounted, onUnmounted } from 'vue'
import { noOverlap } from '../utils/poller'
import { getExecutionConfiguration, authorizeWorkflow, resolveWorkflow, getWorkflow, stopWorkflow, reauthorizeWorkflow, estimateWorkflowRuntime } from '../api/execution'
const props = defineProps({
  authorize: Boolean,
  inputDescription: String,
  inputFingerprint: String,
  resource: String,
  pendingId: String,
  estimateContext: { type: Object, default: null }
})
const authorizationHelpId = useId()
const emit = defineEmits(['authorized', 'stopped'])
const configuration = ref(null), status = ref(null), workflowId = ref(null), error = ref(''), pollError = ref(''), busy = ref(false)
const estimate = ref(null)
const maxRequests = ref(60), maxMinutes = ref(30)
const spendEnabled = ref(false), budgetUsd = ref(''), reserveUsd = ref(''), inputRate = ref(''), outputRate = ref(''), priceReference = ref('')
const renewBudget = ref('')
const attachingExisting = ref(false), attachConfirmed = ref(false)
const attachInputDescription = computed(() => props.inputDescription || (props.resource ? `Authorize generation for ${props.resource}` : ''))
const generateRequestKey = () => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(16)
    crypto.getRandomValues(bytes)
    bytes[6] = (bytes[6] & 0x0f) | 0x40
    bytes[8] = (bytes[8] & 0x3f) | 0x80
    const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
  }
  return `wf-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
}
const usd = micros => new Intl.NumberFormat('en-US', { style:'currency', currency:'USD', minimumFractionDigits:2, maximumFractionDigits:6 }).format(micros / 1e6)
const hasMetricSeconds = value => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
const validUsd = value => /^(0|[1-9][0-9]{0,6})(\.[0-9]{1,6})?$/.test(value) && Number(value) <= 1000000
const spendValid = computed(() => configuration.value?.quotas?.managed || !spendEnabled.value || ([budgetUsd, reserveUsd, inputRate, outputRate].every(field => validUsd(field.value)) && Number(reserveUsd.value) > 0 && Number(budgetUsd.value) >= Number(reserveUsd.value) && !!priceReference.value.trim()))
const displayedFallback = computed(() => {
  if (status.value) return status.value.fallback || null
  if (!configuration.value?.fallback) return null
  if (configuration.value?.quotas?.managed || spendEnabled.value) return null
  return configuration.value.fallback
})
const renewSpendValid = computed(() => !status.value?.spend || (validUsd(renewBudget.value) && Math.round(Number(renewBudget.value) * 1e6) >= status.value.spend.estimated_micro_usd + status.value.spend.reserved_micro_usd + status.value.spend.reserve_micro_usd))
const renewRequests = ref(60), renewMinutes = ref(30), acknowledgeUnknown = ref(false)
let isUnmounted = false
let renewalKey = generateRequestKey()
let timer, generation = 0, authorizationKey = generateRequestKey()
let estimateTimer = null, estimateGeneration = 0, configGeneration = 0

const hasEstimateSources = ctx => {
  if (!ctx || typeof ctx !== 'object') return false
  return (Number(ctx.file_count) || 0) > 0 || (Number(ctx.url_count) || 0) > 0 || (Number(ctx.file_bytes) || 0) > 0
}
const formatEstimateTimeRange = (minSec, maxSec) => {
  const lo = Math.max(0, Math.round(Number(minSec) || 0))
  const hi = Math.max(lo, Math.round(Number(maxSec) || lo))
  if (hi < 120) return lo === hi ? `${lo}s` : `${lo}–${hi}s`
  if (hi < 7200) {
    const loMin = Math.max(1, Math.floor(lo / 60))
    const hiMin = Math.max(loMin, Math.ceil(hi / 60))
    return loMin === hiMin ? `${loMin} min` : `${loMin}–${hiMin} min`
  }
  const loHr = (lo / 3600).toFixed(1).replace(/\.0$/, '')
  const hiHr = (hi / 3600).toFixed(1).replace(/\.0$/, '')
  return loHr === hiHr ? `${loHr} hr` : `${loHr}–${hiHr} hr`
}
const estimateRequestRange = computed(() => {
  if (!estimate.value) return ''
  const lo = Math.max(0, Math.round(Number(estimate.value.estimated_requests_min) || 0))
  const hi = Math.max(lo, Math.round(Number(estimate.value.estimated_requests_max) || lo))
  return lo === hi ? `${lo}` : `${lo}–${hi}`
})
const estimateTimeRange = computed(() => {
  if (!estimate.value) return ''
  return formatEstimateTimeRange(estimate.value.estimated_seconds_min, estimate.value.estimated_seconds_max)
})
const estimateTierBadge = computed(() => {
  if (!estimate.value) return ''
  const raw = String(estimate.value.runtime_tier || '').toLowerCase()
  let label = ''
  if (raw.includes('local')) label = 'local model'
  else if (raw.includes('hosted') || raw.includes('cloud') || raw.includes('api') || raw.includes('remote')) label = 'hosted API'
  else if (raw.includes('demo') || raw.includes('offline')) label = 'static demo'
  else if (raw) label = raw.replaceAll('_', ' ')
  const size = estimate.value.parameter_size ? String(estimate.value.parameter_size).trim() : ''
  if (label && size) return `${label} · ${size}`
  return label || size
})
const hasRecommendedLimits = computed(() => {
  const reqs = Number(estimate.value?.recommended_max_requests)
  const mins = Number(estimate.value?.recommended_max_minutes)
  return Number.isFinite(reqs) && reqs >= 1 && Number.isFinite(mins) && mins >= 1
})
const applySuggestedLimits = () => {
  if (!estimate.value || busy.value || workflowId.value) return
  const reqs = Number(estimate.value.recommended_max_requests)
  const mins = Number(estimate.value.recommended_max_minutes)
  if (Number.isFinite(reqs) && reqs >= 1) maxRequests.value = Math.min(100000, Math.round(reqs))
  if (Number.isFinite(mins) && mins >= 1) maxMinutes.value = Math.min(1440, Math.round(mins))
}
const clearEstimateTimer = () => {
  if (estimateTimer) {
    clearTimeout(estimateTimer)
    estimateTimer = null
  }
}
const runEstimate = async payload => {
  const token = ++estimateGeneration
  try {
    const res = await estimateWorkflowRuntime(payload)
    if (isUnmounted || token !== estimateGeneration || !props.authorize || workflowId.value) return
    const data = res?.data
    if (data && (data.estimated_requests_min != null || data.estimated_requests_max != null)) {
      estimate.value = data
    } else {
      estimate.value = null
    }
  } catch {
    if (isUnmounted || token !== estimateGeneration) return
    estimate.value = null
  }
}
const scheduleEstimate = () => {
  clearEstimateTimer()
  estimateGeneration++
  if (isUnmounted || !props.authorize || workflowId.value || !hasEstimateSources(props.estimateContext)) {
    estimate.value = null
    return
  }
  const payload = { ...props.estimateContext }
  estimateTimer = setTimeout(() => {
    estimateTimer = null
    if (!isUnmounted && props.authorize && !workflowId.value) {
      runEstimate(payload)
    }
  }, 150)
}
const loadConfiguration = async () => {
  const token = ++configGeneration
  try {
    const res = await getExecutionConfiguration()
    if (isUnmounted || token !== configGeneration) return
    configuration.value = res.data
    error.value = ''
  } catch (exc) {
    if (isUnmounted || token !== configGeneration) return
    error.value = errorMessage(exc)
  }
}
const handleModelChanged = async (event) => {
  if (isUnmounted) return
  const nextModel = event?.detail?.model || null
  if (props.authorize && workflowId.value && (!nextModel || status.value?.model !== nextModel)) {
    generation++
    workflowId.value = null
    status.value = null
    authorizationKey = generateRequestKey()
    emit('authorized', null)
  } else if (!workflowId.value) {
    authorizationKey = generateRequestKey()
  }
  await loadConfiguration()
  if (isUnmounted) return
  if (props.authorize && !workflowId.value && hasEstimateSources(props.estimateContext)) {
    clearEstimateTimer()
    await runEstimate({ ...props.estimateContext })
  }
}
const readableError = code => ({
  quota_not_configured: 'Shared quotas are not configured. Ask the administrator to set account and global limits.',
  quota_admission_closed: 'New work is paused by the administrator. Existing output is retained; contact the administrator before continuing.',
  quota_provider_changed: 'The provider changed. Ask the administrator to review the saved quota pricing.',
  quota_unmetered_file_descriptor_unsupported: 'This operation cannot use an unmetered storage path. Contact the administrator.',
  secondary_provider_allowance_unsupported: 'Authorization is blocked because optional Jev provider modes are enabled. Turn off JEV_INTERVIEW_MODE, JEV_RERANK_MODE and JEV_EVIDENCE_MODE in the server configuration and restart the server.',
  remote_embedding_allowance_unsupported: 'Authorization requires local Ollama embeddings or EMBEDDING_PROVIDER=none. Configure EMBEDDING_PROVIDER on the server, then restart it.',
  budget_cannot_reserve_next_request: 'The total budget must cover prior usage, unresolved reservations and one more request.',
  explicit_spend_budget_required: 'Confirm a total USD budget to renew this workflow.',
  invalid_usd_decimal: 'Use USD amounts with up to six decimal places.',
  provider_identity_changed: 'The AI provider changed. Refresh the page and review the current provider before authorizing.'
}[code] || (code?.startsWith('quota_') ? 'A shared usage limit is reached. Contact the administrator. Starting or renewing a workflow does not reset shared usage; daily limits reset at 00:00 UTC.' : code))
const errorMessage = exc => readableError(exc.response?.data?.error || exc.message)
const authorizationHelp = computed(() => {
  if (busy.value) return 'Submitting your request…'
  if (workflowId.value) return 'Workflow authorized.'
  if (!configuration.value) return error.value ? 'Provider settings could not be loaded. Try refreshing the page.' : 'Loading provider settings…'
  if (!configuration.value.controls_available || !configuration.value.configured) return 'Authorization is unavailable until the AI provider and workflow controls are configured.'
  if (configuration.value.authorization_blocker) return readableError(configuration.value.authorization_blocker)
  if (!props.inputDescription) return 'Add sources and describe your scenario before authorizing.'
  if (!props.inputFingerprint) return 'Preparing your sources for authorization…'
  return 'Review the provider and limits, then authorize this workflow.'
})
const attachAuthorizationHelp = computed(() => {
  if (busy.value) return 'Submitting your request…'
  if (workflowId.value) return 'Workflow authorized.'
  if (!configuration.value) return error.value ? 'Provider settings could not be loaded. Try refreshing the page.' : 'Loading provider settings…'
  if (!configuration.value.controls_available || !configuration.value.configured) return 'Authorization is unavailable until the AI provider and workflow controls are configured.'
  if (configuration.value.authorization_blocker) return readableError(configuration.value.authorization_blocker)
  if (!attachConfirmed.value) return 'Confirm the limits and check the authorization box before submitting.'
  return 'Review the provider and limits, then authorize this workflow.'
})
const openAttachForm = async () => {
  attachingExisting.value = true
  attachConfirmed.value = false
  error.value = ''
  if (!configuration.value) {
    try {
      const res = await getExecutionConfiguration()
      if (!isUnmounted) configuration.value = res.data
    } catch (exc) {
      if (!isUnmounted) error.value = errorMessage(exc)
    }
  }
}
const cancelAttachForm = () => {
  attachingExisting.value = false
  attachConfirmed.value = false
}
const applyStatus = data => {
  if (!status.value?.admission_closed && data.admission_closed) {
    renewRequests.value = Math.max(data.max_requests, data.admitted + 1)
    if (data.spend) renewBudget.value = (data.spend.budget_micro_usd / 1e6).toFixed(6)
  }
  status.value = data
  if (props.authorize) {
    const available = data.state === 'authorized' && !data.admission_closed && (!data.quotas?.managed || data.quotas.admission_open)
    emit('authorized', available ? workflowId.value : null)
  }
}
const refresh = async () => {
  if (isUnmounted) return
  const token = generation
  try {
    if (!workflowId.value) {
      if (props.pendingId) workflowId.value = props.pendingId
      else if (props.resource) {
        const response = await resolveWorkflow(props.resource)
        if (isUnmounted || token !== generation) return
        workflowId.value = response.data.workflow_id
      }
    }
    if (workflowId.value) {
      const response = await getWorkflow(workflowId.value)
      if (isUnmounted || token !== generation) return
      applyStatus(response.data)
    }
    if (!isUnmounted && token === generation) pollError.value = ''
  } catch (exc) { if (!isUnmounted && token === generation) pollError.value = errorMessage(exc) }
}
const pollRefresh = noOverlap(refresh)
const confirmAuthorization = async () => {
  const isAttachMode = !props.authorize && !!props.resource
  if (busy.value || workflowId.value || !spendValid.value) return
  if (isAttachMode && !attachConfirmed.value) return
  const token = generation
  const terms = {
    ...configuration.value,
    request_key: authorizationKey,
    input_description: isAttachMode ? attachInputDescription.value : props.inputDescription,
    ...(isAttachMode
      ? { resources: [props.resource] }
      : { input_fingerprint: props.inputFingerprint }),
    max_requests: maxRequests.value,
    max_seconds: maxMinutes.value * 60,
    confirmed: true
  }
  if (spendEnabled.value && !configuration.value?.quotas?.managed) terms.spend = { currency:'USD', budget_usd:budgetUsd.value, reserve_usd:reserveUsd.value, input_usd_per_million:inputRate.value, output_usd_per_million:outputRate.value, price_reference:priceReference.value.trim() }
  busy.value = true; error.value = ''
  try {
    const response = await authorizeWorkflow(terms)
    if (isUnmounted || token !== generation) return
    workflowId.value = response.data.workflow_id
    attachingExisting.value = false
    attachConfirmed.value = false
    applyStatus(response.data)
  } catch (exc) { if (!isUnmounted && token === generation) error.value = errorMessage(exc) } finally { if (!isUnmounted) busy.value = false }
}
const renew = async () => {
  if (busy.value || !status.value?.admission_closed || !renewSpendValid.value) return
  const token = ++generation, id = workflowId.value
  busy.value = true; error.value = ''
  try {
    const response = await reauthorizeWorkflow(id, {
      max_requests: renewRequests.value, max_seconds: renewMinutes.value * 60,
      confirmed: true, acknowledge_unknown: acknowledgeUnknown.value, request_key: renewalKey,
      ...(status.value.spend ? {budget_usd:renewBudget.value} : {})
    })
    if (isUnmounted || token !== generation) return
    applyStatus(response.data); renewalKey = generateRequestKey(); acknowledgeUnknown.value = false
  } catch (exc) { if (!isUnmounted && token === generation) error.value = errorMessage(exc) }
  finally { if (!isUnmounted) busy.value = false }
}
const stop = async () => {
  const token = generation, id = workflowId.value
  busy.value = true; error.value = ''
  try { const response = await stopWorkflow(id); if (isUnmounted || token !== generation) return; applyStatus(response.data); emit('stopped') }
  catch (exc) { if (!isUnmounted && token === generation) error.value = errorMessage(exc) } finally { if (!isUnmounted) busy.value = false }
}
watch([renewRequests, renewMinutes, acknowledgeUnknown, renewBudget], () => { renewalKey = generateRequestKey() })
watch([maxRequests, maxMinutes, spendEnabled, budgetUsd, reserveUsd, inputRate, outputRate, priceReference], () => {
  if (!workflowId.value) { generation++; authorizationKey = generateRequestKey() }
})
watch(() => props.resource, () => {
  generation++
  workflowId.value = null
  status.value = null
  attachingExisting.value = false
  attachConfirmed.value = false
  renewalKey = generateRequestKey()
  authorizationKey = generateRequestKey()
  acknowledgeUnknown.value = false
  pollRefresh()
})
watch(() => [props.inputDescription,props.inputFingerprint], () => {
  generation++; workflowId.value = null; status.value = null; authorizationKey = generateRequestKey(); emit('authorized', null)
})
watch([() => props.estimateContext, () => props.authorize, workflowId], scheduleEstimate, { deep: true })
onMounted(async () => {
  window.addEventListener('crowdlens:model-changed', handleModelChanged)
  scheduleEstimate()
  await loadConfiguration()
  if (isUnmounted) return
  await pollRefresh()
  if (isUnmounted) return
  timer = setInterval(pollRefresh, 2000)
})
onUnmounted(() => {
  isUnmounted = true
  generation++
  estimateGeneration++
  configGeneration++
  clearEstimateTimer()
  window.removeEventListener('crowdlens:model-changed', handleModelChanged)
  if (timer) {
    clearInterval(timer)
    timer = null
  }
})
</script>

<style scoped>
.workflow-controls { padding: .8rem 1.2rem; border: 1px solid #bbc6d2; background: #f6f8fb; color: #1f2a36; font: 13px/1.6 system-ui, sans-serif; overflow-wrap: anywhere; }
.allowance-inputs { display: flex; flex-wrap: wrap; gap: .8rem; align-items: end; }
.allowance-inputs label { display: grid; gap: .2rem; }
input[type="checkbox"] { width: auto; }
fieldset { margin-top: .6rem; border: 1px solid #bbc6d2; }
.spend-toggle { display: block; margin-top: .8rem; }
input { width: 9rem; padding: .3rem; }
button { min-height: 44px; padding: .4rem .8rem; cursor: pointer; }
button:disabled { cursor: default; opacity: .6; }
.workflow-stop { background: #772b24; border: 1px solid #772b24; color: white; }
.attach-existing-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .6rem 1rem; }
.attach-workflow-form { margin-top: .8rem; padding-top: .8rem; border-top: 1px solid #d4dde7; display: grid; gap: .5rem; }
.attach-confirm { display: flex; align-items: center; gap: .45rem; font-weight: 600; }
.runtime-estimate { display: flex; flex-wrap: wrap; align-items: center; gap: .45rem .65rem; margin: .5rem 0 .65rem; padding: .5rem .7rem; border: 1px solid #cbd5e1; border-radius: 4px; background: #eef4fa; font-size: 12.5px; }
.runtime-estimate-summary { font-weight: 600; color: #1f2a36; }
.runtime-estimate-tier { padding: .1rem .45rem; border-radius: 999px; background: #dce7f3; color: #254b73; font-size: 11.5px; font-weight: 600; }
.apply-estimate-btn { min-height: 32px; padding: .25rem .6rem; font-size: 12px; background: #fff; color: #254b73; border: 1px solid #254b73; border-radius: 4px; }
</style>
