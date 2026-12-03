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

export function createDemoApiAdapter(initialState = createInitialDemoState()) {
  const state = initialState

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
      return Promise.resolve(okResponse(config, { env_alive: false, status: 'completed' }))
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
    if (method === 'get' && /^\/api\/simulation\/[^/]+$/.test(pathname)) {
      return Promise.resolve(okResponse(config, clone(state.simulation)))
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
