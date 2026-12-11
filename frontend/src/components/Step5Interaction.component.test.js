import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Step5Interaction from './Step5Interaction.vue'
import { chatWithReport, getAgentLog, getReport } from '../api/report'
import { getEnvStatus, getSimulationProfilesRealtime } from '../api/simulation'

vi.mock('../api/report', () => ({
  chatWithReport: vi.fn(),
  getReport: vi.fn().mockRejectedValue(new Error('Network Error')),
  getAgentLog: vi.fn().mockResolvedValue({ success: true, data: { logs: [] } }),
}))
vi.mock('../api/simulation', () => ({
  interviewAgents: vi.fn(),
  getSimulationProfilesRealtime: vi.fn().mockResolvedValue({ success: true, data: { profiles: [] } }),
  getEnvStatus: vi.fn().mockResolvedValue({ success: true, data: { env_alive: true, interview_available: true, interview_mode: 'ipc' } }),
}))

let wrapper
beforeEach(() => {
  vi.clearAllMocks()
  getReport.mockRejectedValue(new Error('Network Error'))
  getAgentLog.mockResolvedValue({ success: true, data: { logs: [] } })
  getSimulationProfilesRealtime.mockResolvedValue({ success: true, data: { profiles: [] } })
  getEnvStatus.mockResolvedValue({ success: true, data: { env_alive: true, interview_available: true, interview_mode: 'ipc' } })
})
afterEach(() => wrapper?.unmount())

it('shows a load failure on the page, not only in the hidden log', async () => {
  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_test', simulationId: 'sim_test' },
    global: { stubs: { SafeMarkdown: true } },
  })
  await flushPromises()
  expect(wrapper.get('[role="alert"].action-error').text()).toContain('Failed to load report: Network Error')
})

it('keeps the conversation target while a reply is pending', async () => {
  getReport.mockResolvedValue({ success: true, data: {} })
  let reply
  chatWithReport.mockReturnValue(new Promise(resolve => { reply = resolve }))
  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_test', simulationId: 'sim_test' },
    global: { stubs: { SafeMarkdown: true } },
  })
  await flushPromises()
  wrapper.vm.chatInput = 'What changed?'
  wrapper.vm.sendMessage()
  await flushPromises()

  wrapper.vm.selectAgent({ username: 'persona' }, 3)
  wrapper.vm.selectSurveyTab()
  await flushPromises()

  expect(wrapper.vm.chatTarget).toBe('report_agent')
  expect(wrapper.vm.activeTab).toBe('chat')
  expect(wrapper.get('[role="alert"].action-error').text()).toContain('Wait for the current reply')
  reply({ success: true, data: { response: 'Answer' } })
  await flushPromises()
  wrapper.vm.selectSurveyTab()
  expect(wrapper.vm.activeTab).toBe('survey')
})

it('does not carry the Report Agent conversation to a different report', async () => {
  getReport.mockResolvedValue({ success: true, data: {} })
  chatWithReport.mockResolvedValue({ success: true, data: { response: 'Answer about report A' } })
  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_a', simulationId: 'sim_test' },
    global: { stubs: { SafeMarkdown: true } },
  })
  await flushPromises()
  wrapper.vm.chatInput = 'Question about report A'
  await wrapper.vm.sendMessage()
  await flushPromises()
  expect(wrapper.vm.chatHistory.length).toBe(2)

  await wrapper.setProps({ reportId: 'report_b' })
  await flushPromises()

  expect(wrapper.vm.chatHistory).toEqual([])
  expect(wrapper.vm.chatHistoryCache.report_agent).toBeUndefined()
})

it.each(['reply', 'error'])('discards a pending Report Agent %s when the report changes', async outcome => {
  getReport.mockResolvedValue({ success: true, data: {} })
  let resolveReply
  let rejectReply
  chatWithReport.mockReturnValue(new Promise((resolve, reject) => {
    resolveReply = resolve
    rejectReply = reject
  }))
  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_a', simulationId: 'sim_test' },
    global: { stubs: { SafeMarkdown: true } },
  })
  await flushPromises()
  wrapper.vm.chatInput = 'Question about report A'
  const sending = wrapper.vm.sendMessage()
  await wrapper.setProps({ reportId: 'report_b' })

  if (outcome === 'reply') {
    resolveReply({ success: true, data: { response: 'Answer about report A' } })
  } else {
    rejectReply(new Error('Request failed for report A'))
  }
  await sending

  expect(wrapper.vm.chatHistory).toEqual([])
  expect(wrapper.vm.chatHistoryCache.report_agent).toBeUndefined()
  expect(wrapper.vm.isSending).toBe(false)
})

it('populates outline and sections directly from getReport without duplicate fetches or agent-log dependency', async () => {
  getReport.mockResolvedValue({
    success: true,
    data: {
      outline: {
        title: 'Saved Revision Title',
        summary: 'Revision summary.',
        sections: [{ title: 'Findings', content: 'Fresh regenerated section content.' }]
      }
    }
  })
  getSimulationProfilesRealtime.mockResolvedValue({
    success: true,
    data: { profiles: [{ username: 'Maya Lin', profession: 'Maintainer' }] }
  })

  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_rev', simulationId: 'sim_rev' },
    global: { stubs: { SafeMarkdown: { props: ['content'], template: '<div>{{ content }}</div>' } } },
  })
  await flushPromises()

  expect(getReport).toHaveBeenCalledTimes(1)
  expect(getAgentLog).not.toHaveBeenCalled()
  expect(getSimulationProfilesRealtime).toHaveBeenCalledTimes(1)
  expect(wrapper.text()).toContain('Saved Revision Title')
  expect(wrapper.text()).toContain('Fresh regenerated section content.')
  expect(wrapper.text()).not.toContain('Waiting for Report Agent...')
})

