"""Regression tests for GPT-5 compatibility, reasoning-model JSON hardening, and ontology error handling."""

from types import SimpleNamespace
import io
import pytest

from app.utils.llm_client import LLMClient, LLMResponseError
from app.services.ontology_generator import OntologyGenerator


class CompletionSequence:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class ProviderError(RuntimeError):
    def __init__(self, *, status_code, body, request_id=None):
        super().__init__(body.get("error", {}).get("message", "provider error"))
        self.status_code = status_code
        self.body = body
        self.request_id = request_id


def _response(content, *, finish_reason="stop", include_choice=True, model="test-model"):
    choices = []
    if include_choice:
        choices.append(
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content),
            )
        )
    return SimpleNamespace(choices=choices, model=model, usage=None)


def _client_for(sequence, *, model="compatible-model", base_url="https://api.example.test/v1"):
    client = object.__new__(LLMClient)
    client.api_key = "test-key"
    client.base_url = base_url
    client.model = model
    client.timeout = 30.0
    client._num_ctx = 8192
    client.client = SimpleNamespace(
        chat=SimpleNamespace(completions=sequence),
        with_options=lambda **kwargs: SimpleNamespace(
            chat=SimpleNamespace(completions=sequence)
        ),
    )
    return client


def test_gpt5_uses_max_completion_tokens_and_omits_temperature():
    seq = CompletionSequence(_response("Hello from GPT-5"))
    client = _client_for(seq, model="gpt-5-mini")

    result = client.chat([{"role": "user", "content": "Hi"}], temperature=0.4, max_tokens=512)

    assert result == "Hello from GPT-5"
    assert len(seq.calls) == 1
    assert seq.calls[0]["max_completion_tokens"] == 512
    assert "max_tokens" not in seq.calls[0]
    assert "temperature" not in seq.calls[0]


def test_legacy_openai_model_keeps_max_tokens_and_temperature():
    seq = CompletionSequence(_response("Hello from GPT-4o"))
    client = _client_for(seq, model="gpt-4o-mini")

    result = client.chat([{"role": "user", "content": "Hi"}], temperature=0.4, max_tokens=512)

    assert result == "Hello from GPT-4o"
    assert seq.calls[0]["max_tokens"] == 512
    assert seq.calls[0]["temperature"] == 0.4
    assert "max_completion_tokens" not in seq.calls[0]


def test_extracts_list_shaped_chat_completion_content():
    seq = CompletionSequence(
        _response([
            {"type": "text", "text": {"value": "Part 1 "}},
            {"type": "text", "text": "Part 2"},
        ])
    )
    client = _client_for(seq, model="gpt-5")

    assert client.chat([{"role": "user", "content": "Hi"}]) == "Part 1 Part 2"


def test_chat_json_retries_truncated_completion_without_token_cap():
    seq = CompletionSequence(
        _response('{"entity_types": [', finish_reason="length"),
        _response('{"entity_types": []}'),
    )
    client = _client_for(seq)

    result = client.chat_json(
        [{"role": "user", "content": "Return JSON"}],
        max_tokens=4096,
        max_attempts=2,
    )

    assert result == {"entity_types": []}
    assert len(seq.calls) == 2
    assert seq.calls[0]["max_tokens"] == 4096
    assert "max_tokens" not in seq.calls[1]


def test_chat_json_raises_safe_llm_response_error_on_truncation_without_leaking_text():
    seq = CompletionSequence(
        _response('{"secret": "PRIVATE_PAYLOAD', finish_reason="length"),
    )
    client = _client_for(seq)

    with pytest.raises(LLMResponseError) as exc:
        client.chat_json([{"role": "user", "content": "Return JSON"}], max_attempts=1)

    assert exc.value.finish_reason == "length"
    assert "PRIVATE_PAYLOAD" not in str(exc.value)


def test_chat_json_falls_back_when_provider_rejects_response_format():
    seq = CompletionSequence(
        ProviderError(
            status_code=400,
            body={"error": {"param": "response_format", "message": "response_format is not supported"}},
        ),
        _response('{"ok": true}'),
    )
    client = _client_for(seq)

    result = client.chat_json([{"role": "user", "content": "Return JSON"}], max_attempts=1)

    assert result == {"ok": True}
    assert len(seq.calls) == 2
    assert seq.calls[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in seq.calls[1]


def test_chat_json_accepts_trailing_prose_but_rejects_multiple_json_objects_and_arrays():
    seq = CompletionSequence(_response('{"ok": true}\nHere is your JSON object.'))
    assert _client_for(seq).chat_json([{"role": "user", "content": "Return JSON"}]) == {"ok": True}

    multi = CompletionSequence(_response('{"a": 1}\n{"b": 2}'))
    with pytest.raises(LLMResponseError):
        _client_for(multi).chat_json([{"role": "user", "content": "Return JSON"}])

    arr = CompletionSequence(_response('[1, 2, 3]'))
    with pytest.raises(LLMResponseError):
        _client_for(arr).chat_json([{"role": "user", "content": "Return JSON"}])


def test_chat_json_rejects_invalid_max_attempts():
    client = _client_for(CompletionSequence())
    with pytest.raises(ValueError, match="max_attempts"):
        client.chat_json([{"role": "user", "content": "Return JSON"}], max_attempts=0)


def test_ontology_generator_uses_uncapped_bounded_retry_chat_json():
    captured = {}

    class StubLLM:
        def chat_json(self, **kwargs):
            captured.update(kwargs)
            return {"entity_types": [], "edge_types": [], "analysis_summary": "ok"}

    gen = OntologyGenerator(llm_client=StubLLM())
    result = gen.generate(["Sample document"], "Explore reactions")

    assert captured["max_tokens"] is None
    assert captured["max_attempts"] == 2
    assert len(result["entity_types"]) == 2


def test_ontology_api_returns_502_and_persists_failed_project_on_llm_response_error(monkeypatch, tmp_path):
    from flask import Flask
    from app.api import graph_bp
    from app.config import Config
    from app.models.case import CaseManager
    from app.models.project import ProjectManager, ProjectStatus
    from app.api import graph as graph_api

    monkeypatch.setattr(Config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(ProjectManager, "PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setattr(ProjectManager, "_repository", None)
    monkeypatch.setattr(CaseManager, "CASES_DIR", str(tmp_path / "cases"))
    monkeypatch.setattr(CaseManager, "_repository", None)
    monkeypatch.setattr(
        graph_api.OntologyGenerator,
        "generate",
        lambda self, **kwargs: (_ for _ in ()).throw(
            LLMResponseError("LLM JSON output was truncated at the token limit", finish_reason="length")
        ),
    )

    app = Flask(__name__)
    app.register_blueprint(graph_bp, url_prefix="/api/graph")
    client = app.test_client()
    response = client.post(
        "/api/graph/ontology/generate",
        data={
            "simulation_requirement": "Explore reactions to a new product launch",
            "files": (io.BytesIO(b"A fictional crowdfunding product brief."), "brief.md"),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 502
    payload = response.get_json()
    assert payload["success"] is False
    assert "truncated" in payload["error"].lower()
    assert "traceback" not in payload
    project_id = payload["data"]["project_id"]
    saved = ProjectManager.get_project(project_id)
    assert saved is not None
    assert saved.status == ProjectStatus.FAILED
    assert saved.error == payload["error"]
