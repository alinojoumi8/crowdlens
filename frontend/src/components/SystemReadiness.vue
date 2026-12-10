<template>
  <section class="readiness" aria-label="System readiness">
    <h2>{{ headline }}</h2>
    <p v-if="error" role="alert">Status unavailable. Check the backend and refresh; readiness is unknown.</p>
    <template v-else-if="data">
      <p>These checks do not generate content or test inference.</p>
      <dl>
        <dt>Generation · {{ data.llm?.model || 'No model' }}</dt>
        <dd>
          {{ words(data.llm?.state) }} — {{ data.llm?.message }}
          <p v-if="data.llm?.model_warning" class="advisory">{{ data.llm.model_warning }}</p>
          <p v-if="data.llm?.state === 'missing_model' && data.llm?.install_command" class="action-hint">
            Install with <code>{{ data.llm.install_command }}</code>
            <template v-if="data.llm?.suggested_models?.length">
              or set <code>LLM_MODEL_NAME</code> to an installed model ({{ data.llm.suggested_models.slice(0, 3).join(', ') }}).
            </template>
          </p>
          <div v-if="data.llm?.local_selectable && orderedLocalModels.length" class="local-model-selector">
            <select
              v-model="selectedLocalModel"
              aria-label="Installed local model"
              :disabled="busy || selectingModel"
            >
              <option v-for="modelName in orderedLocalModels" :key="modelName" :value="modelName">
                {{ modelName }}
              </option>
            </select>
            <button
              type="button"
              class="select-local-model-btn"
              :disabled="busy || selectingModel || !selectedLocalModel"
              @click="selectLocalModel"
            >
              {{ selectingModel ? 'Switching…' : 'Use model' }}
            </button>
          </div>
          <p v-if="selectStatus" class="select-status" role="status">{{ selectStatus }}</p>
          <p v-if="selectError" class="select-error" role="alert">{{ selectError }}</p>
        </dd>
        <dt>Embeddings · {{ data.embedding?.model || 'No model' }}</dt>
        <dd>
          {{ words(data.embedding?.state) }} — {{ data.embedding?.message || data.embedding?.error }}
          <p v-if="data.embedding?.state === 'missing_model' && data.embedding?.install_command" class="action-hint">
            Install with <code>{{ data.embedding.install_command }}</code>
          </p>
        </dd>
        <dt>Source graph / Saved data</dt>
        <dd>{{ data.neo4j?.healthy ? 'Available' : 'Unavailable' }} / {{ data.control_db?.healthy ? 'Available' : 'Unavailable' }}</dd>
        <template v-for="area in data.disk?.areas || []" :key="area.name">
          <dt>{{ words(area.name) }}</dt>
          <dd>{{ area.free_bytes == null ? 'Free space unknown' : `${(area.free_bytes / 1024**3).toFixed(1)} GiB free` }} — {{ area.message }}</dd>
        </template>
      </dl>
      <p class="hint">Checked {{ checkedAt }}. Provider and storage results are cached for up to one minute.</p>
    </template>
    <button :disabled="busy || selectingModel" @click="manualRefresh">{{ busy ? 'Checking…' : 'Refresh status' }}</button>
  </section>
