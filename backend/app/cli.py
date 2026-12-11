"""
CrowdLens Headless CLI (`crowdlens`).

Allows developers, CI pipelines, and AI coding agents to trigger CrowdLens
pre-run Missing Evidence Radar audits, Red-Team War Room debates (with live
`[UNSUPPORTED BY SOURCES]` flagging), Pricing & Negotiation Arenas, Phase 4
Calibration Ledgers, 5 Open Starter Benchmark Packs, and the Stdio MCP Server
headlessly against local PRDs, RFCs, architecture docs, and policy drafts.

Zero local models or external API keys required for deterministic offline mode.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext, redirect_stdout
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import Config
from .models.case import CaseManager
from .services.arena_engine import (
    SUPPORTED_ARENA_TYPES,
    UNSUPPORTED_FLAG,
    audit_war_room_claim,
    run_arena,
)
from .services.benchmark_packs import (
    BENCHMARK_PACKS,
    BenchmarkError,
    ingest_local_documents_to_simulation,
    isolated_sqlite_workspace,
    list_benchmark_packs,
    render_benchmark_scorecard_markdown,
    run_all_benchmark_packs,
    run_benchmark_pack,
)
from .services.calibration_ledger import get_workspace_calibration_ledger
from .services.evidence_radar import analyze_missing_evidence
from .storage.control_db import ControlDatabase

_READABLE_EXTENSIONS = {".md", ".txt", ".rst", ".csv", ".json", ".yaml", ".yml", ".html"}
_MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MB cap per file for deterministic headless ingestion


def _read_source_file(path: Path) -> str:
    if path.stat().st_size > _MAX_FILE_BYTES:
        raise ValueError(f"Source file exceeds 2 MB headless limit: {path}")
    if path.suffix.lower() == ".pdf":
        try:
            import fitz  # PyMuPDF

            with fitz.open(str(path)) as doc:
                return "\n\n".join(page.get_text("text") for page in doc)
        except Exception as exc:
            raise ValueError(f"Unable to extract text from PDF {path}: {exc}") from exc
    return path.read_text(encoding="utf-8", errors="replace")


def load_local_sources(paths: Sequence[str]) -> List[Tuple[str, str]]:
    """Load one or more local files or directories into (filename, text) pairs."""
    collected: List[Tuple[str, str]] = []
    for raw in paths:
        target = Path(raw).expanduser().resolve()
        if not target.exists():
            raise FileNotFoundError(f"Source path not found: {raw}")
        if target.is_file():
            text = _read_source_file(target)
            if text.strip():
                collected.append((target.name, text))
        elif target.is_dir():
            for child in sorted(target.rglob("*")):
                if not child.is_file():
                    continue
                if child.name.startswith(".") or any(part.startswith(".") for part in child.relative_to(target).parts):
                    continue
                if child.suffix.lower() not in _READABLE_EXTENSIONS and child.suffix.lower() != ".pdf":
                    continue
                text = _read_source_file(child)
                if text.strip():
                    collected.append((str(child.relative_to(target)), text))
    if not collected:
        raise ValueError("No readable non-empty documents found in the provided path(s).")
    return collected


def run_headless_audit(
    sources: List[Tuple[str, str]],
    *,
    requirement: str,
    arena_type: str = "red_team_war_room",
    rounds: Optional[int] = None,
    challenges: Optional[List[str]] = None,
    arena_params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run Missing Evidence Radar + Domain Arena headlessly in an isolated SQLite workspace."""
    if arena_type not in SUPPORTED_ARENA_TYPES:
        raise ValueError(
            f"Unsupported arena '{arena_type}'. Supported: {', '.join(SUPPORTED_ARENA_TYPES)}"
        )
    req = str(requirement or "").strip() or "Evaluate stakeholder alignment, risks, and evidence coverage."

    with isolated_sqlite_workspace() as (storage, _base):
        project, sim_state, graph_data = ingest_local_documents_to_simulation(
            sources,
            requirement=req,
            storage=storage,
            project_name=f"CLI Audit ({sources[0][0]})",
        )
        radar = analyze_missing_evidence(
            project.graph_id,
            storage,
            simulation_requirement=req,
            project=project,
        )
        params = dict(arena_params or {})
        if arena_type == "red_team_war_room":
            params.setdefault("motion", req)
            if rounds is not None:
                params["rounds"] = rounds
            if challenges:
                params["red_team_challenges"] = list(challenges)
        elif arena_type == "negotiation_arena":
            params.setdefault("issue", req)
            if rounds is not None:
                params["rounds"] = rounds
        else:
            if rounds is not None:
                params["rounds"] = rounds

        arena_result = run_arena(
            sim_state.simulation_id,
            arena_type=arena_type,
            storage=storage,
            params=params,
        )

    return {
        "schema_version": "crowdlens-headless-run-v1",
        "mode": "deterministic_offline_sqlite",
        "requirement": req,
        "documents": [name for name, _ in sources],
        "graph_stats": {
            "nodes": len(graph_data.get("nodes") or []),
            "edges": len(graph_data.get("edges") or []),
        },
        "evidence_radar": radar,
        "arena": arena_result,
    }


