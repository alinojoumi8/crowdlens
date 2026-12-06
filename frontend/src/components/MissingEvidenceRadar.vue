<template>
  <section v-if="graphId" class="radar-card" aria-label="Missing Evidence Radar">
    <div class="radar-header">
      <div class="radar-title-group">
        <span class="radar-title">Missing Evidence Radar</span>
        <span v-if="radar" class="radar-badge" :class="`level-${radar.readiness_level}`">
          {{ levelLabel(radar.readiness_level) }} · {{ radar.score }}/100
        </span>
      </div>
      <div class="radar-controls">
        <button type="button" class="radar-btn" :disabled="loading" @click="loadRadar">
          {{ loading ? 'Scanning…' : 'Rescan' }}
        </button>
        <button type="button" class="radar-btn" @click="collapsed = !collapsed">
          {{ collapsed ? 'Show' : 'Hide' }}
        </button>
      </div>
    </div>

    <div v-if="!collapsed" class="radar-body">
      <p v-if="loading && !radar" class="radar-muted">Scanning graph coverage and stakeholder balance…</p>
      <p v-else-if="loadError" class="radar-muted">{{ loadError }}</p>

      <template v-else-if="radar">
        <div class="radar-metrics">
          <span>{{ radar.summary.node_count }} entities</span>
          <span>{{ radar.summary.edge_count }} relations</span>
          <span>Stance links: {{ radar.summary.stance_balance.supportive }} support / {{ radar.summary.stance_balance.opposing }} oppose</span>
          <span>{{ radar.summary.distinct_sources }} source(s)</span>
        </div>

        <p v-if="!radar.blind_spots.length" class="radar-ok">
          No structural blind spots flagged across coverage, stance balance, or scenario requirements.
        </p>

        <ul v-else class="radar-list">
          <li
            v-for="spot in radar.blind_spots"
            :key="spot.id"
            class="radar-item"
            :class="`sev-${spot.severity}`"
          >
            <div class="spot-head">
              <span class="sev-pill" :class="`sev-${spot.severity}`">{{ spot.severity }}</span>
              <strong>{{ spot.title }}</strong>
            </div>
            <p class="spot-detail">{{ spot.detail }}</p>
            <p class="spot-rec"><strong>Suggested addition:</strong> {{ spot.recommendation }}</p>
            <div v-if="spot.affected_entities?.length" class="spot-entities">
              <span v-for="name in spot.affected_entities" :key="name" class="entity-tag">{{ name }}</span>
            </div>
          </li>
        </ul>

        <p class="radar-note">{{ radar.honest_note }}</p>
      </template>
    </div>
  </section>
</template>

<script setup>
import { ref, watch, onMounted } from 'vue'
import { getGraphEvidenceRadar } from '../api/graph'

const props = defineProps({
  graphId: { type: String, default: '' },
  projectId: { type: String, default: '' },
  requirement: { type: String, default: '' }
})

const radar = ref(null)
const loading = ref(false)
const loadError = ref('')
const collapsed = ref(false)

const levelLabel = (level) => ({
  strong: 'Strong coverage',
  moderate: 'Moderate coverage',
  gaps_detected: 'Blind spots detected'
}[level] || 'Scanned')

const loadRadar = async () => {
  if (!props.graphId) return
  loading.value = true
  loadError.value = ''
  try {
    const params = {}
    if (props.projectId) params.project_id = props.projectId
    if (props.requirement) params.requirement = props.requirement
    const res = await getGraphEvidenceRadar(props.graphId, params)
    if (res?.success && res.data) {
      radar.value = res.data
    } else {
      loadError.value = res?.error || 'Could not compute evidence radar.'
    }
  } catch (err) {
    loadError.value = err?.response?.data?.error || err?.message || 'Could not compute evidence radar.'
  } finally {
    loading.value = false
  }
}

watch(() => [props.graphId, props.projectId, props.requirement], () => {
  if (props.graphId) loadRadar()
})

onMounted(() => {
  if (props.graphId) loadRadar()
})
</script>

<style scoped>
.radar-card {
  margin-bottom: 16px;
  padding: 14px 16px;
  border: 1px solid #E5E7EB;
  border-radius: 8px;
  background: #FFFFFF;
}

.radar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.radar-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.radar-title {
  font-size: 0.88rem;
  font-weight: 700;
  color: #171717;
}

.radar-badge {
  padding: 2px 8px;
  border-radius: 999px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.68rem;
  font-weight: 700;
}

.level-strong { background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; }
.level-moderate { background: #FFFBEB; color: #B45309; border: 1px solid #FDE68A; }
.level-gaps_detected { background: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA; }

.radar-controls {
  display: flex;
  gap: 6px;
}

.radar-btn {
  padding: 4px 9px;
  border: 1px solid #D1D5DB;
  border-radius: 5px;
  background: #F9FAFB;
  color: #171717;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.68rem;
  font-weight: 600;
  cursor: pointer;
}

.radar-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.radar-body {
  margin-top: 10px;
}

.radar-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 10px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.7rem;
  color: #4B5563;
}

.radar-muted {
  margin: 0;
  font-size: 0.8rem;
  color: #6B7280;
}

.radar-ok {
  margin: 0 0 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #ECFDF5;
  color: #065F46;
  font-size: 0.8rem;
}

.radar-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.radar-item {
  padding: 10px 12px;
  border-radius: 6px;
  border: 1px solid #E5E7EB;
  background: #FAFAFA;
}

.radar-item.sev-high { border-left: 3px solid #DC2626; background: #FEF2F2; }
.radar-item.sev-medium { border-left: 3px solid #D97706; background: #FFFBEB; }
.radar-item.sev-info { border-left: 3px solid #6B7280; }

.spot-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 0.82rem;
  color: #171717;
}

.sev-pill {
  padding: 1px 6px;
  border-radius: 4px;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.62rem;
  font-weight: 700;
  text-transform: uppercase;
}

.sev-pill.sev-high { background: #FEE2E2; color: #991B1B; }
.sev-pill.sev-medium { background: #FEF3C7; color: #92400E; }
.sev-pill.sev-info { background: #E5E7EB; color: #374151; }

.spot-detail,
.spot-rec {
  margin: 5px 0 0;
  font-size: 0.78rem;
  line-height: 1.45;
  color: #374151;
}

.spot-entities {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.entity-tag {
  padding: 2px 6px;
  border-radius: 4px;
  background: #FFFFFF;
  border: 1px solid #D1D5DB;
  font-family: 'JetBrains Mono', monospace;
  font-size: 0.66rem;
  color: #171717;
}

.radar-note {
  margin: 10px 0 0;
  font-size: 0.72rem;
  color: #6B7280;
}
</style>
