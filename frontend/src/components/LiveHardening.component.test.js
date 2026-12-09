import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Home from '../views/Home.vue'
import MainView from '../views/MainView.vue'
import Step4Report from './Step4Report.vue'
import { DEMO_IDS } from '../demo/demoConfig'
import { createDemoApiAdapter } from '../demo/demoApiAdapter'
import { getPendingUpload } from '../store/pendingUpload'
import { buildGraph, getProject, getTaskStatus } from '../api/graph'
import {
  generateReport,
  getAgentLog,
  getConsoleLog,
  getReport,
  getReportProgress,
  getReportRevisions,
  resumeReport,
} from '../api/report'

const mockPush = vi.fn()
const mockReplace = vi.fn()
let mockRoute = { params: { projectId: 'new' }, query: {} }

vi.mock('vue-router', () => ({
  useRoute: () => mockRoute,
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
}))

vi.mock('../store/pendingUpload', () => ({
  getPendingUpload: vi.fn(),
  clearPendingUpload: vi.fn(),
  setPendingUpload: vi.fn(),
}))

vi.mock('../api/graph', () => ({
  generateOntology: vi.fn(),
  getProject: vi.fn(),
  buildGraph: vi.fn(),
  getTaskStatus: vi.fn(),
  getGraphData: vi.fn(),
  benchmarkGraphEmbeddings: vi.fn(),
  getGraphQuality: vi.fn().mockResolvedValue({ success: false }),
  reembedGraph: vi.fn(),
}))

vi.mock('../api/report', () => ({
  getReport: vi.fn(),
  getReportProgress: vi.fn(),
  getAgentLog: vi.fn(),
  getConsoleLog: vi.fn(),
  generateReport: vi.fn(),
  resumeReport: vi.fn(),
  regenerateReportSection: vi.fn(),
  getReportRevisions: vi.fn(),
}))

let wrapper
beforeEach(() => {
  vi.clearAllMocks()
  mockRoute = { params: { projectId: 'new' }, query: {} }
  getPendingUpload.mockReturnValue({ isPending: false, files: [], urls: [], simulationRequirement: '' })
  getAgentLog.mockResolvedValue({ success: true, data: { logs: [], from_line: 0 } })
  getConsoleLog.mockResolvedValue({ success: true, data: { logs: [], from_line: 0 } })
  getReportRevisions.mockResolvedValue({ success: true, data: [] })
})

afterEach(() => {
  wrapper?.unmount()
  vi.useRealTimers()
})

describe('Home upload validation and visible error state', () => {
  it('accepts .markdown files and visibly renders upload validation errors with role=alert', async () => {
    wrapper = mount(Home, {
      global: { stubs: { SystemReadiness: true, WorkflowControls: true, HistoryDatabase: true } },
    })

    const fileInput = wrapper.get('input[type="file"]')
    expect(fileInput.attributes('accept')).toContain('.markdown')

    const mdFile = new File(['# Notes'], 'brief.markdown', { type: 'text/markdown' })
    const badFile = new File(['bad'], 'archive.exe', { type: 'application/octet-stream' })
    wrapper.vm.addFiles([mdFile, badFile])
    await flushPromises()

    expect(wrapper.text()).toContain('brief.markdown')
    expect(wrapper.text()).not.toContain('archive.exe')
    expect(wrapper.get('[role="alert"].setup-error').text()).toContain('MARKDOWN')
  })
})

