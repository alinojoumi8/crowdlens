import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import Step2EnvSetup from './Step2EnvSetup.vue'
import { prepareSimulation, getSimulation, getPrepareStatus, getSimulationProfilesRealtime, getSimulationConfigRealtime } from '../api/simulation'
import { generateReport } from '../api/report'
import { estimateWorkflowRuntime } from '../api/execution'
const mockPush = vi.fn()
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mockPush }) }))
vi.mock('../api/report', () => ({ generateReport: vi.fn() }))
vi.mock('../api/execution', () => ({
  estimateWorkflowRuntime: vi.fn().mockResolvedValue({ success: true, data: null })
}))
vi.mock('../api/simulation', () => ({
  prepareSimulation: vi.fn(), getSimulation: vi.fn(), getPrepareStatus: vi.fn(),
  getSimulationProfilesRealtime: vi.fn(), getSimulationConfig: vi.fn(),
  getSimulationConfigRealtime: vi.fn()
}))
vi.mock('../api/market', () => ({ resolveMarketTarget: vi.fn(), getMarketStatus: vi.fn() }))
let wrapper
afterEach(() => { wrapper?.unmount(); vi.useRealTimers(); vi.clearAllMocks() })
it('refresh resumes preparation monitoring without admitting another generation', async () => {
  vi.useFakeTimers({toFake: ['setInterval','clearInterval']})
  getSimulation.mockResolvedValue({success:true,data:{prediction_settings:{agent_count:6},participant_selection:{selected_by_type:{Plaintiff:1,Defendant:1},warnings:[]}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'processing',task_id:'task_existing',progress:25}})
  getSimulationProfilesRealtime.mockResolvedValue({success:true,data:{profiles:[],total_expected:6}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_existing',systemLogs:[]}})
  await flushPromises()
  expect(wrapper.text()).not.toContain('Prepare environment →')
  expect(wrapper.get('section[aria-label="Participant coverage"]').text()).toContain('Plaintiff: 1')
  expect(wrapper.get('section[aria-label="Participant coverage"]').text()).toContain('Defendant: 1')
  expect(wrapper.findAll('label').find(label => label.find('.forecast-label').exists() && label.find('.forecast-label').text() === 'Agents').get('input').element.value).toBe('6')
  expect(wrapper.emitted('add-log').flat().join(' ')).toContain('Resumed monitoring')
  await vi.advanceTimersByTimeAsync(3000)
  expect(getPrepareStatus).toHaveBeenCalledWith({simulation_id:'sim_existing',task_id:'task_existing'})
  expect(getSimulationProfilesRealtime.mock.calls.length).toBeGreaterThan(1)
  expect(prepareSimulation).not.toHaveBeenCalled()
})

it('sends an exact four-person roster including the shop owner and restores it on reload', async () => {
  const ids = ['maya','leo','priya','daniel']
  getSimulation.mockResolvedValue({success:true,data:{prediction_settings:{agent_count:4,participant_ids:ids}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  prepareSimulation.mockResolvedValue({success:false,error:'fixture stops before generation'})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_roster',systemLogs:[],graphData:{nodes:[
    {uuid:'city',name:'Cedarbrook',labels:['Entity','MunicipalGovernment']},
    ...ids.map(uuid => ({uuid,name:uuid,labels:['Entity',uuid==='leo'?'RetailBusinessOwner':'Person']}))
  ]}}})
  await flushPromises()
  const select = wrapper.get('select[aria-label="Specific participants"]')
  expect([...select.element.selectedOptions].map(option=>option.value).sort()).toEqual([...ids].sort())
  const button = wrapper.findAll('button').find(b=>b.text()==='Prepare environment →')
  await button.trigger('click'); await flushPromises()
  expect(prepareSimulation).toHaveBeenCalledWith(expect.objectContaining({participant_ids:ids,
    prediction_settings:expect.objectContaining({agent_count:4,participant_ids:ids})}))
})

