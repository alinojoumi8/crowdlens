"""PR #64 regression tests: tiered reasoning effort, native tool_use preservation,
parallel single-shot reporting, 0-LLM de-quoting, trace-cited percentages, and
active workflow execution clock.
"""

from __future__ import annotations

import json
import threading
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from app.config import Config
from app.services.graph_tools import InsightForgeResult, PanoramaResult
from app.services.report_agent import (
    Report,
    ReportAgent,
    ReportManager,
    ReportOutline,
    ReportSection,
    ReportStatus,
)
from app.services.report_grounding import CONTRACT, provenance_issues
from app.services.workflow_execution import (
    WorkflowHalt,
    WorkflowLedger,
    current_scope,
    execution_scope,
    transport_attempt,
)
from app.utils.llm_client import LLMClient
from app.utils.model_limits import anthropic_output_settings, normalize_reasoning_effort
from scripts.llm_provider_adapter import AnthropicMessagesModel


# ---------------------------------------------------------------------------
# P0-1: Tiered MiniMax / Anthropic reasoning effort
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("effort", "expected_floor", "expected_effort"),
    [
        (None, 8192, "low"),
        ("low", 8192, "low"),
        ("medium", 16384, "medium"),
        ("high", 32768, "high"),
        ("MEDIUM", 16384, "medium"),
        ("invalid", 8192, "low"),
    ],
)
def test_anthropic_output_settings_tiers(effort, expected_floor, expected_effort):
    settings = anthropic_output_settings("MiniMax-M3.1-Flash-Preview", 2048, effort=effort)
    assert settings == {
        "max_tokens": expected_floor,
        "output_config": {"effort": expected_effort},
    }
    assert normalize_reasoning_effort(effort) == expected_effort


def test_anthropic_output_settings_preserves_higher_budget_and_non_reasoning_models():
    assert anthropic_output_settings("MiniMax-M3.1-Flash", 40000, effort="low") == {
        "max_tokens": 40000,
        "output_config": {"effort": "low"},
    }
    assert anthropic_output_settings("MiniMax-M3", 2048, effort="high") == {"max_tokens": 2048}


def test_llm_client_and_adapter_wire_reasoning_effort(monkeypatch):
    posted_bodies = []

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "stop_reason": "end_turn",
                "model": "MiniMax-M3.1-Flash-Preview",
                "usage": {"input_tokens": 10, "output_tokens": 5},
                "content": [{"type": "text", "text": '{"ok": true}'}],
            }

    def fake_post(url, headers, json, timeout):
        posted_bodies.append(deepcopy(json))
        return FakeResp()

    monkeypatch.setattr(requests, "post", fake_post)
    client = LLMClient(
        api_key="test-key",
        base_url="https://api.minimax.io/anthropic",
        model="MiniMax-M3.1-Flash-Preview",
    )

    client.chat([{"role": "user", "content": "hi"}], max_tokens=1024)
    assert posted_bodies[-1]["max_tokens"] == 8192
    assert posted_bodies[-1]["output_config"] == {"effort": "low"}

    client.chat_json([{"role": "user", "content": "hi"}], max_tokens=1024, reasoning_effort="medium")
    assert posted_bodies[-1]["max_tokens"] == 16384
    assert posted_bodies[-1]["output_config"] == {"effort": "medium"}

    client.chat([{"role": "user", "content": "hi"}], max_tokens=1024, reasoning_effort="high")
    assert posted_bodies[-1]["max_tokens"] == 32768
    assert posted_bodies[-1]["output_config"] == {"effort": "high"}

    adapter_default = AnthropicMessagesModel(
        model_type="MiniMax-M3.1-Flash-Preview",
        api_key="test-key",
        url="https://api.minimax.io/anthropic",
    )
    adapter_default.run([{"role": "user", "content": "turn"}])
    assert posted_bodies[-1]["max_tokens"] == 8192
    assert posted_bodies[-1]["output_config"] == {"effort": "low"}

    adapter_med = AnthropicMessagesModel(
        model_type="MiniMax-M3.1-Flash-Preview",
        api_key="test-key",
        url="https://api.minimax.io/anthropic",
        model_config_dict={"reasoning_effort": "medium"},
    )
    adapter_med.run([{"role": "user", "content": "turn"}])
    assert posted_bodies[-1]["max_tokens"] == 16384
    assert posted_bodies[-1]["output_config"] == {"effort": "medium"}


