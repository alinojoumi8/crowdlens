import { generateReport } from '../api/report'
import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import Step3Simulation from './Step3Simulation.vue'
import SimulationRunView from '../views/SimulationRunView.vue'
import {
  runEnsemble,
  startSimulation,
  stopSimulation,
  getRunStatus,
  getSimulationConfig,
  getRunStatusDetail,
  getRunDiagnostics,
  getDiagnosticsExportUrl,
  getEconomySummary,
  getEconomyEvents,
  getEnsembleStatus,
  getSimulation
} from '../api/simulation'

const mockPush = vi.fn()
let mockRoute = { params: { simulationId: 'sim_test' }, query: {} }
vi.mock('vue-router', () => ({ useRoute: () => mockRoute, useRouter: () => ({ push: mockPush }) }))
vi.mock('../api/graph',()=>({getProject:vi.fn(),getGraphData:vi.fn()}))
vi.mock('../api/report', () => ({ generateReport: vi.fn() }))
vi.mock('../api/simulation', () => ({
  startSimulation: vi.fn().mockResolvedValue({ success: true, data: {} }),
  stopSimulation: vi.fn().mockResolvedValue({ success: true }),
  getRunStatus: vi.fn().mockResolvedValue({ success: false }),
  getSimulationConfig: vi.fn().mockResolvedValue({ success: true, data: { prediction_settings: { platform: 'twitter', memory_mode: 'off', seed: 42 } } }),
  getRunStatusDetail: vi.fn().mockResolvedValue({ success: false }),
  getRunDiagnostics: vi.fn().mockResolvedValue({ success: false }),
  getEconomySummary: vi.fn().mockResolvedValue({ success: false }),
  getEconomyEvents: vi.fn().mockResolvedValue({ success: false }),
  runEnsemble: vi.fn().mockResolvedValue({ success: true, data: { task_id: 'task_ensemble' } }),
  getEnsembleStatus: vi.fn(),
  getDiagnosticsExportUrl: vi.fn()
  ,getSimulation:vi.fn().mockResolvedValue({success:false}),getEnvStatus:vi.fn(),closeSimulationEnv:vi.fn()
}))

let wrapper
afterEach(() => {
  wrapper?.unmount()
  vi.useRealTimers()
  vi.clearAllMocks()
  mockRoute = { params: { simulationId: 'sim_test' }, query: {} }
})

it('retains detail accounting when a basic terminal poll omits the fields', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'running' } })
    .mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  getRunStatusDetail.mockResolvedValueOnce({ success: true, data: {
    all_actions: [], activity_summary: { model_actions: 2, unique_posts: 9, initial_posts: 4, scheduled_posts: 4, logged_entries: 14, unknown_origin_actions: 0 },
    platform_activity: { twitter: { model_actions: 2 } },
  } })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()
  expect(wrapper.get('.platform-status.twitter').text()).toContain('Generated actions2')
  expect(wrapper.get('.activity-accounting').text()).toContain('9 unique posts')
})

it('opening or refreshing a simulation does not schedule generation', async () => {
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  expect(startSimulation).not.toHaveBeenCalled()
  expect(getRunStatus).toHaveBeenCalledWith('sim_test')
})

it('a restored starting worker publishes its running state on the next poll', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'starting' } })
    .mockResolvedValueOnce({ success: true, data: { runner_status: 'running' } })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()
  expect(wrapper.emitted('update-status').flat().at(-1)).toBe('running')
})

it('shows the selected platform and duration-derived bound before Start', async () => {
  getSimulationConfig.mockResolvedValueOnce({ success: true, data: {
    prediction_settings: { platform: 'twitter', memory_mode: 'off' },
    time_config: { total_simulation_hours: 2, minutes_per_round: 60 },
  } })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test', maxRounds: 72 } })
  await flushPromises()
  expect(wrapper.find('.platform-status.reddit').exists()).toBe(false)
  expect(wrapper.get('.effective-settings').text()).toContain('effective rounds 2')
  expect(wrapper.get('.platform-status.runtime').text()).toContain('Not started')
})

