"""Tests for Milestone 3: Cross-Model Diff service and API routes."""

from __future__ import annotations

import json
from flask import Flask

from app.api import report_bp
from app.config import Config
from app.services.model_diff_service import compare_reports, list_comparable_reports
from app.services.report_agent import (
    Report,
    ReportManager,
    ReportOutline,
    ReportSection,
    ReportStatus,
)


def _write_report(reports_dir, report: Report) -> None:
    folder = reports_dir / report.report_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "meta.json").write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    if report.markdown_content:
        (folder / "full_report.md").write_text(report.markdown_content, encoding="utf-8")


def _seed_profiles(upload_dir, sim_id: str) -> None:
    sim_dir = upload_dir / "simulations" / sim_id
    sim_dir.mkdir(parents=True, exist_ok=True)
    profiles = [
        {"name": "Maya Chen", "username": "mayachen"},
        {"name": "Victor Alvarez", "username": "valvarez"},
    ]
    (sim_dir / "reddit_profiles.json").write_text(json.dumps(profiles), encoding="utf-8")


def test_compare_reports_detects_model_divergence_and_stances(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(reports_dir))
    _seed_profiles(tmp_path, "sim_bsl_01")

    left = Report(
        report_id="report_left_venice",
        simulation_id="sim_bsl_01",
        graph_id="graph_bsl_01",
        simulation_requirement="Evaluate BSL 1.1 relicensing backlash",
        status=ReportStatus.COMPLETED,
        report_mode="prediction",
        report_depth="fast",
        llm_provider="venice",
        llm_model="deepseek-v4-1-flash-1017-uncensored",
        outline=ReportOutline(
            title="BSL Relicensing Stress Test (Venice)",
            summary="Base case dominates with moderate backlash.",
            sections=[
                ReportSection(
                    title="Stakeholder Reactions",
                    content=(
                        "Maya Chen strongly opposes the BSL shift and threatens a fork [doc_policy_01]. "
                        "Victor Alvarez supports the licensing guardrails to retain revenue [twitter:trace:11]."
                    ),
                ),
                ReportSection(
                    title="Fork Risk Assessment",
                    content="Community fork pressure stays bounded [doc_policy_01].",
                ),
            ],
        ),
        markdown_content=(
            "## Stakeholder Reactions\n"
            "Maya Chen strongly opposes the BSL shift and threatens a fork [doc_policy_01]. "
            "Victor Alvarez supports the licensing guardrails to retain revenue [twitter:trace:11].\n\n"
            "## Fork Risk Assessment\n"
            "Community fork pressure stays bounded [doc_policy_01]."
        ),
        quality_score={"score": 96, "status": "pass", "timings": {"total_seconds": 24.5}},
        forecast={
            "confidence": "medium",
            "probabilities": [
                {"outcome": "Base case materializes", "probability": 0.52, "confidence": "medium"},
                {"outcome": "Upside case materializes", "probability": 0.28, "confidence": "medium"},
                {"outcome": "Downside case materializes", "probability": 0.20, "confidence": "medium"},
            ],
        },
        created_at="2026-12-11T04:00:00",
        completed_at="2026-12-11T04:00:25",
    )

    right = Report(
        report_id="report_right_minimax",
        simulation_id="sim_bsl_01",
        graph_id="graph_bsl_01",
        simulation_requirement="Evaluate BSL 1.1 relicensing backlash",
        status=ReportStatus.COMPLETED,
        report_mode="prediction",
        report_depth="standard",
        llm_provider="minimax",
        llm_model="MiniMax-M3",
        outline=ReportOutline(
            title="BSL Relicensing Stress Test (MiniMax)",
            summary="Severe enterprise churn and fork risk dominate.",
            sections=[
                ReportSection(
                    title="Stakeholder Reactions",
                    content=(
                        "Maya Chen opposes the relicensing and organizes a boycott [doc_policy_01]. "
                        "Victor Alvarez rejects the new terms and warns of enterprise churn [reddit:trace:22]."
                    ),
                ),
                ReportSection(
                    title="Mitigation Options",
                    content="An Apache 2.0 plugin carve-out reduces defection [doc_carveout_02].",
                ),
            ],
        ),
        markdown_content=(
            "## Stakeholder Reactions\n"
            "Maya Chen opposes the relicensing and organizes a boycott [doc_policy_01]. "
            "Victor Alvarez rejects the new terms and warns of enterprise churn [reddit:trace:22].\n\n"
            "## Mitigation Options\n"
            "An Apache 2.0 plugin carve-out reduces defection [doc_carveout_02]."
        ),
        quality_score={"score": 80, "status": "pass", "timings": {"total_seconds": 58.2}},
        validation_issues=[{"code": "limited_evidence", "blocking": False}],
        forecast={
            "confidence": "low",
            "probabilities": [
                {"outcome": "Base case materializes", "probability": 0.30, "confidence": "low"},
                {"outcome": "Upside case materializes", "probability": 0.15, "confidence": "low"},
                {"outcome": "Downside case materializes", "probability": 0.55, "confidence": "medium"},
            ],
        },
        created_at="2026-12-11T04:10:00",
        completed_at="2026-12-11T04:11:00",
    )

    _write_report(reports_dir, left)
    _write_report(reports_dir, right)

    candidates = list_comparable_reports()
    assert len(candidates) == 2
    assert {c["llm_model"] for c in candidates} == {"deepseek-v4-1-flash-1017-uncensored", "MiniMax-M3"}

    diff = compare_reports(left.report_id, right.report_id)
    assert diff["scope_match"]["same_simulation"] is True
    assert diff["scope_match"]["same_model"] is False
    assert diff["forecast_comparison"]["available"] is True
    assert diff["forecast_comparison"]["modal_agreement"] is False
    assert diff["forecast_comparison"]["max_abs_delta_pp"] == 35.0

    # Victor Alvarez flipped supportive -> opposed, Maya Chen stayed opposed
    stances = {row["entity"]: row for row in diff["stance_comparison"]["stakeholders"]}
    assert stances["Maya Chen"]["flipped"] is False
    assert stances["Victor Alvarez"]["left_stance"] == "supportive"
    assert stances["Victor Alvarez"]["right_stance"] == "opposed"
    assert stances["Victor Alvarez"]["flipped"] is True

    # Citations: shared doc_policy_01, distinct traces & doc_carveout_02
    g = diff["grounding_comparison"]
    assert "doc_policy_01" in g["shared_citations"]
    assert g["quality_score_delta"] == -16.0
    assert g["validation_issue_delta"] == 1

    alert_codes = {a["code"] for a in diff["alerts"]}
    assert "modal_outcome_flip" in alert_codes
    assert "large_probability_divergence" in alert_codes
    assert "stakeholder_stance_flip" in alert_codes
    assert "quality_gap" in alert_codes
    assert 0 <= diff["consensus"]["score"] <= 100
    assert diff["consensus"]["band"] in {"divergent", "moderate"}