def run_headless_claim_audit(
    sources: List[Tuple[str, str]],
    *,
    claim: str,
) -> Dict[str, Any]:
    """Run the live Source-Citation Guard on a single claim against local documents."""
    with isolated_sqlite_workspace() as (storage, _base):
        _project, sim_state, _graph_data = ingest_local_documents_to_simulation(
            sources,
            requirement=claim,
            storage=storage,
            project_name="CLI Claim Audit",
        )
        audit = audit_war_room_claim(sim_state.simulation_id, claim, storage=storage)
    return {
        "schema_version": "crowdlens-claim-audit-v1",
        "documents": [name for name, _ in sources],
        "audit": audit,
    }


def load_workspace_calibration_ledger(uploads_dir: Optional[str] = None) -> Dict[str, Any]:
    """Read the workspace calibration ledger, auto-discovering SQLite ControlDatabase when present."""
    saved_cases_dir = CaseManager.CASES_DIR
    saved_repo = CaseManager._repository
    try:
        if uploads_dir:
            base = Path(str(uploads_dir)).expanduser().resolve()
            db_path = base / "crowdlens.db"
            CaseManager.CASES_DIR = str(base / "cases")
            if db_path.is_file():
                CaseManager.configure_repository(ControlDatabase(db_path))
            else:
                CaseManager.configure_repository(None)
        else:
            default_db = (
                Path(Config.CONTROL_DB_PATH).expanduser().resolve()
                if getattr(Config, "CONTROL_DB_PATH", None)
                else None
            )
            fallback_db = Path(Config.UPLOAD_FOLDER).expanduser().resolve() / "crowdlens.db"
            chosen_db = (
                default_db
                if (default_db is not None and default_db.is_file())
                else (fallback_db if fallback_db.is_file() else None)
            )
            if chosen_db is not None:
                if getattr(saved_repo, "path", None) != chosen_db:
                    CaseManager.configure_repository(ControlDatabase(chosen_db))
            elif saved_repo is None:
                CaseManager.CASES_DIR = str(Path(Config.UPLOAD_FOLDER).expanduser().resolve() / "cases")
                CaseManager.configure_repository(None)
        return get_workspace_calibration_ledger()
    finally:
        CaseManager.CASES_DIR = saved_cases_dir
        CaseManager.configure_repository(saved_repo)


def _emit_output(payload: Dict[str, Any], *, as_json: bool, output_path: Optional[str], text: str) -> None:
    if output_path:
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(text)


def _format_run_summary(payload: Dict[str, Any]) -> str:
    radar = payload["evidence_radar"]
    arena = payload["arena"]
    lines = [
        "CrowdLens Headless Audit (deterministic offline SQLite)",
        f"  Documents: {', '.join(payload['documents'])}",
        f"  Graph: {payload['graph_stats']['nodes']} nodes · {payload['graph_stats']['edges']} edges",
        f"  Missing Evidence Radar: {radar['score']}/100 ({radar['readiness_level']}) · {len(radar['blind_spots'])} blind spot(s)",
    ]
    for spot in radar["blind_spots"][:5]:
        lines.append(f"    - [{spot['severity'].upper()}] {spot['title']}: {spot['detail']}")

    atype = arena["arena_type"]
    summary = arena.get("summary") or {}
    lines.append(f"  Arena ({atype}):")
    if atype == "red_team_war_room":
        lines.append(
            f"    Turns: {summary.get('total_turns')} · Supported: {summary.get('supported_turns')} · "
            f"Unsupported flags: {summary.get('unsupported_turns')} · Grounding: {summary.get('grounding_rate_pct')}%"
        )
        for flag in arena.get("unsupported_flags") or []:
            lines.append(f"    ! {UNSUPPORTED_FLAG} R{flag['round']} {flag['speaker']}: {flag['reason']}")
    elif atype == "pricing_adoption_lab":
        lines.append(
            f"    Final Retention: {summary.get('final_retention_rate_pct')}% · "
            f"Cumulative Revenue: ${summary.get('cumulative_revenue_cents', 0) / 100:,.2f} · "
            f"EconomyStore Ledger Verified: {arena.get('economy_ledger_check', {}).get('invariants_verified')}"
        )
    elif atype == "negotiation_arena":
        lines.append(
            f"    Outcome: {arena.get('outcome')} · Rounds: {arena.get('rounds_completed')} · "
            f"ZOPA Exists: {arena.get('zopa', {}).get('exists')}"
        )
    return "\n".join(lines)


