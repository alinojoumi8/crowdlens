import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import WorkflowControls from './WorkflowControls.vue'
import { authorizeWorkflow, estimateWorkflowRuntime, getExecutionConfiguration, getWorkflow, reauthorizeWorkflow, resolveWorkflow, stopWorkflow } from '../api/execution'
vi.mock('../api/execution', () => ({
  getExecutionConfiguration: vi.fn().mockResolvedValue({success:true,data:{provider:'synthetic',model:'synthetic',controls_available:true,configured:true}}),
  authorizeWorkflow: vi.fn(), resolveWorkflow:vi.fn().mockResolvedValue({data:{workflow_id:null}}),
  getWorkflow:vi.fn(), stopWorkflow:vi.fn(), reauthorizeWorkflow:vi.fn(),
  estimateWorkflowRuntime: vi.fn().mockResolvedValue({success:true,data:null})
}))
let wrapper
afterEach(() => { wrapper?.unmount(); vi.clearAllMocks(); vi.useRealTimers() })
it('uses administrator pricing without offering client price controls', async () => {
  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'synthetic',model:'synthetic',controls_available:true,configured:true,quotas:{managed:true,admission_open:true}}})
  authorizeWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_managed',state:'authorized',admitted:0,max_requests:60,in_flight:0}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  expect(wrapper.text()).toContain('Shared quotas and pricing are controlled by the administrator')
  expect(wrapper.find('.spend-toggle').exists()).toBe(false)
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(authorizeWorkflow).toHaveBeenCalled()
  expect(authorizeWorkflow.mock.calls[0][0]).not.toHaveProperty('spend')
})
it('explains that a shared limit cannot be reset by renewal', async () => {
  authorizeWorkflow.mockRejectedValueOnce({response:{data:{error:'quota_daily_requests_limit'}}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Starting or renewing a workflow does not reset shared usage')
})
it('withdraws parent start permission when a shared quota closes', async () => {
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_paused',state:'authorized',admission_closed:false,
    admitted:0,max_requests:60,in_flight:0,quotas:{managed:true,admission_open:false,reason:'quota_admission_closed'}}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,pendingId:'wf_paused'}})
  await flushPromises()
  expect(wrapper.emitted('authorized').at(-1)).toEqual([null])
  expect(wrapper.text()).toContain('New work is paused by the administrator')
})
it.each(['stopped', 'runtime_limit', 'request_limit', 'spend_limit', undefined])('does not grant parent start permission for state %s without an admission flag', async state => {
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_not_startable',state,
    admitted:0,max_requests:60,in_flight:0,quotas:{managed:true,admission_open:true}}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,pendingId:'wf_not_startable'}})
  await flushPromises()
  expect(wrapper.emitted('authorized').at(-1)).toEqual([null])
})
it('grants parent start permission only for an authorized workflow with open admission', async () => {
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_startable',state:'authorized',admission_closed:false,
    admitted:0,max_requests:60,in_flight:0,quotas:{managed:true,admission_open:true}}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,pendingId:'wf_startable'}})
  await flushPromises()
  expect(wrapper.emitted('authorized').at(-1)).toEqual(['wf_startable'])
})
it('ignores authorization for an input that changed while the response was delayed', async () => {
  let resolve
  authorizeWorkflow.mockReturnValue(new Promise(done => { resolve = done }))
  wrapper = mount(WorkflowControls, { props:{authorize:true,inputDescription:'original fictional input',inputFingerprint:'abc'} })
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await wrapper.setProps({ inputDescription:'changed fictional input',inputFingerprint:'def' })
  resolve({data:{workflow_id:'wf_old',state:'authorized',admitted:0,max_requests:60,in_flight:0,elapsed_seconds:0}})
  await flushPromises()
  expect(wrapper.emitted('authorized')?.flat() || []).not.toContain('wf_old')
})

