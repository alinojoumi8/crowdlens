import { DEMO_IDS } from './demoConfig.js'
import { buildEvidenceReportLogs, createInitialDemoState, renderReportMarkdown } from './fictionalScenario.js'

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

function parseBody(data) {
  if (!data) return {}
  if (typeof data === 'string') {
    try {
      return JSON.parse(data)
    } catch {
      return {}
    }
  }
  return data
}

function normalizeUrl(rawUrl = '', params = {}) {
  const withoutOrigin = String(rawUrl).replace(/^https?:\/\/[^/]+/i, '')
  const [pathname, queryString] = withoutOrigin.split('?')
  const mergedParams = { ...(params || {}) }
  if (queryString) {
    for (const [key, value] of new URLSearchParams(queryString).entries()) {
      if (!(key in mergedParams)) mergedParams[key] = value
    }
  }
  return { pathname, params: mergedParams }
}

function okResponse(config, data) {
  return {
    data: { success: true, data },
    status: 200,
    statusText: 'OK',
    headers: { 'content-type': 'application/json' },
    config,
    request: {},
  }
}

function blobResponse(config, blob) {
  return {
    data: blob,
    status: 200,
    statusText: 'OK',
    headers: { 'content-type': blob.type || 'application/octet-stream' },
    config,
    request: {},
  }
}

function errorResponse(config, status, errorCode) {
  const err = new Error(errorCode)
  err.config = config
  err.response = {
    status,
    statusText: status === 404 ? 'Not Found' : 'Bad Request',
    data: { success: false, error: errorCode },
    headers: { 'content-type': 'application/json' },
    config,
  }
  return Promise.reject(err)
}

function buildDemoReportChatReply(report, message) {
  const q = String(message || '').toLowerCase()
  const modeNote = report?.evidence_only
    ? 'evidence-only report (zero invented probabilities)'
    : '5-seed scenario forecast report'

  if (q.includes('harbor') || q.includes('competitor') || q.includes('migrat')) {
    return (
      `*[Static demo reply — zero live LLM calls, grounded in ${modeNote}]*\n\n` +
      `According to \`community-forum-digest.md\` (p. 3), **27 of 94 forum threads** cited **HarborCLI** as a zero-cost local fallback for solo users. ` +
      `However, both the forum digest and \`customer-advisory-notes.txt\` (p. 1) note two structural gaps in HarborCLI:\n\n` +
      `- It lacks visual graph inspection for multi-document analysis.\n` +
      `- Enterprise security lead **Priya Nair** (90 seats) ruled it out during vendor review because it has no immutable offline audit exports.\n\n` +
      `Migration risk is therefore concentrated in monthly solo accounts rather than regulated enterprise deployments.`
    )
  }

  if (q.includes('agency') || q.includes('devon') || q.includes('39') || q.includes('bridge') || q.includes('enterprise') || q.includes('priya')) {
    return (
      `*[Static demo reply — zero live LLM calls, grounded in ${modeNote}]*\n\n` +
      `The uploaded advisory call notes (\`customer-advisory-notes.txt\`, p. 1) show a clear split across larger teams:\n\n` +
      `- **Enterprise security (Priya Nair, 90 seats):** Supportive of the $49 tier because bundled offline audit exports replace a separate $18/seat compliance add-on.\n` +
      `- **SMB agencies (Devon Brooks, 14 annual seats):** Neutral on the headline list price; protected through November 30 by the 6-month lock, and requesting a **$39/seat 12-month bridge tier** tied to annual seat minimums.\n` +
      `- **FinOps review (Omar Haddad):** Warns that folding compliance into the default Pro SKU triggers automatic vendor re-bids for 10–25 seat contracts.`
    )
  }

  if (q.includes('lock') || q.includes('monthly') || q.includes('annual') || q.includes('june') || q.includes('solo') || q.includes('maya')) {
    return (
      `*[Static demo reply — zero live LLM calls, grounded in ${modeNote}]*\n\n` +
      `Per \`atlas-pricing-memo-v2.md\` (p. 2), Atlas Pro rises from **$29/mo to $49/mo on June 1**, and the draft **6-month legacy price lock** applies only to existing annual subscribers (through November 30).\n\n` +
      `- **Maya Lin** (\`customer-advisory-notes.txt\`, p. 1) stated a 69% monthly jump without a solo tier or grace window would trigger immediate cancellation.\n` +
      `- **31 of 94 forum threads** (\`community-forum-digest.md\`, p. 3) asked whether monthly accounts converting to annual before June 1 qualify for the legacy lock.\n` +
      `- **Missing evidence:** The uploaded sources do not state what share of Atlas Pro ARR comes from monthly solo seats.`
    )
  }

  return (
    `*[Static demo reply — zero live LLM calls, grounded in ${modeNote}]*\n\n` +
    `Summary of what the fictional **Project Atlas** source corpus establishes for "${message}":\n\n` +
    `1. **List price & lock (\`atlas-pricing-memo-v2.md\`, p. 2):** Atlas Pro moves from $29/mo to $49/mo on June 1; the 6-month lock covers existing annual accounts only.\n` +
    `2. **Segment split (\`customer-advisory-notes.txt\`, p. 1):** Solo maintainer Maya Lin opposes the 69% jump, agency CTO Devon Brooks seeks a $39/seat bridge tier, and enterprise lead Priya Nair endorses bundled offline audit exports.\n` +
    `3. **Community signal (\`community-forum-digest.md\`, p. 3):** 31 threads ask about pre-June 1 monthly-to-annual conversion and 27 mention HarborCLI as a solo fallback.\n\n` +
    `Try asking specifically about **monthly eligibility**, **HarborCLI migration**, or **enterprise vs. agency economics** — or run CrowdLens locally with Ollama for live model-backed Q&A.`
  )
}

function buildDemoAgentReply(profile, prompt) {
  const name = profile?.username || 'Participant'
  const byHandle = {
    maya_indie:
      `*[Static demo persona reply — zero live LLM calls]*\n\n` +
      `Speaking from my solo-maintainer setup: paying $49/mo ($588/yr) for 500 sync seats and compliance exports I will never touch is hard to justify. ` +
      `If Northwind confirms monthly users can lock $29/mo before June 1 — or introduces a stripped-down solo SKU — I would stay instead of migrating plugins to HarborCLI. (In reply to: "${prompt.slice(0, 120)}")`,
    devon_agency:
      `*[Static demo persona reply — zero live LLM calls]*\n\n` +
      `Our 14-seat agency is already on annual billing, so the 6-month lock keeps Q3/Q4 predictable. ` +
      `For next year's renewal, our CFO needs either a $39/seat multi-seat bridge rate or clear proof that local-sync seats replace another client workshop tool. (In reply to: "${prompt.slice(0, 120)}")`,
    priya_sec:
      `*[Static demo persona reply — zero live LLM calls]*\n\n` +
      `From security procurement, bundling offline audit exports directly into the $49 tier removes an $18/seat add-on and speeds up compliance sign-off across our 90 seats. ` +
      `We evaluated HarborCLI and ruled it out because it lacks verifiable retention logs. (In reply to: "${prompt.slice(0, 120)}")`,
    tom_pm:
      `*[Static demo persona reply — zero live LLM calls]*\n\n` +
      `Our memo raised Pro to $49/mo to fund local-sync storage and offline audit tooling sustainably. ` +
      `Based on the advisory call and the 31 forum threads, our fastest immediate clarification is publishing written rules for pre-May 31 monthly-to-annual conversions while evaluating a lean solo tier. (In reply to: "${prompt.slice(0, 120)}")`,
    hana_oss:
      `*[Static demo persona reply — zero live LLM calls]*\n\n` +
      `As a neutral forum moderator, I am not endorsing either side — my priority is making sure the FAQ explicitly answers the 31 eligibility threads and distinguishes what HarborCLI actually supports versus Atlas Pro. (In reply to: "${prompt.slice(0, 120)}")`,
    omar_finops:
      `*[Static demo persona reply — zero live LLM calls]*\n\n` +
      `FinOps benchmark view: a 69% list jump automatically triggers vendor re-bid rules for 10–25 seat teams. ` +
      `Decoupling enterprise audit exports from the base Pro SKU would preserve enterprise ARPU without inflating renewal friction for mid-sized engineering orgs. (In reply to: "${prompt.slice(0, 120)}")`,
  }
  return (
    byHandle[profile?.name] ||
    `*[Static demo persona reply — zero live LLM calls]*\n\n${name} responded based on the preloaded Project Atlas documents regarding "${prompt.slice(0, 120)}".`
  )
}

function computeDisagreements(reviews) {
  if (!Array.isArray(reviews) || reviews.length < 2) return []
  const byClaimField = new Map()
  const fields = ['support', 'attribution_correct', 'citation_support_correct']
  for (const entry of reviews) {
    const reviewerId = entry.form?.reviewer_id
    for (const claim of entry.form?.claims || []) {
      for (const field of fields) {
        const value = claim[field]
        if (value === null || value === undefined) continue
        const key = `${claim.claim_id}:${field}`
        if (!byClaimField.has(key)) byClaimField.set(key, { claim_id: claim.claim_id, field, judgments: [] })
        byClaimField.get(key).judgments.push({ reviewer_id: reviewerId, value })
      }
    }
  }
  const disagreements = []
  for (const row of byClaimField.values()) {
    const distinct = new Set(row.judgments.map(j => String(j.value)))
    if (distinct.size > 1) disagreements.push(row)
  }
  return disagreements
}

function ensureHumanReviewBundle(state, reportId, proposal) {
  const key = `${reportId}:${proposal.proposal_id}`
  if (!state.humanReviews[key]) {
    const claims = (proposal.ledger || []).map(c => ({
      claim_id: c.claim_id,
      support: null,
      attribution_correct: null,
      citation_support_correct: null,
      rationale: '',
    }))
    state.humanReviews[key] = {
      packet: {
        proposal_id: proposal.proposal_id,
        proposal_digest: proposal.proposal_digest,
        claims: clone(proposal.ledger || []),
        sources: clone(proposal.sources || []),
      },
      blank_form: {
        reviewer_id: '',
        reviewer_kind: 'human',
        review_seconds: null,
        claims,
        reference_facts: null,
        omitted_reference_fact_ids: null,
        conflicts_handled: null,
        notes: '',
      },
      reviews: [],
      history: [],
      assessment: { disagreements: [] },
    }
  }
  return state.humanReviews[key]
}

const DEMO_BRANCH_ID = 'sim_demo_atlas_fork_bridge'

function buildDemoEvidenceRadar(state) {
  const nodes = state.graph?.nodes || []
  const edges = state.graph?.edges || []
  const supportive = edges.filter(e => String(e.fact_type || e.name || '').toUpperCase() === 'SUPPORTS').length
  const opposing = edges.filter(e => String(e.fact_type || e.name || '').toUpperCase() === 'OPPOSES').length
  return {
    graph_id: state.graph?.graph_id || DEMO_IDS.graphId,
    score: 82,
    readiness_level: 'moderate',
    summary: {
      node_count: nodes.length,
      edge_count: edges.length,
      stance_balance: { supportive, opposing },
      distinct_sources: (state.project?.files || []).length,
    },
    blind_spots: [
      {
        id: 'demo_spot_arr_mix',
        severity: 'medium',
        title: 'Missing ARR breakdown for monthly solo accounts',
        detail: 'The uploaded Project Atlas memos do not state what share of Pro revenue comes from monthly solo maintainers versus annual teams.',
        recommendation: 'Add a cohort billing breakdown before locking solo transition rules.',
        affected_entities: ['Maya Lin (Indie Maintainer)', 'Atlas Pro $49 Tier'],
      },
    ],
    honest_note: 'Static demo evidence radar computed from preloaded fictional Project Atlas graph — zero live LLM calls.',
  }
}

