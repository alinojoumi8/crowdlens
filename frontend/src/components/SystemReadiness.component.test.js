import { mount, flushPromises } from '@vue/test-utils'
import { describe, expect, it, vi, afterEach } from 'vitest'
import SystemReadiness from './SystemReadiness.vue'
import service from '../api'
vi.mock('../api', () => ({ default: { get: vi.fn() } }))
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
