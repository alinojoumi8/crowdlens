import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CaseDetailView from './CaseDetailView.vue'
import CasesView from './CasesView.vue'
import {
  createCase,
  getCalibrationLedger,
  getCase,
  getCaseCalibration,
  listCases,
  recordCaseOutcome,
} from '../api/graph'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('../api/graph', () => ({
  getCase: vi.fn(),
  getCaseCalibration: vi.fn(),
  recordCaseOutcome: vi.fn(),
  listCases: vi.fn(),
  createCase: vi.fn(),
  getCalibrationLedger: vi.fn(),
}))

beforeEach(() => {
  vi.resetAllMocks()
})

describe('Phase 4 Outcome Calibration & Ledger Views', () => {
  it('records a 30d outcome in CaseDetailView and renders Brier score, persona attribution, and blind spots', async () => {
    getCase.mockResolvedValue({
      success: true,
      data: {
        case_id: 'case_cal_01',
        name: 'Transit Peak Fare Vote',
        simulation_requirement: 'Predict whether peak fare hike passes.',
        versions: [
          {
            version_id: 'casever_01',
            version_number: 1,
            project_id: 'proj_01',
            status: 'reported',
            created_at: '2026-12-01T10:00:00Z',
            documents: [{ document_id: 'd1', filename: 'proposal.md' }],
            prediction_snapshots: [
              {
                'Proposal approved': 0.75,
                'Proposal rejected': 0.25,
                confidence: 'medium',
                point_estimate: 14.0,
                _meta: {
                  probabilities: [
                    { outcome: 'Proposal approved', probability: 0.75 },
                    { outcome: 'Proposal rejected', probability: 0.25 },
                  ],
                },
              },
            ],
          },
        ],
        outcomes: [],
      },
    })
    getCaseCalibration.mockResolvedValue({
      success: true,
      data: {
        summary: {
          total_recorded_outcomes: 0,
          total_scored_outcomes: 0,
          honest_note: 'No scored outcomes yet.',
        },
        outcomes: [],
      },
    })
    recordCaseOutcome.mockResolvedValue({
      success: true,
      data: {
        outcome: {
          outcome_id: 'out_abc123',
          version_number: 1,
          horizon: '30d',
          observed_at: '2026-12-06T05:00:00Z',
          observed_summary: 'Council approved the hike 7-4.',
          scored: true,
          metrics: {
            actual_outcome: 'Proposal approved',
            top_predicted_outcome: 'Proposal approved',
            top_predicted_probability: 0.75,
            predicted_probability_for_actual: 0.75,
            hit: true,
            brier_score: 0.0625,
            brier_skill_score: 0.75,
            calibration_band: 'excellent',
          },
          postmortem: {
            headline: 'Calibrated hit (Brier 0.062, BSS +0.75).',
            aligned_personas: [{ name: 'City Budget Office', stance: 'supportive', rationale: 'Champions peak transit revenue' }],
            missed_personas: [{ name: 'Commuter Union', stance: 'opposing', rationale: 'Opposed peak fare hike' }],
            root_cause_gaps: ['Graph blind spot (coverage): Isolated entities detected'],
          },
        },
        calibration: {
          total_recorded_outcomes: 1,
          total_scored_outcomes: 1,
          mean_brier_score: 0.0625,
          mean_brier_skill_score: 0.75,
          hit_rate_pct: 100.0,
          honest_note: 'Small calibration sample (N=1).',
        },
      },
    })

    const wrapper = mount(CaseDetailView, {
      props: { caseId: 'case_cal_01' },
      global: { stubs: { WorkflowControls: true } },
    })
    await flushPromises()

    await wrapper.get('.open-outcome-btn').trigger('click')
    await flushPromises()

    const textareas = wrapper.findAll('[role="dialog"] textarea')
    await textareas[0].setValue('Council approved the hike 7-4.')
    await textareas[1].setValue('No major missing documents.')
    await wrapper.get('.submit-outcome-btn').trigger('click')
    await flushPromises()

    expect(recordCaseOutcome).toHaveBeenCalledWith('case_cal_01', expect.objectContaining({
      actual_outcome: 'Proposal approved',
      horizon: '30d',
      version_id: 'casever_01',
      observed_summary: 'Council approved the hike 7-4.',
    }))
    expect(wrapper.text()).toContain('0.063')
    expect(wrapper.text()).toContain('HIT')
    expect(wrapper.text()).toContain('City Budget Office')
    expect(wrapper.text()).toContain('Commuter Union')
    expect(wrapper.text()).toContain('Isolated entities detected')
    wrapper.unmount()
  })

  it('renders workspace Calibration Ledger and Reliability Diagram on CasesView', async () => {
    listCases.mockResolvedValue({
      success: true,
      data: [
        {
          case_id: 'case_cal_01',
          name: 'Transit Peak Fare Vote',
          simulation_requirement: 'Predict peak fare vote.',
          updated_at: '2026-12-06T05:00:00Z',
          versions: [{ status: 'reported' }],
          latest_version: { status: 'reported' },
          outcomes: [{ metrics: { brier_score: 0.0625 } }],
        },
      ],
    })
    getCalibrationLedger.mockResolvedValue({
      success: true,
      data: {
        summary: {
          total_cases: 1,
          resolved_cases_count: 1,
          total_scored_outcomes: 2,
          mean_brier_score: 0.142,
          mean_brier_skill_score: 0.43,
          hit_rate_pct: 50.0,
          calibration_buckets: [
            { label: '0–20%', count: 1, mean_predicted_pct: 15, observed_rate_pct: 0 },
            { label: '60–80%', count: 1, mean_predicted_pct: 75, observed_rate_pct: 100 },
          ],
          top_recurring_blind_spots: [{ title: 'Missing competitor pricing', miss_count: 1 }],
          honest_note: 'Small calibration sample (N=2).',
        },
      },
    })

    const wrapper = mount(CasesView)
    await flushPromises()

    expect(wrapper.text()).toContain('Calibration Ledger')
    expect(wrapper.text()).toContain('0.142')
    expect(wrapper.text()).toContain('+0.43')
    expect(wrapper.text()).toContain('50%')
    expect(wrapper.text()).toContain('Brier 0.063')
    expect(wrapper.text()).toContain('Missing competitor pricing')
    expect(wrapper.find('svg.reliability-svg polyline').exists()).toBe(true)
    wrapper.unmount()
  })

  it('ignores empty evidence-only prediction snapshots and styles graph_completed, failed, and ontology_generated statuses', async () => {
    getCase.mockResolvedValue({
      success: true,
      data: {
        case_id: 'case_empty_snaps',
        name: 'Evidence-Only Case',
        simulation_requirement: 'Review evidence without probabilities.',
        versions: [
          {
            version_id: 'ver_1',
            version_number: 1,
            project_id: 'proj_1',
            status: 'graph_completed',
            created_at: '2026-12-01T10:00:00Z',
            prediction_snapshots: [{ _meta: { probabilities: [] } }],
          },
          {
            version_id: 'ver_2',
            version_number: 2,
            project_id: 'proj_2',
            status: 'failed',
            created_at: '2026-12-02T10:00:00Z',
            prediction_snapshots: [{ confidence: null, point_estimate: null }],
          },
          {
            version_id: 'ver_3',
            version_number: 3,
            project_id: 'proj_3',
            status: 'ontology_generated',
            created_at: '2026-12-03T10:00:00Z',
            prediction_snapshots: [],
          },
        ],
        outcomes: [],
      },
    })
    getCaseCalibration.mockResolvedValue({ success: true, data: { summary: null, outcomes: [] } })

    const wrapper = mount(CaseDetailView, {
      props: { caseId: 'case_empty_snaps' },
      global: { stubs: { WorkflowControls: true } },
    })
    await flushPromises()

    expect(wrapper.find('.version-prediction').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('— confidence')
    expect(wrapper.text()).not.toContain('Compare versions')
    const statuses = wrapper.findAll('.version-status')
    expect(statuses[0].classes()).toContain('ready')
    expect(statuses[1].classes()).toContain('failed')
    expect(statuses[2].classes()).toContain('pending')
    wrapper.unmount()

    listCases.mockResolvedValue({
      success: true,
      data: [
        { case_id: 'c1', name: 'Graph Done', versions: [{}], latest_version: { status: 'graph_completed' } },
        { case_id: 'c2', name: 'Failed Run', versions: [{}], latest_version: { status: 'failed' } },
        { case_id: 'c3', name: 'Ontology', versions: [{}], latest_version: { status: 'ontology_generated' } },
      ],
    })
    getCalibrationLedger.mockResolvedValue({ success: false })
    const casesWrapper = mount(CasesView)
    await flushPromises()
    const caseStatuses = casesWrapper.findAll('.case-status')
    expect(caseStatuses[0].classes()).toContain('ready')
    expect(caseStatuses[1].classes()).toContain('failed')
    expect(caseStatuses[2].classes()).toContain('pending')
    casesWrapper.unmount()
  })
})
