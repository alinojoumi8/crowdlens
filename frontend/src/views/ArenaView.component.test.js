import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ArenaView from './ArenaView.vue'
import { getProject } from '../api/graph'
import {
  auditArenaClaim,
  getSimulation,
  getSimulationArena,
  getSimulationConfig,
  listSimulationArenas,
  runSimulationArena,
} from '../api/simulation'

const mockPush = vi.fn()
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { simulationId: 'sim_arena_01' }, query: {} }),
  useRouter: () => ({ push: mockPush }),
}))

vi.mock('../api/graph', () => ({
  getProject: vi.fn(),
}))

vi.mock('../api/simulation', () => ({
  listSimulationArenas: vi.fn(),
  runSimulationArena: vi.fn(),
  getSimulationArena: vi.fn(),
  auditArenaClaim: vi.fn(),
  getSimulationConfig: vi.fn(),
  getSimulation: vi.fn(),
}))

beforeEach(() => {
  vi.resetAllMocks()
  getSimulationConfig.mockResolvedValue({
    success: true,
    data: { simulation_requirement: 'Evaluate the 18% peak-hour fare hike in 2027.' },
  })
  getSimulation.mockResolvedValue({ success: true, data: { simulation_id: 'sim_arena_01' } })
  listSimulationArenas.mockResolvedValue({ success: true, data: { runs: [] } })
})

