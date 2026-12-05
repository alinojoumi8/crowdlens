"""Tests for 1-click Interactive Web Brief export (HTML + JSON, security & privacy)."""

import json
import re
from types import SimpleNamespace

from flask import Flask
import pytest

from app.api import report_bp
from app.services.report_agent import Report, ReportManager, ReportOutline, ReportSection, ReportStatus
from app.services.web_brief_exporter import (
    SCHEMA_VERSION,
    build_web_brief_payload,
    render_web_brief_html,
)


def _sample_report(*, evidence_only=False, title="Transit Pricing Impact", xss_probe=False):
    probe = "</script><img src=x onerror=window.__xss=1><script>alert(1)</script>" if xss_probe else ""
    outline = ReportOutline(
        title=f"{title} {probe}".strip(),
        summary=f"Synthetic multi-stakeholder summary. {probe}".strip(),
        sections=[
            ReportSection(title="Executive Summary", description="Headline findings"),
            ReportSection(title="Stakeholder Dynamics", description="Coalition reactions"),
        ],
    )
    md = (
        f"# {title}\n\n"
        f"## Executive Summary\n\n"
        f"Peak congestion drops **14-18%** when paired with off-peak bus discounts. {probe}\n\n"
        f"## Stakeholder Dynamics\n\n"
        f"- Downtown Merchants request morning delivery exemptions.\n"
        f"- Regional Rail commuters support reinvestment.\n"
    )
    return Report(
        report_id="rep_brief_001",
        simulation_id="sim_brief_001",
        graph_id="graph_brief_001",
        simulation_requirement="Evaluate municipal transit fare and congestion pricing.",
        status=ReportStatus.COMPLETED,
        report_mode="prediction",
        report_depth="standard",
        outline=outline,
        markdown_content=md,
        created_at="2026-12-05T01:00:00Z",
        completed_at="2026-12-05T01:05:00Z",
        evidence_only=evidence_only,
        forecast={
            "status": "ready",
            "forecast_mode": "prediction",
            "confidence": "medium",
            "probabilities": [
                {"outcome": "Policy passes with delivery exemptions", "probability": 0.62, "percent": "62%"},
                {"outcome": "Delayed past budget cycle", "probability": 0.38, "percent": "38%"},
            ],
            "limitations": "Synthetic scenario estimate; not a verified forecast.",
        },
        validation_issues=[
            {"code": "sample_caveat", "severity": "warning", "message": "Check original municipal sources."}
        ],
        claim_checks=[
            {"claim": "Peak congestion drops 14-18%", "status": "supported", "note": "Matches brief excerpt."}
        ],
        source_grounding={
            "report_contract": "report-grounding-v1",
            "source_excerpts": [
                {
                    "evidence_id": "episode:ep1",
                    "filename": "/home/ali/private/council_brief.pdf",
                    "excerpt": f"Projected peak-hour volume falls 14-18% with transit subsidies. {probe}".strip(),
                    "locator": {"page": 4, "chunk_index": 2},
                }
            ],
            "simulation_activity": {
                "summary": {
                    "model_actions": 12,
                    "initial_posts": 3,
                    "scheduled_events": 1,
                    "unique_posts": 10,
                    "total_actions": 16,
                },
                "actions": [
                    {
                        "reference": "reddit:trace:1",
                        "agent_name": "Maya Lin",
                        "platform": "reddit",
                        "round": 1,
                        "action_type": "CREATE_POST",
                        "origin": "model_action",
                        "content": "Off-peak bus discounts make the toll fair for commuters.",
                    },
                    {
                        "reference": "reddit:trace:0",
                        "agent_name": "City Notice",
                        "platform": "reddit",
                        "round": 0,
                        "action_type": "CREATE_POST",
                        "origin": "initial_post",
                        "content": "Draft congestion pricing proposal posted for public comment.",
                    },
                ],
            },
        },
    )


class FakeGraphStorage:
    def get_graph_data(self, graph_id):
        return {
            "graph_id": graph_id,
            "nodes": [
                {"uuid": "n1", "name": "Congestion Pricing", "labels": ["Policy"], "summary": "Peak toll plan", "attributes": {"phase": "draft"}},
                {"uuid": "n2", "name": "Downtown Merchants", "labels": ["Organization"], "summary": "Local retailers", "attributes": {}},
                {"uuid": "n3", "name": "Regional Rail", "labels": ["Infrastructure"], "summary": "Commuter transit", "attributes": {}},
            ],
            "edges": [
                {
                    "uuid": "e1",
                    "name": "FUNDS",
                    "fact": "Congestion Pricing funds Regional Rail upgrades.",
                    "source_node_uuid": "n1",
                    "target_node_uuid": "n3",
                    "source_node_name": "Congestion Pricing",
                    "target_node_name": "Regional Rail",
                    "provenance": {"filename": "/secret/path/transit_plan.pdf", "page": 2},
                },
                {
                    "uuid": "e2",
                    "name": "OPPOSES",
                    "fact": "Downtown Merchants seek morning delivery exemptions.",
                    "source_node_uuid": "n2",
                    "target_node_uuid": "n1",
                    "source_node_name": "Downtown Merchants",
                    "target_node_name": "Congestion Pricing",
                    "provenance": {"filename": "merchants.md", "page": 1},
                },
            ],
            "node_count": 3,
            "edge_count": 2,
        }


