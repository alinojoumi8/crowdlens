"""Unmocked SQLite end-to-end provenance tests (Upload -> Graph -> Report -> Proposal -> HumanReview -> Accept)."""

from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import threading
import time
import zipfile

import pytest

from app import create_app
from app.api.evidence_proposals import default_embedder
from app.config import Config
from app.models.case import CaseManager
from app.models.project import ProjectManager
from app.models.task import TaskManager
from app.services.procedural_grounding import build_grounding
from app.services.report_agent import (
    Report,
    ReportAgent,
    ReportManager,
    ReportOutline,
    ReportSection,
    ReportStatus,
)
from app.services.report_grounding import CONTRACT, build_report_grounding, provenance_issues
from app.services.simulation_manager import SimulationManager
from app.services.simulation_runner import SimulationRunner
from app.services.source_completeness import freeze_review_sources
from app.services.source_retrieval import freeze_sources, retrieve_sources
from app.services.source_tracing import SourceIndex
from app.storage.embedding_service import EmbeddingService
from app.storage.sqlite_graph_storage import SqliteGraphStorage
from app.utils.draft_budget import DraftBudget


MARKDOWN_DOC = """# NYC Congestion Relief Zone Review (2025-2026)

## Verified Year-One Metrics
- Subway ridership rose 7%–9%; air pollution dropped 22%; crashes fell 7%.
- Crossing speeds rose 25% at the Lincoln Tunnel and 51% at the Holland Tunnel.

## Stakeholder Positions
- Subway & Bus Riders Coalition supports advancing the $12 peak toll, citing 7%–9% ridership gains and 22% cleaner air.
- New Jersey & Outer-Borough Commuter Alliance opposes the $12 peak toll and demands "expanded crossing credits" or a delay.
"""


class DeterministicOntologyGenerator:
    """Minimal deterministic ontology generator avoiding external LLM calls."""

    def generate(self, document_texts, simulation_requirement, additional_context=None):
        return {
            "entity_types": [
                {"name": "Organization", "description": "Policy agencies and coalitions"},
                {"name": "Policy", "description": "Pricing and transit policies"},
            ],
            "edge_types": [
                {"name": "SUPPORTS", "description": "Supports a policy"},
                {"name": "OPPOSES", "description": "Opposes a policy"},
            ],
            "analysis_summary": "Congestion pricing stakeholders and metrics.",
        }


class DeterministicNER:
    """Minimal deterministic NER/RE extractor counting invocations."""

    def __init__(self):
        self.calls = 0

    def extract(self, text, ontology):
        self.calls += 1
        return {
            "entities": [
                {"name": "MTA", "type": "Organization", "attributes": {}},
                {"name": "Subway & Bus Riders Coalition", "type": "Organization", "attributes": {}},
                {"name": "New Jersey & Outer-Borough Commuter Alliance", "type": "Organization", "attributes": {}},
                {"name": "Peak Toll $12", "type": "Policy", "attributes": {}},
            ],
            "relations": [
                {
                    "source": "Subway & Bus Riders Coalition",
                    "target": "Peak Toll $12",
                    "type": "SUPPORTS",
                    "fact": "Subway & Bus Riders Coalition supports Peak Toll $12 citing 7%–9% ridership gains and 22% cleaner air.",
                },
                {
                    "source": "New Jersey & Outer-Borough Commuter Alliance",
                    "target": "Peak Toll $12",
                    "type": "OPPOSES",
                    "fact": "New Jersey & Outer-Borough Commuter Alliance opposes Peak Toll $12 and demands expanded crossing credits.",
                },
            ],
        }

    def extract_batch(self, chunks, ontology):
        return [self.extract(chunk, ontology) for chunk in chunks]