it('blocks preparation when an exact selection exceeds the cap or conflicts with type filters', async () => {
  getSimulation.mockResolvedValue({success:true,data:{prediction_settings:{agent_count:1,participant_ids:['one','two']}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_roster',systemLogs:[],graphData:{nodes:[
    {uuid:'one',name:'Same name',labels:['Entity','Person']},
    {uuid:'two',name:'Same name',labels:['Entity','Owner']}
  ]}}})
  await flushPromises()
  const button=wrapper.findAll('button').find(b=>b.text()==='Prepare environment →')
  expect(button.attributes('disabled')).toBeDefined()
  expect(wrapper.get('[role="alert"]').text()).toContain('exceeds')
  await wrapper.get('select[aria-label="Specific participants"]').setValue(['two'])
  await wrapper.get('select[aria-label="Agent types"]').setValue(['Person'])
  expect(button.attributes('disabled')).toBeDefined()
  expect(wrapper.get('[role="alert"]').text()).toContain('excluded')
  await button.trigger('click')
  expect(prepareSimulation).not.toHaveBeenCalled()
})

it('allows an explicit participant when the type filter matches a secondary label', async () => {
  getSimulation.mockResolvedValue({success:true,data:{prediction_settings:{agent_count:4,participant_ids:['leo'],entity_types_include:['RetailBusinessOwner']}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  prepareSimulation.mockResolvedValue({success:false,error:'fixture stops before generation'})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_roster',systemLogs:[],graphData:{nodes:[
    {uuid:'leo',name:'Leo',labels:['Entity','Person','RetailBusinessOwner']}
  ]}}})
  await flushPromises()
  const button=wrapper.findAll('button').find(b=>b.text()==='Prepare environment →')
  expect(button.attributes('disabled')).toBeUndefined()
  await button.trigger('click'); await flushPromises()
  expect(prepareSimulation).toHaveBeenCalledWith(expect.objectContaining({participant_ids:['leo'],
    prediction_settings:expect.objectContaining({entity_types_include:['RetailBusinessOwner']})}))
})

