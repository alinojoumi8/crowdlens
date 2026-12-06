"""Tests for Pre-Run Missing Evidence Radar service and API endpoint."""

from __future__ import annotations

from pathlib import Path

import pytest

from app import create_app
from app.config import Config
from app.models.project import ProjectManager, ProjectStatus
from app.services.evidence_radar import analyze_missing_evidence
from app.services.workspace import (
    WorkspaceDenied,
    configure as configure_workspace,
    workspace_scope,
)
from app.storage import SqliteGraphStorage


class DeterministicNER:
    def __init__(self, payload):
        self.payload = payload

    def extract(self, text, ontology):
        return dict(self.payload)

    def extract_batch(self, chunks, ontology):
        return [dict(self.payload) for _ in chunks]


def _setup_sqlite_app(monkeypatch, base_dir: Path):
    uploads = base_dir / "uploads"
    projects_dir = uploads / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)
    control_db = uploads / "crowdlens.db"
    graph_db = uploads / "graph.db"

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads))
    monkeypatch.setattr(Config, "CONTROL_DB_PATH", str(control_db))
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_DB_PATH", str(graph_db))
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "GRAPH_EMBEDDING_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "STARTUP_STATUS_CHECK", False)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "openai")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "test-model")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key-never-called")
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))

    app = create_app()
    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    return app, storage


def test_evidence_radar_flags_unbalanced_missing_financials_and_isolated_entities(monkeypatch, tmp_path):
    app, storage = _setup_sqlite_app(monkeypatch, tmp_path / "gaps")
    storage._ner = DeterministicNER({
        "entities": [
            {"name": "Product Sponsor", "type": "Person"},
            {"name": "Launch Plan", "type": "Policy"},
            {"name": "Early Adopter", "type": "Person"},
            {"name": "Orphan Group A", "type": "Organization"},
            {"name": "Orphan Group B", "type": "Organization"},
        ],
        "relations": [
            {"source": "Product Sponsor", "target": "Launch Plan", "type": "SUPPORTS", "fact": "Product Sponsor strongly champions Launch Plan."},
            {"source": "Early Adopter", "target": "Launch Plan", "type": "ENDORSES", "fact": "Early Adopter praises Launch Plan features."},
            {"source": "Product Sponsor", "target": "Early Adopter", "type": "ALLIES_WITH", "fact": "Product Sponsor collaborates with Early Adopter."},
        ],
    })

    project = ProjectManager.create_project("SaaS Pricing Update")
    project.simulation_requirement = (
        "Evaluate customer churn, competitor switching, and Q3 rollout pricing impact."
    )
    project.files = [{"filename": "internal-pitch.md", "size": 256}]
    graph_id = storage.create_graph("One-sided pitch graph")
    storage.add_text(graph_id, "Product Sponsor champions Launch Plan with Early Adopter.")
    project.graph_id = graph_id
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    client = app.test_client()
    resp = client.get(f"/api/graph/{graph_id}/evidence-radar?project_id={project.project_id}")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    radar = resp.get_json()["data"]

    assert radar["schema_version"] == "crowdlens-evidence-radar-v1"
    assert radar["readiness_level"] == "gaps_detected"
    assert radar["score"] < 60
    spot_ids = {spot["id"] for spot in radar["blind_spots"]}
    assert "missing_opposing_side" in spot_ids
    assert "missing_financial_figures" in spot_ids
    assert "missing_competitor_context" in spot_ids
    assert "missing_timeline_milestones" in spot_ids
    assert "isolated_entities" in spot_ids
    assert "single_source_concentration" in spot_ids
    isolated_spot = next(s for s in radar["blind_spots"] if s["id"] == "isolated_entities")
    assert set(isolated_spot["affected_entities"]) == {"Orphan Group A", "Orphan Group B"}