function buildDemoBranchDiff(baselineId, branchId) {
  return {
    schema_version: 'crowdlens-branch-diff-v1',
    baseline: {
      simulation_id: baselineId || DEMO_IDS.simulationId,
      label: 'Baseline ($49 Pro)',
      status: 'completed',
      current_round: 4,
      report_id: DEMO_IDS.forecastReportId,
    },
    branch: {
      simulation_id: branchId || DEMO_BRANCH_ID,
      label: 'Add $39/seat bridge tier + monthly lock',
      status: 'completed',
      current_round: 4,
      report_id: DEMO_IDS.evidenceReportId,
    },
    intervention: {
      is_direct_fork: true,
      same_graph: true,
      branch_label: 'Add $39/seat bridge tier + monthly lock',
      injected_event: 'Northwind introduces a $39/seat annual agency bridge tier and confirms pre-June 1 monthly-to-annual conversion eligibility.',
      trigger_round: 1,
      config_changes: {},
    },
    activity_diff: {
      baseline_model_actions: 12,
      branch_model_actions: 14,
      model_action_delta: 2,
      baseline_seed_inputs: 3,
      branch_seed_inputs: 4,
    },
    stance_summary: {
      total_stakeholders: 3,
      flipped_count: 1,
      net_support_delta: 1,
    },
    stance_shifts: [
      {
        stakeholder: 'Devon Brooks (Agency CTO)',
        entity_type: 'Stakeholder',
        baseline_stance: 'neutral',
        branch_stance: 'supportive',
        baseline_score: -0.05,
        branch_score: 0.65,
        sentiment_delta: 0.7,
        flipped: true,
        baseline_evidence_source: 'model_actions',
        branch_evidence_source: 'model_actions',
        baseline_action_count: 2,
        branch_action_count: 2,
        baseline_quotes: [{ round: 1, platform: 'reddit', text: 'Our CFO needs a $39/seat bridge tier to renew 14 seats.' }],
        branch_quotes: [{ round: 2, platform: 'reddit', text: 'The $39/seat bridge tier lets our agency renew on annual billing.' }],
        source_citations: [{ relation: 'QUESTIONS', fact: 'Devon Brooks requested a $39/seat 12-month bridge tier.', filename: 'customer-advisory-notes.txt' }],
      },
      {
        stakeholder: 'Priya Nair (Enterprise Security Lead)',
        entity_type: 'Stakeholder',
        baseline_stance: 'supportive',
        branch_stance: 'supportive',
        baseline_score: 0.8,
        branch_score: 0.82,
        sentiment_delta: 0.02,
        flipped: false,
        baseline_evidence_source: 'model_actions',
        branch_evidence_source: 'model_actions',
        baseline_action_count: 2,
        branch_action_count: 2,
        baseline_quotes: [],
        branch_quotes: [],
        source_citations: [{ relation: 'SUPPORTS', fact: 'Priya Nair endorses bundled offline audit exports in the $49 tier.', filename: 'customer-advisory-notes.txt' }],
      },
      {
        stakeholder: 'Maya Lin (Indie Maintainer)',
        entity_type: 'Stakeholder',
        baseline_stance: 'opposing',
        branch_stance: 'opposing',
        baseline_score: -0.85,
        branch_score: -0.35,
        sentiment_delta: 0.5,
        flipped: false,
        baseline_evidence_source: 'model_actions',
        branch_evidence_source: 'model_actions',
        baseline_action_count: 3,
        branch_action_count: 3,
        baseline_quotes: [{ round: 1, platform: 'twitter', text: 'A 69% monthly jump forces solo maintainers to HarborCLI.' }],
        branch_quotes: [{ round: 2, platform: 'twitter', text: 'Pre-June 1 annual lock buys time, though a lean solo tier is still needed.' }],
        source_citations: [{ relation: 'OPPOSES', fact: 'Maya Lin objects to the 69% monthly increase from $29 to $49.', filename: 'customer-advisory-notes.txt' }],
      },
    ],
    objection_diff: {
      resolved_objections: [
        { stakeholder: 'Devon Brooks (Agency CTO)', branch_stance: 'supportive', round: 2, text: 'Agency renewal friction resolved by $39/seat bridge rate.' },
      ],
      new_risks: [
        { stakeholder: 'Tom Alvarez (Northwind Product VP)', baseline_stance: 'supportive', round: 3, text: 'Bridge discounting modestly trims near-term SMB ARPU expansion.' },
      ],
      persistent_objections: [
        { stakeholder: 'Maya Lin (Indie Maintainer)', branch_stance: 'opposing', round: 2, text: 'Solo maintainers still request a stripped-down tier without 500 sync seats.' },
      ],
      counts: { resolved: 1, new_risks: 1, persistent: 1 },
    },
    forecast_diff: {
      available: true,
      baseline_status: 'available',
      branch_status: 'available',
      rows: [
        { metric: 'Rollout proceeds with bridge concession', baseline: 0.52, branch: 0.71, delta: 0.19 },
        { metric: 'Material solo churn to HarborCLI', baseline: 0.34, branch: 0.18, delta: -0.16 },
      ],
    },
  }
}

function buildDemoArenaRun(state, simulationId, arenaType, params = {}, runCounter = 1) {
  const edges = state.graph?.edges || []
  const nowIso = new Date().toISOString()
  if (arenaType === 'pricing_adoption_lab') {
    const baseCents = Number(params.base_price_cents) || 2900
    const propCents = Number(params.proposed_price_cents) || 4900
    const currency = params.currency || 'USD'
    const rounds = Math.max(1, Math.min(12, Number(params.rounds) || 4))
    const deltaPct = baseCents > 0 ? Math.round(((propCents - baseCents) / baseCents) * 1000) / 10 : 0
    const timeline = Array.from({ length: rounds }, (_, idx) => {
      const retained = idx === 0 ? 3 : 2
      return {
        round: idx + 1,
        retained_count: retained,
        retention_rate_pct: Math.round((retained / 3) * 1000) / 10,
        defection_rate_pct: Math.round(((3 - retained) / 3) * 1000) / 10,
        revenue_cents: retained * propCents,
        cumulative_revenue_cents: (idx + 1) * retained * propCents,
        actions: { upgrade: 0, keep: retained, downgrade: 0, switch: 3 - retained, churn: 0 },
      }
    })
    return {
      arena_run_id: `arena_demo_price_${runCounter}`,
      simulation_id: simulationId,
      arena_type: 'pricing_adoption_lab',
      created_at: nowIso,
      summary: {
        total_stakeholders: 3,
        final_retained_count: 2,
        final_retention_rate_pct: 66.7,
        final_defection_rate_pct: 33.3,
        cumulative_revenue_cents: timeline[timeline.length - 1].cumulative_revenue_cents,
        final_period_revenue_cents: 2 * propCents,
        final_actions: { keep: 2, upgrade: 0, downgrade: 0, switch: 1, churn: 0 },
        price_delta_pct: deltaPct,
        currency,
      },
      timeline,
      stakeholder_outcomes: [
        {
          entity_uuid: 'node_priya_sec',
          name: 'Priya Nair (Enterprise Security Lead)',
          entity_type: 'Stakeholder',
          stance: 'supportive',
          final_action: 'keep',
          balance_before_cents: 100000,
          balance_after_cents: Math.max(0, 100000 - rounds * propCents),
          total_paid_vendor_cents: rounds * propCents,
          reason: 'Bundled offline audit export replaces a $18/seat add-on.',
          evidence_citations: edges[1] ? [{ edge_uuid: edges[1].uuid, fact: edges[1].fact }] : [],
        },
        {
          entity_uuid: 'node_devon_agency',
          name: 'Devon Brooks (Agency CTO)',
          entity_type: 'Stakeholder',
          stance: 'neutral',
          final_action: 'keep',
          balance_before_cents: 100000,
          balance_after_cents: Math.max(0, 100000 - rounds * propCents),
          total_paid_vendor_cents: rounds * propCents,
          reason: 'Retains seats under annual lock while evaluating bridge renewal pricing.',
          evidence_citations: [],
        },
        {
          entity_uuid: 'node_maya_indie',
          name: 'Maya Lin (Indie Maintainer)',
          entity_type: 'Stakeholder',
          stance: 'opposing',
          final_action: 'switch',
          balance_before_cents: 100000,
          balance_after_cents: 97000,
          total_paid_vendor_cents: 0,
          reason: 'Switches to HarborCLI when monthly price jumps without a solo tier.',
          evidence_citations: edges[2] ? [{ edge_uuid: edges[2].uuid, fact: edges[2].fact }] : [],
        },
      ],
      objections: [
        { stakeholder: 'Maya Lin (Indie Maintainer)', action: 'switch', reason: 'Objects to 69% monthly jump without a solo SKU.', source_fact: edges[2]?.fact || '' },
      ],
      economy_ledger_check: { invariants_verified: true, total_transactions: rounds * 3, gini: 0.12, currency },
      honest_note: 'Static demo Pricing & Adoption Lab — deterministic offline snapshot with zero live LLM calls.',
    }
  }
  if (arenaType === 'negotiation_arena') {
    const cOpen = Number(params.claimant_opening_cents) || 490000
    const cRes = Number(params.claimant_reservation_cents) || 350000
    const rOpen = Number(params.respondent_opening_cents) || 290000
    const rRes = Number(params.respondent_reservation_cents) || 410000
    const currency = params.currency || 'USD'
    const zopaExists = rRes >= cRes
    const settlement = zopaExists ? Math.round((cRes + rRes) / 2) : null
    return {
      arena_run_id: `arena_demo_neg_${runCounter}`,
      simulation_id: simulationId,
      arena_type: 'negotiation_arena',
      created_at: nowIso,
      issue: params.issue || state.project?.simulation_requirement || 'Atlas Pro renewal pricing',
      negotiation_inputs: {
        claimant_opening_cents: cOpen,
        claimant_reservation_cents: cRes,
        respondent_opening_cents: rOpen,
        respondent_reservation_cents: rRes,
        rounds: Number(params.rounds) || 4,
        deadlock_patience: Number(params.deadlock_patience) || 2,
        currency,
      },
      parties: {
        claimant: { entity_uuid: 'node_tom_pm', name: 'Tom Alvarez (Northwind Product VP)', entity_type: 'Stakeholder', stance: 'supportive' },
        respondent: { entity_uuid: 'node_devon_agency', name: 'Devon Brooks (Agency CTO)', entity_type: 'Stakeholder', stance: 'neutral' },
        mediator: { entity_uuid: 'node_hana_oss', name: 'Hana Sato (OSS Community Moderator)', entity_type: 'Stakeholder', stance: 'neutral' },
      },
      zopa: { exists: zopaExists, low_cents: cRes, high_cents: rRes, width_cents: Math.max(0, rRes - cRes) },
      outcome: zopaExists ? 'settled' : 'walk_away_deadlock',
      settlement_amount_cents: settlement,
      final_gap_cents: zopaExists ? 0 : Math.max(0, cRes - rRes),
      rounds_completed: 2,
      deadlock_reason: zopaExists ? '' : 'Reservation constraints do not overlap (negative ZOPA).',
      summary: {
        outcome: zopaExists ? 'settled' : 'walk_away_deadlock',
        settlement_amount_cents: settlement,
        final_gap_cents: zopaExists ? 0 : Math.max(0, cRes - rRes),
        rounds_completed: 2,
        zopa_exists: zopaExists,
        zopa_width_cents: Math.max(0, rRes - cRes),
        currency,
      },
      timeline: [
        { round: 1, claimant_offer_cents: cOpen, respondent_offer_cents: rOpen, gap_cents: Math.max(0, cOpen - rOpen), status: 'negotiating' },
        { round: 2, claimant_offer_cents: settlement ?? cRes, respondent_offer_cents: settlement ?? rRes, gap_cents: zopaExists ? 0 : Math.max(0, cRes - rRes), status: zopaExists ? 'settled' : 'walk_away_deadlock' },
      ],
      turns: [
        { turn_id: 'neg_demo_1', round: 1, side: 'claimant', speaker_name: 'Tom Alvarez (Northwind Product VP)', action: 'opening_demand', offer_cents: cOpen, rationale: 'Opens at proposed Pro tier pricing.', evidence_citations: [] },
        { turn_id: 'neg_demo_2', round: 2, side: 'mediator', speaker_name: 'Hana Sato (OSS Community Moderator)', action: zopaExists ? 'accept' : 'walk_away', offer_cents: settlement ?? rRes, rationale: zopaExists ? 'Parties converge inside ZOPA on bridge renewal pricing.' : 'Walk-away triggered because no overlapping ZOPA exists.', evidence_citations: [] },
      ],
      honest_note: 'Static demo Negotiation Arena — deterministic offline snapshot with zero live LLM calls.',
    }
  }
  const challenges = Array.isArray(params.red_team_challenges) ? params.red_team_challenges : []
  const turns = [
    {
      turn_id: 'turn_demo_1',
      round: 1,
      phase: 'opening_brief',
      team: 'blue',
      speaker_name: 'Priya Nair (Enterprise Security Lead)',
      speaker_type: 'Stakeholder',
      statement: 'Bundling offline audit exports inside the $49 tier replaces an $18/seat compliance add-on.',
      display_text: 'Bundling offline audit exports inside the $49 tier replaces an $18/seat compliance add-on.',
      citation_status: 'supported',
      flagged_unsupported: false,
      flag_tag: '',
      guard_reason: 'Backed by 1 source-extracted graph fact(s).',
      evidence_citations: edges[1] ? [{ edge_uuid: edges[1].uuid, relation: edges[1].name, fact: edges[1].fact }] : [],
    },
    {
      turn_id: 'turn_demo_2',
      round: 1,
      phase: 'rebuttal',
      team: 'red',
      speaker_name: 'Maya Lin (Indie Maintainer)',
      speaker_type: 'Stakeholder',
      statement: 'A 69% monthly increase from $29 to $49 without a solo tier risks migration to HarborCLI.',
      display_text: 'A 69% monthly increase from $29 to $49 without a solo tier risks migration to HarborCLI.',
      citation_status: 'supported',
      flagged_unsupported: false,
      flag_tag: '',
      guard_reason: 'Backed by 1 source-extracted graph fact(s).',
      evidence_citations: edges[2] ? [{ edge_uuid: edges[2].uuid, relation: edges[2].name, fact: edges[2].fact }] : [],
    },
  ]
  const unsupportedFlags = []
  challenges.forEach((stmt, idx) => {
    const turnId = `turn_demo_challenge_${idx + 1}`
    turns.push({
      turn_id: turnId,
      round: 2,
      phase: 'user_challenge',
      team: 'red',
      speaker_name: 'Red-Team Challenge',
      speaker_type: 'Challenge',
      statement: stmt,
      display_text: `${stmt} [UNSUPPORTED BY SOURCES]`,
      citation_status: 'unsupported',
      flagged_unsupported: true,
      flag_tag: '[UNSUPPORTED BY SOURCES]',
      guard_reason: 'Custom challenge statement was not matched to a verbatim source graph fact in static demo mode.',
      evidence_citations: [],
    })
    unsupportedFlags.push({
      turn_id: turnId,
      round: 2,
      team: 'red',
      speaker: 'Red-Team Challenge',
      reason: 'Custom challenge statement was not matched to a verbatim source graph fact in static demo mode.',
    })
  })
  const supportedCount = turns.filter(t => !t.flagged_unsupported).length
  return {
    arena_run_id: `arena_demo_war_${runCounter}`,
    simulation_id: simulationId,
    arena_type: 'red_team_war_room',
    created_at: nowIso,
    motion: params.motion || state.project?.simulation_requirement || 'Evaluate Atlas Pro $49 pricing change.',
    rounds: Number(params.rounds) || 3,
    teams: {
      blue: [{ entity_uuid: 'node_priya_sec', name: 'Priya Nair (Enterprise Security Lead)', entity_type: 'Stakeholder', stance: 'supportive' }],
      red: [{ entity_uuid: 'node_maya_indie', name: 'Maya Lin (Indie Maintainer)', entity_type: 'Stakeholder', stance: 'opposing' }],
      arbiter: [{ entity_uuid: 'node_hana_oss', name: 'Hana Sato (OSS Community Moderator)', entity_type: 'Stakeholder', stance: 'neutral' }],
    },
    team_balance_warnings: [],
    summary: {
      total_turns: turns.length,
      supported_turns: supportedCount,
      partial_turns: 0,
      unsupported_turns: unsupportedFlags.length,
      grounding_rate_pct: Math.round((supportedCount / Math.max(1, turns.length)) * 1000) / 10,
      blue_team_count: 1,
      red_team_count: 1,
      arbiter_count: 1,
    },
    turns,
    surviving_objections: [
      { speaker: 'Maya Lin (Indie Maintainer)', statement: 'Objects to the 69% monthly increase from $29 to $49 without a solo bridge tier.' },
    ],
    unsupported_flags: unsupportedFlags,
    honest_note: 'Static demo Red-Team War Room — deterministic offline snapshot grounded in Project Atlas with zero live LLM calls.',
  }
}