it('falls back to markdown_content when outline is missing and logs are empty', async () => {
  getReport.mockResolvedValue({
    success: true,
    data: {
      title: 'Imported Bundle Report',
      markdown_content: 'Markdown body from imported bundle.'
    }
  })
  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_imported', simulationId: 'sim_imported' },
    global: { stubs: { SafeMarkdown: { props: ['content'], template: '<div>{{ content }}</div>' } } },
  })
  await flushPromises()

  expect(getAgentLog).toHaveBeenCalledTimes(1)
  expect(wrapper.text()).toContain('Imported Bundle Report')
  expect(wrapper.text()).toContain('Markdown body from imported bundle.')
})

it('falls back to twitter profiles when reddit profiles are empty', async () => {
  getReport.mockResolvedValue({ success: true, data: { outline: { title: 'Twitter Run', summary: '', sections: [] } } })
  getSimulationProfilesRealtime
    .mockResolvedValueOnce({ success: true, data: { profiles: [] } })
    .mockResolvedValueOnce({ success: true, data: { profiles: [{ username: 'Alex_X', profession: 'Analyst' }] } })

  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_tw', simulationId: 'sim_tw' },
    global: { stubs: { SafeMarkdown: true } },
  })
  await flushPromises()

  expect(getSimulationProfilesRealtime).toHaveBeenNthCalledWith(1, 'sim_tw', 'reddit')
  expect(getSimulationProfilesRealtime).toHaveBeenNthCalledWith(2, 'sim_tw', 'twitter')
  expect(wrapper.text()).toContain('1 agents available')
})

it('shows stateless persona mode badge and disables individual chat and survey only when interview_mode is unavailable', async () => {
  getReport.mockResolvedValue({ success: true, data: { outline: { title: 'Fast Run', summary: '', sections: [] } } })
  getSimulationProfilesRealtime.mockResolvedValue({
    success: true,
    data: { profiles: [{ username: 'Maya Lin', profession: 'Maintainer' }] }
  })
  getEnvStatus.mockResolvedValueOnce({
    success: true,
    data: { env_alive: false, interview_available: true, interview_mode: 'stateless' }
  })

  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_fast', simulationId: 'sim_fast' },
    global: { stubs: { SafeMarkdown: true } },
  })
  await flushPromises()

  expect(wrapper.text()).toContain('Stateless persona mode')
  expect(wrapper.get('.survey-pill').attributes('disabled')).toBeUndefined()
  expect(wrapper.get('.agent-pill').attributes('disabled')).toBeUndefined()
  wrapper.unmount()

  getSimulationProfilesRealtime.mockResolvedValue({ success: true, data: { profiles: [] } })
  getEnvStatus.mockResolvedValueOnce({
    success: true,
    data: { env_alive: false, interview_available: false, interview_mode: 'unavailable', message: 'No personas generated on fast-track evidence run.' }
  })
  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_ev', simulationId: 'sim_ev' },
    global: { stubs: { SafeMarkdown: true } },
  })
  await flushPromises()

  expect(wrapper.get('.interview-mode-note.unavailable').text()).toContain('No personas generated on fast-track evidence run.')
  expect(wrapper.get('.survey-pill').attributes('disabled')).toBeDefined()
  expect(wrapper.get('.agent-pill').attributes('disabled')).toBeDefined()
  expect(wrapper.get('.chat-input').attributes('disabled')).toBeUndefined()
})

it('preserves Report Agent chat labels and history when opening the participant dropdown before selecting an agent', async () => {
  getSimulationProfilesRealtime.mockResolvedValue({
    success: true,
    data: { profiles: [{ username: 'adam_retter_773', profession: 'Maintainer' }] }
  })
  getEnvStatus.mockResolvedValueOnce({
    success: true,
    data: { env_alive: true, interview_available: true, interview_mode: 'live' }
  })
  chatWithReport.mockResolvedValueOnce({
    success: true,
    data: { response: 'Maintainer fork risk is highest.', tool_calls: [], sources: [] }
  })

  wrapper = mount(Step5Interaction, {
    props: { reportId: 'report_chat_switch', simulationId: 'sim_chat_switch' },
    global: { stubs: { SafeMarkdown: { props: ['content'], template: '<span>{{ content }}</span>' } } },
  })
  await flushPromises()

  await wrapper.get('.chat-input').setValue('What is the highest risk?')
  await wrapper.get('.send-btn').trigger('click')
  await flushPromises()

  expect(wrapper.text()).toContain('Report Agent')
  expect(wrapper.text()).toContain('What is the highest risk?')

  // Opening the agent dropdown must NOT prematurely switch chatTarget or relabel Report Agent bubbles
  await wrapper.get('.agent-pill').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('Report Agent')
  expect(wrapper.find('.dropdown-menu').exists()).toBe(true)

  // Selecting an agent saves Report Agent history and opens a clean thread for that agent
  await wrapper.get('.dropdown-item').trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('What is the highest risk?')

  // Returning to Report Agent restores the cached conversation
  await wrapper.findAll('.tab-pill').find(b => b.text().includes('Chat with Report Agent')).trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('What is the highest risk?')
  expect(wrapper.text()).toContain('Report Agent')
})
