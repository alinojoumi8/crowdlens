"""Comprehensive regression tests for PR #67:
- Calibrated pre-authorization runtime & request estimator (+ POST /api/execution/estimate)
- First-class keyless local open-weight runtime support (vLLM & llama.cpp alongside Ollama)
- Safe in-process local model switcher (GET /api/status local_selectable + POST /api/status/select-local-model)
- Markdown benchmark scorecard rendering and CLI flags (--scorecard / --format markdown / -o *.md)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from flask import Flask, g

from app import cli
from app.api import status_bp
from app.api.execution import install_workflow_controls
from app.config import Config, LOCAL_OPEN_PROVIDERS, normalize_provider_name
from app.models.task import TaskManager
from app.services import readiness
from app.services.benchmark_packs import (
    render_benchmark_scorecard_markdown,
    run_all_benchmark_packs,
    run_benchmark_pack,
)
from app.services.runtime_estimator import estimate_workflow_runtime
from app.services.task_execution import TaskRuntime
from app.storage.control_db import ControlDatabase
from app.utils.llm_client import LLMClient
from scripts.llm_provider_adapter import resolve_oasis_llm_config


class FakeHTTPResponse:
    def __init__(self, body, status=200):
        self.body = json.dumps(body).encode("utf-8")
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, chunk_size):
        yield self.body


@pytest.fixture(autouse=True)
def reset_readiness_caches(monkeypatch):
    monkeypatch.setattr(readiness, "MODEL_CACHE", readiness.ProbeCache())
    monkeypatch.setattr(readiness, "DISK_CACHE", readiness.ProbeCache())


@pytest.fixture
def pr67_app(tmp_path, monkeypatch):
    repository = ControlDatabase(tmp_path / "control.sqlite")
    runtime = TaskRuntime(repository)
    monkeypatch.setattr(TaskManager, "_repository", repository)
    monkeypatch.setattr(TaskManager, "_runtime", runtime)
    monkeypatch.setattr(Config, "AUTH_MODE", "local")
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")
    monkeypatch.setattr(Config, "EMBEDDING_PROVIDER", "none")
    monkeypatch.setattr(Config, "JEV_INTERVIEW_MODE", "off")
    monkeypatch.setattr(Config, "JEV_RERANK_MODE", "off")
    monkeypatch.setattr(Config, "JEV_EVIDENCE_MODE", "off")
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "ollama")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "qwen2.5:14b")
    monkeypatch.setattr(Config, "LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL_NAME", "qwen2.5:14b")

    app = Flask(__name__)
    app.config["AUTH_MODE"] = "local"
    app.config["GRAPH_BACKEND"] = "sqlite"
    app.config["UPLOAD_FOLDER"] = str(tmp_path / "uploads")
    app.config["CONTROL_DB_PATH"] = str(tmp_path / "control.sqlite")
    app.config["GRAPH_DB_PATH"] = str(tmp_path / "graph.db")
    (tmp_path / "uploads").mkdir(parents=True, exist_ok=True)
    app.extensions["control_db"] = repository

    class HealthyStorage:
        def health_status(self):
            return {
                "healthy": True,
                "backend": "sqlite",
                "vector_search_usable": False,
                "embedding": {"healthy": True, "state": "disabled", "model": "none"},
            }

    app.extensions["neo4j_storage"] = HealthyStorage()
    monkeypatch.setattr(
        "app.api.status.storage_readiness",
        lambda _app: {"healthy": True, "state": "ready", "areas": []},
    )

    @app.before_request
    def _inject_test_auth_user():
        if "TEST_AUTH_USER" in app.config:
            g.auth_user = app.config["TEST_AUTH_USER"]

    app.register_blueprint(status_bp, url_prefix="/api")
    install_workflow_controls(app)

    try:
        yield app, app.test_client()
    finally:
        runtime.close()


# ============== 1. Pre-Authorization Runtime & Request Estimator ==============


def test_estimator_runtime_tiers_and_monotonic_scaling():
    base_payload = {
        "mode": "fast",
        "platform": "twitter",
        "agents": 5,
        "rounds": 2,
        "file_bytes": 2400,
        "evidence_only": True,
    }

    hosted = estimate_workflow_runtime(
        base_payload,
        provider="openai",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
    )
    local_small = estimate_workflow_runtime(
        base_payload,
        provider="ollama",
        model="llama3.2:3b",
        base_url="http://127.0.0.1:11434/v1",
        llm_metadata={"parameter_size": "3.2B"},
    )
    local_medium = estimate_workflow_runtime(
        base_payload,
        provider="ollama",
        model="qwen2.5:14b",
        base_url="http://127.0.0.1:11434/v1",
        llm_metadata={"parameter_size": "14.8B"},
    )
    local_large = estimate_workflow_runtime(
        base_payload,
        provider="vllm",
        model="Qwen/Qwen2.5-32B-Instruct",
        base_url="http://127.0.0.1:8000/v1",
    )
    local_xl = estimate_workflow_runtime(
        base_payload,
        provider="llama.cpp",
        model="Meta-Llama-3.1-70B-Instruct-Q4_K_M.gguf",
        base_url="http://127.0.0.1:8080/v1",
    )

    assert hosted["runtime_tier"] == "hosted_api"
    assert local_small["runtime_tier"] == "local_small"
    assert local_small["parameter_size"] == "3.2B"
    assert local_medium["runtime_tier"] == "local_medium"
    assert local_medium["parameter_size"] == "14.8B"
    assert local_large["runtime_tier"] == "local_large"
    assert local_large["parameter_size"] == "32B"
    assert local_xl["runtime_tier"] == "local_xl"
    assert local_xl["provider"] == "llamacpp"
    assert local_xl["parameter_size"] == "70B"

    # Identical request count across providers for same workload
    assert (
        hosted["estimated_requests_min"]
        == local_small["estimated_requests_min"]
        == local_medium["estimated_requests_min"]
        == local_large["estimated_requests_min"]
        == local_xl["estimated_requests_min"]
    )
    # Fast Twitter calibration anchor: 2 rounds x 5 agents = 10 reqs, ~20-30s hosted
    assert hosted["breakdown"]["ontology_and_graph"]["requests_min"] == 2
    assert hosted["breakdown"]["prepare_profiles_and_config"]["requests_min"] == 2
    assert hosted["breakdown"]["simulation_rounds"]["requests_min"] == 10
    assert hosted["breakdown"]["simulation_rounds"]["requests_max"] == 10
    assert 15 <= hosted["breakdown"]["simulation_rounds"]["seconds_min"] <= 25
    assert 25 <= hosted["breakdown"]["simulation_rounds"]["seconds_max"] <= 35
    assert hosted["breakdown"]["report_generation"]["requests_min"] == 4
    assert hosted["breakdown"]["report_generation"]["requests_max"] == 4

    # Latency increases monotonically from hosted -> 14B -> 32B -> 70B, and small < medium
    assert hosted["estimated_seconds_max"] < local_medium["estimated_seconds_max"]
    assert local_small["estimated_seconds_max"] < local_medium["estimated_seconds_max"]
    assert local_medium["estimated_seconds_max"] < local_large["estimated_seconds_max"]
    assert local_large["estimated_seconds_max"] < local_xl["estimated_seconds_max"]

    # Honest notes: billing disclaimer always present; local hint & <7B warning when appropriate
    for est in (hosted, local_small, local_medium, local_large, local_xl):
        joined = " ".join(est["notes"]).lower()
        assert "not a provider billing cap" in joined
        assert 5 <= est["recommended_max_minutes"] <= 1440
        assert est["estimated_requests_min"] <= est["estimated_requests_max"] <= est["recommended_max_requests"]
        assert est["estimated_seconds_min"] <= est["estimated_seconds_max"]
        assert set(est["breakdown"].keys()) == {
            "ontology_and_graph",
            "prepare_profiles_and_config",
            "simulation_rounds",
            "report_generation",
        }

    assert "under 7b" in " ".join(local_small["notes"]).lower()
    assert "under 7b" not in " ".join(local_medium["notes"]).lower()
    assert "gpu vram" in " ".join(local_large["notes"]).lower()
    assert "gpu vram" not in " ".join(hosted["notes"]).lower()


def test_estimator_fast_track_depths_platforms_and_bounds():
    fast_track = estimate_workflow_runtime(
        {"mode": "fast", "skip_simulation": True, "evidence_only": True, "file_bytes": 1800},
        provider="openai",
        model="gpt-4o",
    )
    assert fast_track["breakdown"]["prepare_profiles_and_config"] == {
        "requests_min": 0,
        "requests_max": 0,
        "seconds_min": 0,
        "seconds_max": 0,
    }
    assert fast_track["breakdown"]["simulation_rounds"] == {
        "requests_min": 0,
        "requests_max": 0,
        "seconds_min": 0,
        "seconds_max": 0,
    }
    assert fast_track["estimated_requests_min"] == 6
    assert fast_track["recommended_max_minutes"] == 5

    # Fast vs Standard vs Deep
    est_fast = estimate_workflow_runtime({"mode": "fast", "file_bytes": 12_000}, provider="openai", model="gpt-4o")
    est_std = estimate_workflow_runtime({"mode": "standard", "file_bytes": 12_000}, provider="openai", model="gpt-4o")
    est_deep = estimate_workflow_runtime({"mode": "deep", "file_bytes": 12_000}, provider="openai", model="gpt-4o")
    assert est_fast["estimated_requests_max"] < est_std["estimated_requests_max"] < est_deep["estimated_requests_max"]
    assert est_fast["estimated_seconds_max"] < est_std["estimated_seconds_max"] < est_deep["estimated_seconds_max"]

    # Twitter vs Parallel (same rounds & active agents -> 2x simulation requests)
    est_tw = estimate_workflow_runtime(
        {"mode": "standard", "platform": "twitter", "agents": 10, "active_agents_per_round": 6, "rounds": 4},
        provider="openai",
        model="gpt-4o",
    )
    est_par = estimate_workflow_runtime(
        {"mode": "standard", "platform": "parallel", "agents": 10, "active_agents_per_round": 6, "rounds": 4},
        provider="openai",
        model="gpt-4o",
    )
    assert est_par["breakdown"]["simulation_rounds"]["requests_min"] == (
        2 * est_tw["breakdown"]["simulation_rounds"]["requests_min"]
    )

    # evidence_only=False adds +2..+4 reqs buffer to report generation
    est_ev = estimate_workflow_runtime(
        {"mode": "standard", "skip_simulation": True, "evidence_only": True},
        provider="openai",
        model="gpt-4o",
    )
    est_fc = estimate_workflow_runtime(
        {"mode": "standard", "skip_simulation": True, "evidence_only": False},
        provider="openai",
        model="gpt-4o",
    )
    assert est_fc["breakdown"]["report_generation"]["requests_min"] == (
        est_ev["breakdown"]["report_generation"]["requests_min"] + 2
    )
    assert est_fc["breakdown"]["report_generation"]["requests_max"] == (
        est_ev["breakdown"]["report_generation"]["requests_max"] + 4
    )

    # Huge workload caps recommended_max_minutes cleanly at 1440
    huge = estimate_workflow_runtime(
        {"mode": "deep", "platform": "parallel", "agents": 200, "rounds": 100, "chunk_count": 2000},
        provider="ollama",
        model="llama3:70b",
    )
    assert huge["recommended_max_minutes"] == 1440
    assert "1,440-minute" in " ".join(huge["notes"])

    # Zero chunk_count falls back to file_bytes + url_count cleanly
    zero_chunks = estimate_workflow_runtime(
        {"mode": "deep", "chunk_count": 0, "file_bytes": 40_000, "url_count": 2, "batch_size": 4},
        provider="openai",
        model="gpt-4o",
    )
    assert zero_chunks["breakdown"]["ontology_and_graph"]["requests_min"] > 2

    # High round counts (e.g., 240-round Deep preset) must not silently clamp at 100
    est_100 = estimate_workflow_runtime(
        {"mode": "deep", "platform": "twitter", "agents": 10, "active_agents_per_round": 5, "rounds": 100},
        provider="openai",
        model="gpt-4o",
    )
    est_240 = estimate_workflow_runtime(
        {"mode": "deep", "platform": "twitter", "agents": 10, "active_agents_per_round": 5, "rounds": 240},
        provider="openai",
        model="gpt-4o",
    )
    assert est_240["breakdown"]["simulation_rounds"]["requests_min"] == 240 * 5
    assert est_240["breakdown"]["simulation_rounds"]["requests_min"] > (
        est_100["breakdown"]["simulation_rounds"]["requests_min"]
    )
    assert est_240["estimated_seconds_max"] > est_100["estimated_seconds_max"]


def test_execution_estimate_endpoint_uses_metadata_and_handles_errors_gracefully(pr67_app, monkeypatch):
    _app, client = pr67_app

    # 1. Uses configured identity + live/cached metadata parameter_size without blocking
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "ollama")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "custom-small")
    monkeypatch.setattr(
        readiness,
        "model_metadata",
        lambda *a, **kw: {"state": "reachable", "healthy": True, "parameter_size": "3.2B"},
    )
    resp = client.post(
        "/api/execution/estimate",
        json={"mode": "fast", "agents": 5, "rounds": 2, "file_bytes": 1500, "url_count": 1},
    )
    assert resp.status_code == 200
    data = resp.json["data"]
    assert data["provider"] == "ollama"
    assert data["model"] == "custom-small"
    assert data["runtime_tier"] == "local_small"
    assert data["parameter_size"] == "3.2B"

    # 2. Metadata failure never breaks /api/execution/estimate
    def failing_meta(*args, **kwargs):
        raise RuntimeError("metadata down")

    monkeypatch.setattr(readiness, "model_metadata", failing_meta)
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "qwen2.5:32b")
    resp2 = client.post("/api/execution/estimate", json={"mode": "fast", "file_bytes": -50, "rounds": 999})
    assert resp2.status_code == 200
    assert resp2.json["data"]["runtime_tier"] == "local_large"
    assert 5 <= resp2.json["data"]["recommended_max_minutes"] <= 1440

    # 3. Malformed payload types return 400 cleanly
    assert client.post("/api/execution/estimate", json={"rounds": "not-a-number"}).status_code == 400
    assert client.post("/api/execution/estimate", json=["not", "an", "object"]).status_code == 400


# ============== 2. vLLM & llama.cpp Local Runtime Support ==============


@pytest.mark.parametrize(
    "raw_provider,base_url,expected_url,expected_provider",
    [
        ("vllm", "http://127.0.0.1:8000/v1", "http://127.0.0.1:8000/v1/models", "vllm"),
        ("vllm", "http://127.0.0.1:8000", "http://127.0.0.1:8000/v1/models", "vllm"),
        ("llamacpp", "http://127.0.0.1:8080/v1", "http://127.0.0.1:8080/v1/models", "llamacpp"),
        ("llama.cpp", "http://127.0.0.1:8080", "http://127.0.0.1:8080/v1/models", "llamacpp"),
        ("llama-server", "http://127.0.0.1:8080", "http://127.0.0.1:8080/v1/models", "llamacpp"),
    ],
)
def test_vllm_and_llamacpp_readiness_probes_keyless_and_parses_insights(
    monkeypatch, raw_provider, base_url, expected_url, expected_provider
):
    seen = []
    payload = {
        "object": "list",
        "data": [
            {"id": "BAAI/bge-large-en-v1.5"},
            {"id": "meta-llama/Llama-3.2-3B-Instruct"},
            {"id": "Qwen/Qwen2.5-14B-Instruct"},
        ],
    }

    def fake_get(url, **kwargs):
        seen.append((url, kwargs))
        return FakeHTTPResponse(payload)

    monkeypatch.setattr(readiness.requests, "get", fake_get)

    # Matched 14B model -> reachable, no warning, embedding filtered out of suggested_models
    ok = readiness.model_metadata(raw_provider, base_url, "Qwen/Qwen2.5-14B-Instruct", api_key=None, purpose="chat")
    assert ok["provider"] == expected_provider
    assert ok["state"] == "reachable"
    assert ok["healthy"] is True
    assert ok["parameter_size"] == "14B"
    assert "model_warning" not in ok
    assert ok["installed_count"] == 3
    assert set(ok["installed_models"]) == {
        "BAAI/bge-large-en-v1.5",
        "meta-llama/Llama-3.2-3B-Instruct",
        "Qwen/Qwen2.5-14B-Instruct",
    }
    assert ok["suggested_models"] == ["Qwen/Qwen2.5-14B-Instruct", "meta-llama/Llama-3.2-3B-Instruct"]
    assert seen[0][0] == expected_url
    assert seen[0][1]["headers"] == {}

    # Matched <7B model -> reachable with <7B warning
    small = readiness.model_metadata(
        raw_provider, base_url, "meta-llama/Llama-3.2-3B-Instruct", api_key="", purpose="chat"
    )
    assert small["healthy"] is True
    assert small["parameter_size"] == "3B"
    assert "3B" in small["model_warning"]

    # Missing model -> missing_model with suggested chat alternatives, NO ollama pull command
    missing = readiness.model_metadata(raw_provider, base_url, "Qwen/Qwen2.5-32B-Instruct", api_key="", purpose="chat")
    assert missing["state"] == "missing_model"
    assert missing["healthy"] is False
    assert "install_command" not in missing
    assert missing["suggested_models"] == ["Qwen/Qwen2.5-14B-Instruct", "meta-llama/Llama-3.2-3B-Instruct"]


@pytest.mark.parametrize(
    "raw_provider,expected_provider,base_url,model",
    [
        ("vllm", "vllm", "http://127.0.0.1:8000/v1", "Qwen/Qwen2.5-14B-Instruct"),
        ("llamacpp", "llamacpp", "http://127.0.0.1:8080/v1", "qwen2.5-14b-q4.gguf"),
        ("llama.cpp", "llamacpp", "http://127.0.0.1:8080/v1", "qwen2.5-14b-q4.gguf"),
        ("llama-cpp", "llamacpp", "http://127.0.0.1:8080/v1", "qwen2.5-14b-q4.gguf"),
        ("llama_cpp", "llamacpp", "http://127.0.0.1:8080/v1", "qwen2.5-14b-q4.gguf"),
        ("llama-server", "llamacpp", "http://127.0.0.1:8080/v1", "qwen2.5-14b-q4.gguf"),
    ],
)
def test_keyless_vllm_and_llamacpp_across_config_client_execution_and_oasis(
    pr67_app, monkeypatch, raw_provider, expected_provider, base_url, model
):
    _app, client = pr67_app
    assert normalize_provider_name(raw_provider) == expected_provider
    assert expected_provider in LOCAL_OPEN_PROVIDERS

    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", raw_provider)
    monkeypatch.setattr(Config, "LLM_BASE_URL", base_url)
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", model)
    monkeypatch.setattr(Config, "LLM_API_KEY", "")
    monkeypatch.setattr(Config, "GRAPH_BACKEND", "sqlite")

    # 1. Config.validate() passes keyless
    assert Config.validate() == []

    # 2. LLMClient uses provider sentinel key
    llm_client = LLMClient()
    assert llm_client.api_key == expected_provider

    # 3. /api/execution/configuration reports normalized provider & configured=True
    cfg = client.get("/api/execution/configuration").json["data"]
    assert cfg["provider"] == expected_provider
    assert cfg["model"] == model
    assert cfg["configured"] is True

    # 4. OASIS resolve_oasis_llm_config works keyless
    for var in ("LLM_API_KEY", "OPENAI_API_KEY", "LLM_BOOST_API_KEY", "LLM_TRANSPORT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LLM_DEFAULT_PROVIDER", raw_provider)
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("LLM_MODEL_NAME", model)

    oasis_cfg = resolve_oasis_llm_config({})
    assert oasis_cfg.provider == expected_provider
    assert oasis_cfg.transport == "openai_compatible"
    assert oasis_cfg.api_key == expected_provider
    assert oasis_cfg.model == model

    # 5. Step 2 Prepare helpers (SimulationConfigGenerator + OasisProfileGenerator) work keyless
    from app.services.oasis_profile_generator import OasisProfileGenerator
    from app.services.simulation_config_generator import SimulationConfigGenerator

    cfg_gen = SimulationConfigGenerator()
    assert cfg_gen.client.api_key == expected_provider

    captured = []

    def fake_chat(self, *, messages, temperature=0.7, max_tokens=2000, response_format=None):
        captured.append(self.api_key)
        return json.dumps({
            "bio": "Grounded stakeholder",
            "persona": "Transit riders weigh commute speed against daily toll costs.",
            "age": 30,
            "gender": "other",
            "mbti": "ISTJ",
            "country": "US",
            "profession": "Commuter Association",
            "interested_topics": ["Transit"],
        })

    def fake_chat_json(self, *, messages, temperature=0.7, max_tokens=2000):
        captured.append(self.api_key)
        return {
            "profiles": [
                {
                    "entity_index": 0,
                    "name": "Transit Riders",
                    "bio": "Grounded stakeholder",
                    "persona": "Transit riders weigh commute speed against daily toll costs.",
                    "age": 30,
                    "gender": "other",
                }
            ],
        }

    monkeypatch.setattr(LLMClient, "chat", fake_chat)
    monkeypatch.setattr(LLMClient, "chat_json", fake_chat_json)

    # Single-entity profile path
    single_gen = OasisProfileGenerator()
    single_res = single_gen._generate_profile_with_llm(
        entity_name="Transit Riders",
        entity_type="Group",
        entity_summary="Daily rail and bus commuters.",
        entity_attributes={},
        context="City congestion pricing review",
    )
    assert single_gen.client is not None
    assert single_gen.client.api_key == expected_provider
    assert single_res["bio"] == "Grounded stakeholder"

    # Batched profile chunk path
    batch_gen = OasisProfileGenerator()
    batch_res = batch_gen._generate_profiles_chunk_with_llm(
        chunk_specs=[
            {
                "entity_index": 0,
                "name": "Transit Riders",
                "entity_type": "Group",
                "is_individual": False,
                "role": "stakeholder",
                "stance_info": {"stance": "support", "rationale": "Faster buses"},
                "summary": "Daily rail and bus commuters.",
                "context": "City congestion pricing review",
            }
        ]
    )
    assert batch_gen.client is not None
    assert batch_gen.client.api_key == expected_provider
    assert 0 in batch_res
    assert captured == [expected_provider, expected_provider]


# ============== 3. Safe Local Model Switcher ==============


def test_select_local_model_happy_path_and_validation_guards(pr67_app, monkeypatch):
    app, client = pr67_app

    # Mock Ollama server serving two chat models
    ollama_models = {
        "models": [
            {"name": "qwen2.5:14b", "details": {"parameter_size": "14.8B"}},
            {"name": "llama3.1:8b", "details": {"parameter_size": "8.0B"}},
        ]
    }
    monkeypatch.setattr(readiness.requests, "get", lambda *a, **k: FakeHTTPResponse(ollama_models))

    # 1. GET /api/status marks local_selectable=True for local provider with installed models
    status_resp = client.get("/api/status")
    assert status_resp.status_code == 200
    assert status_resp.json["data"]["llm"]["local_selectable"] is True

    # 2. Switch to an installed model -> 200, updates Config, os.environ, and /api/execution/configuration
    switch_resp = client.post("/api/status/select-local-model", json={"model": "llama3.1:8b"})
    assert switch_resp.status_code == 200
    body = switch_resp.json["data"]
    assert body["provider"] == "ollama"
    assert body["model"] == "llama3.1:8b"
    assert body["llm"]["healthy"] is True
    assert body["llm"]["model"] == "llama3.1:8b"
    assert body["llm"]["local_selectable"] is True
    assert Config.LLM_MODEL_NAME == "llama3.1:8b"
    assert os.environ["LLM_MODEL_NAME"] == "llama3.1:8b"

    exec_cfg = client.get("/api/execution/configuration").json["data"]
    assert exec_cfg["model"] == "llama3.1:8b"

    # 3. Rejects un-installed model and non-string values with 400 model_not_installed
    bad_model = client.post("/api/status/select-local-model", json={"model": "uninstalled:70b"})
    assert bad_model.status_code == 400
    assert bad_model.json["error"] == "model_not_installed"
    assert Config.LLM_MODEL_NAME == "llama3.1:8b"

    non_str = client.post("/api/status/select-local-model", json={"model": 12345})
    assert non_str.status_code == 400
    assert non_str.json["error"] == "model_not_installed"

    # 4. Rejects hosted provider with 400 local_provider_required & marks local_selectable=False
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "openai")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(Config, "LLM_API_KEY", "sk-test")
    monkeypatch.setattr(
        readiness.requests,
        "get",
        lambda *a, **k: FakeHTTPResponse({"data": [{"id": "llama3.1:8b"}]}),
    )
    hosted_status = client.get("/api/status").json["data"]
    assert hosted_status["llm"]["local_selectable"] is False

    hosted_switch = client.post("/api/status/select-local-model", json={"model": "llama3.1:8b"})
    assert hosted_switch.status_code == 400
    assert hosted_switch.json["error"] == "local_provider_required"

    # 5. Enforces admin role in OIDC mode (403 for non-admin, 200 for admin)
    monkeypatch.setattr(Config, "LLM_DEFAULT_PROVIDER", "vllm")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setattr(Config, "LLM_MODEL_NAME", "Qwen/Qwen2.5-14B-Instruct")
    monkeypatch.setattr(Config, "LLM_API_KEY", "")
    monkeypatch.setattr(Config, "AUTH_MODE", "oidc")
    app.config["AUTH_MODE"] = "oidc"
    monkeypatch.setattr(
        readiness.requests,
        "get",
        lambda *a, **k: FakeHTTPResponse(
            {"data": [{"id": "Qwen/Qwen2.5-14B-Instruct"}, {"id": "Qwen/Qwen2.5-32B-Instruct"}]}
        ),
    )

    app.config["TEST_AUTH_USER"] = {"id": "tester_1", "role": "tester"}

    tester_status = client.get("/api/status").json["data"]
    assert tester_status["llm"]["local_selectable"] is False

    denied = client.post(
        "/api/status/select-local-model",
        json={"model": "Qwen/Qwen2.5-32B-Instruct"},
    )
    assert denied.status_code == 403
    assert denied.json["error"] == "administrator_required"
    assert Config.LLM_MODEL_NAME == "Qwen/Qwen2.5-14B-Instruct"

    # Admin succeeds in OIDC mode
    app.config["TEST_AUTH_USER"] = {"id": "admin_1", "role": "admin"}
    admin_status = client.get("/api/status").json["data"]
    assert admin_status["llm"]["local_selectable"] is True

    allowed = client.post(
        "/api/status/select-local-model",
        json={"model": "Qwen/Qwen2.5-32B-Instruct"},
    )
    assert allowed.status_code == 200
    assert allowed.json["data"]["provider"] == "vllm"
    assert allowed.json["data"]["model"] == "Qwen/Qwen2.5-32B-Instruct"
    assert Config.LLM_MODEL_NAME == "Qwen/Qwen2.5-32B-Instruct"


def test_select_local_model_bypasses_stale_cache(pr67_app, monkeypatch):
    _app, client = pr67_app

    # Populate cache with an initial list containing only qwen2.5:14b
    served = {"models": [{"name": "qwen2.5:14b", "details": {"parameter_size": "14.8B"}}]}
    monkeypatch.setattr(readiness.requests, "get", lambda *a, **k: FakeHTTPResponse(served))
    first = client.get("/api/status").json["data"]
    assert first["llm"]["installed_models"] == ["qwen2.5:14b"]

    # Operator installs qwen2.5:32b externally; switcher must bypass stale cache and accept it
    served["models"].append({"name": "qwen2.5:32b", "details": {"parameter_size": "32.8B"}})
    resp = client.post("/api/status/select-local-model", json={"model": "qwen2.5:32b"})
    assert resp.status_code == 200
    assert resp.json["data"]["model"] == "qwen2.5:32b"
    assert resp.json["data"]["llm"]["parameter_size"] == "32.8B"
    assert Config.LLM_MODEL_NAME == "qwen2.5:32b"


def test_select_local_model_blocks_switch_while_workflow_request_in_flight(pr67_app, monkeypatch):
    app, client = pr67_app

    served = {
        "models": [
            {"name": "qwen2.5:14b", "details": {"parameter_size": "14.8B"}},
            {"name": "llama3.1:8b", "details": {"parameter_size": "8.0B"}},
        ]
    }
    monkeypatch.setattr(readiness.requests, "get", lambda *a, **k: FakeHTTPResponse(served))

    # Authorize a workflow and admit one unfinished in-flight request
    auth_resp = client.post(
        "/api/execution/authorize",
        json={
            "confirmed": True,
            "provider": "ollama",
            "model": "qwen2.5:14b",
            "input_description": "In-flight model switch guard test",
            "max_requests": 10,
            "max_seconds": 300,
            "request_key": "req_key_inflight_guard",
        },
    )
    assert auth_resp.status_code == 201
    wf = auth_resp.json["data"]
    ledger = app.extensions["workflow_ledger"]
    ticket = ledger.admit(
        wf["workflow_id"],
        wf["epoch"],
        stage="ontology",
        model="qwen2.5:14b",
        base_url=Config.LLM_BASE_URL,
    )

    # Switching to a different model while a request is in flight must fail with 409
    blocked = client.post("/api/status/select-local-model", json={"model": "llama3.1:8b"})
    assert blocked.status_code == 409
    assert blocked.json["error"] == "active_workflow_in_flight"
    assert Config.LLM_MODEL_NAME == "qwen2.5:14b"

    # Re-selecting the already active model remains allowed
    same = client.post("/api/status/select-local-model", json={"model": "qwen2.5:14b"})
    assert same.status_code == 200

    # Once the in-flight request completes, switching succeeds cleanly
    ledger.finish(ticket, status="succeeded")
    allowed = client.post("/api/status/select-local-model", json={"model": "llama3.1:8b"})
    assert allowed.status_code == 200
    assert allowed.json["data"]["model"] == "llama3.1:8b"
    assert Config.LLM_MODEL_NAME == "llama3.1:8b"


# ============== 4. Benchmark Scorecard Markdown & CLI ==============


def test_render_benchmark_scorecard_markdown_suite_and_single_pack(tmp_path):
    suite = run_all_benchmark_packs(work_dir=str(tmp_path / "suite"))
    md = render_benchmark_scorecard_markdown(
        suite,
        provider="ollama",
        model="qwen2.5:14b",
        graph_backend="sqlite",
    )
    assert "# CrowdLens Benchmark Scorecard" in md
    assert "**Provider:** `ollama`" in md
    assert "**Model:** `qwen2.5:14b`" in md
    assert "**Graph Backend:** `sqlite`" in md
    assert "| Pack ID | Domain | Arena | Stance Accuracy | Radar Score | Grounding Rate | Wall Time | Status |" in md
    for pack_id in (
        "saas_pricing_shock",
        "oss_license_change",
        "product_recall_crisis",
        "legal_motion_risk",
        "regulatory_compliance_shift",
    ):
        assert f"`{pack_id}`" in md
    assert "## Overall Summary" in md
    assert "**Packs Passed:** 5/5" in md

    single = run_benchmark_pack("legal_motion_risk", work_dir=str(tmp_path / "single"))
    single_md = render_benchmark_scorecard_markdown(single)
    assert "`legal_motion_risk`" in single_md
    assert "**Packs Passed:** 1/1" in single_md


def test_cli_benchmark_scorecard_and_format_flags(tmp_path, capsys):
    # 1. `crowdlens benchmark run all --scorecard -o <tmp.md>`
    md_out = tmp_path / "scorecard.md"
    rc = cli.main(["benchmark", "run", "all", "--scorecard", "-o", str(md_out)])
    assert rc == 0
    stdout = capsys.readouterr().out
    assert "# CrowdLens Benchmark Scorecard" in stdout
    assert "`saas_pricing_shock`" in stdout
    assert md_out.is_file()
    file_text = md_out.read_text(encoding="utf-8")
    assert file_text == stdout
    assert not file_text.lstrip().startswith("{")

    # 2. `--format markdown` with single pack and non-.md output file still writes Markdown
    txt_out = tmp_path / "single_scorecard.txt"
    rc_md = cli.main(["benchmark", "run", "--pack", "saas_pricing_shock", "--format", "markdown", "-o", str(txt_out)])
    assert rc_md == 0
    md_stdout = capsys.readouterr().out
    assert "`saas_pricing_shock`" in md_stdout
    assert "**Packs Passed:** 1/1" in md_stdout
    assert txt_out.read_text(encoding="utf-8") == md_stdout

    # 3. `.md` output extension writes Markdown cleanly even with default text stdout
    auto_md = tmp_path / "auto.md"
    rc_auto = cli.main(["benchmark", "run", "legal_motion_risk", "-o", str(auto_md)])
    assert rc_auto == 0
    text_stdout = capsys.readouterr().out
    assert "CrowdLens Benchmark Pack:" in text_stdout
    assert "# CrowdLens Benchmark Scorecard" in auto_md.read_text(encoding="utf-8")

    # 4. `--json` remains 100% backward compatible and writes JSON
    json_out = tmp_path / "scorecard.json"
    rc_json = cli.main(["benchmark", "run", "--pack", "legal_motion_risk", "--json", "-o", str(json_out)])
    assert rc_json == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["pack_id"] == "legal_motion_risk"
    assert json.loads(json_out.read_text(encoding="utf-8"))["pack_id"] == "legal_motion_risk"
