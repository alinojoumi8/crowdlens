import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MissingEvidenceRadar from './MissingEvidenceRadar.vue'
import { getGraphEvidenceRadar } from '../api/graph'

vi.mock('../api/graph', () => ({
  getGraphEvidenceRadar: vi.fn()
}))

beforeEach(() => {
  vi.resetAllMocks()
})

describe('MissingEvidenceRadar', () => {
  it('renders blind spots, affected entity tags, and supports rescan + collapse', async () => {
    getGraphEvidenceRadar.mockResolvedValue({
      success: true,
      data: {
        graph_id: 'g_1',
        readiness_level: 'gaps_detected',
        score: 48,
        summary: {
          node_count: 5,
          edge_count: 3,
          distinct_sources: 1,
          stance_balance: { supportive: 3, opposing: 0, neutral: 0 }
        },
        blind_spots: [
          {
            id: 'missing_opposing_side',
            severity: 'high',
            title: 'No opposing or critical stakeholder evidence',
            detail: 'Extracted 3 supportive relationship(s) and 0 opposing/critical relationships.',
            recommendation: 'Add critic statements or customer objections.',
            affected_entities: ['Orphan Group A']
          }
        ],
        honest_note: 'Structural radar checks graph coverage.'
      }
    })

    const wrapper = mount(MissingEvidenceRadar, {
      props: { graphId: 'g_1', projectId: 'p_1', requirement: 'Pricing impact' }
    })
    await flushPromises()

    expect(getGraphEvidenceRadar).toHaveBeenCalledWith('g_1', { project_id: 'p_1', requirement: 'Pricing impact' })
    expect(wrapper.text()).toContain('Blind spots detected · 48/100')
    expect(wrapper.text()).toContain('No opposing or critical stakeholder evidence')
    expect(wrapper.text()).toContain('Orphan Group A')

    const rescanBtn = wrapper.findAll('button').find(b => b.text() === 'Rescan')
    await rescanBtn.trigger('click')
    await flushPromises()
    expect(getGraphEvidenceRadar).toHaveBeenCalledTimes(2)

    const hideBtn = wrapper.findAll('button').find(b => b.text() === 'Hide')
    await hideBtn.trigger('click')
    expect(wrapper.text()).not.toContain('Orphan Group A')
    wrapper.unmount()
  })

  it('renders strong coverage state when no blind spots are present', async () => {
    getGraphEvidenceRadar.mockResolvedValue({
      success: true,
      data: {
        graph_id: 'g_2',
        readiness_level: 'strong',
        score: 100,
        summary: { node_count: 6, edge_count: 8, distinct_sources: 3, stance_balance: { supportive: 2, opposing: 2, neutral: 4 } },
        blind_spots: [],
        honest_note: 'Structural radar checks graph coverage.'
      }
    })

    const wrapper = mount(MissingEvidenceRadar, { props: { graphId: 'g_2' } })
    await flushPromises()
    expect(wrapper.text()).toContain('Strong coverage · 100/100')
    expect(wrapper.text()).toContain('No structural blind spots flagged')
    wrapper.unmount()
  })
})
