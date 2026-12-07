import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import Step4Report from './Step4Report.vue'
import { getReport, getReportProgress, generateReport, resumeReport, getAgentLog } from '../api/report'

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }), useRouter: () => ({ push: vi.fn() }) }))
vi.mock('../api/report', () => ({
  getReport: vi.fn().mockResolvedValue({success: true, data: {status: 'interrupted'}}),
  getReportProgress: vi.fn().mockResolvedValue({success:true, data: {status:'interrupted', effective_status:'interrupted', terminal:true, reason:'request_limit'}}),
  getAgentLog: vi.fn().mockResolvedValue({success:true, data:{logs:[], from_line:0}}),
  getConsoleLog: vi.fn().mockResolvedValue({success:true, data:{logs:[], from_line:0}}),
  generateReport: vi.fn(), resumeReport: vi.fn(), regenerateReportSection: vi.fn()
}))
vi.mock('../api/graph', () => ({ benchmarkGraphEmbeddings: vi.fn(), getGraphQuality: vi.fn(), reembedGraph: vi.fn() }))
let wrapper
afterEach(() => { wrapper?.unmount(); vi.useRealTimers(); vi.clearAllMocks() })
it('ends terminal report polling and never restarts on open', async () => {
  vi.useFakeTimers()
  wrapper = mount(Step4Report, { props: { reportId:'report_interrupted', systemLogs:[] },
    global: { stubs: { EvidenceDraftReview:true, ClaimEvidence:true, SafeMarkdown:true } } })
  await flushPromises()
  const reads = getReportProgress.mock.calls.length
  await vi.advanceTimersByTimeAsync(10000)
  await flushPromises()
  expect(getReportProgress).toHaveBeenCalledTimes(reads)
  expect(generateReport).not.toHaveBeenCalled()
  expect(resumeReport).not.toHaveBeenCalled()
  expect(wrapper.emitted('update-status').flat()).not.toContain('completed')
})
it('an explicit resume restarts polling after an interrupted snapshot', async () => {
  vi.useFakeTimers()
  getReport.mockResolvedValue({success:true,data:{status:'interrupted',outline:{title:'Partial',summary:'Fictional fixture',sections:[]}}})
  wrapper = mount(Step4Report, { props: { reportId:'report_interrupted', systemLogs:[] },
    global: { stubs: { EvidenceDraftReview:true, ClaimEvidence:true, SafeMarkdown:true } } })
  await flushPromises()
  resumeReport.mockResolvedValue({success:true,data:{task_id:'replacement'}})
  getReportProgress.mockResolvedValue({success:true,data:{status:'queued',effective_status:'queued',terminal:false}})
  getReport.mockResolvedValueOnce({success:true,data:{status:'interrupted'}})
  const button=wrapper.findAll('button').find(item=>item.text()==='Resume failed section')
  await button.trigger('click');await flushPromises()
  getReport.mockResolvedValue({success:true,data:{status:'generating'}})
  getReportProgress.mockResolvedValue({success:true,data:{status:'generating',effective_status:'generating',terminal:false}})
  const reads=getReportProgress.mock.calls.length
  await vi.advanceTimersByTimeAsync(6000);await flushPromises()
  expect(getReportProgress.mock.calls.length).toBeGreaterThan(reads)
  expect(resumeReport).toHaveBeenCalledTimes(1)
})

it('current review survives historical completed progress and never regenerates the report', async () => {
  vi.useFakeTimers()
  getAgentLog.mockResolvedValue({success:true,data:{logs:[{action:'report_complete'}],from_line:0}})
  getReport.mockResolvedValue({success:true,data:{status:'completed',outline:{title:'Retained report',summary:'',sections:[]},
    current_review:{requires_review:true,saved_status:'completed',issues:[],limitations:[],coverage:{}}}})
  getReportProgress.mockResolvedValue({success:true,data:{effective_status:'completed',terminal:true}})
  wrapper=mount(Step4Report,{props:{reportId:'report_retained',systemLogs:[]},global:{stubs:{EvidenceDraftReview:true,ClaimEvidence:true,SafeMarkdown:true}}})
  await flushPromises()
  expect(wrapper.text()).toContain('Current assessment · Needs review')
  expect(wrapper.emitted('update-status').flat()).toContain('needs-review')
  expect(wrapper.emitted('update-status').flat()).not.toContain('completed')
  expect(generateReport).not.toHaveBeenCalled()
  expect(resumeReport).not.toHaveBeenCalled()
})

