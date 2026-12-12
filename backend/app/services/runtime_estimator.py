"""Calibrated, zero-LLM pre-authorization runtime and request estimator."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from ..config import Config, LOCAL_OPEN_PROVIDERS, normalize_provider_name

_PARAM_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([bmBM])\s*$")
_MOE_TAG_RE = re.compile(r"(?i)(?:^|[:\-_/\s])(\d+)x(\d+(?:\.\d+)?)b(?:$|[:\-_/.\s])")
_MODEL_TAG_BILLIONS_RE = re.compile(r"(?i)(?:^|[:\-_/\s])(\d+(?:\.\d+)?)b(?:$|[:\-_/.\s])")

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "host.docker.internal", "ollama"}

# Calibrated seconds per single LLM request (min, max) by runtime tier.
_TIER_LATENCY_SECONDS: Dict[str, Tuple[float, float]] = {
    "hosted_api": (8.0, 15.0),
    "local_small": (4.0, 10.0),
    "local_medium": (12.0, 25.0),
    "local_large": (25.0, 55.0),
    "local_xl": (45.0, 100.0),
}

_CHARS_PER_CHUNK: Dict[str, int] = {
    "fast": 3600,
    "standard": 2500,
    "deep": 1400,
}

_MODE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "fast": {
        "agents": 5,
        "rounds": 2,
        "platform": "twitter",
        "report_depth": "fast",
    },
    "standard": {
        "agents": 10,
        "rounds": 5,
        "platform": "parallel",
        "report_depth": "standard",
    },
    "deep": {
        "agents": 15,
        "rounds": 10,
        "platform": "parallel",
        "report_depth": "deep",
    },
}

_MIN_RECOMMENDED_MINUTES = 5
_MAX_RECOMMENDED_MINUTES = 1440
_MAX_RECOMMENDED_REQUESTS = 100000


def _parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off", ""}:
            return False
    return default


def _parse_bounded_int(
    value: Any,
    *,
    field: str,
    default: Optional[int],
    minimum: int,
    maximum: int,
) -> Optional[int]:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"invalid_{field}")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid_{field}") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"invalid_{field}")
    rounded = int(round(numeric))
    return max(minimum, min(maximum, rounded))


def _first_present(payload: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload and payload[key] is not None and payload[key] != "":
            return payload[key]
    return None


def _is_local_runtime(provider: str, base_url: Optional[str]) -> bool:
    if provider in LOCAL_OPEN_PROVIDERS:
        return True
    parsed = urlparse(base_url or "")
    return parsed.port == 11434 and (parsed.hostname or "").lower() in _LOCAL_HOSTS


def _extract_parameter_info(
    model: str,
    llm_metadata: Optional[Dict[str, Any]] = None,
    payload_param_size: Optional[str] = None,
) -> Tuple[Optional[str], Optional[float]]:
    """Extract (parameter_size_label, billions) from metadata or model tag."""
    candidates: List[str] = []
    if isinstance(llm_metadata, dict):
        meta_size = llm_metadata.get("parameter_size")
        if isinstance(meta_size, str) and meta_size.strip():
            candidates.append(meta_size.strip())
    if isinstance(payload_param_size, str) and payload_param_size.strip():
        candidates.append(payload_param_size.strip())

    for raw in candidates:
        match = _PARAM_SIZE_RE.match(raw)
        if match:
            value = float(match.group(1))
            billions = value / 1000.0 if match.group(2).lower() == "m" else value
            return raw, billions
        moe = _MOE_TAG_RE.search(raw)
        if moe:
            billions = int(moe.group(1)) * float(moe.group(2))
            return f"{moe.group(1)}x{moe.group(2)}B", billions

    model_str = str(model or "").strip()
    moe = _MOE_TAG_RE.search(model_str)
    if moe:
        billions = int(moe.group(1)) * float(moe.group(2))
        return f"{moe.group(1)}x{moe.group(2)}B", billions

    tag = _MODEL_TAG_BILLIONS_RE.search(model_str)
    if tag:
        billions = float(tag.group(1))
        return f"{billions:g}B", billions

    return None, None


def _classify_runtime_tier(is_local: bool, param_billions: Optional[float]) -> str:
    if not is_local:
        return "hosted_api"
    if param_billions is None:
        return "local_medium"
    if param_billions < 7.0:
        return "local_small"
    if param_billions < 15.0:
        return "local_medium"
    if param_billions < 35.0:
        return "local_large"
    return "local_xl"


def _normalize_mode(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value in {"fast", "fast_track", "quick", "quick_brief", "quick_sim", "fast_sim"}:
        return "fast"
    if value in {"deep", "realistic", "full", "thorough"}:
        return "deep"
    return "standard"


def _normalize_depth(raw: Any, default: str) -> str:
    value = str(raw or "").strip().lower()
    if value in {"fast", "standard", "deep"}:
        return value
    if value in {"realistic", "full"}:
        return "deep"
    if value in {"practical", "balanced"}:
        return "standard"
    return default


def _normalize_platform(raw: Any, default: str) -> str:
    value = str(raw or "").strip().lower()
    if value in {"twitter", "reddit", "parallel"}:
        return value
    return default


def estimate_workflow_runtime(
    payload: Optional[Dict[str, Any]] = None,
    *,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    llm_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a deterministic, zero-LLM pre-authorization request and wall-time estimate."""
    if payload is None:
        data: Dict[str, Any] = {}
    elif isinstance(payload, dict):
        data = payload
    else:
        raise ValueError("invalid_payload")

    resolved_provider = normalize_provider_name(
        provider if provider is not None else (data.get("provider") or Config.LLM_DEFAULT_PROVIDER)
    )
    resolved_model = str(
        model if model is not None else (data.get("model") or Config.LLM_MODEL_NAME or "")
    ).strip()
    resolved_base_url = str(
        base_url if base_url is not None else (data.get("base_url") or Config.LLM_BASE_URL or "")
    ).strip()

    is_local = _is_local_runtime(resolved_provider, resolved_base_url)
    parameter_size, param_billions = _extract_parameter_info(
        resolved_model,
        llm_metadata=llm_metadata,
        payload_param_size=data.get("parameter_size") if isinstance(data.get("parameter_size"), str) else None,
    )
    runtime_tier = _classify_runtime_tier(is_local, param_billions)
    sec_per_req_min, sec_per_req_max = _TIER_LATENCY_SECONDS[runtime_tier]

    # Lane / preset resolution
    lane_raw = str(_first_present(data, "lane", "workflow_lane", "preset") or "").strip().lower()
    lane_skips_sim = lane_raw in {"fast_track", "quick_brief", "direct_report", "evidence_brief"}
    mode_source = _first_present(data, "runtime_mode", "mode", "depth")
    if mode_source is None:
        mode = "fast" if lane_raw in {"fast_track", "quick_brief", "direct_report", "evidence_brief", "fast", "fast_sim", "quick_sim"} else (
            "deep" if lane_raw in {"deep", "realistic", "full"} else "standard"
        )
    else:
        mode = _normalize_mode(mode_source)

    defaults = _MODE_DEFAULTS[mode]
    skip_simulation = _parse_bool(
        _first_present(data, "skip_simulation", "direct_evidence_report"),
        default=lane_skips_sim,
    )
    evidence_only = _parse_bool(
        data.get("evidence_only"),
        default=lane_skips_sim,
    )
    report_depth = _normalize_depth(
        _first_present(data, "report_depth"),
        default="fast" if lane_skips_sim else defaults["report_depth"],
    )
    platform = _normalize_platform(data.get("platform"), default=defaults["platform"])

    # Numeric inputs (gracefully bounded)
    chunk_count = _parse_bounded_int(
        _first_present(data, "chunk_count", "chunks"),
        field="chunk_count",
        default=None,
        minimum=0,
        maximum=5000,
    )
    file_bytes = _parse_bounded_int(
        _first_present(data, "file_bytes", "total_bytes"),
        field="file_bytes",
        default=0,
        minimum=0,
        maximum=500_000_000,
    )
    urls_val = data.get("urls")
    default_url_count = len(urls_val) if isinstance(urls_val, list) else 0
    url_count = _parse_bounded_int(
        _first_present(data, "url_count", "urls_count"),
        field="url_count",
        default=min(100, default_url_count),
        minimum=0,
        maximum=100,
    )
    batch_size = _parse_bounded_int(
        data.get("batch_size"),
        field="batch_size",
        default=max(1, int(getattr(Config, "GRAPH_BUILD_BATCH_SIZE", 8) or 8)),
        minimum=1,
        maximum=64,
    )
    agents = _parse_bounded_int(
        _first_present(data, "agents", "agent_count", "max_agents"),
        field="agents",
        default=defaults["agents"],
        minimum=1,
        maximum=200,
    )
    rounds = _parse_bounded_int(
        _first_present(data, "rounds", "max_rounds"),
        field="rounds",
        default=defaults["rounds"],
        minimum=1,
        maximum=1000,
    )
    explicit_active = _parse_bounded_int(
        _first_present(data, "active_agents_per_round", "active_per_round"),
        field="active_agents_per_round",
        default=None,
        minimum=1,
        maximum=200,
    )

    assert file_bytes is not None and url_count is not None and batch_size is not None
    assert agents is not None and rounds is not None

    # 1. Ontology & Knowledge Graph
    chars_per_chunk = _CHARS_PER_CHUNK[mode]
    if chunk_count is not None and chunk_count > 0:
        estimated_chunks = chunk_count
    else:
        file_chunks = max(1, math.ceil(file_bytes / chars_per_chunk)) if file_bytes > 0 else 0
        url_chunks = url_count * 2
        estimated_chunks = max(1, file_chunks + url_chunks)

    extraction_calls = max(1, math.ceil(estimated_chunks / batch_size))
    graph_req_min = 1 + extraction_calls
    graph_retry_buffer = 0 if extraction_calls <= 1 else max(1, math.ceil(extraction_calls * 0.15))
    graph_req_max = graph_req_min + graph_retry_buffer

    if runtime_tier == "hosted_api":
        extract_waves_min = math.ceil(extraction_calls / 3)
        extract_waves_max = math.ceil((graph_req_max - 1) / 3)
        graph_sec_min = int(round((1 + extract_waves_min) * sec_per_req_min))
        graph_sec_max = int(round((1 + extract_waves_max) * sec_per_req_max))
    else:
        graph_sec_min = int(round(graph_req_min * sec_per_req_min))
        graph_sec_max = int(round(graph_req_max * sec_per_req_max))

    # 2. Prepare Profiles & Simulation Config
    if skip_simulation:
        prep_req_min = prep_req_max = prep_sec_min = prep_sec_max = 0
    else:
        profile_calls = max(1, math.ceil(agents / 5))
        if mode == "fast":
            prep_req_min = profile_calls + 1
            prep_req_max = profile_calls + (1 if agents <= 5 else 2)
        else:
            prep_req_min = profile_calls + 2
            prep_req_max = profile_calls + 3

        if runtime_tier == "hosted_api":
            prof_waves = math.ceil(profile_calls / 3)
            cfg_min = prep_req_min - profile_calls
            cfg_max = prep_req_max - profile_calls
            prep_sec_min = int(round((prof_waves + cfg_min) * sec_per_req_min))
            prep_sec_max = int(round((prof_waves + cfg_max) * sec_per_req_max))
        else:
            prep_sec_min = int(round(prep_req_min * sec_per_req_min))
            prep_sec_max = int(round(prep_req_max * sec_per_req_max))

    # 3. Simulation Rounds
    if skip_simulation:
        sim_req_min = sim_req_max = sim_sec_min = sim_sec_max = 0
    else:
        fast_twitter_in_process = (mode == "fast" and platform == "twitter" and agents <= 15)
        if fast_twitter_in_process:
            active_per_round = min(agents, explicit_active) if explicit_active is not None else min(agents, 5)
            sim_req_min = rounds * active_per_round
            sim_req_max = sim_req_min
            if runtime_tier == "hosted_api":
                # FastTwitterSimRunner dispatches up to 8 agents concurrently per round (no OASIS cold-start).
                waves_per_round = math.ceil(active_per_round / 5)
                sim_sec_min = int(round(rounds * waves_per_round * 10.0))
                sim_sec_max = int(round(rounds * waves_per_round * 15.0))
            else:
                sim_sec_min = int(round(sim_req_min * sec_per_req_min))
                sim_sec_max = int(round(sim_req_max * sec_per_req_max))
        else:
            if explicit_active is not None:
                active_per_round = min(agents, explicit_active)
            elif mode == "fast":
                active_per_round = min(agents, 5)
            elif mode == "deep":
                active_per_round = min(agents, max(6, math.ceil(agents * 0.75)))
            else:
                active_per_round = min(agents, max(4, math.ceil(agents * 0.6)))

            platform_multiplier = 2 if platform == "parallel" else 1
            sim_req_min = rounds * active_per_round * platform_multiplier
            sim_req_max = max(sim_req_min + 1, math.ceil(sim_req_min * 1.15))

            oasis_cold_min = 25
            oasis_cold_max = 45
            if runtime_tier == "hosted_api":
                # OASIS runs parallel subprocesses in parallel mode and overlaps agent turns.
                waves_per_round = math.ceil(active_per_round / 3)
                parallel_overhead = 1.3 if platform == "parallel" else 1.0
                sim_sec_min = int(round(oasis_cold_min + rounds * waves_per_round * parallel_overhead * sec_per_req_min))
                sim_sec_max = int(round(oasis_cold_max + rounds * waves_per_round * parallel_overhead * sec_per_req_max * 1.15))
            else:
                sim_sec_min = int(round(oasis_cold_min + sim_req_min * sec_per_req_min))
                sim_sec_max = int(round(oasis_cold_max + sim_req_max * sec_per_req_max))

    # 4. Report Generation
    if report_depth == "fast":
        rep_base_min, rep_base_max = 4, 4  # 1 plan + 3 parallel sections
    elif report_depth == "deep":
        rep_base_min, rep_base_max = 10, 18
    else:
        rep_base_min, rep_base_max = 5, 7

    if evidence_only:
        rep_req_min, rep_req_max = rep_base_min, rep_base_max
    else:
        rep_req_min, rep_req_max = rep_base_min + 2, rep_base_max + 4

    if runtime_tier == "hosted_api":
        if report_depth == "fast":
            # 1 plan wave + 1 parallel wave of 3 sections (+ 1-2 waves when forecast/audit enabled)
            rep_waves_min = 2 if evidence_only else 3
            rep_waves_max = 2 if evidence_only else 4
            rep_sec_min = int(round(rep_waves_min * sec_per_req_min))
            rep_sec_max = int(round(rep_waves_max * sec_per_req_max))
        elif report_depth == "deep":
            rep_sec_min = int(round(math.ceil(rep_req_min * 0.75) * sec_per_req_min))
            rep_sec_max = int(round(math.ceil(rep_req_max * 0.75) * sec_per_req_max))
        else:
            rep_sec_min = int(round(math.ceil(rep_req_min * 0.65) * sec_per_req_min))
            rep_sec_max = int(round(math.ceil(rep_req_max * 0.65) * sec_per_req_max))
    else:
        rep_sec_min = int(round(rep_req_min * sec_per_req_min))
        rep_sec_max = int(round(rep_req_max * sec_per_req_max))

    breakdown = {
        "ontology_and_graph": {
            "requests_min": int(graph_req_min),
            "requests_max": int(graph_req_max),
            "seconds_min": int(graph_sec_min),
            "seconds_max": int(graph_sec_max),
        },
        "prepare_profiles_and_config": {
            "requests_min": int(prep_req_min),
            "requests_max": int(prep_req_max),
            "seconds_min": int(prep_sec_min),
            "seconds_max": int(prep_sec_max),
        },
        "simulation_rounds": {
            "requests_min": int(sim_req_min),
            "requests_max": int(sim_req_max),
            "seconds_min": int(sim_sec_min),
            "seconds_max": int(sim_sec_max),
        },
        "report_generation": {
            "requests_min": int(rep_req_min),
            "requests_max": int(rep_req_max),
            "seconds_min": int(rep_sec_min),
            "seconds_max": int(rep_sec_max),
        },
    }

    est_req_min = sum(stage["requests_min"] for stage in breakdown.values())
    est_req_max = sum(stage["requests_max"] for stage in breakdown.values())
    est_sec_min = sum(stage["seconds_min"] for stage in breakdown.values())
    est_sec_max = sum(stage["seconds_max"] for stage in breakdown.values())

    recommended_max_requests = min(
        _MAX_RECOMMENDED_REQUESTS,
        max(est_req_max + 5, math.ceil(est_req_max * 1.35)),
    )
    recommended_max_minutes = max(
        _MIN_RECOMMENDED_MINUTES,
        min(_MAX_RECOMMENDED_MINUTES, math.ceil((est_sec_max * 1.4) / 60.0)),
    )

    notes: List[str] = [
        "Pre-authorization estimate based on document size, workflow depth, and runtime tier. "
        "This is not a provider billing cap or wall-time guarantee."
    ]
    if is_local:
        notes.append(
            f"Local {resolved_provider} runtime speed depends on GPU VRAM, quantization, context window, "
            "and CPU fallback; adjust ceilings to match your hardware."
        )
    if is_local and param_billions is not None and param_billions < 7.0:
        size_display = parameter_size or f"{param_billions:g}B"
        notes.append(
            f"Configured local model ({size_display}) is under 7B parameters: inference is faster, "
            "but structured graph extraction and multi-persona simulation work best with a 7B+ model."
        )
    if skip_simulation:
        notes.append(
            "Simulation is skipped (direct evidence report path): profile preparation and simulation "
            "rounds are estimated at 0 requests."
        )
    if est_sec_max > _MAX_RECOMMENDED_MINUTES * 60:
        notes.append(
            "Estimated wall time exceeds the 24-hour (1,440-minute) single-authorization ceiling; "
            "consider reducing rounds, agents, or using Fast mode."
        )

    return {
        "provider": resolved_provider,
        "model": resolved_model,
        "runtime_tier": runtime_tier,
        "parameter_size": parameter_size,
        "estimated_requests_min": int(est_req_min),
        "estimated_requests_max": int(est_req_max),
        "recommended_max_requests": int(recommended_max_requests),
        "estimated_seconds_min": int(est_sec_min),
        "estimated_seconds_max": int(est_sec_max),
        "recommended_max_minutes": int(recommended_max_minutes),
        "breakdown": breakdown,
        "notes": notes,
    }