def _make_client(monkeypatch, report, storage=None, sim_dir_root=None):
    app = Flask(__name__)
    app.register_blueprint(report_bp, url_prefix="/api/report")
    app.extensions["neo4j_storage"] = storage
    monkeypatch.setattr(ReportManager, "get_report", classmethod(lambda cls, rid: report if rid == report.report_id else None))
    monkeypatch.setattr(
        "app.services.web_brief_exporter.compute_current_review",
        lambda rep, _dir: {"requires_review": True, "issues": [], "limitations": ["Synthetic trace check."]},
    )
    if sim_dir_root is not None:
        monkeypatch.setattr("app.services.web_brief_exporter.Config.OASIS_SIMULATION_DATA_DIR", str(sim_dir_root))
    return app.test_client()


def test_export_web_brief_html_and_json_endpoints(tmp_path, monkeypatch):
    sim_dir = tmp_path / "sim_brief_001"
    sim_dir.mkdir()
    (sim_dir / "reddit_profiles.json").write_text(
        json.dumps([
            {"username": "Maya Lin", "name": "maya_rail", "profession": "Commuter", "bio": "Daily rail rider."},
            {"username": "Carlos Mendez", "name": "carlos_shop", "profession": "Cafe Owner", "bio": "Small merchant."},
        ]),
        encoding="utf-8",
    )

    report = _sample_report()
    client = _make_client(monkeypatch, report, storage=FakeGraphStorage(), sim_dir_root=tmp_path)

    html_resp = client.get("/api/report/rep_brief_001/export/web-brief")
    assert html_resp.status_code == 200
    assert html_resp.mimetype == "text/html"
    assert html_resp.headers["Content-Disposition"] == 'attachment; filename="crowdlens-brief-rep_brief_001.html"'
    assert html_resp.headers["Cache-Control"] == "no-store"
    assert html_resp.headers["X-Content-Type-Options"] == "nosniff"
    body = html_resp.get_data(as_text=True)
    assert "Content-Security-Policy" in body
    assert "default-src 'none'" in body
    assert 'id="crowdlens-brief-data"' in body
    # Offline / zero-CDN guarantee: no external script/stylesheet references.
    assert not re.search(r"<(?:script|link)[^>]+https?://", body, re.I)
    # Local host paths must be stripped to basenames.
    assert "/home/ali/private/" not in body
    assert "/secret/path/" not in body
    assert "council_brief.pdf" in body
    assert "transit_plan.pdf" in body

    json_resp = client.get("/api/report/rep_brief_001/export/web-brief?format=json")
    assert json_resp.status_code == 200
    payload = json_resp.get_json()["data"]
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["report"]["report_id"] == "rep_brief_001"
    assert len(payload["report"]["sections"]) == 2
    assert payload["forecast"]["available"] is True
    assert len(payload["forecast"]["outcomes"]) == 2
    assert payload["activity"]["summary"]["model_actions"] == 12
    assert len(payload["activity"]["actions"]) == 2
    assert payload["evidence"][0]["filename"] == "council_brief.pdf"
    assert payload["graph"]["available"] is True
    assert len(payload["graph"]["nodes"]) == 3
    assert len(payload["graph"]["edges"]) == 2
    assert payload["graph"]["edges"][0]["filename"] == "transit_plan.pdf"
    assert len(payload["participants"]) == 2

    assert client.get("/api/report/rep_brief_001/export/web-brief?format=pdf").status_code == 400
    assert client.get("/api/report/nonexistent/export/web-brief").status_code == 404


def test_export_web_brief_xss_escaping_evidence_only_and_missing_graph():
    report = _sample_report(evidence_only=True, xss_probe=True)

    class BrokenStorage:
        def get_graph_data(self, _gid):
            raise RuntimeError("graph offline")

    payload = build_web_brief_payload(report, storage=BrokenStorage())
    assert payload["report"]["evidence_only"] is True
    assert payload["forecast"]["available"] is False
    assert payload["graph"]["available"] is False

    rendered = render_web_brief_html(payload)
    # Extract the embedded JSON script body and confirm no raw </script> or <img breakout exists.
    match = re.search(r'<script id="crowdlens-brief-data" type="application/json">(.*?)</script>', rendered, re.S)
    assert match is not None
    embedded = match.group(1)
    assert "</script>" not in embedded
    assert "<img" not in embedded
    parsed = json.loads(embedded)
    assert "window.__xss" in parsed["report"]["title"]
    # Title tag in HTML head must also be HTML-escaped.
    title_match = re.search(r"<title>(.*?)</title>", rendered, re.S)
    assert title_match is not None
    assert "<script>" not in title_match.group(1)
    assert "&lt;script&gt;" in title_match.group(1)