class DeterministicProposalLLM:
    """Minimal fake LLM implementing the 3-phase evidence drafting & audit protocol."""

    model = "synthetic-sqlite-e2e"

    def __init__(self):
        self.phases = []

    def chat_json(self, messages, **kwargs):
        phase = messages[0]["content"].splitlines()[0]
        payload = json.loads(messages[1]["content"])
        self.phases.append(phase)

        if phase == "EVIDENCE_LEDGER_V1":
            source = payload["sources"][0]
            evidence_id = source["evidence_id"]
            return {
                "claims": [
                    {
                        "claim_id": "claim_01",
                        "kind": "source_statement",
                        "text": (
                            "The review records 7%–9% subway ridership gains and 22% cleaner air, "
                            'while commuter groups demand "expanded crossing credits" or a delay.'
                        ),
                        "attribution": "",
                        "citation_ids": [evidence_id],
                        "premise_claim_ids": [],
                        "quote": "",
                    }
                ],
                "gaps": [],
                "source_exclusions": [],
            }

        if phase == "EVIDENCE_DRAFT_V1":
            claim = payload["ledger"][0]
            return {
                "paragraphs": [
                    {
                        "text": claim["text"],
                        "kind": claim["kind"],
                        "claim_ids": [claim["claim_id"]],
                    }
                ],
                "section_summary": {
                    "text": (
                        "The review reports 22% cleaner air and 7%–9% ridership gains while "
                        'commuters seek "expanded crossing credits".'
                    ),
                    "claim_ids": [claim["claim_id"]],
                },
            }

        if phase == "EVIDENCE_AUDIT_V1":
            source_id = payload["audit_contract"]["valid_source_ids"][0]
            doc_id = payload["audit_contract"]["reviewed_document_ids"][0]
            claim_id = payload["audit_contract"]["reviewed_claim_ids"][0]
            summary_indices = payload["audit_contract"]["covered_summary_edit_indices"]
            return {
                "audit_protocol": "target_reviews_v1",
                "summary_consistent": True,
                "summary_assessment": {
                    "outcome": "consistent",
                    "detail": "The revised summary matches the 22% cleaner air and 7%–9% ridership metrics in the source.",
                    "evidence_ids": [source_id],
                },
                "claim_reviews": [
                    {
                        "claim_id": claim_id,
                        "outcome": "supported",
                        "evidence_ids": [source_id],
                        "detail": "All figures and quotations appear verbatim in the original Markdown source.",
                    }
                ],
                "paragraph_reviews": [
                    {
                        "target_index": 0,
                        "outcome": "supported",
                        "detail": "Matches the cited source window.",
                    }
                ],
                "summary_reviews": [
                    {
                        "target_index": idx,
                        "outcome": "supported",
                        "detail": "Matches the cited source window.",
                    }
                    for idx in summary_indices
                ],
                "document_reviews": [
                    {
                        "document_id": doc_id,
                        "outcome": "complete",
                        "detail": "All task-relevant metrics and stakeholder positions are covered.",
                    }
                ],
            }

        raise AssertionError(f"Unexpected proposal phase: {phase}")


