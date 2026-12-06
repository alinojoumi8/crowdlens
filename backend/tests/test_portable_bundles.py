"""Tests for portable `.crowdlens.zip` project bundle export and import."""

from __future__ import annotations

from functools import partial
import io
import json
import os
from pathlib import Path
import stat
import zipfile

import pytest

from app import create_app
from app.config import Config
from app.models.project import ProjectManager, ProjectStatus
from app.services.bundle_service import (
    BUNDLE_SCHEMA_VERSION,
    BundleError,
    export_project_bundle,
    import_project_bundle,
)
from app.services.report_agent import Report, ReportManager, ReportOutline, ReportSection, ReportStatus
from app.services.simulation_manager import SimulationManager, SimulationState, SimulationStatus
from app.services.workspace import (
    WorkspaceDenied,
    configure as configure_workspace,
    register,
    workspace_scope,
)
from app.storage import SqliteGraphStorage, create_graph_storage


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
            {"name": "Metro Transit", "type": "Organization", "attributes": {"region": "North"}},
            {"name": "Off-Peak Pass", "type": "Policy", "attributes": {"discount": "25%"}},
            {"name": "Downtown Retailers", "type": "Organization", "attributes": {"sector": "Retail"}},
        ],
        "relations": [
            {
                "source": "Metro Transit",
                "target": "Off-Peak Pass",
                "type": "PROPOSES",
                "fact": "Metro Transit proposes an Off-Peak Pass to reduce rush-hour crowding.",
            },
            {
                "source": "Downtown Retailers",
                "target": "Off-Peak Pass",
                "type": "SUPPORTS",
                "fact": "Downtown Retailers support the Off-Peak Pass to boost midday foot traffic.",
            },
        ],
    }


def _configure_isolated_env(monkeypatch, base_dir: Path):
    uploads = base_dir / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    control_db = uploads / "crowdlens.db"
    graph_db = uploads / "graph.db"
    projects_dir = uploads / "projects"
    sims_dir = uploads / "simulations"
    reports_dir = uploads / "reports"
    for d in (projects_dir, sims_dir, reports_dir):
        d.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(uploads))
    monkeypatch.setattr(Config, "CONTROL_DB_PATH", str(control_db))
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "GRAPH_DB_PATH", str(graph_db))
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "LLM_API_KEY", None)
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
    monkeypatch.setattr(
        "app.storage.create_graph_storage",
        partial(create_graph_storage, ner_extractor=DeterministicNER(_sample_extraction())),
    )

    app = create_app()
    app.config["UPLOAD_FOLDER"] = str(uploads)
    app.config["CONTROL_DB_PATH"] = str(control_db)
    app.config["GRAPH_BACKEND"] = "sqlite"
    app.config["GRAPH_DB_PATH"] = str(graph_db)

    storage = app.extensions["neo4j_storage"]
    assert isinstance(storage, SqliteGraphStorage)
    return app, storage, uploads


