"""Unit tests for Venice AI provider integration across config, readiness, client, fallback, OASIS, and estimator."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.config import Config, VENICE_DEFAULT_BASE_URL, normalize_provider_name
from app.services import readiness
from app.services.runtime_estimator import estimate_workflow_runtime
from app.utils import llm_client as llm_client_mod
from app.utils.llm_client import LLMClient
from app.utils.llm_fallback import fallback_settings
from scripts.llm_provider_adapter import CountedOpenAIModel, resolve_oasis_llm_config


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._body = json.dumps(payload).encode("utf-8")
        self.status_code = status_code

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i : i + chunk_size]


def test_venice_provider_aliases_and_runtime_estimator():
    assert normalize_provider_name("venice") == "venice"
    assert normalize_provider_name("Venice-AI") == "venice"
    assert normalize_provider_name("venice.ai") == "venice"
    assert VENICE_DEFAULT_BASE_URL == "https://api.venice.ai/api/v1"

    est = estimate_workflow_runtime(
        {"mode": "fast", "agents": 5, "rounds": 2, "file_bytes": 2400},
        provider="venice-ai",
        model="deepseek-v4-1-flash-1017-uncensored",
        base_url=VENICE_DEFAULT_BASE_URL,
    )
    assert est["provider"] == "venice"
    assert est["runtime_tier"] == "hosted_api"


def test_venice_readiness_probes_models_endpoint(monkeypatch):
    monkeypatch.setattr(readiness, "MODEL_CACHE", readiness.ProbeCache())
    seen = []

    def fake_get(url, **kwargs):
        seen.append((url, kwargs))
        return _FakeResponse(
            {
                "object": "list",
                "data": [
                    {"id": "deepseek-v4-1-flash-1017-uncensored"},
                    {"id": "deepseek-v4-pro"},
                ],
            }
        )

    monkeypatch.setattr(readiness.requests, "get", fake_get)

    ok = readiness.model_metadata(
        "venice-ai",
        "https://api.venice.ai/api/v1",
        "deepseek-v4-1-flash-1017-uncensored",
        api_key="vk-test",
        purpose="chat",
    )
    assert ok["provider"] == "venice"
    assert ok["state"] == "reachable"
    assert ok["healthy"] is True
    assert ok["model_available"] is True
    assert seen[0][0] == "https://api.venice.ai/api/v1/models"
    assert seen[0][1]["headers"] == {"Authorization": "Bearer vk-test"}

    missing = readiness.model_metadata(
        "venice",
        "https://api.venice.ai/api/v1",
        "nonexistent-model",
        api_key="vk-test",
        purpose="chat",
    )
    assert missing["state"] == "missing_model"
    assert missing["healthy"] is False


def test_llm_client_attaches_venice_parameters(monkeypatch):
    monkeypatch.setattr(Config, "VENICE_INCLUDE_SYSTEM_PROMPT", False)
    monkeypatch.setattr(Config, "VENICE_DISABLE_THINKING", True)

    captured = []

    def fake_create_completion(client, **kwargs):
        captured.append(kwargs)
        return SimpleNamespace(
            model=kwargs["model"],
            usage=SimpleNamespace(model_dump=lambda: {"prompt_tokens": 10, "completion_tokens": 5}),
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(content='{"ok": true}'),
                )
            ],
        )

    monkeypatch.setattr(llm_client_mod, "create_chat_completion", fake_create_completion)

    client = LLMClient(
        api_key="vk-test",
        base_url="https://api.venice.ai/api/v1",
        model="deepseek-v4-1-flash-1017-uncensored",
        fallback=False,
    )
    assert client._is_venice() is True

    # Default call and callers passing reasoning_effort='low' both keep disable_thinking=True
    # when VENICE_DISABLE_THINKING is enabled (prevents Venice defaultReasoningEffort='high' stalls)
    out = client.chat([{"role": "user", "content": "hi"}])
    assert out == '{"ok": true}'
    assert captured[0]["extra_body"] == {
        "venice_parameters": {
            "include_venice_system_prompt": False,
            "strip_thinking_response": True,
            "disable_thinking": True,
        }
    }

    client.chat([{"role": "user", "content": "report section"}], reasoning_effort="low")
    assert captured[1]["extra_body"] == {
        "venice_parameters": {
            "include_venice_system_prompt": False,
            "strip_thinking_response": True,
            "disable_thinking": True,
        }
    }

    # When operator disables VENICE_DISABLE_THINKING, forward explicit reasoning_effort='low'
    monkeypatch.setattr(Config, "VENICE_DISABLE_THINKING", False)
    client.chat([{"role": "user", "content": "reason"}], reasoning_effort="low")
    assert captured[2]["extra_body"] == {
        "venice_parameters": {
            "include_venice_system_prompt": False,
            "strip_thinking_response": True,
        },
        "reasoning_effort": "low",
    }


def test_venice_fallback_and_oasis_adapter(monkeypatch):
    # 1. Fallback settings
    monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "venice-ai")
    monkeypatch.setenv("LLM_FALLBACK_API_KEY", "vk-backup")
    monkeypatch.setenv("LLM_FALLBACK_BASE_URL", "https://api.venice.ai/api/v1")
    monkeypatch.setenv("LLM_FALLBACK_MODEL_NAME", "deepseek-v4-1-flash-1017-uncensored")
    monkeypatch.setenv("LLM_FALLBACK_REASONING", "off")

    fb = fallback_settings()
    assert fb is not None
    assert fb["provider"] == "venice"
    assert fb["extra_body"]["venice_parameters"]["include_venice_system_prompt"] is False
    assert fb["extra_body"]["venice_parameters"]["disable_thinking"] is True

    # LLM_FALLBACK_REASONING=on explicitly overrides disable_thinking=False so merge enables reasoning
    monkeypatch.setenv("VENICE_DISABLE_THINKING", "true")
    monkeypatch.setenv("LLM_FALLBACK_REASONING", "on")
    fb_on = fallback_settings()
    assert fb_on is not None
    assert fb_on["extra_body"]["venice_parameters"]["disable_thinking"] is False

    # 2. OASIS adapter prefers VENICE_API_KEY/VENICE_BASE_URL over unrelated OPENAI_* fallback vars
    for var in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_TRANSPORT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-unrelated-openai")
    monkeypatch.setenv("OPENAI_API_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_DEFAULT_PROVIDER", "venice")
    monkeypatch.setenv("VENICE_API_KEY", "vk-oasis")
    monkeypatch.setenv("LLM_MODEL_NAME", "deepseek-v4-1-flash-1017-uncensored")

    cfg = resolve_oasis_llm_config({})
    assert cfg.provider == "venice"
    assert cfg.transport == "openai_compatible"
    assert cfg.api_key == "vk-oasis"
    assert cfg.base_url == "https://api.venice.ai/api/v1"
    assert cfg.model == "deepseek-v4-1-flash-1017-uncensored"

    # Explicit LLM_API_KEY still takes precedence over VENICE_API_KEY
    monkeypatch.setenv("LLM_API_KEY", "vk-explicit")
    assert resolve_oasis_llm_config({}).api_key == "vk-explicit"

    # 3. CountedOpenAIModel injects venice_parameters cleanly
    model = CountedOpenAIModel(
        model_type=cfg.model,
        api_key=cfg.api_key,
        url=cfg.base_url,
    )
    body = model._build_request_body(
        [{"role": "user", "content": "post update"}],
        response_format=None,
        tools=None,
    )
    assert body["venice_parameters"] == {
        "include_venice_system_prompt": False,
        "strip_thinking_response": True,
        "disable_thinking": True,
    }
