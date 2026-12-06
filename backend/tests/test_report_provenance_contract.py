"""Regression examples for graph quotations and conflicting probability prose."""
from copy import deepcopy
import pytest

from app.services.report_agent import Report, ReportAgent, ReportManager, ReportStatus


SOURCE = 'Maya Chen supports a trial if loading access remains available.'


def report_with(text):
    return Report(report_id='report_contract', simulation_id='sim_contract', graph_id='graph_contract',
        simulation_requirement='fictional test', status=ReportStatus.COMPLETED,
        markdown_content=text, forecast={'status': 'available', 'probabilities': [
            {'outcome': 'Support', 'probability': 0.465}]},
        source_grounding={'report_contract': 'report-grounding-v1', 'status': 'available',
            'original_sources': [{'document_id': 'doc_1', 'excerpt': SOURCE}],
            'simulation_activity': {'actions': [{'reference': 'twitter:trace:3', 'origin': 'model_action',
                'action_args': {'content': 'A trial could help, provided loading access stays open.'}}]}})


def test_graph_paraphrase_cannot_pass_as_original_quote():
    report = report_with('Maya said "I support the trial if loading zones are protected." [doc_1]')
    assert any(i['code'] == 'unverified_quotation' and i['blocking'] for i in ReportManager.validate_report_output(report))


def test_section_prompt_example_obeys_the_same_quote_guard_as_output():
    from app.services.report_agent import SECTION_SYSTEM_PROMPT_TEMPLATE
    example = SECTION_SYSTEM_PROMPT_TEMPLATE.split('[Correct Example]', 1)[1].split('[Incorrect Example]', 1)[0]
    assert not any(i['code'] == 'unverified_quotation' for i in ReportManager.validate_report_output(report_with(example)))


def test_actual_blocked_cedarbrook_output_stays_blocked_after_prompt_repair():
    import json
    from pathlib import Path
    captured = json.loads((Path(__file__).parent / 'fixtures/report_grounding/cedarbrook-blocked.json').read_text())
    report = report_with(captured['markdown_content'])
    report.forecast = captured['forecast']
    report.source_grounding = captured['source_grounding']
    failures = [i for i in ReportManager.validate_report_output(report) if i['code'] == 'unverified_quotation']
    assert len(failures) == captured['expected_quote_failures']
    assert all(i['blocking'] for i in failures)


def test_exact_original_and_actual_trace_quotes_pass_with_references():
    report = report_with(f'Original packet: "{SOURCE}" [doc_1]\n\n'
        'Simulated model response: "A trial could help, provided loading access stays open." [twitter:trace:3]')
    assert not any(i.get('blocking') for i in ReportManager.validate_report_output(report))


def test_unknown_document_id_blocks_even_without_a_quotation():
    report = report_with('Attributed source statement. [doc_11, PDF pp. 2–3]')
    assert any(i['code'] == 'unknown_document_citation' and i['blocking'] for i in ReportManager.validate_report_output(report))
    assert not any(i.get('blocking') for i in ReportManager.validate_report_output(report_with('Attributed statement. [doc_1, PDF p. 2]')))


def test_report_packet_prioritizes_openings_and_filled_procedural_anchors():
    from app.services.report_grounding import select_report_sources
    rows = [
        {'document_id':'doc','evidence_id':'a','excerpt':'Unrelated filler.', 'locator':{'chunk_index':1}},
        {'document_id':'doc','evidence_id':'z','excerpt':'THE MOTION IS FOR relief.', 'locator':{'chunk_index':0}},
        {'document_id':'doc','evidence_id':'b','excerpt':'APPROVED HEARING DATE:\n', 'locator':{'chunk_index':2}},
        {'document_id':'doc','evidence_id':'y','excerpt':'APPROVED HEARING DATE: April 1, 2025', 'locator':{'chunk_index':8}},
        {'document_id':'doc','evidence_id':'x','excerpt':'THIS COURT ORDERS the injunction extended to trial.', 'locator':{'chunk_index':9}},
    ]
    cap = sum(len(row['excerpt']) for row in [rows[1],rows[3],rows[4]])
    selected = select_report_sources(rows, {'report_mode':'legal_case'}, maximum=cap)
    assert [r['evidence_id'] for r in selected] == ['z','y','x']
    assert sum(len(r['excerpt']) for r in selected) <= cap
    assert rows[0]['evidence_id'] == 'a'


def test_report_packet_keeps_each_document_opening_before_later_chunks():
    from app.services.report_grounding import select_report_sources
    rows = [
        {'document_id':'a','evidence_id':'first','excerpt':'Opening A', 'locator':{'chunk_index':0}},
        {'document_id':'a','evidence_id':'later','excerpt':'Later A', 'locator':{'chunk_index':1}},
        {'document_id':'b','evidence_id':'other','excerpt':'Opening B', 'locator':{'chunk_index':0}},
    ]
    assert [r['evidence_id'] for r in select_report_sources(rows, {}, maximum=18)] == ['first','other']


