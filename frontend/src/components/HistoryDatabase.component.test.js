import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import HistoryDatabase from './HistoryDatabase.vue'
import { forkSimulation, getSimulationHistory } from '../api/simulation'
import { importProjectBundle } from '../api/graph'
vi.mock('../api/simulation', () => ({ getSimulationHistory: vi.fn(), forkSimulation: vi.fn() }))
vi.mock('../api/graph', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, importProjectBundle: vi.fn() }
})
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }), useRoute: () => ({ path: '/' }) }))
beforeEach(() => {
  vi.resetAllMocks()
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} })
})
describe('history states', () => {
  it('makes an empty successful response explicit', async () => {
    getSimulationHistory.mockResolvedValue({ success: true, data: [] })
    const wrapper = mount(HistoryDatabase)
    await flushPromises()
    expect(wrapper.text()).toContain('No simulation records yet')
    wrapper.unmount()
  })
  it('shows a failed request and retries without relabelling it as empty', async () => {
    getSimulationHistory.mockRejectedValueOnce(new Error('synthetic unavailable'))
      .mockResolvedValueOnce({ success: true, data: [] })
    const wrapper = mount(HistoryDatabase)
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Unable to load simulation records')
    expect(wrapper.text()).not.toContain('No simulation records yet')
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(getSimulationHistory).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('No simulation records yet')
    wrapper.unmount()
  })
  it('imports a portable .crowdlens bundle and refreshes history', async () => {
    getSimulationHistory.mockResolvedValue({ success: true, data: [] })
    importProjectBundle.mockResolvedValue({
      success: true,
      data: {
        project_id: 'proj_imported_01',
        name: 'Transit Brief',
        report_ids: ['report_imported_01'],
        counts: { nodes: 4, edges: 3, simulations: 1, reports: 1 }
      }
    })
    const wrapper = mount(HistoryDatabase)
    await flushPromises()
    const input = wrapper.get('input[type="file"]')
    const fakeFile = new File(['zip-bytes'], 'transit.crowdlens.zip', { type: 'application/zip' })
    Object.defineProperty(input.element, 'files', { value: [fakeFile], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(importProjectBundle).toHaveBeenCalledWith(fakeFile)
    expect(getSimulationHistory).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Imported "Transit Brief" (4 nodes, 1 reports).')
    wrapper.unmount()
  })
  it('shows portable bundle export link inside the simulation details modal', async () => {
    getSimulationHistory.mockResolvedValue({
      success: true,
      data: [{
        simulation_id: 'sim_abc123',
        project_id: 'proj_xyz789',
        graph_id: 'graph_001',
        report_id: 'report_001',
        simulation_requirement: 'Test off-peak fare cut reactions',
        files: [{ filename: 'proposal.md' }],
        created_at: '2026-12-05T12:00:00Z',
        current_round: 2,
        total_rounds: 4
      }]
    })
    const wrapper = mount(HistoryDatabase, { attachTo: document.body })
    await flushPromises()
    await wrapper.get('.project-card').trigger('click')
    await flushPromises()
    const exportLink = document.body.querySelector('a.modal-bundle-export')
    expect(exportLink).not.toBeNull()
    expect(exportLink.getAttribute('href')).toContain('/api/graph/project/proj_xyz789/export-bundle')
    wrapper.unmount()
  })
  it('renders FORK badge and submits a counterfactual fork from the details modal', async () => {
    getSimulationHistory.mockResolvedValue({
      success: true,
      data: [{
        simulation_id: 'sim_fork_card',
        project_id: 'proj_xyz789',
        graph_id: 'graph_001',
        report_id: 'report_001',
        simulation_requirement: 'Exempt morning deliveries',
        files: [{ filename: 'proposal.md' }],
        created_at: '2026-12-05T12:00:00Z',
        current_round: 4,
        total_rounds: 4,
        branch_metadata: {
          is_counterfactual: true,
          parent_simulation_id: 'sim_base_card',
          branch_label: 'Exempt deliveries'
        }
      }]
    })
    forkSimulation.mockResolvedValue({
      success: true,
      data: {
        simulation_id: 'sim_fork_child',
        parent_simulation_id: 'sim_fork_card',
        branch_metadata: { branch_label: 'Add commuter rebate', is_counterfactual: true }
      }
    })
    const wrapper = mount(HistoryDatabase, { attachTo: document.body })
    await flushPromises()
    expect(wrapper.find('.card-fork-badge').text()).toBe('FORK')
    await wrapper.get('.project-card').trigger('click')
    await flushPromises()
    const forkBtn = document.body.querySelector('button.modal-fork-btn')
    expect(forkBtn).not.toBeNull()
    forkBtn.click()
    await flushPromises()
    const labelInput = document.body.querySelector('.modal-fork-panel input[type="text"]')
    const eventInput = document.body.querySelector('.modal-fork-panel textarea')
    labelInput.value = 'Add commuter rebate'
    labelInput.dispatchEvent(new Event('input'))
    eventInput.value = 'City adds a 30% commuter rebate.'
    eventInput.dispatchEvent(new Event('input'))
    await flushPromises()
    document.body.querySelector('button.modal-fork-submit').click()
    await flushPromises()
    expect(forkSimulation).toHaveBeenCalledWith('sim_fork_card', {
      branch_label: 'Add commuter rebate',
      injected_event: 'City adds a 30% commuter rebate.',
      trigger_round: 0
    })
    expect(document.body.textContent).toContain('sim_fork_child')
    wrapper.unmount()
  })
})