it('explains a server configuration blocker before authorization', async () => {
  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'synthetic',model:'synthetic',controls_available:true,configured:true,authorization_blocker:'secondary_provider_allowance_unsupported'}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'PDF input',inputFingerprint:'abc'}})
  await flushPromises()
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('optional Jev provider modes are enabled')
  expect(authorizeWorkflow).not.toHaveBeenCalled()
})
it('shows the actionable server reason for HTTP 400 instead of the status message', async () => {
  authorizeWorkflow.mockRejectedValueOnce({message:'Request failed with status code 400',response:{data:{error:'secondary_provider_allowance_unsupported'}}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'Website input',inputFingerprint:'abc'}})
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('optional Jev provider modes are enabled')
  expect(wrapper.text()).not.toContain('Request failed with status code 400')
})

it('renews an expired allowance only on an explicit click without starting generation', async () => {
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_old',state:'runtime_limit',admission_closed:true,admitted:39,max_requests:60,in_flight:0,provider:'minimax',model:'MiniMax-M3'}})
  reauthorizeWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_old',state:'authorized',admission_closed:false,admitted:39,max_requests:60,in_flight:0}})
  wrapper=mount(WorkflowControls,{props:{pendingId:'wf_old'}})
  await flushPromises()
  expect(reauthorizeWorkflow).not.toHaveBeenCalled()
  await wrapper.findAll('button').find(button=>button.text()==='Renew workflow allowance').trigger('click')
  await flushPromises()
  expect(reauthorizeWorkflow).toHaveBeenCalledWith('wf_old',expect.objectContaining({confirmed:true,max_requests:60,max_seconds:1800,acknowledge_unknown:false}))
  expect(wrapper.text()).not.toContain('Renew workflow allowance')
  expect(wrapper.emitted('authorized')).toBeUndefined()
})
it('requires acknowledgment before renewing outstanding provider requests',async()=>{
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_unknown',state:'runtime_limit',admission_closed:true,admitted:3,max_requests:60,in_flight:1}})
  wrapper=mount(WorkflowControls,{props:{pendingId:'wf_unknown'}})
  await flushPromises()
  expect(wrapper.findAll('button').find(button=>button.text()==='Renew workflow allowance').attributes('disabled')).toBeDefined()
  expect(reauthorizeWorkflow).not.toHaveBeenCalled()
})


it('clears a transient poll failure after recovery without hiding a failed stop', async () => {
  vi.useFakeTimers()
  const data = {workflow_id:'wf_recovery',state:'authorized',admitted:2,max_requests:60,in_flight:0,elapsed_seconds:2}
  getWorkflow.mockRejectedValueOnce(new Error('Temporary backend outage')).mockResolvedValue({data})
  wrapper = mount(WorkflowControls,{props:{pendingId:'wf_recovery'}})
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Temporary backend outage')
  await vi.advanceTimersByTimeAsync(2000); await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  stopWorkflow.mockRejectedValueOnce(new Error('Stop was not confirmed'))
  await wrapper.findAll('button').find(button=>button.text()==='Stop workflow').trigger('click'); await flushPromises()
  await vi.advanceTimersByTimeAsync(2000); await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Stop was not confirmed')
})

const allowanceProps = {authorize:true,inputDescription:'fictional packet',inputFingerprint:'abc'}
const priceFields = ['1.00', '0.10', '1.25', '10', 'Fictional rates v1']
const fillPrices = async () => {
  await wrapper.get('.spend-toggle input').setValue(true)
  for (const [index, input] of wrapper.findAll('fieldset input').entries()) await input.setValue(priceFields[index])
}
it('requires explicit prices and submits exact decimal terms without assumed model prices', async () => {
  authorizeWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_budget',state:'authorized',admitted:0,max_requests:60,in_flight:0,elapsed_seconds:0}})
  wrapper = mount(WorkflowControls,{props:allowanceProps}); await flushPromises()
  await wrapper.get('.spend-toggle input').setValue(true)
  expect(wrapper.get('button').attributes('disabled')).toBeDefined()
  expect(wrapper.findAll('fieldset input').every(input => input.element.value === '')).toBe(true)
  await fillPrices()
  await wrapper.get('button').trigger('click'); await flushPromises()
  expect(authorizeWorkflow).toHaveBeenCalledWith(expect.objectContaining({spend:{currency:'USD',budget_usd:'1.00',reserve_usd:'0.10',input_usd_per_million:'1.25',output_usd_per_million:'10',price_reference:'Fictional rates v1'}}))
  expect(wrapper.text()).toContain('cannot cap the provider invoice')
})