it('distinguishes model actions and unique posts from input entries', async () => {
  getRunStatus.mockResolvedValueOnce({ success: true, data: {
    runner_status: 'completed', twitter_actions_count: 18,
    activity_summary: { logged_entries: 14, unique_posts: 9, model_actions: 2, initial_posts: 4, scheduled_posts: 4, unknown_origin_actions: 0 },
    platform_activity: { twitter: { model_actions: 2, unique_posts: 9 } },
  } })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  expect(wrapper.get('.platform-status.twitter').text()).toContain('Generated actions2')
  expect(wrapper.get('.activity-accounting').text()).toContain('9 unique posts')
  expect(wrapper.get('.activity-accounting').text()).toContain('4 initial')
  expect(wrapper.get('.activity-accounting').text()).toContain('4 scheduled')
})

it('the simulation page header is idle before Start', async () => {
  wrapper = mount(SimulationRunView, { global: { stubs: { GraphPanel: true, Step3Simulation: true } } })
  await flushPromises()
  expect(wrapper.get('.status-indicator').text()).toBe('Idle')
})

it('the simulation page header reflects the stopped child state',async()=>{
  wrapper=mount(SimulationRunView,{global:{stubs:{GraphPanel:true,Step3Simulation:{template:'<div />',mounted(){this.$emit('update-status','stopped')}}}}})
  await flushPromises()
  expect(wrapper.get('.status-indicator').text()).toBe('Stopped')
})

it('restoring a running simulation also restores the graph running state', async () => {
  wrapper = mount(SimulationRunView, { global: { stubs: {
    GraphPanel: true,
    Step3Simulation: { template: '<div />', mounted() { this.$emit('update-status', 'running') } },
  } } })
  await flushPromises()
  expect(wrapper.get('.status-indicator').text()).toBe('Running')
  expect(wrapper.getComponent({ name: 'GraphPanel' }).props('isSimulating')).toBe(true)
})

it('keeps a pending Start distinct from an admitted running worker', async () => {
  let resolveStart
  startSimulation.mockImplementationOnce(() => new Promise(resolve => { resolveStart = resolve }))
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  await wrapper.get('button.start').trigger('click')
  await flushPromises()
  expect(wrapper.emitted('update-status').flat().at(-1)).toBe('starting')
  resolveStart({ success: true, data: { runner_status: 'running' } })
  await flushPromises()
  expect(wrapper.emitted('update-status').flat()).toContain('running')
})

it('shows a usable Stop control and preserves the stopped state', async () => {
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'running' } })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  await wrapper.get('button.stop').trigger('click')
  await flushPromises()
  expect(stopSimulation).toHaveBeenCalledWith({ simulation_id: 'sim_test' })
  expect(wrapper.emitted('update-status').flat()).toContain('stopped')
})

it('passes the selected round cap, platform, memory mode, and economic settings when running an ensemble', async () => {
  getSimulationConfig.mockResolvedValueOnce({
    success: true,
    data: { prediction_settings: { platform: 'twitter', memory_mode: 'practical', seed: 42 } }
  })
  getRunStatus.mockResolvedValueOnce({success:true,data:{runner_status:'completed'}})
  wrapper = mount(Step3Simulation, {
    props: {
      simulationId: 'sim_test',
      maxRounds: 17,
      ensembleRuns: 3,
      runtimeMode: 'realistic',
      economySettings: { enabled: true, initial_balance_cents: 2500, currency: 'CAD', max_decisions_per_tick: 8 }
    }
  })
  await flushPromises()
  await wrapper.get('button.ensemble').trigger('click')
  await flushPromises()
  expect(runEnsemble).toHaveBeenCalledWith({
    simulation_id: 'sim_test',
    runs: 3,
    max_rounds: 17,
    platform: 'twitter',
    memory_mode: 'practical',
    economy: { enabled: true, initial_balance_cents: 2500, currency: 'CAD', max_decisions_per_tick: 8 },
    enable_graph_memory_update: true
  })
})

