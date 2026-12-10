"""Focused regression suite for Slice C live hardening:
- Interactive Web Brief exporter (original/authority/summary sources & action_args)
- Portable `.crowdlens.zip` bundle export/import (full artifacts, case scope, keyword_only)
- Counterfactual branching & diff (QUOTE_POST, ForecastSynthesizer schema, prepare guard, live run_state)
- Case prediction snapshots & Calibration Ledger (evidence_only/unavailable filtering, finite guard, mutate_case)
- CLI & MCP calibration SQLite ControlDatabase discovery + legacy JSON fallback
- Domain Arenas (Step 1 Fast-Track project requirement fallback & distinct Negotiation parties)
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest

from app import cli, create_app, mcp_server
from app.api.report import _record_case_snapshot
from app.config import Config
from app.models.case import CaseManager, build_prediction_snapshot
from app.models.project import ProjectManager, ProjectStatus
from app.services.arena_engine import _run_negotiation_arena, run_arena
from app.services.bundle_service import export_project_bundle, import_project_bundle
from app.services.calibration_ledger import (
    CalibrationError,
    compute_brier_metrics,
    record_case_outcome,
)
from app.services.counterfactual_service import (
    CounterfactualError,
    compare_simulations,
    fork_simulation,
    list_simulation_branches,
)
from app.services.proposal_store import proposal_digest
from app.services.report_agent import (
    Report,
    ReportManager,
    ReportOutline,
    ReportSection,
    ReportStatus,
)
from app.services.report_semantics import current_review
from app.services.simulation_manager import SimulationManager, SimulationState, SimulationStatus
from app.services.simulation_runner import RunnerStatus, SimulationRunState, SimulationRunner
from app.services.source_scope import resolve_source_scope, source_scope
from app.services.web_brief_exporter import build_web_brief_payload
from app.services.workspace import register
from app.storage import SqliteGraphStorage, create_graph_storage
from app.storage.control_db import ControlDatabase
from app.storage.embedding_service import EmbeddingProviderInfo


class _DeterministicNER:
    def __init__(self, payload):
        self.payload = payload

    def extract(self, text, ontology):
        return dict(self.payload)

    def extract_batch(self, chunks, ontology):
        return [dict(self.payload) for _ in chunks]


class _FakeOllamaEmbeddingService:
    """Simulates an active EMBEDDING_PROVIDER=ollama service without network calls."""

    def __init__(self, *, provider="ollama", model="nomic-embed-text", dimensions=768):
        self.provider = provider
        self.model = model
        self.dimensions = dimensions
        self.info = EmbeddingProviderInfo(
            provider=provider,
            model=model,
            dimensions=dimensions,
            base_url="http://127.0.0.1:11434",
        )

    @property
    def enabled(self) -> bool:
        return self.provider != "none"

    def provider_id(self) -> str:
        return self.info.provider_id

    def embed(self, text: str):
        return [0.1] * self.dimensions

    def embed_batch(self, texts):
        return [[0.1] * self.dimensions for _ in texts]

    def health_status(self):
        return {
            "provider": self.provider,
            "model": self.model,
            "dimensions": self.dimensions,
            "provider_id": self.info.provider_id,
            "healthy": True,
            "mode": "vector",
        }


def _setup_isolated_app(monkeypatch, base_dir: Path, *, ner_payload=None, embedding_service=None):
    uploads = base_dir / "uploads"
    projects_dir = uploads / "projects"
    sims_dir = uploads / "simulations"
    reports_dir = uploads / "reports"
    cases_dir = uploads / "cases"
    for d in (projects_dir, sims_dir, reports_dir, cases_dir):
        d.mkdir(parents=True, exist_ok=True)

    control_db = uploads / "crowdlens.db"
    graph_db = uploads / "graph.db"

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads))
    monkeypatch.setattr(Config, "CONTROL_DB_PATH", str(control_db))
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_DB_PATH", str(graph_db))
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", embedding_service.provider if embedding_service else "none")
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "GRAPH_EMBEDDING_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "STARTUP_STATUS_CHECK", False)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "openai")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "test-model")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key-never-called")
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr(CaseManager, "CASES_DIR", str(cases_dir))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(SimulationRunner, "RUN_STATE_DIR", str(sims_dir))
    monkeypatch.setattr(SimulationRunner, "_run_states", {})
    monkeypatch.setattr(ReportManager, "_get_reports_dir", classmethod(lambda cls: str(reports_dir)))

    sample_ner = ner_payload or {
        "entities": [
            {"name": "Transit Authority", "type": "Organization"},
            {"name": "Peak Toll Plan", "type": "Policy"},
            {"name": "Merchant Guild", "type": "Group"},
        ],
        "relations": [
            {
                "source": "Transit Authority",
                "target": "Peak Toll Plan",
                "type": "SUPPORTS",
                "fact": "Transit Authority supports Peak Toll Plan projecting $20M annual revenue.",
            },
            {
                "source": "Merchant Guild",
                "target": "Peak Toll Plan",
                "type": "OPPOSES",
                "fact": "Merchant Guild opposes Peak Toll Plan citing delivery surcharges.",
            },
        ],
    }

    storage_kwargs = {"ner_extractor": _DeterministicNER(sample_ner)}
    if embedding_service is not None:
        storage_kwargs["embedding_service"] = embedding_service

    monkeypatch.setattr(
        "app.storage.create_graph_storage",
        partial(create_graph_storage, **storage_kwargs),
    )

    app = create_app()
    app.config["UPLOAD_FOLDER"] = str(uploads)
    app.config["CONTROL_DB_PATH"] = str(control_db)
    app.config["GRAPH_BACKEND"] = "sqlite"
    app.config["GRAPH_DB_PATH"] = str(graph_db)

    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    return app, storage, uploads


# ---------------------------------------------------------------------------
# 1. Interactive Web Brief Exporter
# ---------------------------------------------------------------------------


def test_web_brief_extracts_original_authority_unpacked_summary_sources_and_action_args():
    summary_source_card = {
        "evidence_id": "episode:ep_sum_1",
        "filename": "/private/host/brief_annex.pdf",
        "origin": "source_document",
        "excerpt": "Annex B confirms a 15-minute peak delivery window exemption.",
        "source_hash": hashlib.sha256(b"Annex B confirms a 15-minute peak delivery window exemption.").hexdigest(),
        "locator": {"page": 7, "chunk_index": 3},
    }
    report = Report(
        report_id="rep_wb_slice_c",
        simulation_id="sim_wb_slice_c",
        graph_id="graph_wb_slice_c",
        simulation_requirement="Assess transit fee proposal.",
        status=ReportStatus.COMPLETED,
        outline=ReportOutline(
            title="Transit Brief",
            summary="Revised summary prose that must NOT appear as a fake Source document.",
            sections=[ReportSection(title="Findings", content="Key finding.")],
        ),
        markdown_content="## Findings\n\nKey finding.\n",
        source_grounding={
            "report_contract": "report-grounding-v1",
            "original_sources": [
                {
                    "evidence_id": "episode:ep_orig_1",
                    "filename": "/secret/local/staff_report.pdf",
                    "origin": "source_document",
                    "excerpt": "Staff report estimates $550M in annual transit capital revenue.",
                    "locator": {"page": 2, "chunk_index": 0},
                }
            ],
            "authority_sources": [
                {
                    "evidence_id": "authority:abc123",
                    "citation": "R. v. Transit Authority, 2025 SCC 14",
                    "origin": "supplied_primary_text",
                    "excerpt": "Municipal tolling powers require explicit statutory delegation.",
                    "locator": {"paragraphs": ["12"]},
                }
            ],
            "simulation_activity": {
                "summary": {
                    "model_actions": 4,
                    "initial_posts": 0,
                    "scheduled_events": 0,
                    "unique_posts": 4,
                    "total_actions": 4,
                },
                "actions": [
                    {
                        "reference": "twitter:trace:1",
                        "agent_name": "Dana Park",
                        "platform": "twitter",
                        "round": 1,
                        "action_type": "QUOTE_POST",
                        "origin": "model_action",
                        "action_args": {"quote_content": "Quoting the toll plan: delivery windows must be exempt!"},
                    },
                    {
                        "reference": "reddit:trace:2",
                        "agent_name": "Omar Ali",
                        "platform": "reddit",
                        "round": 1,
                        "action_type": "CREATE_POST",
                        "origin": "model_action",
                        "action_args": {"content": "Express buses need guaranteed headway before tolls begin."},
                    },
                    {
                        "reference": "reddit:trace:3",
                        "agent_name": "Priya Shah",
                        "platform": "reddit",
                        "round": 2,
                        "action_type": "CREATE_COMMENT",
                        "origin": "model_action",
                        "action_args": {"comment": "Agreed — small couriers cannot absorb double-tolling."},
                    },
                    {
                        "reference": "twitter:trace:4",
                        "agent_name": "Leo Chen",
                        "platform": "twitter",
                        "round": 2,
                        "action_type": "REPLY",
                        "origin": "model_action",
                        "action_args": {"text": "Night delivery slots could ease peak congestion."},
                    },
                ],
            },
        },
        revision={
            "summary_sources": [
                {
                    "text": "Revised summary prose that must NOT appear as a fake Source document.",
                    "start": 0,
                    "end": 69,
                    "sources": [summary_source_card],
                },
                {
                    "text": "Wrapper with empty nested sources must also never leak.",
                    "start": 0,
                    "end": 10,
                    "sources": [],
                },
            ]
        },
    )

    payload = build_web_brief_payload(report)
    evidence = payload["evidence"]
    excerpts = [item["excerpt"] for item in evidence]
    filenames = [item["filename"] for item in evidence]

    assert any("$550M in annual transit capital revenue" in e for e in excerpts)
    assert any("explicit statutory delegation" in e for e in excerpts)
    assert any("15-minute peak delivery window exemption" in e for e in excerpts)
    assert not any("Revised summary prose that must NOT appear" in e for e in excerpts)
    assert not any("Wrapper with empty nested sources" in e for e in excerpts)
    assert "staff_report.pdf" in filenames
    assert "brief_annex.pdf" in filenames
    assert "R. v. Transit Authority, 2025 SCC 14" in filenames
    assert all("/private/host/" not in fn and "/secret/local/" not in fn for fn in filenames)

    action_contents = [a["content"] for a in payload["activity"]["actions"]]
    assert action_contents == [
        "Quoting the toll plan: delivery windows must be exempt!",
        "Express buses need guaranteed headway before tolls begin.",
        "Agreed — small couriers cannot absorb double-tolling.",
        "Night delivery slots could ease peak congestion.",
    ]


# ---------------------------------------------------------------------------
# 2. Portable `.crowdlens.zip` Bundle Export & Import
# ---------------------------------------------------------------------------


def test_portable_bundle_roundtrips_full_artifacts_case_scope_and_sealed_provenance(monkeypatch, tmp_path):
    app_a, storage_a, uploads_a = _setup_isolated_app(monkeypatch, tmp_path / "machine_a")

    # Seed Case + Project + CaseVersion + Graph with case-scoped source episodes
    case_a = CaseManager.create_case(
        name="Transit Toll Litigation",
        simulation_requirement="Assess municipal toll authority and commuter pushback.",
        tags=["transit", "litigation"],
    )
    project_a = ProjectManager.create_project("Transit Toll Project")
    project_a.simulation_requirement = case_a.simulation_requirement
    project_a.case_id = case_a.case_id

    doc_text = "Transit Authority supports Peak Toll Plan projecting $20M annual revenue."
    doc_hash = hashlib.sha256(doc_text.encode("utf-8")).hexdigest()
    ver_a = CaseManager.create_version(
        case_a.case_id,
        project_id=project_a.project_id,
        documents=[{
            "document_id": "doc_toll_01",
            "filename": "staff_memo.md",
            "document_type": "factum",
            "hash": doc_hash,
            "size": len(doc_text),
            "text": doc_text,
            "path": str(uploads_a / "secret_host" / "staff_memo.md"),
        }],
    )
    graph_a = storage_a.create_graph("Transit Toll Graph")
    storage_a.add_text_batch(
        graph_a,
        [doc_text],
        chunk_metadata=[{
            "origin": "source_document",
            "case_id": case_a.case_id,
            "case_version_id": ver_a.version_id,
            "document_id": "doc_toll_01",
            "filename": "staff_memo.md",
            "document_type": "factum",
            "chunk_index": 0,
            "page": 1,
        }],
    )
    CaseManager.update_version(
        case_a.case_id,
        ver_a.version_id,
        graph_id=graph_a,
        build_profile={
            "per_document": [{
                "document_id": "doc_toll_01",
                "hash": doc_hash,
                "text_length": len(doc_text),
                "chunk_count": 1,
            }]
        },
        status="reported",
    )
    project_a.graph_id = graph_a
    project_a.case_version_id = ver_a.version_id
    project_a.case_version_number = ver_a.version_number
    project_a.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project_a)

    # Seed simulation with twitter_profiles.csv, run_state.json, twitter & reddit actions.jsonl
    sim_mgr = SimulationManager()
    sim_a_id = "sim_bundle_full_01"
    register("simulation", sim_a_id)
    sim_state = SimulationState(
        simulation_id=sim_a_id,
        project_id=project_a.project_id,
        graph_id=graph_a,
        status=SimulationStatus.COMPLETED,
        entities_count=3,
        profiles_count=2,
        current_round=3,
        config_generated=True,
    )
    sim_mgr._save_simulation_state(sim_state)
    sim_dir_a = Path(sim_mgr._get_simulation_dir(sim_a_id))
    (sim_dir_a / "simulation_config.json").write_text(
        json.dumps({
            "simulation_id": sim_a_id,
            "project_id": project_a.project_id,
            "graph_id": graph_a,
            "case_id": case_a.case_id,
            "case_version_id": ver_a.version_id,
            "simulation_requirement": case_a.simulation_requirement,
            "agent_configs": [{"agent_id": 0, "entity_name": "Merchant Guild", "stance": "opposing"}],
        }),
        encoding="utf-8",
    )
    (sim_dir_a / "twitter_profiles.csv").write_text(
        "user_id,name,username,description\n0,Merchant Guild,merchant_guild,Local merchants\n",
        encoding="utf-8",
    )
    (sim_dir_a / "run_state.json").write_text(
        json.dumps({
            "simulation_id": sim_a_id,
            "runner_status": "completed",
            "current_round": 3,
            "total_rounds": 3,
            "process_pid": 99999,
        }),
        encoding="utf-8",
    )
    (sim_dir_a / "twitter").mkdir(parents=True, exist_ok=True)
    (sim_dir_a / "twitter" / "actions.jsonl").write_text(
        json.dumps({
            "round": 1,
            "agent_id": 0,
            "agent_name": "Merchant Guild",
            "action_type": "QUOTE_POST",
            "origin": "model_action",
            "api_key": "sk-must-strip",
            "action_args": {"quote_content": "We oppose peak delivery surcharges."},
        }) + "\n",
        encoding="utf-8",
    )
    (sim_dir_a / "reddit").mkdir(parents=True, exist_ok=True)
    (sim_dir_a / "reddit" / "actions.jsonl").write_text(
        json.dumps({
            "round": 2,
            "agent_id": 1,
            "agent_name": "Transit Authority",
            "action_type": "CREATE_POST",
            "origin": "model_action",
            "action_args": {"content": "Toll funds express rail modernization."},
        }) + "\n",
        encoding="utf-8",
    )

    # Seed report with source_grounding, agent_log.jsonl, and sealed provenance.json + manifest.json
    rep_a_id = "report_bundle_full_01"
    register("report", rep_a_id)
    provenance_record = {
        "proposal_id": "prop_sealed_001",
        "ledger": [{"claim_id": "c1", "text": "Toll raises $20M annually."}],
        "findings": [],
    }
    provenance_record["proposal_digest"] = proposal_digest(provenance_record)
    report_a = Report(
        report_id=rep_a_id,
        simulation_id=sim_a_id,
        graph_id=graph_a,
        simulation_requirement=case_a.simulation_requirement,
        status=ReportStatus.NEEDS_REVIEW,
        markdown_content="# Transit Brief\n\n## Findings\n\nGrounded findings.\n",
        source_grounding={
            "report_contract": "report-grounding-v1",
            "graph_id": graph_a,
            "case_id": case_a.case_id,
            "case_version_id": ver_a.version_id,
            "status": "available",
            "original_sources": [{
                "evidence_id": "episode:ep1",
                "graph_id": graph_a,
                "case_id": case_a.case_id,
                "case_version_id": ver_a.version_id,
                "document_id": "doc_toll_01",
                "filename": "staff_memo.md",
                "excerpt": doc_text,
            }],
        },
        revision={
            "immutable": True,
            "proposal_id": provenance_record["proposal_id"],
            "proposal_digest": provenance_record["proposal_digest"],
        },
    )
    ReportManager.save_report(report_a)
    rep_dir_a = Path(ReportManager._get_report_folder(rep_a_id))
    (rep_dir_a / "agent_log.jsonl").write_text(
        json.dumps({"step": 1, "event": "outline_ready", "token": "secret-tok"}) + "\n",
        encoding="utf-8",
    )
    prov_bytes = json.dumps(provenance_record, sort_keys=True).encode("utf-8")
    (rep_dir_a / "provenance.json").write_bytes(prov_bytes)
    (rep_dir_a / "manifest.json").write_text(
        json.dumps({"provenance.json": hashlib.sha256(prov_bytes).hexdigest()}),
        encoding="utf-8",
    )

    bundle_bytes, _filename = export_project_bundle(project_a.project_id, storage=storage_a)

    with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "case.json" in names
        assert f"simulations/{sim_a_id}/twitter_profiles.csv" in names
        assert f"simulations/{sim_a_id}/run_state.json" in names
        assert f"simulations/{sim_a_id}/twitter/actions.jsonl" in names
        assert f"simulations/{sim_a_id}/reddit/actions.jsonl" in names
        assert f"reports/{rep_a_id}/agent_log.jsonl" in names
        assert f"reports/{rep_a_id}/provenance.json" in names
        assert f"reports/{rep_a_id}/manifest.json" in names
        for member in names:
            content = zf.read(member).decode("utf-8")
            assert "sk-must-strip" not in content
            assert "secret-tok" not in content
            assert "secret_host" not in content

    # Import onto completely fresh Machine B
    _app_b, storage_b, _uploads_b = _setup_isolated_app(monkeypatch, tmp_path / "machine_b")
    imported = import_project_bundle(bundle_bytes, storage=storage_b)

    assert imported["case_id"] and imported["case_id"] != case_a.case_id
    assert imported["case_version_id"] and imported["case_version_id"] != ver_a.version_id

    new_sim_id = imported["simulation_ids"][0]
    new_sim_dir = Path(SimulationManager()._get_simulation_dir(new_sim_id))
    assert (new_sim_dir / "twitter_profiles.csv").is_file()
    assert "merchant_guild" in (new_sim_dir / "twitter_profiles.csv").read_text(encoding="utf-8")
    assert (new_sim_dir / "run_state.json").is_file()
    run_state_b = json.loads((new_sim_dir / "run_state.json").read_text(encoding="utf-8"))
    assert run_state_b["simulation_id"] == new_sim_id
    assert run_state_b["runner_status"] == "completed"
    assert run_state_b["process_pid"] is None
    assert (new_sim_dir / "twitter" / "actions.jsonl").is_file()
    assert (new_sim_dir / "reddit" / "actions.jsonl").is_file()

    sim_cfg_b = SimulationManager().get_simulation_config(new_sim_id)
    assert sim_cfg_b["graph_id"] == imported["graph_id"]
    assert sim_cfg_b["project_id"] == imported["project_id"]
    assert sim_cfg_b["case_id"] == imported["case_id"]
    assert sim_cfg_b["case_version_id"] == imported["case_version_id"]

    new_rep_id = imported["report_ids"][0]
    rep_b = ReportManager.get_report(new_rep_id)
    assert rep_b is not None
    assert rep_b.source_grounding["graph_id"] == imported["graph_id"]
    assert rep_b.source_grounding["case_id"] == imported["case_id"]
    assert rep_b.source_grounding["case_version_id"] == imported["case_version_id"]
    assert rep_b.source_grounding["original_sources"][0]["graph_id"] == imported["graph_id"]

    # Evidence Workbench source_scope, resolve_source_scope, source_chunks, and source_inventory ALL succeed!
    resolved_direct = source_scope(rep_b.to_dict(), sim_cfg_b)
    resolved_inferred = resolve_source_scope(rep_b.to_dict(), sim_cfg_b)
    expected_scope = {
        "graph_id": imported["graph_id"],
        "case_id": imported["case_id"],
        "case_version_id": imported["case_version_id"],
    }
    assert resolved_direct == expected_scope
    assert resolved_inferred == expected_scope
    chunks_b = storage_b.get_source_chunks(**expected_scope)
    assert len(chunks_b) == 1
    inventory_b = storage_b.get_source_inventory(**expected_scope)
    assert inventory_b is not None and inventory_b[0]["chunk_count"] == 1

    # Sealed provenance & agent_log.jsonl survive intact -> current_review verifies cleanly!
    rep_dir_b = Path(ReportManager._get_report_folder(new_rep_id))
    assert (rep_dir_b / "agent_log.jsonl").is_file()
    assert (rep_dir_b / "provenance.json").is_file()
    assert (rep_dir_b / "manifest.json").is_file()
    review_b = current_review(rep_b, ReportManager._get_reports_dir())
    assert not any(i.get("code") == "proposal_review_unverified" for i in review_b["issues"])


def test_portable_bundle_import_on_active_ollama_embeddings_keeps_keyword_only_and_avoids_409(monkeypatch, tmp_path):
    # Machine A exports a SQLite graph snapshot (no embedding vectors stored in snapshot)
    _app_a, storage_a, _uploads_a = _setup_isolated_app(monkeypatch, tmp_path / "machine_a")
    project_a = ProjectManager.create_project("Keyword Only Export")
    project_a.simulation_requirement = "Assess stakeholder reaction to transit pricing."
    graph_a = storage_a.create_graph("Keyword Graph")
    storage_a.add_text(graph_a, "Transit Authority supports Peak Toll Plan while Merchant Guild opposes it.")
    project_a.graph_id = graph_a
    project_a.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project_a)
    sim_a = SimulationManager().create_simulation(project_a.project_id, graph_a)
    bundle_bytes, _ = export_project_bundle(project_a.project_id, storage=storage_a)

    # Machine B runs SqliteGraphStorage with EMBEDDING_PROVIDER=ollama active
    fake_ollama = _FakeOllamaEmbeddingService(provider="ollama", model="nomic-embed-text", dimensions=768)
    app_b, storage_b, _uploads_b = _setup_isolated_app(
        monkeypatch,
        tmp_path / "machine_b_ollama",
        embedding_service=fake_ollama,
    )
    imported = import_project_bundle(bundle_bytes, storage=storage_b)
    assert imported["embedding_mode"] == "keyword_only"

    proj_b = ProjectManager.get_project(imported["project_id"])
    assert proj_b.graph_build_settings["embedding_mode"] == "keyword_only"

    # Imported SQLite graph must NOT falsely claim ollama embeddings exist
    emb_info = storage_b.get_graph_embedding_info(imported["graph_id"])
    assert emb_info["provider"] == "none"
    assert emb_info["model"] == "keyword_only"
    assert emb_info["dimensions"] == 0
    emb_status = storage_b.get_embedding_status(imported["graph_id"])
    assert emb_status["compatible"] is True

    # Generating a report against the imported keyword-only graph must NOT fail with 409 missing embeddings
    from app.models.task import TaskManager

    ledger = app_b.extensions["workflow_ledger"]
    ledger.authorize(
        provider="openai",
        model="test-model",
        base_url="https://provider.invalid/v1",
        request_key="imported-ollama-kw-auth",
        input_description="imported keyword-only bundle report test",
        max_requests=10,
        max_seconds=120,
        confirmed=True,
        resources=[f"simulation:{imported['simulation_ids'][0]}"],
    )

    dispatched = []
    monkeypatch.setattr(TaskManager, "start_task", lambda self, tid, fn: dispatched.append((tid, fn)))
    client_b = app_b.test_client()
    gen_resp = client_b.post(
        "/api/report/generate",
        json={
            "simulation_id": imported["simulation_ids"][0],
            "evidence_only": False,
            "request_key": "imported-ollama-kw-test",
        },
    )
    assert gen_resp.status_code == 200, gen_resp.get_data(as_text=True)
    assert len(dispatched) == 1


# ---------------------------------------------------------------------------
# 3. Counterfactual Branching & Diff
# ---------------------------------------------------------------------------


def test_counterfactual_quote_post_forecast_probabilities_prepare_guard_and_live_run_state(monkeypatch, tmp_path):
    _app, storage, uploads = _setup_isolated_app(monkeypatch, tmp_path / "cf_hardening")
    sims_dir = uploads / "simulations"

    project = ProjectManager.create_project("Transit Counterfactual")
    project.simulation_requirement = "Assess downtown toll backlash and delivery exemptions."
    graph_id = storage.create_graph("Toll Graph")
    storage.add_text(graph_id, "Merchant Guild opposes Peak Toll Plan citing delivery surcharges.")
    project.graph_id = graph_id
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    manager = SimulationManager()

    # 3a. Unprepared simulation (no simulation_config.json) cannot be forked
    unprepared = manager.create_simulation(project.project_id, graph_id)
    with pytest.raises(
        CounterfactualError,
        match="Prepare the baseline simulation in Step 2 before forking a counterfactual branch.",
    ):
        fork_simulation(
            unprepared.simulation_id,
            branch_label="Should fail",
            injected_event="Injected event on unprepared shell",
        )

    # 3b. Empty simulation_config.json with 0 agent_configs and no profile files also fails cleanly
    empty_cfg_dir = Path(manager._get_simulation_dir(unprepared.simulation_id))
    (empty_cfg_dir / "simulation_config.json").write_text(
        json.dumps({"simulation_id": unprepared.simulation_id, "agent_configs": []}),
        encoding="utf-8",
    )
    with pytest.raises(
        CounterfactualError,
        match="Prepare the baseline simulation in Step 2 before forking a counterfactual branch.",
    ):
        fork_simulation(
            unprepared.simulation_id,
            branch_label="Still unprepared",
            injected_event="No agents yet",
        )

    # Prepare a real baseline simulation (marked stale RUNNING in state.json!)
    base_state = manager.create_simulation(project.project_id, graph_id)
    base_state.status = SimulationStatus.RUNNING
    base_state.current_round = 1
    base_state.config_generated = True
    manager._save_simulation_state(base_state)
    base_dir = sims_dir / base_state.simulation_id
    (base_dir / "simulation_config.json").write_text(
        json.dumps({
            "simulation_id": base_state.simulation_id,
            "project_id": project.project_id,
            "graph_id": graph_id,
            "simulation_requirement": project.simulation_requirement,
            "agent_configs": [
                {"agent_id": 0, "entity_name": "Merchant Guild", "entity_type": "Group", "stance": "opposing"},
                {"agent_id": 1, "entity_name": "Transit Authority", "entity_type": "Organization", "stance": "supportive"},
            ],
            "event_config": {"hot_topics": ["toll"], "initial_posts": [], "scheduled_events": []},
        }),
        encoding="utf-8",
    )

    fork_res = fork_simulation(
        base_state.simulation_id,
        branch_label="Waive morning deliveries",
        injected_event="City waives morning delivery surcharges for small retailers.",
        trigger_round=0,
    )
    branch_id = fork_res["simulation_id"]
    branch_state = manager.get_simulation(branch_id)
    branch_state.status = SimulationStatus.RUNNING  # Stale status in state.json
    branch_state.current_round = 1
    manager._save_simulation_state(branch_state)

    # Overlay live SimulationRunner run_state -> baseline completed at round 4, branch failed at round 3
    SimulationRunner._run_states[base_state.simulation_id] = SimulationRunState(
        simulation_id=base_state.simulation_id,
        runner_status=RunnerStatus.COMPLETED,
        current_round=4,
    )
    SimulationRunner._run_states[branch_id] = SimulationRunState(
        simulation_id=branch_id,
        runner_status=RunnerStatus.FAILED,
        current_round=3,
    )

    # 3c. QUOTE_POST actions using action_args.quote_content (fast_sim_runner / OASIS schema)
    (base_dir / "twitter").mkdir(parents=True, exist_ok=True)
    (base_dir / "twitter" / "actions.jsonl").write_text(
        json.dumps({
            "round": 2,
            "agent_id": 0,
            "agent_name": "Merchant Guild",
            "action_type": "QUOTE_POST",
            "origin": "model_action",
            "action_args": {
                "quoted_id": 1,
                "quote_content": "We strongly oppose this unfair toll; delivery surcharges create unacceptable risk.",
            },
        }) + "\n",
        encoding="utf-8",
    )
    branch_dir = sims_dir / branch_id
    (branch_dir / "twitter").mkdir(parents=True, exist_ok=True)
    (branch_dir / "twitter" / "actions.jsonl").write_text(
        json.dumps({
            "round": 2,
            "agent_id": 0,
            "agent_name": "Merchant Guild",
            "action_type": "QUOTE_POST",
            "origin": "model_action",
            "action_args": {
                "quoted_id": 1,
                "quote_content": "Huge relief! Waiving morning delivery fees is a fair compromise and we endorse it.",
            },
        }) + "\n",
        encoding="utf-8",
    )

    # 3d. Reports using ForecastSynthesizer's REAL schema (probabilities + numeric.point_estimate)
    for rep_id, sim_ref, p_pass, pt in (
        ("rep_cf_base_01", base_state.simulation_id, 0.35, 11.5),
        ("rep_cf_branch_01", branch_id, 0.72, 16.0),
    ):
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
                    "forecast_mode": "general",
                    "probabilities": [
                        {"outcome": "Toll passes", "probability": p_pass, "percent": f"{round(p_pass * 100)}%"},
                        {"outcome": "Toll blocked", "probability": round(1.0 - p_pass, 2)},
                    ],
                    "numeric": {"point_estimate": pt, "unit": "M USD"},
                },
            )
        )

    # Verify live status & round overlay in list_simulation_branches
    listed = list_simulation_branches(base_state.simulation_id)
    by_id = {b["simulation_id"]: b for b in listed["branches"]}
    assert by_id[base_state.simulation_id]["status"] == "completed"
    assert by_id[base_state.simulation_id]["current_round"] == 4
    assert by_id[branch_id]["status"] == "failed"
    assert by_id[branch_id]["current_round"] == 3

    # Verify QUOTE_POST stance flips + objection resolution + ForecastSynthesizer diff + live status overlay
    diff = compare_simulations(base_state.simulation_id, branch_id, storage=storage)
    assert diff["baseline"]["status"] == "completed"
    assert diff["baseline"]["current_round"] == 4
    assert diff["branch"]["status"] == "failed"
    assert diff["branch"]["current_round"] == 3

    shifts = {s["stakeholder"]: s for s in diff["stance_shifts"]}
    guild = shifts["Merchant Guild"]
    assert guild["baseline_stance"] == "opposing"
    assert guild["branch_stance"] == "supportive"
    assert guild["flipped"] is True
    assert guild["baseline_quotes"] and "unfair toll" in guild["baseline_quotes"][0]["text"]
    assert guild["branch_quotes"] and "fair compromise" in guild["branch_quotes"][0]["text"]
    assert diff["objection_diff"]["counts"]["resolved"] == 1

    fdiff = diff["forecast_diff"]
    assert fdiff["available"] is True
    rows = {r["metric"]: r for r in fdiff["rows"]}
    assert rows["Toll passes"]["baseline"] == 0.35
    assert rows["Toll passes"]["branch"] == 0.72
    assert rows["Toll passes"]["delta"] == pytest.approx(0.37, abs=1e-4)
    assert rows["point_estimate"]["baseline"] == 11.5
    assert rows["point_estimate"]["branch"] == 16.0
    assert rows["point_estimate"]["delta"] == pytest.approx(4.5, abs=1e-4)


# ---------------------------------------------------------------------------
# 4. Case Prediction Snapshots & Calibration Ledger
# ---------------------------------------------------------------------------


def test_case_snapshot_skips_evidence_only_and_unavailable_forecasts(monkeypatch, tmp_path):
    _app, storage, _uploads = _setup_isolated_app(monkeypatch, tmp_path / "snapshots")
    graph_id = storage.create_graph("Snapshot Graph")
    project = ProjectManager.create_project("Snapshot Project")
    project.graph_id = graph_id
    case = CaseManager.create_case("Snapshot Case", simulation_requirement="Predict passage")
    version = CaseManager.create_version(case.case_id, project_id=project.project_id, graph_id=graph_id)
    project.case_id = case.case_id
    project.case_version_id = version.version_id
    ProjectManager.save_project(project)

    sim = SimulationManager().create_simulation(project.project_id, graph_id)

    # 1. evidence_only report must NOT append a snapshot even if forecast dict is non-empty
    _record_case_snapshot(
        SimpleNamespace(
            report_id="rep_ev_only",
            simulation_id=sim.simulation_id,
            evidence_only=True,
            forecast={"status": "unavailable", "reason": "evidence_only", "probabilities": []},
        )
    )
    # 2. unavailable forecast must NOT append a snapshot
    _record_case_snapshot(
        SimpleNamespace(
            report_id="rep_unavail",
            simulation_id=sim.simulation_id,
            evidence_only=False,
            forecast={"status": "unavailable", "probabilities": [{"outcome": "Pass", "probability": 0.5}]},
        )
    )
    # 3. empty probabilities & no numeric point_estimate must NOT append a snapshot
    _record_case_snapshot(
        SimpleNamespace(
            report_id="rep_empty",
            simulation_id=sim.simulation_id,
            evidence_only=False,
            forecast={"status": "ready", "probabilities": [], "numeric": {}},
        )
    )
    assert CaseManager.get_version(case.case_id, version.version_id).prediction_snapshots == []

    # 4. real probabilities DO append a snapshot
    register("report", "rep_real_prob")
    _record_case_snapshot(
        SimpleNamespace(
            report_id="rep_real_prob",
            simulation_id=sim.simulation_id,
            evidence_only=False,
            forecast={
                "status": "ready",
                "probabilities": [
                    {"outcome": "Approved", "probability": 0.70},
                    {"outcome": "Rejected", "probability": 0.30},
                ],
            },
        )
    )
    # 5. numeric-only forecast with finite point_estimate DOES append a snapshot
    register("report", "rep_real_num")
    _record_case_snapshot(
        SimpleNamespace(
            report_id="rep_real_num",
            simulation_id=sim.simulation_id,
            evidence_only=False,
            forecast={"status": "ready", "probabilities": [], "numeric": {"point_estimate": 42.5}},
        )
    )

    snaps = CaseManager.get_version(case.case_id, version.version_id).prediction_snapshots
    assert len(snaps) == 2
    assert snaps[0]["Approved"] == 0.7
    assert snaps[1]["point_estimate"] == 42.5


def test_calibration_ledger_skips_empty_snapshots_rejects_nonfinite_and_serializes_concurrent_writes(
    monkeypatch, tmp_path
):
    app, storage, _uploads = _setup_isolated_app(monkeypatch, tmp_path / "cal_hardening")
    graph_id = storage.create_graph("Cal Graph")
    project = ProjectManager.create_project("Cal Project")
    project.graph_id = graph_id
    ProjectManager.save_project(project)

    case = CaseManager.create_case("Calibrated Case", simulation_requirement="Predict vote")
    real_snap = build_prediction_snapshot({
        "status": "ready",
        "probabilities": [
            {"outcome": "Approved", "probability": 0.80},
            {"outcome": "Rejected", "probability": 0.20},
        ],
        "numeric": {"point_estimate": 10.0},
    })
    empty_snap = build_prediction_snapshot({"status": "unavailable", "probabilities": []})

    # Version 1 has a real forecast followed by a trailing empty evidence-only snapshot
    v1 = CaseManager.create_version(
        case.case_id,
        project_id=project.project_id,
        graph_id=graph_id,
        prediction_snapshot=real_snap,
    )
    CaseManager.record_prediction_snapshot(case.case_id, v1.version_id, empty_snap)
    # Version 2 only has an empty snapshot
    v2 = CaseManager.create_version(
        case.case_id,
        project_id=project.project_id,
        graph_id=graph_id,
        prediction_snapshot=empty_snap,
    )
    assert v2.version_number == 2

    # Selecting without version_id skips v2 and v1's trailing empty snapshot -> scores accurately!
    res = record_case_outcome(
        case.case_id,
        actual_outcome="Approved",
        horizon="30d",
        actual_numeric_value=10.5,
        storage=storage,
    )
    assert res["outcome"]["scored"] is True
    assert res["outcome"]["version_id"] == v1.version_id
    assert res["outcome"]["metrics"]["brier_score"] == pytest.approx(0.04, abs=1e-4)
    assert res["outcome"]["metrics"]["numeric_abs_error"] == pytest.approx(0.5, abs=1e-4)

    # Selecting v1 explicitly also skips v1's trailing empty snapshot
    res_explicit = record_case_outcome(
        case.case_id,
        version_id=v1.version_id,
        actual_outcome="Approved",
        horizon="60d",
        storage=storage,
    )
    assert res_explicit["outcome"]["scored"] is True

    # Non-finite actual_numeric_value rejected cleanly in both record_case_outcome and compute_brier_metrics
    for bad_val in (float("nan"), float("inf"), float("-inf"), "NaN", "inf", "-Infinity"):
        with pytest.raises(CalibrationError, match="finite"):
            record_case_outcome(case.case_id, actual_outcome="Approved", actual_numeric_value=bad_val)
        with pytest.raises(CalibrationError, match="finite"):
            compute_brier_metrics(
                {"Approved": 0.8, "Rejected": 0.2},
                "Approved",
                point_estimate=10.0,
                actual_numeric_value=bad_val,
            )

    # Verify ControlDatabase.mutate_case is actually invoked and concurrent writes never lose outcomes
    repo = CaseManager._repository
    assert isinstance(repo, ControlDatabase)
    mutate_calls = []
    orig_mutate = repo.mutate_case

    def _spy_mutate(cid, mutator):
        mutate_calls.append(cid)
        return orig_mutate(cid, mutator)

    monkeypatch.setattr(repo, "mutate_case", _spy_mutate)

    def _worker(idx: int):
        return record_case_outcome(
            case.case_id,
            actual_outcome="Approved",
            horizon="90d",
            observed_summary=f"Concurrent observation #{idx}",
            storage=storage,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, range(6)))

    assert len(results) == 6
    assert len(mutate_calls) == 6
    persisted = CaseManager.get_case(case.case_id)
    # 2 earlier outcomes + 6 concurrent outcomes = 8 total, zero clobbering
    assert len(persisted.outcomes) == 8
    summaries = {o["observed_summary"] for o in persisted.outcomes}
    assert all(f"Concurrent observation #{i}" in summaries for i in range(6))


# ---------------------------------------------------------------------------
# 5. CLI & MCP Calibration ControlDatabase Discovery
# ---------------------------------------------------------------------------


def test_cli_and_mcp_calibration_discover_control_db_and_restore_repository(monkeypatch, tmp_path, capsys):
    _app, storage, uploads = _setup_isolated_app(monkeypatch, tmp_path / "live_ws")
    graph_id = storage.create_graph("Live Ledger Graph")
    project = ProjectManager.create_project("Live Ledger Project")
    project.graph_id = graph_id
    ProjectManager.save_project(project)

    case = CaseManager.create_case("Live DB Case", simulation_requirement="Predict policy launch")
    snap = build_prediction_snapshot({
        "status": "ready",
        "probabilities": [
            {"outcome": "Approved", "probability": 0.90},
            {"outcome": "Rejected", "probability": 0.10},
        ],
    })
    CaseManager.create_version(
        case.case_id,
        project_id=project.project_id,
        graph_id=graph_id,
        prediction_snapshot=snap,
    )
    record_case_outcome(case.case_id, actual_outcome="Approved", horizon="30d", storage=storage)

    # Confirm the case lives ONLY in crowdlens.db (NOT in legacy cases/*/case.json)
    assert (uploads / "crowdlens.db").is_file()
    assert not list((uploads / "cases").glob("*/case.json"))

    # Simulate cold CLI/MCP process where CaseManager._repository starts as None
    monkeypatch.setattr(CaseManager, "_repository", None)
    orig_cases_dir = CaseManager.CASES_DIR

    # 1. CLI with explicit --uploads-dir finds crowdlens.db
    rc = cli.main(["calibration", "--uploads-dir", str(uploads), "--json"])
    assert rc == 0
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["summary"]["total_cases"] == 1
    assert cli_payload["summary"]["total_scored_outcomes"] == 1
    assert cli_payload["summary"]["mean_brier_score"] == pytest.approx(0.01, abs=1e-4)
    assert CaseManager._repository is None
    assert CaseManager.CASES_DIR == orig_cases_dir

    # 2. MCP with explicit uploads_dir finds crowdlens.db
    mcp_payload = mcp_server.execute_tool("crowdlens_calibration_ledger", {"uploads_dir": str(uploads)})
    assert mcp_payload["summary"]["total_cases"] == 1
    assert mcp_payload["summary"]["total_scored_outcomes"] == 1
    assert mcp_payload["summary"]["mean_brier_score"] == pytest.approx(0.01, abs=1e-4)
    assert CaseManager._repository is None

    # 3. Default discovery (no uploads_dir) uses Config.CONTROL_DB_PATH
    rc_default = cli.main(["calibration", "--json"])
    assert rc_default == 0
    default_payload = json.loads(capsys.readouterr().out)
    assert default_payload["summary"]["total_scored_outcomes"] == 1
    mcp_default = mcp_server.execute_tool("crowdlens_calibration_ledger", {})
    assert mcp_default["summary"]["total_scored_outcomes"] == 1
    assert CaseManager._repository is None

    # 4. Fallback to legacy cases/*/case.json when no crowdlens.db exists
    legacy_uploads = tmp_path / "legacy_ws"
    legacy_case_dir = legacy_uploads / "cases" / "case_legacy_01"
    legacy_case_dir.mkdir(parents=True)
    (legacy_case_dir / "case.json").write_text(
        json.dumps({
            "case_id": "case_legacy_01",
            "name": "Legacy JSON Case",
            "simulation_requirement": "Legacy test",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
            "versions": [],
            "outcomes": [{
                "outcome_id": "out_leg_1",
                "horizon": "30d",
                "recorded_at": "2026-02-01T00:00:00Z",
                "scored": True,
                "metrics": {"brier_score": 0.09, "brier_skill_score": 0.64, "hit": True},
            }],
        }),
        encoding="utf-8",
    )
    legacy_mcp = mcp_server.execute_tool("crowdlens_calibration_ledger", {"uploads_dir": str(legacy_uploads)})
    assert legacy_mcp["summary"]["total_cases"] == 1
    assert legacy_mcp["summary"]["total_scored_outcomes"] == 1
    assert legacy_mcp["summary"]["mean_brier_score"] == pytest.approx(0.09, abs=1e-4)
    assert CaseManager._repository is None


# ---------------------------------------------------------------------------
# 6. Domain Arenas (Fast-Track prompt fallback & distinct Negotiation parties)
# ---------------------------------------------------------------------------


def test_domain_arenas_fast_track_requirement_fallback_and_distinct_negotiation_parties(monkeypatch, tmp_path):
    _app, storage, _uploads = _setup_isolated_app(monkeypatch, tmp_path / "arenas_ft")

    graph_id = storage.create_graph("Fast-Track Graph")
    storage.add_text(graph_id, "Transit Authority supports Peak Toll Plan while Merchant Guild opposes it.")

    real_prompt = (
        "Evaluate whether raising downtown congestion tolls by 20% triggers competitor rideshare "
        "switching before Q4 regulatory approval."
    )
    project = ProjectManager.create_project("Fast-Track Arena Project")
    project.graph_id = graph_id
    project.simulation_requirement = real_prompt
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    # Step 1 Fast-Track simulation shell: NO simulation_config.json on disk!
    sim_state = SimulationManager().create_simulation(project.project_id, graph_id)
    sim_dir = Path(SimulationManager()._get_simulation_dir(sim_state.simulation_id))
    assert not (sim_dir / "simulation_config.json").exists()

    # War Room falls back to project.simulation_requirement (not generic "Evaluate the primary decision proposal...")
    war_room = run_arena(
        sim_state.simulation_id,
        arena_type="red_team_war_room",
        storage=storage,
        params={"rounds": 2},
    )
    assert war_room["motion"] == real_prompt
    assert war_room["summary"]["blind_spots_probed"] >= 1

    # Negotiation Arena falls back to project.simulation_requirement (not generic "Commercial / legal settlement...")
    negotiation = run_arena(
        sim_state.simulation_id,
        arena_type="negotiation_arena",
        storage=storage,
        params={"rounds": 3},
    )
    assert negotiation["issue"] == real_prompt
    assert negotiation["parties"]["claimant"]["entity_uuid"] != negotiation["parties"]["respondent"]["entity_uuid"]

    # Exhaustive check: respondent NEVER equals claimant across all 2-participant stance combinations
    combos = [
        ("neutral", "supportive"),
        ("opposing", "neutral"),
        ("opposing", "opposing"),
        ("supportive", "supportive"),
        ("neutral", "neutral"),
    ]
    for s0, s1 in combos:
        participants = [
            {"entity_uuid": "u0", "entity_name": "Alpha Corp", "entity_type": "Org", "stance": s0, "facts": []},
            {"entity_uuid": "u1", "entity_name": "Beta Union", "entity_type": "Group", "stance": s1, "facts": []},
        ]
        res = _run_negotiation_arena(issue="Contract dispute", participants=participants, params={"rounds": 2})
        c = res["parties"]["claimant"]
        r = res["parties"]["respondent"]
        assert c["entity_uuid"] != r["entity_uuid"], f"Same party chosen for stances ({s0}, {s1}): {c} vs {r}"
        assert c["name"] != r["name"]


def test_bundle_import_normalizes_active_running_status_and_filters_other_version_outcomes(monkeypatch, tmp_path):
    """Codex P2: Mid-run bundle imports normalize active status to stopped and scope outcomes to the exported version."""
    _app_a, storage_a, uploads_a = _setup_isolated_app(monkeypatch, tmp_path / "bundle_p2_src")
    graph_id = storage_a.create_graph("Bundle P2 Graph")
    storage_a.add_text(graph_id, "Alpha opposes policy.")
    project = ProjectManager.create_project("Bundle P2 Project")
    project.graph_id = graph_id
    project.status = ProjectStatus.GRAPH_COMPLETED

    case = CaseManager.create_case("Multi-Version Case", simulation_requirement="Check versions")
    v1 = CaseManager.create_version(case.case_id, project_id=project.project_id, graph_id=graph_id)
    v2 = CaseManager.create_version(case.case_id, project_id="proj_other", graph_id="graph_other")
    project.case_id = case.case_id
    project.case_version_id = v1.version_id
    ProjectManager.save_project(project)

    case_obj = CaseManager.get_case(case.case_id)
    case_obj.outcomes = [
        {"outcome_id": "out_v1", "case_id": case.case_id, "version_id": v1.version_id, "version_number": 1, "actual_outcome": "Yes"},
        {"outcome_id": "out_v2", "case_id": case.case_id, "version_id": v2.version_id, "version_number": 2, "actual_outcome": "No"},
    ]
    CaseManager.save_case(case_obj)

    sim_mgr = SimulationManager()
    sim = sim_mgr.create_simulation(project.project_id, graph_id)
    sim.status = SimulationStatus.RUNNING
    sim.config_generated = True
    sim_mgr._save_simulation_state(sim)
    sim_dir = Path(sim_mgr._get_simulation_dir(sim.simulation_id))
    (sim_dir / "simulation_config.json").write_text(json.dumps({"simulation_id": sim.simulation_id, "project_id": project.project_id, "graph_id": graph_id}))
    (sim_dir / "run_state.json").write_text(json.dumps({
        "simulation_id": sim.simulation_id,
        "runner_status": "running",
        "twitter_running": True,
        "reddit_running": False,
        "process_pid": 42424,
    }))

    bundle_bytes, _manifest = export_project_bundle(project.project_id, storage=storage_a)

    _app_b, storage_b, _uploads_b = _setup_isolated_app(monkeypatch, tmp_path / "bundle_p2_dst")
    imported = import_project_bundle(bundle_bytes, storage=storage_b)
    imp_sim_id = imported["simulation_ids"][0]
    imp_sim_dir = Path(SimulationManager()._get_simulation_dir(imp_sim_id))
    imp_run = json.loads((imp_sim_dir / "run_state.json").read_text())
    assert imp_run["runner_status"] == "stopped"
    assert imp_run["twitter_running"] is False
    assert imp_run["reddit_running"] is False
    assert SimulationManager().get_simulation(imp_sim_id).status == SimulationStatus.STOPPED

    imp_case = CaseManager.get_case(imported["case_id"])
    assert len(imp_case.outcomes) == 1
    assert imp_case.outcomes[0]["outcome_id"] == "out_v1"
    assert imp_case.outcomes[0]["version_id"] == imported["case_version_id"]