it('discards delayed authorization after its spending terms change', async () => {
  let resolve
  authorizeWorkflow.mockReturnValueOnce(new Promise(done => {resolve = done}))
  wrapper = mount(WorkflowControls,{props:allowanceProps}); await flushPromises(); await fillPrices()
  await wrapper.get('button').trigger('click')
  // A programmatic change also invalidates an outstanding request snapshot.
  await wrapper.findAll('fieldset input')[0].setValue('2')
  resolve({data:{workflow_id:'wf_old_price',state:'authorized'}}); await flushPromises()
  expect(wrapper.emitted('authorized')?.flat() || []).not.toContain('wf_old_price')
})

it('shows unresolved money after reload and requires a sufficient total budget for renewal', async () => {
  const spend = {budget_micro_usd:100000, reserve_micro_usd:50000, estimated_micro_usd:10000,
    reserved_micro_usd:50000, available_micro_usd:40000, input_rate_micro_usd:1250000,
    output_rate_micro_usd:10000000, unpriced_attempts:1, overrun_attempts:0, price_reference:'Fictional v1'}
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_spend',state:'spend_limit',admission_closed:true,reason:'spend_limit',admitted:2,max_requests:60,in_flight:0,elapsed_seconds:1,spend}})
  reauthorizeWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_spend',state:'authorized',admission_closed:false,admitted:2,max_requests:60,in_flight:0,spend}})
  wrapper = mount(WorkflowControls,{props:{pendingId:'wf_spend'}}); await flushPromises()
  expect(wrapper.text()).toContain('Reserved for unresolved usage: $0.05')
  expect(wrapper.text()).toContain('Actual provider billing is unknown')
  const button = wrapper.findAll('button').find(b => b.text()==='Renew workflow allowance')
  expect(button.attributes('disabled')).toBeDefined()
  const label = wrapper.findAll('label').find(l => l.text().includes('Total USD budget'))
  await label.get('input').setValue('0.20')
  await button.trigger('click'); await flushPromises()
  expect(reauthorizeWorkflow).toHaveBeenCalledWith('wf_spend',expect.objectContaining({budget_usd:'0.20'}))
})

it.each([
  { in_flight: 0, unknown_usage_attempts: 1 },
  { in_flight: 2, unknown_usage_attempts: 3 },
  { in_flight: 0, unknown_usage_attempts: 0 }
])('shows separate outstanding and unknown-usage counts: %j', async counts => {
  getWorkflow.mockResolvedValueOnce({ data: { workflow_id: 'wf_counts', state: 'stopped',
    admitted: 39, max_requests: 60, elapsed_seconds: 100, ...counts } })
  wrapper = mount(WorkflowControls, { props: { pendingId: 'wf_counts' } })
  await flushPromises()
  expect(wrapper.text()).toContain(`${counts.in_flight} in flight · ${counts.unknown_usage_attempts} with unknown token usage`)
  expect(wrapper.text()).not.toContain('in flight or delivery unknown')
  expect(wrapper.text().includes('Unknown token usage can include in-flight requests')).toBe(counts.unknown_usage_attempts > 0)
  expect(authorizeWorkflow).not.toHaveBeenCalled()
  expect(reauthorizeWorkflow).not.toHaveBeenCalled()
  expect(stopWorkflow).not.toHaveBeenCalled()
})