describe('ArenaView', () => {
  it('runs Red-Team War Room and renders live [UNSUPPORTED BY SOURCES] flags and citations', async () => {
    runSimulationArena.mockResolvedValue({
      success: true,
      data: {
        arena_run_id: 'arena_war_01',
        simulation_id: 'sim_arena_01',
        arena_type: 'red_team_war_room',
        created_at: '2026-12-06T04:00:00Z',
        motion: 'Evaluate the 18% peak-hour fare hike in 2027.',
        rounds: 3,
        teams: {
          blue: [{ entity_uuid: 'u1', name: 'City Budget Office', entity_type: 'Organization', stance: 'supportive' }],
          red: [{ entity_uuid: 'u2', name: 'Commuter Union', entity_type: 'Group', stance: 'opposing' }],
          arbiter: [{ entity_uuid: 'u3', name: 'Regional Auditor', entity_type: 'Organization', stance: 'neutral' }],
        },
        team_balance_warnings: [],
        summary: {
          total_turns: 2,
          supported_turns: 1,
          partial_turns: 0,
          unsupported_turns: 1,
          grounding_rate_pct: 50.0,
          blue_team_count: 1,
          red_team_count: 1,
          arbiter_count: 1,
        },
        turns: [
          {
            turn_id: 'turn_01',
            round: 1,
            phase: 'opening_brief',
            team: 'blue',
            speaker_name: 'City Budget Office',
            speaker_type: 'Organization',
            statement: 'City Budget Office supports the Transit Proposal and projects $14M annual revenue.',
            display_text: 'City Budget Office supports the Transit Proposal and projects $14M annual revenue.',
            citation_status: 'supported',
            flagged_unsupported: false,
            flag_tag: '',
            guard_reason: 'Backed by 1 source-extracted graph fact(s).',
            evidence_citations: [
              { edge_uuid: 'e1', relation: 'SUPPORTS', fact: 'Projects $14M annual revenue starting in 2027.' },
            ],
          },
          {
            turn_id: 'turn_02',
            round: 1,
            phase: 'user_challenge',
            team: 'red',
            speaker_name: 'Commuter Union',
            speaker_type: 'Group',
            statement: 'A rumor claims 78% of riders will leave the state.',
            display_text: 'A rumor claims 78% of riders will leave the state. [UNSUPPORTED BY SOURCES]',
            citation_status: 'unsupported',
            flagged_unsupported: true,
            flag_tag: '[UNSUPPORTED BY SOURCES]',
            guard_reason: 'Introduces quantitative figure(s) not present in source graph: 78%.',
            unverified_numbers: ['78%'],
            evidence_citations: [],
          },
        ],
        surviving_objections: [],
        unsupported_flags: [
          {
            turn_id: 'turn_02',
            round: 1,
            team: 'red',
            speaker: 'Commuter Union',
            reason: 'Introduces quantitative figure(s) not present in source graph: 78%.',
          },
        ],
        honest_note: 'Deterministic War Room audit.',
      },
    })

    const wrapper = mount(ArenaView, { props: { simulationId: 'sim_arena_01' } })
    await flushPromises()

    const challengeArea = wrapper.findAll('textarea')[1]
    await challengeArea.setValue('A rumor claims 78% of riders will leave the state.')
    await wrapper.get('.run-war-room-btn').trigger('click')
    await flushPromises()

    expect(runSimulationArena).toHaveBeenCalledWith('sim_arena_01', {
      arena_type: 'red_team_war_room',
      params: {
        motion: 'Evaluate the 18% peak-hour fare hike in 2027.',
        rounds: 3,
        red_team_challenges: ['A rumor claims 78% of riders will leave the state.'],
      },
    })
    expect(wrapper.text()).toContain('[UNSUPPORTED BY SOURCES]')
    expect(wrapper.text()).toContain('City Budget Office')
    expect(wrapper.text()).toContain('Projects $14M annual revenue starting in 2027.')
    wrapper.unmount()
  })

  it('audits a custom claim live in the Source-Citation Guard sandbox', async () => {
    auditArenaClaim.mockResolvedValue({
      success: true,
      data: {
        statement: 'City promised a 90% discount.',
        display_text: 'City promised a 90% discount. [UNSUPPORTED BY SOURCES]',
        citation_status: 'unsupported',
        flagged_unsupported: true,
        flag_tag: '[UNSUPPORTED BY SOURCES]',
        unverified_numbers: ['90%'],
        evidence_citations: [],
        reason: 'Introduces quantitative figure(s) not present in source graph: 90%.',
      },
    })

    const wrapper = mount(ArenaView, { props: { simulationId: 'sim_arena_01' } })
    await flushPromises()

    const sandboxArea = wrapper.findAll('textarea')[2]
    await sandboxArea.setValue('City promised a 90% discount.')
    await wrapper.get('.audit-claim-btn').trigger('click')
    await flushPromises()

    expect(auditArenaClaim).toHaveBeenCalledWith('sim_arena_01', {
      statement: 'City promised a 90% discount.',
    })
    expect(wrapper.get('.audit-result-box').text()).toContain('[UNSUPPORTED BY SOURCES]')
    expect(wrapper.get('.audit-result-box').text()).toContain('90%')
    wrapper.unmount()
  })

  it('switches to Pricing & Adoption Lab, converts dollars to cents, and renders wallet ledger results', async () => {
    runSimulationArena.mockResolvedValue({
      success: true,
      data: {
        arena_run_id: 'arena_price_01',
        simulation_id: 'sim_arena_01',
        arena_type: 'pricing_adoption_lab',
        created_at: '2026-12-06T04:05:00Z',
        summary: {
          total_stakeholders: 2,
          final_retained_count: 1,
          final_retention_rate_pct: 50.0,
          final_defection_rate_pct: 50.0,
          cumulative_revenue_cents: 60000,
          final_period_revenue_cents: 12500,
          final_actions: { keep: 1, upgrade: 0, downgrade: 0, switch: 1, churn: 0 },
          price_delta_pct: 25.0,
          currency: 'USD',
        },
        timeline: [
          { round: 1, retained_count: 2, retention_rate_pct: 100, defection_rate_pct: 0, revenue_cents: 25000, cumulative_revenue_cents: 25000, actions: { keep: 2, upgrade: 0, downgrade: 0, switch: 0, churn: 0 } },
          { round: 2, retained_count: 1, retention_rate_pct: 50, defection_rate_pct: 50, revenue_cents: 12500, cumulative_revenue_cents: 37500, actions: { keep: 1, upgrade: 0, downgrade: 0, switch: 1, churn: 0 } },
        ],
        stakeholder_outcomes: [
          {
            entity_uuid: 'u1',
            name: 'City Budget Office',
            entity_type: 'Organization',
            stance: 'supportive',
            final_action: 'keep',
            balance_before_cents: 100000,
            balance_after_cents: 75000,
            total_paid_vendor_cents: 25000,
            reason: 'Proposed price fits willingness-to-pay.',
            evidence_citations: [],
          },
          {
            entity_uuid: 'u2',
            name: 'Commuter Union',
            entity_type: 'Group',
            stance: 'opposing',
            final_action: 'switch',
            balance_before_cents: 100000,
            balance_after_cents: 77000,
            total_paid_vendor_cents: 0,
            reason: 'Switches to competitor instead of paying $125.00.',
            evidence_citations: [{ edge_uuid: 'e2', fact: 'Opposes 18% peak-hour fare hike.' }],
          },
        ],
        objections: [
          { stakeholder: 'Commuter Union', action: 'switch', reason: 'Switches to competitor instead of paying $125.00.', source_fact: 'Opposes 18% peak-hour fare hike.' },
        ],
        economy_ledger_check: {
          invariants_verified: true,
          total_transactions: 10,
          gini: 0.14,
          currency: 'USD',
        },
        honest_note: 'Deterministic Pricing & Market Adoption Lab.',
      },
    })

    const wrapper = mount(ArenaView, { props: { simulationId: 'sim_arena_01' } })
    await flushPromises()

    const tabs = wrapper.findAll('[role="tab"]')
    await tabs[1].trigger('click')
    await wrapper.get('.run-pricing-lab-btn').trigger('click')
    await flushPromises()

    expect(runSimulationArena).toHaveBeenCalledWith('sim_arena_01', {
      arena_type: 'pricing_adoption_lab',
      params: {
        base_price_cents: 10000,
        proposed_price_cents: 12500,
        switching_cost_cents: 3000,
        competitor_price_cents: 10000,
        initial_budget_cents: 100000,
        currency: 'USD',
        rounds: 6,
      },
    })
    expect(wrapper.text()).toContain('VERIFIED ✓')
    expect(wrapper.text()).toContain('50%')
    expect(wrapper.text()).toContain('$600.00')
    expect(wrapper.find('svg.retention-svg polyline').exists()).toBe(true)
    expect(wrapper.text()).toContain('Commuter Union')
    expect(wrapper.text()).toContain('SWITCH')
    wrapper.unmount()
  })

  it('switches to Negotiation & Settlement Arena, submits reservation constraints, and renders convergence chart', async () => {
    runSimulationArena.mockResolvedValue({
      success: true,
      data: {
        arena_run_id: 'arena_neg_01',
        simulation_id: 'sim_arena_01',
        arena_type: 'negotiation_arena',
        created_at: '2026-12-06T04:40:00Z',
        issue: 'Evaluate the 18% peak-hour fare hike in 2027.',
        negotiation_inputs: {
          claimant_opening_cents: 50000000,
          claimant_reservation_cents: 30000000,
          respondent_opening_cents: 15000000,
          respondent_reservation_cents: 36000000,
          rounds: 6,
          deadlock_patience: 2,
          currency: 'USD',
        },
        parties: {
          claimant: { entity_uuid: 'u1', name: 'City Budget Office', entity_type: 'Organization', stance: 'supportive' },
          respondent: { entity_uuid: 'u2', name: 'Commuter Union', entity_type: 'Group', stance: 'opposing' },
          mediator: { entity_uuid: 'u3', name: 'Regional Auditor', entity_type: 'Organization', stance: 'neutral' },
        },
        zopa: { exists: true, low_cents: 30000000, high_cents: 36000000, width_cents: 6000000 },
        outcome: 'settled',
        settlement_amount_cents: 33000000,
        final_gap_cents: 0,
        rounds_completed: 3,
        deadlock_reason: '',
        summary: {
          outcome: 'settled',
          settlement_amount_cents: 33000000,
          final_gap_cents: 0,
          rounds_completed: 3,
          zopa_exists: true,
          zopa_width_cents: 6000000,
          currency: 'USD',
        },
        timeline: [
          { round: 1, claimant_offer_cents: 50000000, respondent_offer_cents: 15000000, gap_cents: 35000000, status: 'negotiating' },
          { round: 2, claimant_offer_cents: 40000000, respondent_offer_cents: 26000000, gap_cents: 14000000, status: 'negotiating' },
          { round: 3, claimant_offer_cents: 33000000, respondent_offer_cents: 33000000, gap_cents: 0, status: 'settled' },
        ],
        turns: [
          { turn_id: 'neg_01', round: 1, side: 'claimant', speaker_name: 'City Budget Office', action: 'opening_demand', offer_cents: 50000000, rationale: 'Opens at $500,000.00.', evidence_citations: [] },
          { turn_id: 'neg_02', round: 3, side: 'mediator', speaker_name: 'Regional Auditor', action: 'accept', offer_cents: 33000000, rationale: 'Parties settle at $330,000.00.', evidence_citations: [] },
        ],
        honest_note: 'Deterministic Negotiation & Settlement Arena.',
      },
    })

    const wrapper = mount(ArenaView, { props: { simulationId: 'sim_arena_01' } })
    await flushPromises()

    const tabs = wrapper.findAll('[role="tab"]')
    expect(tabs).toHaveLength(3)
    await tabs[2].trigger('click')
    expect(wrapper.text()).toContain('ZOPA exists')

    await wrapper.get('.run-negotiation-btn').trigger('click')
    await flushPromises()

    expect(runSimulationArena).toHaveBeenCalledWith('sim_arena_01', {
      arena_type: 'negotiation_arena',
      params: {
        issue: 'Evaluate the 18% peak-hour fare hike in 2027.',
        claimant_opening_cents: 50000000,
        claimant_reservation_cents: 30000000,
        respondent_opening_cents: 15000000,
        respondent_reservation_cents: 36000000,
        rounds: 6,
        deadlock_patience: 2,
        currency: 'USD',
      },
    })
    expect(wrapper.text()).toContain('SETTLED')
    expect(wrapper.text()).toContain('$330,000.00')
    expect(wrapper.findAll('svg.negotiation-svg polyline')).toHaveLength(2)
    wrapper.unmount()
  })

  it('routes to BranchCompare with fork drawer open from Fork & Inject Event header button', async () => {
    const wrapper = mount(ArenaView, { props: { simulationId: 'sim_arena_01' } })
    await flushPromises()
    await wrapper.get('.fork-nav-btn').trigger('click')
    expect(mockPush).toHaveBeenCalledWith({
      name: 'BranchCompare',
      query: { baseline: 'sim_arena_01', fork: '1' },
    })
    wrapper.unmount()
  })

  it('hydrates warMotion and negIssue from project requirement and guards unprepared actions on Step 1 Fast-Track', async () => {
    getSimulationConfig.mockRejectedValueOnce(new Error('404 Not Found'))
    getSimulation.mockResolvedValueOnce({
      success: true,
      data: { simulation_id: 'sim_fast_track', project_id: 'proj_fast_1', status: 'created' },
    })
    getProject.mockResolvedValueOnce({
      success: true,
      data: { project_id: 'proj_fast_1', simulation_requirement: 'Assess commuter reaction to congestion pricing.' },
    })

    const wrapper = mount(ArenaView, { props: { simulationId: 'sim_fast_track' } })
    await flushPromises()

    expect(getProject).toHaveBeenCalledWith('proj_fast_1')
    expect(wrapper.findAll('textarea')[0].element.value).toBe('Assess commuter reaction to congestion pricing.')
    expect(wrapper.get('.unprepared-banner').text()).toContain('Step 2 Setup')
    expect(wrapper.get('.social-feed-nav-btn').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.fork-nav-btn').attributes('disabled')).toBeDefined()

    const tabs = wrapper.findAll('[role="tab"]')
    await tabs[2].trigger('click')
    expect(wrapper.findAll('textarea')[0].element.value).toBe('Assess commuter reaction to congestion pricing.')

    await wrapper.get('.unprepared-setup-btn').trigger('click')
    expect(mockPush).toHaveBeenCalledWith({
      name: 'Simulation',
      params: { simulationId: 'sim_fast_track' },
    })
    wrapper.unmount()
  })
})