it('restores and submits the explicit smoke activation mode without starting a run', async () => {
  getSimulation.mockResolvedValue({success:true,data:{prediction_settings:{activation_mode:'smoke_round_robin'}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  prepareSimulation.mockResolvedValue({success:false,error:'fixture stops before generation'})
  wrapper=mount(Step2EnvSetup,{props:{simulationId:'sim_smoke',systemLogs:[]}})
  await flushPromises()
  expect(wrapper.get('select[aria-label="Activation mode"]').element.value).toBe('smoke_round_robin')
  expect(wrapper.text()).toContain('not a realistic activity sample')
  await wrapper.findAll('button').find(b=>b.text()==='Prepare environment →').trigger('click')
  await flushPromises()
  expect(prepareSimulation).toHaveBeenCalledWith(expect.objectContaining({prediction_settings:expect.objectContaining({activation_mode:'smoke_round_robin'})}))
})

const fieldSelect = (w, name) => w.findAll('label').find(label => label.find('.forecast-label').exists() && label.find('.forecast-label').text() === name).get('select')

it('restores a preset legal report default as General prediction for a general-mode run', async () => {
  getSimulation.mockResolvedValue({success:true,data:{forecast_mode:'general',prediction_settings:{report_mode:'litigation_case'}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_general',systemLogs:[]}})
  await flushPromises()
  expect(fieldSelect(wrapper,'Report').element.value).toBe('prediction')
})

it('restores the same preset default as Legal case for a legal-mode run', async () => {
  getSimulation.mockResolvedValue({success:true,data:{forecast_mode:'legal_case',prediction_settings:{report_mode:'litigation_case'}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_legal',systemLogs:[]}})
  await flushPromises()
  expect(fieldSelect(wrapper,'Report').element.value).toBe('legal_case')
})

it('keeps an explicit report choice on reload and follows the Mode when the user changes it', async () => {
  getSimulation.mockResolvedValue({success:true,data:{forecast_mode:'general',prediction_settings:{report_mode:'product_risk'}}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_choice',systemLogs:[]}})
  await flushPromises()
  expect(fieldSelect(wrapper,'Report').element.value).toBe('product_risk')
  await fieldSelect(wrapper,'Mode').setValue('market_economy')
  expect(fieldSelect(wrapper,'Report').element.value).toBe('market_prediction')
  await fieldSelect(wrapper,'Mode').setValue('general')
  expect(fieldSelect(wrapper,'Report').element.value).toBe('prediction')
})

it('names presets by size, not by legal use', async () => {
  getSimulation.mockResolvedValue({success:true,data:{}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_names',systemLogs:[]}})
  await flushPromises()
  const labels = fieldSelect(wrapper,'Preset').findAll('option').map(option => option.text())
  expect(labels).toEqual(['Quick', 'Standard', 'Deep'])
})

it('explains a preparation stopped by the workflow time allowance', async () => {
  vi.useFakeTimers({toFake: ['setInterval','clearInterval']})
  getSimulation.mockResolvedValue({success:true,data:{}})
  getPrepareStatus.mockResolvedValueOnce({success:true,data:{status:'processing',task_id:'task_limit',progress:25}})
    .mockResolvedValue({success:true,data:{status:'failed',error:'runtime_limit'}})
  getSimulationProfilesRealtime.mockResolvedValue({success:true,data:{profiles:[],total_expected:48}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_limit',systemLogs:[]}})
  await flushPromises()
  await vi.advanceTimersByTimeAsync(3000)
  const logs = wrapper.emitted('add-log').flat().join(' ')
  expect(logs).toContain('time allowance ran out')
  expect(logs).toContain('Renew')
  // After the allowance is renewed, the user can submit preparation again.
  prepareSimulation.mockResolvedValue({success:true,data:{task_id:'task_retry'}})
  const button = wrapper.findAll('button').find(b=>b.text()==='Prepare environment →')
  expect(button).toBeTruthy()
  await button.trigger('click'); await flushPromises()
  expect(prepareSimulation).toHaveBeenCalledTimes(1)
})

it('shows Prepare again when the prepare request itself is rejected by the allowance', async () => {
  getSimulation.mockResolvedValue({success:true,data:{}})
  getPrepareStatus.mockResolvedValue({success:true,data:{status:'not_started'}})
  prepareSimulation.mockRejectedValueOnce(new Error('runtime_limit'))
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_rejected',systemLogs:[]}})
  await flushPromises()
  const prepare = () => wrapper.findAll('button').find(b=>b.text()==='Prepare environment →')
  await prepare().trigger('click'); await flushPromises()
  expect(wrapper.emitted('add-log').flat().join(' ')).toContain('time allowance ran out')
  expect(prepare()).toBeTruthy()
})

it('ignores a late status answer about an older preparation task', async () => {
  vi.useFakeTimers({toFake: ['setInterval','clearInterval']})
  let answerOldPoll
  getSimulation.mockResolvedValue({success:true,data:{}})
  getPrepareStatus
    .mockResolvedValueOnce({success:true,data:{status:'processing',task_id:'task_old',progress:25}})
    .mockImplementationOnce(() => new Promise(resolve => { answerOldPoll = resolve }))
    .mockResolvedValueOnce({success:true,data:{status:'failed',error:'runtime_limit'}})
    .mockResolvedValue({success:true,data:{status:'processing',task_id:'task_new',progress:5}})
  getSimulationProfilesRealtime.mockResolvedValue({success:true,data:{profiles:[],total_expected:48}})
  prepareSimulation.mockResolvedValue({success:true,data:{task_id:'task_new'}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_race',systemLogs:[]}})
  await flushPromises()
  await vi.advanceTimersByTimeAsync(3000)
  const prepare = () => wrapper.findAll('button').find(b=>b.text()==='Prepare environment →')
  await prepare().trigger('click'); await flushPromises()
  expect(prepare()).toBeFalsy()
  answerOldPoll({success:true,data:{status:'failed',error:'runtime_limit'}})
  await flushPromises()
  // The new task keeps running: the old failure does not reopen Prepare.
  expect(prepare()).toBeFalsy()
})

it('keeps Prepare unlocked when a failed allowance response includes progress_detail stage info', async () => {
  vi.useFakeTimers({toFake: ['setInterval','clearInterval']})
  getSimulation.mockResolvedValue({success:true,data:{}})
  getPrepareStatus
    .mockResolvedValueOnce({success:true,data:{status:'processing',task_id:'task_stage_fail',progress:20}})
    .mockResolvedValue({
      success:true,
      data:{
        status:'failed',
        error:'runtime_limit',
        progress_detail:{current_stage_name:'generating_profiles',current_stage:'profiles',current_item:1,total_items:6}
      }
    })
  getSimulationProfilesRealtime.mockResolvedValue({success:true,data:{profiles:[],total_expected:6}})
  wrapper = mount(Step2EnvSetup,{props:{simulationId:'sim_stage_fail',systemLogs:[]}})
  await flushPromises()
  await vi.advanceTimersByTimeAsync(3000)
  await flushPromises()
  const button = wrapper.findAll('button').find(b=>b.text()==='Prepare environment →')
  expect(button).toBeTruthy()
  expect(fieldSelect(wrapper,'Mode').attributes('disabled')).toBeUndefined()
})

it('surfaces Decision Arenas (0 LLM) and Skip to Evidence Report quick actions before preparation runs', async () => {
  getSimulation.mockResolvedValue({ success: true, data: {} })
  getPrepareStatus.mockResolvedValue({ success: true, data: { status: 'not_started' } })
  generateReport.mockResolvedValueOnce({ success: true, data: { report_id: 'report_step2_fast' } })

  wrapper = mount(Step2EnvSetup, { props: { simulationId: 'sim_fast2', systemLogs: [] } })
  await flushPromises()

  const bar = wrapper.get('section[aria-label="Fast-track actions"]')
  const arenaBtn = bar.findAll('button').find(b => b.text().includes('Decision Arenas (0 LLM)'))
  const skipBtn = bar.findAll('button').find(b => b.text().includes('Skip to Evidence Report'))
  expect(arenaBtn).toBeTruthy()
  expect(skipBtn).toBeTruthy()

  await arenaBtn.trigger('click')
  expect(wrapper.emitted('open-arenas')).toHaveLength(1)
  expect(prepareSimulation).not.toHaveBeenCalled()

  await skipBtn.trigger('click')
  await flushPromises()
  expect(generateReport).toHaveBeenCalledWith({
    simulation_id: 'sim_fast2',
    evidence_only: true,
    report_depth: 'fast'
  })
  expect(mockPush).toHaveBeenCalledWith({ name: 'Report', params: { reportId: 'report_step2_fast' } })
  expect(prepareSimulation).not.toHaveBeenCalled()
})

it('surfaces an inline alert if Skip to Evidence Report fails in Step 2', async () => {
  getSimulation.mockResolvedValue({ success: true, data: {} })
  getPrepareStatus.mockResolvedValue({ success: true, data: { status: 'not_started' } })
  generateReport.mockResolvedValueOnce({ success: false, error: 'allowance_exhausted' })

  wrapper = mount(Step2EnvSetup, { props: { simulationId: 'sim_fast2_err', systemLogs: [] } })
  await flushPromises()

  const skipBtn = wrapper.get('section[aria-label="Fast-track actions"]').findAll('button').find(b => b.text().includes('Skip to Evidence Report'))
  await skipBtn.trigger('click')
  await flushPromises()

  expect(wrapper.get('section[aria-label="Fast-track actions"] [role="alert"]').text()).toContain('allowance_exhausted')
  expect(mockPush).not.toHaveBeenCalled()
})

it('sends derived max_rounds matching user-edited Duration and Min/Round so Quick preset does not silently truncate', async () => {
  getSimulation.mockResolvedValue({ success: true, data: {} })
  getPrepareStatus.mockResolvedValue({ success: true, data: { status: 'not_started' } })
  prepareSimulation.mockResolvedValue({ success: false, error: 'stop_after_capture' })

  wrapper = mount(Step2EnvSetup, { props: { simulationId: 'sim_rounds', systemLogs: [] } })
  await flushPromises()

  await fieldSelect(wrapper, 'Preset').setValue('quick_legal_read')
  const durationInput = wrapper.findAll('label').find(l => l.find('.forecast-label').exists() && l.find('.forecast-label').text() === 'Duration').get('input')
  const minPerRoundInput = wrapper.findAll('label').find(l => l.find('.forecast-label').exists() && l.find('.forecast-label').text() === 'Min/Round').get('input')
  await durationInput.setValue(48)
  await minPerRoundInput.setValue(30)

  await wrapper.findAll('button').find(b => b.text() === 'Prepare environment →').trigger('click')
  await flushPromises()

  expect(prepareSimulation).toHaveBeenCalledWith(expect.objectContaining({
    simulation_duration: 48,
    minutes_per_round: 30,
    max_rounds: 96,
    prediction_settings: expect.objectContaining({
      simulation_duration: 48,
      minutes_per_round: 30,
      max_rounds: 96
    })
  }))
})

it('stops config polling on preparation failure and never leaks intervals after unmount', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  getSimulation.mockResolvedValue({ success: true, data: {} })
  getPrepareStatus
    .mockResolvedValueOnce({ success: true, data: { status: 'processing', task_id: 'task_cfg', progress: 50, progress_detail: { current_stage_name: 'generating_config' } } })
    .mockResolvedValueOnce({ success: true, data: { status: 'processing', task_id: 'task_cfg', progress: 55, progress_detail: { current_stage_name: 'generating_config' } } })
    .mockResolvedValue({ success: true, data: { status: 'failed', error: 'runtime_limit' } })
  getSimulationProfilesRealtime.mockResolvedValue({ success: true, data: { profiles: [], total_expected: 4 } })
  getSimulationConfigRealtime.mockResolvedValue({ success: true, data: { config_generated: false, generation_stage: 'generating_config' } })

  wrapper = mount(Step2EnvSetup, { props: { simulationId: 'sim_cfg_stop', systemLogs: [] } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(2000)
  await flushPromises()
  const callsAtFail = getSimulationConfigRealtime.mock.calls.length
  await vi.advanceTimersByTimeAsync(6000)
  await flushPromises()
  expect(getSimulationConfigRealtime).toHaveBeenCalledTimes(callsAtFail)
})

it('displays a live Step 2 runtime estimate strip and updates it when simulation settings change', async () => {
  vi.useFakeTimers()
  getSimulation.mockResolvedValue({ success: true, data: {} })
  getPrepareStatus.mockResolvedValue({ success: true, data: { status: 'not_started' } })
  estimateWorkflowRuntime
    .mockResolvedValueOnce({
      success: true,
      data: {
        provider: 'openrouter',
        model: 'deepseek/deepseek-chat',
        runtime_tier: 'hosted_api',
        parameter_size: null,
        estimated_requests_min: 80,
        estimated_requests_max: 140,
        recommended_max_requests: 190,
        estimated_seconds_min: 180,
        estimated_seconds_max: 420,
        recommended_max_minutes: 10
      }
    })
    .mockResolvedValueOnce({
      success: true,
      data: {
        provider: 'openrouter',
        model: 'deepseek/deepseek-chat',
        runtime_tier: 'hosted_api',
        parameter_size: null,
        estimated_requests_min: 25,
        estimated_requests_max: 45,
        recommended_max_requests: 60,
        estimated_seconds_min: 45,
        estimated_seconds_max: 100,
        recommended_max_minutes: 5
      }
    })

  wrapper = mount(Step2EnvSetup, {
    props: {
      simulationId: 'sim_est',
      systemLogs: [],
      graphData: {
        nodes: [
          { uuid: 'e1', name: 'Alice', labels: ['Entity', 'Person'] },
          { uuid: 'e2', name: 'Bob', labels: ['Entity', 'Person'] },
          { uuid: 'e3', name: 'Carol', labels: ['Entity', 'Person'] }
        ]
      }
    }
  })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(220)
  await flushPromises()

  expect(estimateWorkflowRuntime).toHaveBeenCalledWith(expect.objectContaining({
    preset: 'standard_litigation_prediction',
    report_depth: 'standard',
    runtime_mode: 'realistic',
    platform: 'parallel',
    agent_count: 3,
    rounds: 72
  }))
  const pill = wrapper.get('.step2-estimate-pill')
  expect(pill.attributes('role')).toBe('status')
  expect(pill.text()).toContain('Estimated run')
  expect(pill.text()).toContain('~80–140 requests · ~3–7 min')
  expect(pill.text()).toContain('hosted API')

  // Switch preset to Quick and change platform to single feed
  await fieldSelect(wrapper, 'Preset').setValue('quick_legal_read')
  const platformSelect = wrapper.findAll('label').find(l => l.text().includes('Platform')).get('select')
  await platformSelect.setValue('twitter')
  await vi.advanceTimersByTimeAsync(220)
  await flushPromises()

  expect(estimateWorkflowRuntime).toHaveBeenLastCalledWith(expect.objectContaining({
    preset: 'quick_legal_read',
    report_depth: 'fast',
    platform: 'twitter',
    agent_count: 3,
    rounds: 24
  }))
  expect(wrapper.get('.step2-estimate-pill').text()).toContain('~25–45 requests · ~45–100s')
})

it('keeps Step 2 non-blocking when estimateWorkflowRuntime rejects and cancels pending timer on unmount', async () => {
  vi.useFakeTimers()
  getSimulation.mockResolvedValue({ success: true, data: {} })
  getPrepareStatus.mockResolvedValue({ success: true, data: { status: 'not_started' } })
  estimateWorkflowRuntime.mockRejectedValueOnce(new Error('offline'))

  wrapper = mount(Step2EnvSetup, { props: { simulationId: 'sim_est_err', systemLogs: [] } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(220)
  await flushPromises()

  expect(wrapper.find('.step2-estimate-pill').exists()).toBe(false)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  wrapper.unmount()

  // Mount and unmount before 200ms debounce fires — must not call estimator
  estimateWorkflowRuntime.mockClear()
  wrapper = mount(Step2EnvSetup, { props: { simulationId: 'sim_est_unmount', systemLogs: [] } })
  wrapper.unmount()
  await vi.advanceTimersByTimeAsync(500)
  await flushPromises()
  expect(estimateWorkflowRuntime).not.toHaveBeenCalled()
})

it('displays human-friendly Quick preset label instead of raw quick_legal_read in summary chips', async () => {
  getSimulation.mockResolvedValue({
    success: true,
    data: {
      status: 'ready',
      forecast_mode: 'general',
      forecast_horizon: '30 days',
      ensemble_runs: 1,
      prediction_settings: { preset: 'quick_legal_read', report_mode: 'prediction' }
    }
  })
  getPrepareStatus.mockResolvedValue({ success: true, data: { status: 'completed', already_prepared: true } })

  wrapper = mount(Step2EnvSetup, { props: { simulationId: 'sim_quick_label', systemLogs: [] } })
  await flushPromises()

  expect(wrapper.text()).toContain('Quick')
  expect(wrapper.text()).not.toContain('quick_legal_read')
})