it('does not present an omitted unknown-usage count as zero', async () => {
  getWorkflow.mockResolvedValueOnce({ data: { workflow_id: 'wf_legacy', state: 'stopped',
    admitted: 39, max_requests: 60, elapsed_seconds: 100, in_flight: 0 } })
  wrapper = mount(WorkflowControls, { props: { pendingId: 'wf_legacy' } })
  await flushPromises()
  expect(wrapper.text()).toContain('Unknown token usage count not reported')
})
it('names the backup model before authorization', async () => {
  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'minimax',model:'main',controls_available:true,configured:true,
    fallback:{provider:'openrouter',model:'deepseek/deepseek-v4.1-flash'}}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  expect(wrapper.get('.fallback-provider').text()).toContain('openrouter · Model: deepseek/deepseek-v4.1-flash')
})
it('shows no backup line when no backup is configured', async () => {
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  expect(wrapper.find('.fallback-provider').exists()).toBe(false)
})
it('sends the backup it showed with the authorization', async () => {
  const fallback = {provider:'openrouter',model:'deepseek/deepseek-v4.1-flash'}
  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'minimax',model:'main',controls_available:true,configured:true,fallback}})
  authorizeWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_backup',state:'authorized',admitted:0,max_requests:60,in_flight:0,fallback}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(authorizeWorkflow.mock.calls[0][0].fallback).toEqual(fallback)
  expect(wrapper.get('.fallback-provider').text()).toContain('openrouter · Model: deepseek/deepseek-v4.1-flash')
})
it('hides the backup notice when a spend budget or administrator quota excludes backup use', async () => {
  const fallback = {provider:'openrouter',model:'deepseek/deepseek-v4.1-flash'}
  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'minimax',model:'main',controls_available:true,configured:true,fallback}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  expect(wrapper.find('.fallback-provider').exists()).toBe(true)
  await wrapper.get('.spend-toggle input[type="checkbox"]').setValue(true)
  expect(wrapper.find('.fallback-provider').exists()).toBe(false)
  wrapper.unmount()

  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'minimax',model:'main',controls_available:true,configured:true,fallback,quotas:{managed:true,admission_open:true}}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  expect(wrapper.find('.fallback-provider').exists()).toBe(false)
})
it('shows only the workflow-saved fallback after authorization, hiding it for older workflows without one', async () => {
  const configuredFallback = {provider:'openrouter',model:'current-backup'}
  const savedFallback = {provider:'openrouter',model:'saved-backup'}
  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'minimax',model:'main',controls_available:true,configured:true,fallback:configuredFallback}})
  authorizeWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_old',state:'authorized',admitted:0,max_requests:60,in_flight:0}})
  wrapper = mount(WorkflowControls, {props:{authorize:true,inputDescription:'fictional',inputFingerprint:'abc'}})
  await flushPromises()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.find('.fallback-provider').exists()).toBe(false)
  wrapper.unmount()

  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'minimax',model:'main',controls_available:true,configured:true,fallback:configuredFallback}})
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_saved',state:'authorized',admitted:1,max_requests:60,in_flight:0,elapsed_seconds:5,fallback:savedFallback}})
  wrapper = mount(WorkflowControls, {props:{pendingId:'wf_saved'}})
  await flushPromises()
  expect(wrapper.get('.fallback-provider').text()).toContain('saved-backup')
  expect(wrapper.get('.fallback-provider').text()).not.toContain('current-backup')
  wrapper.unmount()

  getExecutionConfiguration.mockResolvedValueOnce({data:{provider:'minimax',model:'main',controls_available:true,configured:true,fallback:configuredFallback}})
  getWorkflow.mockResolvedValueOnce({data:{workflow_id:'wf_legacy_no_backup',state:'authorized',admitted:1,max_requests:60,in_flight:0,elapsed_seconds:5}})
  wrapper = mount(WorkflowControls, {props:{pendingId:'wf_legacy_no_backup'}})
  await flushPromises()
  expect(wrapper.find('.fallback-provider').exists()).toBe(false)
})

