"""
Portable `.crowdlens` Project Bundle export and import service.

A `.crowdlens.zip` bundle packages a single CrowdLens project — its metadata,
ontology, extracted document texts, portable knowledge graph snapshot, linked
simulations (metadata, config, profiles), and saved reports — into a verified,
self-contained ZIP archive that can be moved across machines or workspaces
without Neo4j, Docker, or re-running LLM extraction.

Security guarantees:
- Strict field allowlisting: never exports local filesystem paths, credentials,
  environment variables, or tracebacks.
- Integrity manifest (`manifest.json`, schema `crowdlens-bundle-v1`) with
  SHA-256 digests for every non-manifest entry in the archive.
- Strict import validation before any write: rejects zip-slip paths, symlinks,
  duplicate entries, oversized archives, high-ratio zip bombs, missing/extra
  unverified members, and checksum mismatches.
- Fresh ID allocation in the active workspace so imports never overwrite
  existing projects, graphs, simulations, or reports.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import io
import json
import logging
import os
from pathlib import PurePosixPath
import re
import stat
from typing import Any, Dict, List, Optional, Tuple
import uuid
import zipfile

from ..models.project import Project, ProjectManager, ProjectStatus
from ..services.report_agent import Report, ReportManager
from ..services.simulation_manager import SimulationManager, SimulationState, SimulationStatus
from ..services.workspace import register, visible
from .quota_io import write_text

logger = logging.getLogger("crowdlens.bundle_service")

BUNDLE_SCHEMA_VERSION = "crowdlens-bundle-v1"
MAX_BUNDLE_BYTES = 50 * 1024 * 1024  # 50 MiB compressed or uncompressed
MAX_BUNDLE_ENTRIES = 250
MAX_COMPRESSION_RATIO = 100
_RATIO_CHECK_MIN_BYTES = 1024 * 1024  # Only enforce ratio guard above 1 MiB
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SENSITIVE_KEY_HINTS = ("api_key", "secret", "password", "token", "authorization", "credential")
_ALLOWED_SIMULATION_ARTIFACTS = (
    "simulation_config.json",
    "reddit_profiles.json",
    "twitter_profiles.json",
)


class BundleError(ValueError):
    """Raised when a portable `.crowdlens` bundle cannot be exported or imported safely."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_bundle_filename(name: str, project_id: str) -> str:
    slug = _SAFE_SLUG_RE.sub("-", (name or "").strip()).strip("-._")[:64]
    if not slug:
        slug = project_id
    return f"{slug}.crowdlens.zip"


def _sanitize_nested(value: Any) -> Any:
    """Strip host filesystem path keys and obvious credential fields recursively."""
    if isinstance(value, dict):
        cleaned: Dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            lowered = key_str.lower()
            if lowered in {"path", "file_path", "filepath", "local_path", "abs_path", "full_path"}:
                continue
            if any(hint in lowered for hint in _SENSITIVE_KEY_HINTS):
                continue
            cleaned[key_str] = _sanitize_nested(item)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_nested(item) for item in value]
    return value