it('evidence-only reports hide stale numeric payloads and retain choice on regenerate', async () => {
  vi.useFakeTimers()
  getReport.mockResolvedValue({success:true,data:{status:'needs_review',simulation_id:'sim_evidence',evidence_only:true,
    outline:{title:'Evidence Review',summary:'Attributed claims.',sections:[]},
    forecast:{probabilities:[{outcome:'Success',probability:0.9}]},
    source_grounding:{simulation_activity:{summary:{model_actions:8,model_written_actions:6,model_reactions:2,
      model_noops:0,model_failed_actions:0,unique_posts:13,initial_posts:3,scheduled_posts:7,scheduled_events:7,logged_entries:25,unknown_origin_actions:0}}}}})
  getReportProgress.mockResolvedValue({success:true,data:{effective_status:'needs_review',terminal:true}})
  generateReport.mockResolvedValue({success:true,data:{report_id:'report_new'}})
  wrapper=mount(Step4Report,{props:{reportId:'report_evidence',systemLogs:[]},global:{stubs:{EvidenceDraftReview:true,ClaimEvidence:true,SafeMarkdown:true}}})
  await flushPromises()
  expect(wrapper.find('.forecast-summary-panel').exists()).toBe(false)
  expect(wrapper.get('[aria-label="Activity accounting"]').text()).toContain('6 written posts/comments')
  expect(wrapper.get('[aria-label="Activity accounting"]').text()).toContain('7 scheduled-event records')
  const regenerate=wrapper.findAll('button').find(b=>b.text()==='Regenerate')
  await regenerate.trigger('click'); await flushPromises()
  expect(generateReport.mock.calls[0][0].evidence_only).toBe(true)
})

it('explicit evidence-only generation opts out without changing an old report', async () => {
  vi.useFakeTimers()
  getReport.mockResolvedValue({success:true,data:{status:'needs_review',simulation_id:'sim_old',
    outline:{title:'Old report',summary:'',sections:[]},forecast:{probabilities:[{outcome:'Scenario A',probability:0.416}]}}})
  getReportProgress.mockResolvedValue({success:true,data:{effective_status:'needs_review',terminal:true}})
  generateReport.mockResolvedValue({success:true,data:{report_id:'report_new'}})
  wrapper=mount(Step4Report,{props:{reportId:'report_old',systemLogs:[]},global:{stubs:{EvidenceDraftReview:true,ClaimEvidence:true,SafeMarkdown:true}}})
  await flushPromises()
  expect(wrapper.find('.forecast-summary-panel').exists()).toBe(true)
  const button=wrapper.findAll('button').find(b=>b.text()==='Generate evidence-only report')
  await button.trigger('click'); await flushPromises()
  expect(generateReport.mock.calls[0][0]).toMatchObject({simulation_id:'sim_old',evidence_only:true,disable_interviews:true,force_regenerate:true})
})

it('passes raw section text to summary matching without the rendered heading', async () => {
  getReport.mockResolvedValue({ success: true, data: { status: 'needs_review', outline: {
    title: 'Synthetic report', summary: 'Original section. Protected text.',
    sections: [{ title: 'Section heading', content: 'Original section.' }]
  } } })
  getReportProgress.mockResolvedValue({ success: true, data: { effective_status: 'needs_review', terminal: true } })
  wrapper = mount(Step4Report, { props: { reportId: 'report_raw_section', systemLogs: [] },
    global: { stubs: { EvidenceDraftReview: true, ClaimEvidence: true, SafeMarkdown: true } } })
  await flushPromises()
  expect(wrapper.findComponent({ name: 'EvidenceDraftReview' }).props('sectionText')).toBe('Original section.')
})

it('shows persisted source links for a reopened revised summary', async () => {
  getReport.mockResolvedValue({ success: true, data: { status: 'needs_review',
    outline: { title: 'Saved revision', summary: 'A short attributed summary.', sections: [] },
    revision: { immutable: true, summary_sources: [{ text: 'A short attributed summary.', sources: [
      { evidence_id: 's1', document_id: 'doc', filename: 'Source.pdf', locator: { page: 4 }, window: 'Frozen source.' }
    ] }] } } })
  getReportProgress.mockResolvedValue({ success: true, data: { effective_status: 'needs_review', terminal: true } })
  wrapper = mount(Step4Report, { props: { reportId: 'report_saved', systemLogs: [] },
    global: { stubs: { EvidenceDraftReview: true, ClaimEvidence: true, SafeMarkdown: true } } })
  await flushPromises()
  expect(wrapper.get('nav[aria-label="Revised summary sources"] a').text()).toContain('Source.pdf · page 4')
  expect(wrapper.get('.summary-sources blockquote').text()).toBe('Frozen source.')
  expect(generateReport).not.toHaveBeenCalled()
})

it('shows a failed operator action on the page, not only in the hidden log', async () => {
  getReport.mockResolvedValue({success:true,data:{status:'interrupted',outline:{title:'Partial',summary:'Fictional fixture',sections:[]}}})
  getReportProgress.mockResolvedValue({success:true,data:{status:'interrupted',effective_status:'interrupted',terminal:true}})
  wrapper = mount(Step4Report, { props: { reportId:'report_interrupted', systemLogs:[] },
    global: { stubs: { EvidenceDraftReview:true, ClaimEvidence:true, SafeMarkdown:true } } })
  await flushPromises()
  expect(wrapper.find('[role="alert"].action-error').exists()).toBe(false)
  resumeReport.mockRejectedValue(new Error('Request limit reached'))
  await wrapper.findAll('button').find(item=>item.text()==='Resume failed section').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"].action-error').text()).toContain('Report resume failed: Request limit reached')
  resumeReport.mockResolvedValue({success:true,data:{task_id:'replacement'}})
  await wrapper.findAll('button').find(item=>item.text()==='Resume failed section').trigger('click')
  await flushPromises()
  expect(wrapper.find('.action-error').exists()).toBe(false)
})