it('disables graph memory update in doRunEnsemble when selected memory_mode is off', async () => {
  getSimulationConfig.mockResolvedValueOnce({
    success: true,
    data: { prediction_settings: { platform: 'reddit', memory_mode: 'off', seed: 42 } }
  })
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  wrapper = mount(Step3Simulation, {
    props: { simulationId: 'sim_test', ensembleRuns: 3, runtimeMode: 'realistic' }
  })
  await flushPromises()
  await wrapper.get('button.ensemble').trigger('click')
  await flushPromises()
  expect(runEnsemble).toHaveBeenCalledWith(expect.objectContaining({
    platform: 'reddit',
    memory_mode: 'off',
    enable_graph_memory_update: false
  }))
})

it('does not offer an ensemble before the first simulation completes', async () => {
  getRunStatus.mockResolvedValueOnce({success:true,data:{runner_status:'idle'}})
  wrapper = mount(Step3Simulation, {props:{simulationId:'sim_test',ensembleRuns:5}})
  await flushPromises()
  expect(wrapper.get('button.ensemble').attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('Complete the first simulation')
  expect(runEnsemble).not.toHaveBeenCalled()
})
it('retains completed run state and explains a rejected ensemble admission', async () => {
  getRunStatus.mockResolvedValueOnce({success:true,data:{runner_status:'completed',twitter_actions_count:4}})
  runEnsemble.mockRejectedValueOnce(new Error('runtime_limit'))
  wrapper = mount(Step3Simulation, {props:{simulationId:'sim_test',ensembleRuns:5}})
  await flushPromises()
  await wrapper.get('button.ensemble').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('workflow time allowance expired')
  expect(wrapper.get('button.ensemble').attributes('disabled')).toBeUndefined()
  expect(wrapper.find('button.stop').exists()).toBe(false)
  expect(wrapper.emitted('update-status').flat().at(-1)).toBe('completed')
  expect(wrapper.get('[aria-describedby="simulation-next-help"]').attributes('disabled')).toBeUndefined()
})


it('passes the explicit evidence-only choice when generating a report', async () => {
  getRunStatus.mockResolvedValueOnce({success:true,data:{runner_status:'completed'}})
  generateReport.mockResolvedValueOnce({success:true,data:{report_id:'report_evidence'}})
  wrapper=mount(Step3Simulation,{props:{simulationId:'sim_test'}})
  await flushPromises()
  await wrapper.get('input[type="checkbox"]').setValue(true)
  const button=wrapper.findAll('button').find(b=>b.text().includes('Generate review report'))
  await button.trigger('click'); await flushPromises()
  expect(generateReport.mock.calls[0][0]).toMatchObject({simulation_id:'sim_test',evidence_only:true})
})

it('shows ended rounds with no autonomous activity without claiming a discussion', async () => {
  getRunStatus.mockResolvedValueOnce({success:true,data:{runner_status:'completed',
    activity_summary:{activity_outcome:'no_autonomous_activity',autonomous_actions:0,autonomous_written_responses:0,
      model_actions:0,unique_posts:8,initial_posts:4,scheduled_posts:4,logged_entries:12,unknown_origin_actions:0}}})
  wrapper=mount(Step3Simulation,{props:{simulationId:'sim_test'}})
  await flushPromises()
  expect(wrapper.get('.run-summary').text()).toContain('Rounds ended — no autonomous activity')
  expect(wrapper.get('.activity-accounting').text()).toContain('do not establish a discussion')
  expect(wrapper.text()).toContain('source-only report remains available')
  expect(startSimulation).not.toHaveBeenCalled()
})

it('labels deterministic smoke activation as a test schedule', async () => {
  getSimulationConfig.mockResolvedValueOnce({success:true,data:{prediction_settings:{platform:'twitter',activation_mode:'smoke_round_robin'}}})
  getRunStatus.mockResolvedValueOnce({success:true,data:{runner_status:'idle'}})
  wrapper=mount(Step3Simulation,{props:{simulationId:'sim_test'}})
  await flushPromises()
  expect(wrapper.text()).toContain('This tests execution, not realistic activity')
  expect(wrapper.get('.run-summary').text()).not.toContain('run ended')
})

it('routes to BranchCompare with fork drawer open from Fork & Inject Event button', async () => {
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  const forkBtn = wrapper.findAll('button').find(b => b.text().includes('Fork & Inject Event'))
  expect(forkBtn).toBeDefined()
  await forkBtn.trigger('click')
  expect(mockPush).toHaveBeenCalledWith({
    name: 'BranchCompare',
    query: { baseline: 'sim_test', fork: '1' }
  })
})

it('flushes final run actions when polling transitions to completed', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'running' } })
    .mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  getRunStatusDetail.mockResolvedValueOnce({ success: true, data: { all_actions: [] } })
    .mockResolvedValueOnce({
      success: true,
      data: {
        all_actions: [{
          id: 'act_final',
          platform: 'twitter',
          round_num: 2,
          agent_id: 3,
          agent_name: 'Commuter Alliance',
          action_type: 'CREATE_POST',
          origin: 'model_action',
          action_args: { content: 'Final round commuter statement.' },
          timestamp: '2026-12-06T14:06:26Z'
        }]
      }
    })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()
  expect(getRunStatusDetail).toHaveBeenCalledTimes(2)
  expect(wrapper.text()).toContain('Final round commuter statement.')
})