function buildDemoCalibrationSummary(outcomes = [], totalCases = 1) {
  const scored = outcomes.filter(o => o.scored && typeof o.metrics?.brier_score === 'number')
  if (!scored.length) {
    return {
      total_cases: totalCases,
      resolved_cases_count: 0,
      total_recorded_outcomes: outcomes.length,
      total_scored_outcomes: 0,
      mean_brier_score: null,
      mean_brier_skill_score: null,
      hit_rate_pct: 0,
      calibration_buckets: [],
      top_recurring_blind_spots: [],
      honest_note: 'Static demo calibration ledger (in-browser session only; no real-world outcomes scored yet).',
    }
  }
  const meanBrier = scored.reduce((s, o) => s + o.metrics.brier_score, 0) / scored.length
  const meanSkill = scored.reduce((s, o) => s + (o.metrics.brier_skill_score ?? 0), 0) / scored.length
  const hits = scored.filter(o => o.metrics.hit).length
  return {
    total_cases: totalCases,
    resolved_cases_count: 1,
    total_recorded_outcomes: outcomes.length,
    total_scored_outcomes: scored.length,
    mean_brier_score: Number(meanBrier.toFixed(4)),
    mean_brier_skill_score: Number(meanSkill.toFixed(4)),
    hit_rate_pct: Math.round((hits / scored.length) * 1000) / 10,
    calibration_buckets: [
      { label: '40–60%', count: scored.length, mean_predicted_pct: 52, observed_rate_pct: Math.round((hits / scored.length) * 100) },
    ],
    top_recurring_blind_spots: [],
    honest_note: 'Static demo calibration ledger — recorded outcomes stay in your browser session only and reset on reload.',
  }
}

function buildDemoRuntimeEstimate(body = {}) {
  const preset = String(body.preset || 'standard_litigation_prediction')
  const reportDepth = String(
    body.report_depth ||
      (preset === 'quick_legal_read' ? 'fast' : preset === 'deep_adversarial_run' ? 'deep' : 'standard')
  )
  const runtimeMode = String(body.runtime_mode || 'realistic')
  const platform = String(body.platform || 'parallel')
  const evidenceOnly = Boolean(body.evidence_only)
  const skipSimulation = Boolean(body.skip_simulation) || evidenceOnly

  const fileBytes = Math.max(0, Number(body.file_bytes) || 0)
  const fileCount = Math.max(0, Number(body.file_count) || 0)
  const urlCount = Math.max(0, Number(body.url_count) || 0)
  const sourceUnits = Math.max(1, fileCount + urlCount + Math.ceil(fileBytes / 25000))

  const defaultAgents = preset === 'quick_legal_read' ? 12 : preset === 'deep_adversarial_run' ? 48 : 24
  const defaultRounds = preset === 'quick_legal_read' ? 6 : preset === 'deep_adversarial_run' ? 24 : 12
  const agentCount = Math.max(1, Math.min(200, Number(body.agent_count) || defaultAgents))
  const rounds = Math.max(1, Math.min(240, Number(body.rounds) || defaultRounds))

  const graphMin = Math.max(2, Math.min(40, sourceUnits * 2))
  const graphMax = Math.max(graphMin + 2, Math.round(graphMin * 1.6))

  const personaMin = skipSimulation ? 0 : Math.max(4, Math.round(agentCount * 0.6))
  const personaMax = skipSimulation ? 0 : Math.max(personaMin + 2, agentCount + 2)

  const platformFactor = platform === 'parallel' ? 1.5 : 1.0
  const modeFactor = runtimeMode === 'fast' ? 0.55 : 1.0
  const simMin = skipSimulation
    ? 0
    : Math.max(4, Math.round(rounds * Math.min(agentCount, 12) * 0.25 * platformFactor * modeFactor))
  const simMax = skipSimulation ? 0 : Math.max(simMin + 4, Math.round(simMin * 1.55))

  const reportBase = reportDepth === 'fast' ? 5 : reportDepth === 'deep' ? 18 : 10
  const reportMin = reportBase
  const reportMax = Math.round(reportBase * 1.6)

  const minRequests = Math.max(1, graphMin + personaMin + simMin + reportMin)
  const maxRequests = Math.max(minRequests + 2, graphMax + personaMax + simMax + reportMax)
  const recommendedMaxRequests = Math.max(20, Math.ceil((maxRequests * 1.35) / 10) * 10)

  const secondsPerReqMin = runtimeMode === 'fast' ? 1.8 : 2.5
  const secondsPerReqMax = runtimeMode === 'fast' ? 3.2 : 4.5
  const minSeconds = Math.max(15, Math.round(minRequests * secondsPerReqMin))
  const maxSeconds = Math.max(minSeconds + 15, Math.round(maxRequests * secondsPerReqMax))
  const recommendedMaxMinutes = Math.max(5, Math.ceil((maxSeconds * 1.5) / 60))

  return {
    provider: 'Static Demo (Offline)',
    model: 'Preloaded Project Atlas Snapshot',
    runtime_tier: 'demo',
    parameter_size: null,
    estimated_requests_min: minRequests,
    estimated_requests_max: maxRequests,
    recommended_max_requests: recommendedMaxRequests,
    estimated_seconds_min: minSeconds,
    estimated_seconds_max: maxSeconds,
    recommended_max_minutes: recommendedMaxMinutes,
    breakdown: {
      graph_build: { min: graphMin, max: graphMax },
      persona_prepare: { min: personaMin, max: personaMax },
      simulation: { min: simMin, max: simMax },
      report: { min: reportMin, max: reportMax },
    },
    notes: [
      'Static demo estimate — offline mode executes 0 live LLM calls.',
    ],
  }
}

