"""Cached, bounded metadata and storage probes. Never submit model inputs."""
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import urlsplit

import requests

from ..config import LOCAL_OPEN_PROVIDERS, normalize_provider_name

_SAFE_OLLAMA_MODEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$')
_PARAM_SIZE_RE = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*([bmBM])\s*$')
_MODEL_TAG_BILLIONS_RE = re.compile(r'(?i)(?:^|[:\-_/\s])(\d+(?:\.\d+)?)b(?:$|[:\-_/.\s])')
_EMBEDDING_HINTS = ('embed', 'bge-', 'e5-', 'minilm', 'rerank')
_EMBEDDING_FAMILIES = {'bert', 'nomic-bert'}
_MIN_RECOMMENDED_CHAT_BILLIONS = 7.0
_MAX_REPORTED_MODELS = 20
_MAX_SUGGESTED_MODELS = 5
_LOCAL_PROVIDER_LABELS = {
    'ollama': 'Ollama',
    'vllm': 'vLLM',
    'llamacpp': 'llama.cpp',
}


class ProbeCache:
    """Single flight per process; concurrent readers never queue behind a probe."""
    def __init__(self, ttl=60):
        self.ttl = ttl
        self.lock = threading.Lock()
        self.values = {}
        self.running = set()

    def get(self, key, probe):
        with self.lock:
            cached = self.values.get(key)
            if cached and time.monotonic() - cached[0] < self.ttl:
                return {**copy.deepcopy(cached[1]), 'cached': True}
            if key in self.running:
                return dict(state='checking', healthy=False, message='A metadata check is in progress.',
                            checked_at=None, cached=False, inference_verified=False)
            self.running.add(key)
        try:
            result = {**probe(), 'checked_at': datetime.now(timezone.utc).isoformat(),
                      'cache_seconds': self.ttl, 'cached': False}
            with self.lock:
                if len(self.values) >= 32:
                    self.values.pop(next(iter(self.values)))
                self.values[key] = (time.monotonic(), copy.deepcopy(result))
            return result
        finally:
            with self.lock:
                self.running.discard(key)

    def peek(self, key):
        with self.lock:
            cached = self.values.get(key)
            if cached and time.monotonic() - cached[0] < self.ttl:
                return {**copy.deepcopy(cached[1]), 'cached': True}
            return None

    def clear(self):
        with self.lock:
            self.values.clear()


MODEL_CACHE = ProbeCache()
DISK_CACHE = ProbeCache()


def _is_embedding_model(name, row):
    lowered = (name or '').lower()
    if any(hint in lowered for hint in _EMBEDDING_HINTS):
        return True
    details = row.get('details') if isinstance(row, dict) else None
    if isinstance(details, dict):
        family = str(details.get('family') or '').lower()
        families = {str(item).lower() for item in (details.get('families') or []) if item}
        if family in _EMBEDDING_FAMILIES or bool(families & _EMBEDDING_FAMILIES):
            return True
    return False


def _parse_parameter_billions(row, model_name):
    details = row.get('details') if isinstance(row, dict) else None
    if isinstance(details, dict):
        raw_size = details.get('parameter_size')
        if isinstance(raw_size, str):
            match = _PARAM_SIZE_RE.match(raw_size)
            if match:
                value = float(match.group(1))
                return value / 1000.0 if match.group(2).lower() == 'm' else value
    match = _MODEL_TAG_BILLIONS_RE.search(model_name or '')
    if match:
        return float(match.group(1))
    return None


def _safe_ollama_pull_command(model):
    if isinstance(model, str) and _SAFE_OLLAMA_MODEL_RE.fullmatch(model):
        return f'ollama pull {model}'
    return None


