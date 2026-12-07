"""Output budgets for models whose mandatory thinking shares the token cap."""

_EFFORT_TOKEN_FLOORS = {
    'low': 8192,
    'medium': 16384,
    'high': 32768,
}

_REASONING_ANTHROPIC_MODELS = frozenset({
    'MiniMax-M3.1-Flash-Preview',
    'MiniMax-M3.1-Flash',
})


def normalize_reasoning_effort(effort=None, *, default='low'):
    value = (default if effort is None else str(effort)).strip().lower()
    return value if value in _EFFORT_TOKEN_FLOORS else default


def anthropic_output_settings(model, max_tokens, effort='low'):
    if str(model) in _REASONING_ANTHROPIC_MODELS:
        normalized = normalize_reasoning_effort(effort)
        base_tokens = 4096 if max_tokens is None else int(max_tokens)
        return {
            'max_tokens': max(base_tokens, _EFFORT_TOKEN_FLOORS[normalized]),
            'output_config': {'effort': normalized},
        }
    return {'max_tokens': max_tokens}