def _format_benchmark_summary(payload: Dict[str, Any]) -> str:
    if "results" in payload:
        agg = payload["aggregate"]
        lines = [
            f"CrowdLens 5-Pack Open Benchmark Suite ({payload['mode']})",
            f"  Mean Stance Accuracy:    {agg['mean_stance_accuracy_pct']}%",
            f"  Mean Source Fidelity:    {agg['mean_source_fidelity_pct']}%",
            f"  Hallucination Catch:     {agg['mean_hallucination_catch_rate_pct']}%",
            f"  Mean Evidence Radar:     {agg['mean_evidence_radar_score']}/100",
            f"  All Arenas Verified:     {agg['all_domain_arenas_verified']}",
            f"  Total Wall Time:         {agg['total_wall_time_ms']} ms",
            "",
            "Pack Results:",
        ]
        for r in payload["results"]:
            m = r["metrics"]
            lines.append(
                f"  - {r['pack_id']:<28} stance={m['stance_accuracy_pct']:>5.1f}%  "
                f"fidelity={m['source_fidelity_pct']:>5.1f}%  catch={m['hallucination_catch_rate_pct']:>5.1f}%  "
                f"radar={m['evidence_radar_score']:>3}/100  arena_ok={m['domain_arena_verified']}  "
                f"time={m['wall_time_ms']}ms"
            )
        return "\n".join(lines)

    m = payload["metrics"]
    return (
        f"CrowdLens Benchmark Pack: {payload['title']} ({payload['pack_id']})\n"
        f"  Stance Accuracy:     {m['stance_accuracy_pct']}%\n"
        f"  Source Fidelity:     {m['source_fidelity_pct']}%\n"
        f"  Hallucination Catch: {m['hallucination_catch_rate_pct']}%\n"
        f"  Evidence Radar:      {m['evidence_radar_score']}/100 ({m['evidence_radar_blind_spots']} blind spots)\n"
        f"  Domain Arena ({m['domain_arena_type']}): verified={m['domain_arena_verified']}\n"
        f"  Wall Time:           {m['wall_time_ms']} ms"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crowdlens",
        description="CrowdLens headless CLI for evidence audits, Red-Team War Room, benchmarks, and MCP.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # crowdlens run
    p_run = sub.add_parser("run", help="Run Missing Evidence Radar + Domain Arena against local docs.")
    p_run.add_argument("paths", nargs="+", help="One or more Markdown, text, PDF files or directories.")
    p_run.add_argument("-r", "--requirement", default="", help="Decision question or policy motion to audit.")
    p_run.add_argument(
        "--arena",
        choices=list(SUPPORTED_ARENA_TYPES),
        default="red_team_war_room",
        help="Domain arena to run alongside Missing Evidence Radar.",
    )
    p_run.add_argument("--rounds", type=int, default=None, help="Override arena round count.")
    p_run.add_argument(
        "--challenge",
        action="append",
        default=[],
        help="Inject a Red-Team challenge claim to check against source provenance (repeatable).",
    )
    p_run.add_argument(
        "--min-radar-score",
        type=int,
        default=None,
        help="Exit with code 2 if Missing Evidence Radar score is below this threshold (CI gate).",
    )
    p_run.add_argument(
        "--fail-on-unsupported",
        action="store_true",
        help="Exit with code 3 if any War Room turn is flagged [UNSUPPORTED BY SOURCES] (CI gate).",
    )
    p_run.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_run.add_argument("-o", "--output", default=None, help="Write full JSON artifact to file.")

    # crowdlens audit
    p_audit = sub.add_parser("audit", help="Check a single claim against local source docs via the Citation Guard.")
    p_audit.add_argument("paths", nargs="+", help="Source files or directories.")
    p_audit.add_argument("--claim", required=True, help="Statement to verify against source provenance.")
    p_audit.add_argument("--json", action="store_true", help="Emit JSON output.")

    # crowdlens benchmark
    p_bench = sub.add_parser("benchmark", help="List or run the 5 Open Starter Benchmark Packs.")
    bench_sub = p_bench.add_subparsers(dest="bench_action", required=True)
    p_blist = bench_sub.add_parser("list", help="List available starter benchmark packs.")
    p_blist.add_argument("--json", action="store_true")

    p_brun = bench_sub.add_parser("run", help="Run one or all 5 starter benchmark packs.")
    p_brun.add_argument(
        "pack_target",
        nargs="?",
        default=None,
        metavar="PACK",
        help=f"Pack ID ({', '.join(BENCHMARK_PACKS.keys())}) or 'all' (default: all).",
    )
    p_brun.add_argument(
        "--pack",
        dest="pack_option",
        default=None,
        help=f"Pack ID ({', '.join(BENCHMARK_PACKS.keys())}) or 'all'.",
    )
    p_brun.add_argument(
        "--format",
        choices=("text", "markdown", "json"),
        default="text",
        help="Output format: text (default), markdown scorecard, or json.",
    )
    p_brun.add_argument(
        "--scorecard",
        action="store_true",
        help="Emit a Markdown benchmark scorecard (alias for --format markdown).",
    )
    p_brun.add_argument("--json", action="store_true", help="Emit JSON output (alias for --format json).")
    p_brun.add_argument(
        "-o",
        "--output",
        default=None,
        help="Write scorecard artifact to file (Markdown for --scorecard/--format markdown or .md files; JSON otherwise).",
    )

    # crowdlens calibration
    p_cal = sub.add_parser("calibration", help="Inspect the workspace Phase 4 Calibration Ledger.")
    p_cal.add_argument("--uploads-dir", default=None, help="Optional uploads directory containing cases/.")
    p_cal.add_argument("--json", action="store_true")

    # crowdlens retrieval-eval
    p_ret = sub.add_parser(
        "retrieval-eval",
        help="Evaluate hybrid graph-aware reranking + temporal edge decay vs. baseline.",
    )
    p_ret.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    p_ret.add_argument("--json", action="store_true", help="Emit JSON output (alias for --format json).")
    p_ret.add_argument("-o", "--output", default=None, help="Optional output file path.")

    # crowdlens mcp
    sub.add_parser("mcp", help="Start the CrowdLens Stdio MCP Server for AI coding agents.")

    return parser


def _route_logs_to_stderr(*, quiet: bool = False) -> None:
    """Keep stdout strictly pure for --json output and stdio MCP JSON-RPC framing."""
    loggers = [logging.getLogger()] + [
        lg for lg in logging.Logger.manager.loggerDict.values() if isinstance(lg, logging.Logger)
    ]
    for lg in loggers:
        for handler in list(lg.handlers):
            if isinstance(handler, logging.StreamHandler) and getattr(handler, "stream", None) is sys.stdout:
                handler.setStream(sys.stderr)
        if quiet and lg.name.startswith("crowdlens"):
            lg.setLevel(logging.WARNING)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    is_json = bool(getattr(args, "json", False) or getattr(args, "format", "text") == "json")
    is_markdown = bool(getattr(args, "scorecard", False) or getattr(args, "format", "text") == "markdown")
    structured_stdout = is_json or is_markdown
    _route_logs_to_stderr(quiet=bool(structured_stdout or args.command == "mcp"))
    work_ctx = redirect_stdout(sys.stderr) if structured_stdout else nullcontext()

    try:
        if args.command == "run":
            with work_ctx:
                sources = load_local_sources(args.paths)
                payload = run_headless_audit(
                    sources,
                    requirement=args.requirement,
                    arena_type=args.arena,
                    rounds=args.rounds,
                    challenges=args.challenge,
                )
            _emit_output(payload, as_json=args.json, output_path=args.output, text=_format_run_summary(payload))

            if args.min_radar_score is not None and payload["evidence_radar"]["score"] < args.min_radar_score:
                return 2
            if args.fail_on_unsupported and payload["arena"].get("summary", {}).get("unsupported_turns", 0) > 0:
                return 3
            return 0

        if args.command == "audit":
            with work_ctx:
                sources = load_local_sources(args.paths)
                payload = run_headless_claim_audit(sources, claim=args.claim)
            audit = payload["audit"]
            status_line = (
                f"{UNSUPPORTED_FLAG} ({audit['reason']})"
                if audit["flagged_unsupported"]
                else f"{audit['citation_status'].upper()} — {audit['reason']}"
            )
            _emit_output(payload, as_json=args.json, output_path=None, text=status_line)
            return 3 if audit["flagged_unsupported"] else 0

        if args.command == "benchmark":
            if args.bench_action == "list":
                with work_ctx:
                    packs = list_benchmark_packs()
                payload = {"packs": packs, "count": len(packs)}
                lines = ["CrowdLens Open Starter Benchmark Packs:"]
                for p in packs:
                    lines.append(f"  - {p['pack_id']:<28} {p['title']} [{p['domain']}] ({p['arena_type']})")
                _emit_output(payload, as_json=args.json, output_path=None, text="\n".join(lines))
                return 0

            if args.bench_action == "run":
                pack_target = getattr(args, "pack_target", None)
                pack_option = getattr(args, "pack_option", None)
                if pack_target and pack_option and pack_target.strip().lower() != pack_option.strip().lower():
                    raise BenchmarkError(
                        f"Conflicting pack arguments: '{pack_target}' vs '--pack {pack_option}'"
                    )
                selected_pack = (pack_option or pack_target or "all").strip().lower()

                with work_ctx:
                    if selected_pack == "all":
                        payload = run_all_benchmark_packs()
                    else:
                        payload = run_benchmark_pack(selected_pack)

                if args.json or args.format == "json":
                    output_format = "json"
                elif args.scorecard or args.format == "markdown":
                    output_format = "markdown"
                else:
                    output_format = "text"

                output_path = args.output
                write_markdown = (
                    output_format == "markdown"
                    or (
                        bool(output_path)
                        and Path(output_path).suffix.lower() in {".md", ".markdown"}
                        and output_format != "json"
                    )
                )
                markdown_text = (
                    render_benchmark_scorecard_markdown(payload)
                    if (output_format == "markdown" or write_markdown)
                    else None
                )

                if output_path:
                    out = Path(output_path).expanduser().resolve()
                    out.parent.mkdir(parents=True, exist_ok=True)
                    if write_markdown and markdown_text is not None:
                        out.write_text(markdown_text, encoding="utf-8")
                    else:
                        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

                if output_format == "json":
                    print(json.dumps(payload, ensure_ascii=False, indent=2))
                elif output_format == "markdown" and markdown_text is not None:
                    print(markdown_text, end="")
                else:
                    print(_format_benchmark_summary(payload))
                return 0

        if args.command == "calibration":
            with work_ctx:
                ledger = load_workspace_calibration_ledger(args.uploads_dir)
            s = ledger["summary"]
            text = (
                f"CrowdLens Calibration Ledger\n"
                f"  Cases resolved:   {s.get('resolved_cases_count', 0)}/{s.get('total_cases', 0)}\n"
                f"  Scored outcomes:  {s.get('total_scored_outcomes', 0)}\n"
                f"  Mean Brier score: {s.get('mean_brier_score')}\n"
                f"  Brier Skill:      {s.get('mean_brier_skill_score')}\n"
                f"  Hit rate:         {s.get('hit_rate_pct')}%\n"
                f"  Note:             {s.get('honest_note')}"
            )
            _emit_output(ledger, as_json=args.json, output_path=None, text=text)
            return 0

        if args.command == "retrieval-eval":
            from .services.retrieval_benchmark import render_retrieval_eval_markdown, run_retrieval_benchmark

            result = run_retrieval_benchmark(
                graph_weight=Config.RETRIEVAL_GRAPH_WEIGHT,
                decay_half_life_days=Config.RETRIEVAL_TEMPORAL_DECAY_DAYS,
                expired_penalty=Config.RETRIEVAL_EXPIRED_PENALTY,
            )
            fmt = "json" if (args.json or args.format == "json") else args.format
            md_text = render_retrieval_eval_markdown(result) if fmt == "markdown" else None
            if args.output:
                out = Path(args.output).expanduser().resolve()
                out.parent.mkdir(parents=True, exist_ok=True)
                if fmt == "markdown" or (out.suffix.lower() in {".md", ".markdown"} and fmt != "json"):
                    out.write_text(render_retrieval_eval_markdown(result), encoding="utf-8")
                else:
                    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            if fmt == "json":
                print(json.dumps(result, ensure_ascii=False, indent=2))
            elif fmt == "markdown" and md_text is not None:
                print(md_text, end="")
            else:
                s = result["summary"]
                print(
                    f"CrowdLens Retrieval Reranking Eval ({s['total_cases']} cases)\n"
                    f"  MRR@5:    {s['baseline']['mrr@5']:.3f} -> {s['reranked']['mrr@5']:.3f} ({s['delta']['mrr@5']:+.3f})\n"
                    f"  NDCG@5:   {s['baseline']['ndcg@5']:.3f} -> {s['reranked']['ndcg@5']:.3f} ({s['delta']['ndcg@5']:+.3f})\n"
                    f"  Recall@5: {s['baseline']['recall@5']:.3f} -> {s['reranked']['recall@5']:.3f} ({s['delta']['recall@5']:+.3f})"
                )
            return 0

        if args.command == "mcp":
            from .mcp_server import serve_stdio

            serve_stdio()
            return 0

    except (BenchmarkError, FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
