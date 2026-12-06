<template>
  <div class="evidence-draft">
    <label v-if="savedProposals.length" class="saved-proposals">Saved proposals for this section
      <select :value="proposal?.proposal_id || ''" :disabled="busy" @change="openSaved($event.target.value)">
        <option value="">Choose a saved proposal</option>
        <option v-for="saved in savedProposals" :key="saved.proposal_id" :value="saved.proposal_id">{{ new Date(saved.created_at).toLocaleString() }} · {{ words(saved.state) }}</option>
      </select>
    </label>
    <p v-if="!proposal" class="draft-intro">Create a separate proposal for this section using its sources. Your original report is preserved.</p>
    <details v-if="!proposal" class="focused-form summary-selection" :open="summarySelectionRequired">
      <summary>Choose the summary passage for this section</summary>
      <p v-if="summarySelectionRequired">The summary paraphrases this section, so select the exact passage to update below (up to 2,000 characters) before drafting. Only that passage may change; its replacement is limited to 600 characters and must pass source review.</p>
      <p v-else>If the summary paraphrases this section, copy its exact passage below (up to 2,000 characters). Only that passage may change; its replacement is limited to 600 characters and must pass source review. Leave blank to use an exact section match when available.</p>
      <p v-if="summaryText"><strong>Current summary:</strong> {{ summaryText }}</p>
      <div v-if="canUseFullSummary || summaryPassageChips.length" class="summary-quick-picks" aria-label="Quick summary passage selection">
        <button
          v-if="canUseFullSummary"
          type="button"
          class="secondary summary-chip"
          data-test="use-full-summary"
          :disabled="busy || !!requestPayload"
          @click="selectSummaryPassage(summaryText.trim())"
        >
          Use full summary
        </button>
        <button
          v-for="(passage, pIdx) in summaryPassageChips"
          :key="pIdx"
          type="button"
          class="secondary summary-chip"
          data-test="summary-sentence-chip"
          :disabled="busy || !!requestPayload"
          @click="selectSummaryPassage(passage)"
        >
          {{ passage.length > 90 ? `${passage.slice(0, 87)}…` : passage }}
        </button>
      </div>
      <label :for="`${saveHelpId}-summary`">Summary passage to update</label>
      <textarea :id="`${saveHelpId}-summary`" v-model="summarySelection" :disabled="busy || !!requestPayload" maxlength="2000" rows="3" />
      <p v-if="summarySelectionHint" class="summary-hint" :class="{ 'summary-hint-error': isSummarySelectionInvalid }" role="status">{{ summarySelectionHint }}</p>
    </details>
    <button v-if="!proposal" data-test="create-proposal" :disabled="!canStartFullDraft" @click="create">
      {{ busy ? 'Starting draft…' : error ? 'Retry request' : 'Draft with sources' }}
    </button>
    <details v-if="!proposal" class="focused-form">
      <summary>Correct source-backed wording</summary>
      <p>Choose a date/number correction or replace one short statement. Copy its supporting quotation from the original document. The full before/after section is shown for review. Model checks can miss errors; surrounding text and the summary remain unverified.</p>
      <form @submit.prevent="create(true)">
        <label :for="`${saveHelpId}-kind`">Correction type</label>
        <select :id="`${saveHelpId}-kind`" v-model="correctionKind" :disabled="busy || !!requestPayload">
          <option value="numeric">Date or number</option>
          <option value="wording">One statement</option>
        </select>
        <label :for="`${saveHelpId}-old`">Current wording</label>
        <input :id="`${saveHelpId}-old`" v-model="correction.old_text" :disabled="busy || !!requestPayload" :maxlength="correctionKind === 'wording' ? 600 : 200" required />
        <label :for="`${saveHelpId}-new`">Corrected wording</label>
        <input :id="`${saveHelpId}-new`" v-model="correction.new_text" :disabled="busy || !!requestPayload" :maxlength="correctionKind === 'wording' ? 600 : 200" required />
        <label :for="`${saveHelpId}-quote`">Original source quotation</label>
        <textarea :id="`${saveHelpId}-quote`" v-model="correction.source_quote" :disabled="busy || !!requestPayload" maxlength="1500" required />
        <button type="submit" :disabled="busy">{{ busy ? 'Checking correction…' : 'Check focused correction' }}</button>
      </form>
    </details>
    <button v-if="!proposal && requestPayload && !busy" class="secondary" @click="fresh">New proposal</button>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <section v-if="proposal" aria-label="Evidence draft review" class="review-panel">
      <div class="review-heading">
        <h4>Review proposed changes</h4>
        <span class="status" role="status" aria-live="polite">{{ statusLabel }}</span>
      </div>
      <p class="review-note">Compare the wording and inspect its sources. Saving creates a separate report that remains Needs review. Model checks can miss errors.</p>
      <p v-if="proposal.focused_correction" class="focused-summary">Focused correction: {{ proposal.focused_correction.old_text }} → {{ proposal.focused_correction.new_text }} · {{ proposal.replacement_count ?? 'Pending' }} occurrences. Only this correction is checked; all inherited text remains unverified.</p>
      <p v-if="proposal.focused_audit">Focused source check: {{ words(proposal.focused_audit.outcome) }} — {{ proposal.focused_audit.detail }}. This is a model judgment.</p>
      <ol class="review-guide" aria-label="Proposal review steps"><li>Compare the wording</li><li>Check claims against sources</li><li>Save a revision or keep the original</li></ol>
      <h5 class="review-step">1 / Compare the wording</h5>
      <div v-if="proposal.before?.section" class="comparison" aria-label="Section comparison">
        <article><h5>Original section</h5><SafeMarkdown :content="proposal.before.section" /></article>
        <article><h5>Proposed section</h5><SafeMarkdown :content="proposal.after?.section || (active ? 'Draft in progress…' : 'No proposed section available.')" /></article>
      </div>
      <details v-if="proposal.before?.summary" class="summary-comparison" open>
        <summary>Compare summaries{{ proposal.summary_unchanged ? ' · unchanged' : '' }}</summary>
        <div class="comparison" aria-label="Summary comparison">
          <article><h5>Original summary</h5><p>{{ proposal.before.summary }}</p></article>
          <article><h5>Proposed summary</h5><p>{{ proposal.after?.summary || (active ? 'Draft in progress…' : 'No proposed summary available.') }}</p></article>
        </div>
      </details>
      <p v-if="proposal.before?.summary_scope_contract?.unmapped_summary_requires_review">Summary scope needs review: no unique passage maps to this section. The original summary is retained. Start a new proposal and choose its summary passage. This mapping gap alone does not establish a factual contradiction.</p>
      <p v-if="proposal.summary_selection" aria-label="Selected summary scope">You selected this summary passage: “{{ proposal.summary_selection }}”. Selection defines what may change; it does not establish source support.</p>
      <p v-if="!proposal.focused_correction" class="review-note">This review covers the selected section and its selected summary passage. Other sections, untouched summary text and forecast probabilities remain inherited and unverified by this review.</p>
      <p v-if="proposal.summary_assessment" aria-label="AI summary assessment">AI summary assessment: {{ words(proposal.summary_assessment.outcome) }} — {{ proposal.summary_assessment.detail }} This is a model judgment, not factual certification.</p>
      <nav v-if="proposal.summary_assessment?.evidence_ids?.length" aria-label="Summary assessment sources" class="claim-sources">
        <a v-for="id in proposal.summary_assessment.evidence_ids" :key="id" :href="`#${sourceAnchor(id)}`" @click.prevent="revealSource(id)">{{ citationNumber(id) ? `Read Source ${citationNumber(id)}` : 'Read retrieved source' }}</a>
      </nav>
      <ul v-if="proposal.findings?.length" class="findings" aria-label="Review findings">
        <li v-for="(finding, index) in proposal.findings" :key="index">
          <strong>{{ finding.blocking ? 'Blocks saving' : 'Review needed' }}:</strong>
          {{ finding.code === 'summary_inconsistent' && !proposal.summary_assessment ? 'Summary consistency not established by AI audit' : words(finding.code) }}<span v-if="Number.isInteger(finding.paragraph_index)"> (paragraph {{ finding.paragraph_index + 1 }})</span><span v-if="finding.detail"> — {{ finding.detail }}</span>
          <p v-if="finding.next_action">Next step: {{ finding.next_action }}</p>
        </li>
      </ul>
      <details v-if="proposal.ledger?.length" class="ledger" open>
        <summary>2 / Check claims · {{ proposal.ledger.length }} statements</summary>
        <details v-for="claim in proposal.ledger" :key="claim.claim_id" class="claim">
          <summary>{{ words(claim.kind) }} — {{ claimPreview(claim.text) }}</summary>
          <p class="claim-text">{{ claim.text }}</p>
          <nav v-if="claim.citation_ids?.length" aria-label="Claim sources" class="claim-sources">
            <a v-for="id in claim.citation_ids" :key="id" :href="`#${sourceAnchor(id)}`" @click.prevent="revealSource(id)">Read Source {{ citationNumber(id) }}</a>
          </nav>
          <p v-if="claim.attribution">Attributed to {{ claim.attribution }}</p>
          <p v-if="claim.premise_claim_ids?.length">Analysis based on: {{ claim.premise_claim_ids.join(', ') }}. Unresolved premises still require review.</p>
          <p v-if="!claim.checks?.length">Source support has not been independently established.</p>
          <ClaimEvidence :checks="claim.checks || []" />
          <p class="identifier">{{ claim.claim_id }} · sources: {{ claim.citation_ids?.join(', ') || 'See linked premises' }}</p>
        </details>
      </details>
      <details v-if="proposal.source_completeness" open aria-label="Source coverage">
        <summary>Stored source coverage · {{ proposal.source_completeness.complete ? 'complete' : 'unresolved' }}</summary>
        <p>This checks the case version’s expected documents and stored passages. It does not establish extraction accuracy or factual support.</p>
        <div v-if="proposal.source_review" aria-label="Large source review">
          <p role="status">Source review: {{ proposal.source_review.completed_batches.length }} of {{ proposal.source_review.batch_count }} batches checked.</p>
          <p>The draft uses selected passages. Each batch is checked against the proposed section for missing or conflicting evidence. Model judgments can miss errors. Saving remains unavailable until all batches pass.</p>
          <button v-if="proposal.state === 'review_pending'" data-test="continue-source-review" :disabled="busy" @click="continueReview">Review next source batch</button>
          <p v-if="proposal.state === 'review_pending'">Progress is saved. Continuing uses your existing model allowance; it does not renew its limits.</p>
        </div>
        <p v-if="!proposal.source_completeness.inventory_available">The expected document inventory is unavailable.</p>
        <p v-if="proposal.source_completeness.corpus_limited">The source set exceeds the review limit.</p>
        <ul>
          <li v-for="document in proposal.source_completeness.documents" :key="document.document_id">
            {{ document.filename || document.document_id }} · {{ document.admitted_chunks }} of {{ document.expected_chunks ?? 'unknown' }} expected passages · {{ document.complete ? 'fully supplied to review' : 'coverage unresolved' }}
            <span v-if="!document.inventory_verified"> · extraction or passage inventory needs checking</span>
            <ul v-if="document.chunks.some(chunk => chunk.omitted_characters)">
              <li v-for="chunk in document.chunks.filter(chunk => chunk.omitted_characters)" :key="chunk.episode_id">{{ chunk.episode_id }} · {{ chunk.omitted_characters }} characters outside review</li>
            </ul>
          </li>
        </ul>
        <p v-if="proposal.source_completeness.rejected_sources.length">{{ proposal.source_completeness.rejected_sources.length }} source passage(s) could not be admitted. Restore their text before creating a new proposal.</p>
      </details>
      <details v-if="proposal.sources?.length" open>
        <summary>Read original sources · {{ proposal.sources.length }}</summary>
        <article v-for="source in proposal.sources" :key="source.evidence_id" :id="sourceAnchor(source.evidence_id)" class="source">
          <strong>{{ citationNumber(source.evidence_id) ? `Source ${citationNumber(source.evidence_id)} · ` : 'Retrieved context · ' }}{{ source.filename || source.document_id }}</strong>
          <span> · {{ source.locator?.page_end > source.locator?.page ? 'pages' : 'page' }} {{ source.locator?.page ?? 'not recorded' }}<template v-if="source.locator?.page_end > source.locator?.page">–{{ source.locator.page_end }}</template></span>
          <span v-if="source.locator?.chunk_index != null"> · chunk {{ source.locator.chunk_index }}</span>
          <blockquote tabindex="0" :aria-label="`Original excerpt from ${source.filename || source.document_id}`">{{ source.window }}</blockquote>
          <details><summary>Source provenance</summary><p class="identifier">{{ source.evidence_id }} · document {{ source.document_id }} · case version {{ source.case_version_id }}<br>{{ source.reconstruction ? 'Reconstructed text' : 'Original' }} SHA-256 {{ source.source_hash }}<br>Excerpt SHA-256 {{ source.window_hash }} · offsets {{ source.window_start }}–{{ source.window_end }} ({{ source.locator?.offset_basis || 'stored_chunk' }})</p>
            <template v-if="source.reconstruction">
              <p>Recovered from consecutive original chunks using exact, unambiguous overlaps. Page boundaries do not guarantee complete meaning.</p>
              <ul><li v-for="component in source.reconstruction.components" :key="component.episode_id" class="identifier">Original {{ component.episode_id }} · chunk {{ component.chunk_index }} · SHA-256 {{ component.source_hash }}</li></ul>
            </template>
          </details>
        </article>
      </details>
      <details v-if="proposal.limitations?.length" class="limitations" open>
        <summary>Search and review limits</summary>
        <ul><li v-for="(limit, index) in proposal.limitations" :key="index">{{ words(limit) }}</li></ul>
      </details>
      <div v-if="proposal.state === 'failed'" role="status">
        <p>This draft could not finish. {{ words(proposal.error_code || '') }}.</p>
        <template v-if="proposal.audit_recovery?.available">
          <p>The draft and sources are saved. Retry only the unfinished audit in a separate proposal. The failed attempt stays available. Its delivery, usage or billing may be unknown.</p>
          <button data-test="retry-audit" :disabled="busy" @click="retryAudit">Retry saved audit</button>
          <p>This uses your existing model allowance and does not renew its time or request limits.</p>
        </template>
        <p v-else>You can start a new proposal.</p>
      </div>
      <p v-if="proposal.audit_retry">This proposal continues the saved audit from {{ proposal.audit_retry.proposal_id }}. Its draft was not regenerated.</p>
      <p v-if="proposal.state === 'stale'" role="status">The report or its sources changed. Start a new proposal to review current material.</p>
      <p v-if="proposal.state === 'accepting'" role="status">Saving was interrupted. Retry to finish saving or open the revision if it was already saved.</p>
      <HumanClaimReview v-if="proposal.proposal_digest && proposal.ledger?.length && !active"
        :report-id="reportId" :proposal-id="proposal.proposal_id" :proposal-digest="proposal.proposal_digest" />
      <h5 class="review-step">3 / Decide what to keep</h5>
      <p :id="saveHelpId" class="save-help" role="status">{{ saveHelp }}</p>
      <div class="actions">
        <button :aria-describedby="saveHelpId" :disabled="busy || !canSave" @click="accept">{{ proposal.state === 'accepting' ? 'Retry saving revision' : 'Save as new revision' }}</button>
        <button v-if="canReject" class="secondary" :disabled="busy" @click="reject">Keep original</button>
        <button v-if="!active && !busy" class="secondary" @click="fresh">New proposal</button>
        <button v-if="error" class="secondary" :disabled="busy" @click="refresh()">Refresh status</button>
        <a v-if="proposal.accepted_report_id" :href="`/report/${encodeURIComponent(proposal.accepted_report_id)}`" @click="openAcceptedRevision">Open saved revision</a>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, useId, onUnmounted, ref, watch } from 'vue'