describe('MainView recovery and polling guards', () => {
  it('shows Return to Upload instead of Retry upload when /process/new reloads with empty pendingUpload', async () => {
    mockRoute = { params: { projectId: 'new' }, query: {} }
    getPendingUpload.mockReturnValue({ isPending: false, files: [], urls: [], simulationRequirement: '' })

    wrapper = mount(MainView, {
      global: { stubs: { GraphPanel: true, Step1GraphBuild: true, Step2EnvSetup: true } },
    })
    await flushPromises()

    const alert = wrapper.get('[role="alert"].workflow-error')
    expect(alert.text()).toContain('Return to Upload')
    expect(alert.text()).not.toContain('Retry upload')

    await alert.get('button').trigger('click')
    expect(mockPush).toHaveBeenCalledWith('/')
  })

  it('resets currentPhase to 0 and offers Retry graph build when buildGraph fails on ontology_generated project', async () => {
    mockRoute = { params: { projectId: 'proj_ont_1' }, query: {} }
    getProject.mockResolvedValue({
      success: true,
      data: {
        project_id: 'proj_ont_1',
        status: 'ontology_generated',
        ontology: { entity_types: [{ name: 'Stakeholder' }], edge_types: [] },
      },
    })
    buildGraph
      .mockResolvedValueOnce({ success: false, error: 'workflow_allowance_required' })
      .mockResolvedValueOnce({ success: true, data: { task_id: 'task_retry_build' } })
    getTaskStatus.mockResolvedValue({ success: true, data: { status: 'processing', progress: 15, message: 'Chunking...' } })

    wrapper = mount(MainView, {
      global: { stubs: { GraphPanel: true, Step1GraphBuild: true, Step2EnvSetup: true } },
    })
    await flushPromises()

    expect(wrapper.getComponent({ name: 'Step1GraphBuild' }).props('currentPhase')).toBe(0)
    const retryBtn = wrapper.get('[role="alert"].workflow-error button')
    expect(retryBtn.text()).toBe('Retry graph build')

    await retryBtn.trigger('click')
    await flushPromises()
    expect(buildGraph).toHaveBeenCalledTimes(2)
  })

  it('does not start polling intervals if MainView unmounts while loadProject is awaiting', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    mockRoute = { params: { projectId: 'proj_unmount' }, query: {} }
    let resolveProject
    getProject.mockReturnValueOnce(new Promise(resolve => { resolveProject = resolve }))

    wrapper = mount(MainView, {
      global: { stubs: { GraphPanel: true, Step1GraphBuild: true, Step2EnvSetup: true } },
    })
    wrapper.unmount()

    resolveProject({
      success: true,
      data: { project_id: 'proj_unmount', status: 'graph_building', graph_build_task_id: 'task_leak' },
    })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()

    expect(getTaskStatus).not.toHaveBeenCalled()
  })
})

