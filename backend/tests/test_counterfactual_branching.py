"""Tests for Phase 3 Counterfactual Scenario Branching & Side-by-Side Diff."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import create_app
from app.config import Config
from app.models.project import ProjectManager, ProjectStatus
from app.services.counterfactual_service import (
    CounterfactualError,
    compare_simulations,
    fork_simulation,
    list_simulation_branches,
)
from app.services.report_agent import Report, ReportManager, ReportStatus
from app.services.simulation_manager import SimulationManager, SimulationState, SimulationStatus
from app.services.workspace import (
    WorkspaceDenied,
    configure as configure_workspace,
    register,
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


def _sample_extraction():
    return {
        "entities": [
            {"name": "Maya Lin", "type": "Person", "attributes": {"role": "Daily Commuter"}},
            {"name": "Downtown Merchants", "type": "Organization", "attributes": {"sector": "Retail"}},
            {"name": "Budget Watchdog", "type": "Organization", "attributes": {"focus": "Municipal Finance"}},
            {"name": "Congestion Pricing", "type": "Policy", "attributes": {"status": "Proposed"}},
        ],
        "relations": [
            {
                "source": "Downtown Merchants",
                "target": "Congestion Pricing",
                "type": "OPPOSES",
                "fact": "Downtown Merchants oppose Congestion Pricing unless midday delivery fees are waived.",
            },
            {
                "source": "Maya Lin",
                "target": "Congestion Pricing",
                "type": "SUPPORTS",
                "fact": "Maya Lin supports Congestion Pricing if revenue funds reliable express buses.",
            },
            {
                "source": "Budget Watchdog",
                "target": "Congestion Pricing",
                "type": "MONITORS",
                "fact": "Budget Watchdog monitors Congestion Pricing revenue projections for shortfall risk.",
            },
        ],
    }


def _setup_env(monkeypatch, base_dir: Path):
    uploads = base_dir / "uploads"
    projects_dir = uploads / "projects"
    sims_dir = uploads / "simulations"
    reports_dir = uploads / "reports"
    for d in (projects_dir, sims_dir, reports_dir):
        d.mkdir(parents=True, exist_ok=True)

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
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(ReportManager, "_get_reports_dir", classmethod(lambda cls: str(reports_dir)))

    app = create_app()
    app.config["UPLOAD_FOLDER"] = str(uploads)
    app.config["CONTROL_DB_PATH"] = str(control_db)
    app.config["GRAPH_BACKEND"] = "sqlite"
    app.config["GRAPH_DB_PATH"] = str(graph_db)

    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    storage._ner = DeterministicNER(_sample_extraction())
    return app, storage, sims_dir


def _write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def _seed_baseline_simulation(storage: SqliteGraphStorage, sims_dir: Path):
    project = ProjectManager.create_project("Municipal Congestion Pricing")
    project.simulation_requirement = "Assess stakeholder reactions to a $12 peak downtown toll."
    graph_id = storage.create_graph("Congestion Pricing Graph")
    storage.add_text(graph_id, "Downtown Merchants oppose Congestion Pricing unless midday delivery fees are waived.")
    project.graph_id = graph_id
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    manager = SimulationManager()
    sim_id = "sim_base00000001"
    register("simulation", sim_id)
    state = SimulationState(
        simulation_id=sim_id,
        project_id=project.project_id,
        graph_id=graph_id,
        status=SimulationStatus.COMPLETED,
        entities_count=4,
        profiles_count=3,
        entity_types=["Person", "Organization"],
        config_generated=True,
        current_round=4,
    )
    manager._save_simulation_state(state)
    sim_dir = sims_dir / sim_id

    config = {
        "simulation_id": sim_id,
        "project_id": project.project_id,
        "graph_id": graph_id,
        "simulation_requirement": project.simulation_requirement,
        "time_config": {"total_simulation_hours": 12, "minutes_per_round": 60},
        "agent_configs": [
            {"agent_id": 0, "entity_name": "Downtown Merchants", "entity_type": "Organization", "stance": "opposing", "sentiment_bias": -0.7},
            {"agent_id": 1, "entity_name": "Maya Lin", "entity_type": "Person", "stance": "supportive", "sentiment_bias": 0.6},
            {"agent_id": 2, "entity_name": "Budget Watchdog", "entity_type": "Organization", "stance": "neutral", "sentiment_bias": 0.0},
        ],
        "event_config": {
            "hot_topics": ["downtown toll", "delivery fees"],
            "narrative_direction": "Baseline debate on the $12 peak toll.",
            "initial_posts": [{"content": "City proposes a $12 peak toll.", "poster_agent_id": 0}],
            "scheduled_events": [],
        },
    }
    (sim_dir / "simulation_config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    (sim_dir / "reddit_profiles.json").write_text(
        json.dumps([{"user_id": 0, "name": "Downtown Merchants", "bio": "Retail association"}]),
        encoding="utf-8",
    )
    (sim_dir / "twitter_profiles.json").write_text(
        json.dumps([{"user_id": 0, "name": "Downtown Merchants", "bio": "Retail association"}]),
        encoding="utf-8",
    )
    return project, graph_id, sim_id


def test_fork_simulation_preserves_profiles_and_injects_events(monkeypatch, tmp_path):
    app, storage, sims_dir = _setup_env(monkeypatch, tmp_path / "fork")
    _project, graph_id, base_id = _seed_baseline_simulation(storage, sims_dir)
    client = app.test_client()

    # Round 0 immediate fork -> injects into initial_posts
    r0 = client.post(
        f"/api/simulation/{base_id}/fork",
        json={
            "branch_label": "Exempt morning deliveries",
            "injected_event": "City waives congestion fees for morning commercial deliveries and small retailers.",
            "trigger_round": 0,
            "assumption_overrides": {"total_simulation_hours": 18, "hot_topics": ["delivery exemption"]},
        },
    )
    assert r0.status_code == 201, r0.get_data(as_text=True)
    fork0 = r0.get_json()["data"]
    fork0_id = fork0["simulation_id"]
    assert fork0_id != base_id
    assert fork0["graph_id"] == graph_id
    assert fork0["status"] == "ready"
    assert set(fork0["copied_profiles"]) == {"reddit_profiles.json", "twitter_profiles.json"}

    cfg0 = json.loads((sims_dir / fork0_id / "simulation_config.json").read_text(encoding="utf-8"))
    assert cfg0["time_config"]["total_simulation_hours"] == 18
    assert any(p.get("counterfactual") and "waives congestion fees" in p["content"] for p in cfg0["event_config"]["initial_posts"])
    assert "delivery exemption" in cfg0["event_config"]["hot_topics"]
    assert "Exempt morning deliveries" in cfg0["simulation_requirement"]

    # Round 3 scheduled fork chained from fork0 -> preserves root_simulation_id and writes scheduled_events
    r3 = client.post(
        f"/api/simulation/{fork0_id}/fork",
        json={
            "branch_label": "Mid-run rebate announcement",
            "injected_event": "Mayor announces a 30% rebate for low-income commuters at round 3.",
            "trigger_round": 3,
        },
    )
    assert r3.status_code == 201
    fork3 = r3.get_json()["data"]
    assert fork3["parent_simulation_id"] == fork0_id
    assert fork3["root_simulation_id"] == base_id
    cfg3 = json.loads((sims_dir / fork3["simulation_id"] / "simulation_config.json").read_text(encoding="utf-8"))
    assert any(ev.get("round") == 3 and ev.get("counterfactual") for ev in cfg3["event_config"]["scheduled_events"])

    # Branch listing returns all 3 lineage simulations cleanly
    branches_resp = client.get(f"/api/simulation/{fork0_id}/branches")
    assert branches_resp.status_code == 200
    branches = branches_resp.get_json()["data"]["branches"]
    assert {b["simulation_id"] for b in branches} == {base_id, fork0_id, fork3["simulation_id"]}


def test_compare_simulations_detects_stance_flips_objections_provenance_and_forecasts(monkeypatch, tmp_path):
    app, storage, sims_dir = _setup_env(monkeypatch, tmp_path / "diff")
    project, graph_id, base_id = _seed_baseline_simulation(storage, sims_dir)

    fork_data = fork_simulation(
        base_id,
        branch_label="Exempt morning deliveries",
        injected_event="City exempts morning commercial deliveries from the $12 toll.",
        trigger_round=0,
    )
    branch_id = fork_data["simulation_id"]

    # Baseline actions: include 1 seed input (must NOT count as model action!) + model actions
    _write_jsonl(
        sims_dir / base_id / "reddit" / "actions.jsonl",
        [
            {"event_type": "round_start", "round": 0},
            {
                "round": 0, "agent_id": 0, "agent_name": "Downtown Merchants",
                "action_type": "CREATE_POST", "origin": "initial_post",
                "action_args": {"content": "We strongly support this policy!"},  # Seed input must be excluded!
            },
            {
                "round": 1, "agent_id": 0, "agent_name": "Downtown Merchants",
                "action_type": "CREATE_POST", "origin": "model_action",
                "action_args": {"content": "We strongly oppose the delivery toll; it is unfair and will hurt small retail shops."},
            },
            {
                "round": 1, "agent_id": 1, "agent_name": "Maya Lin",
                "action_type": "CREATE_COMMENT", "origin": "model_action",
                "action_args": {"content": "I endorse this plan and welcome faster express buses."},
            },
            {
                "round": 2, "agent_id": 2, "agent_name": "Budget Watchdog",
                "action_type": "CREATE_COMMENT", "origin": "model_action",
                "action_args": {"content": "Revenue projections look reasonable under the $12 baseline toll."},
            },
        ],
    )

    # Counterfactual branch actions: Downtown Merchants flip opposing -> supportive;
    # Budget Watchdog flips supportive -> opposing with a new revenue shortfall risk!
    _write_jsonl(
        sims_dir / branch_id / "reddit" / "actions.jsonl",
        [
            {"event_type": "round_start", "round": 1},
            {
                "round": 1, "agent_id": 0, "agent_name": "Downtown Merchants",
                "action_type": "CREATE_POST", "origin": "model_action",
                "action_args": {"content": "Huge relief! Exempting morning deliveries is a fair compromise and we endorse the revised policy."},
            },
            {
                "round": 1, "agent_id": 1, "agent_name": "Maya Lin",
                "action_type": "CREATE_COMMENT", "origin": "model_action",
                "action_args": {"content": "Still applaud the proposal if express buses stay funded."},
            },
            {
                "round": 2, "agent_id": 2, "agent_name": "Budget Watchdog",
                "action_type": "CREATE_COMMENT", "origin": "model_action",
                "action_args": {"content": "Warning: carving out delivery exemptions creates a major municipal revenue shortfall risk and deficit."},
            },
        ],
    )

    # Attach reports with forecast outcomes to verify forecast probability delta computation
    for rep_id, sim_ref, pass_prob in (("report_base_01", base_id, 0.42), ("report_branch_01", branch_id, 0.68)):
        register("report", rep_id)
        ReportManager.save_report(
            Report(
                report_id=rep_id,
                simulation_id=sim_ref,
                graph_id=graph_id,
                simulation_requirement=project.simulation_requirement,
                status=ReportStatus.COMPLETED,
                markdown_content=f"# Report {rep_id}\n",
                forecast={
                    "status": "ready",
                    "outcomes": [
                        {"label": "Policy Adopted", "probability": pass_prob},
                        {"label": "Policy Blocked", "probability": round(1.0 - pass_prob, 2)},
                    ],
                },
            )
        )

    client = app.test_client()
    resp = client.get(f"/api/simulation/compare?baseline_id={base_id}&branch_id={branch_id}")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    diff = resp.get_json()["data"]

    assert diff["intervention"]["is_direct_fork"] is True
    assert diff["intervention"]["same_graph"] is True
    assert "exempts morning commercial deliveries" in diff["intervention"]["injected_event"]

    # Seed input excluded from model_actions
    assert diff["activity_diff"]["baseline_model_actions"] == 3
    assert diff["activity_diff"]["baseline_seed_inputs"] == 1
    assert diff["activity_diff"]["branch_model_actions"] == 3

    # Stance shifts + graph provenance
    by_name = {row["stakeholder"]: row for row in diff["stance_shifts"]}
    merchants = by_name["Downtown Merchants"]
    assert merchants["baseline_stance"] == "opposing"
    assert merchants["branch_stance"] == "supportive"
    assert merchants["flipped"] is True
    assert merchants["sentiment_delta"] > 0
    assert merchants["source_citations"], "Expected graph provenance citations for Downtown Merchants"
    assert any("delivery fees" in c["fact"] for c in merchants["source_citations"])

    watchdog = by_name["Budget Watchdog"]
    assert watchdog["baseline_stance"] == "supportive"
    assert watchdog["branch_stance"] == "opposing"
    assert watchdog["flipped"] is True

    maya = by_name["Maya Lin"]
    assert maya["baseline_stance"] == "supportive"
    assert maya["branch_stance"] == "supportive"
    assert maya["flipped"] is False
    assert diff["stance_summary"]["flipped_count"] == 2

    # Objections resolved vs new risks emerged
    obj = diff["objection_diff"]
    assert obj["counts"]["resolved"] == 1
    assert obj["resolved_objections"][0]["stakeholder"] == "Downtown Merchants"
    assert obj["counts"]["new_risks"] == 1
    assert obj["new_risks"][0]["stakeholder"] == "Budget Watchdog"
    assert "shortfall" in obj["new_risks"][0]["text"].lower()

    # Forecast deltas
    fdiff = diff["forecast_diff"]
    assert fdiff["available"] is True
    adopted_row = next(r for r in fdiff["rows"] if r["metric"] == "Policy Adopted")
    assert adopted_row["baseline"] == 0.42
    assert adopted_row["branch"] == 0.68
    assert adopted_row["delta"] == 0.26


def test_counterfactual_validation_and_workspace_isolation(monkeypatch, tmp_path):
    app, storage, sims_dir = _setup_env(monkeypatch, tmp_path / "sec")
    client = app.test_client()

    configure_workspace(tmp_path / "workspace.db")
    try:
        with workspace_scope("ws_alpha"):
            _project, _graph_id, base_id = _seed_baseline_simulation(storage, sims_dir)

            # Validation errors
            assert client.post(f"/api/simulation/{base_id}/fork", json={"branch_label": "", "injected_event": "x"}).status_code == 400
            assert client.post(f"/api/simulation/{base_id}/fork", json={"branch_label": "ok", "injected_event": ""}).status_code == 400
            assert client.post(f"/api/simulation/{base_id}/fork", json={"branch_label": "ok", "injected_event": "x", "trigger_round": -1}).status_code == 400
            assert client.get(f"/api/simulation/compare?baseline_id={base_id}&branch_id={base_id}").status_code == 400
            assert client.get("/api/simulation/compare?baseline_id=../etc&branch_id=sim_other").status_code == 400

            fork_data = fork_simulation(base_id, branch_label="Branch Alpha", injected_event="Policy tweak A")
            branch_id = fork_data["simulation_id"]

        with workspace_scope("ws_beta"):
            with pytest.raises(WorkspaceDenied):
                fork_simulation(base_id, branch_label="Unauthorized", injected_event="Steal baseline")
            with pytest.raises(WorkspaceDenied):
                compare_simulations(base_id, branch_id, storage=storage)
            with pytest.raises(WorkspaceDenied):
                list_simulation_branches(base_id)
    finally:
        configure_workspace(None)


def test_fork_simulation_inherits_workflow_binding_only_when_baseline_bound(monkeypatch, tmp_path):
    app, storage, sims_dir = _setup_env(monkeypatch, tmp_path / "wf_fork")
    _project, _graph_id, base_id = _seed_baseline_simulation(storage, sims_dir)
    client = app.test_client()
    ledger = app.extensions["workflow_ledger"]

    # 1. Unbound baseline -> forked simulation remains unbound (no authorization bypass)
    assert client.get(f"/api/execution/resolve?resource=simulation:{base_id}").get_json()["data"]["workflow_id"] is None
    unbound_resp = client.post(
        f"/api/simulation/{base_id}/fork",
        json={
            "branch_label": "Unbound counterfactual",
            "injected_event": "City pauses toll collection for one month.",
            "trigger_round": 0,
        },
    )
    assert unbound_resp.status_code == 201, unbound_resp.get_data(as_text=True)
    unbound_fork_id = unbound_resp.get_json()["data"]["simulation_id"]
    assert client.get(f"/api/execution/resolve?resource=simulation:{unbound_fork_id}").get_json()["data"]["workflow_id"] is None

    start_unbound = client.post(
        "/api/simulation/start",
        json={"simulation_id": unbound_fork_id, "platform": "twitter", "max_rounds": 1},
    )
    assert start_unbound.status_code == 428
    assert start_unbound.get_json()["error"] == "authorization_required"

    # 2. Workflow-bound baseline -> forked simulation (and chained forks) bind to the same workflow_id
    record = ledger.authorize(
        provider="openai",
        model="test-model",
        base_url="https://provider.invalid/v1",
        request_key="fork-binding-test",
        input_description="counterfactual fork binding test",
        max_requests=10,
        max_seconds=120,
        confirmed=True,
        resources=[f"simulation:{base_id}"],
    )
    wid = record["workflow_id"]
    assert client.get(f"/api/execution/resolve?resource=simulation:{base_id}").get_json()["data"]["workflow_id"] == wid

    bound_resp = client.post(
        f"/api/simulation/{base_id}/fork",
        json={
            "branch_label": "Bound counterfactual",
            "injected_event": "City grants off-peak commercial toll rebates.",
            "trigger_round": 0,
        },
    )
    assert bound_resp.status_code == 201, bound_resp.get_data(as_text=True)
    bound_fork_id = bound_resp.get_json()["data"]["simulation_id"]
    assert client.get(f"/api/execution/resolve?resource=simulation:{bound_fork_id}").get_json()["data"]["workflow_id"] == wid

    chained_resp = client.post(
        f"/api/simulation/{bound_fork_id}/fork",
        json={
            "branch_label": "Chained bound counterfactual",
            "injected_event": "Transit agency doubles express bus frequency in round 2.",
            "trigger_round": 2,
        },
    )
    assert chained_resp.status_code == 201, chained_resp.get_data(as_text=True)
    chained_fork_id = chained_resp.get_json()["data"]["simulation_id"]
    assert client.get(f"/api/execution/resolve?resource=simulation:{chained_fork_id}").get_json()["data"]["workflow_id"] == wid
