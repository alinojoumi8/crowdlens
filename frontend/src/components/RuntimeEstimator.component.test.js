import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Home from '../views/Home.vue'
import { createDemoApiAdapter } from '../demo/demoApiAdapter'

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}))

let wrapper
afterEach(() => {
  wrapper?.unmount()
  vi.clearAllMocks()
})

describe('Home -> WorkflowControls estimateContext wiring', () => {
  it('computes file_bytes, file_count, and url_count and forwards estimateContext to WorkflowControls', async () => {
    wrapper = mount(Home, {
      global: {
        stubs: {
          SystemReadiness: true,
          HistoryDatabase: true,
          WorkflowControls: {
            name: 'WorkflowControls',
            props: ['authorize', 'inputDescription', 'inputFingerprint', 'estimateContext'],
            template: '<div class="wc-stub" />',
          },
        },
      },
    })

    const wc = () => wrapper.getComponent({ name: 'WorkflowControls' })
    expect(wc().props('estimateContext')).toEqual({ file_bytes: 0, file_count: 0, url_count: 0 })

    const f1 = new File(['hello world'], 'brief.md', { type: 'text/markdown' })
    const f2 = new File(['0123456789abcdef'], 'notes.txt', { type: 'text/plain' })
    wrapper.vm.addFiles([f1, f2])
    await wrapper.get('textarea[aria-label="Website links"]').setValue('https://example.com/a\nhttps://example.com/b')
    await flushPromises()

    expect(wc().props('estimateContext')).toEqual({
      file_bytes: f1.size + f2.size,
      file_count: 2,
      url_count: 2,
    })
  })
})

describe('Static demo API adapter POST /api/execution/estimate', () => {
  it('returns a deterministic runtime estimate matching the backend schema and responds to settings', async () => {
    const { handleDemoRequest } = createDemoApiAdapter()

    const quick = await handleDemoRequest({
      method: 'post',
      url: '/api/execution/estimate',
      data: {
        file_bytes: 12000,
        file_count: 2,
        url_count: 0,
        preset: 'quick_legal_read',
        report_depth: 'fast',
        runtime_mode: 'fast',
        platform: 'twitter',
        agent_count: 10,
        rounds: 6,
      },
    })
    expect(quick.status).toBe(200)
    expect(quick.data.success).toBe(true)
    const qData = quick.data.data
    expect(qData).toMatchObject({
      provider: expect.any(String),
      model: expect.any(String),
      runtime_tier: expect.any(String),
      parameter_size: null,
      breakdown: {
        graph_build: { min: expect.any(Number), max: expect.any(Number) },
        persona_prepare: { min: expect.any(Number), max: expect.any(Number) },
        simulation: { min: expect.any(Number), max: expect.any(Number) },
        report: { min: expect.any(Number), max: expect.any(Number) },
      },
      notes: expect.any(Array),
    })
    expect(qData.estimated_requests_min).toBeGreaterThan(0)
    expect(qData.estimated_requests_max).toBeGreaterThanOrEqual(qData.estimated_requests_min)
    expect(qData.recommended_max_requests).toBeGreaterThanOrEqual(qData.estimated_requests_max)
    expect(qData.estimated_seconds_min).toBeGreaterThan(0)
    expect(qData.estimated_seconds_max).toBeGreaterThanOrEqual(qData.estimated_seconds_min)
    expect(qData.recommended_max_minutes).toBeGreaterThanOrEqual(1)

    const deep = await handleDemoRequest({
      method: 'post',
      url: '/api/execution/estimate',
      data: {
        file_bytes: 120000,
        file_count: 4,
        url_count: 2,
        preset: 'deep_adversarial_run',
        report_depth: 'deep',
        runtime_mode: 'realistic',
        platform: 'parallel',
        agent_count: 48,
        rounds: 24,
      },
    })
    expect(deep.data.data.estimated_requests_max).toBeGreaterThan(qData.estimated_requests_max)
    expect(deep.data.data.estimated_seconds_max).toBeGreaterThan(qData.estimated_seconds_max)

    const evidenceOnly = await handleDemoRequest({
      method: 'post',
      url: '/api/execution/estimate',
      data: { evidence_only: true, report_depth: 'fast', file_count: 1, file_bytes: 4000 },
    })
    expect(evidenceOnly.data.data.breakdown.simulation).toEqual({ min: 0, max: 0 })
    expect(evidenceOnly.data.data.breakdown.persona_prepare).toEqual({ min: 0, max: 0 })
  })
})
