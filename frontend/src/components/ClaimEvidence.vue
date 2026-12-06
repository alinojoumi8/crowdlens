<template>
  <details v-if="checks.length" class="claim-evidence" :open="hasHighlightedClaim || undefined">
    <summary>Source checks · {{ checks.length }} claims/passages · {{ reviewCount }} need review</summary>
    <p class="explanation">Model judgments on retrieved source excerpts, not a complete factual audit. Shadow checks do not change the report. Expand a claim to inspect its original text and source locations.</p>
    <details
      v-for="(check, index) in checks"
      :key="claimKey(check, index)"
      class="claim"
      :class="{
        'claim-active': activeClaimId && activeClaimId === claimKey(check, index),
        'claim-graph-matched': highlightedSet.has(claimKey(check, index))
      }"
      :open="highlightedSet.has(claimKey(check, index)) || undefined"
    >
      <summary>
        <strong :class="check.outcome === 'supported' ? 'supported' : 'review'">{{ label(check.outcome) }}</strong> — {{ check.claim_text || 'Unreviewed passage; no reliable claim extracted' }}
        <span v-if="highlightedSet.has(claimKey(check, index))" class="graph-match-tag">Matched in graph</span>
      </summary>
      <div v-if="interactiveGraph" class="claim-forensic-bar">
        <button
          type="button"
          class="claim-graph-btn"
          :class="{ active: activeClaimId === claimKey(check, index) }"
          @click.stop="emitFocusClaim(check, index)"
        >
          {{ activeClaimId === claimKey(check, index) ? 'Highlighted in graph' : 'Highlight in graph' }}
        </button>
      </div>
      <p v-if="check.reason">Review reason: {{ check.reason }}</p>
      <p v-if="check.retrieval_limited">The source search reached its size limit. Additional documents may contain relevant context.</p>
      <p v-if="!check.sources?.length">No original source linked. This statement remains unverified.</p>
      <article v-for="source in check.sources || []" :key="source.evidence_id" class="source">
        <p><strong>{{ source.filename || source.document_id }}</strong> · page {{ source.locator?.page ?? 'not recorded' }} · chunk {{ source.locator?.chunk_index ?? source.episode_id }}</p>
        <p>{{ source.judgment ? label(source.judgment.choice) : 'Not evaluated' }}<span v-if="source.precheck"> · {{ source.precheck }}</span></p>
        <blockquote>{{ source.excerpt }}</blockquote>
        <small>Document {{ source.document_id }} · {{ source.evidence_id }} · SHA-256 {{ source.source_hash }}</small>
      </article>
    </details>
  </details>
</template>

<script setup>
import { computed } from 'vue'
const props = defineProps({
  checks: { type: Array, default: () => [] },
  interactiveGraph: { type: Boolean, default: false },
  activeClaimId: { type: String, default: '' },
  highlightedClaimIds: { type: Array, default: () => [] },
  scopePrefix: { type: String, default: 'claim' }
})
const emit = defineEmits(['focus-claim'])
const reviewCount = computed(() => props.checks.filter(c => c.outcome !== 'supported').length)
const highlightedSet = computed(() => new Set(props.highlightedClaimIds || []))
const claimKey = (check, index) => String(check?.claim_id || `${props.scopePrefix}:${index}`)
const hasHighlightedClaim = computed(() =>
  props.checks.some((check, idx) => highlightedSet.value.has(claimKey(check, idx)))
)
const emitFocusClaim = (check, index) => {
  emit('focus-claim', {
    claimId: claimKey(check, index),
    claimText: check?.claim_text || '',
    outcome: check?.outcome || 'unverified',
    sources: Array.isArray(check?.sources) ? check.sources : []
  })
}
const label = value => ({ supported: 'Supported by retrieved source', contradicted: 'Contradicted — review', conflicting: 'Conflicting sources — review', insufficient: 'Insufficient source support', unverified: 'Unverified — review' })[value] || 'Unverified — review'
</script>

<style scoped>
.claim-evidence { margin: 1rem 0; padding: 1rem; border: 1px solid #ccd4df; border-radius: 6px; background: #f8fafc; color: #25334a; }
summary { cursor: pointer; line-height: 1.6; overflow-wrap: anywhere; }
.explanation, small { color: #526078; }
.claim { padding: .75rem 0; border-top: 1px solid #dce2eb; }
.claim-active, .claim-graph-matched { border-left: 3px solid #ff4500; padding-left: .65rem; background: #fff9f5; border-radius: 0 4px 4px 0; }
.graph-match-tag { display: inline-block; margin-left: .5rem; padding: 1px 6px; border-radius: 999px; background: #fff5ef; border: 1px solid #fdba74; color: #c2410c; font-size: .72rem; font-weight: 600; }
.claim-forensic-bar { margin: .4rem 0 .25rem; }
.claim-graph-btn { padding: 3px 9px; border: 1px solid #d1d5db; border-radius: 4px; background: #ffffff; color: #171717; font-size: .75rem; font-weight: 600; cursor: pointer; }
.claim-graph-btn:hover, .claim-graph-btn.active { border-color: #ff4500; background: #fff5ef; color: #c2410c; }
.supported { color: #276449; } .review { color: #854b12; }
.source { margin: .75rem 0; padding: .75rem; background: white; border-left: 3px solid #9aa9bc; }
blockquote { white-space: pre-wrap; overflow-wrap: anywhere; margin: .75rem 0; line-height: 1.6; max-height: 24rem; overflow: auto; }
small { overflow-wrap: anywhere; }
</style>
