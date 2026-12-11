"""
LLM Client Wrapper
Unified OpenAI format API calls
Supports Ollama num_ctx parameter to prevent prompt truncation
"""

from .model_limits import anthropic_output_settings
from .llm_text import clean_model_text
from .openai_chat_compat import create_chat_completion, extract_chat_completion_text
from .llm_fallback import (fallback_settings, is_limit_error, mark_primary_limited, primary_limited,
                           same_endpoint, usable_backup)

import json
import os
import re
import threading
import time
from typing import Optional, Dict, Any, List
from openai import OpenAI
from openai import APIConnectionError, APITimeoutError, APIStatusError
import requests

from ..config import Config, LOCAL_OPEN_PROVIDERS, normalize_provider_name
from ..utils.logger import get_logger
from ..services.workflow_execution import transport_attempt


logger = get_logger('crowdlens.llm_client')


class LLMResponseError(ValueError):
    """A safe, structured error for unusable model responses."""

    def __init__(self, message: str, *, finish_reason: Optional[str] = None):
        super().__init__(message)
        self.finish_reason = finish_reason


class EmptyLLMResponseError(LLMResponseError):
    """Provider completed a request without usable answer text."""


def _is_response_format_unsupported(error: Exception) -> bool:
    """Detect an explicit provider rejection of JSON response_format."""
    if getattr(error, "status_code", None) not in {400, 422}:
        return False

    body = getattr(error, "body", None)
    if not isinstance(body, dict):
        return False

    details = body.get("error", body)
    if not isinstance(details, dict):
        return False

    param = str(details.get("param") or "").strip().lower()
    if param == "response_format" or param.startswith("response_format."):
        return True

    message = str(details.get("message") or "").lower()
    if "response_format" not in message:
        return False

    code = str(details.get("code") or "").lower()
    unsupported_codes = {
        "unsupported_parameter",
        "unsupported_value",
        "unknown_parameter",
        "invalid_parameter",
    }
    unsupported_phrases = (
        "not support",
        "unsupported",
        "unknown parameter",
        "unrecognized parameter",
    )
    return code in unsupported_codes or any(
        phrase in message for phrase in unsupported_phrases
    )