it('downloads diagnostics JSON via fetch Blob without calling window.open and surfaces HTTP errors', async () => {
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  getRunDiagnostics.mockResolvedValueOnce({
    success: true,
    data: { summary: { actions_count: 4, useful_actions_count: 3 }, high_impact_agents: [], off_track_agents: [] }
  })
  getDiagnosticsExportUrl.mockReturnValue('/api/simulation/sim_test/diagnostics/export')

  const openSpy = vi.spyOn(window, 'open').mockImplementation(() => null)
  const createObjectURLSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-url')
  const revokeObjectURLSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const fetchSpy = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce({ ok: true, blob: async () => new Blob(['{"ok":true}'], { type: 'application/json' }) })
    .mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({ error: 'disk_error' }) })

  try {
    wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
    await flushPromises()

    await wrapper.get('.diagnostics-export-btn').trigger('click')
    await flushPromises()
    expect(fetchSpy).toHaveBeenCalledWith('/api/simulation/sim_test/diagnostics/export', { credentials: 'same-origin' })
    expect(openSpy).not.toHaveBeenCalled()
    expect(createObjectURLSpy).toHaveBeenCalledTimes(1)
    expect(clickSpy).toHaveBeenCalledTimes(1)

    await wrapper.get('.diagnostics-export-btn').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Export failed: disk_error')
  } finally {
    openSpy.mockRestore()
    createObjectURLSpy.mockRestore()
    revokeObjectURLSpy.mockRestore()
    clickSpy.mockRestore()
    fetchSpy.mockRestore()
  }
})

it('unlocks Generate review report before running social rounds when Evidence-only report is checked', async () => {
  let resolveReport
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'idle' } })
  generateReport.mockImplementationOnce(() => new Promise(resolve => { resolveReport = resolve }))

  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()

  const reportBtn = () => wrapper.findAll('button').find(b => b.attributes('aria-describedby') === 'simulation-next-help')
  expect(reportBtn().attributes('disabled')).toBeDefined()

  await wrapper.get('input[type="checkbox"]').setValue(true)
  expect(reportBtn().attributes('disabled')).toBeUndefined()

  await reportBtn().trigger('click')
  expect(reportBtn().attributes('disabled')).toBeDefined()
  expect(generateReport).toHaveBeenCalledWith(expect.objectContaining({
    simulation_id: 'sim_test',
    evidence_only: true
  }))

  resolveReport({ success: true, data: { report_id: 'report_ev_skip' } })
  await flushPromises()
  expect(mockPush).toHaveBeenCalledWith({ name: 'Report', params: { reportId: 'report_ev_skip' } })
})

