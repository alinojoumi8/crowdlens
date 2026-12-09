"""
Web Brief Exporter — builds a self-contained, zero-backend interactive HTML brief
from any saved CrowdLens report, its source graph snapshot, evidence excerpts,
and simulated participant/activity artifacts.

Security guarantees:
- Strict field allowlisting (never exports local filesystem paths, credentials, or tracebacks).
- Safe JSON script embedding (escapes <, >, &, </, U+2028, U+2029).
- Zero external network dependencies (no CDN scripts, fonts, or stylesheets).
- Strict Content-Security-Policy meta tag (`default-src 'none'`).
- Client-side rendering builds DOM safely with escaped text (never executes embedded HTML/JS).
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import html
import json
import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from ..config import Config
from ..services.report_agent import Report, ReportManager
from ..services.report_semantics import current_review as compute_current_review
from ..services.workspace import visible

logger = logging.getLogger("crowdlens.web_brief_exporter")

SCHEMA_VERSION = "crowdlens-web-brief-v1"
MAX_GRAPH_NODES = 250
MAX_GRAPH_EDGES = 600
MAX_ACTIONS = 150
MAX_PARTICIPANTS = 120
MAX_EVIDENCE = 200
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_str(value: Any, limit: int = 8000) -> str:
    if value is None:
        return ""
    text = str(value)
    return text[:limit] if len(text) > limit else text


def _safe_filename_stem(report_id: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("-", str(report_id or "report")).strip("-.")
    return (cleaned or "report")[:80]


def _safe_basename(name: Any) -> Optional[str]:
    if not isinstance(name, str) or not name.strip():
        return None
    # Strip any accidental directory components so local host paths never leak.
    return os.path.basename(name.strip().replace("\\", "/"))[:200] or None


def _json_for_html_script(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _split_markdown_sections(markdown_content: str, outline_sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Split full report markdown into section cards aligned with outline headings when present."""
    text = (markdown_content or "").strip()
    if not text:
        return [
            {
                "index": idx + 1,
                "title": _safe_str(sec.get("title") or f"Section {idx + 1}", 300),
                "description": _safe_str(sec.get("description") or "", 600),
                "content": "",
            }
            for idx, sec in enumerate(outline_sections)
        ]

    # Split on level-2 headings (## Title) while keeping fenced code blocks intact.
    sections: List[Dict[str, Any]] = []
    lines = text.splitlines()
    in_fence = False
    current_title: Optional[str] = None
    current_lines: List[str] = []
    preamble_lines: List[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        if not in_fence and re.match(r"^##\s+\S", line):
            if current_title is not None:
                sections.append({
                    "index": len(sections) + 1,
                    "title": current_title,
                    "description": "",
                    "content": "\n".join(current_lines).strip(),
                })
            current_title = re.sub(r"^##\s+", "", line).strip()
            current_lines = []
        else:
            if current_title is None:
                preamble_lines.append(line)
            else:
                current_lines.append(line)

    if current_title is not None:
        sections.append({
            "index": len(sections) + 1,
            "title": current_title,
            "description": "",
            "content": "\n".join(current_lines).strip(),
        })

    if not sections:
        return [{
            "index": 1,
            "title": _safe_str(outline_sections[0].get("title"), 300) if outline_sections else "Report",
            "description": _safe_str(outline_sections[0].get("description"), 600) if outline_sections else "",
            "content": text,
        }]

    for idx, sec in enumerate(sections):
        if idx < len(outline_sections) and isinstance(outline_sections[idx], dict):
            sec["description"] = _safe_str(outline_sections[idx].get("description") or "", 600)

    return sections


def _sanitize_forecast(forecast: Any, evidence_only: bool) -> Dict[str, Any]:
    if evidence_only or not isinstance(forecast, dict) or not forecast:
        return {
            "available": False,
            "status": "unavailable" if evidence_only else "none",
            "limitations": (
                "Evidence-only report: numerical outcome forecasts were intentionally disabled."
                if evidence_only
                else "No forecast distribution recorded for this report."
            ),
            "outcomes": [],
        }

    status = _safe_str(forecast.get("status") or "ready", 64)
    outcomes = []
    for row in (forecast.get("probabilities") or forecast.get("outcomes") or [])[:20]:
        if not isinstance(row, dict):
            continue
        prob = row.get("probability")
        pct = row.get("percent")
        if pct is None and isinstance(prob, (int, float)):
            pct = f"{round(prob * 100)}%"
        outcomes.append({
            "outcome": _safe_str(row.get("outcome") or row.get("label") or "", 300),
            "probability": float(prob) if isinstance(prob, (int, float)) else None,
            "percent": _safe_str(pct or "", 32),
            "probability_std": float(row["probability_std"]) if isinstance(row.get("probability_std"), (int, float)) else None,
            "rationale": _safe_str(row.get("rationale") or "", 600),
        })

    ensemble = forecast.get("ensemble") if isinstance(forecast.get("ensemble"), dict) else None
    numeric = forecast.get("numeric") if isinstance(forecast.get("numeric"), dict) else None
    return {
        "available": status != "unavailable" and (bool(outcomes) or numeric is not None),
        "status": status,
        "forecast_mode": _safe_str(forecast.get("forecast_mode") or "", 64),
        "confidence": _safe_str(forecast.get("confidence") or "", 64),
        "limitations": _safe_str(forecast.get("limitations") or "", 1000),
        "outcomes": outcomes,
        "ensemble": {
            "runs": ensemble.get("runs"),
            "completed_runs": ensemble.get("completed_runs"),
            "mean_net": ensemble.get("mean_net"),
            "std_net": ensemble.get("std_net"),
        } if ensemble else None,
        "numeric": {
            "point_estimate": numeric.get("point_estimate"),
            "interval": numeric.get("interval"),
            "anchor": numeric.get("anchor"),
            "unit": _safe_str(numeric.get("unit") or "", 32),
        } if numeric else None,
    }


def _extract_evidence(report: Report) -> List[Dict[str, Any]]:
    grounding = report.source_grounding if isinstance(report.source_grounding, dict) else {}
    revision = report.revision if isinstance(report.revision, dict) else {}
    raw_items: List[Dict[str, Any]] = []
    for key in (
        "original_sources",
        "authority_sources",
        "source_excerpts",
        "excerpts",
        "sources",
        "documents",
    ):
        val = grounding.get(key)
        if isinstance(val, list):
            raw_items.extend(item for item in val if isinstance(item, dict))
    for item in (revision.get("summary_sources") or []):
        if not isinstance(item, dict):
            continue
        nested_sources = item.get("sources")
        if isinstance(nested_sources, list):
            raw_items.extend(src for src in nested_sources if isinstance(src, dict))
        elif "sources" not in item:
            raw_items.append(item)

    evidence: List[Dict[str, Any]] = []
    seen = set()
    for item in raw_items:
        excerpt = _safe_str(
            item.get("excerpt") or item.get("window") or item.get("text") or item.get("quote") or "",
            4000,
        ).strip()
        if not excerpt:
            continue
        source_hash = _safe_str(
            item.get("source_hash") or hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
            128,
        )
        filename = (
            _safe_basename(item.get("filename") or item.get("source_filename") or item.get("document_name"))
            or (_safe_str(item.get("citation"), 200).strip() or None)
        )
        locator = item.get("locator") if isinstance(item.get("locator"), dict) else {}
        page = locator.get("page", item.get("page"))
        chunk_index = locator.get("chunk_index", item.get("chunk_index"))
        dedupe_key = (source_hash, filename, page, chunk_index)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        evidence.append({
            "evidence_id": _safe_str(item.get("evidence_id") or f"src:{len(evidence) + 1}", 120),
            "filename": filename or "Source document",
            "origin": _safe_str(item.get("origin") or "source_document", 64),
            "page": page if isinstance(page, int) else None,
            "chunk_index": chunk_index if isinstance(chunk_index, int) else None,
            "source_hash": source_hash,
            "excerpt": excerpt,
        })
        if len(evidence) >= MAX_EVIDENCE:
            break
    return evidence


def _extract_activity(report: Report) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    grounding = report.source_grounding if isinstance(report.source_grounding, dict) else {}
    sim_act = grounding.get("simulation_activity") if isinstance(grounding.get("simulation_activity"), dict) else {}
    summary_raw = sim_act.get("summary") if isinstance(sim_act.get("summary"), dict) else {}
    summary = {
        "model_actions": int(summary_raw.get("model_actions") or 0),
        "initial_posts": int(summary_raw.get("initial_posts") or 0),
        "scheduled_events": int(summary_raw.get("scheduled_events") or 0),
        "unique_posts": int(summary_raw.get("unique_posts") or 0),
        "total_actions": int(summary_raw.get("total_actions") or 0),
    }

    actions: List[Dict[str, Any]] = []
    for row in (sim_act.get("actions") or [])[:MAX_ACTIONS]:
        if not isinstance(row, dict):
            continue
        action_args = row.get("action_args") if isinstance(row.get("action_args"), dict) else {}
        content = _safe_str(
            action_args.get("quote_content")
            or action_args.get("content")
            or action_args.get("text")
            or action_args.get("comment")
            or row.get("content")
            or row.get("text")
            or row.get("summary")
            or "",
            1200,
        ).strip()
        actions.append({
            "reference": _safe_str(row.get("reference") or "", 120),
            "agent_name": _safe_str(row.get("agent_name") or row.get("username") or "Participant", 120),
            "platform": _safe_str(row.get("platform") or "", 40),
            "round": row.get("round", row.get("round_num")),
            "action_type": _safe_str(row.get("action_type") or "", 64),
            "origin": _safe_str(row.get("origin") or "unknown", 40),
            "content": content,
        })
    return summary, actions


def _load_safe_graph(storage: Any, graph_id: Optional[str]) -> Dict[str, Any]:
    empty = {"available": False, "graph_id": _safe_str(graph_id or "", 120), "nodes": [], "edges": [], "truncated": False}
    if not storage or not graph_id:
        return empty
    try:
        raw = storage.get_graph_data(graph_id)
    except Exception as exc:
        logger.info("Web brief export continuing without graph snapshot for %s: %s", graph_id, exc)
        return empty
    if not isinstance(raw, dict):
        return empty

    raw_nodes = raw.get("nodes") if isinstance(raw.get("nodes"), list) else []
    raw_edges = raw.get("edges") if isinstance(raw.get("edges"), list) else []
    truncated = len(raw_nodes) > MAX_GRAPH_NODES or len(raw_edges) > MAX_GRAPH_EDGES

    nodes = []
    kept_uuids = set()
    for node in raw_nodes[:MAX_GRAPH_NODES]:
        if not isinstance(node, dict) or not node.get("uuid"):
            continue
        uid = _safe_str(node["uuid"], 120)
        kept_uuids.add(uid)
        labels = [
            _safe_str(lbl, 64)
            for lbl in (node.get("labels") or [])
            if isinstance(lbl, str) and lbl.strip()
        ][:6]
        attrs = {}
        if isinstance(node.get("attributes"), dict):
            for k, v in list(node["attributes"].items())[:8]:
                if isinstance(k, str) and isinstance(v, (str, int, float, bool)):
                    attrs[_safe_str(k, 64)] = _safe_str(v, 300) if isinstance(v, str) else v
        nodes.append({
            "uuid": uid,
            "name": _safe_str(node.get("name") or uid, 180),
            "labels": labels or ["Entity"],
            "summary": _safe_str(node.get("summary") or "", 600),
            "attributes": attrs,
        })

    edges = []
    for edge in raw_edges:
        if len(edges) >= MAX_GRAPH_EDGES:
            break
        if not isinstance(edge, dict):
            continue
        src = _safe_str(edge.get("source_node_uuid") or "", 120)
        tgt = _safe_str(edge.get("target_node_uuid") or "", 120)
        if src not in kept_uuids or tgt not in kept_uuids:
            continue
        prov = edge.get("provenance") if isinstance(edge.get("provenance"), dict) else {}
        edges.append({
            "uuid": _safe_str(edge.get("uuid") or f"e:{len(edges) + 1}", 120),
            "name": _safe_str(edge.get("name") or edge.get("fact_type") or "RELATED_TO", 100),
            "fact": _safe_str(edge.get("fact") or "", 800),
            "source": src,
            "target": tgt,
            "source_name": _safe_str(edge.get("source_node_name") or "", 180),
            "target_name": _safe_str(edge.get("target_node_name") or "", 180),
            "filename": _safe_basename(prov.get("filename")),
            "page": prov.get("page") if isinstance(prov.get("page"), int) else None,
        })

    return {
        "available": bool(nodes),
        "graph_id": _safe_str(graph_id, 120),
        "nodes": nodes,
        "edges": edges,
        "total_nodes": len(raw_nodes),
        "total_edges": len(raw_edges),
        "truncated": truncated,
    }


def _load_safe_participants(simulation_id: Optional[str]) -> List[Dict[str, Any]]:
    if not simulation_id or not _SAFE_ID_RE.fullmatch(simulation_id):
        return []
    if not visible("simulation", simulation_id):
        return []
    base_dir = Path(Config.OASIS_SIMULATION_DATA_DIR).resolve()
    sim_dir = (base_dir / simulation_id).resolve()
    if sim_dir.parent != base_dir or not sim_dir.is_dir():
        return []

    raw_profiles: List[Dict[str, Any]] = []
    reddit_path = sim_dir / "reddit_profiles.json"
    twitter_path = sim_dir / "twitter_profiles.csv"
    try:
        if reddit_path.is_file():
            loaded = json.loads(reddit_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                raw_profiles = [item for item in loaded if isinstance(item, dict)]
        elif twitter_path.is_file():
            with twitter_path.open("r", encoding="utf-8", newline="") as fh:
                raw_profiles = list(csv.DictReader(fh))
    except (OSError, ValueError, csv.Error):
        return []

    participants = []
    for item in raw_profiles[:MAX_PARTICIPANTS]:
        username = _safe_str(item.get("username") or item.get("user_name") or item.get("name") or "", 120).strip()
        if not username:
            continue
        participants.append({
            "username": username,
            "handle": _safe_str(item.get("name") or item.get("handle") or "", 100),
            "profession": _safe_str(item.get("profession") or item.get("role") or "Simulated participant", 140),
            "bio": _safe_str(item.get("bio") or item.get("description") or item.get("persona") or "", 800),
        })
    return participants


def build_web_brief_payload(
    report: Report,
    *,
    storage: Any = None,
    current_review: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Assemble the strictly allowlisted JSON payload embedded in an exported Web Brief."""
    outline = report.outline.to_dict() if report.outline else {}
    outline_sections = outline.get("sections") if isinstance(outline.get("sections"), list) else []
    title = _safe_str(outline.get("title") or f"CrowdLens Report {report.report_id}", 300)
    summary = _safe_str(outline.get("summary") or "", 2000)

    review = current_review if isinstance(current_review, dict) else {}
    review_issues = []
    for src_list in (report.validation_issues or [], review.get("issues") or []):
        for issue in src_list:
            if not isinstance(issue, dict):
                continue
            review_issues.append({
                "code": _safe_str(issue.get("code") or "notice", 80),
                "severity": _safe_str(issue.get("severity") or ("warning" if issue.get("requires_review") else "info"), 32),
                "message": _safe_str(issue.get("message") or "", 600),
            })
            if len(review_issues) >= 40:
                break

    claim_checks = []
    for chk in (report.claim_checks or [])[:60]:
        if not isinstance(chk, dict):
            continue
        claim_checks.append({
            "claim": _safe_str(chk.get("claim") or chk.get("text") or "", 500),
            "status": _safe_str(chk.get("status") or chk.get("verdict") or "unverified", 64),
            "note": _safe_str(chk.get("note") or chk.get("reason") or "", 400),
        })

    activity_summary, actions = _extract_activity(report)
    evidence = _extract_evidence(report)
    graph = _load_safe_graph(storage, report.graph_id)
    participants = _load_safe_participants(report.simulation_id)

    quality = report.quality_score if isinstance(report.quality_score, dict) else {}
    quality_safe = {
        "score": quality.get("score"),
        "grade": _safe_str(quality.get("grade") or quality.get("status") or "", 40),
    } if quality else None

    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "report": {
            "report_id": _safe_str(report.report_id, 120),
            "simulation_id": _safe_str(report.simulation_id, 120),
            "graph_id": _safe_str(report.graph_id, 120),
            "title": title,
            "summary": summary,
            "requirement": _safe_str(report.simulation_requirement or "", 1500),
            "report_mode": _safe_str(report.report_mode or "prediction", 64),
            "report_depth": _safe_str(report.report_depth or "standard", 64),
            "status": _safe_str(report.status.value if hasattr(report.status, "value") else report.status, 64),
            "evidence_only": bool(report.evidence_only),
            "created_at": _safe_str(report.created_at or "", 64),
            "completed_at": _safe_str(report.completed_at or "", 64),
            "sections": _split_markdown_sections(report.markdown_content, outline_sections),
            "quality": quality_safe,
        },
        "forecast": _sanitize_forecast(report.forecast, bool(report.evidence_only)),
        "review": {
            "requires_review": bool(review.get("requires_review") or report.status.value == "needs_review" or review_issues),
            "issues": review_issues,
            "claim_checks": claim_checks,
            "limitations": [_safe_str(item, 400) for item in (review.get("limitations") or [])[:10]],
        },
        "activity": {
            "summary": activity_summary,
            "actions": actions,
        },
        "evidence": evidence,
        "graph": graph,
        "participants": participants,
    }


def render_web_brief_html(payload: Dict[str, Any]) -> str:
    """Render a self-contained, zero-CDN interactive HTML5 Web Brief."""
    title = html.escape(payload.get("report", {}).get("title") or "CrowdLens Interactive Web Brief", quote=True)
    embedded_json = _json_for_html_script(payload)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:;">
<title>{title} — CrowdLens Interactive Web Brief</title>
<style>
  :root {{
    --bg: #f8f7f4;
    --surface: #ffffff;
    --surface-muted: #f3f1ec;
    --ink: #17191c;
    --ink-muted: #555b66;
    --border: #e2dfd8;
    --accent: #c73500;
    --accent-soft: #fff2ec;
    --ok: #047857;
    --ok-soft: #ecfdf5;
    --warn: #9a3412;
    --warn-soft: #fffbeb;
    --mono: ui-monospace, 'SFMono-Regular', Menlo, Monaco, Consolas, monospace;
    --serif: Georgia, 'Times New Roman', serif;
    --sans: system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  html, body {{ margin: 0; padding: 0; background: var(--bg); color: var(--ink); font-family: var(--sans); line-height: 1.6; }}
  .topbar {{
    position: sticky; top: 0; z-index: 20;
    background: var(--surface); border-bottom: 1px solid var(--border);
    padding: 12px 24px; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  }}
  .brand-group {{ display: flex; align-items: center; gap: 12px; min-width: 0; }}
  .brand {{ font-family: var(--mono); font-weight: 800; letter-spacing: 0.06em; font-size: 16px; color: var(--ink); }}
  .badge {{
    display: inline-flex; align-items: center; padding: 3px 9px; border-radius: 999px;
    font-size: 11px; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase;
    background: #17191c; color: #fff;
  }}
  .badge.warn {{ background: var(--warn-soft); color: var(--warn); border: 1px solid #f59e0b; }}
  .badge.ok {{ background: var(--ok-soft); color: var(--ok); border: 1px solid #10b981; }}
  .badge.muted {{ background: var(--surface-muted); color: var(--ink-muted); border: 1px solid var(--border); }}
  .topbar-actions {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
  .search-input {{
    padding: 8px 12px; border: 1px solid var(--border); border-radius: 6px;
    font-size: 13px; min-width: 210px; background: var(--surface); color: var(--ink);
  }}
  .btn {{
    padding: 8px 13px; border: 1px solid var(--border); border-radius: 6px;
    background: var(--surface); color: var(--ink); font-size: 13px; font-weight: 600;
    cursor: pointer; min-height: 38px;
  }}
  .btn:hover {{ background: var(--surface-muted); }}
  .btn.primary {{ background: var(--ink); color: #fff; border-color: var(--ink); }}
  .btn.primary:hover {{ background: #2c3138; }}
  .btn:focus-visible, .tab-btn:focus-visible, .chip:focus-visible, .search-input:focus-visible {{
    outline: 2px solid var(--accent); outline-offset: 2px;
  }}
  .container {{ max-width: 1240px; margin: 0 auto; padding: 24px 20px 64px; }}
  .hero {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 28px; margin-bottom: 18px;
  }}
  .hero-meta {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 14px; }}
  .hero h1 {{ font-family: var(--serif); font-size: clamp(26px, 3.6vw, 38px); line-height: 1.18; margin: 0 0 12px; }}
  .hero-summary {{ font-family: var(--serif); font-size: 17px; color: var(--ink-muted); font-style: italic; margin: 0 0 16px; }}
  .disclaimer {{
    padding: 11px 14px; border-left: 3px solid var(--accent); background: var(--accent-soft);
    color: #5c1a04; font-size: 13px; border-radius: 0 6px 6px 0;
  }}
  .tabs {{
    display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px;
    border-bottom: 1px solid var(--border); padding-bottom: 12px;
  }}
  .tab-btn {{
    padding: 9px 15px; border-radius: 999px; border: 1px solid var(--border);
    background: var(--surface); color: var(--ink-muted); font-size: 13px; font-weight: 600; cursor: pointer;
    min-height: 40px;
  }}
  .tab-btn.active {{ background: var(--ink); color: #fff; border-color: var(--ink); }}
  .panel {{ display: none; }}
  .panel.active {{ display: block; }}
  .grid-2 {{ display: grid; grid-template-columns: minmax(0, 1.65fr) minmax(280px, 0.95fr); gap: 18px; align-items: start; }}
  .card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 20px; margin-bottom: 16px; min-width: 0;
  }}
  .card h2, .card h3 {{ margin: 0 0 12px; font-size: 16px; }}
  .section-card {{ border: 1px solid var(--border); border-radius: 10px; background: var(--surface); margin-bottom: 14px; overflow: hidden; }}
  .section-toggle {{
    width: 100%; display: flex; align-items: baseline; justify-content: space-between; gap: 12px;
    padding: 16px 20px; background: var(--surface); border: none; cursor: pointer; text-align: left;
  }}
  .section-toggle:hover {{ background: #faf9f6; }}
  .section-num {{ font-family: var(--mono); font-size: 13px; color: var(--ink-muted); margin-right: 10px; }}
  .section-title {{ font-family: var(--serif); font-size: 21px; font-weight: 700; color: var(--ink); flex: 1; }}
  .section-body {{ padding: 0 20px 20px; border-top: 1px solid #f0ede6; font-size: 15px; }}
  .section-body.collapsed {{ display: none; }}
  .md-p {{ margin: 12px 0; }}
  .md-h3 {{ font-family: var(--serif); font-size: 18px; margin: 18px 0 8px; }}
  .md-h4 {{ font-size: 15px; font-weight: 700; margin: 14px 0 6px; }}
  .md-ul, .md-ol {{ margin: 10px 0; padding-left: 22px; }}
  .md-quote {{ margin: 12px 0; padding: 10px 14px; border-left: 3px solid var(--border); background: var(--surface-muted); color: var(--ink-muted); }}
  .md-code {{ background: #1c2128; color: #e6edf3; padding: 12px; border-radius: 6px; overflow-x: auto; font-family: var(--mono); font-size: 12px; }}
  .inline-code {{ background: var(--surface-muted); padding: 1px 5px; border-radius: 4px; font-family: var(--mono); font-size: 0.9em; }}
  .forecast-row {{ margin-bottom: 12px; }}
  .forecast-row-top {{ display: flex; justify-content: space-between; gap: 8px; font-size: 13px; font-weight: 600; margin-bottom: 4px; }}
  .bar-track {{ height: 8px; background: var(--surface-muted); border-radius: 999px; overflow: hidden; }}
  .bar-fill {{ height: 100%; background: var(--accent); border-radius: 999px; }}
  .stat-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 10px; }}
  .stat-box {{ background: var(--surface-muted); border-radius: 8px; padding: 10px 12px; }}
  .stat-val {{ font-family: var(--mono); font-size: 20px; font-weight: 700; }}
  .stat-label {{ font-size: 11px; color: var(--ink-muted); text-transform: uppercase; letter-spacing: 0.04em; }}
  .graph-shell {{ display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 16px; }}
  .graph-canvas-wrap {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    overflow: hidden; display: flex; flex-direction: column; min-width: 0;
  }}
  .graph-toolbar {{
    padding: 10px 14px; border-bottom: 1px solid var(--border);
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
  }}
  .chip-row {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .chip {{
    padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border);
    background: var(--surface); color: var(--ink-muted); font-size: 12px; cursor: pointer;
  }}
  .chip.active {{ background: var(--ink); color: #fff; border-color: var(--ink); }}
  svg.graph-svg {{ width: 100%; height: 520px; display: block; background: #fbfaf7; cursor: grab; }}
  .node-label {{ font-size: 11px; fill: #17191c; pointer-events: none; font-family: var(--sans); font-weight: 600; }}
  .inspector {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; min-width: 0; max-height: 580px; overflow-y: auto; }}
  .evidence-card, .action-card, .persona-card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 12px;
  }}
  .mono {{ font-family: var(--mono); }}
  .muted {{ color: var(--ink-muted); font-size: 13px; }}
  .excerpt-text {{ white-space: pre-wrap; font-size: 14px; background: var(--surface-muted); padding: 12px; border-radius: 6px; margin: 10px 0 0; overflow-wrap: anywhere; }}
  .cards-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; margin-bottom: 18px; }}
  .issue-row {{ padding: 10px 12px; border-radius: 6px; background: var(--warn-soft); border: 1px solid #fcd34d; margin-bottom: 8px; font-size: 13px; }}
  .empty-state {{ padding: 28px; text-align: center; color: var(--ink-muted); background: var(--surface); border: 1px dashed var(--border); border-radius: 10px; }}
  @media (max-width: 900px) {{
    .grid-2, .graph-shell {{ grid-template-columns: 1fr; }}
    .topbar {{ padding: 10px 14px; }}
    .search-input {{ min-width: 0; flex: 1 1 160px; }}
    .hero {{ padding: 18px; }}
    svg.graph-svg {{ height: 380px; }}
  }}
  @media print {{
    .topbar, .tabs, .graph-toolbar {{ display: none !important; }}
    .panel {{ display: block !important; }}
    .section-body.collapsed {{ display: block !important; }}
    body {{ background: #fff; }}
  }}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand-group">
    <span class="brand">CROWDLENS</span>
    <span id="hdr-mode" class="badge">Interactive Web Brief</span>
    <span id="hdr-status" class="badge muted"></span>
  </div>
  <div class="topbar-actions">
    <input id="global-search" class="search-input" type="search" placeholder="Filter sections, graph, evidence…" aria-label="Filter web brief">
    <button id="btn-download-json" class="btn" type="button">Download JSON</button>
    <button id="btn-print" class="btn primary" type="button">Print / PDF</button>
  </div>
</header>

<main class="container">
  <section class="hero">
    <div id="hero-meta" class="hero-meta"></div>
    <h1 id="hero-title"></h1>
    <p id="hero-summary" class="hero-summary"></p>
    <div class="disclaimer">
      <strong>Rehearsal, not a verified forecast.</strong> This standalone interactive brief was exported from CrowdLens. Simulated participants are AI models, and mechanical checks do not certify factual correctness. Inspect the attached sources and review notices below.
    </div>
  </section>

  <nav class="tabs" role="tablist" aria-label="Web brief sections">
    <button class="tab-btn active" role="tab" aria-selected="true" data-tab="brief">Brief &amp; Forecast</button>
    <button class="tab-btn" role="tab" aria-selected="false" data-tab="graph">Knowledge Graph (<span id="count-graph">0</span>)</button>
    <button class="tab-btn" role="tab" aria-selected="false" data-tab="evidence">Evidence &amp; Sources (<span id="count-evidence">0</span>)</button>
    <button class="tab-btn" role="tab" aria-selected="false" data-tab="crowd">Simulated Crowd (<span id="count-crowd">0</span>)</button>
  </nav>

  <section id="panel-brief" class="panel active" role="tabpanel">
    <div class="grid-2">
      <div id="sections-col"></div>
      <aside id="sidebar-col"></aside>
    </div>
  </section>

  <section id="panel-graph" class="panel" role="tabpanel">
    <div class="graph-shell">
      <div class="graph-canvas-wrap">
        <div class="graph-toolbar">
          <div id="graph-type-chips" class="chip-row"></div>
          <div class="chip-row">
            <button id="zoom-in" class="btn" type="button" aria-label="Zoom in">+</button>
            <button id="zoom-out" class="btn" type="button" aria-label="Zoom out">-</button>
            <button id="zoom-reset" class="btn" type="button">Reset</button>
          </div>
        </div>
        <svg id="graph-svg" class="graph-svg" viewBox="0 0 800 520" role="img" aria-label="Interactive source knowledge graph"></svg>
      </div>
      <aside id="graph-inspector" class="inspector">
        <h3>Graph Inspector</h3>
        <p class="muted">Click any node in the graph to inspect its summary, labels, and source-linked relationships.</p>
      </aside>
    </div>
  </section>

  <section id="panel-evidence" class="panel" role="tabpanel">
    <div id="evidence-list"></div>
  </section>

  <section id="panel-crowd" class="panel" role="tabpanel">
    <div id="crowd-summary" class="card"></div>
    <h3 style="margin:14px 0 10px;">Simulated Participants</h3>
    <div id="participants-grid" class="cards-grid"></div>
    <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin:14px 0 10px;">
      <h3 style="margin:0;">Recorded Activity</h3>
      <div id="origin-filters" class="chip-row"></div>
    </div>
    <div id="actions-list"></div>
  </section>
</main>

<script id="crowdlens-brief-data" type="application/json">{embedded_json}</script>
<script>
(() => {{
  const data = JSON.parse(document.getElementById('crowdlens-brief-data').textContent);
  const report = data.report || {{}};
  const forecast = data.forecast || {{}};
  const review = data.review || {{}};
  const activity = data.activity || {{ summary: {{}}, actions: [] }};
  const evidence = Array.isArray(data.evidence) ? data.evidence : [];
  const graph = data.graph || {{ nodes: [], edges: [] }};
  const participants = Array.isArray(data.participants) ? data.participants : [];

  let searchTerm = '';
  let activeTypeFilter = 'ALL';
  let activeOriginFilter = 'ALL';
  let selectedNodeId = null;
  let zoomScale = 1;

  const el = (tag, attrs = {{}}, text = null) => {{
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {{
      if (k === 'class') node.className = v;
      else if (k === 'dataset') Object.assign(node.dataset, v);
      else node.setAttribute(k, v);
    }}
    if (text !== null) node.textContent = text;
    return node;
  }};

  function renderInline(container, text) {{
    const pattern = /(`[^`]+`|\\*\\*[^*]+\\*\\*)/g;
    let last = 0;
    let match;
    while ((match = pattern.exec(text)) !== null) {{
      if (match.index > last) container.appendChild(document.createTextNode(text.slice(last, match.index)));
      const token = match[0];
      if (token.startsWith('`')) container.appendChild(el('code', {{ class: 'inline-code' }}, token.slice(1, -1)));
      else if (token.startsWith('**')) container.appendChild(el('strong', {{}}, token.slice(2, -2)));
      last = pattern.lastIndex;
    }}
    if (last < text.length) container.appendChild(document.createTextNode(text.slice(last)));
  }}

  function renderSafeMarkdown(md) {{
    const frag = document.createDocumentFragment();
    const lines = String(md || '').split(/\\r?\\n/);
    let i = 0;
    while (i < lines.length) {{
      const line = lines[i];
      if (line.trim().startsWith('```')) {{
        const codeLines = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith('```')) {{ codeLines.push(lines[i]); i++; }}
        const pre = el('pre', {{ class: 'md-code' }});
        pre.appendChild(el('code', {{}}, codeLines.join('\\n')));
        frag.appendChild(pre);
        i++;
        continue;
      }}
      if (/^###\\s+/.test(line)) {{
        const h = el('h3', {{ class: 'md-h3' }});
        renderInline(h, line.replace(/^###\\s+/, ''));
        frag.appendChild(h);
        i++;
        continue;
      }}
      if (/^####\\s+/.test(line)) {{
        const h = el('h4', {{ class: 'md-h4' }});
        renderInline(h, line.replace(/^####\\s+/, ''));
        frag.appendChild(h);
        i++;
        continue;
      }}
      if (/^>\\s?/.test(line)) {{
        const bq = el('blockquote', {{ class: 'md-quote' }});
        const qLines = [];
        while (i < lines.length && /^>\\s?/.test(lines[i])) {{ qLines.push(lines[i].replace(/^>\\s?/, '')); i++; }}
        renderInline(bq, qLines.join(' '));
        frag.appendChild(bq);
        continue;
      }}
      if (/^[-*]\\s+/.test(line)) {{
        const ul = el('ul', {{ class: 'md-ul' }});
        while (i < lines.length && /^[-*]\\s+/.test(lines[i])) {{
          const li = el('li');
          renderInline(li, lines[i].replace(/^[-*]\\s+/, ''));
          ul.appendChild(li);
          i++;
        }}
        frag.appendChild(ul);
        continue;
      }}
      if (/^\\d+\\.\\s+/.test(line)) {{
        const ol = el('ol', {{ class: 'md-ol' }});
        while (i < lines.length && /^\\d+\\.\\s+/.test(lines[i])) {{
          const li = el('li');
          renderInline(li, lines[i].replace(/^\\d+\\.\\s+/, ''));
          ol.appendChild(li);
          i++;
        }}
        frag.appendChild(ol);
        continue;
      }}
      if (!line.trim()) {{ i++; continue; }}
      const pLines = [];
      while (i < lines.length && lines[i].trim() && !/^(```|###|####|>|[-*]\\s|\\d+\\.\\s)/.test(lines[i])) {{
        pLines.push(lines[i]);
        i++;
      }}
      const p = el('p', {{ class: 'md-p' }});
      renderInline(p, pLines.join(' '));
      frag.appendChild(p);
    }}
    return frag;
  }}

  function renderHeader() {{
    const modeLabel = report.evidence_only ? 'Source Analysis (Evidence-Only)' : 'Scenario Analysis Brief';
    document.getElementById('hdr-mode').textContent = modeLabel;
    const statusBadge = document.getElementById('hdr-status');
    statusBadge.textContent = review.requires_review ? 'Needs Review' : (report.status || 'Exported');
    statusBadge.className = 'badge ' + (review.requires_review ? 'warn' : 'ok');

    const meta = document.getElementById('hero-meta');
    meta.appendChild(el('span', {{ class: 'badge' }}, modeLabel));
    if (report.report_id) meta.appendChild(el('span', {{ class: 'badge muted mono' }}, 'ID: ' + report.report_id));
    if (report.report_mode) meta.appendChild(el('span', {{ class: 'badge muted' }}, report.report_mode));
    if (data.exported_at) meta.appendChild(el('span', {{ class: 'muted mono' }}, 'Exported ' + data.exported_at.slice(0, 19).replace('T', ' ') + 'Z'));

    document.getElementById('hero-title').textContent = report.title || 'CrowdLens Brief';
    document.getElementById('hero-summary').textContent = report.summary || '';
    document.getElementById('count-graph').textContent = String((graph.nodes || []).length);
    document.getElementById('count-evidence').textContent = String(evidence.length);
    document.getElementById('count-crowd').textContent = String(participants.length || (activity.actions || []).length);
  }}

  function renderBrief() {{
    const col = document.getElementById('sections-col');
    col.textContent = '';
    const q = searchTerm.toLowerCase();
    const sections = (report.sections || []).filter(sec => !q || (sec.title + ' ' + sec.content).toLowerCase().includes(q));
    if (!sections.length) {{
      col.appendChild(el('div', {{ class: 'empty-state' }}, q ? 'No report sections match your filter.' : 'No sections available.'));
    }} else {{
      sections.forEach(sec => {{
        const card = el('article', {{ class: 'section-card' }});
        const btn = el('button', {{ class: 'section-toggle', type: 'button', 'aria-expanded': 'true' }});
        const left = el('span', {{ style: 'display:flex;align-items:baseline;flex:1;min-width:0;' }});
        left.appendChild(el('span', {{ class: 'section-num' }}, String(sec.index || 1).padStart(2, '0')));
        left.appendChild(el('span', {{ class: 'section-title' }}, sec.title || 'Section'));
        const chevron = el('span', {{ class: 'mono muted' }}, '−');
        btn.appendChild(left);
        btn.appendChild(chevron);
        const body = el('div', {{ class: 'section-body' }});
        body.appendChild(renderSafeMarkdown(sec.content || ''));
        btn.addEventListener('click', () => {{
          const collapsed = body.classList.toggle('collapsed');
          btn.setAttribute('aria-expanded', String(!collapsed));
          chevron.textContent = collapsed ? '+' : '−';
        }});
        card.appendChild(btn);
        card.appendChild(body);
        col.appendChild(card);
      }});
    }}

    const side = document.getElementById('sidebar-col');
    side.textContent = '';

    // Forecast card
    const fCard = el('div', {{ class: 'card' }});
    fCard.appendChild(el('h2', {{}}, 'Forecast Summary'));
    if (!forecast.available) {{
      fCard.appendChild(el('p', {{ class: 'muted' }}, forecast.limitations || 'No numerical forecast attached.'));
    }} else {{
      if (forecast.confidence) fCard.appendChild(el('p', {{ class: 'muted mono' }}, 'Confidence: ' + forecast.confidence));
      if (forecast.numeric && forecast.numeric.point_estimate !== undefined && forecast.numeric.point_estimate !== null) {{
        const box = el('div', {{ class: 'stat-box', style: 'margin-bottom:12px;' }});
        box.appendChild(el('div', {{ class: 'stat-val' }}, String(forecast.numeric.point_estimate) + (forecast.numeric.unit ? ' ' + forecast.numeric.unit : '')));
        box.appendChild(el('div', {{ class: 'stat-label' }}, 'Point estimate'));
        fCard.appendChild(box);
      }}
      (forecast.outcomes || []).forEach(row => {{
        const wrap = el('div', {{ class: 'forecast-row' }});
        const top = el('div', {{ class: 'forecast-row-top' }});
        top.appendChild(el('span', {{}}, row.outcome));
        const pctVal = row.percent || (typeof row.probability === 'number' ? Math.round(row.probability * 100) + '%' : '');
        top.appendChild(el('span', {{ class: 'mono' }}, pctVal));
        const track = el('div', {{ class: 'bar-track' }});
        const width = typeof row.probability === 'number' ? Math.max(0, Math.min(100, row.probability * 100)) : parseFloat(pctVal) || 0;
        const fill = el('div', {{ class: 'bar-fill', style: 'width:' + width + '%' }});
        track.appendChild(fill);
        wrap.appendChild(top);
        wrap.appendChild(track);
        fCard.appendChild(wrap);
      }});
      if (forecast.limitations) fCard.appendChild(el('p', {{ class: 'muted' }}, forecast.limitations));
    }}
    side.appendChild(fCard);

    // Activity accounting card
    const aCard = el('div', {{ class: 'card' }});
    aCard.appendChild(el('h2', {{}}, 'Activity Accounting'));
    const stats = el('div', {{ class: 'stat-grid' }});
    const s = activity.summary || {{}};
    [
      ['Model actions', s.model_actions || 0],
      ['Initial inputs', s.initial_posts || 0],
      ['Scheduled events', s.scheduled_events || 0],
      ['Evidence excerpts', evidence.length],
    ].forEach(([label, val]) => {{
      const box = el('div', {{ class: 'stat-box' }});
      box.appendChild(el('div', {{ class: 'stat-val' }}, String(val)));
      box.appendChild(el('div', {{ class: 'stat-label' }}, label));
      stats.appendChild(box);
    }});
    aCard.appendChild(stats);
    side.appendChild(aCard);

    // Review notices & claim checks
    if ((review.issues || []).length || (review.claim_checks || []).length) {{
      const rCard = el('div', {{ class: 'card' }});
      rCard.appendChild(el('h2', {{}}, 'Review Notices & Checks'));
      (review.issues || []).forEach(issue => {{
        const row = el('div', {{ class: 'issue-row' }});
        row.appendChild(el('strong', {{ class: 'mono' }}, '[' + issue.code + '] '));
        row.appendChild(document.createTextNode(issue.message));
        rCard.appendChild(row);
      }});
      (review.claim_checks || []).forEach(chk => {{
        const row = el('div', {{ style: 'padding:8px 0;border-bottom:1px solid var(--border);font-size:13px;' }});
        row.appendChild(el('span', {{ class: 'badge muted', style: 'margin-right:6px;' }}, chk.status));
        row.appendChild(document.createTextNode(chk.claim));
        rCard.appendChild(row);
      }});
      side.appendChild(rCard);
    }}
  }}

  const palette = ['#c73500', '#1d4ed8', '#047857', '#7c3aed', '#b45309', '#0f766e', '#be185d'];
  const labelColorMap = new Map();
  function colorForLabel(label) {{
    if (!labelColorMap.has(label)) labelColorMap.set(label, palette[labelColorMap.size % palette.length]);
    return labelColorMap.get(label);
  }}

  function computeLayout(nodes, edges) {{
    const W = 800, H = 520, cx = W / 2, cy = H / 2;
    const n = nodes.length;
    const pos = new Map();
    nodes.forEach((node, idx) => {{
      const angle = (2 * Math.PI * idx) / Math.max(1, n);
      const r = Math.min(W, H) * (0.28 + 0.12 * ((idx % 3) / 2));
      pos.set(node.uuid, {{ x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle), vx: 0, vy: 0 }});
    }});
    const iterations = Math.min(80, Math.max(25, 160 - n));
    for (let iter = 0; iter < iterations; iter++) {{
      for (let i = 0; i < n; i++) {{
        const a = pos.get(nodes[i].uuid);
        for (let j = i + 1; j < n; j++) {{
          const b = pos.get(nodes[j].uuid);
          const dx = b.x - a.x || 0.1, dy = b.y - a.y || 0.1;
          const dist2 = dx * dx + dy * dy + 16;
          const force = 2200 / dist2;
          const fx = (dx / Math.sqrt(dist2)) * force, fy = (dy / Math.sqrt(dist2)) * force;
          a.vx -= fx; a.vy -= fy; b.vx += fx; b.vy += fy;
        }}
      }}
      edges.forEach(e => {{
        const a = pos.get(e.source), b = pos.get(e.target);
        if (!a || !b) return;
        const dx = b.x - a.x, dy = b.y - a.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        const force = (dist - 115) * 0.035;
        const fx = (dx / dist) * force, fy = (dy / dist) * force;
        a.vx += fx; a.vy += fy; b.vx -= fx; b.vy -= fy;
      }});
      nodes.forEach(node => {{
        const p = pos.get(node.uuid);
        p.vx = (p.vx + (cx - p.x) * 0.012) * 0.72;
        p.vy = (p.vy + (cy - p.y) * 0.012) * 0.72;
        p.x = Math.max(46, Math.min(W - 46, p.x + p.vx));
        p.y = Math.max(40, Math.min(H - 40, p.y + p.vy));
      }});
    }}
    return pos;
  }}

  const allNodes = graph.nodes || [];
  const allEdges = graph.edges || [];
  const graphPositions = computeLayout(allNodes, allEdges);

  function renderGraphChips() {{
    const chips = document.getElementById('graph-type-chips');
    chips.textContent = '';
    const types = Array.from(new Set(allNodes.flatMap(n => n.labels || ['Entity']))).sort();
    ['ALL', ...types].forEach(type => {{
      const btn = el('button', {{ class: 'chip' + (activeTypeFilter === type ? ' active' : ''), type: 'button' }}, type === 'ALL' ? 'All types (' + allNodes.length + ')' : type);
      btn.addEventListener('click', () => {{ activeTypeFilter = type; renderGraphChips(); renderGraph(); }});
      chips.appendChild(btn);
    }});
  }}

  function renderInspector(node) {{
    const box = document.getElementById('graph-inspector');
    box.textContent = '';
    if (!node) {{
      box.appendChild(el('h3', {{}}, 'Graph Inspector'));
      box.appendChild(el('p', {{ class: 'muted' }}, allNodes.length ? 'Click any node in the graph to inspect its summary, labels, and relationships.' : 'No graph snapshot was attached to this report.'));
      return;
    }}
    box.appendChild(el('h3', {{}}, node.name));
    const labelsWrap = el('div', {{ class: 'chip-row', style: 'margin-bottom:10px;' }});
    (node.labels || []).forEach(l => labelsWrap.appendChild(el('span', {{ class: 'badge muted' }}, l)));
    box.appendChild(labelsWrap);
    if (node.summary) box.appendChild(el('p', {{ class: 'muted' }}, node.summary));
    const connected = allEdges.filter(e => e.source === node.uuid || e.target === node.uuid);
    box.appendChild(el('h4', {{ style: 'margin:14px 0 8px;font-size:13px;' }}, 'Relationships (' + connected.length + ')'));
    connected.forEach(edge => {{
      const item = el('div', {{ style: 'padding:8px 0;border-bottom:1px solid var(--border);font-size:13px;' }});
      item.appendChild(el('div', {{ class: 'mono', style: 'font-size:11px;color:var(--accent);font-weight:700;' }}, edge.name));
      item.appendChild(el('div', {{}}, edge.fact || ((edge.source_name || '') + ' → ' + (edge.target_name || ''))));
      if (edge.filename) item.appendChild(el('div', {{ class: 'muted mono', style: 'font-size:11px;' }}, edge.filename + (edge.page ? ' · p.' + edge.page : '')));
      box.appendChild(item);
    }});
  }}

  function renderGraph() {{
    const svg = document.getElementById('graph-svg');
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const ns = 'http://www.w3.org/2000/svg';
    const q = searchTerm.toLowerCase();
    const visibleNodes = allNodes.filter(n => {{
      const typeOk = activeTypeFilter === 'ALL' || (n.labels || []).includes(activeTypeFilter);
      const searchOk = !q || (n.name + ' ' + (n.summary || '') + ' ' + (n.labels || []).join(' ')).toLowerCase().includes(q);
      return typeOk && searchOk;
    }});
    const visibleIds = new Set(visibleNodes.map(n => n.uuid));
    const visibleEdges = allEdges.filter(e => visibleIds.has(e.source) && visibleIds.has(e.target));

    if (!visibleNodes.length) {{
      const t = document.createElementNS(ns, 'text');
      t.setAttribute('x', '400'); t.setAttribute('y', '260'); t.setAttribute('text-anchor', 'middle');
      t.setAttribute('fill', '#6b7280'); t.textContent = allNodes.length ? 'No graph nodes match your filter.' : 'No graph snapshot available.';
      svg.appendChild(t);
      return;
    }}

    const g = document.createElementNS(ns, 'g');
    const offset = (1 - zoomScale);
    g.setAttribute('transform', 'translate(' + (400 * offset) + ',' + (260 * offset) + ') scale(' + zoomScale + ')');

    visibleEdges.forEach(edge => {{
      const a = graphPositions.get(edge.source), b = graphPositions.get(edge.target);
      if (!a || !b) return;
      const line = document.createElementNS(ns, 'line');
      line.setAttribute('x1', a.x); line.setAttribute('y1', a.y);
      line.setAttribute('x2', b.x); line.setAttribute('y2', b.y);
      const hi = selectedNodeId && (edge.source === selectedNodeId || edge.target === selectedNodeId);
      line.setAttribute('stroke', hi ? '#c73500' : '#cbd5e1');
      line.setAttribute('stroke-width', hi ? '2.2' : '1.2');
      g.appendChild(line);
    }});

    visibleNodes.forEach(node => {{
      const p = graphPositions.get(node.uuid);
      if (!p) return;
      const group = document.createElementNS(ns, 'g');
      group.setAttribute('style', 'cursor:pointer;');
      group.setAttribute('data-node-id', node.uuid);
      const circle = document.createElementNS(ns, 'circle');
      circle.setAttribute('cx', p.x); circle.setAttribute('cy', p.y);
      circle.setAttribute('r', selectedNodeId === node.uuid ? '14' : '10');
      circle.setAttribute('fill', colorForLabel((node.labels || ['Entity'])[0]));
      circle.setAttribute('stroke', selectedNodeId === node.uuid ? '#17191c' : '#ffffff');
      circle.setAttribute('stroke-width', selectedNodeId === node.uuid ? '3' : '2');
      const text = document.createElementNS(ns, 'text');
      text.setAttribute('x', p.x); text.setAttribute('y', p.y + 22);
      text.setAttribute('text-anchor', 'middle');
      text.setAttribute('class', 'node-label');
      text.textContent = node.name.length > 24 ? node.name.slice(0, 23) + '…' : node.name;
      group.appendChild(circle);
      group.appendChild(text);
      group.addEventListener('click', () => {{ selectedNodeId = node.uuid; renderGraph(); renderInspector(node); }});
      g.appendChild(group);
    }});
    svg.appendChild(g);
  }}

  function renderEvidence() {{
    const list = document.getElementById('evidence-list');
    list.textContent = '';
    const q = searchTerm.toLowerCase();
    const filtered = evidence.filter(item => !q || (item.filename + ' ' + item.excerpt + ' ' + item.source_hash).toLowerCase().includes(q));
    if (!filtered.length) {{
      list.appendChild(el('div', {{ class: 'empty-state' }}, evidence.length ? 'No evidence excerpts match your filter.' : 'No source excerpts were embedded in this report.'));
      return;
    }}
    filtered.forEach(item => {{
      const card = el('article', {{ class: 'evidence-card' }});
      const head = el('div', {{ style: 'display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;' }});
      const left = el('div', {{ style: 'display:flex;flex-wrap:wrap;gap:8px;align-items:center;' }});
      left.appendChild(el('strong', {{}}, item.filename));
      if (item.page !== null && item.page !== undefined) left.appendChild(el('span', {{ class: 'badge muted mono' }}, 'p.' + item.page));
      left.appendChild(el('span', {{ class: 'badge muted mono' }}, 'sha256:' + String(item.source_hash || '').slice(0, 12)));
      const copyBtn = el('button', {{ class: 'btn', type: 'button' }}, 'Copy citation');
      copyBtn.addEventListener('click', () => {{
        const citation = item.filename + (item.page ? ' (p.' + item.page + ')' : '') + ' [sha256:' + String(item.source_hash || '').slice(0, 12) + ']: "' + item.excerpt.slice(0, 240) + '"';
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(citation).then(() => {{ copyBtn.textContent = 'Copied'; setTimeout(() => copyBtn.textContent = 'Copy citation', 1500); }});
      }});
      head.appendChild(left);
      head.appendChild(copyBtn);
      card.appendChild(head);
      card.appendChild(el('div', {{ class: 'excerpt-text' }}, item.excerpt));
      list.appendChild(card);
    }});
  }}

  function renderCrowd() {{
    const summaryEl = document.getElementById('crowd-summary');
    summaryEl.textContent = '';
    const s = activity.summary || {{}};
    summaryEl.appendChild(el('p', {{ class: 'muted', style: 'margin:0;' }}, 'Simulated actions distinguish model-generated responses (' + (s.model_actions || 0) + ') from scenario inputs (' + ((s.initial_posts || 0) + (s.scheduled_events || 0)) + ').'));

    const pGrid = document.getElementById('participants-grid');
    pGrid.textContent = '';
    const q = searchTerm.toLowerCase();
    const filteredP = participants.filter(p => !q || (p.username + ' ' + p.profession + ' ' + p.bio).toLowerCase().includes(q));
    if (!filteredP.length) {{
      pGrid.appendChild(el('div', {{ class: 'empty-state', style: 'grid-column:1/-1;' }}, participants.length ? 'No participants match your filter.' : 'No participant roster attached to this report.'));
    }} else {{
      filteredP.forEach(p => {{
        const card = el('div', {{ class: 'persona-card', style: 'margin:0;' }});
        card.appendChild(el('strong', {{ style: 'display:block;font-size:14px;' }}, p.username));
        card.appendChild(el('div', {{ class: 'muted', style: 'margin-bottom:6px;' }}, p.profession));
        if (p.bio) card.appendChild(el('p', {{ style: 'margin:0;font-size:13px;' }}, p.bio));
        pGrid.appendChild(card);
      }});
    }}

    const filters = document.getElementById('origin-filters');
    filters.textContent = '';
    [['ALL', 'All origins'], ['model_action', 'Model actions'], ['initial_post', 'Initial inputs'], ['scheduled_event', 'Scheduled events']].forEach(([key, label]) => {{
      const btn = el('button', {{ class: 'chip' + (activeOriginFilter === key ? ' active' : ''), type: 'button' }}, label);
      btn.addEventListener('click', () => {{ activeOriginFilter = key; renderCrowd(); }});
      filters.appendChild(btn);
    }});

    const aList = document.getElementById('actions-list');
    aList.textContent = '';
    const filteredA = (activity.actions || []).filter(a => {{
      const oOk = activeOriginFilter === 'ALL' || a.origin === activeOriginFilter;
      const qOk = !q || (a.agent_name + ' ' + a.content + ' ' + a.action_type).toLowerCase().includes(q);
      return oOk && qOk;
    }});
    if (!filteredA.length) {{
      aList.appendChild(el('div', {{ class: 'empty-state' }}, (activity.actions || []).length ? 'No recorded actions match your filter.' : 'No recorded simulation transcript actions attached.'));
    }} else {{
      filteredA.forEach(a => {{
        const card = el('article', {{ class: 'action-card' }});
        const meta = el('div', {{ style: 'display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:6px;' }});
        meta.appendChild(el('strong', {{}}, a.agent_name));
        meta.appendChild(el('span', {{ class: 'badge ' + (a.origin === 'model_action' ? 'ok' : 'muted') }}, a.origin));
        if (a.round !== null && a.round !== undefined) meta.appendChild(el('span', {{ class: 'muted mono' }}, 'Round ' + a.round));
        if (a.action_type) meta.appendChild(el('span', {{ class: 'muted mono' }}, a.action_type));
        card.appendChild(meta);
        if (a.content) card.appendChild(el('p', {{ style: 'margin:0;font-size:14px;' }}, a.content));
        aList.appendChild(card);
      }});
    }}
  }}

  document.querySelectorAll('.tab-btn').forEach(btn => {{
    btn.addEventListener('click', () => {{
      const target = btn.dataset.tab;
      document.querySelectorAll('.tab-btn').forEach(b => {{
        const active = b.dataset.tab === target;
        b.classList.toggle('active', active);
        b.setAttribute('aria-selected', String(active));
      }});
      document.querySelectorAll('.panel').forEach(p => p.classList.toggle('active', p.id === 'panel-' + target));
    }});
  }});

  document.getElementById('global-search').addEventListener('input', e => {{
    searchTerm = e.target.value.trim();
    renderBrief();
    renderGraph();
    renderEvidence();
    renderCrowd();
  }});

  document.getElementById('zoom-in').addEventListener('click', () => {{ zoomScale = Math.min(2.2, +(zoomScale + 0.2).toFixed(2)); renderGraph(); }});
  document.getElementById('zoom-out').addEventListener('click', () => {{ zoomScale = Math.max(0.5, +(zoomScale - 0.2).toFixed(2)); renderGraph(); }});
  document.getElementById('zoom-reset').addEventListener('click', () => {{ zoomScale = 1; selectedNodeId = null; renderGraph(); renderInspector(null); }});

  document.getElementById('btn-print').addEventListener('click', () => window.print());
  document.getElementById('btn-download-json').addEventListener('click', () => {{
    const blob = new Blob([JSON.stringify(data, null, 2)], {{ type: 'application/json' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'crowdlens-brief-' + (report.report_id || 'export').replace(/[^A-Za-z0-9_.-]+/g, '-') + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }});

  renderHeader();
  renderBrief();
  renderGraphChips();
  renderGraph();
  renderInspector(null);
  renderEvidence();
  renderCrowd();
}})();
</script>
</body>
</html>
"""


def export_report_web_brief(
    report_id: str,
    *,
    storage: Any = None,
) -> Optional[Tuple[Dict[str, Any], str, str]]:
    """Load a saved report and return (payload, html_text, safe_filename) or None."""
    report = ReportManager.get_report(report_id)
    if not report:
        return None
    review = compute_current_review(report, ReportManager._get_reports_dir())
    payload = build_web_brief_payload(report, storage=storage, current_review=review)
    html_text = render_web_brief_html(payload)
    filename = f"crowdlens-brief-{_safe_filename_stem(report.report_id)}.html"
    return payload, html_text, filename