it('emits processing instead of error while actively resuming a failed report', async () => {
  vi.useFakeTimers()
  getReport.mockResolvedValue({ success: true, data: { status: 'failed', outline: { title: 'Partial', summary: 'Summary', sections: [] } } })
  getReportProgress.mockResolvedValue({ success: true, data: { status: 'failed', effective_status: 'failed', terminal: true } })
  resumeReport.mockResolvedValueOnce({ success: true, data: { task_id: 'resume_task_1', status: 'generating' } })

  wrapper = mount(Step4Report, {
    props: { reportId: 'report_resuming', systemLogs: [] },
    global: { stubs: { EvidenceDraftReview: true, ClaimEvidence: true, SafeMarkdown: true } }
  })
  await flushPromises()
  expect(wrapper.emitted('update-status').flat().at(-1)).toBe('failed')

  // Simulate resume admitted while meta.json still reports stale 'failed' and progress reports 'queued'
  getReportProgress.mockResolvedValue({ success: true, data: { status: 'failed', effective_status: 'queued', terminal: false } })
  await wrapper.findAll('button').find(b => b.text() === 'Resume failed section').trigger('click')
  await flushPromises()
  const statuses = wrapper.emitted('update-status').flat()
  expect(statuses.at(-1)).toBe('processing')
  expect(statuses.slice(-2)).not.toContain('error')

  // Polling stays alive while non-terminal queued/generating
  const callsAfterResume = getReportProgress.mock.calls.length
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()
  expect(getReportProgress.mock.calls.length).toBeGreaterThan(callsAfterResume)
  expect(wrapper.emitted('update-status').flat().at(-1)).toBe('processing')
})

it('supports delegated markdown passage click to focus graph and highlights matching sections on graph focus', async () => {
  getReport.mockResolvedValue({
    success: true,
    data: {
      status: 'completed',
      outline: {
        title: 'Toll Review',
        summary: 'Summary overview.',
        sections: [{
          title: 'Stakeholder Positions',
          content: 'MTA confirmed the $12 peak toll plan.\n\n- Commuter Alliance raised equity objections.',
          evidence_cards: [{ evidence_id: 'ev_1', filename: 'brief.md' }],
          claim_checks: [],
          claim_ledger: []
        }]
      }
    }
  })
  getReportProgress.mockResolvedValue({ success: true, data: { effective_status: 'completed', terminal: true } })

  wrapper = mount(Step4Report, {
    props: {
      reportId: 'report_forensic',
      systemLogs: [],
      graphInteractive: true,
      focusedGraphEntity: { type: 'node', uuid: 'u_mta', name: 'MTA' }
    },
    global: { stubs: { EvidenceDraftReview: true, ClaimEvidence: true } }
  })
  await flushPromises()

  // Graph -> Report highlights matching section and displays section count when claim_checks is empty
  expect(wrapper.get('.forensic-graph-banner').text()).toContain('1 matching section(s)')
  expect(wrapper.get('.report-section-item').classes()).toContain('is-graph-matched')

  // Report -> Graph clicking a markdown paragraph emits focus-claim and marks active
  const paragraphs = wrapper.findAll('.generated-content p')
  await paragraphs[0].trigger('click')
  expect(wrapper.emitted('focus-claim')).toHaveLength(1)
  expect(wrapper.emitted('focus-claim')[0][0]).toEqual({
    claimId: 'section:0:b:0',
    claimText: 'MTA confirmed the $12 peak toll plan.',
    outcome: 'section_passage',
    sources: [{ evidence_id: 'ev_1', filename: 'brief.md' }]
  })
  expect(paragraphs[0].classes()).toContain('is-claim-active')

  // Clicking a link inside a rendered passage does not emit focus-claim
  const link = document.createElement('a')
  link.href = '#source'
  link.textContent = 'source'
  paragraphs[0].element.appendChild(link)
  link.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  await flushPromises()
  expect(wrapper.emitted('focus-claim')).toHaveLength(1)

  // Console auto-collapses on completion and toggles via header button; download links include download attribute
  expect(wrapper.get('.console-logs').classes()).toContain('is-collapsed')
  await wrapper.get('.log-toggle-btn').trigger('click')
  expect(wrapper.get('.console-logs').classes()).not.toContain('is-collapsed')
  expect(wrapper.get('a.report-download').attributes('download')).toBe('report_forensic.md')
  expect(wrapper.get('a.report-download-brief').attributes('download')).toBe('report_forensic-web-brief.html')
})
