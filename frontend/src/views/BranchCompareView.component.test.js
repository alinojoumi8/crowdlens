import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import BranchCompareView from './BranchCompareView.vue'
import {
  compareSimulations,
  forkSimulation,
  getSimulationBranches,
  getSimulationHistory
} from '../api/simulation'

const mockPush = vi.fn()
let mockRoute = { query: { baseline: 'sim_base01', branch: 'sim_fork01' } }

vi.mock('../api/simulation', () => ({
  compareSimulations: vi.fn(),
  forkSimulation: vi.fn(),
  getSimulationBranches: vi.fn(),
  getSimulationHistory: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: mockPush }),
  useRoute: () => mockRoute
}))

const sampleDiff = {
  schema_version: 'crowdlens-branch-diff-v1',
  baseline: {
    simulation_id: 'sim_base01',
    label: 'Baseline',
    status: 'completed',
    current_round: 4,
    report_id: 'report_a'
  },
  branch: {
    simulation_id: 'sim_fork01',
    label: 'Exempt morning deliveries',
    status: 'completed',
    current_round: 4,
    report_id: 'report_b'
  },
  intervention: {
    is_direct_fork: true,
    same_graph: true,
    branch_label: 'Exempt morning deliveries',
    injected_event: 'City exempts morning commercial deliveries from the toll.',
    trigger_round: 0,
    config_changes: {}
  },
  activity_diff: {
    baseline_model_actions: 12,
    branch_model_actions: 15,
    model_action_delta: 3,
    baseline_seed_inputs: 1,
    branch_seed_inputs: 2
  },
  stance_summary: {
    total_stakeholders: 2,
    flipped_count: 1,
    net_support_delta: 2
  },
  stance_shifts: [
    {
      stakeholder: 'Downtown Merchants',
      entity_type: 'Organization',
      baseline_stance: 'opposing',
      branch_stance: 'supportive',
      baseline_score: -0.8,
      branch_score: 0.75,
      sentiment_delta: 1.55,
      flipped: true,
      baseline_evidence_source: 'model_actions',
      branch_evidence_source: 'model_actions',
      baseline_action_count: 2,
      branch_action_count: 2,
      baseline_quotes: [{ round: 1, platform: 'reddit', text: 'This toll hurts retail deliveries.' }],
      branch_quotes: [{ round: 1, platform: 'reddit', text: 'Exempting morning deliveries is fair.' }],
      source_citations: [{ relation: 'OPPOSES', fact: 'Downtown Merchants oppose delivery fees.', filename: 'brief.md' }]
    },
    {
      stakeholder: 'Maya Lin',
      entity_type: 'Person',
      baseline_stance: 'supportive',
      branch_stance: 'supportive',
      baseline_score: 0.6,
      branch_score: 0.65,
      sentiment_delta: 0.05,
      flipped: false,
      baseline_evidence_source: 'model_actions',
      branch_evidence_source: 'model_actions',
      baseline_action_count: 1,
      branch_action_count: 1,
      baseline_quotes: [],
      branch_quotes: [],
      source_citations: []
    }
  ],
  objection_diff: {
    resolved_objections: [
      { stakeholder: 'Downtown Merchants', branch_stance: 'supportive', round: 1, text: 'This toll hurts retail deliveries.' }
    ],
    new_risks: [
      { stakeholder: 'Budget Watchdog', baseline_stance: 'neutral', round: 2, text: 'Exemption creates a municipal revenue shortfall.' }
    ],
    persistent_objections: [],
    counts: { resolved: 1, new_risks: 1, persistent: 0 }
  },
  forecast_diff: {
    available: true,
    baseline_status: 'available',
    branch_status: 'available',
    rows: [{ metric: 'Policy Adopted', baseline: 0.42, branch: 0.68, delta: 0.26 }]
  }
}

beforeEach(() => {
  vi.resetAllMocks()
  mockRoute = { query: { baseline: 'sim_base01', branch: 'sim_fork01' } }
  getSimulationBranches.mockResolvedValue({
    success: true,
    data: {
      project_simulations: [
        { simulation_id: 'sim_base01', branch_label: 'Baseline', is_counterfactual: false },
        { simulation_id: 'sim_fork01', branch_label: 'Exempt morning deliveries', is_counterfactual: true }
      ]
    }
  })
  getSimulationHistory.mockResolvedValue({ success: true, data: [] })
  compareSimulations.mockResolvedValue({ success: true, data: sampleDiff })
})

describe('BranchCompareView', () => {
  it('renders intervention, forecast delta, stance shifts, filter, and objections vs new risks', async () => {
    const wrapper = mount(BranchCompareView)
    await flushPromises()

    expect(compareSimulations).toHaveBeenCalledWith('sim_base01', 'sim_fork01')
    expect(wrapper.text()).toContain('City exempts morning commercial deliveries from the toll.')
    expect(wrapper.text()).toContain('Policy Adopted')
    expect(wrapper.text()).toContain('+26%')
    expect(wrapper.text()).toContain('Downtown Merchants')
    expect(wrapper.text()).toContain('Maya Lin')
    expect(wrapper.text()).toContain('Downtown Merchants oppose delivery fees.')
    expect(wrapper.text()).toContain('Exemption creates a municipal revenue shortfall.')

    // Filter to flipped stakeholders only
    const flippedBtn = wrapper.findAll('button.filter-btn').find(b => b.text().includes('Flipped only'))
    await flippedBtn.trigger('click')
    expect(wrapper.text()).toContain('Downtown Merchants')
    expect(wrapper.text()).not.toContain('Maya Lin')
    wrapper.unmount()
  })

  it('creates a new counterfactual fork from the inline drawer', async () => {
    forkSimulation.mockResolvedValue({
      success: true,
      data: {
        simulation_id: 'sim_fork02',
        parent_simulation_id: 'sim_base01',
        copied_profiles: ['reddit_profiles.json'],
        branch_metadata: { branch_label: 'Add commuter rebate', is_counterfactual: true }
      }
    })
    const wrapper = mount(BranchCompareView)
    await flushPromises()

    await wrapper.get('button.btn-accent').trigger('click')
    await wrapper.get('.fork-card input[type="text"]').setValue('Add commuter rebate')
    await wrapper.get('.fork-card textarea').setValue('City adds a 30% rebate for low-income riders.')
    await wrapper.get('.fork-actions button.btn-primary').trigger('click')
    await flushPromises()

    expect(forkSimulation).toHaveBeenCalledWith('sim_base01', {
      branch_label: 'Add commuter rebate',
      injected_event: 'City adds a 30% rebate for low-income riders.',
      trigger_round: 0
    })
    expect(wrapper.text()).toContain('Add commuter rebate')
    expect(wrapper.text()).toContain('sim_fork02')
    wrapper.unmount()
  })

  it('auto-opens the fork drawer when ?fork=1 is passed in the route query', async () => {
    mockRoute = { query: { baseline: 'sim_base01', fork: '1' } }
    const wrapper = mount(BranchCompareView)
    await flushPromises()
    expect(wrapper.find('.fork-card').exists()).toBe(true)
    expect(wrapper.get('.fork-card').text()).toContain('sim_base01')
    wrapper.unmount()
  })
})