# ---------------------------------------------------------------------------
# P0-3a: MiniMax / Anthropic native tool_use preservation
# ---------------------------------------------------------------------------


def test_chat_anthropic_preserves_native_tool_use_blocks_and_parses_in_report_agent(monkeypatch):
    payloads = iter(
        [
            {
                "stop_reason": "tool_use",
                "content": [
                    {"type": "thinking", "thinking": "internal"},
                    {"type": "text", "text": "I'll check the graph."},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "quick_search",
                        "input": {"query": "congestion toll", "limit": 5},
                    },
                ],
            },
            {
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_2",
                        "name": "panorama_search",
                        "input": '{"query": "suburban rail"}',
                    },
                ],
            },
        ]
    )

    class FakeResp:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    monkeypatch.setattr(requests, "post", lambda *a, **kw: FakeResp(next(payloads)))
    client = LLMClient(
        api_key="test-key",
        base_url="https://api.minimax.io/anthropic",
        model="MiniMax-M3.1-Flash-Preview",
    )

    first = client.chat([{"role": "user", "content": "Search"}])
    assert "I'll check the graph." in first
    assert "<tool_call>" in first and "</tool_call>" in first

    agent = ReportAgent.__new__(ReportAgent)
    parsed_first = agent._parse_tool_calls(first)
    assert parsed_first == [
        {"name": "quick_search", "parameters": {"query": "congestion toll", "limit": 5}}
    ]

    # Tool-use-only response without text blocks must not raise EmptyLLMResponseError.
    second = client.chat([{"role": "user", "content": "Search again"}])
    parsed_second = agent._parse_tool_calls(second)
    assert parsed_second == [
        {"name": "panorama_search", "parameters": {"query": "suburban rail"}}
    ]


# ---------------------------------------------------------------------------
# P0-3b: Pre-fetched single-shot writing + parallel sections + contextvars
# ---------------------------------------------------------------------------


class _FakeGraphTools:
    def __init__(self, *, total_nodes=8, total_edges=12):
        self.total_nodes = total_nodes
        self.total_edges = total_edges
        self.panorama_calls = 0
        self.insight_calls = []
        self.storage = SimpleNamespace(get_source_chunks=lambda **kw: [])

    def get_simulation_context(self, **_kwargs):
        return {
            "graph_statistics": {
                "total_nodes": self.total_nodes,
                "total_edges": self.total_edges,
                "entity_types": {"Organization": self.total_nodes},
            },
            "total_entities": self.total_nodes,
            "related_facts": ["MTA proposed a peak congestion toll."],
        }

    def get_graph_statistics(self, _graph_id):
        return {"total_nodes": self.total_nodes, "total_edges": self.total_edges}

    def panorama_search(self, graph_id, query, include_expired=True):
        self.panorama_calls += 1
        return PanoramaResult(
            query=query,
            active_facts=["MTA proposed a peak toll to fund subway upgrades."],
            total_nodes=self.total_nodes,
            total_edges=self.total_edges,
            active_count=1,
        )

    def insight_forge(
        self,
        graph_id,
        query,
        simulation_requirement,
        report_context="",
        max_sub_queries=5,
        use_llm_decomposition=True,
    ):
        self.insight_calls.append(
            {"use_llm_decomposition": use_llm_decomposition, "max_sub_queries": max_sub_queries}
        )
        return InsightForgeResult(
            query=query,
            simulation_requirement=simulation_requirement,
            sub_queries=[query],
            semantic_facts=["Commuter groups raised concerns about crossing fees."],
            evidence=[
                {
                    "fact": "Commuter groups raised concerns about crossing fees.",
                    "source_evidence": [
                        {
                            "evidence_id": "ev_1",
                            "document_id": "doc_1",
                            "excerpt": "Commuter groups raised concerns about crossing fees.",
                            "locator": {"chunk_index": 0},
                        }
                    ],
                }
            ],
            total_facts=1,
            total_entities=2,
            total_relationships=1,
        )