function seedDemoModelDiffReports(state) {
  if (state.reports[DEMO_IDS.evidenceReportId]) {
    state.reports[DEMO_IDS.evidenceReportId].llm_provider ||= 'venice'
    state.reports[DEMO_IDS.evidenceReportId].llm_model ||= 'deepseek-v4-1-flash-1017-uncensored'
  }
  if (state.reports[DEMO_IDS.forecastReportId]) {
    state.reports[DEMO_IDS.forecastReportId].llm_provider ||= 'venice'
    state.reports[DEMO_IDS.forecastReportId].llm_model ||= 'deepseek-v4-1-flash-1017-uncensored'
  }

  if (!state.reports[DEMO_IDS.bslVeniceReportId]) {
    state.reports[DEMO_IDS.bslVeniceReportId] = {
      report_id: DEMO_IDS.bslVeniceReportId,
      simulation_id: DEMO_IDS.bslSimulationId,
      graph_id: DEMO_IDS.graphId,
      simulation_requirement: 'Evaluate stakeholder backlash and fork risk if CoreDB shifts from Apache 2.0 to BSL 1.1.',
      report_mode: 'prediction',
      report_depth: 'fast',
      status: 'completed',
      evidence_only: false,
      llm_provider: 'venice',
      llm_model: 'deepseek-v4-1-flash-1017-uncensored',
      created_at: '2026-12-11T04:36:26Z',
      completed_at: '2026-12-11T04:36:52Z',
      timing: { total_seconds: 26.3 },
      quality_score: { score: 98, status: 'pass', threshold: 80, deductions: [] },
      validation_issues: [],
      forecast: {
        confidence: 'medium',
        probabilities: [
          { outcome: 'Base case materializes', probability: 0.48, confidence: 'medium' },
          { outcome: 'Upside case materializes', probability: 0.24, confidence: 'medium' },
          { outcome: 'Downside case materializes', probability: 0.28, confidence: 'medium' },
        ],
      },
      outline: {
        title: 'CoreDB BSL 1.1 Relicensing Stress Test (Venice DeepSeek)',
        summary: 'Base case prevails: OSS maintainers protest loudly, while enterprise buyers remain anchored if a plugin carve-out ships within 14 days.',
        sections: [
          {
            title: 'Stakeholder Reactions: Maintainers, Foundation & Cloud Vendors',
            content: 'Lead maintainer Elena Vance strongly opposes the BSL 1.1 license change and warns of a community fork [doc_bsl_memo]. Cloud vendor lead Marcus Cole cautiously supports commercial guardrails if managed-service exclusions are clarified [twitter:trace:14]. Foundation counsel Nadia Okafor calls for an Apache 2.0 plugin carve-out [doc_oss_charter].',
          },
          {
            title: 'Fork Risk & Commercial Retention Signals',
            content: 'Community fork risk remains manageable if migration tooling stays Apache 2.0 [doc_bsl_memo] [reddit:trace:08].',
          },
          {
            title: 'Mitigation Options & Decision Triggers',
            content: 'Publishing a 4-year change-date guarantee and plugin carve-out lowers enterprise churn risk [doc_oss_charter].',
          },
        ],
      },
      markdown_content:
        '## Stakeholder Reactions: Maintainers, Foundation & Cloud Vendors\n' +
        'Lead maintainer Elena Vance strongly opposes the BSL 1.1 license change and warns of a community fork [doc_bsl_memo]. ' +
        'Cloud vendor lead Marcus Cole cautiously supports commercial guardrails if managed-service exclusions are clarified [twitter:trace:14]. ' +
        'Foundation counsel Nadia Okafor calls for an Apache 2.0 plugin carve-out [doc_oss_charter].\n\n' +
        '## Fork Risk & Commercial Retention Signals\n' +
        'Community fork risk remains manageable if migration tooling stays Apache 2.0 [doc_bsl_memo] [reddit:trace:08].\n\n' +
        '## Mitigation Options & Decision Triggers\n' +
        'Publishing a 4-year change-date guarantee and plugin carve-out lowers enterprise churn risk [doc_oss_charter].',
    }
  }

  if (!state.reports[DEMO_IDS.bslMinimaxReportId]) {
    state.reports[DEMO_IDS.bslMinimaxReportId] = {
      report_id: DEMO_IDS.bslMinimaxReportId,
      simulation_id: DEMO_IDS.bslSimulationId,
      graph_id: DEMO_IDS.graphId,
      simulation_requirement: 'Evaluate stakeholder backlash and fork risk if CoreDB shifts from Apache 2.0 to BSL 1.1.',
      report_mode: 'prediction',
      report_depth: 'standard',
      status: 'completed',
      evidence_only: false,
      llm_provider: 'minimax',
      llm_model: 'MiniMax-M3',
      created_at: '2026-12-11T04:42:10Z',
      completed_at: '2026-12-11T04:43:14Z',
      timing: { total_seconds: 64.2 },
      quality_score: { score: 86, status: 'pass', threshold: 80, deductions: [] },
      validation_issues: [{ code: 'limited_evidence', blocking: false, message: 'Enterprise ARR exposure is unstated in sources.' }],
      forecast: {
        confidence: 'low',
        probabilities: [
          { outcome: 'Base case materializes', probability: 0.31, confidence: 'low' },
          { outcome: 'Upside case materializes', probability: 0.16, confidence: 'low' },
          { outcome: 'Downside case materializes', probability: 0.53, confidence: 'medium' },
        ],
      },
      outline: {
        title: 'CoreDB BSL 1.1 Relicensing Stress Test (MiniMax M3)',
        summary: 'Downside dominates: coordinated fork announcement by maintainers and cloud-partner retaliation trigger enterprise renewal freezes.',
        sections: [
          {
            title: 'Stakeholder Reactions: Maintainers, Foundation & Cloud Vendors',
            content: 'Lead maintainer Elena Vance opposes the relicensing and launches an open-governance fork [doc_bsl_memo]. Cloud vendor lead Marcus Cole rejects the BSL terms and prepares a competing managed fork [reddit:trace:19]. Foundation counsel Nadia Okafor urges neutral arbitration and a clear carve-out [doc_oss_charter].',
          },
          {
            title: 'Enterprise Procurement Freeze & Switching Risk',
            content: 'Mid-market legal teams halt renewals until license audit ambiguity clears [doc_procurement_faq].',
          },
        ],
      },
      markdown_content:
        '## Stakeholder Reactions: Maintainers, Foundation & Cloud Vendors\n' +
        'Lead maintainer Elena Vance opposes the relicensing and launches an open-governance fork [doc_bsl_memo]. ' +
        'Cloud vendor lead Marcus Cole rejects the BSL terms and prepares a competing managed fork [reddit:trace:19]. ' +
        'Foundation counsel Nadia Okafor urges neutral arbitration and a clear carve-out [doc_oss_charter].\n\n' +
        '## Enterprise Procurement Freeze & Switching Risk\n' +
        'Mid-market legal teams halt renewals until license audit ambiguity clears [doc_procurement_faq].',
    }
  }
}

function summarizeDemoReport(report) {
  const text = report.markdown_content || (report.outline?.sections || []).map(s => s.content || '').join('\n')
  const words = text.trim() ? text.trim().split(/\s+/).length : 0
  return {
    report_id: report.report_id,
    simulation_id: report.simulation_id,
    graph_id: report.graph_id,
    title: report.outline?.title || report.report_id,
    simulation_requirement: report.simulation_requirement || '',
    status: report.status || 'completed',
    report_mode: report.report_mode || 'prediction',
    report_depth: report.report_depth || 'standard',
    evidence_only: Boolean(report.evidence_only || report.forecast?.status === 'unavailable'),
    llm_provider: report.llm_provider || 'unrecorded',
    llm_model: report.llm_model || 'unrecorded',
    quality_score: report.quality_score?.score ?? null,
    elapsed_seconds: report.timing?.total_seconds ?? null,
    section_count: report.outline?.sections?.length || 0,
    word_count: words,
    validation_issue_count: (report.validation_issues || []).length,
    forecast_confidence: report.forecast?.confidence || null,
    created_at: report.created_at || '',
    completed_at: report.completed_at || '',
  }
}

function extractDemoCitations(report) {
  const text = report.markdown_content || (report.outline?.sections || []).map(s => s.content || '').join('\n')
  const found = new Set()
  for (const m of text.matchAll(/\b(?:doc_[a-zA-Z0-9_-]{3,}|(?:twitter|reddit):trace:[a-zA-Z0-9_:-]+)\b/gi)) {
    found.add(m[0].toLowerCase())
  }
  return Array.from(found).sort()
}

