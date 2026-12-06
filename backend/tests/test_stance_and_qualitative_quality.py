"""Regression tests for stance grounding, qualitative-only reports, zero-section guard, and fake tool_result stripping."""

from copy import deepcopy
from unittest.mock import patch
import pytest

from app.services.stance import infer_stance
from app.services.simulation_config_generator import SimulationConfigGenerator
from app.services.forecasting import is_qualitative_only_requirement
from app.services.report_agent import Report, ReportAgent, ReportManager, ReportOutline, ReportSection, ReportStatus
from test_evidence_quality_faults import root_admission  # noqa: F401


class FakeEntity:
    def __init__(self, name, attributes=None, related_edges=None, etype="Person", summary="", uuid="u1"):
        self.name = name
        self.attributes = attributes or {}
        self.related_edges = related_edges or []
        self._etype = etype
        self.summary = summary
        self.uuid = uuid

    def get_entity_type(self):
        return self._etype


def test_stance_ignores_commercial_and_substring_false_positives():
    target = {"question": "How will buyers react to Project SpinLock's $40,000 crowdfunding campaign?"}
    entity = FakeEntity(
        "Jordan Park",
        related_edges=[
            {"edge_name": "REVIEWS", "fact": "Jordan Park is an early Kickstarter backer who checks customer support and USB-C support.", "direction": "outgoing"},
            {"edge_name": "DISCUSSES", "fact": "Mentioned product benefits, award-winning ergonomics, and the $40,000 funding goal.", "direction": "outgoing"},
            {"edge_name": "FUNDS", "fact": "Target crowdfunding campaign seeks $40,000 from 5,000 backers.", "direction": "outgoing"},
        ],
    )
    result = infer_stance(entity, target)
    assert result["stance"] == "neutral"
    assert result["sentiment_bias"] == 0.0


def test_stance_ignores_unrelated_historical_lexical_edge_when_target_given():
    target = {"question": "How will customers respond to the SpinLock smart lock price increase?"}
    entity = FakeEntity(
        "Alex Rivera",
        related_edges=[
            {"edge_name": "MENTIONED_IN", "fact": "Alex Rivera previously endorsed a municipal solar rebate.", "direction": "outgoing"},
        ],
    )
    result = infer_stance(entity, target)
    assert result["stance"] == "neutral"
    assert result["sentiment_bias"] == 0.0


def test_simulation_config_strips_llm_invented_stance_without_graph_evidence():
    gen = object.__new__(SimulationConfigGenerator)
    gen.AGENT_SUMMARY_LENGTH = 300
    gen._call_llm_with_retry = lambda prompt, system_prompt: {
        "agent_configs": [
            {
                "agent_id": 0,
                "activity_level": 0.6,
                "posts_per_hour": 0.4,
                "comments_per_hour": 0.8,
                "active_hours": [9, 10, 11],
                "response_delay_min": 10,
                "response_delay_max": 30,
                "sentiment_bias": 0.75,
                "stance": "supportive",
                "influence_weight": 1.5,
            },
            {
                "agent_id": 1,
                "activity_level": 0.5,
                "posts_per_hour": 0.3,
                "comments_per_hour": 0.6,
                "active_hours": [9, 10, 11],
                "response_delay_min": 10,
                "response_delay_max": 30,
                "sentiment_bias": -0.6,
                "stance": "opposing",
                "influence_weight": 1.2,
            },
            {
                "agent_id": 2,
                "activity_level": 0.4,
                "posts_per_hour": 0.2,
                "comments_per_hour": 0.4,
                "active_hours": [9, 10, 11],
                "response_delay_min": 10,
                "response_delay_max": 30,
                "sentiment_bias": 0.3,
                "stance": "observer",
                "influence_weight": 1.0,
            },
        ]
    }
    entities = [
        FakeEntity("Casey", etype="Reviewer", summary="Hardware reviewer", uuid="e0"),
        FakeEntity("Taylor", etype="Buyer", summary="Crowdfunding shopper", uuid="e1"),
        FakeEntity("Morgan", etype="Analyst", summary="Industry watcher", uuid="e2"),
    ]
    configs = gen._generate_agent_configs_batch(
        context="Project SpinLock brief",
        entities=entities,
        start_idx=0,
        simulation_requirement="Qualitative-only assessment of buyer reactions to Project SpinLock.",
        forecast_settings={"forecast_mode": "general", "prediction_target": {"question": "How will buyers react?"}},
    )

    assert configs[0].stance == "neutral"
    assert configs[0].sentiment_bias == 0.0
    assert configs[0].stance_rationale == ""
    assert configs[1].stance == "neutral"
    assert configs[1].sentiment_bias == 0.0
    assert configs[2].stance == "observer"
    assert configs[2].sentiment_bias == 0.0


