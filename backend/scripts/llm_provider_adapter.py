"""
Provider adapter for OASIS/CAMEL simulation models.

CAMEL's OpenAI backend only works with OpenAI-compatible chat-completions
endpoints. MiniMax and Kimi coding endpoints used by this app expose an
Anthropic Messages-compatible API, so OASIS needs a small model backend that
speaks that transport while still returning CAMEL/OpenAI-shaped responses.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Type
from urllib.parse import urlparse

import requests
from camel.models import BaseModelBackend, ModelFactory
from camel.types import ModelPlatformType, ModelType
from camel.utils import BaseTokenCounter, OpenAITokenCounter
from openai.types.chat import ChatCompletion
from openai.types.chat.chat_completion import Choice
from openai.types.chat.chat_completion_chunk import ChatCompletionChunk
from openai import AsyncStream, Stream
from pydantic import BaseModel
from app.config import LOCAL_OPEN_PROVIDERS, VENICE_DEFAULT_BASE_URL, normalize_provider_name
from app.services.workflow_execution import current_scope, transport_attempt, WorkflowHalt
from app.utils.model_limits import anthropic_output_settings
from app.utils.llm_text import clean_model_text
from app.utils.llm_client import EmptyLLMResponseError
from app.utils.openai_chat_compat import is_gpt5_family
from app.utils.llm_fallback import (fallback_settings, is_limit_error, mark_primary_limited, primary_limited,
                                   same_endpoint, usable_backup)


ANTHROPIC_COMPATIBLE_PROVIDERS = {"anthropic", "minimax", "kimi"}
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
_O_SERIES_RE = re.compile(r"^o\d+(?:[-_.]|$)")


@dataclass(frozen=True)
class OasisLLMConfig:
    provider: str
    transport: str
    api_key: str
    base_url: str
    model: str
    timeout: float = 180.0
    max_retries: int = 3


def _normalise_base_url(base_url: str, *, transport: str = "") -> str:
    base_url = (base_url or "").strip().rstrip("/")
    if base_url.endswith("/v1/messages"):
        base_url = base_url[: -len("/v1/messages")]
    elif base_url.endswith("/chat/completions"):
        base_url = base_url[: -len("/chat/completions")]
    lower = base_url.lower()
    is_anthropic_url = (
        transport == "anthropic_messages"
        or (not transport and ("anthropic" in lower or lower.endswith("/coding/v1")))
    )
    if is_anthropic_url and lower.endswith("/v1"):
        base_url = base_url[: -len("/v1")]
    return base_url.rstrip("/")


def _openai_chat_completions_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        base = DEFAULT_OPENAI_BASE_URL
    if base.endswith("/chat/completions"):
        return base
    parsed = urlparse(base)
    path = (parsed.path or "").rstrip("/")
    if not path:
        return f"{base}/v1/chat/completions"
    return f"{base}/chat/completions"


def _uses_max_completion_tokens(model: Optional[str]) -> bool:
    if not model:
        return False
    bare = str(model).strip().lower().split("/", 1)[-1]
    if is_gpt5_family(bare):
        return True
    return bool(_O_SERIES_RE.match(bare))


def _is_ollama_url(base_url: Optional[str]) -> bool:
    lower = (base_url or "").lower()
    return "11434" in lower or "ollama" in lower


def _is_venice_url(base_url: Optional[str]) -> bool:
    return "api.venice.ai" in (base_url or "").lower()


def _infer_provider(base_url: str, model: str) -> str:
    value = f"{base_url} {model}".lower()
    if "venice.ai" in value or "venice" in value:
        return "venice"
    if "minimax" in value:
        return "minimax"
    if "kimi" in value or "moonshot" in value:
        return "kimi"
    if "anthropic" in value or "claude" in value:
        return "anthropic"
    if "ollama" in value or "11434" in value:
        return "ollama"
    if "vllm" in value:
        return "vllm"
    if "llamacpp" in value or "llama.cpp" in value or "llama-cpp" in value or "llama-server" in value:
        return "llamacpp"
    return "openai-compatible"


def _infer_transport(provider: str, base_url: str) -> str:
    provider = (provider or "").lower()
    base_url = (base_url or "").lower().rstrip("/")

    explicit = os.environ.get("LLM_TRANSPORT", "").strip().lower()
    if explicit:
        return explicit

    if provider in ANTHROPIC_COMPATIBLE_PROVIDERS:
        return "anthropic_messages"
    if "anthropic" in base_url or base_url.endswith("/coding"):
        return "anthropic_messages"
    return "openai_compatible"


def resolve_oasis_llm_config(
    config: Dict[str, Any],
    *,
    use_boost: bool = False,
) -> OasisLLMConfig:
    """Resolve the configured model provider for an OASIS simulation."""
    boost_selected = False
    if use_boost and os.environ.get("LLM_BOOST_API_KEY"):
        boost_api_key = os.environ.get("LLM_BOOST_API_KEY", "")
        boost_base_url = os.environ.get("LLM_BOOST_BASE_URL", "")
        boost_model = (
            os.environ.get("LLM_BOOST_MODEL_NAME")
            or os.environ.get("LLM_MODEL_NAME", "")
            or config.get("llm_model", "gpt-4o-mini")
        )
        boost_provider = os.environ.get("LLM_BOOST_PROVIDER", "")
        boost_transport = os.environ.get("LLM_BOOST_TRANSPORT", "")
        raw_boost_base = _normalise_base_url(boost_base_url)
        resolved_boost_provider = normalize_provider_name(
            boost_provider or _infer_provider(raw_boost_base, boost_model)
        )
        resolved_boost_transport = (boost_transport or _infer_transport(resolved_boost_provider, raw_boost_base)).lower()
        norm_boost_base = _normalise_base_url(raw_boost_base, transport=resolved_boost_transport)
        auth_boost_base = (
            norm_boost_base
            or (DEFAULT_OPENAI_BASE_URL if resolved_boost_transport != "anthropic_messages" else "")
        )
        scope = current_scope()
        if (
            not scope
            or not scope.workflow_id
            or scope.ledger.authorizes(scope.workflow_id, boost_model, auth_boost_base)
        ):
            api_key = boost_api_key
            base_url = norm_boost_base
            model = boost_model
            provider = resolved_boost_provider
            transport = resolved_boost_transport
            boost_selected = True

    if not boost_selected:
        explicit_api_key = os.environ.get("LLM_API_KEY", "")
        explicit_base_url = os.environ.get("LLM_BASE_URL", "")
        model = (
            os.environ.get("LLM_MODEL_SIMULATION", "").strip()
            or os.environ.get("LLM_MODEL_NAME", "")
            or config.get("llm_model", "gpt-4o-mini")
        )
        scope = current_scope()
        if (
            os.environ.get("LLM_MODEL_SIMULATION", "").strip()
            and os.environ.get("LLM_MODEL_NAME", "").strip()
            and scope
            and scope.workflow_id
            and not scope.ledger.authorizes(scope.workflow_id, model, explicit_base_url or os.environ.get("VENICE_BASE_URL") or os.environ.get("OPENAI_API_BASE_URL") or config.get("llm_base_url", ""))
        ):
            model = os.environ.get("LLM_MODEL_NAME", "")
        provider = os.environ.get("LLM_DEFAULT_PROVIDER", "")
        transport = os.environ.get("LLM_TRANSPORT", "")
        prelim_base = (
            explicit_base_url
            or os.environ.get("OPENAI_API_BASE_URL")
            or config.get("llm_base_url", "")
        )
        raw_base = _normalise_base_url(prelim_base)
        provider = normalize_provider_name(provider or _infer_provider(raw_base, model))
        if provider == "venice":
            api_key = explicit_api_key or os.environ.get("VENICE_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
            raw_base = _normalise_base_url(
                explicit_base_url
                or os.environ.get("VENICE_BASE_URL")
                or VENICE_DEFAULT_BASE_URL
            )
        else:
            api_key = explicit_api_key or os.environ.get("OPENAI_API_KEY", "")
        transport = (transport or _infer_transport(provider, raw_base)).lower()
        base_url = _normalise_base_url(raw_base, transport=transport)

    if not (api_key or "").strip():
        if provider in LOCAL_OPEN_PROVIDERS:
            api_key = provider
        elif _is_ollama_url(base_url):
            api_key = "ollama"
    if not (api_key or "").strip():
        raise ValueError("Missing API key: set LLM_API_KEY or OPENAI_API_KEY")

    return OasisLLMConfig(
        provider=provider,
        transport=transport,
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout=float(os.environ.get("MODEL_TIMEOUT", "180")),
        max_retries=int(os.environ.get("LLM_MAX_RETRIES", "3")),
    )


def create_oasis_model_from_env(
    config: Dict[str, Any],
    *,
    use_boost: bool = False,
):
    return create_oasis_model(resolve_oasis_llm_config(config, use_boost=use_boost))


def create_oasis_model(config: OasisLLMConfig):
    """Create a CAMEL model backend for the configured provider transport."""
    if config.transport == "anthropic_messages":
        print(
            f"[{config.provider}] model={config.model}, "
            f"transport=anthropic_messages, base_url={config.base_url[:40]}..."
        )
        return AnthropicMessagesModel(
            model_type=config.model,
            api_key=config.api_key,
            url=config.base_url,
            timeout=config.timeout,
            max_retries=config.max_retries,
        )

    from app.services import workflow_execution
    if not current_scope() and not workflow_execution._ALLOW_UNSCOPED:
        raise WorkflowHalt('authorization_required')
    if current_scope():
        return CountedOpenAIModel(model_type=config.model, api_key=config.api_key,
            url=config.base_url, timeout=config.timeout, max_retries=config.max_retries)

    print(
        f"[{config.provider}] model={config.model}, "
        f"transport=openai_compatible, base_url={config.base_url[:40]}..."
    )
    return ModelFactory.create(
        model_platform=ModelPlatformType.OPENAI_COMPATIBLE_MODEL,
        model_type=config.model,
        model_config_dict={},
        api_key=config.api_key,
        url=config.base_url or None,
        timeout=config.timeout,
        max_retries=config.max_retries,
    )


class AnthropicMessagesModel(BaseModelBackend):
    """CAMEL backend for Anthropic Messages-compatible providers."""

    _transport: str = "anthropic_messages"
    _default_base_url: str = ""

    def __init__(
        self,
        model_type: str,
        model_config_dict: Optional[Dict[str, Any]] = None,
        api_key: Optional[str] = None,
        url: Optional[str] = None,
        token_counter: Optional[BaseTokenCounter] = None,
        timeout: Optional[float] = None,
        max_retries: int = 3,
        reasoning_effort: Optional[str] = None,
        **_: Any,
    ) -> None:
        default_config = {
            "max_tokens": int(os.environ.get("LLM_MAX_TOKENS", "4096"))
        }
        default_config.update(model_config_dict or {})
        self._reasoning_effort = reasoning_effort
        raw_url = (url or "").strip() or self._default_base_url
        super().__init__(
            model_type=model_type,
            model_config_dict=default_config,
            api_key=api_key,
            url=_normalise_base_url(raw_url, transport=self._transport),
            token_counter=token_counter,
            timeout=timeout or 180,
            max_retries=max_retries,
        )
        if not self._api_key:
            raise ValueError("Anthropic Messages transport requires an API key")
        if not self._url:
            raise ValueError("Anthropic Messages transport requires a base URL")

    @property
    def token_counter(self) -> BaseTokenCounter:
        if not self._token_counter:
            self._token_counter = OpenAITokenCounter(ModelType.GPT_4O_MINI)
        return self._token_counter

    def _run(
        self,
        messages: List[Dict[str, Any]],
        response_format: Optional[Type[BaseModel]] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> ChatCompletion | Stream[ChatCompletionChunk]:
        backup = self._backup_model()
        if backup and primary_limited(str(self.model_type), self._url):
            return backup._run(messages, response_format, tools)
        try:
            body = self._build_request_body(messages, response_format, tools)
            data = self._post_messages(body, failover_on_limit=backup is not None)
            return self._to_chat_completion(data)
        except Exception as exc:
            if not backup or not is_limit_error(exc):
                raise
            print(f"[fallback] {self.model_type} is rate limited ({exc}); using {backup.model_type}")
            mark_primary_limited(str(self.model_type), self._url)
            return backup._run(messages, response_format, tools)

    def _backup_model(self):
        """The backup model for rate limits, or None when no backup is configured and authorized."""
        if getattr(self, '_is_backup', False):
            return None
        settings = fallback_settings()
        if (not settings or same_endpoint(settings['model'], settings['base_url'], str(self.model_type), self._url)
                or not usable_backup(settings)):
            return None
        if getattr(self, '_backup_cache', None) is None:
            self._backup_cache = CountedOpenAIModel(
                model_type=settings['model'], model_config_dict=dict(self.model_config_dict, **settings['extra_body']),
                api_key=settings['api_key'], url=settings['base_url'],
                timeout=self._timeout, max_retries=self._max_retries)
            self._backup_cache._is_backup = True
        return self._backup_cache

    async def _arun(
        self,
        messages: List[Dict[str, Any]],
        response_format: Optional[Type[BaseModel]] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> ChatCompletion | AsyncStream[ChatCompletionChunk]:
        return await asyncio.to_thread(
            self._run,
            messages,
            response_format,
            tools,
        )

    def _build_request_body(
        self,
        messages: List[Dict[str, Any]],
        response_format: Optional[Type[BaseModel]],
        tools: Optional[List[Dict[str, Any]]],
    ) -> Dict[str, Any]:
        system, chat_messages = self._convert_messages(messages)
        request_config = dict(self.model_config_dict)
        max_tokens = int(
            request_config.pop(
                "max_tokens",
                request_config.pop("max_completion_tokens", 4096),
            )
        )

        reasoning_effort = (
            request_config.pop("reasoning_effort", None)
            or getattr(self, "_reasoning_effort", None)
            or "low"
        )
        body: Dict[str, Any] = {
            "model": str(self.model_type),
            **anthropic_output_settings(self.model_type, max_tokens, effort=reasoning_effort),
            "messages": chat_messages,
        }
        if system:
            body["system"] = system
        if "temperature" in request_config:
            body["temperature"] = request_config["temperature"]
        if "top_p" in request_config:
            body["top_p"] = request_config["top_p"]
        if "stop" in request_config:
            body["stop_sequences"] = request_config["stop"]
        if response_format:
            body["system"] = (
                (body.get("system", "") + "\n\n")
                + "Return a response that satisfies the requested schema."
            ).strip()

        anthropic_tools = self._convert_tools(tools or [])
        if anthropic_tools:
            body["tools"] = anthropic_tools

        return body

    def _post_messages(self, body: Dict[str, Any], *, failover_on_limit=False) -> Dict[str, Any]:
        base = self._url.rstrip('/')
        openai_transport = isinstance(self, CountedOpenAIModel)
        if openai_transport:
            url = _openai_chat_completions_url(base)
        else:
            anthropic_base = base[:-3] if base.lower().endswith('/v1') else base
            url = f"{anthropic_base}/v1/messages"
        headers = {
            "x-api-key": str(self._api_key),
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        if openai_transport:
            headers = {'Authorization': 'Bearer ' + str(self._api_key), 'content-type': 'application/json'}

        last_error: Optional[Exception] = None
        for attempt in range(self._max_retries + 1):
            try:
                with transport_attempt(str(self.model_type), self._url, attempt + 1) as receipt:
                    response = requests.post(url, headers=headers, json=body, timeout=self._timeout)
                    receipt['http_status'] = getattr(response, 'status_code', 200)
                    response.raise_for_status()
                    data = response.json()
                    receipt['usage'] = data.get('usage')
                return data
            except requests.RequestException as exc:
                if failover_on_limit and is_limit_error(exc):
                    raise
                status = exc.response.status_code if exc.response is not None else None
                if status and status < 500 and status != 429:
                    raise
                last_error = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(min(2**attempt, 8))

        assert last_error is not None
        raise last_error

    @staticmethod
    def _append_chat_message(
        chat_messages: List[Dict[str, Any]],
        role: str,
        content: Any,
    ) -> None:
        if not content:
            return
        if chat_messages and chat_messages[-1]["role"] == role:
            existing = chat_messages[-1]["content"]
            if isinstance(existing, str) and isinstance(content, str):
                chat_messages[-1]["content"] = f"{existing}\n\n{content}"
                return
            existing_blocks = (
                [{"type": "text", "text": existing}] if isinstance(existing, str) else list(existing)
            )
            new_blocks = (
                [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
            )
            chat_messages[-1]["content"] = existing_blocks + new_blocks
        else:
            chat_messages.append({"role": role, "content": content})

    @staticmethod
    def _parse_tool_call_block(tool_call: Any, index: int) -> Optional[Dict[str, Any]]:
        if isinstance(tool_call, dict):
            tc_id = tool_call.get("id")
            fn = tool_call.get("function") if isinstance(tool_call.get("function"), dict) else tool_call
            name = fn.get("name")
            raw_args = fn.get("arguments")
            if raw_args is None and "input" in fn:
                raw_args = fn.get("input")
        else:
            tc_id = getattr(tool_call, "id", None)
            fn = getattr(tool_call, "function", None)
            name = getattr(fn, "name", None) if fn is not None else getattr(tool_call, "name", None)
            raw_args = getattr(fn, "arguments", None) if fn is not None else getattr(tool_call, "input", None)
        if not name:
            return None
        if isinstance(raw_args, dict):
            tool_input = raw_args
        elif isinstance(raw_args, str):
            stripped = raw_args.strip()
            if not stripped:
                tool_input = {}
            else:
                try:
                    parsed = json.loads(stripped)
                    tool_input = parsed if isinstance(parsed, dict) else {"value": parsed}
                except json.JSONDecodeError:
                    tool_input = {"raw": stripped}
        else:
            tool_input = {}
        return {
            "type": "tool_use",
            "id": str(tc_id or f"toolu_{index}"),
            "name": str(name),
            "input": tool_input,
        }

    def _convert_messages(
        self,
        messages: List[Dict[str, Any]],
    ) -> tuple[str, List[Dict[str, Any]]]:
        system_parts: List[str] = []
        chat_messages: List[Dict[str, Any]] = []

        for message in messages:
            role = str(message.get("role") or "user")
            content = self._content_to_text(message.get("content"))

            if role == "system":
                if content:
                    system_parts.append(content)
                continue

            if role == "assistant":
                raw_tool_calls = message.get("tool_calls") or []
                if raw_tool_calls:
                    blocks: List[Dict[str, Any]] = []
                    if content:
                        blocks.append({"type": "text", "text": content})
                    for idx, tc in enumerate(raw_tool_calls):
                        block = self._parse_tool_call_block(tc, idx)
                        if block is not None:
                            blocks.append(block)
                    if blocks:
                        self._append_chat_message(chat_messages, "assistant", blocks)
                    continue
                if content:
                    self._append_chat_message(chat_messages, "assistant", content)
                continue

            if role == "tool":
                tool_call_id = message.get("tool_call_id") or message.get("id")
                if tool_call_id:
                    block: Dict[str, Any] = {
                        "type": "tool_result",
                        "tool_use_id": str(tool_call_id),
                        "content": content,
                    }
                    if message.get("is_error"):
                        block["is_error"] = True
                    self._append_chat_message(chat_messages, "user", [block])
                elif content:
                    self._append_chat_message(chat_messages, "user", content)
                continue

            if content:
                self._append_chat_message(chat_messages, "user", content)

        if not chat_messages:
            chat_messages.append({"role": "user", "content": "Continue."})
        if chat_messages[0]["role"] == "assistant":
            chat_messages.insert(0, {"role": "user", "content": "Continue."})

        return "\n\n".join(system_parts), chat_messages

    @staticmethod
    def _content_to_text(content: Any) -> str:
        if content is None:
            return ""
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: List[str] = []
            for item in content:
                if isinstance(item, dict):
                    text = item.get("text") or item.get("content")
                    if text:
                        parts.append(str(text))
                else:
                    parts.append(str(item))
            return "\n".join(parts).strip()
        return str(content).strip()

    @staticmethod
    def _convert_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        converted: List[Dict[str, Any]] = []
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            function = tool.get("function") if tool.get("type") == "function" else tool
            name = function.get("name") if isinstance(function, dict) else None
            if not name:
                continue
            converted.append(
                {
                    "name": name,
                    "description": function.get("description", ""),
                    "input_schema": function.get(
                        "parameters",
                        {"type": "object", "properties": {}},
                    ),
                }
            )
        return converted

    def _to_chat_completion(self, data: Dict[str, Any]) -> ChatCompletion:
        text_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []

        for block in data.get("content", []):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and block.get("text"):
                text_parts.append(str(block["text"]))
            elif block.get("type") == "tool_use":
                tool_calls.append(
                    {
                        "id": block.get("id") or f"toolu_{len(tool_calls)}",
                        "type": "function",
                        "function": {
                            "name": block.get("name", ""),
                            "arguments": json.dumps(
                                block.get("input") or {},
                                ensure_ascii=False,
                            ),
                        },
                    }
                )

        content = clean_model_text("\n".join(text_parts))
        if not content and not tool_calls:
            raise EmptyLLMResponseError('Provider returned no usable text or tool call.')
        usage = data.get("usage") or {}
        prompt_tokens = usage.get("input_tokens", 0)
        completion_tokens = usage.get("output_tokens", 0)

        choice: Choice | Dict[str, Any] = {
            "index": 0,
            "message": {
                "role": "assistant",
                "content": content,
                "tool_calls": tool_calls or None,
            },
            "finish_reason": "tool_calls" if tool_calls else "stop",
        }

        return ChatCompletion.construct(
            id=data.get("id", f"anthropic-messages-{int(time.time())}"),
            choices=[choice],
            created=int(time.time()),
            model=data.get("model", str(self.model_type)),
            object="chat.completion",
            usage={
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        )


class CountedOpenAIModel(AnthropicMessagesModel):
    """OpenAI-compatible CAMEL backend with no hidden SDK transport attempts."""

    _transport: str = "openai_compatible"
    _default_base_url: str = DEFAULT_OPENAI_BASE_URL

    def _build_request_body(self, messages, response_format, tools):
        body = dict(self.model_config_dict, model=str(self.model_type), messages=messages)
        body.pop('stream', None)
        body.pop('reasoning_effort', None)
        if _uses_max_completion_tokens(str(self.model_type)):
            if 'max_tokens' in body:
                max_tok = body.pop('max_tokens')
                body.setdefault('max_completion_tokens', max_tok)
            body.pop('temperature', None)
        if _is_ollama_url(self._url):
            try:
                num_ctx = int(os.environ.get("OLLAMA_NUM_CTX", "8192"))
            except (TypeError, ValueError):
                num_ctx = 8192
            if num_ctx > 0:
                existing_options = body.get("options") if isinstance(body.get("options"), dict) else {}
                options = dict(existing_options)
                options.setdefault("num_ctx", num_ctx)
                body["options"] = options
        if _is_venice_url(self._url):
            existing_vp = body.get("venice_parameters") if isinstance(body.get("venice_parameters"), dict) else {}
            vp = {
                "include_venice_system_prompt": os.environ.get("VENICE_INCLUDE_SYSTEM_PROMPT", "false").lower() == "true",
                "strip_thinking_response": True,
            }
            if os.environ.get("VENICE_DISABLE_THINKING", "true").lower() == "true":
                vp["disable_thinking"] = True
            vp.update(existing_vp)
            body["venice_parameters"] = vp
        if tools:
            body['tools'] = tools
        if response_format:
            body['response_format'] = {'type': 'json_schema', 'json_schema': {
                'name': response_format.__name__, 'schema': response_format.model_json_schema()}}
        return body

    def _to_chat_completion(self, data):
        return ChatCompletion.model_validate(data)
