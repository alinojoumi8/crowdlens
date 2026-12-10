import { mount, shallowMount } from '@vue/test-utils'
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

it('preserves orange forensic highlight after node mouseleave and closing the detail panel', async () => {
  wrapper = mount(GraphPanel, {
    props: {
      graphData: {
        nodes: [
          { uuid: 'n1', name: 'Commuters', labels: ['Entity', 'Group'], summary: 'Riders' },
          { uuid: 'n2', name: 'Transit Authority', labels: ['Entity', 'Org'], summary: 'Operator' },
        ],
        edges: [
          { uuid: 'e1', source_node_uuid: 'n1', target_node_uuid: 'n2', name: 'OPPOSES', fact: 'Opposes fare hike' },
        ],
      },
      forensicHighlight: {
        claimText: 'Commuters oppose fare hike',
        nodeIds: ['n1'],
        edgeIds: ['e1'],
      },
    },
  })
  const container = wrapper.get('.graph-container').element
  Object.defineProperty(container, 'clientWidth', { value: 600, configurable: true })
  Object.defineProperty(container, 'clientHeight', { value: 400, configurable: true })
  wrapper.vm.renderGraph()
  await wrapper.vm.$nextTick()

  const circles = wrapper.findAll('svg.graph-svg g.nodes circle')
  expect(circles).toHaveLength(2)
  expect(circles[0].attributes('stroke')).toBe('#FF4500')

  await circles[0].trigger('mouseenter')
  await circles[0].trigger('mouseleave')
  expect(circles[0].attributes('stroke')).toBe('#FF4500')

  await circles[0].trigger('click')
  await wrapper.vm.$nextTick()
  expect(wrapper.find('.detail-panel').exists()).toBe(true)

  wrapper.vm.closeDetailPanel()
  await wrapper.vm.$nextTick()
  expect(circles[0].attributes('stroke')).toBe('#FF4500')
})