import { createEvidenceProposal, getEvidenceProposal, listEvidenceProposals, acceptEvidenceProposal, continueEvidenceProposal, retryEvidenceAudit, rejectEvidenceProposal } from '../api/report'
import { isProposalAcceptable } from '../utils/evidenceProposal'
import { isDemoMode } from '../demo/demoConfig'
import SafeMarkdown from './SafeMarkdown.vue'
import ClaimEvidence from './ClaimEvidence.vue'
import HumanClaimReview from './HumanClaimReview.vue'
const claimPreview = text => text?.length > 240 ? `${text.slice(0, 240)}…` : text
const sourceAnchor = id => `${saveHelpId}-source-${proposal.value?.sources?.findIndex(source => source.evidence_id === id)}`
const revealSource = id => {
  const source = document.getElementById(sourceAnchor(id))
  if (!source) return
  source.parentElement.open = true
  source.scrollIntoView?.({ block: 'start' })
  source.querySelector('blockquote')?.focus({ preventScroll: true })
}
const props = defineProps({ reportId: String, sectionIndex: Number, initialProposalId: String, summaryText: String, sectionText: String })
const saveHelpId = useId()
const emit = defineEmits(['revision-created', 'close'])
const openAcceptedRevision = (event) => {
  if (!isDemoMode(import.meta.env) || !proposal.value?.accepted_report_id) return
  event.preventDefault()
  emit('revision-created', proposal.value.accepted_report_id)
}
const proposal = ref(null), busy = ref(false), error = ref('')
const savedProposals = ref([])
const correctionKind = ref('numeric')
const correction = ref({ old_text: '', new_text: '', source_quote: '' })
const requestPayload = ref(null)
const summarySelection = ref('')
const summarySelectionRequired = computed(() => {
  if (!props.summaryText || props.sectionText === undefined) return false
  const start = props.summaryText.indexOf(props.sectionText)
  return !props.sectionText || start < 0 || props.summaryText.indexOf(props.sectionText, start + 1) >= 0
})
const trimmedSummarySelection = computed(() => summarySelection.value.trim())
const canUseFullSummary = computed(() => {
  const clean = (props.summaryText || '').trim()
  return Boolean(clean && clean.length <= 2000)
})
const summaryPassageChips = computed(() => {
  const text = props.summaryText || ''
  if (!text.trim()) return []
  const parts = text.split(/(?<=[.!?])\s+|\n+/).map(part => part.trim()).filter(Boolean)
  const uniqueParts = []
  const seen = new Set()
  for (const part of parts) {
    if (part.length > 2000 || seen.has(part)) continue
    const first = text.indexOf(part)
    if (first >= 0 && text.indexOf(part, first + 1) < 0) {
      seen.add(part)
      uniqueParts.push(part)
    }
  }
  if (uniqueParts.length <= 1 && canUseFullSummary.value) return []
  return uniqueParts.slice(0, 8)
})
const summarySelectionState = computed(() => {
  const value = trimmedSummarySelection.value
  if (!value) return summarySelectionRequired.value ? 'required' : 'optional'
  if (value.length > 2000) return 'too_long'
  if (!props.summaryText) return 'valid'
  const first = props.summaryText.indexOf(value)
  if (first < 0) return 'not_found'
  if (props.summaryText.indexOf(value, first + 1) >= 0) return 'ambiguous'
  return 'valid'
})
const isSummarySelectionInvalid = computed(() => ['not_found', 'ambiguous', 'too_long'].includes(summarySelectionState.value))
const summarySelectionHint = computed(() => {
  if (summarySelectionState.value === 'required') return 'Choose the passage to review before starting this full-section proposal.'
  if (summarySelectionState.value === 'not_found') return 'This passage does not appear verbatim in the current summary.'
  if (summarySelectionState.value === 'ambiguous') return 'This passage appears more than once in the current summary. Include more surrounding text so it matches uniquely.'
  if (summarySelectionState.value === 'too_long') return 'Selected summary passage must be 2,000 characters or fewer.'
  if (summarySelectionState.value === 'valid' && props.summaryText) return 'Exact unique summary passage matched.'
  return ''
})
const canStartFullDraft = computed(() => {
  if (busy.value) return false
  if (requestPayload.value) return true
  return summarySelectionState.value === 'optional' || summarySelectionState.value === 'valid'
})
const selectSummaryPassage = (passage) => {
  if (busy.value || requestPayload.value) return
  summarySelection.value = passage
  error.value = ''
}
let auditRetryRequest = null
let generation = 0, timer = null, requestKey = null
const active = computed(() => ['queued', 'running'].includes(proposal.value?.state))
const canReject = computed(() => ['queued', 'running', 'review_pending', 'ready', 'blocked', 'stale', 'accepting'].includes(proposal.value?.state))
const canSave = computed(() => isProposalAcceptable(proposal.value) ||
  (proposal.value?.state === 'accepting' && isProposalAcceptable({ ...proposal.value, state: 'ready' })))
