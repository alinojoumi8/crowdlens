import { shallowMount } from '@vue/test-utils'
import { afterEach, expect, it } from 'vitest'
import GraphPanel from './GraphPanel.vue'

let wrapper
afterEach(() => wrapper?.unmount())

it('does not infer memory work from the simulation running flag', async () => {
  wrapper = shallowMount(GraphPanel, {
    props: { graphData: { nodes: [], edges: [] }, currentPhase: 3, isSimulating: true },
  })
  expect(wrapper.get('.graph-building-hint').text()).toContain('Simulation running')
  expect(wrapper.text()).not.toContain('memory updating')
  await wrapper.setProps({ isSimulating: false })
  expect(wrapper.get('.finished-hint').text()).toContain('Simulation activity ended')
  expect(wrapper.text()).not.toContain('still being processed')
})

it('renders forensic highlight banner, emits clear-highlight, and offsets detail panel below banner', async () => {
  wrapper = shallowMount(GraphPanel, {
    props: {
      graphData: { nodes: [], edges: [] },
      forensicHighlight: {
        claimText: 'Transit riders oppose the 18% peak-hour fare hike',
        nodeIds: ['n1', 'n2'],
        edgeIds: ['e1'],
      },
    },
  })
  const banner = wrapper.get('.forensic-focus-banner')
  expect(banner.text()).toContain('Claim Provenance')
  expect(banner.text()).toContain('2 nodes · 1 edges')

  wrapper.vm.selectedItem = {
    type: 'node',
    entityType: 'Group',
    color: '#FF6B35',
    data: { name: 'Commuters', uuid: 'n1', labels: ['Group'] },
  }
  await wrapper.vm.$nextTick()
  expect(wrapper.get('.detail-panel').classes()).toContain('below-forensic-banner')

  await wrapper.get('.forensic-clear-btn').trigger('click')
  expect(wrapper.emitted('clear-highlight')).toHaveLength(1)
})