def test_compare_evidence_only_and_api_endpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(reports_dir))

    r1 = Report(
        report_id="report_ev_1",
        simulation_id="sim_ev",
        graph_id="graph_ev",
        simulation_requirement="Qualitative legal memo audit",
        status=ReportStatus.COMPLETED,
        evidence_only=True,
        markdown_content="Analysis citing [doc_memo_a] and [doc_memo_b] on contract notice.",
        quality_score={"score": 92},
        created_at="2026-12-11T05:00:00",
    )
    r2 = Report(
        report_id="report_ev_2",
        simulation_id="sim_ev",
        graph_id="graph_ev",
        simulation_requirement="Qualitative legal memo audit",
        status=ReportStatus.NEEDS_REVIEW,
        evidence_only=True,
        markdown_content="Analysis citing [doc_memo_a] and [doc_memo_b] on contract notice terms.",
        quality_score={"score": 90},
        created_at="2026-12-11T05:05:00",
    )
    _write_report(reports_dir, r1)
    _write_report(reports_dir, r2)

    app = Flask(__name__)
    app.register_blueprint(report_bp, url_prefix="/api/report")
    client = app.test_client()

    cand_resp = client.get("/api/report/compare-models/candidates")
    assert cand_resp.status_code == 200
    assert cand_resp.json["data"]["total"] == 2

    # Error handling: missing, identical, and unknown report IDs
    assert client.get("/api/report/compare-models").status_code == 400
    assert client.get("/api/report/compare-models?left=report_ev_1&right=report_ev_1").status_code == 400
    assert client.get("/api/report/compare-models?left=report_ev_1&right=report_missing").status_code == 404

    ok = client.get("/api/report/compare-models?left=report_ev_1&right=report_ev_2")
    assert ok.status_code == 200
    payload = ok.json["data"]
    assert payload["left"]["llm_model"] == "unrecorded"
    assert payload["forecast_comparison"]["available"] is False
    assert payload["grounding_comparison"]["citation_jaccard"] == 1.0
    assert payload["consensus"]["score"] >= 75
    assert payload["consensus"]["band"] == "high"