const saveHelp = computed(() => {
  if (busy.value) return 'Your request is being processed. Please wait.'
  if (active.value) return 'Saving is unavailable while the draft is being prepared.'
  if (proposal.value?.state === 'review_pending') return 'Saving is unavailable until every source batch has been checked. Continue the saved review above.'
  if (proposal.value?.state === 'accepted') return 'This proposal has been saved as a separate revision.'
  if (proposal.value?.state === 'rejected') return 'The original report was retained.'
  if (canSave.value) return 'After reviewing the wording and sources, save a separate revision. It will still need review.'
  if (proposal.value?.findings?.some(f => f.blocking)) return 'Saving is blocked by the findings above. Review them before creating a new proposal.'
  if (proposal.value?.state === 'stale') return 'Saving is unavailable because the report or sources changed. Create a new proposal.'
  if (proposal.value?.state === 'failed') return proposal.value.audit_recovery?.available
    ? 'Saving is unavailable until the saved audit finishes and passes its checks.'
    : 'Saving is unavailable because the draft failed. Create a new proposal.'
  return 'Saving is unavailable until the proposal is ready and its checks allow a revision.'
})
const citationNumber = id => [...new Set((proposal.value?.ledger || []).flatMap(c => c.citation_ids || []))].indexOf(id) + 1
const words = text => String(text).replaceAll('_', ' ')
const statusLabel = computed(() => ({ queued: 'Waiting', running: words(proposal.value.phase), review_pending: 'Source review unfinished', ready: 'Ready for your review', blocked: 'Changes required', accepted: 'Revision saved', rejected: 'Original retained', failed: 'Draft failed', stale: 'Sources changed', accepting: 'Save needs recovery' })[proposal.value?.state] || '')
const cacheKey = () => `evidence-proposal:${props.reportId}:${props.sectionIndex}`
const remember = () => { try { sessionStorage.setItem(cacheKey(), JSON.stringify({ requestKey, requestPayload: requestPayload.value, auditRetryRequest, proposalId: proposal.value?.proposal_id })) } catch { /* private browsing may disable storage */ } }
const stop = () => { clearTimeout(timer); timer = null }
const message = err => {
  const code = err.response?.data?.error || err.message || 'Request failed'
  return ({ invalid_summary_selection: 'Select an exact summary passage up to 2,000 characters.', summary_selection_required: 'Choose the exact summary passage for this section before starting a new proposal.', missing_or_ambiguous_summary_target: 'The selected passage must appear exactly once in the current summary.', audit_checkpoint_changed: 'The saved audit changed. Refresh its status before retrying.', audit_not_recoverable: 'This audit cannot be resumed safely. Start a new proposal.', report_busy: 'Another operation is using this report. Retry when it finishes.', capacity: 'Two drafts are already running. Retry when one finishes.', stale_parent: 'The original report changed. Start a new proposal.', stale_sources: 'The source documents changed. Start a new proposal.', revision_deleted: 'The saved revision was deleted and cannot be restored by retrying.', source_revalidation_unavailable: 'Sources are unavailable. Your proposal is saved; retry saving when the source service is available.' })[code] || words(code)
}
function schedule(token) {
  stop()
  if (token === generation && active.value) timer = setTimeout(() => refresh(token), 1000)
}
async function refresh(token = generation) {
  if (!proposal.value?.proposal_id || token !== generation) return
  try {
    const result = await getEvidenceProposal(props.reportId, proposal.value.proposal_id)
    if (token !== generation) return
    proposal.value = result.data; error.value = ''; remember(); schedule(token)
    if (!active.value) loadSaved(token)
  } catch (err) { if (token === generation) error.value = message(err) }
}
async function create(focused = false) {
  if (busy.value) return
  if (focused !== true && !canStartFullDraft.value) return
  const token = generation
  const selectedSummary = trimmedSummarySelection.value
  requestKey ||= crypto.randomUUID()
  requestPayload.value ||= { section_index: props.sectionIndex, request_key: requestKey,
    ...(focused !== true && selectedSummary ? { summary_selection: selectedSummary } : {}),
    ...(focused === true ? { focused_correction: { ...correction.value, ...(correctionKind.value === 'wording' ? { kind: 'wording' } : {}) } } : {}) }
  remember(); busy.value = true; error.value = ''
  try {
    const result = await createEvidenceProposal(props.reportId, requestPayload.value)
    if (token !== generation) return
    proposal.value = result.data; remember(); schedule(token); loadSaved(token)
  } catch (err) {
    if (token === generation) {
      error.value = message(err)
      const code = err.response?.data?.error
      if ((!err.response?.status || err.response.status === 400) && ['invalid_summary_selection', 'missing_or_ambiguous_summary_target', 'summary_selection_required'].includes(code)) {
        requestPayload.value = null
        requestKey = null
        remember()
      }
    }
  }
  finally { if (token === generation) busy.value = false }
}
async function accept() {
  if (busy.value || !canSave.value) return
  const token = ++generation
  stop()
  busy.value = true; error.value = ''
  try {
    const result = await acceptEvidenceProposal(props.reportId, proposal.value.proposal_id, proposal.value.proposal_digest)
    if (token !== generation) return
    proposal.value = { ...proposal.value, state: 'accepted', accepted_report_id: result.data.report_id }
    remember(); stop(); emit('revision-created', result.data.report_id)
  } catch (err) {
    if (token === generation) {
      error.value = message(err)
      const code = err.response?.data?.error
      if (['stale_parent', 'stale_sources'].includes(code)) proposal.value = { ...proposal.value, state: 'stale' }
      if (err.response?.status === 410) proposal.value = { ...proposal.value, state: 'failed', error_code: 'revision_deleted' }
    }
  }
  finally { if (token === generation) { busy.value = false; schedule(token) } }
}
async function continueReview() {
  if (busy.value || proposal.value?.state !== 'review_pending') return
  const token = generation
  busy.value = true; error.value = ''
  try {
    const result = await continueEvidenceProposal(props.reportId, proposal.value.proposal_id, proposal.value.proposal_digest)
    if (token !== generation) return
    proposal.value = result.data; remember(); schedule(token); loadSaved(token)
  } catch (err) { if (token === generation) error.value = message(err) }
  finally { if (token === generation) busy.value = false }
}
async function retryAudit() {
  if (busy.value || !proposal.value?.audit_recovery?.available) return
  const token = ++generation
  stop()
  auditRetryRequest ||= { proposalId: proposal.value.proposal_id, request_key: crypto.randomUUID(), recovery_digest: proposal.value.audit_recovery.digest }
  remember(); busy.value = true; error.value = ''
  try {
    const { proposalId, ...data } = auditRetryRequest
    const result = await retryEvidenceAudit(props.reportId, proposalId, data)
    if (token !== generation) return
    proposal.value = result.data; auditRetryRequest = null; remember(); schedule(token); loadSaved(token)
  } catch (err) {
    if (token !== generation) return
    error.value = message(err)
    const code = err.response?.data?.error
    if (['audit_checkpoint_changed', 'audit_not_recoverable', 'stale_parent', 'stale_sources', 'sources_unavailable', 'idempotency_conflict'].includes(code)) {
      auditRetryRequest = null; remember()
    }
  }
  finally { if (token === generation) busy.value = false }
}
async function reject() {
  if (busy.value) return
  const token = ++generation
  stop()
  busy.value = true; error.value = ''
  try {
    const result = await rejectEvidenceProposal(props.reportId, proposal.value.proposal_id)
    if (token !== generation) return
    proposal.value = result.data; remember(); stop(); emit('close')
  } catch (err) { if (token === generation) error.value = message(err) }
  finally { if (token === generation) { busy.value = false; schedule(token) } }
}
function fresh() { generation++; stop(); summarySelection.value = proposal.value?.summary_selection || ''; proposal.value = null; requestKey = null; requestPayload.value = null; auditRetryRequest = null; error.value = ''; remember() }
function openSaved(identifier) {
  if (!identifier) return
  generation++; stop(); proposal.value = { proposal_id: identifier }; requestKey = null; requestPayload.value = null
  auditRetryRequest = null
  error.value = ''; remember(); refresh(generation)
}
async function loadSaved(token) {
  try {
    const response = await listEvidenceProposals(props.reportId)
    if (token === generation) savedProposals.value = (response?.data || []).filter(p => p.section_index === props.sectionIndex)
  } catch (err) { if (token === generation) error.value = message(err) }
}
watch(() => [props.reportId, props.sectionIndex, props.initialProposalId], () => {
  generation++; stop(); proposal.value = null; busy.value = false; error.value = ''; requestKey = null; requestPayload.value = null
  let saved = {}
  try { saved = JSON.parse(sessionStorage.getItem(cacheKey()) || '{}') } catch { /* no saved request */ }
  requestKey = saved.requestKey || null
  requestPayload.value = saved.requestPayload || null
  summarySelection.value = requestPayload.value?.summary_selection || ''
  const identifier = props.initialProposalId || saved.proposalId
  auditRetryRequest = saved.auditRetryRequest?.proposalId === identifier ? saved.auditRetryRequest : null
  if (identifier) { proposal.value = { proposal_id: identifier }; refresh(generation) }
  savedProposals.value = []; loadSaved(generation)
}, { immediate: true })
onUnmounted(() => { generation++; stop() })
</script>