def _setup_report_env(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setattr(Config, "JEV_EVIDENCE_MODE", "off")


def test_parallel_single_shot_generate_and_resume_with_contextvars(tmp_path, monkeypatch):
    _setup_report_env(tmp_path, monkeypatch)
    ledger = WorkflowLedger(tmp_path / "control.sqlite")
    wid = ledger.authorize(
        request_key="pr64-parallel",
        provider="synthetic",
        model="MiniMax-M3.1-Flash-Preview",
        base_url="http://127.0.0.1:1/anthropic",
        input_description="synthetic fixture",
        max_requests=20,
        max_seconds=300,
        confirmed=True,
    )["workflow_id"]

    barrier = threading.Barrier(4, timeout=5.0)
    efforts_seen = []
    prompt_lock = threading.Lock()
    section_prompts = []

    class ParallelFakeLLM:
        def chat_json(self, messages, **kwargs):
            with prompt_lock:
                efforts_seen.append(("outline", kwargs.get("reasoning_effort")))
            with transport_attempt("MiniMax-M3.1-Flash-Preview", "http://127.0.0.1:1/anthropic") as receipt:
                receipt["http_status"] = 200
                receipt["usage"] = {"input_tokens": 10, "output_tokens": 5}
            return {
                "title": "Congestion Pricing Review",
                "summary": "Attributed summary of stakeholder positions.",
                "sections": [
                    {"title": f"Section {idx}", "description": f"Analyze angle {idx}."}
                    for idx in range(1, 5)
                ],
            }

        def chat(self, messages, **kwargs):
            # Prove workflow execution_scope propagated into every worker thread.
            assert current_scope() is not None
            assert current_scope().workflow_id == wid
            # Prove all 4 sections run concurrently on worker threads.
            barrier.wait()
            with prompt_lock:
                efforts_seen.append(("section", kwargs.get("reasoning_effort")))
                section_prompts.append(messages[-1]["content"])
            with transport_attempt("MiniMax-M3.1-Flash-Preview", "http://127.0.0.1:1/anthropic") as receipt:
                receipt["http_status"] = 200
                receipt["usage"] = {"input_tokens": 20, "output_tokens": 10}
            user_text = messages[-1]["content"]
            for idx in range(1, 5):
                if f"Write Section: Section {idx}" in user_text:
                    return f"Attributed findings for angle {idx} based on pre-fetched evidence."
            return "Attributed findings."

    tools = _FakeGraphTools(total_nodes=12, total_edges=20)
    agent = ReportAgent(
        graph_id="graph_fast",
        simulation_id="sim_fast",
        simulation_requirement="Evaluate stakeholder reactions to peak tolling.",
        llm_client=ParallelFakeLLM(),
        graph_tools=tools,
        report_depth="fast",
        evidence_only=True,
    )
    agent._source_grounding = {
        "report_contract": CONTRACT,
        "status": "available",
        "original_sources": [{"document_id": "doc_1", "excerpt": "Commuter groups raised concerns."}],
        "simulation_activity": {"summary": {}, "actions": []},
        "limitations": [],
    }

    with execution_scope(ledger, wid, "report"):
        report = agent.generate_report(report_id="report_parallel_1")

    assert report.status in {ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW}
    # Pre-fetched ONCE upfront across all 4 sections (never repeated per section).
    assert tools.panorama_calls == 1
    assert tools.insight_calls == [{"use_llm_decomposition": False, "max_sub_queries": 1}]
    # Exactly 1 outline + 4 single-shot section calls = 5 admitted workflow requests.
    assert ledger.status(wid)["admitted"] == 5
    # Outline and non-deep sections use reasoning_effort="medium".
    assert ("outline", "medium") in efforts_seen
    assert efforts_seen.count(("section", "medium")) == 4
    # Pre-fetched graph facts injected into every section prompt.
    assert len(section_prompts) == 4
    assert all("Pre-fetched Graph Evidence" in p for p in section_prompts)
    # Deterministic section ordering on disk and in assembled markdown.
    saved = ReportManager.get_generated_sections("report_parallel_1")
    assert [item["section_index"] for item in saved] == [1, 2, 3, 4]
    positions = [report.markdown_content.index(f"## Section {idx}") for idx in range(1, 5)]
    assert positions == sorted(positions)
    # Evidence cards populated from prefetched results on each section.
    assert all(section.evidence_cards for section in report.outline.sections)

    # Verify resume_report also parallelizes multiple remaining sections cleanly.
    resume_barrier = threading.Barrier(2, timeout=5.0)
    resumed_calls = []

    class ResumeFakeLLM:
        def chat(self, messages, **kwargs):
            assert current_scope() is not None
            resume_barrier.wait()
            with prompt_lock:
                resumed_calls.append(messages[-1]["content"])
            return "Resumed attributed analysis."

    partial = Report(
        report_id="report_parallel_resume",
        simulation_id="sim_fast",
        graph_id="graph_fast",
        simulation_requirement="Evaluate stakeholder reactions.",
        status=ReportStatus.INTERRUPTED,
        report_depth="fast",
        evidence_only=True,
        outline=ReportOutline(
            title="Resume Report",
            summary="Attributed summary.",
            sections=[
                ReportSection(title="Sec 1", content="Already completed section."),
                ReportSection(title="Sec 2"),
                ReportSection(title="Sec 3"),
            ],
        ),
        source_grounding=deepcopy(agent._source_grounding),
    )
    ReportManager.save_report(partial)
    ReportManager.save_section(partial.report_id, 1, partial.outline.sections[0])

    resume_tools = _FakeGraphTools(total_nodes=10, total_edges=15)
    resume_agent = ReportAgent(
        graph_id="graph_fast",
        simulation_id="sim_fast",
        simulation_requirement="Evaluate stakeholder reactions.",
        llm_client=ResumeFakeLLM(),
        graph_tools=resume_tools,
        report_depth="fast",
        evidence_only=True,
    )
    with execution_scope(ledger, wid, "report"):
        resumed = resume_agent.resume_report(partial)

    assert resumed.status in {ReportStatus.COMPLETED, ReportStatus.NEEDS_REVIEW}
    assert len(resumed_calls) == 2
    assert resume_tools.panorama_calls == 1
    assert len(resume_tools.insight_calls) == 1
    assert [s["section_index"] for s in ReportManager.get_generated_sections(partial.report_id)] == [1, 2, 3]


def test_parallel_report_propagates_workflow_halt(tmp_path, monkeypatch):
    _setup_report_env(tmp_path, monkeypatch)
    ledger = WorkflowLedger(tmp_path / "halt.sqlite")
    wid = ledger.authorize(
        request_key="pr64-halt",
        provider="synthetic",
        model="synthetic",
        base_url="http://127.0.0.1:1/anthropic",
        input_description="synthetic fixture",
        max_requests=2,
        max_seconds=300,
        confirmed=True,
    )["workflow_id"]

    class HaltingLLM:
        def chat_json(self, messages, **kwargs):
            with transport_attempt("synthetic", "http://127.0.0.1:1/anthropic") as receipt:
                receipt["http_status"] = 200
            return {
                "title": "Halt Test",
                "summary": "Summary.",
                "sections": [
                    {"title": "Section 1", "description": "One"},
                    {"title": "Section 2", "description": "Two"},
                    {"title": "Section 3", "description": "Three"},
                ],
            }

        def chat(self, messages, **kwargs):
            with transport_attempt("synthetic", "http://127.0.0.1:1/anthropic") as receipt:
                receipt["http_status"] = 200
            return "Completed section prose."

    agent = ReportAgent(
        graph_id="g_halt",
        simulation_id="s_halt",
        simulation_requirement="Test halt propagation.",
        llm_client=HaltingLLM(),
        graph_tools=_FakeGraphTools(),
        report_depth="fast",
        evidence_only=True,
    )
    agent._source_grounding = {
        "report_contract": CONTRACT,
        "status": "available",
        "original_sources": [],
        "simulation_activity": {"summary": {}, "actions": []},
        "limitations": [],
    }

    with execution_scope(ledger, wid, "report"):
        with pytest.raises(WorkflowHalt, match="request_limit"):
            agent.generate_report(report_id="report_halt_1")


def test_single_shot_eligibility_and_deep_effort_routing():
    small_tools = _FakeGraphTools(total_nodes=40, total_edges=80)
    large_tools = _FakeGraphTools(total_nodes=41, total_edges=81)
    dummy_llm = SimpleNamespace()

    fast_large = ReportAgent("g", "s", "req", llm_client=dummy_llm, graph_tools=large_tools, report_depth="fast")
    assert fast_large._should_use_single_shot() is True
    assert fast_large._section_reasoning_effort() == "medium"

    ev_large = ReportAgent("g", "s", "req", llm_client=dummy_llm, graph_tools=large_tools, evidence_only=True)
    assert ev_large._should_use_single_shot() is True
    assert ev_large._section_reasoning_effort() == "medium"

    std_small = ReportAgent("g", "s", "req", llm_client=dummy_llm, graph_tools=small_tools, report_depth="standard")
    assert std_small._should_use_single_shot() is True
    assert std_small._section_reasoning_effort() == "medium"

    std_large = ReportAgent("g", "s", "req", llm_client=dummy_llm, graph_tools=large_tools, report_depth="standard")
    assert std_large._should_use_single_shot() is False
    assert std_large._section_reasoning_effort() == "medium"

    deep_small = ReportAgent("g", "s", "req", llm_client=dummy_llm, graph_tools=small_tools, report_depth="deep")
    assert deep_small._should_use_single_shot() is False
    assert deep_small._section_reasoning_effort() == "high"


# ---------------------------------------------------------------------------
# P0-3b: Trace-cited percentage acceptance & 0-LLM deterministic de-quoting
# ---------------------------------------------------------------------------


def test_trace_cited_percentage_accepted_for_model_action_only():
    grounding = {
        "report_contract": CONTRACT,
        "status": "available",
        "original_sources": [{"document_id": "doc_1", "excerpt": "Subway signal upgrades are planned."}],
        "simulation_activity": {
            "actions": [
                {
                    "reference": "twitter:trace:7",
                    "origin": "model_action",
                    "action_args": {"content": "Congestion fell 12.5% after peak pricing began."},
                },
                {
                    "reference": "twitter:trace:8",
                    "origin": "initial_post",
                    "action_args": {"content": "Seeded prompt mentioning 40% reduction."},
                },
            ]
        },
    }
    forecast = {"status": "unavailable", "reason": "evidence_only", "probabilities": []}

    # Cited model_action percentage in same paragraph passes.
    ok_issues = provenance_issues(
        "A simulated participant noted congestion fell 12.5% under peak pricing. [twitter:trace:7]",
        grounding,
        forecast,
    )
    assert not any(i.get("blocking") for i in ok_issues)

    # Unverified / invented percentage even with trace citation stays blocked.
    bad_invented = provenance_issues(
        "There is a 75% chance of repeal according to the feed. [twitter:trace:7]",
        grounding,
        forecast,
    )
    assert any(i["code"] == "forecast_probability_mismatch" and i["blocking"] for i in bad_invented)

    # Non-model_action (initial_post) trace percentage stays blocked.
    bad_seed = provenance_issues(
        "The opening post cited a 40% reduction. [twitter:trace:8]",
        grounding,
        forecast,
    )
    assert any(i["code"] == "forecast_probability_mismatch" and i["blocking"] for i in bad_seed)

    # Uncited percentage in a separate paragraph stays blocked.
    bad_other_para = provenance_issues(
        "The participant posted an update. [twitter:trace:7]\n\nCongestion fell 12.5% overall.",
        grounding,
        forecast,
    )
    assert any(i["code"] == "forecast_probability_mismatch" and i["blocking"] for i in bad_other_para)


def test_zero_llm_deterministic_dequoting_handles_curly_straight_and_blockquotes():
    agent = ReportAgent.__new__(ReportAgent)
    agent.report_mode = "prediction"
    agent._source_grounding = {
        "report_contract": CONTRACT,
        "status": "available",
        "original_sources": [{"document_id": "doc_1", "excerpt": "Suburban rail investments remain under review."}],
        "simulation_activity": {"actions": []},
    }
    agent._forecast_authority = {"status": "unavailable", "reason": "evidence_only", "probabilities": []}
    agent.llm = SimpleNamespace(chat=Mock(side_effect=AssertionError("LLM must not be called for quote-only fix")))
    agent.report_logger = SimpleNamespace(log=Mock())

    draft = (
        "The coalition objected “without accelerating suburban rail” [doc_1] "
        'and described "broad commuter pushback".\n\n'
        '> "Immediate repeal is unlikely." [doc_1]'
    )
    repaired = agent._repair_grounded_text(draft, "Stakeholder Positions", 2)

    assert "“" not in repaired and "”" not in repaired and '"' not in repaired
    assert not repaired.splitlines()[-1].lstrip().startswith(">")
    assert "without accelerating suburban rail" in repaired
    assert "broad commuter pushback" in repaired
    assert "Immediate repeal is unlikely. [doc_1]" in repaired
    agent.llm.chat.assert_not_called()
    assert not any(
        i.get("blocking")
        for i in provenance_issues(repaired, agent._source_grounding, agent._forecast_authority)
    )


# ---------------------------------------------------------------------------
# P1-8: Active execution clock in WorkflowLedger
# ---------------------------------------------------------------------------


def test_active_execution_clock_pauses_when_idle_and_counts_union_of_parallel_spans(tmp_path):
    now = [1000.0]
    ledger = WorkflowLedger(tmp_path / "active_clock.sqlite", clock=lambda: now[0])
    wid = ledger.authorize(
        request_key="active-clock",
        provider="synthetic",
        model="synthetic",
        base_url="http://127.0.0.1:1/anthropic",
        input_description="fixture",
        max_requests=10,
        max_seconds=60,
        confirmed=True,
    )["workflow_id"]

    # Two overlapping requests running from t=1000 to t=1025 should count 25s, not 45s.
    t1 = ledger.admit(wid, 1, "report", "synthetic", "http://127.0.0.1:1/anthropic")
    now[0] += 5.0  # t=1005
    t2 = ledger.admit(wid, 1, "report", "synthetic", "http://127.0.0.1:1/anthropic")
    now[0] += 15.0  # t=1020
    ledger.finish(t1, status="response", usage={"input_tokens": 5, "output_tokens": 5}, http_status=200)
    now[0] += 5.0  # t=1025
    ledger.finish(t2, status="response", usage={"input_tokens": 5, "output_tokens": 5}, http_status=200)

    mid = ledger.status(wid)
    assert mid["in_flight"] == 0
    assert mid["active_seconds"] == pytest.approx(25.0)
    assert mid["remaining_active_seconds"] == pytest.approx(35.0)

    # Long human reading gap (600s >> max_seconds=60) while idle must NOT expire workflow.
    now[0] += 600.0  # t=1625
    after_idle = ledger.status(wid)
    assert after_idle["state"] == "authorized"
    assert after_idle["active_seconds"] == pytest.approx(25.0)
    assert after_idle["elapsed_seconds"] == pytest.approx(625.0)

    # Next active request runs 36s -> cumulative active 61s >= 60s -> runtime_limit!
    t3 = ledger.admit(wid, 1, "report", "synthetic", "http://127.0.0.1:1/anthropic")
    now[0] += 36.0  # t=1661
    with pytest.raises(WorkflowHalt, match="runtime_limit"):
        ledger.checkpoint(wid, 1)
    ledger.finish(t3, status="response", usage={"input_tokens": 5, "output_tokens": 5}, http_status=200)
    final = ledger.status(wid)
    assert final["state"] == "runtime_limit"
    assert final["active_seconds"] == pytest.approx(61.0)


def test_legacy_wall_clock_record_still_expires_compatibly(tmp_path):
    now = [2000.0]
    ledger = WorkflowLedger(tmp_path / "legacy.sqlite", clock=lambda: now[0])
    wid = ledger.authorize(
        request_key="legacy-row",
        provider="synthetic",
        model="synthetic",
        base_url="http://127.0.0.1:1/anthropic",
        input_description="fixture",
        max_requests=5,
        max_seconds=30,
        confirmed=True,
    )["workflow_id"]

    # Simulate a pre-PR#64 persisted SQLite workflow row without active_seconds fields.
    with ledger.transaction() as db:
        row = json.loads(db.execute("SELECT payload FROM workflows WHERE workflow_id=?", (wid,)).fetchone()[0])
        for key in ("active_seconds", "epoch_active_seconds", "active_since", "session_deadline_at"):
            row.pop(key, None)
        row["started_at"] = 2000.0
        row["deadline_at"] = 2030.0
        db.execute("UPDATE workflows SET payload=? WHERE workflow_id=?", (json.dumps(row), wid))

    now[0] = 2031.0
    with pytest.raises(WorkflowHalt, match="runtime_limit"):
        ledger.admit(wid, 1, "report", "synthetic", "http://127.0.0.1:1/anthropic")