it('uses neutral source-input copy and explains EMBEDDING_PROVIDER=none for remote embedding blockers', async () => {
  getExecutionConfiguration.mockResolvedValueOnce({
    data: {
      provider: 'minimax',
      model: 'MiniMax-M3',
      controls_available: true,
      configured: true,
      authorization_blocker: 'remote_embedding_allowance_unsupported'
    }
  })
  wrapper = mount(WorkflowControls, { props: { authorize: true, inputDescription: '', inputFingerprint: '' } })
  await flushPromises()
  expect(wrapper.text()).toContain('Add source documents or links and describe the scenario first.')
  expect(wrapper.text()).not.toContain('Select the fictional input')
  expect(wrapper.text()).toContain('EMBEDDING_PROVIDER=none')
})

it('displays active_seconds alongside wall-clock total when reported and stays backward compatible with elapsed_seconds only', async () => {
  getWorkflow.mockResolvedValueOnce({
    data: {
      workflow_id: 'wf_active_clock',
      state: 'authorized',
      admitted: 4,
      max_requests: 60,
      in_flight: 1,
      unknown_usage_attempts: 0,
      active_seconds: 42.4,
      elapsed_seconds: 310.7
    }
  })
  wrapper = mount(WorkflowControls, { props: { pendingId: 'wf_active_clock' } })
  await flushPromises()
  expect(wrapper.text()).toContain('42 seconds active (311 seconds total)')
  wrapper.unmount()

  getWorkflow.mockResolvedValueOnce({
    data: {
      workflow_id: 'wf_active_zero',
      state: 'authorized',
      admitted: 0,
      max_requests: 60,
      in_flight: 0,
      unknown_usage_attempts: 0,
      active_seconds: 0,
      elapsed_seconds: 120
    }
  })
  wrapper = mount(WorkflowControls, { props: { pendingId: 'wf_active_zero' } })
  await flushPromises()
  expect(wrapper.text()).toContain('0 seconds active (120 seconds total)')
  wrapper.unmount()

  getWorkflow.mockResolvedValueOnce({
    data: {
      workflow_id: 'wf_elapsed_only',
      state: 'authorized',
      admitted: 2,
      max_requests: 60,
      in_flight: 0,
      unknown_usage_attempts: 0,
      elapsed_seconds: 95.6
    }
  })
  wrapper = mount(WorkflowControls, { props: { pendingId: 'wf_elapsed_only' } })
  await flushPromises()
  expect(wrapper.text()).toContain('96 seconds elapsed')
  expect(wrapper.text()).not.toContain('seconds active')
})

it('lets the user explicitly attach a workflow allowance to an unbound imported resource', async () => {
  resolveWorkflow.mockResolvedValueOnce({ data: { workflow_id: null } })
  authorizeWorkflow.mockResolvedValueOnce({
    data: { workflow_id: 'wf_attached', state: 'authorized', admission_closed: false, admitted: 0, max_requests: 60, in_flight: 0, elapsed_seconds: 0 }
  })
  wrapper = mount(WorkflowControls, { props: { resource: 'project:proj_imported' } })
  await flushPromises()

  expect(wrapper.text()).toContain('No workflow allowance is attached')
  await wrapper.get('.attach-workflow-toggle').trigger('click')
  await flushPromises()

  const submitBtn = wrapper.get('.attach-workflow-submit')
  expect(submitBtn.attributes('disabled')).toBeDefined()
  expect(authorizeWorkflow).not.toHaveBeenCalled()

  await wrapper.get('.attach-confirm input[type="checkbox"]').setValue(true)
  expect(submitBtn.attributes('disabled')).toBeUndefined()

  await submitBtn.trigger('click')
  await flushPromises()

  expect(authorizeWorkflow).toHaveBeenCalledWith(expect.objectContaining({
    resources: ['project:proj_imported'],
    input_description: expect.stringContaining('project:proj_imported'),
    confirmed: true,
    max_requests: 60,
    max_seconds: 1800
  }))
  expect(wrapper.text()).toContain('authorized')
})