def _seed_full_project(storage: SqliteGraphStorage, uploads: Path):
    project = ProjectManager.create_project("Off-Peak Transit Launch")
    project.simulation_requirement = "Assess commuter and retailer reactions to a 25% off-peak transit pass."
    project.ontology = {
        "entity_types": [{"name": "Organization"}, {"name": "Policy"}],
        "edge_types": [{"name": "PROPOSES"}, {"name": "SUPPORTS"}],
    }
    project.analysis_summary = "Balanced focus on riders and downtown businesses."
    # Include sensitive-looking host path and api_key fields to prove export strips them.
    project.files = [
        {
            "filename": "proposal.md",
            "original_filename": "proposal.md",
            "saved_filename": "abcd1234.md",
            "path": str(uploads / "secret_host_dir" / "proposal.md"),
            "size": 1024,
        }
    ]
    project.documents = [
        {
            "document_id": "doc_1",
            "filename": "proposal.md",
            "path": str(uploads / "secret_host_dir" / "proposal.md"),
            "api_key": "sk-must-never-leak",
            "text": "Metro Transit proposes an Off-Peak Pass.",
        }
    ]
    ProjectManager.save_extracted_text(project.project_id, "Metro Transit proposes an Off-Peak Pass to reduce rush-hour crowding.")
    ProjectManager.save_document_texts(project.project_id, project.documents)

    graph_id = storage.create_graph("Off-Peak Transit Graph", description="Portable smoke graph")
    storage.set_ontology(graph_id, project.ontology)
    storage.add_text(graph_id, "Metro Transit proposes an Off-Peak Pass to reduce rush-hour crowding.")
    project.graph_id = graph_id
    project.status = ProjectStatus.GRAPH_COMPLETED
    ProjectManager.save_project(project)

    sim_manager = SimulationManager()
    sim_id = "sim_seed00000001"
    register("simulation", sim_id)
    sim_state = SimulationState(
        simulation_id=sim_id,
        project_id=project.project_id,
        graph_id=graph_id,
        status=SimulationStatus.COMPLETED,
        entities_count=3,
        profiles_count=2,
        current_round=4,
        config_generated=True,
        forecast_mode="general",
    )
    sim_manager._save_simulation_state(sim_state)
    sim_dir = Path(sim_manager._get_simulation_dir(sim_id))
    (sim_dir / "simulation_config.json").write_text(
        json.dumps({"simulation_id": sim_id, "time_config": {"total_simulation_hours": 12}, "api_key": "sk-secret"}),
        encoding="utf-8",
    )
    (sim_dir / "reddit_profiles.json").write_text(
        json.dumps([{"user_id": 0, "name": "Metro Transit", "bio": "Transit operator"}]),
        encoding="utf-8",
    )

    root_report_id = "report_seed00000001"
    register("report", root_report_id)
    root_report = Report(
        report_id=root_report_id,
        simulation_id=sim_id,
        graph_id=graph_id,
        simulation_requirement=project.simulation_requirement,
        status=ReportStatus.COMPLETED,
        outline=ReportOutline(
            title="Off-Peak Transit Brief",
            summary="Retailers and commuters respond positively.",
            sections=[ReportSection(title="Key Findings", content="Midday foot traffic rises.")],
        ),
        markdown_content="# Off-Peak Transit Brief\n\n## Key Findings\n\nMidday foot traffic rises.\n",
        created_at="2026-12-05T10:00:00+00:00",
    )
    ReportManager.save_report(root_report)

    child_report_id = "report_seed00000002"
    register("report", child_report_id)
    child_report = Report(
        report_id=child_report_id,
        simulation_id=sim_id,
        graph_id=graph_id,
        simulation_requirement=project.simulation_requirement,
        status=ReportStatus.COMPLETED,
        markdown_content="# Off-Peak Transit Brief (Revised)\n\nUpdated with rider schedule notes.\n",
        revision={
            "parent_report_id": root_report_id,
            "root_report_id": root_report_id,
            "immutable": True,
        },
        created_at="2026-12-05T11:00:00+00:00",
    )
    ReportManager.save_report(child_report)

    return project, graph_id, sim_id, root_report_id, child_report_id