@pytest.mark.parametrize("text,expected", [
    ("Provide a qualitative-only assessment of buyer objections to Project SpinLock.", True),
    ("Qualitative only analysis of reactions; no forecast percentages.", True),
    ("Explore stakeholder concerns without numerical probabilities or percentages.", True),
    ("Do not generate probabilities; focus on arguments and risks.", True),
    ("Explore qualitative and quantitative adoption outcomes for Project SpinLock.", False),
    ("Forecast whether the pricing change succeeds over 30 days.", False),
])
def test_is_qualitative_only_requirement(text, expected):
    assert is_qualitative_only_requirement(text) is expected


def test_report_agent_honors_qualitative_only_requirement_without_generic_percentages(tmp_path, monkeypatch):
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(tmp_path))
    agent = object.__new__(ReportAgent)
    agent.simulation_id = "sim_qual"
    agent.graph_id = "graph_qual"
    agent.simulation_requirement = "Qualitative-only assessment of Project SpinLock buyer reactions; no probabilities."
    agent.simulation_config = {}
    agent.report_mode = "prediction"
    agent.report_depth = "standard"
    agent.evidence_only = is_qualitative_only_requirement(agent.simulation_requirement)
    agent._source_grounding = {"report_contract": "report-grounding-v1"}
    agent._load_source_grounding = lambda: deepcopy(agent._source_grounding)

    report = Report(
        report_id="report_qual",
        simulation_id="sim_qual",
        graph_id="graph_qual",
        simulation_requirement=agent.simulation_requirement,
        status=ReportStatus.PENDING,
        evidence_only=agent.evidence_only,
    )
    with patch("app.services.report_agent.ForecastSynthesizer", side_effect=AssertionError("forecast should not run")):
        agent._bind_report_contract(report)
        agent._apply_forecast_synthesis(report, None)

    assert report.evidence_only is True
    assert report.forecast["reason"] == "evidence_only"
    assert report.forecast["probabilities"] == []
    assert "Forecast Probability Summary" not in (report.markdown_content or "")


def test_plan_outline_falls_back_when_llm_returns_zero_sections():
    agent = object.__new__(ReportAgent)
    agent.simulation_id = "sim_empty"
    agent.graph_id = "graph_empty"
    agent.simulation_requirement = "Analyze launch feedback."
    agent.simulation_config = {}
    agent.report_mode = "prediction"
    agent.report_depth = "standard"
    agent.evidence_only = False
    agent._economy_evidence_ledger = []
    agent._economy_evidence_cards = []
    agent._economy_evidence_warning = None
    agent._source_grounding = {"report_contract": "report-grounding-v1", "status": "available", "original_sources": []}
    agent._load_source_grounding = lambda: deepcopy(agent._source_grounding)
    agent._source_grounding_prompt = lambda: ""
    agent._prefetch_economy_evidence = lambda: ""
    agent._report_mode_guidance = lambda: ""
    agent.graph_tools = type("StubTools", (), {
        "get_simulation_context": lambda self, **kwargs: {
            "graph_statistics": {"total_nodes": 3, "total_edges": 2, "entity_types": {"Person": 3}},
            "total_entities": 3,
            "related_facts": [],
        }
    })()
    agent.llm = type("StubLLM", (), {
        "chat_json": lambda self, **kwargs: {"title": "Empty", "summary": "None", "sections": []}
    })()

    outline = agent.plan_outline()
    assert len(outline.sections) >= 2


def test_strip_fake_tool_results_handles_all_malformed_variants():
    text = (
        "Checking evidence.\n"
        '<tool_call>{"name": "quick_search", "parameters": {"query": "price"}}</tool_call>\n'
        '<tool_result name="fake">fabricated quote</tool_result>\n'
        "Keeping real text.\n"
        "<TOOL_RESULT>hidden_outer <tool_result>hidden_inner</tool_result> hidden_tail</TOOL_RESULT>\n"
        "After block.\n"
        "</tool_result>\n"
        "<tool_result attr='unclosed'>trailing fake output"
    )
    cleaned = ReportAgent._strip_fake_tool_results(text)
    assert "Checking evidence." in cleaned
    assert '<tool_call>{"name": "quick_search", "parameters": {"query": "price"}}</tool_call>' in cleaned
    assert "Keeping real text." in cleaned
    assert "After block." in cleaned
    assert "fabricated quote" not in cleaned
    assert "hidden_outer" not in cleaned
    assert "hidden_inner" not in cleaned
    assert "hidden_tail" not in cleaned
    assert "trailing fake output" not in cleaned
    assert "tool_result" not in cleaned.lower()


def test_validate_report_output_blocks_surviving_tool_result_tag():
    report = Report(
        report_id="report_tr",
        simulation_id="sim_tr",
        graph_id="graph_tr",
        simulation_requirement="Test",
        status=ReportStatus.NEEDS_REVIEW,
        markdown_content="## Analysis\n\n<tool_result>fake result</tool_result>\n",
        source_grounding={"report_contract": "report-grounding-v1", "status": "available", "original_sources": []},
        forecast={"status": "unavailable", "reason": "evidence_only", "probabilities": []},
    )
    issues = ReportManager.validate_report_output(report)
    assert any(i["code"] == "raw_tool_result" and i["blocking"] for i in issues)


