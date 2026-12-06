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

  it('stacks history cards in a single centered column on narrow mobile viewports (390px)', async () => {
    const origWidth = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { value: 390, writable: true, configurable: true })
    getSimulationHistory.mockResolvedValue({
      success: true,
      data: [
        { simulation_id: 'sim_m1', project_id: 'p1', simulation_requirement: 'Scenario A', created_at: '2026-12-06T01:00:00Z' },
        { simulation_id: 'sim_m2', project_id: 'p2', simulation_requirement: 'Scenario B', created_at: '2026-12-06T02:00:00Z' },
        { simulation_id: 'sim_m3', project_id: 'p3', simulation_requirement: 'Scenario C', created_at: '2026-12-06T03:00:00Z' },
      ]
    })
    try {
      const wrapper = mount(HistoryDatabase)
      await flushPromises()
      wrapper.vm.isExpanded = true
      await wrapper.vm.$nextTick()
      const cards = wrapper.findAll('.project-card')
      expect(cards).toHaveLength(3)
      for (const card of cards) {
        expect(card.attributes('style')).toContain('translate(0px,')
      }
      wrapper.unmount()
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: origWidth, writable: true, configurable: true })
    }
  })

  it('stays expanded on tall single-column mobile lists when intersectionRatio drops below 0.4', async () => {
    vi.useFakeTimers()
    const origWidth = window.innerWidth
    const origObserver = global.IntersectionObserver
    let observerCallback = null
    let observerOptions = null
    global.IntersectionObserver = class {
      constructor(cb, options) {
        observerCallback = cb
        observerOptions = options
      }
      observe() {}
      disconnect() {}
    }
    Object.defineProperty(window, 'innerWidth', { value: 390, writable: true, configurable: true })
    getSimulationHistory.mockResolvedValue({
      success: true,
      data: Array.from({ length: 12 }, (_, idx) => ({
        simulation_id: `sim_tall_${idx}`,
        project_id: `p_${idx}`,
        simulation_requirement: `Scenario ${idx}`,
        created_at: '2026-12-06T01:00:00Z'
      }))
    })
    try {
      const wrapper = mount(HistoryDatabase)
      await flushPromises()
      vi.advanceTimersByTime(150)
      expect(observerCallback).toBeTruthy()
      expect(observerOptions.threshold).toContain(0)

      // 1. Collapsed container enters viewport and expands
      observerCallback([{ isIntersecting: true, intersectionRatio: 0.55, intersectionRect: { height: 260 } }])
      vi.advanceTimersByTime(100)
      expect(wrapper.vm.isExpanded).toBe(true)

      // 2. Expanded tall container (~3600px) drops intersectionRatio to 0.08 while still visible
      observerCallback([{ isIntersecting: true, intersectionRatio: 0.08, intersectionRect: { height: 520 } }])
      vi.advanceTimersByTime(1200)
      expect(wrapper.vm.isExpanded).toBe(true)

      // 3. Scrolling completely out of view collapses cleanly
      observerCallback([{ isIntersecting: false, intersectionRatio: 0, intersectionRect: { height: 0 } }])
      vi.advanceTimersByTime(300)
      expect(wrapper.vm.isExpanded).toBe(false)

      wrapper.unmount()
    } finally {
      vi.useRealTimers()
      global.IntersectionObserver = origObserver
      Object.defineProperty(window, 'innerWidth', { value: origWidth, writable: true, configurable: true })
    }
  })
})
