import pytest
from openai.types.chat import ChatCompletion

from scripts.llm_provider_adapter import (
    AnthropicMessagesModel,
    OasisLLMConfig,
    create_oasis_model,
    resolve_oasis_llm_config,
)
from app.utils.llm_client import EmptyLLMResponseError


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


@pytest.mark.parametrize('text,expected', [(']<]minimax[>[Answer.[e~[', 'Answer.'),
    (']<]minimax[>[', None)])
def test_simulation_transport_cleans_provider_framing(monkeypatch, text, expected):
    monkeypatch.setattr('scripts.llm_provider_adapter.requests.post', lambda *a, **kw:
        FakeResponse({'model': 'MiniMax-M3.1-Flash', 'content': [{'type': 'text', 'text': text}]}))
    model = AnthropicMessagesModel(model_type='MiniMax-M3.1-Flash', api_key='test',
                                   url='https://api.minimax.io/anthropic')
    if expected is None:
        with pytest.raises(EmptyLLMResponseError):
            model.run([{'role': 'user', 'content': 'Synthetic question'}])
    else:
        assert model.run([{'role': 'user', 'content': 'Synthetic question'}]).choices[0].message.content == expected


@pytest.mark.parametrize("model_name", ["MiniMax-M2.7", "MiniMax-M3", "MiniMax-M3.1-Flash-Preview", "MiniMax-M3.1-Flash"])
def test_resolve_config_detects_anthropic_compatible_minimax(monkeypatch, model_name):
    monkeypatch.setenv("LLM_DEFAULT_PROVIDER", "minimax")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.minimax.io/anthropic")
    monkeypatch.setenv("LLM_MODEL_NAME", model_name)

    config = resolve_oasis_llm_config({})

    assert config.provider == "minimax"
    assert config.transport == "anthropic_messages"
    assert config.api_key == "test-key"
    assert config.base_url == "https://api.minimax.io/anthropic"
    assert config.model == model_name


@pytest.mark.parametrize("model_name", ["MiniMax-M2.7", "MiniMax-M3", "MiniMax-M3.1-Flash-Preview", "MiniMax-M3.1-Flash"])
def test_anthropic_messages_model_posts_messages_and_returns_chat_completion(
    monkeypatch, model_name,
):
    captured = {}

    def fake_post(url, headers, json, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        captured["timeout"] = timeout
        return FakeResponse(
            {
                "id": "msg_test",
                "model": model_name,
                "usage": {"input_tokens": 8, "output_tokens": 2},
                "content": [
                    {"type": "thinking", "thinking": "internal"},
                    {"type": "text", "text": "Interview answer."},
                ],
            }
        )

    monkeypatch.setattr(
        "scripts.llm_provider_adapter.requests.post",
        fake_post,
    )

    model = AnthropicMessagesModel(
        model_type=model_name,
        api_key="test-key",
        url="https://api.minimax.io/anthropic",
        timeout=12,
    )

    result = model.run(
        [
            {"role": "system", "content": "You are a legal agent."},
            {"role": "user", "content": "What is your position?"},
        ]
    )

    if model_name.startswith("MiniMax-M3.1-Flash"):
        assert captured["json"]["max_tokens"] == 8192
        assert captured["json"]["output_config"] == {"effort": "low"}
    assert isinstance(result, ChatCompletion)
    assert result.choices[0].message.content == "Interview answer."
    assert captured["url"] == "https://api.minimax.io/anthropic/v1/messages"
    assert captured["headers"]["x-api-key"] == "test-key"
    assert captured["headers"]["anthropic-version"] == "2023-06-01"
    assert captured["json"]["model"] == model_name
    assert captured["json"]["system"] == "You are a legal agent."
    assert captured["json"]["messages"] == [
        {"role": "user", "content": "What is your position?"}
    ]
    assert captured["json"]["max_tokens"] == (8192 if model_name.startswith("MiniMax-M3.1-Flash") else 4096)

    if model_name.startswith("MiniMax-M3.1-Flash"):
        high_model = AnthropicMessagesModel(
            model_type=model_name,
            api_key="test-key",
            url="https://api.minimax.io/anthropic",
            timeout=12,
            reasoning_effort="high",
        )
        high_model.run([{"role": "user", "content": "Deep analysis?"}])
        assert captured["json"]["max_tokens"] == 32768
        assert captured["json"]["output_config"] == {"effort": "high"}


def test_create_oasis_model_routes_openai_compatible_to_camel_factory(
    monkeypatch,
):
    calls = {}

    def fake_create(**kwargs):
        calls.update(kwargs)
        return "camel-model"

    monkeypatch.setattr(
        "scripts.llm_provider_adapter.ModelFactory.create",
        fake_create,
    )

    config = OasisLLMConfig(
        provider="openai-compatible",
        transport="openai_compatible",
        api_key="test-key",
        base_url="http://ollama:11434/v1",
        model="qwen2.5:7b",
    )

    model = create_oasis_model(config)

    assert model == "camel-model"
    assert calls["api_key"] == "test-key"
    assert calls["url"] == "http://ollama:11434/v1"
    assert calls["model_type"] == "qwen2.5:7b"


def test_create_oasis_model_routes_anthropic_transport_to_adapter():
    config = OasisLLMConfig(
        provider="minimax",
        transport="anthropic_messages",
        api_key="test-key",
        base_url="https://api.minimax.io/anthropic",
        model="MiniMax-M2.7",
    )

    model = create_oasis_model(config)

    assert isinstance(model, AnthropicMessagesModel)