def test_legal_forecast_display_keeps_values_without_external_adjustment_instruction():
    from app.services.forecasting import forecast_to_markdown, legal_scenario_limitations
    forecast = {'forecast_mode':'legal_case','probabilities':[{'outcome':'Scenario A','probability':0.465}],
        'limitations':'Treat as scenario estimates, not certainty; add external base rates for operational decisions.'}
    before = deepcopy(forecast)
    rendered = forecast_to_markdown(forecast)
    assert '46.5%' in rendered and 'add external base rates' not in rendered
    assert 'not measured court win probabilities' in rendered
    assert forecast == before
    note = legal_scenario_limitations(forecast['limitations'])
    assert legal_scenario_limitations(note) == note


def test_probability_prose_cannot_disagree_with_structured_forecast():
    report = report_with('The scenario has a 55% probability of support.')
    assert any(i['code'] == 'forecast_probability_mismatch' and i['blocking'] for i in ReportManager.validate_report_output(report))


def test_numerical_outcome_prose_cannot_bypass_authority_with_different_phrasing():
    report = report_with('Estimated support: 55%.')
    assert any(i['code'] == 'forecast_probability_mismatch' and i['blocking'] for i in ReportManager.validate_report_output(report))


def test_apply_forecast_uses_one_frozen_authority_not_generated_prose(monkeypatch):
    frozen = {'status': 'available', 'probabilities': [{'outcome': 'Support', 'probability': .465}]}
    agent = ReportAgent.__new__(ReportAgent)
    agent.simulation_id, agent.simulation_config, agent.report_mode = 'sim_contract', {}, 'prediction'
    agent._forecast_authority = deepcopy(frozen)
    agent._source_grounding = {'report_contract': 'report-grounding-v1', 'status': 'unavailable'}
    def forbidden(*args, **kwargs):
        raise AssertionError('Generated prose must not resynthesize the probability authority')
    monkeypatch.setattr('app.services.report_agent.ForecastSynthesizer.synthesize', forbidden)
    report = report_with('The source describes a proposed trial.')
    agent._apply_forecast_synthesis(report, None)
    assert report.forecast['probabilities'] == frozen['probabilities']
    assert '46.5%' in report.markdown_content


def test_legacy_reports_are_not_given_new_verified_provenance():
    report = report_with('The scenario has a 55% probability of support.')
    report.source_grounding = {}
    assert not any(i['code'] == 'forecast_probability_mismatch' for i in ReportManager.validate_report_output(report))


def test_general_report_packet_filters_original_scope_and_separates_trace_origins(tmp_path):
    import json
    from app.services.report_grounding import build_report_grounding
    scope = {'graph_id': 'graph_contract', 'case_id': 'case_contract', 'case_version_id': 'version_original'}
    class Storage:
        def get_source_chunks(self, **requested):
            assert requested == scope
            return [{**scope, 'uuid': 'e1', 'document_id': 'doc_1', 'data': SOURCE, 'page': 1},
                {**scope, 'uuid': 'e2', 'document_id': 'doc_2', 'data': 'Wrong version', 'case_version_id': 'newer'},
                {**scope, 'uuid': 'e3', 'document_id': 'doc_3', 'data': 'Graph paraphrase', 'origin': 'simulation'}]
    path = tmp_path / 'twitter'
    path.mkdir()
    rows = [{'agent_id': 0, 'action_type': 'CREATE_POST', 'round': 0, 'origin': 'initial_post', 'trace_id': 1, 'action_args': {'content': 'Seed input', 'post_id': 1}},
        {'agent_id': 0, 'action_type': 'CREATE_POST', 'round': 1, 'origin': 'model_action', 'trace_id': 2, 'action_args': {'content': 'Actual model response', 'post_id': 2}}]
    (path / 'actions.jsonl').write_text('\n'.join(json.dumps(row) for row in rows))
    packet = build_report_grounding(Storage(), scope, scope['graph_id'], tmp_path)
    assert [source['excerpt'] for source in packet['original_sources']] == [SOURCE]
    assert packet['original_sources'][0]['source_hash']
    assert packet['simulation_activity']['summary']['model_actions'] == 1
    assert packet['simulation_activity']['actions'][1]['reference'] == 'twitter:trace:2'
    assert packet['digest']


def test_source_scope_failure_is_visible_not_replaced_with_latest_version(tmp_path):
    from app.services.report_grounding import build_report_grounding
    packet = build_report_grounding(None, {}, 'graph_contract', tmp_path)
    assert packet['status'] == 'unavailable' and not packet['original_sources']
    assert 'original_source_scope_or_retrieval_unavailable' in packet['limitations']