def test_evidence_radar_reports_strong_when_balanced_multi_source_and_grounded(monkeypatch, tmp_path):
    app, storage = _setup_sqlite_app(monkeypatch, tmp_path / "strong")

    # Import a rich, balanced, multi-source graph directly via portable snapshot
    graph_id = storage.import_graph_snapshot({
        "name": "Balanced Transit Policy",
        "nodes": [
            {"uuid": "n1", "name": "Transit Authority", "labels": ["Government"]},
            {"uuid": "n2", "name": "Downtown Merchants", "labels": ["Organization"]},
            {"uuid": "n3", "name": "Commuter Union", "labels": ["Organization"]},
            {"uuid": "n4", "name": "Peak Toll Proposal", "labels": ["Policy"]},
            {"uuid": "n5", "name": "RideShare Competitor", "labels": ["Organization"]},
        ],
        "edges": [
            {
                "source_node_uuid": "n1", "target_node_uuid": "n4", "name": "SUPPORTS",
                "fact": "Transit Authority supports the $12 Peak Toll Proposal launching in Q3 2026 to fund $40 million in rail upgrades.",
                "provenance": {"filename": "city-budget-2026.pdf"},
            },
            {
                "source_node_uuid": "n2", "target_node_uuid": "n4", "name": "OPPOSES",
                "fact": "Downtown Merchants oppose the $12 fee citing 15% higher delivery costs and customer switching to alternatives.",
                "provenance": {"filename": "merchant-objections.md"},
            },
            {
                "source_node_uuid": "n3", "target_node_uuid": "n4", "name": "ENDORSES",
                "fact": "Commuter Union endorses the Peak Toll Proposal if 20% off-peak discounts begin within 6 months.",
                "provenance": {"filename": "commuter-survey.md"},
            },
            {
                "source_node_uuid": "n5", "target_node_uuid": "n4", "name": "CHALLENGES",
                "fact": "RideShare Competitor warns commuters may switch to carpool alternatives under the new ordinance.",
                "provenance": {"filename": "competitor-filing.pdf"},
            },
        ],
    })

    radar = analyze_missing_evidence(
        graph_id,
        storage,
        simulation_requirement="Evaluate pricing, competitor switching, Q3 rollout timeline, and regulatory reactions to the toll.",
    )
    assert radar["readiness_level"] == "strong"
    assert radar["score"] == 100
    assert radar["blind_spots"] == []
    assert radar["summary"]["distinct_sources"] == 4
    assert radar["summary"]["stance_balance"]["supportive"] == 2
    assert radar["summary"]["stance_balance"]["opposing"] == 2


def test_evidence_radar_enforces_workspace_isolation(monkeypatch, tmp_path):
    _app, storage = _setup_sqlite_app(monkeypatch, tmp_path / "ws")
    configure_workspace(tmp_path / "workspace.db")
    try:
        with workspace_scope("ws_alpha"):
            graph_id = storage.create_graph("Alpha Graph")
            result = analyze_missing_evidence(graph_id, storage)
            assert result["graph_id"] == graph_id

        with workspace_scope("ws_beta"):
            with pytest.raises(WorkspaceDenied):
                analyze_missing_evidence(graph_id, storage)
    finally:
        configure_workspace(None)


def test_evidence_radar_counts_supports_advancing_comments_on_edges_symmetrically(monkeypatch, tmp_path):
    _app, storage = _setup_sqlite_app(monkeypatch, tmp_path / "mta_comments")
    graph_id = storage.import_graph_snapshot({
        "name": "NYC Peak Toll Review",
        "nodes": [
            {"uuid": "mta", "name": "MTA", "labels": ["TransitAgency"]},
            {"uuid": "hochul", "name": "Kathy Hochul", "labels": ["GovernmentOfficial"]},
            {"uuid": "riders", "name": "Subway & Bus Riders Coalition", "labels": ["AdvocacyOrganization"]},
            {"uuid": "nj", "name": "NJ Commuter Alliance", "labels": ["AdvocacyOrganization"]},
            {"uuid": "delivery", "name": "Commercial Delivery Association", "labels": ["AdvocacyOrganization"]},
            {"uuid": "guild", "name": "Manhattan Small Business Guild", "labels": ["AdvocacyOrganization"]},
            {"uuid": "taxi", "name": "NYC Taxi Drivers Union", "labels": ["AdvocacyOrganization"]},
        ],
        "edges": [
            {
                "source_node_uuid": "hochul", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "Governor Kathy Hochul supports advancing the $12 peak toll, citing $550 million in net revenue.",
                "provenance": {"filename": "nyc-congestion-pricing.md"},
            },
            {
                "source_node_uuid": "riders", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "The Subway & Bus Riders Coalition supports advancing the $12 peak toll, citing 7% ridership gains.",
                "provenance": {"filename": "nyc-congestion-pricing.md"},
            },
            {
                "source_node_uuid": "nj", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "The NJ Commuter Alliance opposes the $12 peak toll due to double-tolling.",
                "provenance": {"filename": "nyc-congestion-pricing.md"},
            },
            {
                "source_node_uuid": "delivery", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "The Commercial Delivery Association opposes the $12 peak toll, warning of truck surcharges.",
                "provenance": {"filename": "nyc-congestion-pricing.md"},
            },
            {
                "source_node_uuid": "guild", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "The Manhattan Small Business Guild has a neutral or mixed position on the $12 peak toll.",
                "provenance": {"filename": "nyc-congestion-pricing.md"},
            },
            {
                "source_node_uuid": "taxi", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "The NYC Taxi Drivers Union has a cautious or mixed position on the $12 peak toll.",
                "provenance": {"filename": "nyc-congestion-pricing.md"},
            },
        ],
    })

    radar = analyze_missing_evidence(
        graph_id,
        storage,
        simulation_requirement="Evaluate stakeholder reactions to advancing the $12 peak toll.",
    )
    assert radar["summary"]["stance_balance"] == {"supportive": 2, "opposing": 2, "neutral": 2}
    spot_ids = {spot["id"] for spot in radar["blind_spots"]}
    assert "missing_supporting_side" not in spot_ids
    assert "missing_opposing_side" not in spot_ids
