import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory } from 'vue-router'
import ModelCompareView from './ModelCompareView.vue'

const mocks = vi.hoisted(() => ({
  getModelDiffCandidates: vi.fn(),
  compareModels: vi.fn(),
  getModelDiffProviders: vi.fn(),
  runModelDiffComparison: vi.fn(),
  getReportProgress: vi.fn(),
}))

vi.mock('../api/report', () => ({
  getModelDiffCandidates: mocks.getModelDiffCandidates,
  compareModels: mocks.compareModels,
  getModelDiffProviders: mocks.getModelDiffProviders,
  runModelDiffComparison: mocks.runModelDiffComparison,
  getReportProgress: mocks.getReportProgress,
}))

function buildRouter(initialPath = '/compare-models') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'Home', component: { template: '<div>Home</div>' } },
      { path: '/simulation/compare', name: 'BranchCompare', component: { template: '<div>Branch</div>' } },
      { path: '/compare-models', name: 'ModelCompare', component: ModelCompareView },
      { path: '/report/:reportId', name: 'Report', component: { template: '<div>Report</div>' } },
    ],
  })
  router.push(initialPath)
  return router
}

describe('ModelCompareView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getModelDiffProviders.mockResolvedValue({ success: true, data: { providers: [], total: 0 } })
  })

  it('auto-loads same-simulation reports and renders consensus, forecast deltas, alerts, and stance shifts', async () => {
    mocks.getModelDiffCandidates.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        reports: [
          {
            report_id: 'report_a',
            simulation_id: 'sim_1',
            title: 'BSL Stress Test (Venice)',
            llm_provider: 'venice',
            llm_model: 'deepseek-v4-1-flash-1017-uncensored',
            quality_score: 98,
          },
          {
            report_id: 'report_b',
            simulation_id: 'sim_1',
            title: 'BSL Stress Test (MiniMax)',
            llm_provider: 'minimax',
            llm_model: 'MiniMax-M3',
            quality_score: 82,
          },
        ],
      },
    })
    mocks.compareModels.mockResolvedValue({
      success: true,
      data: {
        left: {
          report_id: 'report_a',
          simulation_id: 'sim_1',
          title: 'BSL Stress Test (Venice)',
          llm_provider: 'venice',
          llm_model: 'deepseek-v4-1-flash-1017-uncensored',
          report_mode: 'prediction',
          report_depth: 'fast',
          quality_score: 98,
          elapsed_seconds: 26.3,
          section_count: 5,
          word_count: 3200,
          validation_issue_count: 0,
        },
        right: {
          report_id: 'report_b',
          simulation_id: 'sim_1',
          title: 'BSL Stress Test (MiniMax)',
          llm_provider: 'minimax',
          llm_model: 'MiniMax-M3',
          report_mode: 'prediction',
          report_depth: 'standard',
          quality_score: 82,
          elapsed_seconds: 64.1,
          section_count: 4,
          word_count: 2900,
          validation_issue_count: 1,
        },
        scope_match: {
          same_simulation: true,
          same_graph: true,
          same_provider: false,
          same_model: false,
        },
        consensus: { score: 42, band: 'divergent', signals_used: 4 },
        alerts: [
          {
            severity: 'warning',
            code: 'modal_outcome_flip',
            title: 'Modal forecast outcome flipped',
            detail: 'Left predicts Base while right predicts Downside.',
          },
        ],
        forecast_comparison: {
          available: true,
          modal_agreement: false,
          max_abs_delta_pp: 25.0,
          outcomes: [
            { key: 'base', label: 'Base case materializes', left_probability: 50.0, right_probability: 25.0, delta_pp: -25.0 },
            { key: 'downside', label: 'Downside case materializes', left_probability: 25.0, right_probability: 50.0, delta_pp: 25.0 },
          ],
        },
        stance_comparison: {
          evaluated_count: 1,
          agreed_count: 0,
          flipped_count: 1,
          agreement_ratio: 0,
          stakeholders: [
            {
              entity: 'Victor Alvarez',
              left_stance: 'supportive',
              right_stance: 'opposed',
              flipped: true,
              left_excerpt: 'Victor Alvarez supports guardrails.',
              right_excerpt: 'Victor Alvarez rejects the new terms.',
            },
          ],
        },
        grounding_comparison: {
          left_citation_count: 4,
          right_citation_count: 4,
          shared_citations: ['doc_policy_01'],
          left_only_citations: ['twitter:trace:1'],
          right_only_citations: ['reddit:trace:2'],
          citation_jaccard: 0.333,
        },
        section_comparison: {
          lexical_jaccard: 0.41,
          shared_themes: ['relicensing', 'maintainers'],
          left_sections: ['Stakeholder Reactions'],
          right_sections: ['Mitigation Options'],
        },
      },
    })

    const router = buildRouter()
    await router.isReady()
    const wrapper = mount(ModelCompareView, { global: { plugins: [router] } })
    await flushPromises()

    expect(mocks.compareModels).toHaveBeenCalledWith('report_a', 'report_b')
    expect(wrapper.text()).toContain('42')
    expect(wrapper.text()).toContain('High Model Sensitivity')
    expect(wrapper.text()).toContain('Modal forecast outcome flipped')
    expect(wrapper.text()).toContain('-25.0 pp')
    expect(wrapper.text()).toContain('Victor Alvarez')
    expect(wrapper.text()).toContain('SHIFTED')
    expect(wrapper.text()).toContain('doc_policy_01')

    // Swap button reverses order and re-runs comparison
    await wrapper.find('.swap-btn').trigger('click')
    await flushPromises()
    expect(mocks.compareModels).toHaveBeenLastCalledWith('report_b', 'report_a')
  })

  it('shows qualitative evidence-only fallback cleanly when forecasts are unavailable', async () => {
    mocks.getModelDiffCandidates.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        reports: [
          { report_id: 'r1', simulation_id: 's1', title: 'Evidence A', llm_provider: 'venice', llm_model: 'm1' },
          { report_id: 'r2', simulation_id: 's1', title: 'Evidence B', llm_provider: 'openai', llm_model: 'm2' },
        ],
      },
    })
    mocks.compareModels.mockResolvedValue({
      success: true,
      data: {
        left: { report_id: 'r1', simulation_id: 's1', title: 'Evidence A', llm_provider: 'venice', llm_model: 'm1', report_mode: 'legal_case', report_depth: 'fast', quality_score: 92, elapsed_seconds: 12, section_count: 3, word_count: 900, validation_issue_count: 0 },
        right: { report_id: 'r2', simulation_id: 's1', title: 'Evidence B', llm_provider: 'openai', llm_model: 'm2', report_mode: 'legal_case', report_depth: 'fast', quality_score: 90, elapsed_seconds: 15, section_count: 3, word_count: 920, validation_issue_count: 0 },
        scope_match: { same_simulation: true, same_graph: true, same_provider: false, same_model: false },
        consensus: { score: 88, band: 'high', signals_used: 2 },
        alerts: [],
        forecast_comparison: { available: false, outcomes: [] },
        stance_comparison: { evaluated_count: 0, agreed_count: 0, flipped_count: 0, stakeholders: [] },
        grounding_comparison: { left_citation_count: 2, right_citation_count: 2, shared_citations: ['doc_a', 'doc_b'], left_only_citations: [], right_only_citations: [], citation_jaccard: 1.0 },
        section_comparison: { lexical_jaccard: 0.72, shared_themes: ['notice'], left_sections: ['Facts'], right_sections: ['Facts'] },
      },
    })

    const router = buildRouter()
    await router.isReady()
    const wrapper = mount(ModelCompareView, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('High Consensus')
    expect(wrapper.text()).toContain('Evidence-Only / No Probabilities')
    expect(wrapper.text()).toContain('omitted')
  })

  it('labels legacy reports honestly as Run Comparison when model metadata is unrecorded and truncates dropdown titles cleanly', async () => {
    mocks.getModelDiffCandidates.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        reports: [
          { report_id: 'r_old_1', simulation_id: 's1', title: 'Relicensing to BSL 1.1 in a Simulated 30-Day Stress Test', llm_provider: 'unrecorded', llm_model: 'unrecorded', quality_score: 100 },
          { report_id: 'r_old_2', simulation_id: 's1', title: 'Future Prediction Report', llm_provider: 'unrecorded', llm_model: 'unrecorded', quality_score: 100 },
        ],
      },
    })
    mocks.compareModels.mockResolvedValue({
      success: true,
      data: {
        left: { report_id: 'r_old_1', simulation_id: 's1', title: 'Relicensing to BSL 1.1 in a Simulated 30-Day Stress Test', llm_provider: 'unrecorded', llm_model: 'unrecorded', report_mode: 'prediction', report_depth: 'fast', quality_score: 100, elapsed_seconds: 26.3, section_count: 5, word_count: 3520, validation_issue_count: 0 },
        right: { report_id: 'r_old_2', simulation_id: 's1', title: 'Future Prediction Report', llm_provider: 'unrecorded', llm_model: 'unrecorded', report_mode: 'prediction', report_depth: 'fast', quality_score: 100, elapsed_seconds: 39.8, section_count: 3, word_count: 3020, validation_issue_count: 0 },
        scope_match: { same_simulation: true, same_graph: true, same_provider: false, same_model: false },
        consensus: { score: 70, band: 'moderate', signals_used: 4 },
        alerts: [],
        forecast_comparison: { available: false, outcomes: [] },
        stance_comparison: { evaluated_count: 0, agreed_count: 0, flipped_count: 0, stakeholders: [] },
        grounding_comparison: { left_citation_count: 0, right_citation_count: 0, shared_citations: [], left_only_citations: [], right_only_citations: [], citation_jaccard: null },
        section_comparison: { lexical_jaccard: 0.34, shared_themes: [], left_sections: [], right_sections: [] },
      },
    })

    const router = buildRouter()
    await router.isReady()
    const wrapper = mount(ModelCompareView, { global: { plugins: [router] } })
    await flushPromises()

    expect(wrapper.text()).toContain('Run Comparison (Model Unrecorded)')
    expect(wrapper.text()).not.toContain('Cross-Model Comparison')
    const firstOptionText = wrapper.findAll('select')[0].findAll('option')[1].text()
    expect(firstOptionText).toContain('… [Q100] (r_old_1)')
    expect(firstOptionText).not.toContain('Model unrecorded')
  })

  it('supports 1-click Run Second Model drawer with explicit confirmation and auto-compares on completion', async () => {
    mocks.getModelDiffCandidates.mockResolvedValue({
      success: true,
      data: {
        total: 1,
        reports: [
          { report_id: 'report_venice_1', simulation_id: 'sim_1', title: 'Venice Run', llm_provider: 'venice', llm_model: 'deepseek-v4-1-flash-1017-uncensored', quality_score: 100 },
        ],
      },
    })
    mocks.getModelDiffProviders.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        providers: [
          { provider: 'venice', label: 'Venice AI', default_model: 'deepseek-v4-1-flash-1017-uncensored', suggested_models: ['deepseek-v4-1-flash-1017-uncensored'], is_default: true },
          { provider: 'minimax', label: 'MiniMax', default_model: 'MiniMax-M3', suggested_models: ['MiniMax-M3'], is_default: false },
        ],
      },
    })
    mocks.runModelDiffComparison.mockResolvedValue({
      success: true,
      data: {
        source_report_id: 'report_venice_1',
        report_id: 'report_minimax_2',
        provider: 'minimax',
        label: 'MiniMax',
        model: 'MiniMax-M3',
        status: 'pending',
      },
    })
    mocks.getReportProgress.mockResolvedValue({
      success: true,
      data: { report_id: 'report_minimax_2', status: 'completed', progress: 100, message: 'Complete' },
    })
    mocks.compareModels.mockResolvedValue({
      success: true,
      data: {
        left: { report_id: 'report_venice_1', simulation_id: 'sim_1', title: 'Venice Run', llm_provider: 'venice', llm_model: 'deepseek-v4-1-flash-1017-uncensored', report_mode: 'prediction', report_depth: 'fast', quality_score: 100, elapsed_seconds: 17.2, section_count: 4, word_count: 3000, validation_issue_count: 0 },
        right: { report_id: 'report_minimax_2', simulation_id: 'sim_1', title: 'MiniMax Run', llm_provider: 'minimax', llm_model: 'MiniMax-M3', report_mode: 'prediction', report_depth: 'fast', quality_score: 100, elapsed_seconds: 26.0, section_count: 4, word_count: 3200, validation_issue_count: 0 },
        scope_match: { same_simulation: true, same_graph: true, same_provider: false, same_model: false },
        consensus: { score: 74, band: 'moderate', signals_used: 4 },
        alerts: [],
        forecast_comparison: { available: false, outcomes: [] },
        stance_comparison: { evaluated_count: 0, agreed_count: 0, flipped_count: 0, stakeholders: [] },
        grounding_comparison: { left_citation_count: 0, right_citation_count: 0, shared_citations: [], left_only_citations: [], right_only_citations: [], citation_jaccard: null },
        section_comparison: { lexical_jaccard: 0.5, shared_themes: [], left_sections: [], right_sections: [] },
      },
    })

    const router = buildRouter('/compare-models?left=report_venice_1&run=1')
    await router.isReady()
    const wrapper = mount(ModelCompareView, { global: { plugins: [router] } })
    await flushPromises()

    // Automatically pre-selects alternate provider (minimax) and opens drawer via ?run=1
    expect(wrapper.find('.runner-card').exists()).toBe(true)
    expect(wrapper.find('select[aria-label="Comparison Provider"]').element.value).toBe('minimax')
    expect(wrapper.find('input[aria-label="Comparison Model"]').element.value).toBe('MiniMax-M3')

    // Launch button stays disabled until explicit confirmation checkbox is checked
    const launchBtn = wrapper.find('.runner-actions .btn-primary')
    expect(launchBtn.attributes('disabled')).toBeDefined()
    await wrapper.find('.confirm-row input[type="checkbox"]').setValue(true)
    expect(launchBtn.attributes('disabled')).toBeUndefined()

    // After launching, polling fallback detects completed status and auto-compares
    mocks.getModelDiffCandidates.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        reports: [
          { report_id: 'report_venice_1', simulation_id: 'sim_1', title: 'Venice Run', llm_provider: 'venice', llm_model: 'deepseek-v4-1-flash-1017-uncensored', quality_score: 100 },
          { report_id: 'report_minimax_2', simulation_id: 'sim_1', title: 'MiniMax Run', llm_provider: 'minimax', llm_model: 'MiniMax-M3', quality_score: 100 },
        ],
      },
    })
    await launchBtn.trigger('click')
    await flushPromises()

    expect(mocks.runModelDiffComparison).toHaveBeenCalledWith(expect.objectContaining({
      source_report_id: 'report_venice_1',
      provider: 'minimax',
      model: 'MiniMax-M3',
      confirmed: true,
    }))
    expect(mocks.compareModels).toHaveBeenCalledWith('report_venice_1', 'report_minimax_2')
    expect(wrapper.text()).toContain('Cross-Model Comparison')
  })

  it('does not auto-pair ?left= with an unrelated simulation report and opens Run Second Model drawer instead', async () => {
    mocks.getModelDiffCandidates.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        reports: [
          { report_id: 'report_new_1', simulation_id: 'sim_new', title: 'New Simulation Report', llm_provider: 'venice', llm_model: 'deepseek-v4-1-flash-1017-uncensored', quality_score: 100 },
          { report_id: 'report_old_other', simulation_id: 'sim_old', title: 'Unrelated Old Report', llm_provider: 'minimax', llm_model: 'MiniMax-M3', quality_score: 100 },
        ],
      },
    })
    mocks.getModelDiffProviders.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        providers: [
          { provider: 'venice', label: 'Venice AI', default_model: 'deepseek-v4-1-flash-1017-uncensored', suggested_models: ['deepseek-v4-1-flash-1017-uncensored'], is_default: true },
          { provider: 'minimax', label: 'MiniMax', default_model: 'MiniMax-M3', suggested_models: ['MiniMax-M3'], is_default: false },
        ],
      },
    })

    const router = buildRouter('/compare-models?left=report_new_1')
    await router.isReady()
    const wrapper = mount(ModelCompareView, { global: { plugins: [router] } })
    await flushPromises()

    expect(mocks.compareModels).not.toHaveBeenCalled()
    expect(wrapper.find('.runner-card').exists()).toBe(true)
    expect(wrapper.find('select[aria-label="Comparison Provider"]').element.value).toBe('minimax')
  })

  it('blocks duplicate launches while the admission POST is still pending', async () => {
    mocks.getModelDiffCandidates.mockResolvedValue({
      success: true,
      data: {
        total: 1,
        reports: [
          { report_id: 'report_venice_1', simulation_id: 'sim_1', title: 'Venice Run', llm_provider: 'venice', llm_model: 'deepseek-v4-1-flash-1017-uncensored', quality_score: 100 },
        ],
      },
    })
    mocks.getModelDiffProviders.mockResolvedValue({
      success: true,
      data: {
        total: 2,
        providers: [
          { provider: 'venice', label: 'Venice AI', default_model: 'deepseek-v4-1-flash-1017-uncensored', suggested_models: ['deepseek-v4-1-flash-1017-uncensored'], is_default: true },
          { provider: 'minimax', label: 'MiniMax', default_model: 'MiniMax-M3', suggested_models: ['MiniMax-M3'], is_default: false },
        ],
      },
    })

    let resolveLaunch
    mocks.runModelDiffComparison.mockImplementation(
      () => new Promise((resolve) => {
        resolveLaunch = resolve
      })
    )

    const router = buildRouter('/compare-models?left=report_venice_1&run=1')
    await router.isReady()
    const wrapper = mount(ModelCompareView, { global: { plugins: [router] } })
    await flushPromises()

    await wrapper.find('.confirm-row input[type="checkbox"]').setValue(true)
    const launchBtn = wrapper.find('.runner-actions .btn-primary')

    // Click twice before the admission POST resolves
    await launchBtn.trigger('click')
    await launchBtn.trigger('click')
    expect(mocks.runModelDiffComparison).toHaveBeenCalledTimes(1)
    expect(launchBtn.attributes('disabled')).toBeDefined()

    // Resolve failure so button re-enables cleanly for retry
    resolveLaunch({ success: false, error: 'busy' })
    await flushPromises()
    expect(launchBtn.attributes('disabled')).toBeUndefined()
  })
})