describe('Step4Report evidence references, depth forwarding, revision switcher, and resume unmount guard', () => {
  it('renders string and object evidence_references, forwards report_depth on regenerate, and switches revisions', async () => {
    getReport.mockResolvedValue({
      success: true,
      data: {
        report_id: 'rep_root',
        simulation_id: 'sim_depth',
        status: 'completed',
        report_mode: 'prediction',
        report_depth: 'fast',
        outline: { title: 'Depth Report', summary: 'Summary', sections: [] },
        forecast: {
          forecast_mode: 'general',
          confidence: 'medium',
          probabilities: [{ outcome: 'Adopt', probability: 0.65, rationale: 'Strong support' }],
          evidence_references: [
            'Plain string citation from memo p.2',
            { fact: 'Structured graph fact', source: 'brief.md' },
          ],
        },
      },
    })
    getReportProgress.mockResolvedValue({ success: true, data: { effective_status: 'completed', terminal: true } })
    getReportRevisions.mockResolvedValue({
      success: true,
      data: [
        { report_id: 'rep_root', status: 'completed', revision: {} },
        { report_id: 'rep_rev_1', status: 'needs_review', revision: { parent_report_id: 'rep_root', root_report_id: 'rep_root', section_index: 2 } },
      ],
    })
    generateReport.mockResolvedValue({ success: true, data: { report_id: 'rep_regen' } })

    wrapper = mount(Step4Report, {
      props: { reportId: 'rep_root', systemLogs: [] },
      global: { stubs: { EvidenceDraftReview: true, ClaimEvidence: true, SafeMarkdown: true } },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('Plain string citation from memo p.2')
    expect(wrapper.text()).toContain('Structured graph fact')
    expect(wrapper.text()).toContain('brief.md')

    const select = wrapper.get('select[aria-label="Switch report revision"]')
    expect(select.findAll('option').map(o => o.element.value)).toEqual(['rep_root', 'rep_rev_1'])
    await select.setValue('rep_rev_1')
    expect(mockPush).toHaveBeenCalledWith({ name: 'Report', params: { reportId: 'rep_rev_1' } })

    const regenBtn = wrapper.findAll('button').find(b => b.text() === 'Regenerate')
    await regenBtn.trigger('click')
    await flushPromises()
    expect(generateReport).toHaveBeenCalledWith(expect.objectContaining({
      simulation_id: 'sim_depth',
      report_depth: 'fast',
      force_regenerate: true,
    }))
  })

  it('does not restart polling if Step4Report unmounts mid-resumeFailedReport', async () => {
    vi.useFakeTimers()
    getReport.mockResolvedValue({
      success: true,
      data: { report_id: 'rep_fail', status: 'failed', outline: { title: 'Partial', summary: '', sections: [] } },
    })
    getReportProgress.mockResolvedValue({ success: true, data: { effective_status: 'failed', terminal: true } })

    let resolveResume
    resumeReport.mockReturnValueOnce(new Promise(resolve => { resolveResume = resolve }))

    wrapper = mount(Step4Report, {
      props: { reportId: 'rep_fail', systemLogs: [] },
      global: { stubs: { EvidenceDraftReview: true, ClaimEvidence: true, SafeMarkdown: true } },
    })
    await flushPromises()
    const callsBeforeResume = getReportProgress.mock.calls.length

    await wrapper.findAll('button').find(b => b.text() === 'Resume failed section').trigger('click')
    wrapper.unmount()

    resolveResume({ success: true, data: { task_id: 'task_resumed' } })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10000)
    await flushPromises()

    expect(getReportProgress).toHaveBeenCalledTimes(callsBeforeResume)
  })
})

describe('Static demo API adapter extended endpoints', () => {
  it('routes /api/simulation/compare before /api/simulation/:id and serves radar, arenas, branches, and calibration cleanly', async () => {
    const { handleDemoRequest } = createDemoApiAdapter()

    const compare = await handleDemoRequest({
      method: 'get',
      url: '/api/simulation/compare',
      params: { baseline_id: DEMO_IDS.simulationId, branch_id: 'sim_demo_atlas_fork_bridge' },
    })
    expect(compare.data.success).toBe(true)
    expect(compare.data.data.schema_version).toBe('crowdlens-branch-diff-v1')
    expect(compare.data.data.stance_shifts.length).toBeGreaterThan(0)

    const branches = await handleDemoRequest({
      method: 'get',
      url: `/api/simulation/${DEMO_IDS.simulationId}/branches`,
    })
    expect(branches.data.data.project_simulations.length).toBeGreaterThanOrEqual(2)

    const radar = await handleDemoRequest({
      method: 'get',
      url: `/api/graph/${DEMO_IDS.graphId}/evidence-radar`,
    })
    expect(radar.data.data.summary.node_count).toBe(10)
    expect(radar.data.data.blind_spots.length).toBeGreaterThan(0)

    const arenasList = await handleDemoRequest({
      method: 'get',
      url: `/api/simulation/${DEMO_IDS.simulationId}/arenas`,
    })
    expect(arenasList.data.data.runs.length).toBeGreaterThan(0)

    const arenaRun = await handleDemoRequest({
      method: 'post',
      url: `/api/simulation/${DEMO_IDS.simulationId}/arenas/run`,
      data: { arena_type: 'pricing_adoption_lab', params: { base_price_cents: 2900, proposed_price_cents: 4900, rounds: 4 } },
    })
    expect(arenaRun.data.data.arena_type).toBe('pricing_adoption_lab')

    const arenaFetch = await handleDemoRequest({
      method: 'get',
      url: `/api/simulation/${DEMO_IDS.simulationId}/arenas/${arenaRun.data.data.arena_run_id}`,
    })
    expect(arenaFetch.data.data.arena_run_id).toBe(arenaRun.data.data.arena_run_id)

    const ledger = await handleDemoRequest({ method: 'get', url: '/api/graph/calibration/ledger' })
    expect(ledger.data.data.summary.total_cases).toBeGreaterThanOrEqual(1)

    const caseCal = await handleDemoRequest({ method: 'get', url: `/api/graph/case/${DEMO_IDS.caseId}/calibration` })
    expect(caseCal.data.data.case_id).toBe(DEMO_IDS.caseId)

    const outcomeRes = await handleDemoRequest({
      method: 'post',
      url: `/api/graph/case/${DEMO_IDS.caseId}/outcomes`,
      data: { actual_outcome: 'Rollout proceeds with bridge concession', horizon: '30d', observed_summary: 'Demo checkpoint' },
    })
    expect(outcomeRes.data.success).toBe(true)
    expect(outcomeRes.data.data.demo_mode).toBe(true)
    expect(outcomeRes.data.data.outcome.metrics.actual_outcome).toBe('Rollout proceeds with bridge concession')

    const envStatus = await handleDemoRequest({
      method: 'post',
      url: '/api/simulation/env-status',
      data: { simulation_id: DEMO_IDS.simulationId },
    })
    expect(envStatus.data.data.interview_available).toBe(true)
    expect(envStatus.data.data.interview_mode).toBe('stateless')
  })
})