def _wait_for_task(client, task_id, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/graph/task/{task_id}")
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        if data["status"] in {"completed", "failed"}:
            return data
        time.sleep(0.02)
    pytest.fail(f"Graph task {task_id} did not finish within {timeout}s")


def _wait_for_proposal(client, report_id, proposal_id, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/report/{report_id}/evidence-proposals/{proposal_id}")
        assert resp.status_code == 200
        data = resp.get_json()["data"]
        if data["state"] not in {"queued", "running"}:
            return data
        time.sleep(0.02)
    pytest.fail(f"Proposal {proposal_id} did not finish within {timeout}s")


def _join_workers():
    for thread in threading.enumerate():
        if thread.name == "evidence-proposal":
            thread.join(timeout=10)


@pytest.fixture
def sqlite_app(tmp_path, monkeypatch):
    uploads_dir = tmp_path / "uploads"
    projects_dir = uploads_dir / "projects"
    cases_dir = uploads_dir / "cases"
    sims_dir = uploads_dir / "simulations"
    reports_dir = uploads_dir / "reports"
    for directory in (uploads_dir, projects_dir, cases_dir, sims_dir, reports_dir):
        directory.mkdir(parents=True, exist_ok=True)

    saved_proj_repo = ProjectManager._repository
    saved_case_repo = CaseManager._repository
    saved_task_repo = TaskManager._repository
    saved_task_runtime = TaskManager._runtime
    saved_sim_repo = SimulationRunner._repository

    monkeypatch.setattr(Config, "STARTUP_STATUS_CHECK", False)
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_DB_PATH", str(tmp_path / "graph.db"))
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "CONTROL_DB_PATH", str(tmp_path / "crowdlens.db"))
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads_dir))
    monkeypatch.setattr(Config, "OASIS_SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "synthetic")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "synthetic-sqlite-e2e")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(Config, "JEV_EVIDENCE_MODE", "off")
    monkeypatch.setattr(Config, "JEV_RERANK_MODE", "off")
    monkeypatch.setattr(Config, "JEV_INTERVIEW_MODE", "off")

    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr(CaseManager, "CASES_DIR", str(cases_dir))
    monkeypatch.setattr(ReportManager, "REPORTS_DIR", str(reports_dir))
    monkeypatch.setattr(SimulationManager, "SIMULATION_DATA_DIR", str(sims_dir))
    monkeypatch.setattr(TaskManager, "_runtime", None)
    monkeypatch.setattr("app.api.graph.OntologyGenerator", DeterministicOntologyGenerator)

    class SqliteE2EConfig(Config):
        TESTING = True
        GRAPH_BACKEND = "sqlite"
        GRAPH_DB_PATH = str(tmp_path / "graph.db")
        EMBEDDING_PROVIDER = "none"
        CONTROL_DB_PATH = str(tmp_path / "crowdlens.db")
        UPLOAD_FOLDER = str(uploads_dir)
        OASIS_SIMULATION_DATA_DIR = str(sims_dir)
        AUTH_MODE = "local"
        NEO4J_URI = ""
        NEO4J_PASSWORD = ""

    app = create_app(SqliteE2EConfig)
    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    ner = DeterministicNER()
    storage._ner = ner
    proposal_llm = DeterministicProposalLLM()
    app.extensions["evidence_llm_factory"] = lambda _identifier: proposal_llm

    try:
        yield app, storage, ner, proposal_llm, sims_dir, reports_dir
    finally:
        _join_workers()
        runtime = TaskManager._runtime
        if runtime is not None:
            runtime.close()
        TaskManager._runtime = saved_task_runtime
        ProjectManager.configure_repository(saved_proj_repo)
        CaseManager.configure_repository(saved_case_repo)
        TaskManager.configure_repository(saved_task_repo)
        SimulationRunner.configure_repository(saved_sim_repo)


def test_upload_sqlite_graph_report_proposal_human_review_accept_e2e(sqlite_app):
    app, storage, ner, proposal_llm, sims_dir, reports_dir = sqlite_app
    client = app.test_client()

    # 0. Verify EMBEDDING_PROVIDER=none returns None from default_embedder().
    assert default_embedder() is None

    # 1. Authorize workflow with EMBEDDING_PROVIDER=none.
    doc_bytes = MARKDOWN_DOC.encode("utf-8")
    requirement = "Evaluate commuter and transit rider responses to a $12 peak toll."
    packet = {
        "files": [{"name": "nyc-review.md", "sha256": hashlib.sha256(doc_bytes).hexdigest()}],
        "requirement": requirement,
        "urls": [],
    }
    auth_resp = client.post(
        "/api/execution/authorize",
        json={
            "provider": "synthetic",
            "model": "synthetic-sqlite-e2e",
            "request_key": "sqlite-e2e-auth",
            "input_description": "SQLite provenance E2E fixture",
            "input_fingerprint": hashlib.sha256(
                json.dumps(packet, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            ).hexdigest(),
            "max_requests": 20,
            "max_seconds": 300,
            "confirmed": True,
        },
    )
    assert auth_resp.status_code == 201, auth_resp.get_json()
    workflow_id = auth_resp.get_json()["data"]["workflow_id"]

    # 2. Upload Markdown document and generate ontology.
    onto_resp = client.post(
        "/api/graph/ontology/generate",
        data={
            "files": (io.BytesIO(doc_bytes), "nyc-review.md"),
            "simulation_requirement": requirement,
            "project_name": "NYC Toll SQLite E2E",
            "workflow_id": workflow_id,
        },
        content_type="multipart/form-data",
    )
    assert onto_resp.status_code == 200, onto_resp.get_json()
    onto_data = onto_resp.get_json()["data"]
    project_id = onto_data["project_id"]
    case_id = onto_data["case_id"]
    case_version_id = onto_data["case_version_id"]
    document_id = onto_data["documents"][0]["document_id"]

    # 3. Build SQLite knowledge graph.
    build_resp = client.post(
        "/api/graph/build",
        json={"project_id": project_id, "graph_name": "NYC Toll Graph"},
    )
    assert build_resp.status_code == 200, build_resp.get_json()
    task_data = _wait_for_task(client, build_resp.get_json()["data"]["task_id"])
    assert task_data["status"] == "completed", task_data
    graph_id = task_data["result"]["graph_id"]
    assert ner.calls == 1

    # Verify stored SQLite episode origin, chunks, inventory, and freeze_review_sources.
    scope = {"graph_id": graph_id, "case_id": case_id, "case_version_id": case_version_id}
    chunks = storage.get_source_chunks(**scope)
    assert len(chunks) == 1
    assert chunks[0]["origin"] == "source_document"
    assert chunks[0]["document_id"] == document_id

    inventory = storage.get_source_inventory(**scope)
    assert isinstance(inventory, list) and len(inventory) == 1
    assert inventory[0]["document_id"] == document_id
    assert inventory[0]["chunk_count"] == 1
    assert inventory[0]["chunk_indices"] == [0]

    frozen = freeze_review_sources(storage, scope)
    assert len(frozen["sources"]) == 1
    assert frozen["rejected_sources"] == []

    # 4. Incremental no-op rebuild MUST preserve per_document inventory and skip NER.
    rebuild_resp = client.post("/api/graph/build", json={"project_id": project_id})
    assert rebuild_resp.status_code == 200, rebuild_resp.get_json()
    rebuild_task = _wait_for_task(client, rebuild_resp.get_json()["data"]["task_id"])
    assert rebuild_task["status"] == "completed", rebuild_task
    assert rebuild_task["message"] == "Graph already up to date"
    assert ner.calls == 1
    inventory_after = storage.get_source_inventory(**scope)
    assert inventory_after == inventory

    # 5. Create simulation and build real report-grounding-v1 source packet.
    sim_manager = SimulationManager()
    sim_state = sim_manager.create_simulation(
        project_id=project_id,
        graph_id=graph_id,
        enable_twitter=True,
        enable_reddit=False,
    )
    sim_dir = sims_dir / sim_state.simulation_id
    sim_config = {
        "simulation_id": sim_state.simulation_id,
        "project_id": project_id,
        "graph_id": graph_id,
        "case_id": case_id,
        "case_version_id": case_version_id,
        "report_mode": "prediction",
        "prediction_settings": {"activation_mode": "stochastic"},
    }
    (sim_dir / "simulation_config.json").write_text(json.dumps(sim_config), encoding="utf-8")

    grounding = build_report_grounding(storage, sim_config, graph_id, str(sim_dir))
    assert grounding["report_contract"] == CONTRACT
    assert grounding["status"] == "available"
    assert grounding["available_source_count"] == 1
    assert grounding["selected_source_count"] == 1
    assert grounding["original_sources"][0]["document_id"] == document_id

    # Save realistic multi-section report with paraphrased summary + report-grounding-v1.
    report_id = "report_sqlite_e2e"
    summary_passage = "Transit riders and commuters hold diverging views on the proposed toll."
    full_summary = f"{summary_passage} Additional simulation details remain unverified."
    outline = ReportOutline(
        title="NYC Congestion Pricing Evidence Report",
        summary=full_summary,
        sections=[
            ReportSection(
                title="Metrics and Objections",
                content="Stakeholders discussed toll impacts without verified figures.",
                description="Review recorded metrics and commuter objections.",
            ),
            ReportSection(
                title="Open Questions",
                content="Retail sales deltas were omitted from the source packet.",
                description="Summarize documented omissions.",
            ),
        ],
    )
    parent = Report(
        report_id=report_id,
        simulation_id=sim_state.simulation_id,
        graph_id=graph_id,
        simulation_requirement=requirement,
        status=ReportStatus.NEEDS_REVIEW,
        report_mode="prediction",
        outline=outline,
        markdown_content=outline.to_markdown(),
        created_at="2026-12-06T12:00:00",
        completed_at="2026-12-06T12:01:00",
        source_grounding=grounding,
    )
    ReportManager.save_report(parent)
    app.extensions["workflow_ledger"].bind(workflow_id, f"report:{report_id}")

    parent_dir = reports_dir / report_id
    parent_before = {p.name: p.read_bytes() for p in parent_dir.iterdir() if p.is_file()}

    # 6. Draft with sources: blank summary selection returns 400; exact passage succeeds to ready.
    proposals_url = f"/api/report/{report_id}/evidence-proposals"
    unmapped = client.post(
        proposals_url,
        json={"section_index": 1, "request_key": "e2e-no-summary"},
    )
    assert unmapped.status_code == 400
    assert unmapped.get_json()["error"] == "summary_selection_required"

    created = client.post(
        proposals_url,
        json={
            "section_index": 1,
            "request_key": "e2e-draft-1",
            "summary_selection": summary_passage,
        },
    )
    assert created.status_code == 202, created.get_json()
    proposal_id = created.get_json()["data"]["proposal_id"]

    proposal = _wait_for_proposal(client, report_id, proposal_id)
    _join_workers()
    assert proposal["state"] == "ready", proposal
    assert proposal["source_completeness"]["complete"] is True
    assert proposal["source_completeness"]["inventory_available"] is True
    assert proposal["source_completeness"]["documents"][0]["admitted_chunks"] == 1
    assert proposal["source_completeness"]["documents"][0]["expected_chunks"] == 1
    assert len(proposal["ledger"]) == 1
    assert "22%" in proposal["after"]["section"]
    assert "7%–9%" in proposal["after"]["section"]
    assert '"expanded crossing credits"' in proposal["after"]["section"]
    assert "[1]" in proposal["after"]["section"]
    assert "22%" in proposal["after"]["summary"]
    assert proposal_llm.phases == ["EVIDENCE_LEDGER_V1", "EVIDENCE_DRAFT_V1", "EVIDENCE_AUDIT_V1"]

    # 7. HumanClaimReview GET -> POST -> Export ZIP.
    reviews_url = f"{proposals_url}/{proposal_id}/human-reviews"
    review_view = client.get(reviews_url)
    assert review_view.status_code == 200, review_view.get_json()
    view_data = review_view.get_json()["data"]
    assert len(view_data["packet"]["claims"]) == 1
    assert len(view_data["packet"]["sources"]) == 1

    form = view_data["blank_form"]
    form["reviewer_id"] = "sqlite-e2e-reviewer"
    form["reviewer_kind"] = "human"
    form["claims"][0]["support"] = "supported"
    form["claims"][0]["rationale"] = "Confirmed 7%–9% ridership and 22% cleaner air in nyc-review.md."
    saved_review = client.post(reviews_url, json={"form": form, "expected_version": 0})
    assert saved_review.status_code == 200, saved_review.get_json()
    assert saved_review.get_json()["data"]["reviews"][0]["version"] == 1

    export_resp = client.get(f"{reviews_url}/export")
    assert export_resp.status_code == 200
    assert export_resp.mimetype in {"application/zip", "application/octet-stream"}
    with zipfile.ZipFile(io.BytesIO(export_resp.data)) as archive:
        names = set(archive.namelist())
        assert "reviews.jsonl" in names
        assert "history.json" in names
        assert "assessment.json" in names
        assert f"reviewer/packet_{proposal_id}.json" in names
        exported_forms = [json.loads(line) for line in archive.read("reviews.jsonl").decode("utf-8").splitlines()]
        assert exported_forms[0]["reviewer_id"] == "sqlite-e2e-reviewer"

    # 8. Save as new revision on a real report-grounding-v1 report with % figures & quotes.
    accepted = client.post(
        f"{proposals_url}/{proposal_id}/accept",
        json={"proposal_digest": proposal["proposal_digest"]},
    )
    assert accepted.status_code == 200, accepted.get_json()
    revision_id = accepted.get_json()["data"]["report_id"]
    assert revision_id != report_id

    revision = ReportManager.get_report(revision_id)
    assert revision is not None
    assert revision.status == ReportStatus.NEEDS_REVIEW
    assert revision.revision["immutable"] is True
    assert not any(issue.get("blocking") for issue in ReportManager.validate_report_output(revision))

    # Parent report directory must remain byte-identical.
    parent_after = {p.name: p.read_bytes() for p in parent_dir.iterdir() if p.is_file()}
    assert parent_after == parent_before

    # 9. Anti-hallucination negative checks on revised report-grounding-v1 validation.
    invented_pct = deepcopy(revision)
    invented_pct.outline.sections[0].content = "Air pollution dropped 88% in year one. [1]"
    invented_pct.markdown_content = invented_pct.outline.to_markdown()
    assert any(
        i["code"] == "forecast_probability_mismatch" and i["blocking"]
        for i in provenance_issues(invented_pct.markdown_content, invented_pct.source_grounding, invented_pct.forecast, report=invented_pct)
    )

    uncited_pct = deepcopy(revision)
    uncited_pct.outline.sections[0].content = "Air pollution dropped 22% in year one."
    uncited_pct.markdown_content = uncited_pct.outline.to_markdown()
    assert any(
        i["code"] == "forecast_probability_mismatch" and i["blocking"]
        for i in provenance_issues(uncited_pct.markdown_content, uncited_pct.source_grounding, uncited_pct.forecast, report=uncited_pct)
    )

    invented_quote = deepcopy(revision)
    invented_quote.outline.sections[0].content = 'Drivers promised "free bridges forever". [1]'
    invented_quote.markdown_content = invented_quote.outline.to_markdown()
    assert any(
        i["code"] == "unverified_quotation" and i["blocking"]
        for i in provenance_issues(invented_quote.markdown_content, invented_quote.source_grounding, invented_quote.forecast, report=invented_quote)
    )

    tampered_card = deepcopy(revision)
    tampered_card.outline.sections[0].evidence_cards[0]["window_hash"] = "0" * 64
    assert any(
        i["code"] == "forecast_probability_mismatch" and i["blocking"]
        for i in provenance_issues(tampered_card.markdown_content, tampered_card.source_grounding, tampered_card.forecast, report=tampered_card)
    )


def test_legacy_sqlite_null_origin_row_backward_compat(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "GRAPH_EXTRACTION_CACHE_ENABLED", False)
    db_path = tmp_path / "legacy_graph.db"
    storage = SqliteGraphStorage(
        db_path=db_path,
        embedding_service=EmbeddingService(provider="none"),
        ner_extractor=DeterministicNER(),
    )
    graph_id = storage.create_graph("Legacy Null Origin Graph")
    case_id = "case_legacy_null"
    case_version_id = "casever_legacy_null"
    scope = {"graph_id": graph_id, "case_id": case_id, "case_version_id": case_version_id}

    legacy_text = (
        "MOTION RECORD OF THE DEFENDANTS\n"
        "Motion to set aside an injunction.\n"
        "Air pollution dropped 22% during the pilot."
    )
    sim_text = (
        "MOTION RECORD OF THE PLAINTIFFS\n"
        "Motion to set aside an injunction.\n"
        "Simulated commentary claiming something else."
    )

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO episodes (
                uuid, graph_id, data, processed, origin, case_id, case_version_id,
                document_id, filename, document_type, chunk_index, page, paragraph, created_at
            ) VALUES (?, ?, ?, 1, NULL, ?, ?, ?, ?, ?, 0, 1, 1, '2026-12-06T00:00:00+00:00')
            """,
            ("ep_legacy_null", graph_id, legacy_text, case_id, case_version_id, "doc_legacy", "legacy.md", "motion_record"),
        )
        conn.execute(
            """
            INSERT INTO episodes (
                uuid, graph_id, data, processed, origin, case_id, case_version_id,
                document_id, filename, document_type, chunk_index, page, paragraph, created_at
            ) VALUES (?, ?, ?, 1, 'simulation', ?, ?, ?, ?, ?, 0, 1, 1, '2026-12-06T00:00:00+00:00')
            """,
            ("ep_simulation", graph_id, sim_text, case_id, case_version_id, "doc_sim", "sim.md", "other"),
        )
        conn.execute(
            """
            INSERT INTO episodes (
                uuid, graph_id, data, processed, origin, case_id, case_version_id,
                document_id, filename, document_type, chunk_index, page, paragraph, created_at
            ) VALUES (?, ?, ?, 1, '', ?, ?, ?, ?, ?, 0, 1, 1, '2026-12-06T00:00:00+00:00')
            """,
            ("ep_empty_origin", graph_id, sim_text, case_id, case_version_id, "doc_empty", "empty.md", "other"),
        )
        conn.commit()

    chunks = storage.get_source_chunks(**scope)
    by_uuid = {row["uuid"]: row for row in chunks}
    assert by_uuid["ep_legacy_null"]["origin"] == "source_document"
    assert by_uuid["ep_simulation"]["origin"] == "simulation"
    assert by_uuid["ep_empty_origin"]["origin"] == ""

    covers = storage.get_document_covers(**scope)
    assert any(row["uuid"] == "ep_legacy_null" and row["origin"] == "source_document" for row in covers)

    # All 4 provenance readers must admit the legacy NULL-origin row and reject 'simulation' and ''.
    corpus = freeze_sources(chunks, scope)
    assert [s["episode_id"] for s in corpus["sources"]] == ["ep_legacy_null"]

    index = SourceIndex(chunks, scope)
    assert [s["episode_id"] for s in index.sources] == ["ep_legacy_null"]

    packet = build_report_grounding(storage, scope, graph_id, str(tmp_path))
    assert packet["status"] == "available"
    assert [s["episode_id"] for s in packet["original_sources"]] == ["ep_legacy_null"]

    procedural = build_grounding(covers, graph_id, case_id, case_version_id)
    assert procedural["status"] == "anchored"
    assert procedural["anchors"][0]["moving_role"] == "defendants"
    assert procedural["anchors"][0]["episode_id"] == "ep_legacy_null"

    # Defense-in-depth: raw dicts with explicit 'origin': None must also be handled directly.
    raw_rows = [
        {**scope, "uuid": "raw_null", "document_id": "doc_raw", "data": legacy_text, "origin": None, "page": 1},
        {**scope, "uuid": "raw_sim", "document_id": "doc_sim", "data": sim_text, "origin": "simulation", "page": 1},
        {**scope, "uuid": "raw_empty", "document_id": "doc_empty", "data": sim_text, "origin": "", "page": 1},
    ]
    assert [s["episode_id"] for s in freeze_sources(raw_rows, scope)["sources"]] == ["raw_null"]
    assert [s["episode_id"] for s in SourceIndex(raw_rows, scope).sources] == ["raw_null"]
    assert build_grounding(raw_rows, graph_id, case_id, case_version_id)["status"] == "anchored"

    class RawNullStorage:
        def get_source_chunks(self, **_scope):
            return [
                {**scope, "uuid": "raw_blank", "document_id": "doc_blank", "data": "   ", "origin": None},
                {**scope, "uuid": "raw_sim_blank", "document_id": "doc_sim", "data": "   ", "origin": "simulation"},
            ]

    review_corpus = freeze_review_sources(RawNullStorage(), scope)
    assert [r["document_id"] for r in review_corpus["rejected_sources"]] == ["doc_blank"]


def test_report_agent_resolves_scope_and_none_embedder_limitation(sqlite_app):
    app, storage, _ner, _llm, sims_dir, _reports_dir = sqlite_app

    # Create project + case + version linked to a real SQLite graph.
    project = ProjectManager.create_project("Scope Resolution Project")
    case = CaseManager.create_case(name=project.name, simulation_requirement="Test scope resolution")
    graph_id = storage.create_graph("Scope Graph")
    version = CaseManager.create_version(
        case_id=case.case_id,
        project_id=project.project_id,
        graph_id=graph_id,
        documents=[{"filename": "note.md", "text": "Air pollution dropped 22%."}],
    )
    project.case_id = case.case_id
    project.case_version_id = version.version_id
    project.graph_id = graph_id
    ProjectManager.save_project(project)

    # Simulation config omits case_id and case_version_id (mirrors existing saved runs).
    agent = ReportAgent.__new__(ReportAgent)
    agent.graph_id = graph_id
    agent.simulation_id = "sim_legacy_config"
    agent.simulation_config = {"project_id": project.project_id, "graph_id": graph_id}

    resolved = agent._resolve_source_scope()
    assert resolved == {
        "graph_id": graph_id,
        "case_id": case.case_id,
        "case_version_id": version.version_id,
    }

    # With default_embedder() == None (EMBEDDING_PROVIDER=none), retrieve_sources reports
    # 'semantic_retrieval_unavailable' rather than 'remote_embeddings_skipped'.
    scope = dict(resolved)
    corpus = freeze_sources(
        [{**scope, "uuid": "ep_1", "document_id": "doc_1", "data": "Air pollution dropped 22%.", "origin": "source_document"}],
        scope,
    )
    packet = retrieve_sources(corpus, ["air pollution"], budget=DraftBudget(), embedder=default_embedder())
    assert "semantic_retrieval_unavailable" in packet["limitations"]
    assert "remote_embeddings_skipped" not in packet["limitations"]