def _sanitize_files_list(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    sanitized: List[Dict[str, Any]] = []
    for item in files or []:
        if not isinstance(item, dict):
            continue
        entry: Dict[str, Any] = {}
        for field_name in ("filename", "original_filename", "saved_filename", "size", "document_type", "source_url"):
            if field_name in item and item[field_name] is not None:
                entry[field_name] = item[field_name]
        if entry:
            sanitized.append(entry)
    return sanitized


def _sanitize_documents_list(documents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    sanitized: List[Dict[str, Any]] = []
    for item in documents or []:
        if not isinstance(item, dict):
            continue
        cleaned = _sanitize_nested(item)
        if isinstance(cleaned, dict) and cleaned:
            sanitized.append(cleaned)
    return sanitized


def _sanitize_project_payload(project: Project) -> Dict[str, Any]:
    raw = project.to_dict()
    return {
        "source_project_id": raw.get("project_id"),
        "name": raw.get("name") or "Unnamed Project",
        "status": raw.get("status") or ProjectStatus.CREATED.value,
        "created_at": raw.get("created_at") or "",
        "updated_at": raw.get("updated_at") or "",
        "files": _sanitize_files_list(raw.get("files") or []),
        "documents": _sanitize_documents_list(raw.get("documents") or []),
        "total_text_length": int(raw.get("total_text_length") or 0),
        "ontology": _sanitize_nested(raw.get("ontology")),
        "analysis_summary": raw.get("analysis_summary"),
        "source_graph_id": raw.get("graph_id"),
        "graph_build_settings": _sanitize_nested(raw.get("graph_build_settings") or {}),
        "simulation_requirement": raw.get("simulation_requirement"),
        "chunk_size": int(raw.get("chunk_size") or 3000),
        "chunk_overlap": int(raw.get("chunk_overlap") or 200),
        "prediction_settings": _sanitize_nested(raw.get("prediction_settings") or {}),
        "timings": _sanitize_nested(raw.get("timings") or {}),
    }


def _collect_linked_simulations(project: Project) -> List[SimulationState]:
    sim_manager = SimulationManager()
    try:
        sims = sim_manager.list_simulations(project_id=project.project_id)
    except Exception as exc:
        logger.warning("Could not list simulations for project %s: %s", project.project_id, exc)
        return []
    result: List[SimulationState] = []
    for sim in sims:
        if sim.simulation_id and visible("simulation", sim.simulation_id):
            result.append(sim)
    return result


def _collect_linked_reports(project: Project, simulations: List[SimulationState]) -> List[Report]:
    sim_ids = {s.simulation_id for s in simulations if s.simulation_id}
    found: Dict[str, Report] = {}
    try:
        all_reports = ReportManager.list_reports(limit=500)
    except Exception as exc:
        logger.warning("Could not list reports while exporting project %s: %s", project.project_id, exc)
        return []
    for report in all_reports:
        if not report.report_id or not visible("report", report.report_id):
            continue
        if (report.simulation_id and report.simulation_id in sim_ids) or (
            project.graph_id and report.graph_id == project.graph_id
        ):
            found[report.report_id] = report
    # Sort root reports before child revisions so parent mappings resolve cleanly on import.
    return sorted(
        found.values(),
        key=lambda r: (bool((r.revision or {}).get("parent_report_id")), r.created_at or "", r.report_id),
    )


def _read_simulation_artifact_json(sim_manager: SimulationManager, simulation_id: str, filename: str) -> Optional[Any]:
    sim_dir = sim_manager._get_simulation_dir(simulation_id)
    path = os.path.join(sim_dir, filename)
    if not os.path.isfile(path) or os.path.islink(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return _sanitize_nested(json.load(handle))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Skipping unreadable simulation artifact %s/%s: %s", simulation_id, filename, exc)
        return None


def export_project_bundle(project_id: str, storage=None) -> Tuple[bytes, str]:
    """
    Export a project and its linked graph, simulations, and reports into a
    verified `.crowdlens.zip` portable bundle.

    Returns:
        Tuple of (zip_bytes, safe_download_filename).
    """
    if not isinstance(project_id, str) or not _SAFE_ID_RE.fullmatch(project_id):
        raise BundleError("Invalid project ID")

    project = ProjectManager.get_project(project_id)
    if not project:
        raise BundleError(f"Project does not exist: {project_id}")

    entries: Dict[str, bytes] = {}

    def _put_json(member: str, obj: Any) -> None:
        entries[member] = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")

    def _put_text(member: str, text: str) -> None:
        entries[member] = text.encode("utf-8")

    _put_json("project.json", _sanitize_project_payload(project))

    extracted_text = ProjectManager.get_extracted_text(project_id)
    if extracted_text:
        _put_text("extracted_text.txt", extracted_text)

    doc_texts = ProjectManager.get_document_texts(project_id)
    if doc_texts:
        _put_json("documents.json", _sanitize_documents_list(doc_texts))

    graph_node_count = 0
    graph_edge_count = 0
    has_graph = False
    if project.graph_id and storage is not None and visible("graph", project.graph_id):
        try:
            snapshot = storage.export_graph_snapshot(project.graph_id)
            sanitized_snapshot = _sanitize_nested(snapshot)
            _put_json("graph.json", sanitized_snapshot)
            graph_node_count = len(sanitized_snapshot.get("nodes") or [])
            graph_edge_count = len(sanitized_snapshot.get("edges") or [])
            has_graph = True
        except Exception as exc:
            logger.warning("Exporting project %s without graph %s: %s", project_id, project.graph_id, exc)

    sim_manager = SimulationManager()
    simulations = _collect_linked_simulations(project)
    sim_index: List[str] = []
    for sim in simulations:
        if not _SAFE_ID_RE.fullmatch(sim.simulation_id):
            continue
        sim_index.append(sim.simulation_id)
        _put_json(f"simulations/{sim.simulation_id}/state.json", _sanitize_nested(sim.to_dict()))
        for artifact_name in _ALLOWED_SIMULATION_ARTIFACTS:
            artifact_payload = _read_simulation_artifact_json(sim_manager, sim.simulation_id, artifact_name)
            if artifact_payload is not None:
                _put_json(f"simulations/{sim.simulation_id}/{artifact_name}", artifact_payload)

    reports = _collect_linked_reports(project, simulations)
    report_index: List[str] = []
    for report in reports:
        if not _SAFE_ID_RE.fullmatch(report.report_id):
            continue
        report_index.append(report.report_id)
        _put_json(f"reports/{report.report_id}/report.json", _sanitize_nested(report.to_dict()))
        if report.markdown_content:
            _put_text(f"reports/{report.report_id}/full_report.md", report.markdown_content)

    checksums = {name: _sha256_bytes(payload) for name, payload in sorted(entries.items())}
    manifest = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "product": "CrowdLens",
        "exported_at": _utc_now(),
        "source_project_id": project.project_id,
        "project_name": project.name,
        "contents": {
            "has_graph": has_graph,
            "graph_node_count": graph_node_count,
            "graph_edge_count": graph_edge_count,
            "simulation_ids": sim_index,
            "simulation_count": len(sim_index),
            "report_ids": report_index,
            "report_count": len(report_index),
        },
        "checksums": checksums,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("manifest.json", manifest_bytes)
        for name in sorted(entries.keys()):
            zf.writestr(name, entries[name])

    zip_bytes = buffer.getvalue()
    if len(zip_bytes) > MAX_BUNDLE_BYTES:
        raise BundleError("Exported bundle exceeds the 50 MiB portable archive limit")

    return zip_bytes, _safe_bundle_filename(project.name, project.project_id)


def _validate_archive_member_name(name: str) -> str:
    if not name or "\x00" in name or "\\" in name:
        raise BundleError(f"Invalid archive path: {name!r}")
    if any(ord(ch) < 32 for ch in name):
        raise BundleError(f"Control character in archive path: {name!r}")
    if name.startswith("/") or name.endswith("/"):
        raise BundleError(f"Disallowed archive entry path: {name!r}")
    if re.match(r"^[A-Za-z]:", name):
        raise BundleError(f"Drive-prefixed archive path is not allowed: {name!r}")
    posix = PurePosixPath(name)
    if posix.is_absolute() or any(part in ("..", "", ".") for part in posix.parts):
        raise BundleError(f"Path traversal detected in archive: {name!r}")
    return str(posix)


def _read_and_verify_bundle_zip(zip_bytes: bytes) -> Tuple[Dict[str, Any], Dict[str, bytes]]:
    """Validate ZIP security constraints and verify SHA-256 manifest checksums."""
    if not zip_bytes:
        raise BundleError("Bundle file is empty")
    if len(zip_bytes) > MAX_BUNDLE_BYTES:
        raise BundleError("Bundle archive exceeds the 50 MiB size limit")

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r")
    except zipfile.BadZipFile as exc:
        raise BundleError("Uploaded file is not a valid .crowdlens ZIP archive") from exc

    with zf:
        infos = zf.infolist()
        if not infos:
            raise BundleError("Bundle archive contains no files")
        if len(infos) > MAX_BUNDLE_ENTRIES:
            raise BundleError(f"Bundle archive exceeds the maximum of {MAX_BUNDLE_ENTRIES} entries")

        seen_names: set[str] = set()
        total_uncompressed = 0
        raw_files: Dict[str, bytes] = {}

        for info in infos:
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == stat.S_IFLNK:
                raise BundleError(f"Symlinks are not allowed in bundle archive: {info.filename!r}")
            clean_name = _validate_archive_member_name(info.filename)
            if clean_name in seen_names:
                raise BundleError(f"Duplicate entry in bundle archive: {clean_name}")
            seen_names.add(clean_name)

            if info.file_size < 0:
                raise BundleError(f"Invalid entry size in archive: {clean_name}")
            if info.file_size > _RATIO_CHECK_MIN_BYTES:
                if info.compress_size <= 0 or (info.file_size / info.compress_size) > MAX_COMPRESSION_RATIO:
                    raise BundleError(f"Suspicious compression ratio detected in archive entry: {clean_name}")

            # Stream-read with hard byte cap so crafted ZIP headers cannot bypass file_size checks.
            chunks: List[bytes] = []
            entry_read = 0
            with zf.open(info, mode="r") as stream:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    entry_read += len(chunk)
                    total_uncompressed += len(chunk)
                    if total_uncompressed > MAX_BUNDLE_BYTES:
                        raise BundleError("Bundle uncompressed contents exceed the 50 MiB limit")
                    chunks.append(chunk)
            raw_files[clean_name] = b"".join(chunks)

    if "manifest.json" not in raw_files:
        raise BundleError("Bundle archive is missing manifest.json")

    try:
        manifest = json.loads(raw_files["manifest.json"].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError("Bundle manifest.json is not valid UTF-8 JSON") from exc

    if not isinstance(manifest, dict):
        raise BundleError("Bundle manifest.json must be a JSON object")
    if manifest.get("schema_version") != BUNDLE_SCHEMA_VERSION:
        raise BundleError(
            f"Unsupported bundle schema_version: {manifest.get('schema_version')!r} "
            f"(expected {BUNDLE_SCHEMA_VERSION!r})"
        )

    checksums = manifest.get("checksums")
    if not isinstance(checksums, dict) or not checksums:
        raise BundleError("Bundle manifest.json is missing file checksums")

    payload_files = {k: v for k, v in raw_files.items() if k != "manifest.json"}
    expected_keys = set(checksums.keys())
    actual_keys = set(payload_files.keys())

    missing = sorted(expected_keys - actual_keys)
    if missing:
        raise BundleError(f"Bundle is missing manifest files: {', '.join(missing[:5])}")
    unexpected = sorted(actual_keys - expected_keys)
    if unexpected:
        raise BundleError(f"Bundle contains unverified files not in manifest: {', '.join(unexpected[:5])}")

    for member_name, expected_digest in checksums.items():
        if not isinstance(expected_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
            raise BundleError(f"Invalid SHA-256 digest in manifest for {member_name}")
        actual_digest = _sha256_bytes(payload_files[member_name])
        if actual_digest != expected_digest:
            raise BundleError(f"Checksum mismatch for {member_name}; bundle may be corrupted or modified")

    if "project.json" not in payload_files:
        raise BundleError("Bundle archive is missing project.json")

    return manifest, payload_files


def _parse_json_member(files: Dict[str, bytes], member: str) -> Any:
    try:
        return json.loads(files[member].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BundleError(f"Invalid JSON in bundle member {member}") from exc


def import_project_bundle(zip_bytes: bytes, storage=None) -> Dict[str, Any]:
    """
    Validate and import a `.crowdlens.zip` bundle into the active workspace,
    allocating fresh project, graph, simulation, and report IDs.
    """
    manifest, payload_files = _read_and_verify_bundle_zip(zip_bytes)

    project_data = _parse_json_member(payload_files, "project.json")
    if not isinstance(project_data, dict):
        raise BundleError("project.json must be a JSON object")

    graph_snapshot = None
    if "graph.json" in payload_files:
        graph_snapshot = _parse_json_member(payload_files, "graph.json")
        if not isinstance(graph_snapshot, dict):
            raise BundleError("graph.json must be a JSON object")

    # Pre-parse simulations and reports before mutating persistent state.
    parsed_sims: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    sim_state_members = sorted(
        name for name in payload_files if re.fullmatch(r"simulations/[^/]+/state\.json", name)
    )
    for member in sim_state_members:
        old_sim_id = member.split("/")[1]
        state_payload = _parse_json_member(payload_files, member)
        if not isinstance(state_payload, dict):
            raise BundleError(f"{member} must be a JSON object")
        artifacts: Dict[str, Any] = {}
        for artifact_name in _ALLOWED_SIMULATION_ARTIFACTS:
            art_key = f"simulations/{old_sim_id}/{artifact_name}"
            if art_key in payload_files:
                artifacts[artifact_name] = _parse_json_member(payload_files, art_key)
        parsed_sims.append((old_sim_id, state_payload, artifacts))

    parsed_reports: List[Tuple[str, Dict[str, Any], Optional[str]]] = []
    report_members = sorted(
        name for name in payload_files if re.fullmatch(r"reports/[^/]+/report\.json", name)
    )
    for member in report_members:
        old_report_id = member.split("/")[1]
        report_payload = _parse_json_member(payload_files, member)
        if not isinstance(report_payload, dict):
            raise BundleError(f"{member} must be a JSON object")
        md_key = f"reports/{old_report_id}/full_report.md"
        md_text: Optional[str] = None
        if md_key in payload_files:
            try:
                md_text = payload_files[md_key].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BundleError(f"{md_key} is not valid UTF-8") from exc
        parsed_reports.append((old_report_id, report_payload, md_text))

    # Order root reports ahead of child revisions so parent_report_id remaps cleanly.
    parsed_reports.sort(
        key=lambda item: (
            bool((item[1].get("revision") or {}).get("parent_report_id")),
            str(item[1].get("created_at") or ""),
            item[0],
        )
    )

    created_project_id: Optional[str] = None
    created_graph_id: Optional[str] = None
    created_report_ids: List[str] = []

    try:
        project_name = str(project_data.get("name") or manifest.get("project_name") or "Imported Project").strip()
        project = ProjectManager.create_project(name=project_name or "Imported Project")
        created_project_id = project.project_id

        project.files = _sanitize_files_list(project_data.get("files") or [])
        project.documents = _sanitize_documents_list(project_data.get("documents") or [])
        project.total_text_length = int(project_data.get("total_text_length") or 0)
        project.ontology = _sanitize_nested(project_data.get("ontology"))
        project.analysis_summary = project_data.get("analysis_summary")
        project.graph_build_settings = _sanitize_nested(project_data.get("graph_build_settings") or {})
        project.simulation_requirement = project_data.get("simulation_requirement")
        project.chunk_size = int(project_data.get("chunk_size") or project.chunk_size)
        project.chunk_overlap = int(project_data.get("chunk_overlap") or project.chunk_overlap)
        project.prediction_settings = _sanitize_nested(project_data.get("prediction_settings") or {})
        project.timings = _sanitize_nested(project_data.get("timings") or {})

        raw_status = project_data.get("status")
        try:
            project.status = ProjectStatus(raw_status) if raw_status else ProjectStatus.CREATED
        except ValueError:
            project.status = ProjectStatus.CREATED

        if "extracted_text.txt" in payload_files:
            try:
                text_content = payload_files["extracted_text.txt"].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BundleError("extracted_text.txt is not valid UTF-8") from exc
            ProjectManager.save_extracted_text(project.project_id, text_content)
            if not project.total_text_length:
                project.total_text_length = len(text_content)

        if "documents.json" in payload_files:
            docs_payload = _parse_json_member(payload_files, "documents.json")
            if isinstance(docs_payload, list):
                ProjectManager.save_document_texts(project.project_id, _sanitize_documents_list(docs_payload))

        node_count = 0
        edge_count = 0
        if graph_snapshot is not None:
            if storage is None:
                raise BundleError("Graph storage is unavailable to import the bundle's knowledge graph")
            created_graph_id = storage.import_graph_snapshot(graph_snapshot, name=project.name)
            project.graph_id = created_graph_id
            if project.status in (ProjectStatus.CREATED, ProjectStatus.ONTOLOGY_GENERATED, ProjectStatus.GRAPH_BUILDING):
                project.status = ProjectStatus.GRAPH_COMPLETED
            node_count = len(graph_snapshot.get("nodes") or [])
            edge_count = len(graph_snapshot.get("edges") or [])
        elif project.status == ProjectStatus.GRAPH_BUILDING:
            project.status = ProjectStatus.CREATED

        ProjectManager.save_project(project)

        sim_manager = SimulationManager()
        sim_id_map: Dict[str, str] = {}
        created_sim_ids: List[str] = []

        def _create_imported_simulation(old_sim_id: str, state_dict: Dict[str, Any], artifacts: Dict[str, Any]) -> str:
            nonlocal created_graph_id
            new_sim_id = f"sim_{uuid.uuid4().hex[:12]}"
            register("simulation", new_sim_id)
            raw_sim_status = state_dict.get("status", "created")
            try:
                sim_status = SimulationStatus(raw_sim_status)
            except ValueError:
                sim_status = SimulationStatus.CREATED

            effective_graph_id = created_graph_id or project.graph_id or ""
            if not effective_graph_id:
                if storage is None:
                    raise BundleError("Graph storage is unavailable to import simulations")
                effective_graph_id = storage.create_graph(f"{project.name} (Imported)")
                created_graph_id = effective_graph_id
                project.graph_id = effective_graph_id
                ProjectManager.save_project(project)

            state = SimulationState(
                simulation_id=new_sim_id,
                project_id=project.project_id,
                graph_id=effective_graph_id,
                enable_twitter=bool(state_dict.get("enable_twitter", True)),
                enable_reddit=bool(state_dict.get("enable_reddit", True)),
                status=sim_status,
                entities_count=int(state_dict.get("entities_count") or node_count),
                profiles_count=int(state_dict.get("profiles_count") or 0),
                entity_types=list(state_dict.get("entity_types") or []),
                participant_selection=_sanitize_nested(state_dict.get("participant_selection") or {}),
                config_generated=bool(state_dict.get("config_generated", False)),
                config_reasoning=str(state_dict.get("config_reasoning") or ""),
                current_round=int(state_dict.get("current_round") or 0),
                twitter_status=str(state_dict.get("twitter_status") or "not_started"),
                reddit_status=str(state_dict.get("reddit_status") or "not_started"),
                created_at=str(state_dict.get("created_at") or _utc_now()),
                updated_at=_utc_now(),
                error=state_dict.get("error"),
                forecast_mode=str(state_dict.get("forecast_mode") or "general"),
                forecast_horizon=str(state_dict.get("forecast_horizon") or "medium_term"),
                prediction_target=_sanitize_nested(state_dict.get("prediction_target") or {}),
                scenario_pack=str(state_dict.get("scenario_pack") or "baseline_adverse_favorable"),
                ensemble_runs=int(state_dict.get("ensemble_runs") or 5),
                memory_mode=str(state_dict.get("memory_mode") or "practical"),
                prediction_settings=_sanitize_nested(state_dict.get("prediction_settings") or {}),
                report_mode=str(state_dict.get("report_mode") or "litigation_case"),
                report_depth=str(state_dict.get("report_depth") or "standard"),
                timings=_sanitize_nested(state_dict.get("timings") or {}),
            )
            sim_manager._save_simulation_state(state)

            sim_dir = sim_manager._get_simulation_dir(new_sim_id)
            for art_name, art_payload in artifacts.items():
                if art_name not in _ALLOWED_SIMULATION_ARTIFACTS:
                    continue
                if art_name == "simulation_config.json" and isinstance(art_payload, dict):
                    art_payload = dict(art_payload)
                    art_payload["simulation_id"] = new_sim_id
                    art_payload["project_id"] = project.project_id
                    art_payload["graph_id"] = effective_graph_id
                write_text(
                    os.path.join(sim_dir, art_name),
                    json.dumps(art_payload, ensure_ascii=False, indent=2),
                )

            sim_id_map[old_sim_id] = new_sim_id
            created_sim_ids.append(new_sim_id)
            return new_sim_id

        for old_sim_id, state_dict, artifacts in parsed_sims:
            _create_imported_simulation(old_sim_id, state_dict, artifacts)

        report_id_map: Dict[str, str] = {}
        for old_report_id, report_payload, md_text in parsed_reports:
            new_report_id = f"report_{uuid.uuid4().hex[:12]}"
            register("report", new_report_id)

            old_sim_ref = str(report_payload.get("simulation_id") or "")
            if old_sim_ref and old_sim_ref in sim_id_map:
                mapped_sim_id = sim_id_map[old_sim_ref]
            elif created_sim_ids:
                mapped_sim_id = created_sim_ids[0]
            else:
                mapped_sim_id = _create_imported_simulation(
                    old_sim_ref or "imported_sim",
                    {"status": "completed"},
                    {},
                )

            effective_graph_id = project.graph_id or created_graph_id or ""
            if not effective_graph_id and storage is not None:
                effective_graph_id = storage.create_graph(f"{project.name} (Imported)")
                created_graph_id = effective_graph_id
                project.graph_id = effective_graph_id
                ProjectManager.save_project(project)

            rewritten = dict(report_payload)
            rewritten["report_id"] = new_report_id
            rewritten["simulation_id"] = mapped_sim_id
            rewritten["graph_id"] = effective_graph_id
            rewritten.setdefault("simulation_requirement", project.simulation_requirement or "")
            rewritten.setdefault("status", "completed")
            if md_text is not None:
                rewritten["markdown_content"] = md_text
            revision = dict(rewritten.get("revision") or {})
            if revision.get("parent_report_id") in report_id_map:
                revision["parent_report_id"] = report_id_map[revision["parent_report_id"]]
            if revision.get("root_report_id") in report_id_map:
                revision["root_report_id"] = report_id_map[revision["root_report_id"]]
            rewritten["revision"] = revision

            try:
                report_obj = ReportManager._dict_to_report(new_report_id, rewritten)
            except (KeyError, ValueError, TypeError) as exc:
                raise BundleError(f"Invalid report metadata for {old_report_id}: {exc}") from exc
            ReportManager.save_report(report_obj)
            report_id_map[old_report_id] = new_report_id
            created_report_ids.append(new_report_id)

        return {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "project_id": project.project_id,
            "name": project.name,
            "graph_id": project.graph_id,
            "simulation_ids": created_sim_ids,
            "report_ids": created_report_ids,
            "counts": {
                "nodes": node_count,
                "edges": edge_count,
                "simulations": len(created_sim_ids),
                "reports": len(created_report_ids),
            },
        }
    except Exception:
        # Clean up partially created resources on unexpected failure.
        for rid in created_report_ids:
            try:
                ReportManager.delete_report(rid)
            except Exception:
                pass
        if created_graph_id and storage is not None:
            try:
                storage.delete_graph(created_graph_id)
            except Exception:
                pass
        if created_project_id:
            try:
                ProjectManager.delete_project(created_project_id)
            except Exception:
                pass
        raise
