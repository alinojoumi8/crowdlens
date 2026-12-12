import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import Step1GraphBuild from './Step1GraphBuild.vue'
import { createSimulation } from '../api/simulation'
import { generateReport } from '../api/report'
import { isDemoMode } from '../demo/demoConfig'

const mockPush = vi.fn()
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mockPush }) }))
vi.mock('../api/simulation', () => ({ createSimulation: vi.fn() }))
vi.mock('../api/report', () => ({ generateReport: vi.fn() }))
vi.mock('../demo/demoConfig', () => ({ isDemoMode: vi.fn(() => false) }))

let wrapper
afterEach(() => {
  wrapper?.unmount()
  vi.clearAllMocks()
  isDemoMode.mockReturnValue(false)
})

const baseProps = {
  currentPhase: 2,
  projectData: { project_id: 'proj_123', graph_id: 'graph_456', ontology: { entity_types: [], edge_types: [] } },
  graphData: { node_count: 5, edge_count: 4 },
  systemLogs: []
}

it('renders the 3-lane post-build launcher and disables buttons until graph build completes', async () => {
  wrapper = mount(Step1GraphBuild, { props: { ...baseProps, currentPhase: 1 } })
  const lanes = wrapper.get('[aria-label="Post-build launch lanes"]')
  expect(lanes.text()).toContain('Decision Arenas')
  expect(lanes.text()).toContain('Instant · 0 LLM calls')
  expect(lanes.text()).toContain('Direct Evidence Report')
  expect(lanes.text()).toContain('Fast-Track · Skip Social Feed')
  expect(lanes.text()).toContain('Full Social Simulation')
  expect(lanes.text()).toContain('Optional')
  expect(lanes.findAll('button').every(btn => btn.attributes('disabled') !== undefined)).toBe(true)

  await wrapper.setProps({ currentPhase: 2 })
  expect(lanes.findAll('button').every(btn => btn.attributes('disabled') === undefined)).toBe(true)
})

it('creates a zero-LLM simulation shell and routes to Decision Arenas', async () => {
  createSimulation.mockResolvedValueOnce({ success: true, data: { simulation_id: 'sim_arena_1' } })
  wrapper = mount(Step1GraphBuild, { props: baseProps })

  const arenaBtn = wrapper.findAll('button').find(b => b.text().includes('Open Decision Arenas'))
  await arenaBtn.trigger('click')
  await flushPromises()

  expect(createSimulation).toHaveBeenCalledWith({
    project_id: 'proj_123',
    graph_id: 'graph_456',
    enable_twitter: true,
    enable_reddit: true
  })
  expect(generateReport).not.toHaveBeenCalled()
  expect(mockPush).toHaveBeenCalledWith({
    name: 'SimulationArena',
    params: { simulationId: 'sim_arena_1' }
  })
})

it('creates a zero-LLM shell, starts a fast evidence-only report, and routes straight to Report', async () => {
  createSimulation.mockResolvedValueOnce({ success: true, data: { simulation_id: 'sim_ev_1' } })
  generateReport.mockResolvedValueOnce({ success: true, data: { report_id: 'report_fast_1' } })
  wrapper = mount(Step1GraphBuild, { props: baseProps })

  const reportBtn = wrapper.findAll('button').find(b => b.text().includes('Generate Evidence Report'))
  await reportBtn.trigger('click')
  await flushPromises()

  expect(createSimulation).toHaveBeenCalledTimes(1)
  expect(generateReport).toHaveBeenCalledWith({
    simulation_id: 'sim_ev_1',
    evidence_only: true,
    report_depth: 'fast'
  })
  expect(mockPush).toHaveBeenCalledWith({
    name: 'Report',
    params: { reportId: 'report_fast_1' }
  })
})

it('creates a simulation shell and routes to Environment Setup on the optional social lane', async () => {
  createSimulation.mockResolvedValueOnce({ success: true, data: { simulation_id: 'sim_env_1' } })
  wrapper = mount(Step1GraphBuild, { props: baseProps })

  const envBtn = wrapper.findAll('button').find(b => b.text().includes('Enter Environment Setup'))
  await envBtn.trigger('click')
  await flushPromises()

  expect(createSimulation).toHaveBeenCalledTimes(1)
  expect(generateReport).not.toHaveBeenCalled()
  expect(mockPush).toHaveBeenCalledWith({
    name: 'Simulation',
    params: { simulationId: 'sim_env_1' }
  })
})

it('hides Decision Arenas in static demo mode while keeping report and setup lanes', () => {
  isDemoMode.mockReturnValue(true)
  wrapper = mount(Step1GraphBuild, { props: baseProps })
  const lanes = wrapper.get('[aria-label="Post-build launch lanes"]')
  expect(lanes.text()).not.toContain('Decision Arenas')
  expect(lanes.text()).toContain('Direct Evidence Report')
  expect(lanes.text()).toContain('Full Social Simulation')
})

it('shows an inline alert on direct evidence report failure and reuses the created shell on retry', async () => {
  createSimulation.mockResolvedValueOnce({ success: true, data: { simulation_id: 'sim_retry_1' } })
  generateReport
    .mockResolvedValueOnce({ success: false, error: 'runtime_limit' })
    .mockResolvedValueOnce({ success: true, data: { report_id: 'report_retry_ok' } })
  wrapper = mount(Step1GraphBuild, { props: baseProps })

  const reportBtn = wrapper.findAll('button').find(b => b.text().includes('Generate Evidence Report'))
  await reportBtn.trigger('click')
  await flushPromises()

  expect(wrapper.get('[role="alert"]').text()).toContain('runtime_limit')
  expect(mockPush).not.toHaveBeenCalled()

  await reportBtn.trigger('click')
  await flushPromises()

  expect(createSimulation).toHaveBeenCalledTimes(1)
  expect(generateReport).toHaveBeenCalledTimes(2)
  expect(mockPush).toHaveBeenCalledWith({
    name: 'Report',
    params: { reportId: 'report_retry_ok' }
  })
})

it('updates chunk, overlap, and batch defaults when build_preset changes', async () => {
  wrapper = mount(Step1GraphBuild, { props: { ...baseProps, currentPhase: 0 } })
  const presetSelect = wrapper.findAll('.controls-grid select')[0]

  await presetSelect.setValue('balanced')
  expect(wrapper.emitted('update-build-settings').at(-1)[0]).toMatchObject({
    build_preset: 'balanced',
    chunk_size: 2500,
    chunk_overlap: 150,
    batch_size: 6
  })

  await presetSelect.setValue('deep_evidence')
  expect(wrapper.emitted('update-build-settings').at(-1)[0]).toMatchObject({
    build_preset: 'deep_evidence',
    chunk_size: 1400,
    chunk_overlap: 200,
    batch_size: 4
  })

  await presetSelect.setValue('fast_scan')
  expect(wrapper.emitted('update-build-settings').at(-1)[0]).toMatchObject({
    build_preset: 'fast_scan',
    chunk_size: 3600,
    chunk_overlap: 100,
    batch_size: 8
  })
})