it('does not leak the polling interval if unmounted before onMounted awaits settle', async () => {
  vi.useFakeTimers()
  let resolveConfig
  getExecutionConfiguration.mockReturnValueOnce(new Promise(resolve => { resolveConfig = resolve }))
  wrapper = mount(WorkflowControls, { props: { pendingId: 'wf_unmount_test' } })
  wrapper.unmount()

  resolveConfig({ data: { provider: 'synthetic', model: 'synthetic', controls_available: true, configured: true } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(6000)
  await flushPromises()

  expect(getWorkflow).not.toHaveBeenCalled()
})

it('generates request keys safely when crypto.randomUUID is unavailable', async () => {
  const originalRandomUUID = crypto.randomUUID
  Object.defineProperty(crypto, 'randomUUID', { value: undefined, configurable: true })
  try {
    authorizeWorkflow.mockResolvedValueOnce({
      data: { workflow_id: 'wf_lan_http', state: 'authorized', admitted: 0, max_requests: 60, in_flight: 0 }
    })
    wrapper = mount(WorkflowControls, { props: { authorize: true, inputDescription: 'LAN test', inputFingerprint: 'abc' } })
    await flushPromises()
    await wrapper.get('button').trigger('click')
    await flushPromises()
    expect(authorizeWorkflow).toHaveBeenCalledWith(expect.objectContaining({
      request_key: expect.stringMatching(/^.{8,}$/)
    }))
  } finally {
    Object.defineProperty(crypto, 'randomUUID', { value: originalRandomUUID, configurable: true })
  }
})

it('renders pre-authorization runtime estimate and applies suggested limits only when clicked', async () => {
  vi.useFakeTimers()
  estimateWorkflowRuntime.mockResolvedValueOnce({
    success: true,
    data: {
      provider: 'ollama',
      model: 'qwen2.5:14b',
      runtime_tier: 'local_model',
      parameter_size: '14B',
      estimated_requests_min: 45,
      estimated_requests_max: 80,
      recommended_max_requests: 110,
      estimated_seconds_min: 120,
      estimated_seconds_max: 300,
      recommended_max_minutes: 10
    }
  })

  wrapper = mount(WorkflowControls, {
    props: {
      authorize: true,
      inputDescription: 'brief.md (12000 bytes); explore impact',
      inputFingerprint: 'fp_1',
      estimateContext: { file_bytes: 12000, file_count: 1, url_count: 0 }
    }
  })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(160)
  await flushPromises()

  expect(estimateWorkflowRuntime).toHaveBeenCalledWith({ file_bytes: 12000, file_count: 1, url_count: 0 })
  const strip = wrapper.get('.runtime-estimate')
  expect(strip.attributes('role')).toBe('status')
  expect(strip.text()).toContain('Estimated run: ~45–80 requests · ~2–5 min')
  expect(strip.text()).toContain('local model · 14B')

  const inputs = wrapper.findAll('.allowance-inputs input[type="number"]')
  // Estimate must never silently overwrite user defaults
  expect(inputs[0].element.value).toBe('60')
  expect(inputs[1].element.value).toBe('30')

  const applyBtn = wrapper.get('.apply-estimate-btn')
  expect(applyBtn.text()).toContain('Apply suggested limits (110 reqs / 10 min)')
  await applyBtn.trigger('click')
  expect(inputs[0].element.value).toBe('110')
  expect(inputs[1].element.value).toBe('10')
})

it('refreshes execution configuration and re-runs estimate on crowdlens:model-changed and cleans up on unmount', async () => {
  vi.useFakeTimers()
  getExecutionConfiguration
    .mockResolvedValueOnce({ data: { provider: 'ollama', model: 'qwen2.5:32b', controls_available: true, configured: true } })
    .mockResolvedValueOnce({ data: { provider: 'ollama', model: 'llama3.1:8b', controls_available: true, configured: true } })
  estimateWorkflowRuntime
    .mockResolvedValueOnce({
      data: {
        provider: 'ollama', model: 'qwen2.5:32b', runtime_tier: 'local', parameter_size: '32B',
        estimated_requests_min: 30, estimated_requests_max: 50, recommended_max_requests: 70,
        estimated_seconds_min: 360, estimated_seconds_max: 600, recommended_max_minutes: 15
      }
    })
    .mockResolvedValueOnce({
      data: {
        provider: 'ollama', model: 'llama3.1:8b', runtime_tier: 'local', parameter_size: '8B',
        estimated_requests_min: 30, estimated_requests_max: 50, recommended_max_requests: 70,
        estimated_seconds_min: 40, estimated_seconds_max: 90, recommended_max_minutes: 5
      }
    })

  wrapper = mount(WorkflowControls, {
    props: {
      authorize: true,
      inputDescription: 'brief.md; test',
      inputFingerprint: 'fp_2',
      estimateContext: { file_bytes: 5000, file_count: 1, url_count: 0 }
    }
  })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(160)
  await flushPromises()
  expect(wrapper.text()).toContain('qwen2.5:32b')
  expect(wrapper.get('.runtime-estimate').text()).toContain('local model · 32B')

  window.dispatchEvent(new CustomEvent('crowdlens:model-changed', { detail: { provider: 'ollama', model: 'llama3.1:8b' } }))
  await flushPromises()
  expect(getExecutionConfiguration).toHaveBeenCalledTimes(2)
  expect(estimateWorkflowRuntime).toHaveBeenCalledTimes(2)
  expect(wrapper.text()).toContain('llama3.1:8b')
  expect(wrapper.get('.runtime-estimate').text()).toContain('~40–90s')
  expect(wrapper.get('.runtime-estimate').text()).toContain('local model · 8B')

  wrapper.unmount()
  window.dispatchEvent(new CustomEvent('crowdlens:model-changed', { detail: { provider: 'ollama', model: 'other' } }))
  await flushPromises()
  expect(getExecutionConfiguration).toHaveBeenCalledTimes(2)
})

it('stays non-blocking and silent if estimateWorkflowRuntime fails', async () => {
  vi.useFakeTimers()
  estimateWorkflowRuntime.mockRejectedValueOnce(new Error('estimator down'))
  wrapper = mount(WorkflowControls, {
    props: {
      authorize: true,
      inputDescription: 'brief.md; test',
      inputFingerprint: 'fp_err',
      estimateContext: { file_bytes: 2048, file_count: 1, url_count: 1 }
    }
  })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(160)
  await flushPromises()
  expect(wrapper.find('.runtime-estimate').exists()).toBe(false)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})

it('discards stale out-of-order estimate responses and preserves user-edited limits on estimate updates', async () => {
  vi.useFakeTimers()
  let resolveFirst, resolveSecond
  estimateWorkflowRuntime
    .mockReturnValueOnce(new Promise(resolve => { resolveFirst = resolve }))
    .mockReturnValueOnce(new Promise(resolve => { resolveSecond = resolve }))

  wrapper = mount(WorkflowControls, {
    props: {
      authorize: true,
      inputDescription: 'brief.md; test',
      inputFingerprint: 'fp_stale',
      estimateContext: { file_bytes: 1000, file_count: 1, url_count: 0 }
    }
  })
  await flushPromises()
  const inputs = wrapper.findAll('.allowance-inputs input[type="number"]')
  await inputs[0].setValue('175')
  await inputs[1].setValue('45')

  // Fire first estimate
  await vi.advanceTimersByTimeAsync(160)
  expect(estimateWorkflowRuntime).toHaveBeenCalledTimes(1)

  // Change estimateContext before first response settles, then resolve stale response first
  await wrapper.setProps({ estimateContext: { file_bytes: 9000, file_count: 2, url_count: 1 } })
  resolveFirst({
    data: {
      runtime_tier: 'hosted_api',
      estimated_requests_min: 10,
      estimated_requests_max: 20,
      recommended_max_requests: 30,
      estimated_seconds_min: 30,
      estimated_seconds_max: 60,
      recommended_max_minutes: 5
    }
  })
  await flushPromises()
  expect(wrapper.find('.runtime-estimate').exists()).toBe(false)

  // Fire second estimate and resolve
  await vi.advanceTimersByTimeAsync(160)
  expect(estimateWorkflowRuntime).toHaveBeenCalledTimes(2)
  resolveSecond({
    data: {
      runtime_tier: 'hosted_api',
      estimated_requests_min: 50,
      estimated_requests_max: 90,
      recommended_max_requests: 120,
      estimated_seconds_min: 120,
      estimated_seconds_max: 240,
      recommended_max_minutes: 8
    }
  })
  await flushPromises()

  expect(wrapper.get('.runtime-estimate').text()).toContain('~50–90 requests · ~2–4 min')
  // User edits must remain intact until Apply is clicked
  expect(inputs[0].element.value).toBe('175')
  expect(inputs[1].element.value).toBe('45')
})

it('invalidates an existing pre-start authorization and re-estimates when crowdlens:model-changed switches to another model', async () => {
  vi.useFakeTimers()
  getExecutionConfiguration
    .mockResolvedValueOnce({ data: { provider: 'ollama', model: 'qwen2.5:32b', controls_available: true, configured: true } })
    .mockResolvedValueOnce({ data: { provider: 'ollama', model: 'llama3.1:8b', controls_available: true, configured: true } })
  authorizeWorkflow.mockResolvedValueOnce({
    data: {
      workflow_id: 'wf_model_a',
      state: 'authorized',
      admission_closed: false,
      admitted: 0,
      max_requests: 60,
      in_flight: 0,
      provider: 'ollama',
      model: 'qwen2.5:32b'
    }
  })
  estimateWorkflowRuntime
    .mockResolvedValueOnce({
      data: {
        provider: 'ollama', model: 'qwen2.5:32b', runtime_tier: 'local_large', parameter_size: '32B',
        estimated_requests_min: 30, estimated_requests_max: 50, recommended_max_requests: 70,
        estimated_seconds_min: 300, estimated_seconds_max: 600, recommended_max_minutes: 15
      }
    })
    .mockResolvedValueOnce({
      data: {
        provider: 'ollama', model: 'llama3.1:8b', runtime_tier: 'local_medium', parameter_size: '8B',
        estimated_requests_min: 30, estimated_requests_max: 50, recommended_max_requests: 70,
        estimated_seconds_min: 40, estimated_seconds_max: 90, recommended_max_minutes: 5
      }
    })

  wrapper = mount(WorkflowControls, {
    props: {
      authorize: true,
      inputDescription: 'brief.md; test',
      inputFingerprint: 'fp_switch',
      estimateContext: { file_bytes: 5000, file_count: 1, url_count: 0 }
    }
  })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(160)
  await flushPromises()

  // Authorize workflow for model A (qwen2.5:32b)
  await wrapper.findAll('button').find(b => b.text().includes('Authorize')).trigger('click')
  await flushPromises()
  expect(wrapper.emitted('authorized').at(-1)).toEqual(['wf_model_a'])
  expect(wrapper.text()).toContain('Workflow authorized.')

  // Switch local model to model B (llama3.1:8b) before starting the run
  window.dispatchEvent(new CustomEvent('crowdlens:model-changed', {
    detail: { provider: 'ollama', model: 'llama3.1:8b' }
  }))
  await flushPromises()

  // Existing authorization for model A must be cleared so the user re-authorizes for model B
  expect(wrapper.emitted('authorized').at(-1)).toEqual([null])
  expect(wrapper.text()).toContain('llama3.1:8b')
  expect(wrapper.text()).not.toContain('Workflow authorized.')
  expect(wrapper.get('.runtime-estimate').text()).toContain('local model · 8B')
})