it('forwards runtime_mode in the startSimulation payload', async () => {
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test', runtimeMode: 'fast' } })
  await flushPromises()
  await wrapper.get('button.start').trigger('click')
  await flushPromises()
  expect(startSimulation).toHaveBeenCalledWith(expect.objectContaining({
    simulation_id: 'sim_test',
    platform: 'twitter',
    runtime_mode: 'fast',
    memory_mode: 'off',
    enable_graph_memory_update: false
  }))

  wrapper.unmount()
  startSimulation.mockClear()

  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test', runtimeMode: 'realistic' } })
  await flushPromises()
  await wrapper.get('button.start').trigger('click')
  await flushPromises()
  expect(startSimulation).toHaveBeenCalledWith(expect.objectContaining({
    simulation_id: 'sim_test',
    platform: 'twitter',
    runtime_mode: 'realistic'
  }))
})

it('shows Re-run simulation when completed (with force: true) and Back to Step 2 Setup button', async () => {
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  startSimulation.mockResolvedValueOnce({ success: true, data: { runner_status: 'running', force_restarted: true } })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()

  await wrapper.get('button.back-step2').trigger('click')
  expect(wrapper.emitted('go-back')).toHaveLength(1)

  await wrapper.get('button.rerun').trigger('click')
  await flushPromises()
  expect(startSimulation).toHaveBeenCalledWith(expect.objectContaining({
    simulation_id: 'sim_test',
    force: true
  }))
})

it('loads economy summary on mount when enabled via config and recovers persisted ensemble status', async () => {
  getSimulationConfig.mockResolvedValueOnce({
    success: true,
    data: {
      prediction_settings: { platform: 'twitter', memory_mode: 'practical' },
      economy: { enabled: true, initial_balance_cents: 50000, currency: 'USD', max_decisions_per_tick: 20 }
    }
  })
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  getEconomySummary.mockResolvedValueOnce({
    success: true,
    data: { status: 'completed', latest_metrics: { total_supply_cents: 50000, employed_count: 2, open_jobs: 1, trade_volume_cents: 1200, gini: '0.100' }, settings: { currency: 'USD' } }
  })
  getEconomyEvents.mockResolvedValueOnce({ success: true, data: { events: [] } })
  getEnsembleStatus.mockResolvedValueOnce({
    success: true,
    data: { status: 'completed', ensemble: { runs: 5, completed_runs: 5, mean_net: 0.25, std_net: 0.08, total_actions: 40 } }
  })

  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test', ensembleRuns: 5 } })
  await flushPromises()

  expect(getEconomySummary).toHaveBeenCalledWith('sim_test')
  expect(getEnsembleStatus).toHaveBeenCalledWith({ simulation_id: 'sim_test' })
  expect(wrapper.text()).toContain('Economic Twin')
  expect(wrapper.text()).toContain('5/5')
  expect(wrapper.text()).toContain('Re-run ensemble')
})

it('surfaces generateReport errors in startError near the action buttons', async () => {
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  generateReport.mockResolvedValueOnce({ success: false, error: 'workflow_allowance_exhausted' })
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_test' } })
  await flushPromises()

  const reportBtn = wrapper.findAll('button').find(b => b.attributes('aria-describedby') === 'simulation-next-help')
  await reportBtn.trigger('click')
  await flushPromises()

  expect(wrapper.get('[role="alert"].start-error').text()).toContain('workflow_allowance_exhausted')
})