def _local_model_insights(rows, model, wanted, purpose, *, provider='ollama'):
    indexed = []
    for row in rows:
        if provider == 'ollama':
            name = row.get('name') or row.get('model')
        else:
            name = row.get('id') or row.get('name') or row.get('model')
        if isinstance(name, str) and name:
            indexed.append((name, row))
    all_names = sorted({name for name, _ in indexed})
    insights = {
        'installed_models': all_names[:_MAX_REPORTED_MODELS],
        'installed_count': len(all_names),
    }

    want_embedding = purpose == 'embedding'
    candidates = []
    seen = set()
    for name, row in indexed:
        if name in seen:
            continue
        is_embed = _is_embedding_model(name, row)
        if is_embed != want_embedding:
            continue
        seen.add(name)
        param_b = _parse_parameter_billions(row, name) or 0.0
        size_bytes = row.get('size') if isinstance(row.get('size'), (int, float)) else 0
        candidates.append((param_b, size_bytes, name))

    if want_embedding:
        candidates.sort(key=lambda item: item[2])
    else:
        candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    suggested = [name for _, _, name in candidates[:_MAX_SUGGESTED_MODELS]]
    if suggested:
        insights['suggested_models'] = suggested

    matched_row = next((row for name, row in indexed if name in wanted), None)
    if matched_row is not None:
        details = matched_row.get('details') if isinstance(matched_row.get('details'), dict) else {}
        param_label = details.get('parameter_size') if isinstance(details.get('parameter_size'), str) else None
        param_billions = _parse_parameter_billions(matched_row, model)
        if param_label:
            insights['parameter_size'] = param_label
        elif param_billions is not None:
            insights['parameter_size'] = f'{param_billions:g}B'
        if purpose == 'chat' and param_billions is not None and param_billions < _MIN_RECOMMENDED_CHAT_BILLIONS:
            size_text = param_label or f'{param_billions:g}B'
            insights['model_warning'] = (
                f'Configured local model ({size_text}) is under 7B parameters. '
                'Structured graph extraction and multi-persona simulation work best with a 7B+ model '
                '(recommended: qwen2.5:14b or qwen2.5:32b).'
            )
        return insights

    if provider == 'ollama':
        install_command = _safe_ollama_pull_command(model)
        if install_command:
            insights['install_command'] = install_command

    return insights


def _ollama_model_insights(rows, model, wanted, purpose):
    return _local_model_insights(rows, model, wanted, purpose, provider='ollama')


def model_metadata(provider, base_url, model, api_key=None, purpose=None):
    provider = normalize_provider_name(provider)
    purpose_key = (purpose or '').strip().lower() or None
    key = (provider, base_url, model, purpose_key, hashlib.sha256((api_key or '').encode()).hexdigest())
    result = MODEL_CACHE.get(key, lambda: _model_metadata(provider, base_url, model, api_key, purpose=purpose_key))
    return {'provider': provider, 'model': model, **result}


def peek_model_metadata(provider, base_url, model, api_key=None, purpose=None):
    """Return cached metadata without triggering a network probe."""
    provider = normalize_provider_name(provider)
    purpose_key = (purpose or '').strip().lower() or None
    key = (provider, base_url, model, purpose_key, hashlib.sha256((api_key or '').encode()).hexdigest())
    cached = MODEL_CACHE.peek(key)
    if cached is None:
        return None
    return {'provider': provider, 'model': model, **cached}


