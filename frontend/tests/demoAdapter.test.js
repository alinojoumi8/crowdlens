import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { DEMO_IDS, isDemoMode, useHashHistory } from '../src/demo/demoConfig.js'
import { createDemoApiAdapter } from '../src/demo/demoApiAdapter.js'

describe('demo config helpers', () => {
  it('defaults demo mode and hash history to false', () => {
    assert.equal(isDemoMode({}), false)
    assert.equal(isDemoMode({ VITE_DEMO_MODE: 'false' }), false)
    assert.equal(isDemoMode({ VITE_DEMO_MODE: 'true' }), true)
    assert.equal(useHashHistory({}), false)
    assert.equal(useHashHistory({ VITE_DEMO_HISTORY: 'hash' }), true)
  })
})

describe('static demo API adapter', () => {
  it('serves readiness, graph, simulation, and both reports offline', async () => {
    const { handleDemoRequest, getReportMarkdown } = createDemoApiAdapter()

    const status = await handleDemoRequest({ method: 'get', url: '/api/status' })
    assert.equal(status.data.success, true)
    assert.equal(status.data.data.readiness, 'ready')

    const project = await handleDemoRequest({ method: 'get', url: `/api/graph/project/${DEMO_IDS.projectId}` })
    assert.equal(project.data.data.status, 'graph_completed')

    const graph = await handleDemoRequest({ method: 'get', url: `/api/graph/data/${DEMO_IDS.graphId}` })
    assert.equal(graph.data.data.nodes.length, 10)
    assert.equal(graph.data.data.edges.length, 12)

    const runStatus = await handleDemoRequest({ method: 'get', url: `/api/simulation/${DEMO_IDS.simulationId}/run-status` })
    assert.equal(runStatus.data.data.runner_status, 'completed')
    assert.equal(runStatus.data.data.activity_summary.autonomous_written_responses, 12)

    const evidenceReport = await handleDemoRequest({ method: 'get', url: `/api/report/${DEMO_IDS.evidenceReportId}` })
    assert.equal(evidenceReport.data.data.evidence_only, true)
    assert.equal(evidenceReport.data.data.forecast.status, 'unavailable')

    const forecastReport = await handleDemoRequest({ method: 'get', url: `/api/report/${DEMO_IDS.forecastReportId}` })
    assert.equal(forecastReport.data.data.evidence_only, false)
    assert.equal(forecastReport.data.data.forecast.probabilities.length, 3)

    const md = getReportMarkdown(DEMO_IDS.evidenceReportId)
    assert.match(md, /Project Atlas/)
    assert.match(md, /zero live LLM calls/i)
  })

  it('respects evidence_only when generating reports and slices agent logs cleanly', async () => {
    const { handleDemoRequest } = createDemoApiAdapter()

    const evGen = await handleDemoRequest({
      method: 'post',
      url: '/api/report/generate',
      data: { simulation_id: DEMO_IDS.simulationId, evidence_only: true },
    })
    assert.equal(evGen.data.data.report_id, DEMO_IDS.evidenceReportId)

    const fcGen = await handleDemoRequest({
      method: 'post',
      url: '/api/report/generate',
      data: { simulation_id: DEMO_IDS.simulationId, evidence_only: false },
    })
    assert.equal(fcGen.data.data.report_id, DEMO_IDS.forecastReportId)

    const firstLogs = await handleDemoRequest({
      method: 'get',
      url: `/api/report/${DEMO_IDS.evidenceReportId}/agent-log`,
      params: { from_line: 0 },
    })
    assert.ok(firstLogs.data.data.logs.length > 0)

    const tailLogs = await handleDemoRequest({
      method: 'get',
      url: `/api/report/${DEMO_IDS.evidenceReportId}/agent-log`,
      params: { from_line: firstLogs.data.data.logs.length },
    })
    assert.equal(tailLogs.data.data.logs.length, 0)
  })

  it('supports human claim reviews, disagreement detection, export blob, and immutable revision acceptance', async () => {
    const { handleDemoRequest } = createDemoApiAdapter()
    const baseReviewUrl = `/api/report/${DEMO_IDS.evidenceReportId}/evidence-proposals/${DEMO_IDS.proposalId}/human-reviews`

    const initialReviews = await handleDemoRequest({ method: 'get', url: baseReviewUrl })
    assert.equal(initialReviews.data.data.reviews.length, 1)
    assert.equal(initialReviews.data.data.assessment.disagreements.length, 0)

    // Second reviewer disagrees on prop_c1 support -> disagreement should appear
    const form = JSON.parse(JSON.stringify(initialReviews.data.data.blank_form))
    form.reviewer_id = 'Jordan Demo'
    form.claims[0].support = 'ambiguous'
    form.claims[0].rationale = 'Testing disagreement path in static demo.'

    const saved = await handleDemoRequest({
      method: 'post',
      url: baseReviewUrl,
      data: { form, expected_version: 0 },
    })
    assert.equal(saved.data.data.reviews.length, 2)
    assert.equal(saved.data.data.assessment.disagreements.length, 1)
    assert.equal(saved.data.data.assessment.disagreements[0].claim_id, 'prop_c1')

    // Version conflict returns 409
    await assert.rejects(
      () => handleDemoRequest({ method: 'post', url: baseReviewUrl, data: { form, expected_version: 0 } }),
      err => err.response?.status === 409 && err.response?.data?.error === 'review_version_conflict'
    )

    // Export returns a JSON Blob
    const exported = await handleDemoRequest({ method: 'get', url: `${baseReviewUrl}/export`, responseType: 'blob' })
    assert.ok(exported.data instanceof Blob)
    const exportText = await exported.data.text()
    assert.match(exportText, /Jordan Demo/)

    // Accept proposal into an immutable child revision
    const propRes = await handleDemoRequest({
      method: 'get',
      url: `/api/report/${DEMO_IDS.evidenceReportId}/evidence-proposals/${DEMO_IDS.proposalId}`,
    })
    const acceptRes = await handleDemoRequest({
      method: 'post',
      url: `/api/report/${DEMO_IDS.evidenceReportId}/evidence-proposals/${DEMO_IDS.proposalId}/accept`,
      data: { proposal_digest: propRes.data.data.proposal_digest },
    })
    const childId = acceptRes.data.data.report_id
    assert.ok(childId.startsWith(`${DEMO_IDS.evidenceReportId}_rev`))

    const childReport = await handleDemoRequest({ method: 'get', url: `/api/report/${childId}` })
    assert.equal(childReport.data.data.revision.immutable, true)
    assert.equal(childReport.data.data.revision.parent_report_id, DEMO_IDS.evidenceReportId)
    assert.ok(childReport.data.data.revision.summary_sources.length > 0)
  })

  it('compares case versions, answers report chat & persona interviews, and rejects unknown routes', async () => {
    const { handleDemoRequest } = createDemoApiAdapter()

    const compare = await handleDemoRequest({
      method: 'post',
      url: `/api/graph/case/${DEMO_IDS.caseId}/compare`,
      data: { from_version_id: 'ver_demo_atlas_v1', to_version_id: 'ver_demo_atlas_v2' },
    })
    assert.ok(Object.keys(compare.data.data.changed_predictions).length >= 2)

    const chat = await handleDemoRequest({
      method: 'post',
      url: '/api/report/chat',
      data: { report_id: DEMO_IDS.evidenceReportId, message: 'What about HarborCLI?' },
    })
    assert.match(chat.data.data.response, /HarborCLI/)
    assert.match(chat.data.data.response, /zero live LLM calls/i)

    const interview = await handleDemoRequest({
      method: 'post',
      url: '/api/simulation/interview/batch',
      data: {
        simulation_id: DEMO_IDS.simulationId,
        interviews: [{ agent_id: 0, prompt: 'Would a solo tier keep you subscribed?' }],
      },
    })
    assert.match(interview.data.data.result.results.reddit_0.response, /Static demo persona reply/)

    await assert.rejects(
      () => handleDemoRequest({ method: 'get', url: '/api/does-not-exist' }),
      err => err.response?.status === 404
    )
  })

  it('serves offline Cross-Model Diff showcase candidates and BSL Venice vs MiniMax diff', async () => {
    const { handleDemoRequest } = createDemoApiAdapter()

    const cands = await handleDemoRequest({ method: 'get', url: '/api/report/compare-models/candidates' })
    assert.ok(cands.data.data.total >= 4)
    assert.equal(cands.data.data.reports[0].report_id, DEMO_IDS.bslVeniceReportId)
    assert.equal(cands.data.data.reports[1].report_id, DEMO_IDS.bslMinimaxReportId)

    const bslDiff = await handleDemoRequest({
      method: 'get',
      url: '/api/report/compare-models',
      params: { left: DEMO_IDS.bslVeniceReportId, right: DEMO_IDS.bslMinimaxReportId },
    })
    assert.equal(bslDiff.data.data.scope_match.same_simulation, true)
    assert.equal(bslDiff.data.data.scope_match.same_model, false)
    assert.equal(bslDiff.data.data.forecast_comparison.modal_agreement, false)
    assert.equal(bslDiff.data.data.stance_comparison.flipped_count, 1)

    const evDiff = await handleDemoRequest({
      method: 'get',
      url: '/api/report/compare-models',
      params: { left: DEMO_IDS.evidenceReportId, right: DEMO_IDS.forecastReportId },
    })
    assert.equal(evDiff.data.data.forecast_comparison.available, false)

    await assert.rejects(
      () => handleDemoRequest({ method: 'get', url: '/api/report/compare-models', params: { left: 'x', right: 'x' } }),
      err => err.response?.status === 400
    )
  })
})