def _contains_additional_json_container(content: str) -> bool:
    """Return True when trailing text embeds another JSON object or array."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"[\[{]", content):
        try:
            value, _ = decoder.raw_decode(content[match.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(value, (dict, list)):
            return True
    return False


def _parse_json_object(
    raw_text: str,
    *,
    finish_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse a single top-level JSON object without inventing truncated JSON."""
    cleaned = raw_text.lstrip("\ufeff").strip()
    cleaned = re.sub(r'^```(?:json)?\s*\n?', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\n?```\s*$', '', cleaned)
    cleaned = cleaned.strip()

    if not cleaned:
        raise LLMResponseError(
            "LLM returned empty JSON content",
            finish_reason=finish_reason,
        )

    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as strict_error:
        decoder = json.JSONDecoder()
        leading_prose = False
        try:
            value, end = decoder.raw_decode(cleaned)
        except json.JSONDecodeError:
            idx = cleaned.find("{")
            if idx <= 0:
                raise LLMResponseError(
                    f"invalid_llm_json (line {strict_error.lineno}, column {strict_error.colno})",
                    finish_reason=finish_reason,
                ) from strict_error
            if _contains_additional_json_container(cleaned[:idx]):
                raise LLMResponseError(
                    "LLM returned multiple JSON values",
                    finish_reason=finish_reason,
                )
            try:
                value, rel_end = decoder.raw_decode(cleaned[idx:])
            except json.JSONDecodeError:
                raise LLMResponseError(
                    f"invalid_llm_json (line {strict_error.lineno}, column {strict_error.colno})",
                    finish_reason=finish_reason,
                ) from strict_error
            if not isinstance(value, dict):
                raise LLMResponseError(
                    "LLM JSON response must be a top-level JSON object",
                    finish_reason=finish_reason,
                )
            end = idx + rel_end
            leading_prose = True

        trailing = cleaned[end:].strip()
        if trailing:
            if _contains_additional_json_container(trailing):
                raise LLMResponseError(
                    "LLM returned multiple JSON values",
                    finish_reason=finish_reason,
                )
            logger.warning("Ignoring trailing prose after a complete LLM JSON object")
        if leading_prose:
            logger.warning("Ignoring leading prose before a complete LLM JSON object")

    if not isinstance(value, dict):
        raise LLMResponseError(
            "LLM JSON response must be a top-level JSON object",
            finish_reason=finish_reason,
        )

    return value


class LLMClient:
    """LLM Client"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 300.0,
        *,
        fallback: bool = True,
        task: Optional[str] = None,
    ):
        self.fallback = fallback
        self.task = task
        self._explicit_model = model
        self._backup_client = None
        self._thread_state = threading.local()
        self._usage_lock = threading.Lock()
        self._observed_models: List[tuple] = []
        self.api_key = api_key or Config.LLM_API_KEY
        self.base_url = base_url or Config.LLM_BASE_URL
        if model:
            self.model = model
        elif task:
            routed = Config.resolve_model_for_task(task)
            if routed != Config.LLM_MODEL_NAME:
                from ..services.workflow_execution import current_scope, scope_authorizes
                if current_scope() and not scope_authorizes(routed, self.base_url):
                    routed = Config.LLM_MODEL_NAME
            self.model = routed
        else:
            self.model = Config.LLM_MODEL_NAME
        self.timeout = timeout

        normalized_provider = normalize_provider_name(Config.LLM_DEFAULT_PROVIDER)
        is_configured_local = normalized_provider in LOCAL_OPEN_PROVIDERS and (
            base_url is None
            or (base_url or "").strip().rstrip("/") == (Config.LLM_BASE_URL or "").strip().rstrip("/")
        )
        if not (self.api_key or "").strip():
            if self._is_ollama():
                self.api_key = "ollama"
            elif is_configured_local:
                self.api_key = normalized_provider
            else:
                raise ValueError("LLM_API_KEY not configured")

        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=timeout,
            max_retries=0,
        )

        # Ollama context window size — prevents prompt truncation.
        # Read from env OLLAMA_NUM_CTX, default 8192 (Ollama default is only 2048).
        self._num_ctx = int(os.environ.get('OLLAMA_NUM_CTX', '8192'))

    @property
    def _last_finish_reason(self) -> Optional[str]:
        state = getattr(self, "_thread_state", None)
        return getattr(state, "last_finish_reason", None) if state is not None else None

    @_last_finish_reason.setter
    def _last_finish_reason(self, value: Optional[str]) -> None:
        state = getattr(self, "_thread_state", None)
        if state is None:
            state = threading.local()
            self._thread_state = state
        state.last_finish_reason = value

    def _is_ollama(self) -> bool:
        """Check if we're talking to an Ollama server."""
        return '11434' in (self.base_url or '')

    def _is_venice(self) -> bool:
        """Check if we're talking to the Venice AI OpenAI-compatible API."""
        return 'api.venice.ai' in (self.base_url or '').lower()

    def _venice_parameters(self, reasoning_effort: Optional[str] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "include_venice_system_prompt": bool(getattr(Config, "VENICE_INCLUDE_SYSTEM_PROMPT", False)),
            "strip_thinking_response": True,
        }
        effort = (reasoning_effort or "").strip().lower()
        if effort == "none" or getattr(Config, "VENICE_DISABLE_THINKING", True):
            params["disable_thinking"] = True
        return params

    def _effective_model(self) -> str:
        """Resolve the active model at call time so shared clients respect workflow scope."""
        task = getattr(self, "task", None)
        explicit = getattr(self, "_explicit_model", None)
        if task and not explicit:
            routed = Config.resolve_model_for_task(task)
            if routed != Config.LLM_MODEL_NAME:
                from ..services.workflow_execution import current_scope, scope_authorizes
                if current_scope() and not scope_authorizes(routed, self.base_url):
                    return Config.LLM_MODEL_NAME
            return routed
        return self.model

    def _record_used_model(self, base_url: str, model: str) -> None:
        """Record an actually executed (base_url, model) pair for accurate provenance."""
        clean_model = str(model or "").strip()
        clean_url = str(base_url or "").strip()
        if not clean_model:
            return
        lock = getattr(self, "_usage_lock", None)
        if lock is not None:
            with lock:
                self._observed_models.append((clean_url, clean_model))
        elif hasattr(self, "_observed_models"):
            self._observed_models.append((clean_url, clean_model))

    def reset_observed_models(self) -> None:
        lock = getattr(self, "_usage_lock", None)
        if lock is not None:
            with lock:
                self._observed_models.clear()
        elif hasattr(self, "_observed_models"):
            self._observed_models.clear()

    def observed_models(self) -> List[tuple]:
        """Return deduplicated (base_url, model) pairs observed across completed calls."""
        lock = getattr(self, "_usage_lock", None)
        if lock is not None:
            with lock:
                raw = list(self._observed_models)
        else:
            raw = list(getattr(self, "_observed_models", []))
        seen = set()
        ordered = []
        for pair in raw:
            if pair not in seen:
                seen.add(pair)
                ordered.append(pair)
        return ordered

    def _is_anthropic_compatible(self) -> bool:
        """Check if we're talking to an Anthropic Messages compatible endpoint."""
        return 'anthropic' in (self.base_url or '') or (self.base_url or '').rstrip('/').endswith('/coding')

    def _chat_anthropic(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: Optional[int] = 4096,
        *,
        request_timeout=None,
        request_max_retries=None,
        usage_callback=None,
        failover_on_limit=False,
        reasoning_effort: Optional[str] = None,
    ) -> str:
        """Send chat request to an Anthropic Messages compatible endpoint."""
        self._last_finish_reason = None
        system_messages = [m.get("content", "") for m in messages if m.get("role") == "system"]
        chat_messages: List[Dict[str, Any]] = []
        for m in messages:
            role = m.get("role", "user")
            if role == "system":
                continue
            content = m.get("content", "")
            if role == "user" and chat_messages and chat_messages[-1]["role"] == "user":
                prev = chat_messages[-1]["content"]
                if isinstance(prev, str) and isinstance(content, str):
                    chat_messages[-1]["content"] = f"{prev}\n\n{content}" if (prev and content) else (prev or content)
                else:
                    prev_blocks = prev if isinstance(prev, list) else ([{"type": "text", "text": str(prev)}] if prev else [])
                    next_blocks = content if isinstance(content, list) else ([{"type": "text", "text": str(content)}] if content else [])
                    chat_messages[-1]["content"] = prev_blocks + next_blocks
            else:
                chat_messages.append({"role": role, "content": content})

        effective_model = self._effective_model()
        effective_max_tokens = 4096 if max_tokens is None else max_tokens
        effort = reasoning_effort or "low"
        body: Dict[str, Any] = {
            "model": effective_model,
            **anthropic_output_settings(effective_model, effective_max_tokens, effort=effort),
            "messages": chat_messages,
        }
        if system_messages:
            body["system"] = "\n\n".join(system_messages)
        if temperature is not None:
            body["temperature"] = temperature

        base = (self.base_url or "").rstrip("/")
        if base.endswith("/v1/messages"):
            url = base
        else:
            if base.endswith("/v1"):
                base = base[:-3]
            url = f"{base}/v1/messages"
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        started = time.monotonic()
        try:
            response = self._post_anthropic_with_retry(url, headers, body,
                request_timeout=request_timeout, request_max_retries=request_max_retries,
                failover_on_limit=failover_on_limit)
            data = response.json()
        except Exception:
            if usage_callback:
                usage_callback('anthropic', effective_model, {}, (time.monotonic() - started) * 1000)
            raise
        resolved_model = data.get('model') or effective_model
        if usage_callback:
            usage_callback('anthropic', resolved_model, data.get('usage', {}),
                           (time.monotonic() - started) * 1000)

        stop_reason = data.get("stop_reason")
        self._last_finish_reason = stop_reason
        content_parts: List[str] = []
        for item in data.get("content", []):
            if not isinstance(item, dict):
                continue
            block_type = item.get("type")
            if block_type == "text" and item.get("text"):
                cleaned_text = clean_model_text(str(item["text"]))
                if cleaned_text:
                    content_parts.append(cleaned_text)
            elif block_type == "tool_use" and item.get("name"):
                tool_input = item.get("input")
                if isinstance(tool_input, str):
                    try:
                        parsed_input = json.loads(tool_input)
                        tool_input = parsed_input if isinstance(parsed_input, dict) else {}
                    except json.JSONDecodeError:
                        tool_input = {}
                elif not isinstance(tool_input, dict):
                    tool_input = {}
                payload = json.dumps(
                    {"name": str(item["name"]), "arguments": tool_input},
                    ensure_ascii=False,
                )
                content_parts.append(f"<tool_call>\n{payload}\n</tool_call>")
        content = "\n".join(content_parts).strip()
        if not content:
            # Keep diagnostics structural: never expose private prompts or thinking.
            block_types = sorted({str(item.get("type", "unknown")) for item in data.get("content", [])})
            raise EmptyLLMResponseError(
                "Anthropic-compatible LLM returned no text content "
                f"(stop_reason={stop_reason or 'unknown'}, "
                f"block_types={','.join(block_types) or 'none'}). "
                "Completed sections are preserved; retry the unfinished operation.",
                finish_reason=stop_reason,
            )
        self._record_used_model(self.base_url, resolved_model)
        return content

    def _post_anthropic_with_retry(
        self,
        url: str,
        headers: Dict[str, str],
        body: Dict[str, Any],
        *, request_timeout=None, request_max_retries=None, failover_on_limit=False,
    ) -> requests.Response:
        max_retries = int(os.environ.get("LLM_HTTP_MAX_RETRIES", "4")) if request_max_retries is None else request_max_retries
        base_delay = float(os.environ.get("LLM_HTTP_RETRY_BASE_SECONDS", "2"))
        max_delay = float(os.environ.get("LLM_HTTP_RETRY_MAX_SECONDS", "30"))
        last_error: Optional[Exception] = None

        for attempt in range(max_retries + 1):
            try:
                with transport_attempt(body.get("model") or self._effective_model(), self.base_url, attempt + 1) as receipt:
                    response = requests.post(
                        url, headers=headers, json=body,
                        timeout=self.timeout if request_timeout is None else request_timeout,
                    )
                    receipt['http_status'] = getattr(response, 'status_code', 200)
                    try:
                        receipt['usage'] = response.json().get('usage')
                    except ValueError:
                        pass
                    response.raise_for_status()
                return response
            except (
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
                requests.exceptions.HTTPError,
            ) as exc:
                if failover_on_limit and is_limit_error(exc):
                    raise
                if isinstance(exc, requests.exceptions.HTTPError):
                    status_code = exc.response.status_code if exc.response is not None else 0
                    if status_code and status_code < 500 and status_code != 429:
                        raise
                last_error = exc
                if attempt >= max_retries:
                    raise
                logger.warning(
                    "Anthropic-compatible LLM request failed (attempt %s/%s): %s",
                    attempt + 1,
                    max_retries + 1,
                    exc,
                )
                delay = min(max_delay, base_delay * (2 ** attempt))
                time.sleep(delay)

        raise last_error or RuntimeError("Anthropic-compatible LLM request failed")

    def _backup(self):
        """The backup client, or None when no backup is configured and authorized."""
        if not getattr(self, 'fallback', True):
            return None
        settings = fallback_settings()
        if (not settings or same_endpoint(settings['model'], settings['base_url'], self.model, self.base_url)
                or not usable_backup(settings)):
            return None
        if getattr(self, '_backup_client', None) is None:
            self._backup_client = LLMClient(api_key=settings['api_key'], base_url=settings['base_url'],
                                            model=settings['model'], timeout=self.timeout, fallback=False)
            self._backup_client.extra_body = settings['extra_body']
        return self._backup_client

    def chat(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: Optional[int] = 4096,
        response_format: Optional[Dict] = None,
        *,
        request_timeout=None,
        request_max_retries=None,
        usage_callback=None,
        reasoning_effort: Optional[str] = None,
    ) -> str:
        """Send a chat request; use the backup model when the main one is rate limited."""
        call = dict(messages=messages, temperature=temperature, max_tokens=max_tokens,
                    response_format=response_format, request_timeout=request_timeout,
                    request_max_retries=request_max_retries, usage_callback=usage_callback,
                    reasoning_effort=reasoning_effort)
        effective_model = self._effective_model()
        backup = self._backup()
        if backup and primary_limited(effective_model, self.base_url):
            result = backup.chat(**call)
            self._last_finish_reason = getattr(backup, "_last_finish_reason", None)
            for b_url, b_model in backup.observed_models() or [(backup.base_url, backup.model)]:
                self._record_used_model(b_url, b_model)
            return result
        try:
            return self._chat_once(**call, failover_on_limit=backup is not None)
        except Exception as exc:
            if not backup or not is_limit_error(exc):
                raise
            logger.warning("Main LLM %s is rate limited (%s); using backup %s", effective_model, exc, backup.model)
            mark_primary_limited(effective_model, self.base_url)
            result = backup.chat(**call)
            self._last_finish_reason = getattr(backup, "_last_finish_reason", None)
            for b_url, b_model in backup.observed_models() or [(backup.base_url, backup.model)]:
                self._record_used_model(b_url, b_model)
            return result

    def _chat_once(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.7,
        max_tokens: Optional[int] = 4096,
        response_format: Optional[Dict] = None,
        *,
        request_timeout=None,
        request_max_retries=None,
        usage_callback=None,
        failover_on_limit=False,
        reasoning_effort: Optional[str] = None,
    ) -> str:
        """
        Send chat request

        Args:
            messages: Message list
            temperature: Temperature parameter
            max_tokens: Max token count (None omits cap on OpenAI-compatible endpoints)
            response_format: Response format (e.g., JSON mode)

        Returns:
            Model response text
        """
        self._last_finish_reason = None
        if self._is_anthropic_compatible():
            return self._chat_anthropic(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                request_timeout=request_timeout,
                request_max_retries=request_max_retries,
                usage_callback=usage_callback,
                failover_on_limit=failover_on_limit,
                reasoning_effort=reasoning_effort,
            )

        extra_body = None
        # For Ollama: pass num_ctx via extra_body to prevent prompt truncation
        if self._is_ollama() and self._num_ctx:
            extra_body = {
                "options": {"num_ctx": self._num_ctx}
            }
        elif self._is_venice():
            venice_params = self._venice_parameters(reasoning_effort=reasoning_effort)
            extra_body = {"venice_parameters": venice_params}
            effort = (reasoning_effort or "").strip().lower()
            if effort and effort != "none" and not venice_params.get("disable_thinking"):
                extra_body["reasoning_effort"] = effort
        if getattr(self, 'extra_body', None):
            merged = dict(extra_body or {})
            for key, val in self.extra_body.items():
                if key == 'venice_parameters' and isinstance(val, dict) and isinstance(merged.get('venice_parameters'), dict):
                    merged['venice_parameters'] = {**merged['venice_parameters'], **val}
                else:
                    merged[key] = val
            extra_body = merged

        client = self.client
        overrides = {}
        if request_timeout is not None:
            overrides['timeout'] = request_timeout
        overrides['max_retries'] = 0
        if overrides:
            client = client.with_options(**overrides)
        effective_model = self._effective_model()
        started = time.monotonic()
        try:
            retries = request_max_retries if request_max_retries is not None else 2
            for attempt in range(retries + 1):
                try:
                    with transport_attempt(effective_model, self.base_url, attempt + 1) as receipt:
                        response = create_chat_completion(
                            client,
                            model=effective_model,
                            messages=messages,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            response_format=response_format,
                            extra_body=extra_body,
                        )
                        receipt['usage'] = response.usage.model_dump() if getattr(response, 'usage', None) else None
                        receipt['http_status'] = 200
                    break
                except (APIConnectionError, APITimeoutError, APIStatusError) as exc:
                    if failover_on_limit and is_limit_error(exc):
                        raise
                    status = getattr(exc, 'status_code', None)
                    if attempt >= retries or (status and status < 500 and status != 429):
                        raise
                    time.sleep(min(30, 2 ** (attempt + 1)))
        except Exception:
            if usage_callback:
                usage_callback('openai_compatible', effective_model, {}, (time.monotonic() - started) * 1000)
            raise
        resolved_model = getattr(response, 'model', None) or effective_model
        if usage_callback:
            usage = response.usage.model_dump() if getattr(response, 'usage', None) else {}
            usage_callback('openai_compatible', resolved_model, usage, (time.monotonic() - started) * 1000)

        choices = getattr(response, "choices", None) or []
        if not choices:
            raise EmptyLLMResponseError("LLM returned no choices.")
        finish_reason = getattr(choices[0], "finish_reason", None)
        self._last_finish_reason = finish_reason
        content = clean_model_text(extract_chat_completion_text(response))
        if not content:
            raise EmptyLLMResponseError(
                'LLM returned no usable answer text.',
                finish_reason=finish_reason,
            )
        self._record_used_model(self.base_url, resolved_model)
        return content

    def chat_json(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.3,
        max_tokens: Optional[int] = 4096,
        disable_reasoning: bool = False,
        *,
        max_attempts: int = 1,
        request_timeout=None,
        request_max_retries=None,
        usage_callback=None,
        response_callback=None,
        reasoning_effort: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Send chat request and return JSON

        Args:
            messages: Message list
            temperature: Temperature parameter
            max_tokens: Max token count (None omits cap on OpenAI-compatible endpoints)
            disable_reasoning: Disable model thinking when Ollama JSON is required
            max_attempts: Bounded content-generation attempts (excluding one JSON-mode fallback)

        Returns:
            Parsed JSON object
        """
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")

        if disable_reasoning and self._is_ollama():
            backup_extra = {
                k: v for k, v in dict(
                    request_timeout=request_timeout,
                    request_max_retries=request_max_retries,
                    usage_callback=usage_callback,
                    reasoning_effort=reasoning_effort,
                ).items() if v is not None
            }
            backup = self._backup()
            base_url = (self.base_url or "").rstrip("/")
            if base_url.endswith("/v1"):
                base_url = base_url[:-3]
            http_retries = 0 if request_max_retries is None else max(0, int(request_max_retries))
            request_max_tokens = max_tokens
            last_error: Optional[LLMResponseError] = None

            for attempt in range(1, max_attempts + 1):
                self._last_finish_reason = None
                backup_call = dict(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=request_max_tokens,
                    response_format={"type": "json_object"},
                    **backup_extra,
                )
                effective_model = self._effective_model()
                if backup and primary_limited(effective_model, self.base_url):
                    response = backup.chat(**backup_call)
                    self._last_finish_reason = getattr(backup, "_last_finish_reason", None)
                    for b_url, b_model in backup.observed_models() or [(backup.base_url, backup.model)]:
                        self._record_used_model(b_url, b_model)
                else:
                    options: Dict[str, Any] = {
                        "temperature": temperature,
                    }
                    if request_max_tokens is not None:
                        options["num_predict"] = request_max_tokens
                    if self._num_ctx:
                        options["num_ctx"] = self._num_ctx
                    started = time.monotonic()
                    try:
                        body: Dict[str, Any] = {}
                        for http_attempt in range(http_retries + 1):
                            try:
                                with transport_attempt(effective_model, self.base_url, http_attempt + 1) as receipt:
                                    native_response = requests.post(
                                        f"{base_url}/api/chat",
                                        json={"model": effective_model, "messages": messages, "stream": False,
                                              "think": False, "format": "json", "options": options},
                                        timeout=self.timeout if request_timeout is None else request_timeout,
                                    )
                                    receipt['http_status'] = getattr(native_response, 'status_code', 200)
                                    native_response.raise_for_status()
                                    body = native_response.json()
                                    receipt['usage'] = {key: value for key, value in {
                                        'input_tokens': body.get('prompt_eval_count'), 'output_tokens': body.get('eval_count')
                                    }.items() if value is not None}
                                self._record_used_model(self.base_url, body.get("model") or effective_model)
                                break
                            except (
                                requests.exceptions.ConnectionError,
                                requests.exceptions.Timeout,
                                requests.exceptions.HTTPError,
                            ) as exc:
                                if backup and is_limit_error(exc):
                                    raise
                                if isinstance(exc, requests.exceptions.HTTPError):
                                    status_code = exc.response.status_code if exc.response is not None else 0
                                    if status_code and status_code < 500 and status_code != 429:
                                        raise
                                if http_attempt >= http_retries:
                                    raise
                                logger.warning(
                                    "Ollama native JSON request failed (attempt %s/%s): %s",
                                    http_attempt + 1,
                                    http_retries + 1,
                                    exc,
                                )
                                time.sleep(min(30, 2 ** (http_attempt + 1)))
                        self._last_finish_reason = body.get("done_reason")
                        if usage_callback:
                            usage_callback('ollama', body.get('model', effective_model),
                                {'input_tokens': body.get('prompt_eval_count'), 'output_tokens': body.get('eval_count')},
                                (time.monotonic() - started) * 1000)
                        response = (body.get("message") or {}).get("content", "")
                    except Exception as exc:
                        if usage_callback:
                            usage_callback('ollama', effective_model, {}, (time.monotonic() - started) * 1000)
                        if not backup or not is_limit_error(exc):
                            raise
                        logger.warning("Main LLM %s is rate limited (%s); using backup %s", effective_model, exc, backup.model)
                        mark_primary_limited(effective_model, self.base_url)
                        response = backup.chat(**backup_call)
                        self._last_finish_reason = getattr(backup, "_last_finish_reason", None)
                        for b_url, b_model in backup.observed_models() or [(backup.base_url, backup.model)]:
                            self._record_used_model(b_url, b_model)
                if response_callback is not None:
                    response_callback(response)
                finish_reason = getattr(self, "_last_finish_reason", None)
                try:
                    if not isinstance(response, str) or not response.strip():
                        raise LLMResponseError("Ollama returned no JSON content", finish_reason=finish_reason)
                    if finish_reason in {"length", "max_tokens"}:
                        raise LLMResponseError(
                            "LLM JSON output was truncated at the token limit",
                            finish_reason=finish_reason,
                        )
                    if finish_reason not in {None, "stop", "end_turn"}:
                        raise LLMResponseError(
                            f"LLM JSON generation stopped unexpectedly ({finish_reason})",
                            finish_reason=finish_reason,
                        )
                    return _parse_json_object(response, finish_reason=finish_reason)
                except LLMResponseError as error:
                    last_error = error
                    if attempt >= max_attempts:
                        raise
                    request_max_tokens = self._next_retry_token_budget(request_max_tokens)
                    logger.warning(
                        "Ollama returned unusable JSON (finish_reason=%s); retrying (%s/%s)",
                        error.finish_reason or "unknown",
                        attempt + 1,
                        max_attempts,
                    )

            if last_error is not None:
                raise last_error
            raise LLMResponseError("Ollama returned no JSON content")

        response_format: Optional[Dict[str, str]] = {"type": "json_object"}
        request_max_tokens = max_tokens
        extra_kwargs = {
            k: v
            for k, v in dict(
                request_timeout=request_timeout,
                request_max_retries=request_max_retries,
                usage_callback=usage_callback,
                reasoning_effort=reasoning_effort,
            ).items()
            if v is not None
        }
        last_error: Optional[LLMResponseError] = None

        for attempt in range(1, max_attempts + 1):
            while True:
                chat_kwargs: Dict[str, Any] = {
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": request_max_tokens,
                    **extra_kwargs,
                }
                if response_format is not None:
                    chat_kwargs["response_format"] = response_format
                self._last_finish_reason = None
                try:
                    response = self.chat(**chat_kwargs)
                except LLMResponseError as error:
                    last_error = error
                    if attempt >= max_attempts:
                        raise
                    request_max_tokens = self._next_retry_token_budget(request_max_tokens)
                    logger.warning(
                        "LLM returned empty/unusable JSON response (finish_reason=%s); retrying (%s/%s)",
                        error.finish_reason or "unknown",
                        attempt + 1,
                        max_attempts,
                    )
                    response = None
                    break
                except Exception as error:
                    if response_format is not None and _is_response_format_unsupported(error):
                        logger.warning(
                            "LLM provider rejected response_format; retrying once with prompt-only JSON guidance"
                        )
                        response_format = None
                        continue
                    raise
                break

            if response is None:
                continue

            # Preserve completion text before JSON cleanup/parsing, including failures.
            # Opt-in observers own their private storage; nothing is logged globally.
            if response_callback is not None:
                response_callback(response)
            if not isinstance(response, str):
                raise LLMResponseError("invalid_llm_response_text")

            finish_reason = getattr(self, "_last_finish_reason", None)
            try:
                if finish_reason in {"length", "max_tokens"}:
                    raise LLMResponseError(
                        "LLM JSON output was truncated at the token limit",
                        finish_reason=finish_reason,
                    )
                if finish_reason not in {None, "stop", "end_turn"}:
                    raise LLMResponseError(
                        f"LLM JSON generation stopped unexpectedly ({finish_reason})",
                        finish_reason=finish_reason,
                    )
                return _parse_json_object(response, finish_reason=finish_reason)
            except LLMResponseError as error:
                last_error = error
                if attempt >= max_attempts:
                    raise
                request_max_tokens = self._next_retry_token_budget(request_max_tokens)
                logger.warning(
                    "LLM returned unusable JSON (finish_reason=%s); retrying (%s/%s)",
                    error.finish_reason or "unknown",
                    attempt + 1,
                    max_attempts,
                )

        if last_error is not None:
            raise last_error
        raise LLMResponseError("LLM did not produce a JSON response")

    def _next_retry_token_budget(self, current_max_tokens: Optional[int]) -> Optional[int]:
        if self._is_anthropic_compatible():
            return max((current_max_tokens or 4096) * 2, 16384)
        return None