def test_report_generate_api_auto_enables_evidence_only_for_qualitative_only_requirement(root_admission, monkeypatch):
    from app.api import report as report_api
    app, db, dispatched = root_admission
    monkeypatch.setattr(
        report_api,
        "load_simulation_config",
        lambda sim_id: {"simulation_requirement": "Qualitative-only review; no probabilities or percentages."},
    )
    client = app.test_client()
    response = client.post("/api/report/generate", json={"simulation_id": "sim_root", "request_key": "qual-auto-1"})
    assert response.status_code == 200
    report_id = response.json["data"]["report_id"]
    fetched = client.get(f"/api/report/{report_id}")
    assert fetched.json["data"]["evidence_only"] is True


def test_react_section_writer_strips_fabricated_tool_result_from_history_and_output():
    seen_messages = []
    replies = iter([
        'Searching.<tool_call>{"name": "quick_search", "parameters": {"query": "price"}}</tool_call>'
        '<tool_result>FAKE_FABRICATED_RESULT</tool_result>',
        'Final Answer:\nGrounded section text.<tool_result>FAKE_TRAILING_RESULT</tool_result>',
    ])

    class FakeLLM:
        def chat(self, messages, **kwargs):
            seen_messages.append(deepcopy(messages))
            return next(replies)

    agent = object.__new__(ReportAgent)
    agent.llm = FakeLLM()
    agent.report_logger = None
    agent.console_logger = None
    agent.simulation_id = "sim_tr"
    agent.graph_id = "graph_tr"
    agent.simulation_requirement = "Analyze launch"
    agent.simulation_config = {}
    agent.report_mode = "prediction"
    agent.report_depth = "fast"
    agent.evidence_only = True
    agent.disable_interviews = True
    agent.strict_antirepetition = False
    agent.tools = {"quick_search": {}}
    agent._last_tool_evidence = []
    agent._economy_evidence_ledger = []
    agent._economy_evidence_cards = []
    agent._economy_evidence_warning = None
    agent._source_grounding = {"report_contract": "report-grounding-v1", "status": "available", "original_sources": []}
    agent._load_source_grounding = lambda: deepcopy(agent._source_grounding)
    agent._source_grounding_prompt = lambda: ""
    agent._prefetch_economy_evidence = lambda: ""
    agent._report_mode_guidance = lambda: ""
    agent._get_tools_description = lambda: "quick_search"
    agent._execute_tool = lambda name, params, report_context=None: "REAL_TOOL_OUTPUT"
    agent._repair_grounded_text = lambda text, *args, **kwargs: text

    section = ReportSection(title="Pricing Risks", description="Check buyer reactions")
    outline = ReportOutline(title="Report", summary="Summary", sections=[section])
    output = agent._generate_section_react(section=section, outline=outline, previous_sections=[], section_index=1)

    assert "Grounded section text." in output
    assert "FAKE_TRAILING_RESULT" not in output
    assert "tool_result" not in output.lower()
    assistant_turns = [m["content"] for m in seen_messages[1] if m["role"] == "assistant"]
    assert assistant_turns and "FAKE_FABRICATED_RESULT" not in assistant_turns[0]


@pytest.mark.parametrize(
    "fact",
    [
        "Governor Kathy Hochul supports advancing the $12 peak toll, citing $550M in net revenue.",
        "The Riders Coalition is supportive of the $12 peak toll to fund subway signals.",
        "Civic leaders back advancing the $12 peak toll before 2028.",
        "Transit advocates support a $12 peak toll for downtown congestion relief.",
    ],
)
def test_stance_matches_policy_action_gerunds_and_supportive_phrases(fact):
    target = {"question": "Will the $12 peak toll survive stakeholder pushback?"}
    entity = FakeEntity(
        "Kathy Hochul",
        related_edges=[{"edge_name": "COMMENTS_ON", "fact": fact, "direction": "outgoing"}],
    )
    result = infer_stance(entity, target)
    assert result["stance"] == "supportive"
    assert result["sentiment_bias"] > 0


def test_stance_ignores_incoming_edges_on_target_entity():
    target = {"question": "How will stakeholders react to the $12 peak toll?"}
    mta = FakeEntity(
        "MTA",
        etype="TransitAgency",
        related_edges=[
            {
                "edge_name": "COMMENTS_ON",
                "fact": "The NJ Commuter Alliance opposes the $12 peak toll.",
                "direction": "incoming",
            },
            {
                "edge_name": "OPPOSES",
                "fact": "Commercial Delivery opposes the $12 peak toll.",
                "direction": "incoming",
            },
            {
                "edge_name": "COMMENTS_ON",
                "fact": "Governor Kathy Hochul supports advancing the $12 peak toll.",
                "direction": "incoming",
            },
        ],
    )
    result = infer_stance(mta, target)
    assert result["stance"] == "neutral"
    assert result["sentiment_bias"] == 0.0
    assert result["rationale"] == ""
