"""Tests for Phase 4 Open Starter Benchmark Packs, Headless CLI, and Stdio MCP Server."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from app import cli, mcp_server
from app.services.arena_engine import UNSUPPORTED_FLAG
from app.services.benchmark_packs import (
    BENCHMARK_PACKS,
    BenchmarkError,
    list_benchmark_packs,
    run_all_benchmark_packs,
    run_benchmark_pack,
)


def test_all_five_starter_benchmark_packs_produce_reproducible_scorecards(tmp_path):
    catalog = list_benchmark_packs()
    assert len(catalog) == 5
    expected_ids = {
        "saas_pricing_shock",
        "oss_license_change",
        "product_recall_crisis",
        "legal_motion_risk",
        "regulatory_compliance_shift",
    }
    assert {item["pack_id"] for item in catalog} == expected_ids

    suite = run_all_benchmark_packs(work_dir=str(tmp_path / "suite"))
    assert suite["schema_version"] == "crowdlens-benchmark-scorecard-v1"
    assert suite["packs_run"] == 5
    agg = suite["aggregate"]
    assert agg["mean_stance_accuracy_pct"] == 100.0
    assert agg["mean_source_fidelity_pct"] == 100.0
    assert agg["mean_hallucination_catch_rate_pct"] == 100.0
    assert agg["all_domain_arenas_verified"] is True
    assert agg["total_wall_time_ms"] > 0

    for res in suite["results"]:
        m = res["metrics"]
        assert m["stance_accuracy_pct"] == 100.0
        assert m["supported_claim_recall_pct"] == 100.0
        assert m["hallucination_catch_rate_pct"] == 100.0
        assert m["war_room_unsupported_flags"] >= 1
        assert m["domain_arena_verified"] is True

    with pytest.raises(BenchmarkError):
        run_benchmark_pack("unknown_pack")


def test_headless_cli_run_audit_benchmark_calibration_and_ci_gates(tmp_path, capsys):
    prd = tmp_path / "pricing-prd.md"
    prd.write_text(
        (
            "# Q3 Pricing Proposal\n\n"
            "Finance Committee supports the Q3 Pricing Proposal raising enterprise plans by 15% "
            "to fund $6M in new reliability infrastructure.\n"
            "Enterprise Security Buyers endorse the Q3 Pricing Proposal for expanded SLA guarantees.\n"
            "Small Business Customers oppose the 15% increase and warn of switching to Competitor Lite.\n"
        ),
        encoding="utf-8",
    )
    out_file = tmp_path / "audit.json"

    # 1. Headless run with JSON + output artifact
    rc = cli.main([
        "run",
        str(prd),
        "--requirement",
        "Evaluate Q3 15% enterprise pricing increase and competitor switching risk.",
        "--arena",
        "red_team_war_room",
        "--rounds",
        "2",
        "--json",
        "--output",
        str(out_file),
    ])
    assert rc == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    assert stdout_payload["schema_version"] == "crowdlens-headless-run-v1"
    assert stdout_payload["graph_stats"]["nodes"] >= 2
    assert stdout_payload["evidence_radar"]["score"] >= 0
    assert stdout_payload["arena"]["arena_type"] == "red_team_war_room"
    assert out_file.is_file()

    # 2. CI gate: --fail-on-unsupported exits 3 when fabricated challenge is flagged
    rc_unsup = cli.main([
        "run",
        str(prd),
        "--requirement",
        "Evaluate Q3 15% pricing update",
        "--challenge",
        "An external study proved 89% of small businesses will relocate overseas in 2033.",
        "--fail-on-unsupported",
    ])
    assert rc_unsup == 3
    out_text = capsys.readouterr().out
    assert UNSUPPORTED_FLAG in out_text

    # 3. CI gate: --min-radar-score exits 2 when threshold exceeds actual score
    rc_radar = cli.main([
        "run",
        str(prd),
        "--requirement",
        "Evaluate regulatory compliance, competitor switching, Q3 timeline, and revenue margin.",
        "--min-radar-score",
        "101",
    ])
    assert rc_radar == 2
    capsys.readouterr()

    # 4. Headless single-claim audit exits 3 for unverified claim and 0 for grounded claim
    rc_bad_claim = cli.main([
        "audit",
        str(prd),
        "--claim",
        "Competitors promised an 88% lifetime rebate in 2034.",
        "--json",
    ])
    assert rc_bad_claim == 3
    bad_claim_json = json.loads(capsys.readouterr().out)
    assert bad_claim_json["audit"]["flagged_unsupported"] is True

    rc_good_claim = cli.main([
        "audit",
        str(prd),
        "--claim",
        "Finance Committee supports the Q3 Pricing Proposal raising enterprise plans by 15%.",
        "--json",
    ])
    assert rc_good_claim == 0
    good_claim_json = json.loads(capsys.readouterr().out)
    assert good_claim_json["audit"]["flagged_unsupported"] is False

    # 5. Pricing Lab via headless CLI verifies EconomyStore invariants
    rc_pricing = cli.main([
        "run",
        str(prd),
        "--arena",
        "pricing_adoption_lab",
        "--rounds",
        "4",
        "--json",
    ])
    assert rc_pricing == 0
    pricing_json = json.loads(capsys.readouterr().out)
    assert pricing_json["arena"]["economy_ledger_check"]["invariants_verified"] is True

    # 6. Benchmark list + single pack run + calibration ledger
    assert cli.main(["benchmark", "list", "--json"]) == 0
    blist = json.loads(capsys.readouterr().out)
    assert blist["count"] == 5

    assert cli.main(["benchmark", "run", "--pack", "legal_motion_risk", "--json"]) == 0
    brun = json.loads(capsys.readouterr().out)
    assert brun["pack_id"] == "legal_motion_risk"
    assert brun["metrics"]["stance_accuracy_pct"] == 100.0

    empty_uploads = tmp_path / "empty_uploads"
    (empty_uploads / "cases").mkdir(parents=True)
    assert cli.main(["calibration", "--uploads-dir", str(empty_uploads), "--json"]) == 0
    cal_json = json.loads(capsys.readouterr().out)
    assert cal_json["schema_version"] == "crowdlens-calibration-ledger-v1"


def test_mcp_server_stdio_jsonl_and_content_length_framing():
    doc_text = (
        "City Budget Office supports the Transit Proposal projecting $14M annual revenue in 2027. "
        "Commuter Union opposes the 18% peak-hour fare hike and warns riders will switch to rideshare."
    )
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "crowdlens_evidence_radar",
                "arguments": {"requirement": "Evaluate 2027 fare revenue and competitor switching", "text": doc_text},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "crowdlens_audit_claim",
                "arguments": {"claim": "Rumor says 91% of commuters will move out of state in 2033.", "text": doc_text},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "crowdlens_run_benchmark",
                "arguments": {"pack_id": "saas_pricing_shock"},
            },
        },
        {"jsonrpc": "2.0", "id": 7, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 8, "method": "resources/read", "params": {"uri": "crowdlens://benchmarks"}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "unknown_tool", "arguments": {}}},
    ]

    # Test newline-delimited JSON-RPC stdio transport
    in_buf = io.BytesIO("\n".join(json.dumps(r) for r in requests).encode("utf-8") + b"\n")
    out_buf = io.BytesIO()
    mcp_server.serve_stdio(in_buf, out_buf)

    responses = [json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line.strip()]
    by_id = {r["id"]: r for r in responses}
    assert set(by_id.keys()) == {1, 2, 3, 4, 5, 6, 7, 8, 9}

    assert by_id[1]["result"]["serverInfo"]["name"] == "crowdlens"
    assert by_id[2]["result"] == {}
    tool_names = {t["name"] for t in by_id[3]["result"]["tools"]}
    assert {
        "crowdlens_evidence_radar",
        "crowdlens_red_team",
        "crowdlens_audit_claim",
        "crowdlens_run_arena",
        "crowdlens_list_benchmarks",
        "crowdlens_run_benchmark",
        "crowdlens_calibration_ledger",
    }.issubset(tool_names)

    radar_call = by_id[4]["result"]
    assert radar_call["isError"] is False
    assert "score" in radar_call["structuredContent"]["evidence_radar"]

    claim_call = by_id[5]["result"]
    assert claim_call["isError"] is False
    assert claim_call["structuredContent"]["audit"]["flagged_unsupported"] is True
    assert UNSUPPORTED_FLAG in claim_call["structuredContent"]["audit"]["display_text"]

    bench_call = by_id[6]["result"]
    assert bench_call["isError"] is False
    assert bench_call["structuredContent"]["pack_id"] == "saas_pricing_shock"
    assert bench_call["structuredContent"]["metrics"]["stance_accuracy_pct"] == 100.0

    assert by_id[7]["result"]["resources"][0]["uri"] == "crowdlens://benchmarks"
    bench_resource = json.loads(by_id[8]["result"]["contents"][0]["text"])
    assert bench_resource["count"] == 5

    assert by_id[9]["error"]["code"] == -32601

    # Test Content-Length LSP framing transport as well
    req_body = json.dumps({"jsonrpc": "2.0", "id": 42, "method": "tools/call", "params": {"name": "crowdlens_list_benchmarks", "arguments": {}}}).encode("utf-8")
    framed_in = io.BytesIO(f"Content-Length: {len(req_body)}\r\n\r\n".encode("ascii") + req_body)
    framed_out = io.BytesIO()
    mcp_server.serve_stdio(framed_in, framed_out)
    raw_out = framed_out.getvalue()
    assert raw_out.startswith(b"Content-Length:")
    header_part, json_part = raw_out.split(b"\r\n\r\n", 1)
    assert int(header_part.split(b":", 1)[1].strip()) == len(json_part)
    parsed = json.loads(json_part.decode("utf-8"))
    assert parsed["id"] == 42
    assert parsed["result"]["structuredContent"]["count"] == 5
