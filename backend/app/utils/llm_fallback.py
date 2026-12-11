"""Backup LLM for when the main provider is rate limited or out of quota.

Set LLM_FALLBACK_API_KEY, LLM_FALLBACK_BASE_URL and LLM_FALLBACK_MODEL_NAME
(OpenAI-compatible, for example OpenRouter) to enable it. A workflow can use
the backup only if its authorization names it.
"""
import json
import os
import threading
import time

LIMIT_STATUSES = {429, 503, 529}
LIMIT_ERROR_CODES = {
    'rate_limit', 'rate_limit_error', 'rate_limit_exceeded',
    'too_many_requests', 'quota_exceeded', 'insufficient_quota',
    'insufficient_balance', 'usage_limit', 'usage_limit_exceeded',
    'overloaded', 'overloaded_error', 'resource_exhausted',
    '1008',  # MiniMax insufficient balance status_code
}

_lock = threading.Lock()
_limited_until = {}


def fallback_settings():
    """Return the backup provider, or None when it is not fully configured."""
    api_key = os.environ.get('LLM_FALLBACK_API_KEY', '').strip()
    base_url = os.environ.get('LLM_FALLBACK_BASE_URL', '').strip()
    model = os.environ.get('LLM_FALLBACK_MODEL_NAME', '').strip()
    if not (api_key and base_url and model):
        return None
    from ..config import normalize_provider_name
    provider = normalize_provider_name(os.environ.get('LLM_FALLBACK_PROVIDER', '').strip() or 'openrouter')
    # Some OpenRouter reasoning models spend the whole token budget on hidden
    # thinking and return no text. LLM_FALLBACK_REASONING=off turns thinking off;
    # it is opt-in because other models require reasoning and reject the field.
    extra_body = {}
    if provider == 'openrouter' and os.environ.get('LLM_FALLBACK_REASONING', '').strip().lower() == 'off':
        extra_body['reasoning'] = {'enabled': False}
    elif provider == 'venice' or 'api.venice.ai' in base_url.lower():
        venice_params = {
            'include_venice_system_prompt': os.environ.get('VENICE_INCLUDE_SYSTEM_PROMPT', 'false').lower() == 'true',
            'strip_thinking_response': True,
        }
        fallback_reasoning = os.environ.get('LLM_FALLBACK_REASONING', '').strip().lower()
        if fallback_reasoning == 'off' or (
            not fallback_reasoning and os.environ.get('VENICE_DISABLE_THINKING', 'true').lower() == 'true'
        ):
            venice_params['disable_thinking'] = True
        elif fallback_reasoning in {'on', 'true', '1', 'low', 'medium', 'high', 'max'}:
            venice_params['disable_thinking'] = False
        extra_body['venice_parameters'] = venice_params
    return dict(provider=provider, api_key=api_key, base_url=base_url, model=model, extra_body=extra_body)


def same_endpoint(model_a, url_a, model_b, url_b):
    """True when two model/address pairs name the same model at the same endpoint."""
    from ..services.workflow_execution import endpoint_identity
    return model_a == model_b and endpoint_identity(url_a) == endpoint_identity(url_b)


def usable_backup(settings):
    """True when the current workflow authorized this backup."""
    from ..services.workflow_execution import scope_authorizes
    return bool(settings) and scope_authorizes(settings['model'], settings['base_url'])


def _extract_error_codes(exc, response):
    """Extract explicit provider error codes/types without matching arbitrary message text."""
    codes = set()
    for attr in ('code', 'type'):
        value = getattr(exc, attr, None)
        if value is not None:
            codes.add(str(value).strip().lower())
    payload = getattr(exc, 'body', None)
    if not isinstance(payload, dict) and response is not None:
        try:
            payload = response.json()
        except Exception:
            try:
                payload = json.loads(response.text or '')
            except Exception:
                payload = None
    if isinstance(payload, dict):
        for key in ('code', 'type', 'error_code', 'status_code'):
            value = payload.get(key)
            if value is not None:
                codes.add(str(value).strip().lower())
        error = payload.get('error')
        if isinstance(error, dict):
            for key in ('code', 'type', 'status'):
                value = error.get(key)
                if value is not None:
                    codes.add(str(value).strip().lower())
        base_resp = payload.get('base_resp')
        if isinstance(base_resp, dict) and base_resp.get('status_code') is not None:
            codes.add(str(base_resp['status_code']).strip().lower())
    codes.discard('')
    return codes


def is_limit_error(exc):
    """True when the provider refused the call for rate or quota reasons."""
    response = getattr(exc, 'response', None)
    status = getattr(exc, 'status_code', None) or getattr(response, 'status_code', None)
    if status in LIMIT_STATUSES:
        return True
    if not status or status < 400:
        return False
    return bool(_extract_error_codes(exc, response) & LIMIT_ERROR_CODES)


def _cooldown_seconds():
    try:
        return max(0.0, float(os.environ.get('LLM_FALLBACK_COOLDOWN_SECONDS', '300')))
    except ValueError:
        return 300.0


def _key(model, base_url):
    from ..services.workflow_execution import endpoint_identity
    return model, endpoint_identity(base_url)


def mark_primary_limited(model, base_url):
    """Send this main model's calls to the backup for a while, so each call does not wait on retries."""
    with _lock:
        _limited_until[_key(model, base_url)] = time.monotonic() + _cooldown_seconds()


def primary_limited(model, base_url):
    with _lock:
        return time.monotonic() < _limited_until.get(_key(model, base_url), 0.0)


def reset():
    with _lock:
        _limited_until.clear()
