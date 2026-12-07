"""Tests for Domain-Native Arenas (Red-Team War Room & Pricing/Adoption Lab)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import create_app
from app.config import Config
from app.models.project import ProjectManager, ProjectStatus
from app.services.arena_engine import UNSUPPORTED_FLAG
from app.services.economy import EconomyStore
from app.services.simulation_manager import SimulationManager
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


def _setup_arena_env(monkeypatch, base_dir: Path):
    uploads = base_dir / "uploads"
    projects_dir = uploads / "projects"
    sims_dir = uploads / "simulations"
    projects_dir.mkdir(parents=True, exist_ok=True)
    sims_dir.mkdir(parents=True, exist_ok=True)
    control_db = uploads / "crowdlens.db"
    graph_db = uploads / "graph.db"

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads))
    monkeypatch.setattr(Config, "CONTROL_DB_PATH", str(control_db))
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_DB_PATH", str(graph_db))
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "GRAPH_EMBEDDING_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "STARTUP_STATUS_CHECK", False)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "openai")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "test-model")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key-never-called")
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(sims_dir))

    app = create_app()
    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    storage._ner = DeterministicNER({
        "entities": [
            {"name": "City Budget Office", "type": "Organization"},
            {"name": "Transit Proposal", "type": "Policy"},
            {"name": "Commuter Union", "type": "Group"},
            {"name": "Downtown Merchants", "type": "Group"},
            {"name": "Regional Auditor", "type": "Organization"},
        ],
        "relations": [
            {
                "source": "City Budget Office",
                "target": "Transit Proposal",
                "type": "SUPPORTS",
                "fact": "City Budget Office supports the Transit Proposal and projects $14M annual revenue starting in 2027.",
            },
            {
                "source": "Commuter Union",
                "target": "Transit Proposal",
                "type": "OPPOSES",
                "fact": "Commuter Union opposes the 18% peak-hour fare hike and warns daily riders will switch to rideshare.",
            },
            {
                "source": "Downtown Merchants",
                "target": "Transit Proposal",
                "type": "OPPOSES",
                "fact": "Downtown Merchants oppose higher peak fares because evening foot traffic could decline.",
            },
            {
                "source": "Regional Auditor",
                "target": "Transit Proposal",
                "type": "REVIEWS",
                "fact": "Regional Auditor monitors ridership retention and revenue forecasts across quarters.",
            },
        ],
    })

    graph_id = storage.create_graph("Transit Pricing Arena")
    storage.add_text(
        graph_id,
        "City Budget Office projects $14M annual revenue while Commuter Union opposes the 18% peak-hour fare hike.",
    )

    project = ProjectManager.create_project("Transit Arena Project")
    project.graph_id = graph_id
    project.simulation_requirement = "Assess stakeholder reaction to the 18% peak-hour fare hike in 2027."
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    manager = SimulationManager()
    sim_state = manager.create_simulation(project.project_id, graph_id)
    graph_data = storage.get_graph_data(graph_id)
    uid_by_name = {n["name"]: n["uuid"] for n in graph_data["nodes"]}

    config_payload = {
        "simulation_id": sim_state.simulation_id,
        "project_id": project.project_id,
        "graph_id": graph_id,
        "simulation_requirement": project.simulation_requirement,
        "time_config": {"total_simulation_hours": 12, "minutes_per_round": 60},
        "agent_configs": [
            {
                "agent_id": 0,
                "entity_uuid": uid_by_name["City Budget Office"],
                "entity_name": "City Budget Office",
                "entity_type": "Organization",
                "stance": "supportive",
                "sentiment_bias": 0.6,
                "influence_weight": 1.3,
            },
            {
                "agent_id": 1,
                "entity_uuid": uid_by_name["Commuter Union"],
                "entity_name": "Commuter Union",
                "entity_type": "Group",
                "stance": "opposing",
                "sentiment_bias": -0.7,
                "influence_weight": 1.2,
            },
            {
                "agent_id": 2,
                "entity_uuid": uid_by_name["Downtown Merchants"],
                "entity_name": "Downtown Merchants",
                "entity_type": "Group",
                "stance": "opposing",
                "sentiment_bias": -0.5,
                "influence_weight": 1.1,
            },
            {
                "agent_id": 3,
                "entity_uuid": uid_by_name["Regional Auditor"],
                "entity_name": "Regional Auditor",
                "entity_type": "Organization",
                "stance": "neutral",
                "sentiment_bias": 0.0,
                "influence_weight": 1.0,
            },
        ],
        "event_config": {"hot_topics": ["fare hike", "revenue"], "initial_posts": [], "scheduled_events": []},
    }
    sim_dir = Path(manager._get_simulation_dir(sim_state.simulation_id))
    (sim_dir / "simulation_config.json").write_text(json.dumps(config_payload, indent=2), encoding="utf-8")
    return app, storage, sim_state.simulation_id, sim_dir


def test_red_team_war_room_flags_unsupported_claims_and_cites_sources(monkeypatch, tmp_path):
    app, _storage, sim_id, _sim_dir = _setup_arena_env(monkeypatch, tmp_path / "war_room")
    client = app.test_client()

    resp = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={
            "arena_type": "red_team_war_room",
            "params": {
                "rounds": 3,
                "motion": "Adopt the 18% peak-hour fare hike in 2027 to fund $14M annual transit revenue.",
                "red_team_challenges": [
                    "Commuter Union opposes the 18% peak-hour fare hike and warns riders will switch to rideshare.",
                    "An external study claims 78% of regional commuters will relocate to another state in 2032.",
                ],
            },
        },
    )
    assert resp.status_code == 201
    payload = resp.get_json()
    assert payload["success"] is True
    data = payload["data"]
    assert data["schema_version"] == "crowdlens-arena-run-v1"
    assert data["arena_type"] == "red_team_war_room"
    assert data["summary"]["blue_team_count"] >= 1
    assert data["summary"]["red_team_count"] >= 2
    assert data["summary"]["supported_turns"] >= 2
    assert data["summary"]["unsupported_turns"] >= 1

    user_turns = [t for t in data["turns"] if t["origin"] == "user_challenge"]
    assert len(user_turns) == 2
    grounded_challenge = user_turns[0]
    fabricated_challenge = user_turns[1]
    assert grounded_challenge["citation_status"] == "supported"
    assert grounded_challenge["flagged_unsupported"] is False
    assert len(grounded_challenge["evidence_citations"]) >= 1

    assert fabricated_challenge["citation_status"] == "unsupported"
    assert fabricated_challenge["flagged_unsupported"] is True
    assert fabricated_challenge["flag_tag"] == UNSUPPORTED_FLAG
    assert UNSUPPORTED_FLAG in fabricated_challenge["display_text"]
    assert "78%" in fabricated_challenge["unverified_numbers"]

    # Saved run appears in list and can be fetched directly
    list_resp = client.get(f"/api/simulation/{sim_id}/arenas")
    assert list_resp.status_code == 200
    runs = list_resp.get_json()["data"]["runs"]
    assert len(runs) == 1
    assert runs[0]["arena_run_id"] == data["arena_run_id"]

    get_resp = client.get(f"/api/simulation/{sim_id}/arenas/{data['arena_run_id']}")
    assert get_resp.status_code == 200
    assert get_resp.get_json()["data"]["arena_run_id"] == data["arena_run_id"]

    # Standalone live source-citation guard endpoint
    ok_audit = client.post(
        f"/api/simulation/{sim_id}/arenas/audit-claim",
        json={"statement": "City Budget Office projects $14M annual revenue from the Transit Proposal."},
    )
    assert ok_audit.status_code == 200
    ok_data = ok_audit.get_json()["data"]
    assert ok_data["citation_status"] == "supported"
    assert ok_data["flagged_unsupported"] is False

    bad_audit = client.post(
        f"/api/simulation/{sim_id}/arenas/audit-claim",
        json={"statement": "City Council promised a 95% rebate funded by offshore bonds."},
    )
    assert bad_audit.status_code == 200
    bad_data = bad_audit.get_json()["data"]
    assert bad_data["citation_status"] == "unsupported"
    assert bad_data["flagged_unsupported"] is True
    assert UNSUPPORTED_FLAG in bad_data["display_text"]


def test_pricing_adoption_lab_uses_economy_store_invariants_and_curves(monkeypatch, tmp_path):
    app, _storage, sim_id, sim_dir = _setup_arena_env(monkeypatch, tmp_path / "pricing_lab")
    client = app.test_client()

    # Run 1: Gentle price discount with meaningful switching cost -> high retention
    gentle_resp = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={
            "arena_type": "pricing_adoption_lab",
            "params": {
                "base_price_cents": 10000,
                "proposed_price_cents": 8500,
                "switching_cost_cents": 4000,
                "competitor_price_cents": 9500,
                "initial_budget_cents": 120000,
                "currency": "USD",
                "rounds": 5,
            },
        },
    )
    assert gentle_resp.status_code == 201
    gentle = gentle_resp.get_json()["data"]
    assert gentle["arena_type"] == "pricing_adoption_lab"
    assert gentle["economy_ledger_check"]["invariants_verified"] is True
    assert gentle["economy_ledger_check"]["total_transactions"] > 0
    assert len(gentle["timeline"]) == 5

    # Verify real EconomyStore SQLite database on disk passes double-entry invariants
    db_path = sim_dir / "arenas" / gentle["arena_run_id"] / "economy.db"
    assert db_path.is_file()
    store = EconomyStore(str(db_path), readonly=True)
    store.assert_invariants()

    # Every period accounts for all stakeholders across keep/upgrade/downgrade/churn/switch
    total_agents = gentle["summary"]["total_stakeholders"]
    assert total_agents == 4
    for row in gentle["timeline"]:
        counts = row["actions"]
        assert sum(counts.values()) == total_agents
        assert set(counts.keys()) == {"keep", "upgrade", "downgrade", "churn", "switch"}

    # Run 2: Steep price hike with cheap competitor & low switching cost -> higher defection
    steep_resp = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={
            "arena_type": "pricing_adoption_lab",
            "params": {
                "base_price_cents": 10000,
                "proposed_price_cents": 18000,
                "switching_cost_cents": 500,
                "competitor_price_cents": 8000,
                "initial_budget_cents": 120000,
                "currency": "USD",
                "rounds": 5,
            },
        },
    )
    assert steep_resp.status_code == 201
    steep = steep_resp.get_json()["data"]
    assert steep["economy_ledger_check"]["invariants_verified"] is True
    assert steep["summary"]["final_retention_rate_pct"] < gentle["summary"]["final_retention_rate_pct"]
    assert steep["summary"]["final_defection_rate_pct"] > gentle["summary"]["final_defection_rate_pct"]
    assert len(steep["objections"]) >= 1


def test_arena_validation_and_workspace_isolation(monkeypatch, tmp_path):
    app, storage, sim_id, _sim_dir = _setup_arena_env(monkeypatch, tmp_path / "isolation")
    client = app.test_client()

    # Invalid arena type -> 400
    bad_type = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={"arena_type": "nonexistent_arena"},
    )
    assert bad_type.status_code == 400

    # Invalid pricing parameter -> 400
    bad_price = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={
            "arena_type": "pricing_adoption_lab",
            "params": {"base_price_cents": -50, "rounds": 4},
        },
    )
    assert bad_price.status_code == 400

    # Empty claim audit -> 400
    empty_claim = client.post(
        f"/api/simulation/{sim_id}/arenas/audit-claim",
        json={"statement": "   "},
    )
    assert empty_claim.status_code == 400

    # Path traversal arena_run_id -> 400
    bad_id = client.get(f"/api/simulation/{sim_id}/arenas/..%2Fstate.json")
    assert bad_id.status_code in (400, 404)

    # Workspace isolation: another workspace cannot access or run arenas on workspace A's simulation
    configure_workspace(str(tmp_path / "isolation" / "uploads" / "crowdlens.db"))
    with workspace_scope("ws_alpha"):
        from app.services.workspace import register

        register("simulation", sim_id)
    with workspace_scope("ws_beta"):
        from app.services.arena_engine import run_arena

        with pytest.raises(WorkspaceDenied):
            run_arena(sim_id, arena_type="red_team_war_room", storage=storage)


def test_negotiation_arena_settlement_deadlock_and_reservation_constraints(monkeypatch, tmp_path):
    app, _storage, sim_id, _sim_dir = _setup_arena_env(monkeypatch, tmp_path / "negotiation")
    client = app.test_client()

    # 1. Positive ZOPA ($300k floor vs $360k ceiling) settles strictly inside ZOPA
    settled_resp = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={
            "arena_type": "negotiation_arena",
            "params": {
                "issue": "Transit contractor delay settlement and revenue share credit",
                "claimant_opening_cents": 50_000_000,
                "claimant_reservation_cents": 30_000_000,
                "respondent_opening_cents": 15_000_000,
                "respondent_reservation_cents": 36_000_000,
                "rounds": 6,
                "deadlock_patience": 2,
                "currency": "USD",
            },
        },
    )
    assert settled_resp.status_code == 201
    settled = settled_resp.get_json()["data"]
    assert settled["arena_type"] == "negotiation_arena"
    assert settled["zopa"]["exists"] is True
    assert settled["zopa"]["width_cents"] == 6_000_000
    assert settled["outcome"] == "settled"
    assert 30_000_000 <= settled["settlement_amount_cents"] <= 36_000_000
    assert settled["final_gap_cents"] == 0
    assert any(t["action"] == "accept" for t in settled["turns"])
    # Reservation invariants held across every round
    for row in settled["timeline"]:
        assert row["claimant_offer_cents"] >= 30_000_000
        assert row["respondent_offer_cents"] <= 36_000_000

    # 2. Negative ZOPA ($420k floor vs $280k ceiling) triggers walk-away deadlock without crossing bounds
    deadlock_resp = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={
            "arena_type": "negotiation_arena",
            "params": {
                "issue": "High-gap damages dispute",
                "claimant_opening_cents": 50_000_000,
                "claimant_reservation_cents": 42_000_000,
                "respondent_opening_cents": 20_000_000,
                "respondent_reservation_cents": 28_000_000,
                "rounds": 8,
                "deadlock_patience": 2,
                "currency": "USD",
            },
        },
    )
    assert deadlock_resp.status_code == 201
    deadlock = deadlock_resp.get_json()["data"]
    assert deadlock["zopa"]["exists"] is False
    assert deadlock["outcome"] in ("walk_away_deadlock", "deadlock_timeout")
    assert deadlock["settlement_amount_cents"] is None
    assert deadlock["final_gap_cents"] >= 14_000_000
    assert any(t["action"] == "walk_away" for t in deadlock["turns"])
    for row in deadlock["timeline"]:
        assert row["claimant_offer_cents"] >= 42_000_000
        assert row["respondent_offer_cents"] <= 28_000_000

    # 3. Invalid inverted reservation constraints -> 400
    bad_bounds = client.post(
        f"/api/simulation/{sim_id}/arenas/run",
        json={
            "arena_type": "negotiation_arena",
            "params": {
                "claimant_opening_cents": 20_000_000,
                "claimant_reservation_cents": 30_000_000,
            },
        },
    )
    assert bad_bounds.status_code == 400


def test_arena_graph_fallback_respects_edge_direction_and_keeps_target_out_of_red_team(monkeypatch, tmp_path):
    app, storage, _sim_id, _sim_dir = _setup_arena_env(monkeypatch, tmp_path / "mta_direction")

    graph_id = storage.import_graph_snapshot({
        "name": "MTA Incoming Comments Graph",
        "nodes": [
            {"uuid": "mta", "name": "MTA", "labels": ["TransitAgency"]},
            {"uuid": "hochul", "name": "Kathy Hochul", "labels": ["GovernmentOfficial"]},
            {"uuid": "riders", "name": "Subway & Bus Riders Coalition", "labels": ["AdvocacyOrganization"]},
            {"uuid": "nj", "name": "NJ Commuter Alliance", "labels": ["AdvocacyOrganization"]},
            {"uuid": "delivery", "name": "Commercial Delivery Association", "labels": ["AdvocacyOrganization"]},
        ],
        "edges": [
            {
                "source_node_uuid": "hochul", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "Governor Kathy Hochul supports advancing the $12 peak toll.",
            },
            {
                "source_node_uuid": "riders", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "Subway & Bus Riders Coalition supports advancing the $12 peak toll.",
            },
            {
                "source_node_uuid": "nj", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "NJ Commuter Alliance opposes the $12 peak toll.",
            },
            {
                "source_node_uuid": "delivery", "target_node_uuid": "mta", "name": "COMMENTS_ON",
                "fact": "Commercial Delivery Association opposes the $12 peak toll.",
            },
        ],
    })
    project = ProjectManager.create_project("MTA Arena Project")
    project.graph_id = graph_id
    project.simulation_requirement = "Stress-test advancing the $12 peak toll."
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    manager = SimulationManager()
    sim_state = manager.create_simulation(project.project_id, graph_id)

    client = app.test_client()
    resp = client.post(
        f"/api/simulation/{sim_state.simulation_id}/arenas/run",
        json={"arena_type": "red_team_war_room", "params": {"rounds": 2, "motion": "Advance the $12 peak toll."}},
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    teams = resp.get_json()["data"]["teams"]
    blue_names = {m["name"] for m in teams["blue"]}
    red_names = {m["name"] for m in teams["red"]}
    arbiter_names = {m["name"] for m in teams["arbiter"]}

    assert blue_names == {"Kathy Hochul", "Subway & Bus Riders Coalition"}
    assert red_names == {"NJ Commuter Alliance", "Commercial Delivery Association"}
    assert "MTA" in arbiter_names
    assert "MTA" not in red_names
