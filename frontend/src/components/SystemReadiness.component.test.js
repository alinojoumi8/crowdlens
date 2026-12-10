import { mount, flushPromises } from '@vue/test-utils'
import { describe, expect, it, vi, afterEach } from 'vitest'
import SystemReadiness from './SystemReadiness.vue'
import service from '../api'
vi.mock('../api', () => ({ default: { get: vi.fn(), post: vi.fn() } }))
let wrapper
const status = { readiness: 'ready', llm: {model:'model-x',state:'reachable',message:'Configured model is listed. Inference has not been tested.'}, embedding:{model:'local-embedding',state:'reachable',message:'Model listed.'},neo4j:{healthy:true},control_db:{healthy:true},disk:{areas:[{name:'uploads',free_bytes:1024**3*20,message:'Storage write check passed.'}]}}
afterEach(() => { wrapper?.unmount(); vi.clearAllMocks() })
it('shows metadata readiness without claiming inference success', async () => {
  service.get.mockResolvedValue({data:status}); wrapper=mount(SystemReadiness);await flushPromises()
  expect(wrapper.text()).toContain('Checks passed')
  expect(wrapper.text()).toContain('Inference has not been tested')
  expect(wrapper.text()).toContain('20.0 GiB free')
  expect(service.get).toHaveBeenCalledOnce()
})
it('shows low space and missing-model details', async () => {
  service.get.mockResolvedValue({data:{...status,readiness:'unavailable',llm:{state:'missing_model',message:'Configured model is absent.'},disk:{areas:[{name:'uploads',free_bytes:100,message:'Storage is nearly full.'}]}}})
  wrapper=mount(SystemReadiness);await flushPromises()
  expect(wrapper.text()).toContain('Needs attention'); expect(wrapper.text()).toContain('missing model');expect(wrapper.text()).toContain('Storage is nearly full')
})
it('clears stale healthy state after a failed refresh', async () => {
  service.get.mockResolvedValueOnce({data:status}).mockRejectedValueOnce(new Error('offline'))
  wrapper=mount(SystemReadiness);await flushPromises();await wrapper.get('button').trigger('click');await flushPromises()
  expect(wrapper.text()).toContain('Readiness unknown');expect(wrapper.text()).not.toContain('Checks passed');expect(wrapper.find('[role=alert]').exists()).toBe(true)
})
it('keeps unsupported checks unverified', async () => {
  service.get.mockResolvedValue({data:{...status,readiness:'unverified',llm:{state:'unverified',message:'Metadata unsupported.'}}})
  wrapper=mount(SystemReadiness);await flushPromises();expect(wrapper.text()).toContain('Readiness unverified')
})
it('renders actionable Ollama pull command, alternatives, and small-model advisory', async () => {
  service.get.mockResolvedValueOnce({data:{...status,readiness:'unavailable',llm:{model:'qwen2.5:32b',state:'missing_model',message:'Configured model is absent from Ollama.',install_command:'ollama pull qwen2.5:32b',suggested_models:['qwen2.5:14b','llama3.1:8b']},embedding:{model:'nomic-embed-text',state:'missing_model',message:'Missing.',install_command:'ollama pull nomic-embed-text'}}})
  wrapper=mount(SystemReadiness);await flushPromises()
  expect(wrapper.text()).toContain('ollama pull qwen2.5:32b')
  expect(wrapper.text()).toContain('qwen2.5:14b, llama3.1:8b')
  expect(wrapper.text()).toContain('ollama pull nomic-embed-text')
  wrapper.unmount()

  service.get.mockResolvedValueOnce({data:{...status,readiness:'ready',llm:{model:'qwen2.5:3b',state:'reachable',message:'Configured model is listed.',model_warning:'Configured local model (3.1B) is under 7B parameters.'}}})
  wrapper=mount(SystemReadiness);await flushPromises()
  expect(wrapper.text()).toContain('Checks passed')
  expect(wrapper.text()).toContain('under 7B parameters')
})