def _model_metadata(provider, base_url, model, api_key, *, purpose=None):
    provider = normalize_provider_name(provider)
    result = dict(provider=provider, model=model, configured=False, reachable=None,
                  model_available=None, healthy=False, inference_verified=False, probe='model_metadata_get')
    def outcome(state, message, **extra):
        return {**result, 'state': state, 'message': message, **extra}
    if provider == 'none':
        return outcome('disabled', 'Embeddings disabled; using local full-text keyword search.', configured=True, healthy=True, probe='none')
    if not base_url or not model or (provider not in LOCAL_OPEN_PROVIDERS and not api_key):
        return outcome('unconfigured', 'Set the generation endpoint, model and required credentials.')
    result['configured'] = True
    try:
        parsed = urlsplit(base_url)
    except ValueError:
        return outcome('unconfigured', 'The configured endpoint URL is invalid.')
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return outcome('unconfigured', 'Use an HTTP(S) endpoint without embedded credentials, query or fragment.')
    if provider not in {'ollama', 'openai', 'minimax', 'gemini', 'vllm', 'llamacpp', 'venice'}:
        return outcome('unverified', 'This provider has no supported non-generation metadata check.')
    base_url = base_url.rstrip('/')
    if provider == 'ollama':
        url = base_url.removesuffix('/v1') + '/api/tags'
    elif provider in {'vllm', 'llamacpp'}:
        if base_url.endswith('/models'):
            url = base_url
        elif base_url.endswith('/v1'):
            url = base_url + '/models'
        else:
            url = base_url + '/v1/models'
    else:
        url = base_url + '/models'
    headers = ({'x-goog-api-key': api_key} if provider == 'gemini' else {'Authorization': 'Bearer ' + api_key}) if api_key else {}
    try:
        started = time.monotonic()
        # No redirects, retries, generation, embeddings, model pulls or source text.
        with requests.get(url, headers=headers, timeout=(1, 2), allow_redirects=False, stream=True) as response:
            result['reachable'] = True
            if response.status_code in {404, 405}:
                return outcome('unverified', 'Endpoint reachable; model metadata is unsupported. Inference is untested.')
            if response.status_code in {401, 403}:
                return outcome('unavailable', 'Metadata access was denied. Check the configured credential and permissions.')
            if response.status_code != 200:
                return outcome('unavailable', f'Metadata request returned HTTP {response.status_code}. Retry after checking the provider.')
            content = bytearray()
            # Small chunks enforce the elapsed limit even with a slowly trickling server.
            for chunk in response.iter_content(chunk_size=1):
                content.extend(chunk)
                if len(content) > 256 * 1024 or time.monotonic() - started > 4:
                    return outcome('unverified', 'Metadata response exceeded the size or time limit.')
            payload = json.loads(content)
        rows = payload.get('models' if provider in {'ollama','gemini'} else 'data')
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return outcome('unverified', 'Endpoint returned an unsupported metadata format.')
        identifiers = {row.get('name', row.get('model')) if provider in {'ollama','gemini'} else row.get('id') for row in rows}
        if any(not isinstance(value, str) or not value for value in identifiers):
            return outcome('unverified', 'Endpoint returned invalid model identifiers.')
        wanted = {model, model + ':latest'} if provider == 'ollama' and ':' not in model else {model}
        if provider == 'gemini':
            wanted.add('models/' + model.removeprefix('models/'))
        local_extra = _local_model_insights(rows, model, wanted, purpose, provider=provider) if provider in LOCAL_OPEN_PROVIDERS else {}
        if not wanted & identifiers:
            if payload.get('has_more') or payload.get('next_cursor') or payload.get('nextPageToken'):
                return outcome('unverified', 'Model not found on the returned metadata page; listing is incomplete.', **local_extra)
            message = 'Configured model is absent from the returned model list. Check its name or install it explicitly.'
            if provider == 'ollama':
                if local_extra.get('suggested_models'):
                    message = 'Configured model is absent from Ollama. Pull the model or switch to an installed model.'
                elif local_extra.get('install_command'):
                    message = 'Configured model is absent from Ollama. Pull the model before running a workflow.'
            elif provider in {'vllm', 'llamacpp'}:
                label = _LOCAL_PROVIDER_LABELS[provider]
                if local_extra.get('suggested_models'):
                    message = f'Configured model is absent from the local {label} server. Load the model or switch to a served model.'
                else:
                    message = f'Configured model is absent from the local {label} server. Check the served model name.'
            return outcome('missing_model', message, model_available=False, **local_extra)
        return outcome('reachable', 'Configured model is listed. Inference has not been tested.', healthy=True, model_available=True, **local_extra)
    except requests.Timeout:
        return outcome('unavailable', 'Metadata check timed out. Check the endpoint and retry.', reachable=False)
    except requests.RequestException:
        return outcome('unavailable', 'Metadata endpoint could not be reached. Check the service and endpoint.', reachable=False)
    except (ValueError, TypeError):
        return outcome('unverified', 'Endpoint returned invalid model metadata.')


def disk_readiness(paths, *, warning_bytes=2 * 1024**3, critical_bytes=512 * 1024**2):
    paths = {name: str(Path(path).resolve()) for name, path in paths.items()}
    key = (tuple(sorted(paths.items())), warning_bytes, critical_bytes)
    return DISK_CACHE.get(key, lambda: _disk_readiness(paths, warning_bytes, critical_bytes))


def _disk_readiness(paths, warning_bytes, critical_bytes):
    areas = []
    for name, path in paths.items():
        row = dict(name=name, path=path, state='unavailable', writable=False, free_bytes=None)
        try:
            stat = os.statvfs(path)
            row['free_bytes'] = stat.f_bavail * stat.f_frsize
            row['total_bytes'] = stat.f_blocks * stat.f_frsize
            row['free_inodes'] = stat.f_favail
            with tempfile.NamedTemporaryFile(prefix='.crowdlens-write-check-', dir=path) as handle:
                handle.write(b'readiness\n')
                handle.flush()
                os.fsync(handle.fileno())
            row['writable'] = True
            if row['free_bytes'] < critical_bytes or (stat.f_files > 0 and stat.f_favail == 0):
                row.update(state='critical', message='Storage is nearly full. Free space before starting work.')
            elif row['free_bytes'] < warning_bytes:
                row.update(state='warning', message='Storage space is low. Free space before a larger run.')
            else:
                row.update(state='ready', message='Storage write check passed.')
        except OSError as exc:
            row.update(message='Storage write check failed. Check that the directory exists, its permissions and free space.', errno=exc.errno)
        areas.append(row)
    states = {row['state'] for row in areas}
    state = 'unavailable' if 'unavailable' in states else 'critical' if 'critical' in states else 'warning' if 'warning' in states else 'ready'
    return dict(state=state, healthy=state in {'ready', 'warning'}, areas=areas,
                warning_bytes=warning_bytes, critical_bytes=critical_bytes)
