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
import copy
import hashlib
import io
import json
import logging
import os
from pathlib import PurePosixPath
import re
import shutil
import stat
from typing import Any, Dict, List, Optional, Tuple
import uuid
import zipfile

from ..models.case import CaseDocument, CaseManager, DocumentType
from ..models.project import Project, ProjectManager, ProjectStatus
from ..services.claim_ledger import canonical_digest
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
_ALLOWED_SIMULATION_JSON_ARTIFACTS = (
    "simulation_config.json",
    "reddit_profiles.json",
    "twitter_profiles.json",
    "run_state.json",
)
_ALLOWED_SIMULATION_TEXT_ARTIFACTS = (
    "twitter_profiles.csv",
)
_ALLOWED_SIMULATION_JSONL_ARTIFACTS = (
    "twitter/actions.jsonl",
    "reddit/actions.jsonl",
)
_ALLOWED_SIMULATION_ARTIFACTS = (
    *_ALLOWED_SIMULATION_JSON_ARTIFACTS,
    *_ALLOWED_SIMULATION_TEXT_ARTIFACTS,
    *_ALLOWED_SIMULATION_JSONL_ARTIFACTS,
)
_ALLOWED_REPORT_JSON_ARTIFACTS = (
    "provenance.json",
    "manifest.json",
)
_ALLOWED_REPORT_JSONL_ARTIFACTS = (
    "agent_log.jsonl",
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
        "source_case_id": raw.get("case_id"),
        "source_case_version_id": raw.get("case_version_id"),
        "case_version_number": raw.get("case_version_number"),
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


def _resolve_safe_subpath(root_dir: str, rel_path: str) -> Optional[str]:
    """Resolve a relative artifact path strictly inside root_dir without following symlinks."""
    if not root_dir or not os.path.isdir(root_dir) or os.path.islink(root_dir):
        return None
    parts = [part for part in PurePosixPath(rel_path).parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    current = root_dir
    for part in parts:
        current = os.path.join(current, part)
        if os.path.islink(current):
            return None
    if not os.path.isfile(current):
        return None
    root_real = os.path.realpath(root_dir)
    target_real = os.path.realpath(current)
    if os.path.commonpath([root_real, target_real]) != root_real:
        return None
    return current


def _read_simulation_artifact_json(sim_manager: SimulationManager, simulation_id: str, filename: str) -> Optional[Any]:
    sim_dir = sim_manager._get_simulation_dir(simulation_id)
    path = _resolve_safe_subpath(sim_dir, filename)
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return _sanitize_nested(json.load(handle))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Skipping unreadable simulation artifact %s/%s: %s", simulation_id, filename, exc)
        return None


def _read_simulation_run_state_fallback(simulation_id: str) -> Optional[Dict[str, Any]]:
    """Fallback to ControlDatabase / SimulationRunner when run_state.json is not on disk."""
    try:
        from ..services.simulation_runner import SimulationRunner

        run_state = SimulationRunner.get_run_state(simulation_id)
        if run_state is not None:
            return _sanitize_nested(run_state.to_detail_dict())
    except Exception as exc:
        logger.debug("Skipping run_state fallback for %s: %s", simulation_id, exc)
    return None


def _read_artifact_text(root_dir: str, rel_path: str) -> Optional[str]:
    path = _resolve_safe_subpath(root_dir, rel_path)
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Skipping unreadable text artifact %s/%s: %s", root_dir, rel_path, exc)
        return None


def _sanitize_jsonl_text(raw_text: str, *, strict: bool = False, member: str = "") -> str:
    cleaned_lines: List[str] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            if strict:
                raise BundleError(f"Invalid JSONL in bundle member {member}") from exc
            continue
        cleaned_lines.append(json.dumps(_sanitize_nested(parsed), ensure_ascii=False))
    return ("\n".join(cleaned_lines) + "\n") if cleaned_lines else ""


def _read_artifact_jsonl(root_dir: str, rel_path: str) -> Optional[str]:
    raw = _read_artifact_text(root_dir, rel_path)
    if raw is None:
        return None
    return _sanitize_jsonl_text(raw, strict=False)


def _read_report_sealed_json_bytes(report_dir: str, filename: str) -> Optional[bytes]:
    """Read a JSON report artifact, preserving exact UTF-8 bytes when already clean of sensitive keys."""
    path = _resolve_safe_subpath(report_dir, filename)
    if not path:
        return None
    try:
        with open(path, "rb") as handle:
            raw_bytes = handle.read()
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning("Skipping unreadable report artifact %s/%s: %s", report_dir, filename, exc)
        return None
    sanitized = _sanitize_nested(parsed)
    if sanitized == parsed:
        return raw_bytes
    return json.dumps(sanitized, ensure_ascii=False, indent=2).encode("utf-8")


def _export_case_payload(project: Project) -> Optional[Dict[str, Any]]:
    if not project.case_id or not visible("case", project.case_id):
        return None
    try:
        case_obj = CaseManager.get_case(project.case_id)
    except Exception as exc:
        logger.warning("Exporting project %s without case %s: %s", project.project_id, project.case_id, exc)
        return None
    if case_obj is None:
        return None
    matched_version = None
    if project.case_version_id:
        matched_version = next(
            (v for v in case_obj.versions if v.version_id == project.case_version_id),
            None,
        )
    if matched_version is None:
        matched_version = next(
            (v for v in reversed(case_obj.versions) if v.project_id == project.project_id),
            None,
        )
    return {
        "source_case_id": case_obj.case_id,
        "name": case_obj.name,
        "simulation_requirement": case_obj.simulation_requirement,
        "created_at": case_obj.created_at,
        "updated_at": case_obj.updated_at,
        "tags": list(case_obj.tags or []),
        "outcomes": _sanitize_nested(
            [
                out for out in (case_obj.outcomes or [])
                if not matched_version
                or (
                    isinstance(out, dict)
                    and (
                        out.get("version_id") == matched_version.version_id
                        or (
                            not out.get("version_id")
                            and out.get("version_number") == matched_version.version_number
                        )
                    )
                )
            ]
        ),
        "version": _sanitize_nested(matched_version.to_dict()) if matched_version else None,
    }


def _rewrite_scope_fields(
    item: Any,
    *,
    graph_id: str,
    case_id: Optional[str],
    case_version_id: Optional[str],
) -> Any:
    if not isinstance(item, dict):
        return item
    updated = dict(item)
    if updated.get("graph_id"):
        updated["graph_id"] = graph_id
    if case_id and updated.get("case_id"):
        updated["case_id"] = case_id
    if case_version_id and updated.get("case_version_id"):
        updated["case_version_id"] = case_version_id
    return updated


def _snapshot_has_embeddings(snapshot: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(snapshot, dict):
        return False
    for collection_key in ("nodes", "edges"):
        items = snapshot.get(collection_key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("embedding") or item.get("fact_embedding"):
                return True
    return False


def _rewrite_snapshot_case_scope(
    snapshot: Dict[str, Any],
    *,
    case_id: Optional[str],
    case_version_id: Optional[str],
) -> Dict[str, Any]:
    if not case_id and not case_version_id:
        return snapshot
    rewritten = copy.deepcopy(snapshot)
    for ep in rewritten.get("episodes") or []:
        if not isinstance(ep, dict):
            continue
        if case_id and ep.get("case_id"):
            ep["case_id"] = case_id
        if case_version_id and ep.get("case_version_id"):
            ep["case_version_id"] = case_version_id
    for edge in rewritten.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        prov = edge.get("provenance")
        if isinstance(prov, dict):
            if case_id and prov.get("case_id"):
                prov["case_id"] = case_id
            if case_version_id and prov.get("version_id"):
                prov["version_id"] = case_version_id
            if case_version_id and prov.get("case_version_id"):
                prov["case_version_id"] = case_version_id
    return rewritten


def _mark_imported_sqlite_graph_keyword_only(storage: Any, graph_id: str) -> bool:
    """Avoid falsely tagging a vector-less imported SQLite graph with an active embedding provider."""
    try:
        from ..storage.sqlite_graph_storage import SqliteGraphStorage
    except Exception:
        return False
    if not isinstance(storage, SqliteGraphStorage):
        return False
    with storage._transaction() as conn:
        conn.execute(
            """
            UPDATE graphs
            SET embedding_provider = 'none',
                embedding_model = 'keyword_only',
                embedding_dimensions = 0,
                embedding_provider_id = ''
            WHERE graph_id = ?
            """,
            (graph_id,),
        )
    return True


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

    case_payload = _export_case_payload(project)
    has_case = case_payload is not None
    if case_payload is not None:
        _put_json("case.json", case_payload)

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
        sim_dir = sim_manager._get_simulation_dir(sim.simulation_id)
        for artifact_name in _ALLOWED_SIMULATION_JSON_ARTIFACTS:
            artifact_payload = _read_simulation_artifact_json(sim_manager, sim.simulation_id, artifact_name)
            if artifact_payload is None and artifact_name == "run_state.json":
                artifact_payload = _read_simulation_run_state_fallback(sim.simulation_id)
            if artifact_payload is not None:
                _put_json(f"simulations/{sim.simulation_id}/{artifact_name}", artifact_payload)
        for artifact_name in _ALLOWED_SIMULATION_TEXT_ARTIFACTS:
            artifact_text = _read_artifact_text(sim_dir, artifact_name)
            if artifact_text is not None:
                _put_text(f"simulations/{sim.simulation_id}/{artifact_name}", artifact_text)
        for artifact_name in _ALLOWED_SIMULATION_JSONL_ARTIFACTS:
            artifact_jsonl = _read_artifact_jsonl(sim_dir, artifact_name)
            if artifact_jsonl is not None:
                _put_text(f"simulations/{sim.simulation_id}/{artifact_name}", artifact_jsonl)

    reports = _collect_linked_reports(project, simulations)
    report_index: List[str] = []
    for report in reports:
        if not _SAFE_ID_RE.fullmatch(report.report_id):
            continue
        report_index.append(report.report_id)
        _put_json(f"reports/{report.report_id}/report.json", _sanitize_nested(report.to_dict()))
        if report.markdown_content:
            _put_text(f"reports/{report.report_id}/full_report.md", report.markdown_content)
        try:
            report_dir = ReportManager._get_report_folder(report.report_id)
        except Exception:
            report_dir = ""
        if report_dir:
            for artifact_name in _ALLOWED_REPORT_JSONL_ARTIFACTS:
                artifact_jsonl = _read_artifact_jsonl(report_dir, artifact_name)
                if artifact_jsonl is not None:
                    _put_text(f"reports/{report.report_id}/{artifact_name}", artifact_jsonl)
            for artifact_name in _ALLOWED_REPORT_JSON_ARTIFACTS:
                raw_bytes = _read_report_sealed_json_bytes(report_dir, artifact_name)
                if raw_bytes is not None:
                    entries[f"reports/{report.report_id}/{artifact_name}"] = raw_bytes

    checksums = {name: _sha256_bytes(payload) for name, payload in sorted(entries.items())}
    manifest = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "product": "CrowdLens",
        "exported_at": _utc_now(),
        "source_project_id": project.project_id,
        "project_name": project.name,
        "contents": {
            "has_case": has_case,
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

    case_data: Optional[Dict[str, Any]] = None
    if "case.json" in payload_files:
        case_data = _parse_json_member(payload_files, "case.json")
        if not isinstance(case_data, dict):
            raise BundleError("case.json must be a JSON object")

    graph_snapshot = None
    if "graph.json" in payload_files:
        graph_snapshot = _parse_json_member(payload_files, "graph.json")
        if not isinstance(graph_snapshot, dict):
            raise BundleError("graph.json must be a JSON object")

    # Pre-parse simulations and reports before mutating persistent state.
    parsed_sims: List[Tuple[str, Dict[str, Any], Dict[str, Any], Dict[str, str]]] = []
    sim_state_members = sorted(
        name for name in payload_files if re.fullmatch(r"simulations/[^/]+/state\.json", name)
    )
    for member in sim_state_members:
        old_sim_id = member.split("/")[1]
        state_payload = _parse_json_member(payload_files, member)
        if not isinstance(state_payload, dict):
            raise BundleError(f"{member} must be a JSON object")
        json_artifacts: Dict[str, Any] = {}
        text_artifacts: Dict[str, str] = {}
        for artifact_name in _ALLOWED_SIMULATION_JSON_ARTIFACTS:
            art_key = f"simulations/{old_sim_id}/{artifact_name}"
            if art_key in payload_files:
                json_artifacts[artifact_name] = _sanitize_nested(_parse_json_member(payload_files, art_key))
        for artifact_name in _ALLOWED_SIMULATION_TEXT_ARTIFACTS:
            art_key = f"simulations/{old_sim_id}/{artifact_name}"
            if art_key in payload_files:
                try:
                    text_artifacts[artifact_name] = payload_files[art_key].decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise BundleError(f"{art_key} is not valid UTF-8") from exc
        for artifact_name in _ALLOWED_SIMULATION_JSONL_ARTIFACTS:
            art_key = f"simulations/{old_sim_id}/{artifact_name}"
            if art_key in payload_files:
                try:
                    raw_jsonl = payload_files[art_key].decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise BundleError(f"{art_key} is not valid UTF-8") from exc
                text_artifacts[artifact_name] = _sanitize_jsonl_text(raw_jsonl, strict=True, member=art_key)
        parsed_sims.append((old_sim_id, state_payload, json_artifacts, text_artifacts))

    parsed_reports: List[Tuple[str, Dict[str, Any], Optional[str], Dict[str, str]]] = []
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
        extra_report_files: Dict[str, str] = {}
        for artifact_name in _ALLOWED_REPORT_JSONL_ARTIFACTS:
            art_key = f"reports/{old_report_id}/{artifact_name}"
            if art_key in payload_files:
                try:
                    raw_jsonl = payload_files[art_key].decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise BundleError(f"{art_key} is not valid UTF-8") from exc
                extra_report_files[artifact_name] = _sanitize_jsonl_text(raw_jsonl, strict=True, member=art_key)
        for artifact_name in _ALLOWED_REPORT_JSON_ARTIFACTS:
            art_key = f"reports/{old_report_id}/{artifact_name}"
            if art_key in payload_files:
                parsed_obj = _parse_json_member(payload_files, art_key)
                if not isinstance(parsed_obj, dict):
                    raise BundleError(f"{art_key} must be a JSON object")
                sanitized_obj = _sanitize_nested(parsed_obj)
                if sanitized_obj == parsed_obj:
                    extra_report_files[artifact_name] = payload_files[art_key].decode("utf-8")
                else:
                    extra_report_files[artifact_name] = json.dumps(sanitized_obj, ensure_ascii=False, indent=2)
        parsed_reports.append((old_report_id, report_payload, md_text, extra_report_files))

    # Order root reports ahead of child revisions so parent_report_id remaps cleanly.
    parsed_reports.sort(
        key=lambda item: (
            bool((item[1].get("revision") or {}).get("parent_report_id")),
            str(item[1].get("created_at") or ""),
            item[0],
        )
    )

    created_project_id: Optional[str] = None
    created_case_id: Optional[str] = None
    created_case_version_id: Optional[str] = None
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

        imported_version_payload: Optional[Dict[str, Any]] = None
        imported_case_docs: List[CaseDocument] = []
        if case_data is not None:
            case_name = str(case_data.get("name") or project.name or "Imported Case").strip()
            case_req = str(case_data.get("simulation_requirement") or project.simulation_requirement or "")
            raw_tags = case_data.get("tags") if isinstance(case_data.get("tags"), list) else []
            imported_case = CaseManager.create_case(
                name=case_name or "Imported Case",
                simulation_requirement=case_req,
                tags=[str(t) for t in raw_tags if isinstance(t, str)],
            )
            created_case_id = imported_case.case_id
            raw_ver = case_data.get("version")
            if isinstance(raw_ver, dict):
                imported_version_payload = raw_ver
                ver_build_settings = raw_ver.get("build_settings") if isinstance(raw_ver.get("build_settings"), dict) else {}
                ver_pred_settings = raw_ver.get("prediction_settings") if isinstance(raw_ver.get("prediction_settings"), dict) else {}
                try:
                    imported_version = CaseManager.create_version(
                        created_case_id,
                        project_id=project.project_id,
                        graph_id=None,
                        documents=[],
                        build_settings=_sanitize_nested(ver_build_settings),
                        prediction_settings=_sanitize_nested(ver_pred_settings),
                    )
                except ValueError:
                    imported_version = CaseManager.create_version(
                        created_case_id,
                        project_id=project.project_id,
                        graph_id=None,
                        documents=[],
                        build_settings={},
                        prediction_settings={},
                    )
                created_case_version_id = imported_version.version_id
                for raw_doc in raw_ver.get("documents") or []:
                    if not isinstance(raw_doc, dict) or not raw_doc.get("document_id"):
                        continue
                    doc_type_val = raw_doc.get("document_type", DocumentType.OTHER.value)
                    doc_type = (
                        DocumentType(doc_type_val)
                        if isinstance(doc_type_val, str) and doc_type_val in {item.value for item in DocumentType}
                        else DocumentType.OTHER
                    )
                    prov = _sanitize_nested(raw_doc.get("provenance") or {})
                    if not isinstance(prov, dict):
                        prov = {}
                    prov["case_id"] = created_case_id
                    prov["version_id"] = created_case_version_id
                    prov.setdefault("document_id", str(raw_doc["document_id"]))
                    prov.setdefault("filename", str(raw_doc.get("filename") or ""))
                    prov.setdefault("document_type", doc_type.value)
                    imported_case_docs.append(
                        CaseDocument(
                            document_id=str(raw_doc["document_id"]),
                            filename=str(raw_doc.get("filename") or ""),
                            document_type=doc_type,
                            hash=str(raw_doc.get("hash") or ""),
                            size=int(raw_doc.get("size") or 0),
                            path=None,
                            text_length=int(raw_doc.get("text_length") or 0),
                            uploaded_at=str(raw_doc.get("uploaded_at") or _utc_now()),
                            provenance=prov,
                        )
                    )
                project.case_id = created_case_id
                project.case_version_id = created_case_version_id
                project.case_version_number = imported_version.version_number
            else:
                project.case_id = created_case_id

        node_count = 0
        edge_count = 0
        imported_embedding_mode: Optional[str] = None
        if graph_snapshot is not None:
            if storage is None:
                raise BundleError("Graph storage is unavailable to import the bundle's knowledge graph")
            snapshot_to_import = _rewrite_snapshot_case_scope(
                graph_snapshot,
                case_id=created_case_id,
                case_version_id=created_case_version_id,
            )
            created_graph_id = storage.import_graph_snapshot(snapshot_to_import, name=project.name)
            project.graph_id = created_graph_id
            if not _snapshot_has_embeddings(snapshot_to_import):
                build_settings = dict(project.graph_build_settings or {})
                build_settings["embedding_mode"] = "keyword_only"
                build_settings["embedding_provider"] = "none"
                project.graph_build_settings = build_settings
                _mark_imported_sqlite_graph_keyword_only(storage, created_graph_id)
                imported_embedding_mode = "keyword_only"
            if project.status in (ProjectStatus.CREATED, ProjectStatus.ONTOLOGY_GENERATED, ProjectStatus.GRAPH_BUILDING):
                project.status = ProjectStatus.GRAPH_COMPLETED
            node_count = len(graph_snapshot.get("nodes") or [])
            edge_count = len(graph_snapshot.get("edges") or [])
        elif project.status == ProjectStatus.GRAPH_BUILDING:
            project.status = ProjectStatus.CREATED

        if created_case_id and created_case_version_id:
            ver_updates: Dict[str, Any] = {
                "graph_id": project.graph_id,
                "documents": imported_case_docs,
            }
            if imported_version_payload is not None:
                if isinstance(imported_version_payload.get("build_profile"), dict):
                    ver_updates["build_profile"] = _sanitize_nested(imported_version_payload["build_profile"])
                if isinstance(imported_version_payload.get("graph_quality"), dict):
                    ver_updates["graph_quality"] = _sanitize_nested(imported_version_payload["graph_quality"])
                if isinstance(imported_version_payload.get("status"), str) and imported_version_payload["status"]:
                    ver_updates["status"] = imported_version_payload["status"]
            CaseManager.update_version(created_case_id, created_case_version_id, **ver_updates)

        ProjectManager.save_project(project)

        sim_manager = SimulationManager()
        sim_id_map: Dict[str, str] = {}
        created_sim_ids: List[str] = []

        def _create_imported_simulation(
            old_sim_id: str,
            state_dict: Dict[str, Any],
            json_artifacts: Dict[str, Any],
            text_artifacts: Dict[str, str],
        ) -> str:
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
            for art_name, art_payload in json_artifacts.items():
                if art_name not in _ALLOWED_SIMULATION_JSON_ARTIFACTS:
                    continue
                if art_name == "simulation_config.json" and isinstance(art_payload, dict):
                    art_payload = dict(art_payload)
                    art_payload["simulation_id"] = new_sim_id
                    art_payload["project_id"] = project.project_id
                    art_payload["graph_id"] = effective_graph_id
                    if created_case_id:
                        art_payload["case_id"] = created_case_id
                    if created_case_version_id:
                        art_payload["case_version_id"] = created_case_version_id
                elif art_name == "run_state.json" and isinstance(art_payload, dict):
                    art_payload = dict(art_payload)
                    art_payload["simulation_id"] = new_sim_id
                    art_payload["process_pid"] = None
                    art_payload["process_identity"] = None
                    raw_runner_status = str(art_payload.get("runner_status") or "").strip().lower()
                    if raw_runner_status in {"running", "starting", "stopping"}:
                        art_payload["runner_status"] = "stopped"
                        art_payload["twitter_running"] = False
                        art_payload["reddit_running"] = False
                        if not art_payload.get("error"):
                            art_payload["error"] = "Interrupted during bundle export"
                        if state.status in {SimulationStatus.RUNNING, SimulationStatus.PREPARING}:
                            state.status = SimulationStatus.STOPPED
                            sim_manager._save_simulation_state(state)
                    try:
                        from ..services.simulation_runner import SimulationRunner

                        if SimulationRunner._repository is not None:
                            SimulationRunner._repository.put_simulation_run(art_payload)
                    except Exception as exc:
                        logger.debug("Skipping control DB run_state mirror for %s: %s", new_sim_id, exc)
                write_text(
                    os.path.join(sim_dir, art_name),
                    json.dumps(art_payload, ensure_ascii=False, indent=2),
                )

            for art_name, art_text in text_artifacts.items():
                if art_name not in _ALLOWED_SIMULATION_TEXT_ARTIFACTS and art_name not in _ALLOWED_SIMULATION_JSONL_ARTIFACTS:
                    continue
                dest_path = os.path.join(sim_dir, *PurePosixPath(art_name).parts)
                os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                write_text(dest_path, art_text)

            sim_id_map[old_sim_id] = new_sim_id
            created_sim_ids.append(new_sim_id)
            return new_sim_id

        for old_sim_id, state_dict, json_artifacts, text_artifacts in parsed_sims:
            _create_imported_simulation(old_sim_id, state_dict, json_artifacts, text_artifacts)

        report_id_map: Dict[str, str] = {}
        for old_report_id, report_payload, md_text, extra_report_files in parsed_reports:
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
                    {},
                )

            effective_graph_id = project.graph_id or created_graph_id or ""
            if not effective_graph_id and storage is not None:
                effective_graph_id = storage.create_graph(f"{project.name} (Imported)")
                created_graph_id = effective_graph_id
                project.graph_id = effective_graph_id
                ProjectManager.save_project(project)

            rewritten = copy.deepcopy(report_payload)
            rewritten["report_id"] = new_report_id
            rewritten["simulation_id"] = mapped_sim_id
            rewritten["graph_id"] = effective_graph_id
            rewritten.setdefault("simulation_requirement", project.simulation_requirement or "")
            rewritten.setdefault("status", "completed")
            if md_text is not None:
                rewritten["markdown_content"] = md_text

            sg = rewritten.get("source_grounding")
            if isinstance(sg, dict):
                sg = dict(sg)
                sg["graph_id"] = effective_graph_id
                if created_case_id:
                    sg["case_id"] = created_case_id
                if created_case_version_id:
                    sg["case_version_id"] = created_case_version_id
                for src_key in ("original_sources", "source_excerpts", "sources"):
                    if isinstance(sg.get(src_key), list):
                        sg[src_key] = [
                            _rewrite_scope_fields(
                                row,
                                graph_id=effective_graph_id,
                                case_id=created_case_id,
                                case_version_id=created_case_version_id,
                            )
                            for row in sg[src_key]
                        ]
                if "digest" in sg:
                    try:
                        sg["digest"] = canonical_digest({k: v for k, v in sg.items() if k != "digest"})
                    except Exception:
                        pass
                rewritten["source_grounding"] = sg

            outline = rewritten.get("outline")
            if isinstance(outline, dict) and isinstance(outline.get("sections"), list):
                for section in outline["sections"]:
                    if isinstance(section, dict) and isinstance(section.get("evidence_cards"), list):
                        section["evidence_cards"] = [
                            _rewrite_scope_fields(
                                card,
                                graph_id=effective_graph_id,
                                case_id=created_case_id,
                                case_version_id=created_case_version_id,
                            )
                            for card in section["evidence_cards"]
                        ]

            revision = dict(rewritten.get("revision") or {})
            if revision.get("parent_report_id") in report_id_map:
                revision["parent_report_id"] = report_id_map[revision["parent_report_id"]]
            if revision.get("root_report_id") in report_id_map:
                revision["root_report_id"] = report_id_map[revision["root_report_id"]]
            if isinstance(revision.get("summary_sources"), list):
                for passage in revision["summary_sources"]:
                    if isinstance(passage, dict) and isinstance(passage.get("sources"), list):
                        passage["sources"] = [
                            _rewrite_scope_fields(
                                card,
                                graph_id=effective_graph_id,
                                case_id=created_case_id,
                                case_version_id=created_case_version_id,
                            )
                            for card in passage["sources"]
                        ]
            rewritten["revision"] = revision

            try:
                report_obj = ReportManager._dict_to_report(new_report_id, rewritten)
            except (KeyError, ValueError, TypeError) as exc:
                raise BundleError(f"Invalid report metadata for {old_report_id}: {exc}") from exc
            ReportManager.save_report(report_obj)
            for art_name, art_text in extra_report_files.items():
                if art_name in _ALLOWED_REPORT_JSONL_ARTIFACTS or art_name in _ALLOWED_REPORT_JSON_ARTIFACTS:
                    write_text(ReportManager._get_report_file(new_report_id, art_name), art_text)
            report_id_map[old_report_id] = new_report_id
            created_report_ids.append(new_report_id)

        if created_case_id:
            if created_case_version_id:
                remapped_snapshots: List[Dict[str, Any]] = []
                for snap in ((imported_version_payload or {}).get("prediction_snapshots") or []):
                    if not isinstance(snap, dict):
                        continue
                    snap_copy = copy.deepcopy(snap)
                    meta = snap_copy.get("_meta")
                    if isinstance(meta, dict):
                        if meta.get("report_id") in report_id_map:
                            meta["report_id"] = report_id_map[meta["report_id"]]
                        if meta.get("simulation_id") in sim_id_map:
                            meta["simulation_id"] = sim_id_map[meta["simulation_id"]]
                    remapped_snapshots.append(snap_copy)
                CaseManager.update_version(
                    created_case_id,
                    created_case_version_id,
                    simulation_ids=list(created_sim_ids),
                    report_ids=list(created_report_ids),
                    prediction_snapshots=remapped_snapshots,
                )
            if case_data and isinstance(case_data.get("outcomes"), list) and case_data["outcomes"]:
                case_obj = CaseManager.get_case(created_case_id)
                if case_obj is not None:
                    exported_ver_id = (imported_version_payload or {}).get("version_id")
                    exported_ver_num = (imported_version_payload or {}).get("version_number")
                    remapped_outcomes = []
                    for out in case_data["outcomes"]:
                        if not isinstance(out, dict):
                            continue
                        out_ver_id = out.get("version_id")
                        if exported_ver_id and out_ver_id and out_ver_id != exported_ver_id:
                            continue
                        if (
                            exported_ver_num is not None
                            and not out_ver_id
                            and out.get("version_number") is not None
                            and out.get("version_number") != exported_ver_num
                        ):
                            continue
                        out_copy = copy.deepcopy(out)
                        out_copy["case_id"] = created_case_id
                        if created_case_version_id and out_copy.get("version_id"):
                            out_copy["version_id"] = created_case_version_id
                        remapped_outcomes.append(out_copy)
                    case_obj.outcomes = remapped_outcomes
                    CaseManager.save_case(case_obj)

        result: Dict[str, Any] = {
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
        if created_case_id:
            result["case_id"] = created_case_id
        if created_case_version_id:
            result["case_version_id"] = created_case_version_id
        if imported_embedding_mode:
            result["embedding_mode"] = imported_embedding_mode
        return result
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
        if created_case_id:
            try:
                if CaseManager._repository is not None:
                    CaseManager._repository.delete_case(created_case_id)
                else:
                    shutil.rmtree(CaseManager._get_case_dir(created_case_id), ignore_errors=True)
            except Exception:
                pass
        if created_project_id:
            try:
                ProjectManager.delete_project(created_project_id)
            except Exception:
                pass
        raise
