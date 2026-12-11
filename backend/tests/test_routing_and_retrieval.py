"""Tests for Milestone 2: Per-task model routing, workflow task_models auth, and hybrid retrieval reranking."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

from app import cli
from app.api.execution import install_workflow_controls
from app.config import Config
from app.models.task import TaskManager
from app.services.retrieval_benchmark import render_retrieval_eval_markdown, run_retrieval_benchmark
from app.services.retrieval_reranker import rerank_edges, temporal_decay_factor
from app.services.task_execution import TaskRuntime
from app.storage.control_db import ControlDatabase
from app.storage.embedding_service import EmbeddingService
from app.storage.sqlite_graph_storage import SqliteGraphStorage
from app.utils.llm_client import LLMClient
from app.services.workflow_execution import execution_scope


def test_per_task_model_routing_and_workflow_authorization(tmp_path, monkeypatch):
    repository = ControlDatabase(tmp_path / "control.sqlite")
    runtime = TaskRuntime(repository)
    monkeypatch.setattr(TaskManager, "_repository", repository)
    monkeypatch.setattr(TaskManager, "_runtime", runtime)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "venice")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://api.venice.ai/api/v1")
    monkeypatch.setattr(Config, "LLM_API_KEY", "vk-test")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "deepseek-v4-1-flash-1017-uncensored")
    monkeypatch.setattr(Config, "LLM_MODEL_REPORT", "deepseek-v4-pro")
    monkeypatch.setattr(Config, "LLM_MODEL_GRAPH", "")
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "JEV_INTERVIEW_MODE", "off")
    monkeypatch.setattr(Config, "JEV_RERANK_MODE", "off")
    monkeypatch.setattr(Config, "JEV_EVIDENCE_MODE", "off")

    assert Config.resolve_model_for_task("report") == "deepseek-v4-pro"
    assert Config.resolve_model_for_task("graph") == "deepseek-v4-1-flash-1017-uncensored"
    assert Config.task_model_routes() == {"report": "deepseek-v4-pro"}

    # Unscoped client resolves task model directly
    assert LLMClient(task="report", fallback=False).model == "deepseek-v4-pro"
    assert LLMClient(task="graph", fallback=False).model == "deepseek-v4-1-flash-1017-uncensored"

    app = Flask(__name__)
    app.config["CONTROL_DB_PATH"] = str(tmp_path / "control.sqlite")
    app.extensions["control_db"] = repository
    install_workflow_controls(app)
    client = app.test_client()

    try:
        # /api/execution/configuration discloses configured task_models
        cfg = client.get("/api/execution/configuration").json["data"]
        assert cfg["task_models"] == {"report": "deepseek-v4-pro"}

        # Authorize workflow -> authorizes both base model AND routed report model on same endpoint
        auth = client.post(
            "/api/execution/authorize",
            json={
                "confirmed": True,
                "provider": "venice",
                "model": "deepseek-v4-1-flash-1017-uncensored",
                "input_description": "Task routing test",
                "max_requests": 10,
                "max_seconds": 300,
                "request_key": "req_task_routing_1",
            },
        )
        assert auth.status_code == 201
        wf = auth.json["data"]
        ledger = app.extensions["workflow_ledger"]
        assert ledger.authorizes(wf["workflow_id"], "deepseek-v4-1-flash-1017-uncensored", Config.LLM_BASE_URL)
        assert ledger.authorizes(wf["workflow_id"], "deepseek-v4-pro", Config.LLM_BASE_URL)
        assert not ledger.authorizes(wf["workflow_id"], "unauthorized-model", Config.LLM_BASE_URL)

        # Inside a priced workflow (single model only), LLMClient safely falls back to base priced model
        priced_auth = client.post(
            "/api/execution/authorize",
            json={
                "confirmed": True,
                "provider": "venice",
                "model": "deepseek-v4-1-flash-1017-uncensored",
                "input_description": "Priced single-model test",
                "max_requests": 10,
                "max_seconds": 300,
                "request_key": "req_task_routing_priced",
                "spend": {
                    "currency": "USD",
                    "budget_usd": "1.00",
                    "reserve_usd": "0.10",
                    "input_usd_per_million": "0.33",
                    "output_usd_per_million": "1.32",
                    "price_reference": "Venice published rate",
                },
            },
        )
        assert priced_auth.status_code == 201
        priced_wf = priced_auth.json["data"]
        assert not ledger.authorizes(priced_wf["workflow_id"], "deepseek-v4-pro", Config.LLM_BASE_URL)
        with execution_scope(ledger, priced_wf["workflow_id"], priced_wf["epoch"]):
            assert LLMClient(task="report", fallback=False).model == "deepseek-v4-1-flash-1017-uncensored"
    finally:
        runtime.close()


def test_retrieval_reranker_temporal_decay_and_sqlite_integration(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    ref = datetime(2026, 12, 11, tzinfo=timezone.utc)
    recent = (ref - timedelta(days=3)).isoformat()
    stale = (ref - timedelta(days=500)).isoformat()

    assert temporal_decay_factor({"created_at": recent}, reference_time=ref) > temporal_decay_factor(
        {"created_at": stale}, reference_time=ref
    )
    assert temporal_decay_factor({"created_at": recent, "expired_at": recent}, reference_time=ref) < (
        temporal_decay_factor({"created_at": recent}, reference_time=ref)
    )

    # Full benchmark harness proves graph-reranked + temporal decay outperforms baseline
    bench = run_retrieval_benchmark(reference_time=ref)
    assert bench["summary"]["all_non_regressing"] is True
    assert bench["summary"]["reranked"]["mrr@5"] == 1.0
    assert bench["summary"]["reranked"]["mrr@5"] > bench["summary"]["baseline"]["mrr@5"]
    md = render_retrieval_eval_markdown(bench)
    assert "# CrowdLens Retrieval Reranking Benchmark" in md
    assert "`temporal_pricing_supersession`" in md

    # Integration check on real SqliteGraphStorage.search()
    storage = SqliteGraphStorage(db_path=tmp_path / "graph.db", embedding_service=EmbeddingService())
    gid = storage.create_graph("Pricing History")
    with storage._transaction() as conn:
        conn.execute(
            "INSERT INTO entities (uuid, graph_id, name, name_lower, labels_json, summary, attributes_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
            ("n1", gid, "Acme Cloud", "acme cloud", '["Company"]', "", "{}", recent),
        )
        conn.execute(
            "INSERT INTO entities (uuid, graph_id, name, name_lower, labels_json, summary, attributes_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
            ("n2", gid, "Pricing Plan", "pricing plan", '["Policy"]', "", "{}", recent),
        )
        conn.execute(
            "INSERT INTO relations (uuid, graph_id, source_uuid, target_uuid, name, fact, attributes_json, episode_ids_json, created_at, valid_at, expired_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("r_old", gid, "n1", "n2", "PRICED_AT", "Acme Cloud Pricing Plan seat cost was $20.", "{}", "[]", stale, stale, recent),
        )
        conn.execute(
            "INSERT INTO relations (uuid, graph_id, source_uuid, target_uuid, name, fact, attributes_json, episode_ids_json, created_at, valid_at, expired_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("r_new", gid, "n1", "n2", "PRICED_AT", "Acme Cloud Pricing Plan seat cost is $45.", "{}", "[]", recent, recent, None),
        )
    res = storage.search(gid, "Acme Cloud Pricing Plan seat cost", limit=5, scope="edges")
    assert res["edges"][0]["uuid"] == "r_new"
    assert "_rerank_details" in res["edges"][0]


def test_cli_retrieval_eval_command(tmp_path, capsys):
    out_md = tmp_path / "retrieval.md"
    rc = cli.main(["retrieval-eval", "--format", "markdown", "-o", str(out_md)])
    assert rc == 0
    stdout = capsys.readouterr().out
    assert "# CrowdLens Retrieval Reranking Benchmark" in stdout
    assert out_md.read_text(encoding="utf-8") == stdout