def test_portable_bundle_roundtrip_across_fresh_machines(monkeypatch, tmp_path):
    # Machine A: seed project, graph, simulation, and reports; export via HTTP API.
    app_a, storage_a, uploads_a = _configure_isolated_env(monkeypatch, tmp_path / "machine_a")
    project_a, graph_a, sim_a, root_rep_a, child_rep_a = _seed_full_project(storage_a, uploads_a)

    client_a = app_a.test_client()
    export_resp = client_a.get(f"/api/graph/project/{project_a.project_id}/export-bundle")
    assert export_resp.status_code == 200
    assert export_resp.mimetype == "application/octet-stream"
    assert ".crowdlens.zip" in export_resp.headers["Content-Disposition"]
    assert export_resp.headers["Cache-Control"] == "no-store"
    assert export_resp.headers["X-Content-Type-Options"] == "nosniff"
    bundle_bytes = export_resp.data

    # Inspect exported archive: verified manifest, zero host paths, zero secret leaks.
    with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "project.json" in names
        assert "graph.json" in names
        assert "extracted_text.txt" in names
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["schema_version"] == BUNDLE_SCHEMA_VERSION
        assert manifest["contents"]["has_graph"] is True
        assert manifest["contents"]["graph_node_count"] == 3
        assert manifest["contents"]["graph_edge_count"] == 2
        assert manifest["contents"]["simulation_count"] == 1
        assert manifest["contents"]["report_count"] == 2
        for member in names:
            text = zf.read(member).decode("utf-8")
            assert "secret_host_dir" not in text
            assert "sk-must-never-leak" not in text
            assert "sk-secret" not in text

    # Machine B: completely separate SQLite control DB, graph DB, and uploads directory.
    app_b, storage_b, _uploads_b = _configure_isolated_env(monkeypatch, tmp_path / "machine_b")
    client_b = app_b.test_client()
    import_resp = client_b.post(
        "/api/graph/project/import-bundle",
        data={"file": (io.BytesIO(bundle_bytes), "transit.crowdlens.zip")},
        content_type="multipart/form-data",
    )
    assert import_resp.status_code == 201, import_resp.get_data(as_text=True)
    imported = import_resp.get_json()["data"]

    assert imported["project_id"] != project_a.project_id
    assert imported["graph_id"] != graph_a
    assert imported["counts"] == {"nodes": 3, "edges": 2, "simulations": 1, "reports": 2}

    # Verify imported project, extracted text, graph data, FTS5 search, simulation, and report lineage.
    proj_b = ProjectManager.get_project(imported["project_id"])
    assert proj_b is not None
    assert proj_b.name == "Off-Peak Transit Launch"
    assert proj_b.graph_id == imported["graph_id"]
    assert "Off-Peak Pass" in (ProjectManager.get_extracted_text(proj_b.project_id) or "")

    graph_data = storage_b.get_graph_data(imported["graph_id"])
    assert graph_data["node_count"] == 3
    assert graph_data["edge_count"] == 2
    search_res = storage_b.search(imported["graph_id"], "midday foot traffic", limit=5)
    assert search_res["edges"], f"Expected FTS5 match on imported SQLite graph, got {search_res}"

    sim_b = SimulationManager().get_simulation(imported["simulation_ids"][0])
    assert sim_b is not None
    assert sim_b.project_id == imported["project_id"]
    assert sim_b.graph_id == imported["graph_id"]
    assert sim_b.current_round == 4
    sim_cfg_b = SimulationManager().get_simulation_config(sim_b.simulation_id)
    assert sim_cfg_b is not None
    assert sim_cfg_b["simulation_id"] == sim_b.simulation_id
    assert "api_key" not in sim_cfg_b

    imported_reports = [ReportManager.get_report(rid) for rid in imported["report_ids"]]
    assert all(r is not None for r in imported_reports)
    root_b = next(r for r in imported_reports if not r.revision.get("parent_report_id"))
    child_b = next(r for r in imported_reports if r.revision.get("parent_report_id"))
    assert child_b.revision["parent_report_id"] == root_b.report_id
    assert child_b.revision["root_report_id"] == root_b.report_id
    assert "Midday foot traffic rises." in root_b.markdown_content

    # Re-importing the same bundle allocates separate fresh IDs without overwriting.
    second_resp = client_b.post(
        "/api/graph/project/import-bundle",
        data={"file": (io.BytesIO(bundle_bytes), "transit.crowdlens.zip")},
        content_type="multipart/form-data",
    )
    assert second_resp.status_code == 201
    second = second_resp.get_json()["data"]
    assert second["project_id"] != imported["project_id"]
    assert second["graph_id"] != imported["graph_id"]


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_import_rejects_security_and_integrity_violations(monkeypatch, tmp_path):
    app, storage, uploads = _configure_isolated_env(monkeypatch, tmp_path / "sec")
    project, *_ = _seed_full_project(storage, uploads)
    valid_bytes, _ = export_project_bundle(project.project_id, storage=storage)
    client = app.test_client()

    # 1. Zip-slip traversal
    slip_zip = _make_zip({"../escape.txt": b"evil", "manifest.json": b"{}"})
    r = client.post("/api/graph/project/import-bundle", data={"file": (io.BytesIO(slip_zip), "slip.crowdlens.zip")}, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "traversal" in r.get_json()["error"].lower()

    # 2. Symlink entry
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link.json")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    r = client.post("/api/graph/project/import-bundle", data={"file": (io.BytesIO(buf.getvalue()), "sym.crowdlens.zip")}, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "symlink" in r.get_json()["error"].lower()

    # 3. Tampered payload (SHA-256 mismatch)
    tampered_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(valid_bytes), "r") as src, zipfile.ZipFile(tampered_buf, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "project.json":
                data = data.replace(b"Off-Peak Transit Launch", b"Tampered Launch")
            dst.writestr(info.filename, data)
    r = client.post("/api/graph/project/import-bundle", data={"file": (io.BytesIO(tampered_buf.getvalue()), "tampered.crowdlens.zip")}, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "checksum" in r.get_json()["error"].lower()

    # 4. Unverified extra file injected into valid archive
    extra_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(valid_bytes), "r") as src, zipfile.ZipFile(extra_buf, "w") as dst:
        for info in src.infolist():
            dst.writestr(info.filename, src.read(info.filename))
        dst.writestr("injected.txt", b"surprise")
    r = client.post("/api/graph/project/import-bundle", data={"file": (io.BytesIO(extra_buf.getvalue()), "extra.crowdlens.zip")}, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "unverified" in r.get_json()["error"].lower()

    # 5. Unsupported schema_version
    bad_schema = _make_zip({"manifest.json": json.dumps({"schema_version": "unknown-v99", "checksums": {}}).encode()})
    r = client.post("/api/graph/project/import-bundle", data={"file": (io.BytesIO(bad_schema), "schema.crowdlens.zip")}, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "schema_version" in r.get_json()["error"].lower()

    # 6. Non-ZIP file and unsupported extension
    r = client.post("/api/graph/project/import-bundle", data={"file": (io.BytesIO(b"not a zip"), "bad.crowdlens.zip")}, content_type="multipart/form-data")
    assert r.status_code == 400
    r = client.post("/api/graph/project/import-bundle", data={"file": (io.BytesIO(valid_bytes), "evil.exe")}, content_type="multipart/form-data")
    assert r.status_code == 400


def test_export_enforces_workspace_isolation(monkeypatch, tmp_path):
    app, storage, uploads = _configure_isolated_env(monkeypatch, tmp_path / "ws")
    configure_workspace(tmp_path / "workspace.db")
    try:
        with workspace_scope("ws_alpha"):
            project, *_ = _seed_full_project(storage, uploads)
            bundle_bytes, _ = export_project_bundle(project.project_id, storage=storage)
            assert bundle_bytes

        with workspace_scope("ws_beta"):
            with pytest.raises(WorkspaceDenied):
                export_project_bundle(project.project_id, storage=storage)

            # Workspace beta CAN import a shared bundle into its own isolated workspace.
            imported = import_project_bundle(bundle_bytes, storage=storage)
            assert ProjectManager.get_project(imported["project_id"]) is not None

        # Workspace alpha cannot see beta's imported copy.
        with workspace_scope("ws_alpha"):
            with pytest.raises(WorkspaceDenied):
                ProjectManager.get_project(imported["project_id"])
    finally:
        configure_workspace(None)
