"""
CrowdLens Stdio MCP Server (Phase 4 — Developer & Agent Ecosystem).

Zero-extra-dependency Model Context Protocol (MCP) server over stdio
(JSON-RPC 2.0, supporting both newline-delimited JSON-RPC and Content-Length
framing) so AI coding agents, IDEs, and CI workflows can programmatically run:
  - `crowdlens_evidence_radar`   : Pre-run Missing Evidence Radar blind-spot audit
  - `crowdlens_red_team`         : Red-Team War Room debate + [UNSUPPORTED BY SOURCES] guard
  - `crowdlens_audit_claim`      : Single-claim live source-citation guard
  - `crowdlens_run_arena`        : Pricing & Market Adoption Lab or Negotiation & Settlement Arena
  - `crowdlens_list_benchmarks`  : List the 5 Open Starter Benchmark Packs
  - `crowdlens_run_benchmark`    : Run 1 or all 5 Starter Benchmark Packs and return scorecards
  - `crowdlens_calibration_ledger`: Read the workspace Phase 4 Calibration Ledger

All tools work 100% offline/deterministically on SQLite with zero local LLM required.
"""

from __future__ import annotations

from contextlib import redirect_stdout
import json
import os
import sys
from typing import Any, BinaryIO, Dict, List, Optional, Tuple

from .cli import _route_logs_to_stderr, load_local_sources, run_headless_audit, run_headless_claim_audit
from .models.case import CaseManager
from .services.arena_engine import SUPPORTED_ARENA_TYPES
from .services.benchmark_packs import (
    BENCHMARK_PACKS,
    BenchmarkError,
    ingest_local_documents_to_simulation,
    isolated_sqlite_workspace,
    list_benchmark_packs,
    run_all_benchmark_packs,
    run_benchmark_pack,
)
from .services.calibration_ledger import get_workspace_calibration_ledger
from .services.evidence_radar import analyze_missing_evidence

SERVER_INFO = {
    "name": "crowdlens",
    "version": "0.2.0",
}
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "crowdlens_evidence_radar",
        "description": (
            "Audit local documents or inline text (PRD, RFC, policy draft, legal memo) against a "
            "decision requirement before simulation and return a 0-100 Missing Evidence Radar score "
            "plus prioritized structural blind spots."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "requirement": {"type": "string", "description": "Decision question or policy motion to check coverage against."},
                "text": {"type": "string", "description": "Inline document text (alternative to paths)."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Local file or directory paths to ingest."},
            },
            "required": ["requirement"],
        },
    },
    {
        "name": "crowdlens_red_team",
        "description": (
            "Run a deterministic Red-Team War Room adversarial debate over local documents or inline "
            "text with live [UNSUPPORTED BY SOURCES] citation guarding."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "motion": {"type": "string", "description": "Proposal or decision motion to stress-test."},
                "text": {"type": "string", "description": "Inline document text (alternative to paths)."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Local file or directory paths."},
                "rounds": {"type": "integer", "minimum": 1, "maximum": 6, "default": 3},
                "challenges": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional adversarial claims to inject and verify against source provenance.",
                },
            },
            "required": ["motion"],
        },
    },
    {
        "name": "crowdlens_audit_claim",
        "description": (
            "Check a single statement against local documents or inline text using CrowdLens's "
            "live Source-Citation Guard. Returns supported/partial/unsupported, [UNSUPPORTED BY SOURCES] "
            "flag, unverified numbers, and verbatim graph citations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "claim": {"type": "string", "description": "Statement to verify."},
                "text": {"type": "string", "description": "Inline source document text (alternative to paths)."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Local file or directory paths."},
            },
            "required": ["claim"],
        },
    },
    {
        "name": "crowdlens_run_arena",
        "description": (
            "Run a CrowdLens Domain-Native Arena (pricing_adoption_lab backed by EconomyStore double-entry "
            "wallets, negotiation_arena with ZOPA & deadlock triggers, or red_team_war_room) against "
            "local documents or inline text."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "arena_type": {"type": "string", "enum": list(SUPPORTED_ARENA_TYPES)},
                "requirement": {"type": "string", "description": "Scenario requirement or issue."},
                "text": {"type": "string", "description": "Inline document text (alternative to paths)."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Local file or directory paths."},
                "params": {"type": "object", "description": "Arena-specific parameters (pricing cents, reservation bounds, rounds)."},
            },
            "required": ["arena_type"],
        },
    },
    {
        "name": "crowdlens_list_benchmarks",
        "description": "List all 5 CrowdLens Open Starter Benchmark Packs (SaaS Pricing Shock, OSS License Change, Product Recall Crisis, Legal Motion Risk, Regulatory Compliance Shift).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "crowdlens_run_benchmark",
        "description": "Run one or all 5 Open Starter Benchmark Packs offline on SQLite and return reproducible scorecards (stance accuracy, source fidelity, hallucination catch rate, radar score, arena check, wall time).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pack_id": {
                    "type": "string",
                    "description": f"One of {', '.join(BENCHMARK_PACKS.keys())} or 'all'.",
                    "default": "all",
                }
            },
        },
    },
    {
        "name": "crowdlens_calibration_ledger",
        "description": "Read the workspace-wide Phase 4 Calibration Ledger (mean Brier score, Brier Skill Score, hit rate, reliability diagram buckets, and recurring missing-evidence blind spots).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uploads_dir": {"type": "string", "description": "Optional uploads directory containing cases/."},
            },
        },
    },
]