<style scoped>
.evidence-draft { margin: 1rem 0; color: #25334a; font-size: 14px; }
.saved-proposals { display: flex; flex-direction: column; gap: .5rem; margin-bottom: 1rem; }
.saved-proposals select { font: inherit; padding: .65rem; width: 100%; }
button { min-height: 44px; border: 1px solid #254b73; border-radius: 5px; background: #254b73; color: white; padding: .6rem .9rem; cursor: pointer; font: inherit; }
button:disabled { opacity: .5; cursor: not-allowed; }
button:focus-visible, summary:focus-visible, a:focus-visible { outline: 3px solid #d89522; outline-offset: 3px; }
.secondary { background: white; color: #254b73; }
.summary-quick-picks { display: flex; flex-wrap: wrap; gap: .45rem; margin: .5rem 0 .7rem; }
.summary-chip { min-height: 34px; padding: .3rem .65rem; font-size: 12px; line-height: 1.35; text-align: left; }
.summary-hint { margin: 0 0 .7rem; font-size: 13px; color: #276449; }
.summary-hint-error { color: #873e1c; }
.focused-form label { display: block; margin-top: .7rem; }
.focused-form input, .focused-form textarea { display: block; width: 100%; box-sizing: border-box; font: inherit; padding: .6rem; margin-bottom: .7rem; }
.review-panel { border: 1px solid #cad6e2; border-radius: 8px; padding: 1.2rem; background: #f6f9fc; }
.review-heading { display: flex; align-items: baseline; gap: 1rem; justify-content: space-between; flex-wrap: wrap; }
h4 { font-size: 18px; margin: 0; } h5 { margin: 0 0 .6rem; font-size: 13px; text-transform: uppercase; letter-spacing: .05em; color: #52647a; }
.status { font-size: 12px; background: #e3ebf3; padding: .3rem .6rem; border-radius: 20px; }
.review-note { color: #52647a; line-height: 1.6; }
.comparison { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; margin: 1rem 0; }
.comparison article { min-width: 0; background: white; border: 1px solid #dde4ec; border-radius: 4px; padding: 1rem; overflow-wrap: anywhere; }
p, blockquote { line-height: 1.65; white-space: pre-wrap; } summary { cursor: pointer; line-height: 1.6; }
details { margin: .75rem 0; } .claim { border-top: 1px solid #d6e0eb; padding: .6rem 0; }
.source { padding: 1rem; background: white; border-left: 3px solid #8ba4bd; margin: .7rem 0; }
blockquote { margin: .6rem 0; max-height: 20rem; overflow: auto; overflow-wrap: anywhere; }
.claim-sources { display: flex; gap: .75rem; flex-wrap: wrap; margin: .6rem 0; }
.claim-sources a { min-height: 40px; display: inline-flex; align-items: center; color: #254b73; }
.source { scroll-margin-top: 1rem; }
.source:target, .source:focus-within { outline: 3px solid #d89522; }
blockquote:focus-visible { outline: 3px solid #d89522; outline-offset: 3px; }
.identifier { font-size: 11px; color: #596b80; overflow-wrap: anywhere; }
.error, .findings { color: #873e1c; } .error { padding: .6rem; background: #fff4ed; }
.actions { display: flex; flex-wrap: wrap; gap: .6rem; align-items: center; margin-top: 1rem; }
.limitations { color: #52647a; } li { margin: .4rem 0; }
@media (max-width: 900px) { .comparison { grid-template-columns: 1fr; } .review-panel { padding: .8rem; } }
.review-guide { display: flex; flex-wrap: wrap; gap: .5rem 1.8rem; padding: .8rem .8rem .8rem 2rem; background: #eaf0f6; line-height: 1.5; }
.review-step { margin-top: 1.5rem; color: #25334a; }
.save-help, .draft-intro { line-height: 1.6; color: #52647a; }
.review-panel { overflow-wrap: anywhere; }
summary { min-height: 40px; }
@media (max-width: 600px) { .comparison article, .source { padding: .75rem; } .actions { align-items: stretch; } .actions button { flex: 1 1 100%; } }
</style>