</template>
<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import service from '../api'
const data = ref(null), error = ref(false), busy = ref(false), checkedAt = ref('')
const selectedLocalModel = ref(''), selectingModel = ref(false), selectStatus = ref(''), selectError = ref('')
let active = true, timer, lastObservedModel = null
function schedule() { clearTimeout(timer); timer = setTimeout(() => { if (!active) return; if (!document.hidden && !selectingModel.value) refresh(); else schedule() }, 60000) }
const words = value => String(value || 'unverified').replaceAll('_', ' ')
const headline = computed(() => error.value ? 'Readiness unknown' : !data.value ? 'Checking readiness' : ({ready:'Checks passed', warning:'Storage warning', unverified:'Readiness unverified', checking:'Checking readiness'}[data.value.readiness] || 'Needs attention'))
const orderedLocalModels = computed(() => {
  const llm = data.value?.llm
  const installed = Array.isArray(llm?.installed_models) ? llm.installed_models.filter(Boolean) : []
  if (!installed.length) return []
  const installedSet = new Set(installed)
  const suggested = Array.isArray(llm?.suggested_models) ? llm.suggested_models.filter(m => installedSet.has(m)) : []
  const seen = new Set()
  const ordered = []
  for (const modelName of [...suggested, ...installed]) {
    if (!seen.has(modelName)) {
      seen.add(modelName)
      ordered.push(modelName)
    }
  }
  return ordered
})
function syncSelectedLocalModel(llm, { force = false, preferred = '' } = {}) {
  const models = orderedLocalModels.value
  if (!llm?.local_selectable || !models.length) {
    selectedLocalModel.value = ''
    lastObservedModel = llm?.model ?? null
    return
  }
  const currentModel = llm?.model || ''
  const modelChanged = lastObservedModel !== currentModel
  lastObservedModel = currentModel
  if (!force && !modelChanged && selectedLocalModel.value && models.includes(selectedLocalModel.value)) {
    return
  }
  if (preferred && models.includes(preferred)) {
    selectedLocalModel.value = preferred
    return
  }
  if (llm.state === 'missing_model') {
    const firstSuggested = Array.isArray(llm.suggested_models)
      ? llm.suggested_models.find(m => models.includes(m))
      : ''
    selectedLocalModel.value = firstSuggested || models[0]
    return
  }
  selectedLocalModel.value = models.includes(currentModel) ? currentModel : models[0]
}
async function refresh({ preserveFeedback = false } = {}) {
  if (busy.value) return
  busy.value = true
  if (!preserveFeedback) {
    selectStatus.value = ''
    selectError.value = ''
  }
  clearTimeout(timer)
  try {
    const response = await service.get('/api/status', { timeout: 15000 })
    if (active) {
      data.value = response.data
      error.value = false
      checkedAt.value = new Date().toLocaleTimeString()
      syncSelectedLocalModel(response.data?.llm)
    }
  } catch { if (active) { error.value = true; data.value = null } }
  finally { if (active) { busy.value = false; schedule() } }
}
function manualRefresh() {
  refresh({ preserveFeedback: false })
}
async function selectLocalModel() {
  if (busy.value || selectingModel.value || !selectedLocalModel.value) return
  const targetModel = selectedLocalModel.value
  selectingModel.value = true
  clearTimeout(timer)
  selectError.value = ''
  selectStatus.value = ''
  try {
    const res = await service.post('/api/status/select-local-model', { model: targetModel })
    if (!active) return
    const payload = res?.data || {}
    const activeModel = payload.model || targetModel
    if (payload.llm && data.value) {
      data.value = { ...data.value, llm: payload.llm }
    }
    syncSelectedLocalModel(data.value?.llm, { force: true, preferred: activeModel })
    selectStatus.value = `Switched active local model to ${activeModel}.`
    window.dispatchEvent(new CustomEvent('crowdlens:model-changed', {
      detail: {
        provider: payload.provider || data.value?.llm?.provider || '',
        model: activeModel
      }
    }))
    await refresh({ preserveFeedback: true })
  } catch (exc) {
    if (active) {
      selectError.value = exc?.response?.data?.message || exc?.response?.data?.error || exc?.message || 'Failed to switch local model.'
      schedule()
    }
  } finally {
    if (active) selectingModel.value = false
  }
}
onMounted(() => refresh())
onUnmounted(() => { active = false; clearTimeout(timer) })
</script>
<style scoped>
.readiness { margin: 1rem 0 1.5rem; padding: 1rem; border: 1px solid #b9bec3; border-radius: 6px; background: #fff; }
h2 { font-size: 1.25rem; margin-bottom: .75rem; }
p, dd { line-height: 1.5; overflow-wrap: anywhere; }
dt { margin-top: .8rem; font-weight: 600; }
dd { margin: .2rem 0 0; }
.hint { margin-top: .9rem; color: #535b65; font-size: .8rem; }
.advisory { margin: .45rem 0 0; padding: .45rem .65rem; border-left: 3px solid #b45309; background: #fffbeb; color: #7c2d12; font-size: .88rem; border-radius: 0 4px 4px 0; }
.action-hint { margin: .4rem 0 0; color: #1f2937; font-size: .88rem; }
.action-hint code { padding: .1rem .35rem; background: #f3f4f6; border: 1px solid #d1d5db; border-radius: 3px; font-family: 'JetBrains Mono', monospace; font-size: .82rem; }
.local-model-selector { display: flex; flex-wrap: wrap; align-items: center; gap: .45rem; margin-top: .5rem; }
.local-model-selector select { min-height: 36px; max-width: 100%; padding: .3rem .5rem; border: 1px solid #9ca3af; border-radius: 4px; background: #fff; color: #111827; font-size: .85rem; }
.select-local-model-btn { margin-top: 0; min-height: 36px; padding: .35rem .7rem; font-size: .85rem; }
.select-status { margin: .4rem 0 0; color: #166534; font-size: .85rem; }
.select-error { margin: .4rem 0 0; color: #b91c1c; font-size: .85rem; }
button { margin-top: .8rem; padding: .6rem .8rem; min-height: 44px; background: #f3f7fa; color: #254b73; border: 1px solid #254b73; border-radius: 4px; cursor: pointer; }
button:disabled { opacity: .6; cursor: default; }
button:focus-visible, select:focus-visible { outline: 3px solid #d89522; outline-offset: 3px; }
</style>