RESOURCES_LIST: List[Dict[str, Any]] = [
    {
        "uri": "crowdlens://benchmarks",
        "name": "CrowdLens 5 Open Starter Benchmark Packs",
        "description": "Catalog of CrowdLens's 5 reproducible decision-simulation benchmark packs.",
        "mimeType": "application/json",
    }
]


def _resolve_sources_from_args(args: Dict[str, Any]) -> List[Tuple[str, str]]:
    text = str(args.get("text") or "").strip()
    paths = args.get("paths")
    sources: List[Tuple[str, str]] = []
    if isinstance(paths, list) and paths:
        sources.extend(load_local_sources([str(p) for p in paths]))
    if text:
        sources.append(("inline-document.md", text))
    if not sources:
        raise ValueError("Provide either non-empty 'text' or local 'paths'.")
    return sources


def execute_tool(name: str, arguments: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Execute one registered CrowdLens MCP tool and return a JSON-serializable result dict."""
    args = dict(arguments or {})

    if name == "crowdlens_evidence_radar":
        req = str(args.get("requirement") or "").strip()
        if not req:
            raise ValueError("requirement is required")
        sources = _resolve_sources_from_args(args)
        with isolated_sqlite_workspace() as (storage, _base):
            project, _sim, graph_data = ingest_local_documents_to_simulation(
                sources, requirement=req, storage=storage, project_name="MCP Evidence Radar"
            )
            radar = analyze_missing_evidence(
                project.graph_id, storage, simulation_requirement=req, project=project
            )
        return {
            "documents": [n for n, _ in sources],
            "graph_stats": {
                "nodes": len(graph_data.get("nodes") or []),
                "edges": len(graph_data.get("edges") or []),
            },
            "evidence_radar": radar,
        }

    if name == "crowdlens_red_team":
        motion = str(args.get("motion") or "").strip()
        if not motion:
            raise ValueError("motion is required")
        sources = _resolve_sources_from_args(args)
        challenges = args.get("challenges")
        if challenges is not None and not isinstance(challenges, list):
            raise ValueError("challenges must be a list of strings")
        return run_headless_audit(
            sources,
            requirement=motion,
            arena_type="red_team_war_room",
            rounds=args.get("rounds"),
            challenges=[str(c) for c in (challenges or [])],
        )

    if name == "crowdlens_audit_claim":
        claim = str(args.get("claim") or "").strip()
        if not claim:
            raise ValueError("claim is required")
        sources = _resolve_sources_from_args(args)
        return run_headless_claim_audit(sources, claim=claim)

    if name == "crowdlens_run_arena":
        arena_type = str(args.get("arena_type") or "").strip().lower()
        if arena_type not in SUPPORTED_ARENA_TYPES:
            raise ValueError(f"Unsupported arena_type '{arena_type}'")
        sources = _resolve_sources_from_args(args)
        req = str(args.get("requirement") or "").strip()
        params = args.get("params") if isinstance(args.get("params"), dict) else {}
        return run_headless_audit(
            sources,
            requirement=req,
            arena_type=arena_type,
            arena_params=params,
        )

    if name == "crowdlens_list_benchmarks":
        packs = list_benchmark_packs()
        return {"packs": packs, "count": len(packs)}

    if name == "crowdlens_run_benchmark":
        pack_id = str(args.get("pack_id") or "all").strip().lower()
        if pack_id == "all":
            return run_all_benchmark_packs()
        return run_benchmark_pack(pack_id)

    if name == "crowdlens_calibration_ledger":
        uploads_dir = args.get("uploads_dir")
        saved_cases_dir = CaseManager.CASES_DIR
        saved_repo = CaseManager._repository
        try:
            if uploads_dir:
                CaseManager.CASES_DIR = os.path.join(os.path.abspath(str(uploads_dir)), "cases")
                CaseManager.configure_repository(None)
            return get_workspace_calibration_ledger()
        finally:
            CaseManager.CASES_DIR = saved_cases_dir
            CaseManager.configure_repository(saved_repo)

    raise KeyError(f"Unknown tool: {name}")


def handle_jsonrpc_message(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Process one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    msg_id = message.get("id")
    method = str(message.get("method") or "")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    # Notifications have no id and require no response
    if msg_id is None and method.startswith("notifications/"):
        return None

    def ok(result: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def err(code: int, text: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": text}}

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION)
        return ok({
            "protocolVersion": client_ver,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "serverInfo": SERVER_INFO,
        })

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok({"tools": TOOL_DEFINITIONS})

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            result = execute_tool(tool_name, tool_args)
            return ok({
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(result, ensure_ascii=False, indent=2),
                    }
                ],
                "structuredContent": result,
                "isError": False,
            })
        except KeyError as exc:
            return err(-32601, str(exc))
        except (BenchmarkError, FileNotFoundError, ValueError) as exc:
            return ok({
                "content": [{"type": "text", "text": f"Error: {exc}"}],
                "isError": True,
            })
        except Exception as exc:
            return ok({
                "content": [{"type": "text", "text": f"Internal error: {exc}"}],
                "isError": True,
            })

    if method == "resources/list":
        return ok({"resources": RESOURCES_LIST})

    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if uri == "crowdlens://benchmarks":
            packs = list_benchmark_packs()
            return ok({
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps({"packs": packs, "count": len(packs)}, ensure_ascii=False, indent=2),
                    }
                ]
            })
        return err(-32602, f"Unknown resource URI: {uri}")

    if msg_id is None:
        return None
    return err(-32601, f"Method not found: {method}")


def _read_message(stream: BinaryIO) -> Tuple[Optional[Dict[str, Any]], str]:
    """Read one JSON-RPC message supporting both newline-delimited JSON and Content-Length framing."""
    while True:
        raw_line = stream.readline()
        if not raw_line:
            return None, "jsonl"
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            # Consume remaining headers until blank line
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            if not body:
                return None, "lsp"
            return json.loads(body.decode("utf-8")), "lsp"
        return json.loads(stripped.decode("utf-8")), "jsonl"


def _write_message(stream: BinaryIO, payload: Dict[str, Any], framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "lsp":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(
    in_stream: Optional[BinaryIO] = None,
    out_stream: Optional[BinaryIO] = None,
) -> None:
    """Run the CrowdLens MCP server loop over stdin/stdout until EOF."""
    reader = in_stream or sys.stdin.buffer
    writer = out_stream or sys.stdout.buffer
    _route_logs_to_stderr(quiet=True)

    while True:
        try:
            message, framing = _read_message(reader)
        except json.JSONDecodeError as exc:
            _write_message(
                writer,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                "jsonl",
            )
            continue
        if message is None:
            break
        with redirect_stdout(sys.stderr):
            response = handle_jsonrpc_message(message)
        if response is not None:
            _write_message(writer, response, framing)


if __name__ == "__main__":
    serve_stdio()