it('preselects suggested_models[0] when a local model is missing, switches on Use model, refreshes status, and emits crowdlens:model-changed', async () => {
  const missingStatus = {
    ...status,
    readiness: 'unavailable',
    llm: {
      provider: 'ollama',
      model: 'qwen2.5:32b',
      state: 'missing_model',
      message: 'Configured model is absent from Ollama.',
      local_selectable: true,
      installed_models: ['llama3.2:3b', 'qwen2.5:14b', 'llama3.1:8b'],
      suggested_models: ['qwen2.5:14b', 'llama3.1:8b']
    }
  }
  const switchedLlm = {
    provider: 'ollama',
    model: 'qwen2.5:14b',
    state: 'reachable',
    message: 'Configured model is listed.',
    local_selectable: true,
    installed_models: ['llama3.2:3b', 'qwen2.5:14b', 'llama3.1:8b'],
    suggested_models: ['qwen2.5:14b', 'llama3.1:8b']
  }
  service.get
    .mockResolvedValueOnce({ data: missingStatus })
    .mockResolvedValueOnce({ data: { ...status, readiness: 'ready', llm: switchedLlm } })
  service.post.mockResolvedValueOnce({
    data: { provider: 'ollama', model: 'qwen2.5:14b', llm: switchedLlm }
  })

  const events = []
  const listener = e => events.push(e.detail)
  window.addEventListener('crowdlens:model-changed', listener)
  try {
    wrapper = mount(SystemReadiness)
    await flushPromises()

    const select = wrapper.get('select[aria-label="Installed local model"]')
    expect(select.findAll('option').map(o => o.element.value)).toEqual(['qwen2.5:14b', 'llama3.1:8b', 'llama3.2:3b'])
    expect(select.element.value).toBe('qwen2.5:14b')

    await wrapper.get('.select-local-model-btn').trigger('click')
    await flushPromises()

    expect(service.post).toHaveBeenCalledWith('/api/status/select-local-model', { model: 'qwen2.5:14b' })
    expect(service.get).toHaveBeenCalledTimes(2)
    expect(events).toEqual([{ provider: 'ollama', model: 'qwen2.5:14b' }])
    expect(wrapper.get('[role="status"]').text()).toContain('qwen2.5:14b')
    expect(wrapper.text()).toContain('Checks passed')
  } finally {
    window.removeEventListener('crowdlens:model-changed', listener)
  }
})

it('preselects the active installed model when reachable and disables selector while switching', async () => {
  const reachableStatus = {
    ...status,
    readiness: 'ready',
    llm: {
      provider: 'vllm',
      model: 'llama3.1:8b',
      state: 'reachable',
      message: 'Configured model is listed.',
      local_selectable: true,
      installed_models: ['llama3.2:3b', 'qwen2.5:14b', 'llama3.1:8b'],
      suggested_models: ['qwen2.5:14b', 'llama3.1:8b']
    }
  }
  let resolvePost
  service.get.mockResolvedValue({ data: reachableStatus })
  service.post.mockReturnValueOnce(new Promise(resolve => { resolvePost = resolve }))

  wrapper = mount(SystemReadiness)
  await flushPromises()

  const select = wrapper.get('select[aria-label="Installed local model"]')
  expect(select.element.value).toBe('llama3.1:8b')
  await select.setValue('qwen2.5:14b')

  const btn = wrapper.get('.select-local-model-btn')
  await btn.trigger('click')
  expect(select.attributes('disabled')).toBeDefined()
  expect(btn.attributes('disabled')).toBeDefined()

  resolvePost({
    data: { provider: 'vllm', model: 'qwen2.5:14b', llm: { ...reachableStatus.llm, model: 'qwen2.5:14b' } }
  })
  await flushPromises()
  expect(select.attributes('disabled')).toBeUndefined()
  expect(btn.attributes('disabled')).toBeUndefined()
})

it('surfaces an inline alert without emitting crowdlens:model-changed when model switching fails', async () => {
  service.get.mockResolvedValueOnce({
    data: {
      ...status,
      readiness: 'unavailable',
      llm: {
        provider: 'ollama',
        model: 'missing:latest',
        state: 'missing_model',
        message: 'Model missing.',
        local_selectable: true,
        installed_models: ['qwen2.5:14b'],
        suggested_models: ['qwen2.5:14b']
      }
    }
  })
  service.post.mockRejectedValueOnce({ response: { data: { error: 'Model is not installed on this server.' } } })

  const onModelChanged = vi.fn()
  window.addEventListener('crowdlens:model-changed', onModelChanged)
  try {
    wrapper = mount(SystemReadiness)
    await flushPromises()
    await wrapper.get('.select-local-model-btn').trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('Model is not installed on this server.')
    expect(onModelChanged).not.toHaveBeenCalled()
  } finally {
    window.removeEventListener('crowdlens:model-changed', onModelChanged)
  }
})