def test_short_invented_dialogue_is_rejected():
    report = report_with('Maya said "I oppose this." [doc_1]')
    assert any(i['code'] == 'unverified_quotation' for i in ReportManager.validate_report_output(report))


def test_reference_identity_is_exact_not_a_substring():
    report = report_with(f'Original packet: "{SOURCE}" [doc_10]\n\n'
        'Simulated response: "A trial could help, provided loading access stays open." [twitter:trace:30]')
    assert len([i for i in ReportManager.validate_report_output(report) if i['code'] == 'unverified_quotation']) == 2


def test_existing_forecast_authority_is_bound_before_resume_prompts(monkeypatch):
    agent = ReportAgent.__new__(ReportAgent)
    agent.simulation_id, agent.simulation_config, agent.report_mode = 'sim_contract', {}, 'prediction'
    report = report_with('Existing report')
    def forbidden(*args, **kwargs):
        raise AssertionError('Resume may not derive a replacement probability from current actions')
    monkeypatch.setattr('app.services.report_agent.ForecastSynthesizer.synthesize', forbidden)
    agent._bind_report_contract(report)
    assert agent._frozen_forecast()['probabilities'] == report.forecast['probabilities']
    assert agent._load_source_grounding() == report.source_grounding


def test_interrupted_initial_planning_retains_forecast_authority(tmp_path, monkeypatch):
    from app.config import Config
    monkeypatch.setattr(ReportManager, 'REPORTS_DIR', str(tmp_path))
    monkeypatch.setattr(Config, 'UPLOAD_FOLDER', str(tmp_path))
    agent = ReportAgent.__new__(ReportAgent)
    agent.simulation_id, agent.graph_id, agent.simulation_requirement = 'sim_contract', 'graph_contract', 'fictional test'
    agent.report_mode, agent.report_depth = 'prediction', 'fast'
    agent._forecast_authority = {'status': 'available', 'probabilities': [{'outcome': 'Support', 'probability': .465}]}
    agent._source_grounding = {'report_contract': 'report-grounding-v1', 'status': 'unavailable'}
    agent.report_logger = agent.console_logger = None
    def interrupt(**kwargs):
        saved = ReportManager.get_report('report_interrupted')
        assert saved.forecast['probabilities'][0]['probability'] == .465
        raise RuntimeError('controlled planning interruption')
    agent.plan_outline = interrupt
    result = agent.generate_report('report_interrupted')
    assert result.status == ReportStatus.FAILED
    assert ReportManager.get_report(result.report_id).forecast == agent._forecast_authority


def correction_agent(response):
    from types import SimpleNamespace
    from unittest.mock import Mock
    agent = ReportAgent.__new__(ReportAgent)
    baseline = report_with('')
    agent._source_grounding = deepcopy(baseline.source_grounding)
    agent._forecast_authority = deepcopy(baseline.forecast)
    agent.llm = SimpleNamespace(chat=Mock(return_value=response))
    agent.report_logger = SimpleNamespace(log=Mock())
    return agent


def test_valid_grounded_text_does_not_trigger_correction():
    text = f'Original: "{SOURCE}" [doc_1]'
    agent = correction_agent('must not be used')
    assert agent._repair_grounded_text(text, 'Facts', 1) == text
    agent.llm.chat.assert_not_called()


def test_unverified_quotation_only_is_repaired_deterministically_with_zero_llm_calls():
    bad = 'Original: "Invented quotation." [doc_1]'
    agent = correction_agent('must not be called')
    assert agent._repair_grounded_text(bad, 'Facts', 1) == 'Original: Invented quotation. [doc_1]'
    agent.llm.chat.assert_not_called()
    retained = agent.report_logger.log.call_args_list
    assert len(retained) == 1
    assert retained[0].kwargs['details']['accepted'] is True
    assert retained[0].kwargs['details']['method'] == 'deterministic_dequote'


def test_grounding_correction_uses_findings_and_frozen_authority_once():
    bad = 'Original: "Invented quotation." Estimated 55% support. [doc_1]'
    fixed = f'Original: "{SOURCE}" [doc_1]'
    agent = correction_agent(fixed)
    assert agent._repair_grounded_text(bad, 'Facts', 1) == fixed
    agent.llm.chat.assert_called_once()
    assert agent.llm.chat.call_args.kwargs.get('reasoning_effort') == 'low'
    prompt = agent.llm.chat.call_args.kwargs['messages'][-1]['content']
    import json
    assert json.loads(prompt)['passage'] == bad and 'unverified_quotation' in prompt
    assert 'forecast_probability_mismatch' in prompt
    assert SOURCE in prompt and '0.465' in prompt
    retained = agent.report_logger.log.call_args_list
    assert retained[0].kwargs['details']['content'] == bad
    assert retained[-1].kwargs['details']['content'] == fixed
    assert retained[-1].kwargs['details']['accepted'] is True
    assert agent._forecast_authority == report_with('').forecast