function buildDemoModelDiff(state, leftId, rightId) {
  const left = state.reports[leftId]
  const right = state.reports[rightId]
  const leftMeta = summarizeDemoReport(left)
  const rightMeta = summarizeDemoReport(right)

  const sameSimulation = left.simulation_id === right.simulation_id
  const sameModel = leftMeta.llm_model !== 'unrecorded' && leftMeta.llm_model === rightMeta.llm_model
  const sameProvider = leftMeta.llm_provider !== 'unrecorded' && leftMeta.llm_provider === rightMeta.llm_provider

  const leftProbs = !leftMeta.evidence_only && Array.isArray(left.forecast?.probabilities) ? left.forecast.probabilities : []
  const rightProbs = !rightMeta.evidence_only && Array.isArray(right.forecast?.probabilities) ? right.forecast.probabilities : []
  const forecastAvailable = leftProbs.length > 0 && rightProbs.length > 0

  let forecastComparison = {
    available: false,
    left_status: leftMeta.evidence_only ? 'evidence_only' : 'available',
    right_status: rightMeta.evidence_only ? 'evidence_only' : 'available',
    outcomes: [],
    left_modal_outcome: null,
    right_modal_outcome: null,
    modal_agreement: null,
    max_abs_delta_pp: 0,
    mean_abs_delta_pp: 0,
    l1_distance_pp: 0,
  }

  if (forecastAvailable) {
    const norm = label => {
      const low = String(label || '').toLowerCase()
      if (low.includes('base')) return 'base'
      if (low.includes('upside')) return 'upside'
      if (low.includes('downside')) return 'downside'
      return low.replace(/[^a-z0-9]+/g, '_')
    }
    const lMap = Object.fromEntries(leftProbs.map(p => [norm(p.outcome), p]))
    const rMap = Object.fromEntries(rightProbs.map(p => [norm(p.outcome), p]))
    const keys = Array.from(new Set([...Object.keys(lMap), ...Object.keys(rMap)]))
    const outcomes = keys.map(key => {
      const lp = Number(lMap[key]?.probability || 0) * 100
      const rp = Number(rMap[key]?.probability || 0) * 100
      const delta = Number((rp - lp).toFixed(1))
      return {
        key,
        label: rMap[key]?.outcome || lMap[key]?.outcome || key,
        left_probability: Number(lp.toFixed(1)),
        right_probability: Number(rp.toFixed(1)),
        delta_pp: delta,
        abs_delta_pp: Number(Math.abs(delta).toFixed(1)),
      }
    })
    const lModal = leftProbs.reduce((best, cur) => (cur.probability > best.probability ? cur : best), leftProbs[0])
    const rModal = rightProbs.reduce((best, cur) => (cur.probability > best.probability ? cur : best), rightProbs[0])
    const absDeltas = outcomes.map(o => o.abs_delta_pp)
    forecastComparison = {
      available: true,
      left_status: 'available',
      right_status: 'available',
      outcomes,
      left_modal_outcome: lModal.outcome,
      right_modal_outcome: rModal.outcome,
      modal_agreement: norm(lModal.outcome) === norm(rModal.outcome),
      max_abs_delta_pp: Math.max(...absDeltas, 0),
      mean_abs_delta_pp: Number((absDeltas.reduce((a, b) => a + b, 0) / Math.max(1, absDeltas.length)).toFixed(1)),
      l1_distance_pp: Number(absDeltas.reduce((a, b) => a + b, 0).toFixed(1)),
    }
  }

  const lCites = extractDemoCitations(left)
  const rCites = extractDemoCitations(right)
  const rSet = new Set(rCites)
  const lSet = new Set(lCites)
  const shared = lCites.filter(c => rSet.has(c))
  const unionSize = new Set([...lCites, ...rCites]).size
  const citeJaccard = unionSize > 0 ? Number((shared.length / unionSize).toFixed(3)) : null

  const isBslPair = new Set([leftId, rightId]).has(DEMO_IDS.bslVeniceReportId) && new Set([leftId, rightId]).has(DEMO_IDS.bslMinimaxReportId)
  const stakeholders = isBslPair
    ? [
        {
          entity: 'Marcus Cole (Cloud Vendor)',
          left_stance: leftId === DEMO_IDS.bslVeniceReportId ? 'cautious' : 'opposed',
          right_stance: rightId === DEMO_IDS.bslMinimaxReportId ? 'opposed' : 'cautious',
          flipped: true,
          left_excerpt: leftId === DEMO_IDS.bslVeniceReportId
            ? 'Cloud vendor lead Marcus Cole cautiously supports commercial guardrails if managed-service exclusions are clarified.'
            : 'Cloud vendor lead Marcus Cole rejects the BSL terms and prepares a competing managed fork.',
          right_excerpt: rightId === DEMO_IDS.bslMinimaxReportId
            ? 'Cloud vendor lead Marcus Cole rejects the BSL terms and prepares a competing managed fork.'
            : 'Cloud vendor lead Marcus Cole cautiously supports commercial guardrails if managed-service exclusions are clarified.',
        },
        {
          entity: 'Elena Vance (Core Maintainer)',
          left_stance: 'opposed',
          right_stance: 'opposed',
          flipped: false,
          left_excerpt: 'Lead maintainer Elena Vance strongly opposes the BSL 1.1 license change and warns of a community fork.',
          right_excerpt: 'Lead maintainer Elena Vance opposes the relicensing and launches an open-governance fork.',
        },
        {
          entity: 'Nadia Okafor (Foundation Counsel)',
          left_stance: 'cautious',
          right_stance: 'cautious',
          flipped: false,
          left_excerpt: 'Foundation counsel Nadia Okafor calls for an Apache 2.0 plugin carve-out.',
          right_excerpt: 'Foundation counsel Nadia Okafor urges neutral arbitration and a clear carve-out.',
        },
      ]
    : []

  const flippedCount = stakeholders.filter(s => s.flipped).length
  const agreedCount = stakeholders.length - flippedCount
  const stanceRatio = stakeholders.length > 0 ? Number((agreedCount / stakeholders.length).toFixed(3)) : null

  const leftSections = (left.outline?.sections || []).map(s => s.title)
  const rightSections = (right.outline?.sections || []).map(s => s.title)

  const weights = []
  if (forecastComparison.available) {
    let fc = Math.max(0, 100 - forecastComparison.max_abs_delta_pp * 2.5)
    if (!forecastComparison.modal_agreement) fc = Math.max(0, fc - 20)
    weights.push([fc, 0.4])
  }
  if (citeJaccard != null) weights.push([citeJaccard * 100, 0.25])
  if (stanceRatio != null) weights.push([stanceRatio * 100, 0.2])
  weights.push([isBslPair ? 52 : 76, 0.15])
  const wSum = weights.reduce((acc, [, w]) => acc + w, 0) || 1
  const consensusScore = Math.max(0, Math.min(100, Math.round(weights.reduce((acc, [s, w]) => acc + s * w, 0) / wSum)))
  const consensusBand = consensusScore >= 75 ? 'high' : consensusScore >= 45 ? 'moderate' : 'divergent'

  const alerts = []
  if (forecastComparison.available && forecastComparison.modal_agreement === false) {
    alerts.push({
      severity: 'warning',
      code: 'modal_outcome_flip',
      title: 'Modal forecast outcome flipped',
      detail: `Left predicts '${forecastComparison.left_modal_outcome}' while right predicts '${forecastComparison.right_modal_outcome}' — outcome is model-sensitive.`,
    })
  }
  if (forecastComparison.available && forecastComparison.max_abs_delta_pp >= 15) {
    alerts.push({
      severity: 'warning',
      code: 'large_probability_divergence',
      title: `Large forecast divergence (${forecastComparison.max_abs_delta_pp.toFixed(1)} pp)`,
      detail: 'At least one scenario branch shifted by 15 percentage points or more between models.',
    })
  }
  if (flippedCount > 0) {
    alerts.push({
      severity: 'warning',
      code: 'stakeholder_stance_flip',
      title: `${flippedCount} stakeholder stance shift(s) detected`,
      detail: `Different inferred polarity for: ${stakeholders.filter(s => s.flipped).map(s => s.entity).join(', ')}.`,
    })
  }
  if (!sameSimulation) {
    alerts.push({
      severity: 'info',
      code: 'cross_simulation_comparison',
      title: 'Cross-simulation comparison',
      detail: 'These reports belong to different demo scenarios; differences reflect both scenario and model changes.',
    })
  } else if (sameModel) {
    alerts.push({
      severity: 'info',
      code: 'same_model_comparison',
      title: `Same-model comparison (${leftMeta.llm_model})`,
      detail: 'Both reports used the same model; compare the BSL Venice vs. MiniMax showcase pair to inspect cross-model sensitivity.',
    })
  }

  return {
    left: leftMeta,
    right: rightMeta,
    scope_match: {
      same_simulation: sameSimulation,
      same_graph: left.graph_id === right.graph_id,
      same_provider: sameProvider,
      same_model: sameModel,
    },
    consensus: {
      score: consensusScore,
      band: consensusBand,
      signals_used: weights.length,
    },
    alerts,
    forecast_comparison: forecastComparison,
    grounding_comparison: {
      left_citation_count: lCites.length,
      right_citation_count: rCites.length,
      shared_citations: shared,
      left_only_citations: lCites.filter(c => !rSet.has(c)),
      right_only_citations: rCites.filter(c => !lSet.has(c)),
      citation_jaccard: citeJaccard,
      left_issue_codes: (left.validation_issues || []).map(i => i.code || 'issue'),
      right_issue_codes: (right.validation_issues || []).map(i => i.code || 'issue'),
      validation_issue_delta: (right.validation_issues || []).length - (left.validation_issues || []).length,
      left_quality_score: leftMeta.quality_score,
      right_quality_score: rightMeta.quality_score,
      quality_score_delta:
        leftMeta.quality_score != null && rightMeta.quality_score != null
          ? Number((rightMeta.quality_score - leftMeta.quality_score).toFixed(1))
          : null,
    },
    stance_comparison: {
      evaluated_count: stakeholders.length,
      agreed_count: agreedCount,
      flipped_count: flippedCount,
      agreement_ratio: stanceRatio,
      stakeholders,
    },
    section_comparison: {
      left_sections: leftSections,
      right_sections: rightSections,
      shared_sections: leftSections.filter(s => rightSections.includes(s)),
      left_only_sections: leftSections.filter(s => !rightSections.includes(s)),
      right_only_sections: rightSections.filter(s => !leftSections.includes(s)),
      lexical_jaccard: isBslPair ? 0.52 : 0.76,
      shared_themes: isBslPair
        ? ['bsl', 'relicensing', 'maintainers', 'fork', 'carve-out', 'enterprise', 'apache']
        : ['atlas', 'pricing', 'monthly', 'annual', 'harborcli', 'audit'],
      left_distinct_themes: isBslPair ? ['guardrails', 'migration'] : ['evidence-only'],
      right_distinct_themes: isBslPair ? ['procurement', 'arbitration'] : ['ensemble'],
    },
  }
}

