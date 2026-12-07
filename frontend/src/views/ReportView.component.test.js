import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ReportView from './ReportView.vue'

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { reportId: 'report_test' }, query: {} }),
  useRouter: () => ({ push: vi.fn() }),
}))
vi.mock('../api/graph', () => ({ getProject: vi.fn(), getGraphData: vi.fn() }))
vi.mock('../api/simulation', () => ({ getSimulation: vi.fn() }))
vi.mock('../api/report', () => ({ getReport: vi.fn().mockResolvedValue({ success: false }) }))

let wrapper
afterEach(() => wrapper?.unmount())

it.each(['interrupted', 'failed', 'cancelled', 'stale'])('reflects the child %s state in the page header', async status => {
  wrapper = mount(ReportView, { global: { stubs: {
    GraphPanel: true,
    Step4Report: { template: '<div />', mounted() { this.$emit('update-status', status) } },
  } } })
  await flushPromises()
  expect(wrapper.get('.status-indicator').text()).toBe(status[0].toUpperCase() + status.slice(1))
})

it('switches from workbench to split view when a claim triggers graph provenance focus', async () => {
  wrapper = mount(ReportView, {
    global: {
      stubs: {
        GraphPanel: { template: '<div class="stub-graph" />', props: ['forensicHighlight'] },
        Step4Report: {
          template: '<button class="trigger-focus" @click="$emit(\'focus-claim\', { claimId: \'c1\', claimText: \'Downtown Merchants oppose toll.\', sources: [] })">focus</button>',
          props: ['activeClaimId', 'focusedGraphEntity', 'graphInteractive']
        }
      }
    }
  })
  await flushPromises()
  expect(wrapper.findAll('.switch-btn').find(b => b.classes('active')).text()).toBe('Workbench')
  await wrapper.get('.trigger-focus').trigger('click')
  await flushPromises()
  expect(wrapper.findAll('.switch-btn').find(b => b.classes('active')).text()).toBe('Split')
})

it('shows Generating in the header when Step4Report transitions from error to processing on resume', async () => {
  wrapper = mount(ReportView, {
    global: {
      stubs: {
        GraphPanel: true,
        Step4Report: {
          template: '<button class="resume-status" @click="$emit(\'update-status\', \'processing\')">resume</button>',
          mounted() { this.$emit('update-status', 'error') }
        }
      }
    }
  })
  await flushPromises()
  expect(wrapper.get('.status-indicator').text()).toBe('Error')
  await wrapper.get('.resume-status').trigger('click')
  await flushPromises()
  expect(wrapper.get('.status-indicator').text()).toBe('Generating')
  expect(wrapper.get('.status-indicator').classes()).toContain('processing')
})
