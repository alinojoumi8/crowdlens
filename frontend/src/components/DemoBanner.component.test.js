import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import DemoBanner from './DemoBanner.vue'
import App from '../App.vue'
import { DEMO_IDS } from '../demo/demoConfig'

vi.mock('vue-router', () => ({ useRoute: () => ({ params: {} }) }))

describe('DemoBanner', () => {
  it('renders static demo badge, zero-LLM note, and all step links', () => {
    const wrapper = mount(DemoBanner, {
      global: {
        stubs: {
          RouterLink: {
            props: ['to'],
            template: '<a :href="typeof to === \'string\' ? to : JSON.stringify(to)"><slot /></a>',
          },
        },
      },
    })
    expect(wrapper.text()).toContain('STATIC DEMO')
    expect(wrapper.text()).toContain('0 LLM calls')
    const hrefs = wrapper.findAll('a').map(link => link.attributes('href'))
    expect(hrefs).toContain(`/process/${DEMO_IDS.projectId}`)
    expect(hrefs).toContain(`/simulation/${DEMO_IDS.simulationId}`)
    expect(hrefs).toContain(`/simulation/${DEMO_IDS.simulationId}/start`)
    expect(hrefs).toContain(`/report/${DEMO_IDS.evidenceReportId}`)
    expect(hrefs).toContain(`/report/${DEMO_IDS.forecastReportId}`)
    expect(hrefs).toContain(`/interaction/${DEMO_IDS.evidenceReportId}`)
    expect(hrefs).toContain(`/case/${DEMO_IDS.caseId}/compare`)
    wrapper.unmount()
  })
})

describe('App normal mode isolation', () => {
  it('does not render DemoBanner when VITE_DEMO_MODE is unset', () => {
    const wrapper = mount(App, {
      global: {
        mocks: {
          $route: { params: {} },
        },
        stubs: {
          RouterView: { template: '<div data-test="router-view" />' },
          WorkflowControls: { template: '<div data-test="workflow-controls" />' },
        },
      },
    })
    expect(wrapper.find('.demo-banner').exists()).toBe(false)
    expect(wrapper.find('[data-test="router-view"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