def test_original_quotation_accepts_a_document_citation_with_a_locator():
    from app.services.report_grounding import provenance_issues
    grounding = {'report_contract': 'report-grounding-v1', 'status': 'available',
        'original_sources': [{'document_id': 'doc_1', 'excerpt': SOURCE}]}
    issues = provenance_issues(f'Original: "{SOURCE}" [doc_1, para. 4].', grounding,
        {'status': 'unavailable', 'reason': 'evidence_only'})
    assert not any(issue['blocking'] for issue in issues)


def test_failed_correction_stays_blocked_and_preserves_both_attempts():
    import pytest
    text = 'Original: "Invented quotation." Estimated 55% support. [doc_1]'
    agent = correction_agent(text)
    with pytest.raises(ValueError, match='Grounding correction failed'):
        agent._repair_grounded_text(text, 'Facts', 1)
    agent.llm.chat.assert_called_once()
    retained = agent.report_logger.log.call_args_list
    assert len(retained) == 2
    assert all(row.kwargs['details']['content'] == text for row in retained)
    assert retained[-1].kwargs['details']['accepted'] is False


def test_correction_response_after_stop_cannot_be_adopted(monkeypatch):
    from contextlib import contextmanager
    import pytest
    from app.services.task_execution import OwnershipLost
    active = True
    @contextmanager
    def gate(*args, **kwargs):
        if not active:
            raise OwnershipLost('controlled stop')
        yield
    monkeypatch.setattr('app.services.report_agent.publication_guard', gate, raising=False)
    agent = correction_agent(f'Original: "{SOURCE}" [doc_1]')
    def stop_during_call(**kwargs):
        nonlocal active
        active = False
        return f'Original: "{SOURCE}" [doc_1]'
    agent.llm.chat.side_effect = stop_during_call
    with pytest.raises(OwnershipLost, match='controlled stop'):
        agent._repair_grounded_text('Estimated 55% support. [doc_1]', 'Facts', 1)
    assert agent.report_logger.log.call_count == 1


@pytest.mark.parametrize('quote_line', ['>Invented statement here.', '   > Invented statement here.'])
def test_block_quotation_forms_without_a_space_are_checked(quote_line):
    from app.services.report_grounding import provenance_issues
    from app.services.report_grounding import CONTRACT
    grounding = {'report_contract': CONTRACT, 'status': 'available',
                 'original_sources': [{'document_id': 'doc_1', 'excerpt': SOURCE}]}
    issues = provenance_issues(f'Summary line [doc_1].\n{quote_line}', grounding, {'status': 'unavailable'})
    assert 'unverified_quotation' in [issue['code'] for issue in issues]


@pytest.mark.parametrize('authority_sources', [
    [],
    [{'document_id': 'doc_authority', 'excerpt': 'The applicant bears the burden.'}],
])
def test_fidelity_review_runs_without_original_sources(monkeypatch, authority_sources):
    from types import SimpleNamespace
    from app.services import source_fidelity
    agent = ReportAgent.__new__(ReportAgent)
    agent.report_mode, agent.report_logger = 'legal_case', None
    agent._load_source_grounding = lambda: {'status': 'available', 'original_sources': [],
        'authority_sources': authority_sources}
    agent._frozen_forecast = lambda: {'status': 'unavailable', 'reason': 'evidence_only'}
    reviewed = []
    monkeypatch.setattr(source_fidelity, 'source_fidelity_issues',
                        lambda llm, content, grounding, callback=None: reviewed.append(content) or [])
    agent.llm = SimpleNamespace()
    agent._repair_grounded_text('The respondent bears the burden.', 'Law', 0)
    assert reviewed == ['The respondent bears the burden.']


@pytest.mark.parametrize(('line', 'verified'), [
    ('> Alice [never] approved payment. [doc_1]', False),
    ('> “Alice approved payment.” [doc_1]', True),
    ('> Dana repeated "payment approved" yesterday. [doc_1]', False),
    ('> Alice said "payment approved" [as recorded]. [doc_1, para. 4]', True),
])
def test_blockquote_checks_the_complete_passage(line, verified):
    from app.services.report_grounding import CONTRACT, provenance_issues
    grounding = {'report_contract': CONTRACT, 'status': 'available', 'original_sources': [
        {'document_id': 'doc_1', 'excerpt': 'Alice approved payment. Alice said "payment approved" [as recorded].'},
    ]}
    issues = provenance_issues(line, grounding, {'status': 'unavailable'})
    assert [issue['code'] for issue in issues] == ([] if verified else ['unverified_quotation'])
