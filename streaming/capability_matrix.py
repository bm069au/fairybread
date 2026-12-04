"""Route-level objective capability metadata + routing helpers.

Standalone: `palace_config.py` imports from here so the ladder can be enriched
without a risky inline diff. The matrix is intentionally dict-based so it can
be JSON-serialized / unit-tested / hot-reloaded.

Tick scale:
    1  entry / fastest
    2  light
    3  moderate
    4  high balanced
    5  deep pro
    6  rocket scientist / frontier
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

DOMAINS: tuple[str, ...] = (
    "coding",
    "architecture",
    "reasoning",
    "synthesis",
    "fast_chat",
    "vision",
    "voice",
)

def _cap(max_tick: int, **overrides: int) -> dict[str, Any]:
    """Build a capability record with per-domain tick totals.

    `fast_chat` defaults to `max_tick` (most models can chat); every other
    domain defaults to 0 unless explicitly set.
    """
    domain_ticks: dict[str, int] = {d: 0 for d in DOMAINS}
    domain_ticks["fast_chat"] = int(max_tick)
    for k, v in overrides.items():
        if k in DOMAINS:
            domain_ticks[k] = max(0, min(6, int(v)))
    return {
        "max_capability_tick": int(max_tick),
        "domain_ticks": domain_ticks,
    }

MODEL_CAPABILITY_MATRIX: dict[tuple[str, str], dict[str, Any]] = {
    # ------------------------------------------------------------------ #
    # OpenAI
    # ------------------------------------------------------------------ #
    ("openai", "gpt-4o-mini"): _cap(1, coding=1, fast_chat=1),
    ("openai", "gpt-5-mini"): _cap(2, coding=2, reasoning=2),
    ("openai", "gpt-5.4"): _cap(3, coding=3, reasoning=3, synthesis=3, architecture=2),
    ("openai", "gpt-6-luna"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=3),
    ("openai", "gpt-6.1-terra"): _cap(5, coding=5, reasoning=5, synthesis=5, architecture=5, vision=4),
    ("openai", "gpt-6.2-sol"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=5),

    # ------------------------------------------------------------------ #
    # Gemini
    # ------------------------------------------------------------------ #
    ("gemini", "gemini-3.5-flash-lite"): _cap(1, coding=1),
    ("gemini", "gemini-3.5-flash"): _cap(2, coding=2, reasoning=2),
    ("gemini", "gemini-3.8-flash"): _cap(3, coding=3, reasoning=3, synthesis=3, vision=3),
    ("gemini", "gemini-4-hydrogen"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=4),
    ("gemini", "gemini-4-neon"): _cap(5, coding=5, reasoning=5, synthesis=5, architecture=5, vision=5),
    ("gemini", "gemini-4-carbon"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=6),
    # Legacy aliases preserved for historical lookups
    ("gemini", "gemini-2.5-flash-lite"): _cap(1, coding=1),
    ("gemini", "gemini-2.5-flash"): _cap(2, coding=2, reasoning=2),
    ("gemini", "gemini-2.5-pro"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=4),

    # ------------------------------------------------------------------ #
    # DeepSeek
    # ------------------------------------------------------------------ #
    ("deepseek", "deepseek-flash"): _cap(2, coding=2, reasoning=2),
    ("deepseek", "deepseek-chat"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3),
    ("deepseek", "deepseek-reasoner"): _cap(5, coding=4, reasoning=5, synthesis=5, architecture=4),
    ("deepseek", "deepseek-v4-pro"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6),

    # ------------------------------------------------------------------ #
    # Mistral
    # ------------------------------------------------------------------ #
    ("mistral", "ministral-14b-latest"): _cap(1, coding=1),
    ("mistral", "mistral-small-latest"): _cap(2, coding=2, reasoning=2),
    ("mistral", "mistral-medium-latest"): _cap(3, coding=3, reasoning=3, synthesis=3, architecture=2),
    ("mistral", "mistral-medium-3.5"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=3),
    ("mistral", "magistral-medium-latest"): _cap(4, coding=3, reasoning=4, synthesis=4, architecture=2),
    # Codestral: coding=5 only, architecture stays low (per spec).
    ("mistral", "codestral-latest"): _cap(5, coding=5, architecture=2, synthesis=3),
    ("mistral", "mistral-code-latest"): _cap(5, coding=6, reasoning=5, synthesis=4, architecture=5),
    ("mistral", "mistral-large-2512"): _cap(5, coding=5, reasoning=5, synthesis=5, architecture=5, vision=4),
    # Mistral Large / Large 4: frontier flagship (tick 6).
    ("mistral", "mistral-large-latest"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=5),
    ("mistral", "mistral-large-4"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=5),

    # ------------------------------------------------------------------ #
    # Qwen (native)
    # ------------------------------------------------------------------ #
    ("qwen", "Qwen/Qwen3.8-Flash"): _cap(2, coding=2, reasoning=2),
    ("qwen", "Qwen/Qwen3.8-27B"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=4),
    ("qwen", "Qwen/Qwen3-32B"): _cap(3, coding=3, reasoning=3, synthesis=3, vision=3),
    ("qwen", "Qwen/Qwen3.8-Max"): _cap(5, coding=5, reasoning=5, synthesis=5, architecture=5, vision=5),
    ("qwen", "Qwen/Qwen4-Max"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=6),
    ("qwen", "qwen4-max"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=6),

    # ------------------------------------------------------------------ #
    # Groq — hard-capped at tick 4 (no tick 5–6 coding/architecture)
    # ------------------------------------------------------------------ #
    ("groq", "openai/gpt-oss-120b"): _cap(4, coding=4, reasoning=4, synthesis=3, architecture=4),
    ("groq", "openai/gpt-oss-20b"): _cap(2, coding=2, reasoning=2),
    ("groq", "qwen/qwen3.8-27b"): _cap(3, coding=3, reasoning=3, synthesis=3),

    # ------------------------------------------------------------------ #
    # Cerebras — hard-capped at tick 4 (no tick 5–6 coding/architecture)
    # ------------------------------------------------------------------ #
    ("cerebras", "gpt-oss-120b"): _cap(4, coding=4, reasoning=4, synthesis=3, architecture=4),
    ("cerebras", "qwen-3-32b"): _cap(3, coding=3, reasoning=3, synthesis=3),
    ("cerebras", "llama-3.3-70b"): _cap(3, coding=3, reasoning=3),
    ("cerebras", "llama3.1-8b"): _cap(2, coding=2),

    # ------------------------------------------------------------------ #
    # Cohere — strong chat/RAG/synthesis, not frontier 5–6 architecture/coding
    # ------------------------------------------------------------------ #
    ("cohere", "command-a-03-2025"): _cap(4, coding=3, reasoning=3, synthesis=4, architecture=2, vision=2),
    ("cohere", "command-r-plus-08-2024"): _cap(3, coding=2, reasoning=3, synthesis=3, architecture=1),
    ("cohere", "command-r-08-2024"): _cap(2, coding=1, reasoning=2, synthesis=2),

    # ------------------------------------------------------------------ #
    # xAI
    # ------------------------------------------------------------------ #
    ("xai", "grok-2-latest"): _cap(2, coding=2, reasoning=2),
    ("xai", "grok-3-mini"): _cap(3, coding=3, reasoning=3, synthesis=3),
    ("xai", "grok-3"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=4),
    ("xai", "grok-4"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=5),

    # ------------------------------------------------------------------ #
    # Anthropic — claude-3-7-sonnet is deep on reasoning/synthesis
    # ------------------------------------------------------------------ #
    ("anthropic", "claude-3-5-haiku-latest"): _cap(2, coding=2, reasoning=2, synthesis=2),
    ("anthropic", "claude-3-5-sonnet-latest"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=4),
    ("anthropic", "claude-3-7-sonnet-latest"): _cap(6, coding=5, reasoning=6, synthesis=6, architecture=5, vision=5),

    # ------------------------------------------------------------------ #
    # OpenRouter (composite — model IDs are namespaced)
    # ------------------------------------------------------------------ #
    ("openrouter", "qwen/qwen3-32b"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=4),
    ("openrouter", "openai/gpt-6.2-sol-pro"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=5),
    ("openrouter", "openai/gpt-6.2-astra-pro"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=5),
    ("openrouter", "openai/gpt-6.2-astra"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6, vision=5),
    ("openrouter", "google/gemini-4-neon"): _cap(5, coding=5, reasoning=5, synthesis=5, architecture=5, vision=5),
    ("openrouter", "google/gemini-3.8-flash"): _cap(3, coding=3, reasoning=3, synthesis=3, vision=3),
    ("openrouter", "google/gemini-4-hydrogen"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=4),
    ("openrouter", "google/gemini-2.5-pro"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3, vision=4),
    ("openrouter", "mistralai/mistral-large-2411"): _cap(5, coding=5, reasoning=4, synthesis=5, architecture=5),
    ("openrouter", "mistralai/mistral-medium-3.1"): _cap(3, coding=3, reasoning=3, synthesis=3, architecture=2),
    ("openrouter", "mistralai/pixtral-large-2502"): _cap(4, coding=3, reasoning=3, synthesis=3, vision=4),
    ("openrouter", "anthropic/claude-3.7-sonnet"): _cap(6, coding=5, reasoning=6, synthesis=6, architecture=5, vision=5),
    ("openrouter", "deepseek/deepseek-r1"): _cap(5, coding=4, reasoning=5, synthesis=5, architecture=4),
    ("openrouter", "deepseek/deepseek-v4-pro"): _cap(6, coding=6, reasoning=6, synthesis=6, architecture=6),
    ("openrouter", "radixark/daisyrose-27b"): _cap(2, voice=2),
    ("openrouter", "thinkingmachines/inkling-2-mini"): _cap(2),

    # ------------------------------------------------------------------ #
    # Local Ollama ($0.00 local inference; light/moderate tiers)
    # ------------------------------------------------------------------ #
    ("ollama", "gemma3:4b"): _cap(2, coding=2, reasoning=2, synthesis=2, vision=2),
    ("ollama", "qwen3:8b"): _cap(3, coding=3, reasoning=3, synthesis=3),
    ("ollama", "gemma3:12b"): _cap(3, coding=3, reasoning=3, synthesis=3, vision=3),
    ("ollama", "qwen3:14b"): _cap(4, coding=4, reasoning=4, synthesis=4, architecture=3),
}

# --------------------------------------------------------------------------- #
# Routing helpers
# --------------------------------------------------------------------------- #
@dataclass
class RouteCandidate:
    provider: str
    model: str
    tick: int
    short: str
    domain_ticks: dict[str, int] = field(default_factory=dict)
    max_capability_tick: int = 1

_PROVIDER_ALIASES: dict[str, str] = {
    "grok": "xai",
    "claude": "anthropic",
    "google": "gemini",
    "x": "xai",
}

def _normalize_provider(name: str) -> str:
    p = (name or "").strip().lower()
    return _PROVIDER_ALIASES.get(p, p)

def _default_ladder_map() -> dict[str, list[dict[str, Any]]]:
    """Lazily pull `PROVIDER_MODEL_LADDER` from `palace_config` (soft dependency)."""
    try:
        from palace_config import PROVIDER_MODEL_LADDER  # type: ignore

        return PROVIDER_MODEL_LADDER  # type: ignore[return-value]
    except Exception:
        return {}

def _candidate_for(
    provider: str,
    entry: dict[str, Any],
    *,
    target_tick: int,
    hard_floor_tick: int,
    required_domains: tuple[str, ...],
    unknown_fails_closed: bool,
) -> RouteCandidate | None:
    try:
        tick = int(entry.get("tick", 0) or 0)
    except (TypeError, ValueError):
        return None
    model = str(entry.get("model", ""))
    if not model or tick <= 0:
        return None
    if tick > target_tick or tick < hard_floor_tick:
        return None

    cap = MODEL_CAPABILITY_MATRIX.get((provider, model))
    if cap is None:
        if unknown_fails_closed and hard_floor_tick >= 5:
            return None  # fail closed on unknown models for frontier floors
        cap = {"max_capability_tick": tick, "domain_ticks": {"fast_chat": tick}}

    try:
        cap_max = int(cap.get("max_capability_tick", tick))
    except (TypeError, ValueError):
        cap_max = tick
    eff_max = min(tick, cap_max)
    if eff_max < hard_floor_tick:
        return None

    domain_ticks_d = dict(cap.get("domain_ticks", {}))
    if required_domains:
        try:
            worst = min(int(domain_ticks_d.get(d, 0)) for d in required_domains)
        except (TypeError, ValueError):
            return None
        if worst < hard_floor_tick:
            return None

    return RouteCandidate(
        provider=provider,
        model=model,
        tick=tick,
        short=str(entry.get("short", model)),
        domain_ticks=domain_ticks_d,
        max_capability_tick=eff_max,
    )

def resolve_eligible_routes(
    provider_names: str | Iterable[str],
    *,
    target_tick: int,
    hard_floor_tick: int,
    required_domains: tuple[str, ...] = (),
    ladder_map: dict[str, list[dict[str, Any]]] | None = None,
    unknown_fails_closed: bool = True,
) -> list[RouteCandidate]:
    """Return eligible routes sorted by highest ladder tick first.

    `target_tick` caps the initial dispatch rung; `hard_floor_tick` is the
    separate objective capability floor enforced `conjunctively` across
    `required_domains` (i.e. `min(domain_ticks[d] for d in required_domains)
    >= hard_floor_tick`). Unknown models fail closed at high floors.
    """
    if isinstance(provider_names, str):
        provider_names = (provider_names,)
    target_tick = max(1, int(target_tick))
    hard_floor_tick = max(1, int(hard_floor_tick))
    domains = tuple(required_domains or ())
    ladders = ladder_map if ladder_map is not None else _default_ladder_map()

    out: list[RouteCandidate] = []
    for raw_name in provider_names:
        prov = _normalize_provider(raw_name)
        for entry in ladders.get(prov, ()) or ():
            cand = _candidate_for(
                prov,
                entry,
                target_tick=target_tick,
                hard_floor_tick=hard_floor_tick,
                required_domains=domains,
                unknown_fails_closed=unknown_fails_closed,
            )
            if cand is not None:
                out.append(cand)

    out.sort(key=lambda c: (-c.tick, -c.max_capability_tick, c.provider, c.model))
    return out

def get_step_down_route(
    provider: str,
    model: str,
    *,
    hard_floor_tick: int,
    required_domains: tuple[str, ...] = (),
    ladder_map: dict[str, list[dict[str, Any]]] | None = None,
    unknown_fails_closed: bool = True,
) -> RouteCandidate | None:
    """One-rung (`tick-1`) same-family step-down that still satisfies
    `hard_floor_tick`. Returns `None` if the step is below the floor.
    """
    prov = _normalize_provider(provider)
    ladders = ladder_map if ladder_map is not None else _default_ladder_map()
    ladder = ladders.get(prov, ()) or ()
    hard_floor_tick = max(1, int(hard_floor_tick))

    current_tick: int | None = None
    for entry in ladder:
        if str(entry.get("model", "")) == model:
            try:
                current_tick = int(entry.get("tick", 0) or 0)
            except (TypeError, ValueError):
                current_tick = None
            break
    if current_tick is None:
        return None

    next_tick = current_tick - 1
    if next_tick < hard_floor_tick:
        return None

    for entry in ladder:
        try:
            if int(entry.get("tick", 0) or 0) == next_tick:
                cand = _candidate_for(
                    prov,
                    entry,
                    target_tick=next_tick,
                    hard_floor_tick=hard_floor_tick,
                    required_domains=tuple(required_domains or ()),
                    unknown_fails_closed=unknown_fails_closed,
                )
                if cand is not None:
                    return cand
        except (TypeError, ValueError):
            continue
    return None