it('hydrates runtimeMode, maxRounds, and economySettings from simulation config in SimulationRunView when omitted from query', async () => {
  getSimulation.mockResolvedValueOnce({ success: true, data: { simulation_id: 'sim_fork_1' } })
  getSimulationConfig.mockResolvedValueOnce({
    success: true,
    data: {
      runtime_mode: 'fast',
      max_rounds: 12,
      time_config: { minutes_per_round: 15 },
      economy: { enabled: true, initial_balance_cents: 75000, currency: 'EUR', max_decisions_per_tick: 15 }
    }
  })
  mockRoute = { params: { simulationId: 'sim_fork_1' }, query: {} }
  wrapper = mount(SimulationRunView, { global: { stubs: { GraphPanel: true, Step3Simulation: true } } })
  await flushPromises()

  const step3 = wrapper.getComponent({ name: 'Step3Simulation' })
  expect(step3.props('runtimeMode')).toBe('fast')
  expect(step3.props('maxRounds')).toBe(12)
  expect(step3.props('economySettings')).toEqual({
    enabled: true,
    initial_balance_cents: 75000,
    currency: 'EUR',
    max_decisions_per_tick: 15
  })
})

it('does not leak Step3 polling intervals if unmounted before onMounted resolves', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  let resolveConfig
  getSimulationConfig.mockReturnValueOnce(new Promise(resolve => { resolveConfig = resolve }))
  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_unmount' } })
  wrapper.unmount()

  resolveConfig({ success: true, data: { prediction_settings: { platform: 'twitter' } } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(10000)
  await flushPromises()

  expect(getRunStatus).not.toHaveBeenCalled()
})

it('honors explicitly disabled economySettings even when simulation_config.json previously had economy enabled', async () => {
  getSimulationConfig.mockResolvedValue({
    success: true,
    data: {
      prediction_settings: { platform: 'twitter', memory_mode: 'practical' },
      economy: { enabled: true, initial_balance_cents: 50000, currency: 'USD', max_decisions_per_tick: 20 }
    }
  })
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'idle' } })
  startSimulation.mockResolvedValueOnce({ success: true, data: { runner_status: 'running' } })

  wrapper = mount(Step3Simulation, {
    props: {
      simulationId: 'sim_econ_off',
      economySettings: { enabled: false, initial_balance_cents: 1000000, currency: 'USD', max_decisions_per_tick: 50 }
    }
  })
  await flushPromises()
  expect(getEconomySummary).not.toHaveBeenCalled()

  await wrapper.get('button.start').trigger('click')
  await flushPromises()
  expect(startSimulation).toHaveBeenCalledWith(expect.objectContaining({
    simulation_id: 'sim_econ_off',
    economy: expect.objectContaining({ enabled: false })
  }))
})

it('uses single-platform timeline layout and hides inactive platform counter for single-platform runs', async () => {
  getSimulationConfig.mockResolvedValue({
    success: true,
    data: { prediction_settings: { platform: 'twitter', memory_mode: 'practical' } }
  })
  getRunStatus.mockResolvedValueOnce({ success: true, data: { runner_status: 'completed' } })
  getRunStatusDetail.mockResolvedValueOnce({
    success: true,
    data: {
      all_actions: [{
        id: 'act_single_1',
        platform: 'twitter',
        round_num: 1,
        agent_id: 0,
        agent_name: 'Maintainer',
        action_type: 'CREATE_POST',
        origin: 'model_action',
        action_args: { content: 'Single-platform post' },
        timestamp: '2026-12-10T17:05:00Z'
      }]
    }
  })

  wrapper = mount(Step3Simulation, { props: { simulationId: 'sim_single_plat' } })
  await flushPromises()

  expect(wrapper.get('.timeline-feed').classes()).toContain('single-platform')
  expect(wrapper.find('.breakdown-item.twitter').exists()).toBe(true)
  expect(wrapper.find('.breakdown-item.reddit').exists()).toBe(false)
})