def test_twitter_only_csv_stakeholders_and_observed_model_identity(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.services.report_agent import ReportAgent

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(reports_dir))

    # Twitter-only simulation with ONLY twitter_profiles.csv (no reddit_profiles.json)
    sim_dir = tmp_path / "simulations" / "sim_tw_only"
    sim_dir.mkdir(parents=True, exist_ok=True)
    (sim_dir / "twitter_profiles.csv").write_text(
        "user_id,name,username,user_char,description\n"
        "0,Sora Takahashi,sora_dev,OSS maintainer,Core contributor\n",
        encoding="utf-8",
    )

    left = Report(
        report_id="report_tw_1",
        simulation_id="sim_tw_only",
        graph_id="graph_tw",
        simulation_requirement="Test Twitter CSV stakeholder loading",
        status=ReportStatus.COMPLETED,
        markdown_content="Sora Takahashi supports the Apache 2.0 plugin carve-out [doc_tw_1].",
        created_at="2026-12-11T06:00:00",
    )
    right = Report(
        report_id="report_tw_2",
        simulation_id="sim_tw_only",
        graph_id="graph_tw",
        simulation_requirement="Test Twitter CSV stakeholder loading",
        status=ReportStatus.COMPLETED,
        markdown_content="Sora Takahashi rejects the relicensing terms and threatens a fork [doc_tw_1].",
        created_at="2026-12-11T06:05:00",
    )
    _write_report(reports_dir, left)
    _write_report(reports_dir, right)

    diff = compare_reports("report_tw_1", "report_tw_2")
    assert diff["stance_comparison"]["evaluated_count"] == 1
    assert diff["stance_comparison"]["flipped_count"] == 1
    assert diff["stance_comparison"]["stakeholders"][0]["entity"] == "Sora Takahashi"
    assert diff["stance_comparison"]["stakeholders"][0]["left_stance"] == "supportive"
    assert diff["stance_comparison"]["stakeholders"][0]["right_stance"] == "opposed"

    # Observed model identity reconciles backup failover and mixed-model runs
    agent = ReportAgent.__new__(ReportAgent)
    agent.llm = SimpleNamespace(
        base_url="https://api.venice.ai/api/v1",
        model="deepseek-v4-1-flash-1017-uncensored",
        observed_models=lambda: [("https://api.openai.com/v1", "gpt-5-mini")],
    )
    assert agent._resolve_llm_identity(prefer_observed=True) == ("openai", "gpt-5-mini")

    agent.llm = SimpleNamespace(
        base_url="https://api.venice.ai/api/v1",
        model="deepseek-v4-1-flash-1017-uncensored",
        observed_models=lambda: [
            ("https://api.venice.ai/api/v1", "deepseek-v4-1-flash-1017-uncensored"),
            ("https://api.openai.com/v1", "gpt-5-mini"),
        ],
    )
    assert agent._resolve_llm_identity(prefer_observed=True) == (
        "mixed",
        "deepseek-v4-1-flash-1017-uncensored + gpt-5-mini",
    )