export function createDemoApiAdapter(initialState = createInitialDemoState()) {
  const state = initialState
  seedDemoModelDiffReports(state)
  state.arenas ||= [buildDemoArenaRun(state, DEMO_IDS.simulationId, 'red_team_war_room', {}, 1)]
  state.arenaCounter ||= 2
  state.caseOutcomes ||= {}

  function getReportMarkdown(reportId) {
    const report = state.reports[reportId] || state.reports[DEMO_IDS.evidenceReportId]
    return renderReportMarkdown(report)
  }

  function handleDemoRequest(config = {}) {
    const method = String(config.method || 'get').toLowerCase()
    const { pathname, params } = normalizeUrl(config.url, config.params)
    const body = parseBody(config.data)

    // System readiness
    if (method === 'get' && pathname === '/api/status') {
      return Promise.resolve(
        okResponse(config, {
          readiness: 'ready',
          llm: {
            model: 'Static Demo Snapshot (Offline)',
            state: 'ready',
            message: 'Preloaded fictional Project Atlas scenario — zero live LLM calls.',
          },
          embedding: {
            model: 'Pre-indexed Static Graph',
            state: 'ready',
            message: '10 entities and 12 source-linked edges bundled locally in-browser.',
          },
          neo4j: { healthy: true },
          control_db: { healthy: true },
          disk: {
            areas: [
              {
                name: 'static_demo_bundle',
                free_bytes: null,
                message: 'In-browser session only; reloading resets edits.',
              },
            ],
          },
        })
      )
    }

    // Execution / workflow controls
    if (method === 'get' && pathname === '/api/execution/configuration') {
      return Promise.resolve(
        okResponse(config, {
          provider: 'Static Demo (Offline)',
          model: 'Preloaded Project Atlas Snapshot',
          controls_available: true,
          configured: true,
          authorization_blocker: null,
          quotas: { managed: false },
        })
      )
    }
    if (method === 'post' && pathname === '/api/execution/authorize') {
      return Promise.resolve(
        okResponse(config, {
          workflow_id: 'wf_demo_atlas',
          state: 'authorized',
          admitted: 0,
          max_requests: body.max_requests || 60,
          in_flight: 0,
          unknown_usage_attempts: 0,
          elapsed_seconds: 0,
          admission_closed: false,
          provider: 'Static Demo (Offline)',
          model: 'Preloaded Project Atlas Snapshot',
        })
      )
    }
    if (method === 'post' && pathname === '/api/execution/estimate') {
      return Promise.resolve(okResponse(config, buildDemoRuntimeEstimate(body)))
    }
    if (method === 'get' && pathname === '/api/execution/resolve') {
      return Promise.resolve(okResponse(config, { workflow_id: 'wf_demo_atlas' }))
    }
    if (pathname.startsWith('/api/execution/')) {
      return Promise.resolve(
        okResponse(config, {
          workflow_id: 'wf_demo_atlas',
          state: pathname.endsWith('/stop') ? 'stopped' : 'authorized',
          admitted: 0,
          max_requests: 60,
          in_flight: 0,
          unknown_usage_attempts: 0,
          elapsed_seconds: 0,
          admission_closed: false,
          provider: 'Static Demo (Offline)',
          model: 'Preloaded Project Atlas Snapshot',
        })
      )
    }

    // Market status
    if (method === 'get' && pathname === '/api/market/status') {
      return Promise.resolve(okResponse(config, { enabled: false, provider: 'offline-demo', fred_configured: false }))
    }

    // Projects & graphs
    if (method === 'get' && pathname.startsWith('/api/graph/project/')) {
      return Promise.resolve(okResponse(config, clone(state.project)))
    }
    if (method === 'get' && pathname.startsWith('/api/graph/data/')) {
      return Promise.resolve(okResponse(config, clone(state.graph)))
    }
    if (method === 'get' && /^\/api\/graph\/[^/]+\/embedding-status$/.test(pathname)) {
      return Promise.resolve(
        okResponse(config, {
          graph_id: state.graph.graph_id,
          ready: true,
          coverage: 1.0,
          total_nodes: state.graph.node_count,
          embedded_nodes: state.graph.node_count,
        })
      )
    }
    if (method === 'get' && /^\/api\/graph\/[^/]+\/quality$/.test(pathname)) {
      return Promise.resolve(
        okResponse(config, {
          graph_id: state.graph.graph_id,
          status: 'pass',
          score: 94,
          safe_to_report: true,
          deductions: [],
        })
      )
    }
    if (method === 'get' && /^\/api\/graph\/[^/]+\/evidence-radar$/.test(pathname)) {
      return Promise.resolve(okResponse(config, buildDemoEvidenceRadar(state)))
    }
    if (method === 'post' && /^\/api\/graph\/[^/]+\/benchmark-embeddings$/.test(pathname)) {
      return Promise.resolve(
        okResponse(config, {
          query_count: 3,
          providers: [
            {
              provider: { provider_id: 'ollama:nomic-embed-text (demo baseline)' },
              embedding_latency: { p50_ms: 18 },
              graph_search_latency: { p50_ms: 9 },
              queries: [],
            },
          ],
          overlap: { top_k_overlap_by_query: [{ overlap: 0.92 }] },
        })
      )
    }
    if (method === 'post' && /^\/api\/graph\/[^/]+\/reembed$/.test(pathname)) {
      return Promise.resolve(okResponse(config, { reembedded: state.graph.node_count, demo: true }))
    }
    if (method === 'post' && pathname === '/api/graph/ontology/generate') {
      return Promise.resolve(okResponse(config, clone(state.project)))
    }
    if (method === 'post' && pathname === '/api/graph/build') {
      return Promise.resolve(okResponse(config, { task_id: 'task_demo_graph_build', graph_id: state.graph.graph_id }))
    }
    if (method === 'get' && pathname.startsWith('/api/graph/task/')) {
      return Promise.resolve(
        okResponse(config, {
          status: 'completed',
          progress: 100,
          message: 'Static demo graph ready',
          result: { graph_id: state.graph.graph_id },
        })
      )
    }

    // Calibration ledger & per-case outcomes
    if (method === 'get' && pathname === '/api/graph/calibration/ledger') {
      const allOutcomes = Object.values(state.caseOutcomes).flat()
      return Promise.resolve(
        okResponse(config, {
          summary: buildDemoCalibrationSummary(allOutcomes, state.cases.length),
          outcomes: clone(allOutcomes),
        })
      )
    }
    const caseCalibrationMatch = pathname.match(/^\/api\/graph\/case\/([^/]+)\/calibration$/)
    if (method === 'get' && caseCalibrationMatch) {
      const caseId = decodeURIComponent(caseCalibrationMatch[1])
      const outcomes = state.caseOutcomes[caseId] || []
      return Promise.resolve(
        okResponse(config, {
          case_id: caseId,
          summary: buildDemoCalibrationSummary(outcomes, 1),
          outcomes: clone(outcomes),
        })
      )
    }
    const caseOutcomesMatch = pathname.match(/^\/api\/graph\/case\/([^/]+)\/outcomes$/)
    if (method === 'post' && caseOutcomesMatch) {
      const caseId = decodeURIComponent(caseOutcomesMatch[1])
      const caseObj = state.cases.find(c => c.case_id === caseId) || state.cases[0]
      const actualOutcome = String(body.actual_outcome || '').trim()
      if (!actualOutcome) {
        return errorResponse(config, 400, 'Please enter an observed outcome label.')
      }
      const targetVer = (caseObj?.versions || []).find(v => v.version_id === body.version_id)
        || caseObj?.versions?.[caseObj.versions.length - 1]
      const snap = targetVer?.prediction_snapshots?.[targetVer.prediction_snapshots.length - 1] || {}
      const probs = Array.isArray(snap._meta?.probabilities) && snap._meta.probabilities.length
        ? snap._meta.probabilities.map(p => ({ outcome: p.outcome, probability: Number(p.probability || 0) }))
        : Object.entries(snap)
          .filter(([k, v]) => !k.startsWith('_') && k !== 'confidence' && k !== 'point_estimate' && typeof v === 'number')
          .map(([outcome, probability]) => ({ outcome, probability: Number(probability) }))
      const sorted = [...probs].sort((a, b) => b.probability - a.probability)
      const top = sorted[0] || { outcome: actualOutcome, probability: 0.5 }
      const matched = probs.find(p => p.outcome.toLowerCase() === actualOutcome.toLowerCase())
      const predProb = matched ? matched.probability : 0
      const hit = top.outcome.toLowerCase() === actualOutcome.toLowerCase()
      const brier = probs.length
        ? Number((probs.reduce((acc, p) => acc + ((p.outcome.toLowerCase() === actualOutcome.toLowerCase() ? 1 : 0) - p.probability) ** 2, 0) / probs.length).toFixed(4))
        : 0.25
      const skill = Number((1 - brier / 0.25).toFixed(4))
      const outcomeRecord = {
        outcome_id: `out_demo_${Date.now().toString(36)}`,
        version_number: targetVer?.version_number || 1,
        horizon: body.horizon || '30d',
        observed_at: new Date().toISOString(),
        observed_summary: body.observed_summary || '',
        scored: probs.length > 0,
        demo_mode: true,
        metrics: {
          actual_outcome: actualOutcome,
          top_predicted_outcome: top.outcome,
          top_predicted_probability: top.probability,
          predicted_probability_for_actual: predProb,
          hit,
          brier_score: brier,
          brier_skill_score: skill,
          calibration_band: brier <= 0.1 ? 'excellent' : brier <= 0.2 ? 'good' : 'moderate',
        },
        postmortem: {
          headline: `[Static Demo] Recorded "${actualOutcome}" in browser session (Brier ${brier.toFixed(3)}). Reloading resets demo edits.`,
          aligned_personas: [{ name: 'Priya Nair (Enterprise Security Lead)', stance: 'supportive', rationale: 'Highlighted bundled compliance value.' }],
          missed_personas: [{ name: 'Maya Lin (Indie Maintainer)', stance: 'opposing', rationale: 'Flagged solo renewal churn risk.' }],
          root_cause_gaps: body.missing_evidence_notes ? [body.missing_evidence_notes] : [],
        },
      }
      state.caseOutcomes[caseId] ||= []
      state.caseOutcomes[caseId].unshift(outcomeRecord)
      const calibration = buildDemoCalibrationSummary(state.caseOutcomes[caseId], 1)
      return Promise.resolve(okResponse(config, { demo_mode: true, outcome: clone(outcomeRecord), calibration }))
    }

    // Cases
    if (method === 'get' && pathname === '/api/graph/case/list') {
      return Promise.resolve(okResponse(config, { cases: clone(state.cases) }))
    }
    if (method === 'post' && pathname === '/api/graph/case/create') {
      return errorResponse(config, 400, 'Creating new cases requires a local CrowdLens install. Explore the preloaded Project Atlas case.')
    }
    const caseCompareMatch = pathname.match(/^\/api\/graph\/case\/([^/]+)\/compare$/)
    if (method === 'post' && caseCompareMatch) {
      const caseObj = state.cases.find(c => c.case_id === decodeURIComponent(caseCompareMatch[1])) || state.cases[0]
      const fromVer = caseObj.versions.find(v => v.version_id === body.from_version_id) || caseObj.versions[0]
      const toVer = caseObj.versions.find(v => v.version_id === body.to_version_id) || caseObj.versions[caseObj.versions.length - 1]
      const fromSnap = fromVer?.prediction_snapshots?.[fromVer.prediction_snapshots.length - 1] || {}
      const toSnap = toVer?.prediction_snapshots?.[toVer.prediction_snapshots.length - 1] || {}
      const keys = new Set([
        ...Object.keys(fromSnap).filter(k => !k.startsWith('_') && k !== 'confidence' && k !== 'point_estimate'),
        ...Object.keys(toSnap).filter(k => !k.startsWith('_') && k !== 'confidence' && k !== 'point_estimate'),
      ])
      const changed = {}
      for (const key of keys) {
        const fromVal = typeof fromSnap[key] === 'number' ? fromSnap[key] : null
        const toVal = typeof toSnap[key] === 'number' ? toSnap[key] : null
        if (fromVal !== toVal) {
          changed[key] = {
            from: fromVal,
            to: toVal,
            delta: typeof fromVal === 'number' && typeof toVal === 'number' ? Number((toVal - fromVal).toFixed(4)) : null,
          }
        }
      }
      return Promise.resolve(
        okResponse(config, {
          case_id: caseObj.case_id,
          from_version_id: fromVer?.version_id,
          to_version_id: toVer?.version_id,
          changed_predictions: changed,
        })
      )
    }
    const caseVersionsMatch = pathname.match(/^\/api\/graph\/case\/([^/]+)\/versions$/)
    if (method === 'get' && caseVersionsMatch) {
      const caseObj = state.cases.find(c => c.case_id === decodeURIComponent(caseVersionsMatch[1])) || state.cases[0]
      return Promise.resolve(okResponse(config, clone(caseObj.versions)))
    }
    const caseGetMatch = pathname.match(/^\/api\/graph\/case\/([^/]+)$/)
    if (method === 'get' && caseGetMatch) {
      const caseObj = state.cases.find(c => c.case_id === decodeURIComponent(caseGetMatch[1])) || state.cases[0]
      return Promise.resolve(okResponse(config, clone(caseObj)))
    }

    // Simulation endpoints
    if (method === 'get' && pathname === '/api/simulation/history') {
      return Promise.resolve(
        okResponse(config, [
          {
            simulation_id: DEMO_IDS.simulationId,
            project_id: DEMO_IDS.projectId,
            report_id: DEMO_IDS.evidenceReportId,
            report_status: state.reports[DEMO_IDS.evidenceReportId].status,
            simulation_requirement: state.project.simulation_requirement,
            files: clone(state.project.files),
            current_round: 4,
            total_rounds: 4,
            created_at: state.project.created_at,
          },
        ])
      )
    }
    if (method === 'get' && pathname === '/api/simulation/list') {
      return Promise.resolve(okResponse(config, [clone(state.simulation)]))
    }
    if (method === 'post' && pathname === '/api/simulation/create') {
      return Promise.resolve(okResponse(config, clone(state.simulation)))
    }
    if (method === 'post' && pathname === '/api/simulation/prepare') {
      return Promise.resolve(
        okResponse(config, {
          already_prepared: true,
          simulation_id: DEMO_IDS.simulationId,
          status: 'ready',
          participant_selection: clone(state.simulationConfig.participant_selection),
          forecast_settings: clone(state.simulationConfig.forecast_settings),
          prediction_settings: clone(state.simulationConfig.prediction_settings),
        })
      )
    }
    if (method === 'post' && pathname === '/api/simulation/prepare/status') {
      return Promise.resolve(
        okResponse(config, {
          status: 'completed',
          progress: 100,
          already_prepared: true,
          message: 'Static demo simulation environment ready',
        })
      )
    }
    if (method === 'post' && pathname === '/api/simulation/start') {
      return Promise.resolve(okResponse(config, clone(state.runStatus)))
    }
    if (method === 'post' && (pathname === '/api/simulation/stop' || pathname === '/api/simulation/close-env')) {
      return Promise.resolve(okResponse(config, { ...clone(state.runStatus), stopped: true }))
    }
    if (method === 'post' && pathname === '/api/simulation/env-status') {
      return Promise.resolve(
        okResponse(config, {
          env_alive: false,
          interview_available: true,
          interview_mode: 'stateless',
          status: 'completed',
          message: 'Static demo stateless persona interview mode.',
        })
      )
    }
    if (method === 'post' && pathname === '/api/simulation/run-ensemble') {
      return Promise.resolve(okResponse(config, { task_id: 'task_demo_ensemble' }))
    }
    if (method === 'post' && pathname === '/api/simulation/run-ensemble/status') {
      return Promise.resolve(
        okResponse(config, {
          status: 'completed',
          progress: 100,
          message: 'Loaded pre-computed 5-seed ensemble (static demo).',
          result: {
            ensemble: {
              runs: 5,
              completed_runs: 5,
              mean_net: -0.18,
              std_net: 0.09,
              total_actions: 92,
            },
          },
        })
      )
    }
    if (method === 'post' && pathname === '/api/simulation/interview/batch') {
      const interviews = Array.isArray(body.interviews) ? body.interviews : []
      const results = {}
      for (const item of interviews) {
        const agentIdx = Number(item.agent_id)
        const profile = state.profiles[agentIdx] || state.profiles[0]
        const reply = buildDemoAgentReply(profile, item.prompt || '')
        results[`reddit_${agentIdx}`] = { agent_id: agentIdx, response: reply }
      }
      return Promise.resolve(okResponse(config, { result: { results } }))
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/profiles(\/realtime)?$/.test(pathname)) {
      return Promise.resolve(
        okResponse(config, {
          profiles: clone(state.profiles),
          total_expected: state.profiles.length,
        })
      )
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/config\/realtime$/.test(pathname)) {
      return Promise.resolve(
        okResponse(config, {
          config_generated: true,
          generation_stage: 'completed',
          config: clone(state.simulationConfig),
          summary: {
            total_agents: state.profiles.length,
            simulation_hours: state.simulationConfig.time_config.total_simulation_hours,
            initial_posts_count: state.simulationConfig.event_config.initial_posts.length,
            hot_topics_count: state.simulationConfig.event_config.hot_topics.length,
            has_twitter_config: true,
            has_reddit_config: true,
          },
        })
      )
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/config$/.test(pathname)) {
      return Promise.resolve(okResponse(config, clone(state.simulationConfig)))
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/run-status\/detail$/.test(pathname)) {
      return Promise.resolve(
        okResponse(config, {
          all_actions: clone(state.actions),
          activity_summary: clone(state.runStatus.activity_summary),
          platform_activity: clone(state.runStatus.platform_activity),
        })
      )
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/run-status$/.test(pathname)) {
      return Promise.resolve(okResponse(config, clone(state.runStatus)))
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/diagnostics$/.test(pathname)) {
      return Promise.resolve(okResponse(config, clone(state.diagnostics)))
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/economy\/summary$/.test(pathname)) {
      return Promise.resolve(okResponse(config, null))
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+\/economy\/events$/.test(pathname)) {
      return Promise.resolve(okResponse(config, { events: [] }))
    }
    if (method === 'get' && pathname === '/api/simulation/compare') {
      return Promise.resolve(
        okResponse(config, buildDemoBranchDiff(params.baseline_id, params.branch_id))
      )
    }
    const simBranchesMatch = pathname.match(/^\/api\/simulation\/([^/]+)\/branches$/)
    if (method === 'get' && simBranchesMatch) {
      const simId = decodeURIComponent(simBranchesMatch[1])
      return Promise.resolve(
        okResponse(config, {
          simulation_id: simId,
          project_simulations: [
            { simulation_id: DEMO_IDS.simulationId, branch_label: 'Baseline ($49 Pro)', is_counterfactual: false, status: 'completed' },
            { simulation_id: DEMO_BRANCH_ID, branch_label: 'Add $39/seat bridge tier + monthly lock', is_counterfactual: true, status: 'completed' },
          ],
        })
      )
    }
    const arenaAuditMatch = pathname.match(/^\/api\/simulation\/([^/]+)\/arenas\/audit-claim$/)
    if (method === 'post' && arenaAuditMatch) {
      const statement = String(body.statement || '').trim()
      const lower = statement.toLowerCase()
      const matched = (state.graph?.edges || []).filter(e => {
        const fact = String(e.fact || '').toLowerCase()
        return lower && (fact.includes(lower.slice(0, 20)) || lower.includes('49') || lower.includes('harborcli') || lower.includes('maya') || lower.includes('priya'))
      })
      const supported = matched.length > 0 && !/\b(90%|99%|1000)\b/.test(lower)
      return Promise.resolve(
        okResponse(config, {
          statement,
          display_text: supported ? statement : `${statement} [UNSUPPORTED BY SOURCES]`,
          citation_status: supported ? 'supported' : 'unsupported',
          flagged_unsupported: !supported,
          flag_tag: supported ? '' : '[UNSUPPORTED BY SOURCES]',
          unverified_numbers: supported ? [] : (statement.match(/\b\d+(?:\.\d+)?%?/g) || []),
          evidence_citations: supported
            ? matched.slice(0, 2).map(e => ({ edge_uuid: e.uuid, relation: e.name, fact: e.fact }))
            : [],
          reason: supported
            ? `Backed by ${Math.min(matched.length, 2)} Project Atlas source fact(s) in static demo mode.`
            : 'Statement not substantiated by the preloaded Project Atlas graph facts.',
        })
      )
    }
    const arenaRunMatch = pathname.match(/^\/api\/simulation\/([^/]+)\/arenas\/run$/)
    if (method === 'post' && arenaRunMatch) {
      const simId = decodeURIComponent(arenaRunMatch[1])
      const run = buildDemoArenaRun(state, simId, body.arena_type || 'red_team_war_room', body.params || {}, state.arenaCounter++)
      state.arenas.unshift(run)
      return Promise.resolve(okResponse(config, clone(run)))
    }
    const arenaGetMatch = pathname.match(/^\/api\/simulation\/([^/]+)\/arenas\/([^/]+)$/)
    if (method === 'get' && arenaGetMatch) {
      const runId = decodeURIComponent(arenaGetMatch[2])
      const found = state.arenas.find(r => r.arena_run_id === runId)
      if (!found) return errorResponse(config, 404, 'arena_run_not_found')
      return Promise.resolve(okResponse(config, clone(found)))
    }
    const arenaListMatch = pathname.match(/^\/api\/simulation\/([^/]+)\/arenas$/)
    if (method === 'get' && arenaListMatch) {
      const simId = decodeURIComponent(arenaListMatch[1])
      return Promise.resolve(okResponse(config, { simulation_id: simId, runs: clone(state.arenas) }))
    }
    if (method === 'get' && /^\/api\/simulation\/[^/]+$/.test(pathname)) {
      return Promise.resolve(okResponse(config, clone(state.simulation)))
    }

    // Cross-Model Diff (offline showcase)
    if (method === 'get' && pathname === '/api/report/compare-models/candidates') {
      const orderedIds = [
        DEMO_IDS.bslVeniceReportId,
        DEMO_IDS.bslMinimaxReportId,
        DEMO_IDS.forecastReportId,
        DEMO_IDS.evidenceReportId,
        ...Object.keys(state.reports).filter(
          id =>
            ![
              DEMO_IDS.bslVeniceReportId,
              DEMO_IDS.bslMinimaxReportId,
              DEMO_IDS.forecastReportId,
              DEMO_IDS.evidenceReportId,
            ].includes(id)
        ),
      ]
      const list = orderedIds
        .map(id => state.reports[id])
        .filter(Boolean)
        .filter(r => !params.simulation_id || r.simulation_id === params.simulation_id)
        .map(summarizeDemoReport)
      return Promise.resolve(okResponse(config, { reports: list, total: list.length }))
    }

    if (method === 'get' && pathname === '/api/report/compare-models/providers') {
      return Promise.resolve(okResponse(config, { providers: [], total: 0 }))
    }

    if (method === 'get' && pathname === '/api/report/compare-models') {
      const leftId = String(params.left || '').trim()
      const rightId = String(params.right || '').trim()
      if (!leftId || !rightId) return errorResponse(config, 400, 'missing_report_ids')
      if (leftId === rightId) return errorResponse(config, 400, 'same_report_id')
      if (!state.reports[leftId]) return errorResponse(config, 404, `report_not_found:${leftId}`)
      if (!state.reports[rightId]) return errorResponse(config, 404, `report_not_found:${rightId}`)
      return Promise.resolve(okResponse(config, buildDemoModelDiff(state, leftId, rightId)))
    }

    // Report generation & chat
    if (method === 'post' && pathname === '/api/report/generate') {
      const targetId = body.evidence_only ? DEMO_IDS.evidenceReportId : DEMO_IDS.forecastReportId
      return Promise.resolve(okResponse(config, { report_id: targetId, task_id: `task_${targetId}` }))
    }
    if (method === 'post' && pathname === '/api/report/generate/status') {
      return Promise.resolve(okResponse(config, { status: 'completed', progress: 100 }))
    }
    if (method === 'post' && pathname === '/api/report/chat') {
      const report = state.reports[body.report_id] || state.reports[DEMO_IDS.evidenceReportId]
      return Promise.resolve(
        okResponse(config, {
          response: buildDemoReportChatReply(report, body.message),
        })
      )
    }

    // Human reviews on evidence proposals
    const reviewExportMatch = pathname.match(/^\/api\/report\/([^/]+)\/evidence-proposals\/([^/]+)\/human-reviews\/export$/)
    if (method === 'get' && reviewExportMatch) {
      const reportId = decodeURIComponent(reviewExportMatch[1])
      const proposalId = decodeURIComponent(reviewExportMatch[2])
      const proposal = (state.proposals[reportId] || []).find(p => p.proposal_id === proposalId)
      if (!proposal) return errorResponse(config, 404, 'proposal_not_found')
      const bundle = ensureHumanReviewBundle(state, reportId, proposal)
      const payload = JSON.stringify({ exported_at: new Date().toISOString(), demo_mode: true, ...bundle }, null, 2)
      const blob = new Blob([payload], { type: 'application/json' })
      return Promise.resolve(blobResponse(config, blob))
    }

    const reviewMatch = pathname.match(/^\/api\/report\/([^/]+)\/evidence-proposals\/([^/]+)\/human-reviews$/)
    if (reviewMatch) {
      const reportId = decodeURIComponent(reviewMatch[1])
      const proposalId = decodeURIComponent(reviewMatch[2])
      const proposal = (state.proposals[reportId] || []).find(p => p.proposal_id === proposalId)
      if (!proposal) return errorResponse(config, 404, 'proposal_not_found')
      const bundle = ensureHumanReviewBundle(state, reportId, proposal)

      if (method === 'get') {
        return Promise.resolve(okResponse(config, clone(bundle)))
      }
      if (method === 'post') {
        const incomingForm = clone(body.form || {})
        const reviewerId = String(incomingForm.reviewer_id || '').trim()
        if (!reviewerId) return errorResponse(config, 400, 'reviewer_id_required')
        const existingIdx = bundle.reviews.findIndex(r => r.form.reviewer_id === reviewerId)
        const currentVersion = existingIdx >= 0 ? bundle.reviews[existingIdx].version : 0
        if (Number(body.expected_version ?? 0) !== currentVersion) {
          return errorResponse(config, 409, 'review_version_conflict')
        }
        const nextVersion = currentVersion + 1
        const reviewedAt = new Date().toISOString()
        const savedEntry = {
          version: nextVersion,
          form: { ...incomingForm, reviewer_id: reviewerId, reviewed_at: reviewedAt },
        }
        if (existingIdx >= 0) bundle.reviews[existingIdx] = savedEntry
        else bundle.reviews.push(savedEntry)
        bundle.history.push({ reviewer_id: reviewerId, version: nextVersion, reviewed_at: reviewedAt })
        bundle.assessment = { disagreements: computeDisagreements(bundle.reviews) }
        return Promise.resolve(okResponse(config, clone(bundle)))
      }
    }

    // Evidence proposals accept / reject / continue / retry / get / create / list
    const proposalActionMatch = pathname.match(/^\/api\/report\/([^/]+)\/evidence-proposals\/([^/]+)\/(accept|reject|continue|retry-audit)$/)
    if (method === 'post' && proposalActionMatch) {
      const reportId = decodeURIComponent(proposalActionMatch[1])
      const proposalId = decodeURIComponent(proposalActionMatch[2])
      const action = proposalActionMatch[3]
      const list = state.proposals[reportId] || []
      const proposal = list.find(p => p.proposal_id === proposalId)
      if (!proposal) return errorResponse(config, 404, 'proposal_not_found')

      if (action === 'reject') {
        proposal.state = 'rejected'
        return Promise.resolve(okResponse(config, clone(proposal)))
      }

      if (action === 'accept') {
        if (body.proposal_digest && body.proposal_digest !== proposal.proposal_digest) {
          return errorResponse(config, 409, 'stale_parent')
        }
        const parentReport = state.reports[reportId]
        if (!parentReport) return errorResponse(config, 404, 'report_not_found')
        if (proposal.accepted_report_id && state.reports[proposal.accepted_report_id]) {
          return Promise.resolve(okResponse(config, { report_id: proposal.accepted_report_id }))
        }
        const newReportId = `${reportId}_rev${state.revisionCounter++}`
        const childReport = clone(parentReport)
        const secIdx = Math.max(0, Number(proposal.section_index || 1) - 1)
        childReport.report_id = newReportId
        childReport.status = 'needs_review'
        childReport.created_at = new Date().toISOString()
        if (childReport.outline?.sections?.[secIdx] && proposal.after?.section) {
          childReport.outline.sections[secIdx].content = proposal.after.section
          childReport.outline.sections[secIdx].claim_ledger = clone(proposal.ledger || [])
          childReport.outline.sections[secIdx].evidence_cards = clone(proposal.sources || [])
        }
        if (proposal.after?.summary && !proposal.summary_unchanged) {
          childReport.outline.summary = proposal.after.summary
        }
        childReport.revision = {
          immutable: true,
          parent_report_id: reportId,
          root_report_id: parentReport.revision?.root_report_id || reportId,
          proposal_id: proposal.proposal_id,
          section_index: proposal.section_index,
          summary_sources: proposal.summary_assessment?.evidence_ids?.length
            ? [
                {
                  text: proposal.after?.summary || childReport.outline.summary,
                  sources: (proposal.sources || []).filter(s => proposal.summary_assessment.evidence_ids.includes(s.evidence_id)),
                },
              ]
            : [],
        }
        state.reports[newReportId] = childReport
        state.proposals[newReportId] = []
        state.agentLogs[newReportId] = buildEvidenceReportLogs(
          newReportId,
          childReport.outline,
          childReport.outline.sections.map(s => s.content)
        )
        state.consoleLogs[newReportId] = [
          `[INFO] Created immutable demo revision ${newReportId} from proposal ${proposal.proposal_id}.`,
          '[INFO] Untouched sections and summary text remain inherited and unverified.',
        ]
        proposal.state = 'accepted'
        proposal.accepted_report_id = newReportId
        return Promise.resolve(okResponse(config, { report_id: newReportId }))
      }

      return Promise.resolve(okResponse(config, clone(proposal)))
    }

    const proposalGetMatch = pathname.match(/^\/api\/report\/([^/]+)\/evidence-proposals\/([^/]+)$/)
    if (method === 'get' && proposalGetMatch) {
      const reportId = decodeURIComponent(proposalGetMatch[1])
      const proposalId = decodeURIComponent(proposalGetMatch[2])
      const proposal = (state.proposals[reportId] || []).find(p => p.proposal_id === proposalId)
      if (!proposal) return errorResponse(config, 404, 'proposal_not_found')
      return Promise.resolve(okResponse(config, clone(proposal)))
    }

    const proposalListMatch = pathname.match(/^\/api\/report\/([^/]+)\/evidence-proposals$/)
    if (proposalListMatch) {
      const reportId = decodeURIComponent(proposalListMatch[1])
      const report = state.reports[reportId]
      if (!report) return errorResponse(config, 404, 'report_not_found')
      state.proposals[reportId] ||= []

      if (method === 'get') {
        return Promise.resolve(okResponse(config, clone(state.proposals[reportId])))
      }

      if (method === 'post') {
        const sectionIndex = Number(body.section_index || 1)
        const sec = report.outline?.sections?.[sectionIndex - 1]
        if (!sec) return errorResponse(config, 400, 'invalid_section_index')

        // If user requested a full draft on section 1 of the evidence report and we already have the rich curated proposal, reuse or clone it cleanly.
        if (!body.focused_correction && reportId === DEMO_IDS.evidenceReportId && sectionIndex === 1) {
          const existingReady = state.proposals[reportId].find(p => p.proposal_id === DEMO_IDS.proposalId && p.state === 'ready')
          if (existingReady) return Promise.resolve(okResponse(config, clone(existingReady)))
        }

        const newId = `prop_demo_${sectionIndex}_${Date.now().toString(36)}`
        const focused = body.focused_correction
        const originalText = sec.content || ''
        let afterSection = originalText
        let replacementCount = undefined
        let focusedAudit = undefined

        if (focused?.old_text && focused?.new_text) {
          const parts = originalText.split(focused.old_text)
          replacementCount = Math.max(0, parts.length - 1)
          afterSection = replacementCount > 0 ? parts.join(focused.new_text) : originalText
          focusedAudit = {
            outcome: replacementCount > 0 ? 'supported' : 'insufficient',
            detail:
              replacementCount > 0
                ? `Applied ${replacementCount} occurrence(s) against the supplied source quotation in static demo mode.`
                : 'Quoted wording did not appear verbatim in this section.',
          }
        } else {
          afterSection = `${originalText}\n\n*Demo evidence check note: claims in Section ${sectionIndex} are linked to the stored Project Atlas source excerpts below.*`
        }

        const proposal = {
          proposal_id: newId,
          report_id: reportId,
          section_index: sectionIndex,
          created_at: new Date().toISOString(),
          state: 'ready',
          phase: 'review',
          proposal_digest: `sha256:demo-${newId}`,
          summary_selection: body.summary_selection || '',
          summary_unchanged: !body.summary_selection,
          focused_correction: focused || undefined,
          replacement_count: replacementCount,
          focused_audit: focusedAudit,
          before: {
            section: originalText,
            summary: report.outline?.summary || '',
          },
          after: {
            section: afterSection,
            summary: report.outline?.summary || '',
          },
          findings: [],
          limitations: [
            'Static demo proposal generated locally in-browser with zero live LLM calls.',
          ],
          ledger: clone(sec.claim_ledger || [
            {
              claim_id: `claim_s${sectionIndex}_demo`,
              kind: 'source_fact',
              text: `Section ${sectionIndex} statements linked to uploaded Project Atlas source excerpts.`,
              citation_ids: (sec.evidence_cards || []).map(c => c.evidence_id),
              checks: clone(sec.claim_checks || []),
            },
          ]),
          sources: clone(sec.evidence_cards || []),
          source_completeness: {
            complete: true,
            inventory_available: true,
            corpus_limited: false,
            rejected_sources: [],
            documents: [],
          },
        }
        state.proposals[reportId].unshift(proposal)
        ensureHumanReviewBundle(state, reportId, proposal)
        return Promise.resolve(okResponse(config, clone(proposal)))
      }
    }

    // Report details, progress, logs, revisions
    const reportProgressMatch = pathname.match(/^\/api\/report\/([^/]+)\/progress$/)
    if (method === 'get' && reportProgressMatch) {
      const reportId = decodeURIComponent(reportProgressMatch[1])
      const report = state.reports[reportId] || state.reports[DEMO_IDS.evidenceReportId]
      return Promise.resolve(
        okResponse(config, {
          report_id: report.report_id,
          status: report.status,
          effective_status: report.status,
          progress: 100,
          terminal: true,
          is_stale: false,
          timing: report.timing,
        })
      )
    }

    const agentLogMatch = pathname.match(/^\/api\/report\/([^/]+)\/agent-log$/)
    if (method === 'get' && agentLogMatch) {
      const reportId = decodeURIComponent(agentLogMatch[1])
      const fromLine = Math.max(0, Number(params.from_line || 0))
      const allLogs = state.agentLogs[reportId] || state.agentLogs[DEMO_IDS.evidenceReportId] || []
      return Promise.resolve(
        okResponse(config, {
          logs: clone(allLogs.slice(fromLine)),
          from_line: fromLine,
        })
      )
    }

    const consoleLogMatch = pathname.match(/^\/api\/report\/([^/]+)\/console-log$/)
    if (method === 'get' && consoleLogMatch) {
      const reportId = decodeURIComponent(consoleLogMatch[1])
      const fromLine = Math.max(0, Number(params.from_line || 0))
      const allLogs = state.consoleLogs[reportId] || state.consoleLogs[DEMO_IDS.evidenceReportId] || []
      return Promise.resolve(
        okResponse(config, {
          logs: clone(allLogs.slice(fromLine)),
          from_line: fromLine,
        })
      )
    }

    const revisionsMatch = pathname.match(/^\/api\/report\/([^/]+)\/revisions$/)
    if (method === 'get' && revisionsMatch) {
      const reportId = decodeURIComponent(revisionsMatch[1])
      const revisions = Object.values(state.reports)
        .filter(r => r.revision?.parent_report_id === reportId || r.revision?.root_report_id === reportId)
        .map(r => ({ report_id: r.report_id, created_at: r.created_at, section_index: r.revision?.section_index }))
      return Promise.resolve(okResponse(config, revisions))
    }

    if (method === 'post' && (/^\/api\/report\/[^/]+\/section\/\d+\/regenerate$/.test(pathname) || /^\/api\/report\/[^/]+\/resume$/.test(pathname))) {
      return errorResponse(config, 400, 'Live regeneration requires a local CrowdLens install. Use "Draft with sources" or inspect saved revisions in this static demo.')
    }

    const reportGetMatch = pathname.match(/^\/api\/report\/([^/]+)$/)
    if (method === 'get' && reportGetMatch) {
      const reportId = decodeURIComponent(reportGetMatch[1])
      const report = state.reports[reportId]
      if (!report) return errorResponse(config, 404, 'report_not_found')
      return Promise.resolve(okResponse(config, clone(report)))
    }

    return errorResponse(config, 404, `demo_endpoint_not_found:${method.toUpperCase()} ${pathname}`)
  }

  return {
    handleDemoRequest,
    getReportMarkdown,
    getState: () => state,
  }
}

const defaultAdapter = createDemoApiAdapter()

export const handleDemoRequest = config => defaultAdapter.handleDemoRequest(config)
export const getDemoReportMarkdown = reportId => defaultAdapter.getReportMarkdown(reportId)
