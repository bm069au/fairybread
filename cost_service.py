"""Live Multi-Modal Conversation Cost Metering & Ledger Service for Fairybread.

Meters actual LLM token usage, neural TTS audio duration, speech-to-text audio duration,
and network image generations incrementally in real time, with per-session persistence.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any, Callable

from palace_config import PROVIDER_TOKEN_RATES_PER_1M, get_appdata_root


# Per-model approximate (input_usd_per_1m, output_usd_per_1m) rates
MODEL_TOKEN_RATES_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-4-carbon": (2.00, 10.00),
    "gemini-4-neon": (0.50, 3.00),
    "gemini-helium": (1.50, 7.50),
    "gemini-4-hydrogen": (0.15, 0.60),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gpt-6.3-astra": (8.00, 40.00),
    "gpt-6.2-astra-pro": (15.00, 60.00),
    "gpt-6.2-astra": (8.00, 40.00),
    "gpt-6.2-sol-pro": (4.00, 16.00),
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6-sol": (2.00, 10.00),
    "gpt-sol-latest": (2.00, 10.00),
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-6-luna": (0.10, 0.50),
    "pixtral-large-2502": (2.00, 6.00),
    "daisyrose-27b": (0.25, 0.75),
    "inkling-2-mini": (0.10, 0.40),
    "gpt-5.6-sol": (1.50, 10.00),
    "gpt-5.6-luna": (0.30, 2.00),
    "gpt-5.5": (2.00, 12.00),
    "gpt-5.4": (2.50, 15.00),
    "gpt-5.4-mini": (0.25, 2.00),
    "gpt-5.2": (1.75, 14.00),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5-nano": (0.05, 0.40),
    "gpt-5": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-opus-5-6": (15.00, 75.00),
    "claude-sonnet-5-6": (3.00, 15.00),
    "claude-sonnet-5.5": (3.00, 15.00),
    "grok-4.7": (3.00, 15.00),
    "grok-4.6": (2.00, 10.00),
    "grok-4.5": (1.50, 7.50),
    "grok-4.3": (0.40, 2.00),
    "grok-4.20": (0.20, 1.00),
    "grok-voice-3.0": (2.00, 10.00),
    "deepseek-v4-pro": (0.66, 1.98),
    "deepseek-flash": (0.15, 0.60),
    "deepseek-reasoner": (0.55, 2.19),
    "deepseek-chat": (0.27, 1.10),
    "qwen/qwen3.8-27b": (0.15, 0.60),
    "qwen/": (0.15, 0.60),
    "mistral-large-2411": (2.00, 6.00),
    "mistral-large-latest": (2.00, 6.00),
    "mistral-medium-3.1": (0.40, 2.00),
    "mistral-medium-latest": (0.40, 2.00),
    "mistral-small-3.1": (0.10, 0.30),
    "mistral-small-latest": (0.10, 0.30),
    "codestral-2508": (0.30, 0.90),
    "codestral-latest": (0.30, 0.90),
    "gpt-oss-120b": (0.10, 0.10),
    "command-a-03-2025": (0.00, 0.00),
}

# Approximate per-minute audio & per-render image rates (USD)
TTS_COST_PER_MINUTE_USD: dict[str, float] = {
    "xai:grok-voice-3.0-session": 0.080,
    "xai:grok-voice-3.0": 0.080,
    "xai:ara": 0.080,
    "xai:eve": 0.080,
    "xai:rex": 0.080,
    "xai:sal": 0.080,
    "openai:gpt-realtime-2.1-mini": 0.028,
    "openai:gpt-realtime-2.1": 0.080,
    "openai:gpt-audio-1.5": 0.040,
    "openai:gpt-audio-mini": 0.020,
    "openai:gpt-4o-mini-tts": 0.015,
    "openai:tts-1": 0.015,
    "openrouter:gpt-audio-mini": 0.015,
    "openrouter:gpt-audio": 0.060,
    "gemini:gemini-3.8-flash-lite-tts": 0.012,
    "gemini:gemini-3.8-flash-tts": 0.018,
    "gemini:gemini-2.5-flash-preview-tts": 0.015,
    "system:sapi5": 0.0,
}

# Approximate per-1,000-character neural TTS rates (USD) for char-billed providers
TTS_COST_PER_1K_CHARS_USD: dict[str, float] = {
    "groq:canopylabs/orpheus-v1-english": 0.022,
    "groq:orpheus": 0.022,
    "cartesia:sonic-latest": 0.045,
    "cartesia:sonic-3": 0.045,
    "cartesia:sonic-2": 0.045,
    "cartesia:sonic": 0.045,
    "elevenlabs:": 0.18,
    "deepgram:flux": 0.030,
    "deepgram:aura-2": 0.025,
    "deepgram:aura": 0.020,
    "deepseek:stella": 0.0225,
    "deepseek:tide": 0.0225,
    "deepseek:tts": 0.0225,
}

STT_COST_PER_MINUTE_USD: dict[str, float] = {
    "xai:grok-voice-3.0-session": 0.080,
    "xai:grok-voice-3.0": 0.080,
    "groq:whisper-large-v3-turbo": 0.00067,
    "deepseek:asr": 0.00097,
    "openai:whisper-1": 0.006,
    "gemini:gemini-4-hydrogen": 0.002,
    "gemini:gemini-2.5-flash": 0.002,
    "gemini:gemini-transcribe-1": 0.00233,
    "gemini:gemini-transcribe-live-1": 0.005,
    "gemini:transcribe": 0.002,
}

IMAGE_COST_PER_RENDER_USD: dict[str, float] = {
    "gpt-image-2.6-sunburst": 0.09,
    "gpt-image-2.6-flare": 0.04,
    "chatgpt-image-latest": 0.09,
    "openai/gpt-5.4-image-2": 0.09,
    "openai/gpt-5-image-mini": 0.04,
    "gemini-3-pro-image": 0.06,
    "gemini-3.1-flash-image": 0.03,
    "gpt-image-2": 0.08,
    "flux-1-dev": 0.025,
    "flux-1-schnell": 0.003,
}

_LISTENER_LOCK = threading.RLock()
_COST_LISTENERS: list[Callable[[dict[str, Any]], None]] = []


def estimate_tokens_from_text(text: str) -> int:
    clean = (text or "").strip()
    if not clean:
        return 0
    return max(1, (len(clean) + 3) // 4)


def _usage_attr_optional_int(obj: Any, *names: str) -> int | None:
    if obj is None:
        return None
    saw_zero = False
    for nm in names:
        val = obj.get(nm) if isinstance(obj, dict) else getattr(obj, nm, None)
        if val is not None:
            try:
                iv = int(val)
                if iv > 0:
                    return iv
                if iv == 0:
                    saw_zero = True
            except (TypeError, ValueError):
                continue
    return 0 if saw_zero else None


def _usage_attr_int(obj: Any, *names: str) -> int:
    val = _usage_attr_optional_int(obj, *names)
    return val if val is not None else 0


def extract_sdk_usage_tokens(
    response_obj: Any,
    *,
    prompt_text: str = "",
    output_text: str = "",
) -> tuple[int, int]:
    """Extract (input_tokens, output_tokens) from OpenAI/Gemini/Groq/Mistral/Cerebras/Cohere responses."""
    in_tok = 0
    out_tok = 0

    if response_obj is not None:
        usage = (
            response_obj.get("usage")
            if isinstance(response_obj, dict)
            else getattr(response_obj, "usage", None)
        )
        if usage is None and not isinstance(response_obj, dict):
            usage = getattr(response_obj, "usage_metadata", None)
        if usage is None and not isinstance(response_obj, dict):
            meta = getattr(response_obj, "meta", None)
            if meta is not None:
                usage = getattr(meta, "tokens", None) or getattr(meta, "billed_units", None) or meta
        elif isinstance(response_obj, dict) and usage is None:
            usage = response_obj.get("usage_metadata")

        if usage is not None:
            in_tok = _usage_attr_int(
                usage,
                "input_tokens",
                "prompt_tokens",
                "prompt_token_count",
                "total_input_tokens",
            )
            tool_prompt_tok = _usage_attr_int(
                usage,
                "tool_use_prompt_token_count",
            )
            if tool_prompt_tok > 0:
                in_tok += tool_prompt_tok
            out_tok = _usage_attr_int(
                usage,
                "output_tokens",
                "completion_tokens",
                "candidates_token_count",
                "response_token_count",
                "total_output_tokens",
            )
            # Google Gemini bills thoughts_token_count at the output token rate alongside candidates_token_count
            thoughts_tok = _usage_attr_int(
                usage,
                "thoughts_token_count",
            )
            if thoughts_tok > 0:
                out_tok += thoughts_tok
            # If total_token_count exceeds in_tok + out_tok (e.g. unlabelled thinking/reasoning tokens),
            # reconcile out_tok so billed tokens are never silently dropped.
            total_tok = _usage_attr_int(
                usage,
                "total_token_count",
                "total_tokens",
            )
            if total_tok > (in_tok + out_tok):
                if in_tok == 0 and out_tok > 0:
                    in_tok = total_tok - out_tok
                elif in_tok > 0:
                    out_tok = max(out_tok, total_tok - in_tok)

    if in_tok <= 0 and prompt_text:
        in_tok = estimate_tokens_from_text(prompt_text)
    if out_tok <= 0 and output_text:
        out_tok = estimate_tokens_from_text(output_text)
    return max(0, in_tok), max(0, out_tok)


_MODEL_RATE_KEYS_CACHE: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())


def _lookup_model_rates(provider: str, model: str = "") -> tuple[float, float]:
    global _MODEL_RATE_KEYS_CACHE
    m_low = (model or "").strip().lower()
    if m_low:
        if m_low in MODEL_TOKEN_RATES_PER_1M:
            return MODEL_TOKEN_RATES_PER_1M[m_low]
        raw_keys = tuple(MODEL_TOKEN_RATES_PER_1M.keys())
        cached_raw, sorted_keys = _MODEL_RATE_KEYS_CACHE
        if raw_keys != cached_raw:
            sorted_keys = tuple(sorted(raw_keys, key=len, reverse=True))
            _MODEL_RATE_KEYS_CACHE = (raw_keys, sorted_keys)
        for key in sorted_keys:
            if m_low == key or m_low.startswith(key + "-") or m_low.startswith(key + ":") or m_low.startswith(key + "/"):
                return MODEL_TOKEN_RATES_PER_1M[key]
    p_low = (provider or "").strip().lower()
    return PROVIDER_TOKEN_RATES_PER_1M.get(p_low, (0.25, 1.00))


GEMINI_4_CACHE_WRITE_EFFECTIVE_DATE = (2027, 1, 12)


def estimate_llm_cost_usd(
    provider: str,
    model: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    *,
    cached_input_tokens: int = 0,
    cache_creation_input_tokens: int = 0,
    as_of_date: tuple[int, int, int] | None = None,
) -> float:
    """Estimate LLM turn cost in USD with differential Gemini 4 cache read (-0.95x) and write (+0.25x) accounting.

    Assumes `cached_input_tokens` and `cache_creation_input_tokens` are subsets of `input_tokens`
    (matching Gemini `prompt_token_count` semantics) so tokens are never double-counted.
    Gemini 4 cache-write surcharge (+0.25x) activates on 2027-01-12.
    """
    in_rate, out_rate = _lookup_model_rates(provider, model)
    base_in = max(0, int(input_tokens))
    base_out = max(0, int(output_tokens))
    c_read = min(base_in, max(0, int(cached_input_tokens or 0)))
    c_write = min(base_in, max(0, int(cache_creation_input_tokens or 0)))
    effective_in_tokens = float(base_in) - (0.95 * float(c_read))
    m_low = (model or "").strip().lower()
    if c_write > 0 and m_low.startswith("gemini-4"):
        today_ymd = as_of_date if as_of_date is not None else time.gmtime()[:3]
        if tuple(today_ymd[:3]) >= GEMINI_4_CACHE_WRITE_EFFECTIVE_DATE:
            effective_in_tokens += 0.25 * float(c_write)
    effective_in_tokens = max(0.0, effective_in_tokens)
    return (effective_in_tokens * in_rate + base_out * out_rate) / 1_000_000.0


def estimate_tts_cost_usd(engine: str, duration_sec: float = 0.0, *, char_count: int = 0) -> float:
    dur = max(0.0, float(duration_sec or 0.0))
    chars = max(0, int(char_count or 0))
    if dur <= 0.0 and chars <= 0:
        return 0.0
    eng_low = (engine or "").strip().lower()
    if "system" in eng_low or "sapi" in eng_low or "kokoro" in eng_low:
        return 0.0

    for k in sorted(TTS_COST_PER_1K_CHARS_USD.keys(), key=len, reverse=True):
        if eng_low == k or eng_low.startswith(k):
            effective_chars = float(chars) if chars > 0 else (dur * 15.0)
            return (effective_chars / 1000.0) * TTS_COST_PER_1K_CHARS_USD[k]

    rate_per_min = 0.0
    for k, r in TTS_COST_PER_MINUTE_USD.items():
        if eng_low == k or eng_low.startswith(k):
            rate_per_min = r
            break
    else:
        if eng_low.startswith("gemini:"):
            rate_per_min = 0.012
        elif eng_low.startswith("openai:"):
            rate_per_min = 0.015
        elif eng_low.startswith("xai:") or eng_low.startswith("grok:"):
            rate_per_min = 0.080
    eff_dur = dur if dur > 0.0 else (chars / 15.0)
    return (eff_dur / 60.0) * rate_per_min


def estimate_stt_cost_usd(engine: str, duration_sec: float) -> float:
    dur = max(0.0, float(duration_sec or 0.0))
    if dur <= 0.0:
        return 0.0
    eng_low = (engine or "").strip().lower()
    rate_per_min = STT_COST_PER_MINUTE_USD.get(eng_low)
    if rate_per_min is None:
        if eng_low.startswith("groq:"):
            rate_per_min = 0.00067
        elif eng_low.startswith("openai:"):
            rate_per_min = 0.006
        elif eng_low.startswith("gemini:"):
            rate_per_min = 0.002
        else:
            rate_per_min = 0.002
    return (dur / 60.0) * rate_per_min


def estimate_image_cost_usd(engine: str) -> float:
    eng_low = (engine or "").strip().lower()
    for k, r in IMAGE_COST_PER_RENDER_USD.items():
        if eng_low == k or k in eng_low:
            return r
    return 0.04


def format_usd_compact(amount: float) -> str:
    val = max(0.0, float(amount or 0.0))
    if val == 0.0:
        return "~$0.000"
    if val < 0.01:
        return f"~${val:.4f}"
    if val < 1.0:
        return f"~${val:.3f}"
    return f"~${val:.2f}"


def register_cost_listener(callback: Callable[[dict[str, Any]], None]) -> None:
    if callback is None:
        return
    with _LISTENER_LOCK:
        if callback not in _COST_LISTENERS:
            _COST_LISTENERS.append(callback)


def unregister_cost_listener(callback: Callable[[dict[str, Any]], None]) -> None:
    if callback is None:
        return
    with _LISTENER_LOCK:
        if callback in _COST_LISTENERS:
            _COST_LISTENERS.remove(callback)


def emit_cost_event(event: dict[str, Any]) -> None:
    if not isinstance(event, dict):
        return
    # Ensure the persistent global billing ledger is attached even in headless/MCP/CLI worker processes
    try:
        get_global_billing_ledger()
    except Exception:
        pass
    with _LISTENER_LOCK:
        listeners = list(_COST_LISTENERS)
    for cb in listeners:
        try:
            cb(dict(event))
        except Exception:
            pass


def emit_llm_cost(
    provider: str,
    model: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    *,
    cached_input_tokens: int = 0,
    cache_creation_input_tokens: int = 0,
    prompt_text: str = "",
    output_text: str = "",
    source: str = "chat",
    explicit_cost_usd: float | None = None,
) -> float:
    in_tok = int(input_tokens or 0) or estimate_tokens_from_text(prompt_text)
    out_tok = int(output_tokens or 0) or estimate_tokens_from_text(output_text)
    c_read = max(0, int(cached_input_tokens or 0))
    c_write = max(0, int(cache_creation_input_tokens or 0))
    if explicit_cost_usd is not None:
        try:
            cost = max(0.0, float(explicit_cost_usd))
        except (TypeError, ValueError):
            cost = estimate_llm_cost_usd(
                provider, model, in_tok, out_tok,
                cached_input_tokens=c_read,
                cache_creation_input_tokens=c_write,
            )
    else:
        cost = estimate_llm_cost_usd(
            provider, model, in_tok, out_tok,
            cached_input_tokens=c_read,
            cache_creation_input_tokens=c_write,
        )
    if in_tok > 0 or out_tok > 0 or cost > 0.0:
        emit_cost_event({
            "kind": "llm",
            "provider": (provider or "llm").strip().lower(),
            "model": (model or "").strip(),
            "source": source,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cached_input_tokens": c_read,
            "cache_creation_input_tokens": c_write,
            "cost_usd": cost,
        })
    return cost


def emit_tts_cost(engine: str, duration_sec: float = 0.0, *, char_count: int = 0) -> float:
    dur = max(0.0, float(duration_sec or 0.0))
    chars = max(0, int(char_count or 0))
    cost = estimate_tts_cost_usd(engine, dur, char_count=chars)
    if dur > 0.0 or chars > 0:
        emit_cost_event({
            "kind": "tts",
            "provider": (engine or "tts").split(":", 1)[0].strip().lower(),
            "model": engine,
            "duration_sec": dur,
            "char_count": chars,
            "cost_usd": cost,
        })
    return cost


def emit_stt_cost(engine: str, duration_sec: float) -> float:
    dur = max(0.0, float(duration_sec or 0.0))
    cost = estimate_stt_cost_usd(engine, dur)
    if dur > 0.0:
        emit_cost_event({
            "kind": "stt",
            "provider": (engine or "stt").split(":", 1)[0].strip().lower(),
            "model": engine,
            "duration_sec": dur,
            "cost_usd": cost,
        })
    return cost


def emit_image_cost(engine: str, *, explicit_cost_usd: float | None = None) -> float:
    if explicit_cost_usd is not None:
        try:
            cost = max(0.0, float(explicit_cost_usd))
        except (TypeError, ValueError):
            cost = estimate_image_cost_usd(engine)
    else:
        cost = estimate_image_cost_usd(engine)
    eng_low = (engine or "").lower()
    if "openrouter" in eng_low:
        prov = "openrouter"
    elif any(tok in eng_low for tok in ("gemini", "nano-banana", "nano_banana", "nanobanana", "imagen", "veo")):
        prov = "gemini"
    elif "gpt" in eng_low or "openai" in eng_low:
        prov = "openai"
    elif "flux" in eng_low or "deepinfra" in eng_low:
        prov = "deepinfra"
    else:
        prov = "image"
    emit_cost_event({
        "kind": "image",
        "provider": prov,
        "model": engine,
        "cost_usd": cost,
    })
    return cost


@dataclass
class ConversationCostLedger:
    input_tokens: int = 0
    output_tokens: int = 0
    llm_cost_usd: float = 0.0
    voice_tts_cost_usd: float = 0.0
    voice_tts_seconds: float = 0.0
    voice_stt_cost_usd: float = 0.0
    voice_stt_seconds: float = 0.0
    image_cost_usd: float = 0.0
    image_count: int = 0
    last_event_cost_usd: float = 0.0
    last_event_label: str = ""
    by_provider: dict[str, float] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return max(0, int(self.input_tokens) + int(self.output_tokens))

    @property
    def total_cost_usd(self) -> float:
        return (
            float(self.llm_cost_usd)
            + float(self.voice_tts_cost_usd)
            + float(self.voice_stt_cost_usd)
            + float(self.image_cost_usd)
        )

    def record(self, event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        kind = str(event.get("kind") or "llm").lower()
        cost = max(0.0, float(event.get("cost_usd", 0.0) or 0.0))
        prov = str(event.get("provider") or "other").strip().lower() or "other"

        if kind == "llm":
            self.input_tokens += max(0, int(event.get("input_tokens", 0) or 0))
            self.output_tokens += max(0, int(event.get("output_tokens", 0) or 0))
            self.llm_cost_usd += cost
            self.last_event_label = f"LLM ({prov})"
        elif kind == "tts":
            self.voice_tts_seconds += max(0.0, float(event.get("duration_sec", 0.0) or 0.0))
            self.voice_tts_cost_usd += cost
            self.last_event_label = f"Voice TTS ({prov})"
        elif kind == "stt":
            self.voice_stt_seconds += max(0.0, float(event.get("duration_sec", 0.0) or 0.0))
            self.voice_stt_cost_usd += cost
            self.last_event_label = f"Voice Mic ({prov})"
        elif kind == "image":
            self.image_count += 1
            self.image_cost_usd += cost
            self.last_event_label = f"Image ({event.get('model') or prov})"

        self.last_event_cost_usd = cost
        if cost > 0.0 or prov in self.by_provider:
            self.by_provider[prov] = round(self.by_provider.get(prov, 0.0) + cost, 8)

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": int(self.input_tokens),
            "output_tokens": int(self.output_tokens),
            "llm_cost_usd": round(float(self.llm_cost_usd), 8),
            "voice_tts_cost_usd": round(float(self.voice_tts_cost_usd), 8),
            "voice_tts_seconds": round(float(self.voice_tts_seconds), 3),
            "voice_stt_cost_usd": round(float(self.voice_stt_cost_usd), 8),
            "voice_stt_seconds": round(float(self.voice_stt_seconds), 3),
            "image_cost_usd": round(float(self.image_cost_usd), 8),
            "image_count": int(self.image_count),
            "last_event_cost_usd": round(float(self.last_event_cost_usd), 8),
            "last_event_label": str(self.last_event_label),
            "by_provider": dict(self.by_provider),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> ConversationCostLedger:
        if not isinstance(raw, dict):
            return cls()
        by_p = raw.get("by_provider")
        clean_bp = {
            str(k): max(0.0, float(v or 0.0))
            for k, v in (by_p.items() if isinstance(by_p, dict) else [])
        }
        return cls(
            input_tokens=max(0, int(raw.get("input_tokens", 0) or 0)),
            output_tokens=max(0, int(raw.get("output_tokens", 0) or 0)),
            llm_cost_usd=max(0.0, float(raw.get("llm_cost_usd", 0.0) or 0.0)),
            voice_tts_cost_usd=max(0.0, float(raw.get("voice_tts_cost_usd", 0.0) or 0.0)),
            voice_tts_seconds=max(0.0, float(raw.get("voice_tts_seconds", 0.0) or 0.0)),
            voice_stt_cost_usd=max(0.0, float(raw.get("voice_stt_cost_usd", 0.0) or 0.0)),
            voice_stt_seconds=max(0.0, float(raw.get("voice_stt_seconds", 0.0) or 0.0)),
            image_cost_usd=max(0.0, float(raw.get("image_cost_usd", 0.0) or 0.0)),
            image_count=max(0, int(raw.get("image_count", 0) or 0)),
            last_event_cost_usd=max(0.0, float(raw.get("last_event_cost_usd", 0.0) or 0.0)),
            last_event_label=str(raw.get("last_event_label", "") or ""),
            by_provider=clean_bp,
        )

    def format_bottom_bar(self) -> str:
        tot = self.total_tokens
        tok_str = f"{tot / 1000.0:.1f}k" if (tot == 0 or tot >= 1000) else f"{tot}"
        return f"Tokens: {tok_str} · Conv: {format_usd_compact(self.total_cost_usd)}"

    def format_tooltip(self) -> str:
        voice_total = self.voice_tts_cost_usd + self.voice_stt_cost_usd
        lines = [
            "Live Conversation Cost Estimate (API Usage):",
            f"• Total Estimated Cost: {format_usd_compact(self.total_cost_usd)} USD",
            f"• Chat & Voice LLMs: {format_usd_compact(self.llm_cost_usd)} ({self.input_tokens:,} in / {self.output_tokens:,} out tokens)",
            f"• Voice Audio: {format_usd_compact(voice_total)} (TTS {self.voice_tts_seconds:.1f}s · Mic {self.voice_stt_seconds:.1f}s)",
            f"• Images: {format_usd_compact(self.image_cost_usd)} ({self.image_count} render(s))",
        ]
        if self.last_event_label:
            lines.append(f"• Last Step: {self.last_event_label} ({format_usd_compact(self.last_event_cost_usd)})")
        if self.by_provider:
            top_p = sorted(self.by_provider.items(), key=lambda kv: kv[1], reverse=True)[:5]
            lines.append("• By Provider: " + ", ".join(f"{k} {format_usd_compact(v)}" for k, v in top_p))
        lines.append("Note: Estimated from real API token/audio/image counts and model rate table.")
        return "\n".join(lines)


class GlobalBillingLedger:
    """Persistent cumulative + per-provider resettable cycle spend ledger (%LOCALAPPDATA%\\Palace\\billing_ledger.json)."""

    def __init__(self, path: Path | None = None, *, persist: bool | None = None):
        self.path = Path(path) if path is not None else (get_appdata_root() / "billing_ledger.json")
        if persist is None:
            in_tests = ("unittest" in sys.modules) or (os.environ.get("QT_QPA_PLATFORM") == "offscreen")
            self._persist = (path is not None) or (not in_tests)
        else:
            self._persist = bool(persist)
        self._lock = threading.RLock()
        self.lifetime_total_usd: float = 0.0
        self.lifetime_llm_usd: float = 0.0
        self.lifetime_image_usd: float = 0.0
        self.lifetime_tts_usd: float = 0.0
        self.lifetime_stt_usd: float = 0.0
        self.lifetime_image_count: int = 0
        self.providers: dict[str, dict[str, Any]] = {}
        self.load()

    def _acquire_file_lock(self, timeout_sec: float = 2.0) -> Path | None:
        if not self._persist:
            return None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_p = self.path.with_name(self.path.name + ".lock")
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(lock_p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, f"{os.getpid()}".encode("ascii"))
                finally:
                    os.close(fd)
                return lock_p
            except FileExistsError:
                try:
                    if lock_p.exists() and (time.time() - lock_p.stat().st_mtime) > 10.0:
                        lock_p.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.025)
            except OSError:
                return None
        return None

    @staticmethod
    def _release_file_lock(lock_p: Path | None) -> None:
        if lock_p is not None:
            try:
                lock_p.unlink(missing_ok=True)
            except OSError:
                pass

    def load(self) -> bool:
        with self._lock:
            if not self._persist or not self.path.is_file():
                return True
            raw = None
            for attempt in range(8):
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8", errors="replace"))
                    break
                except (PermissionError, OSError):
                    time.sleep(0.03 * (attempt + 1))
                except Exception:
                    return False
            if not isinstance(raw, dict):
                return False
            self.lifetime_total_usd = max(0.0, float(raw.get("lifetime_total_usd", 0.0) or 0.0))
            self.lifetime_llm_usd = max(0.0, float(raw.get("lifetime_llm_usd", 0.0) or 0.0))
            self.lifetime_image_usd = max(0.0, float(raw.get("lifetime_image_usd", 0.0) or 0.0))
            self.lifetime_tts_usd = max(0.0, float(raw.get("lifetime_tts_usd", 0.0) or 0.0))
            self.lifetime_stt_usd = max(0.0, float(raw.get("lifetime_stt_usd", 0.0) or 0.0))
            self.lifetime_image_count = max(0, int(raw.get("lifetime_image_count", 0) or 0))
            raw_provs = raw.get("providers") if isinstance(raw.get("providers"), dict) else {}
            clean_provs: dict[str, dict[str, Any]] = {}
            for pname, pdata in raw_provs.items():
                if not isinstance(pdata, dict):
                    continue
                pn = str(pname).strip().lower()
                if not pn:
                    continue
                hist = pdata.get("payment_history")
                clean_provs[pn] = {
                    "cycle_usd": max(0.0, float(pdata.get("cycle_usd", 0.0) or 0.0)),
                    "cycle_llm_usd": max(0.0, float(pdata.get("cycle_llm_usd", 0.0) or 0.0)),
                    "cycle_image_usd": max(0.0, float(pdata.get("cycle_image_usd", 0.0) or 0.0)),
                    "cycle_voice_usd": max(0.0, float(pdata.get("cycle_voice_usd", 0.0) or 0.0)),
                    "lifetime_usd": max(0.0, float(pdata.get("lifetime_usd", 0.0) or 0.0)),
                    "last_reset_at": str(pdata.get("last_reset_at") or ""),
                    "payment_history": list(hist[-20:]) if isinstance(hist, list) else [],
                }
            self.providers = clean_provs
            return True

    def save(self) -> None:
        with self._lock:
            if not self._persist:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema_version": 1,
                "updated_at": datetime.now().astimezone().isoformat(),
                "lifetime_total_usd": round(self.lifetime_total_usd, 8),
                "lifetime_llm_usd": round(self.lifetime_llm_usd, 8),
                "lifetime_image_usd": round(self.lifetime_image_usd, 8),
                "lifetime_tts_usd": round(self.lifetime_tts_usd, 8),
                "lifetime_stt_usd": round(self.lifetime_stt_usd, 8),
                "lifetime_image_count": int(self.lifetime_image_count),
                "providers": self.providers,
            }
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=str(self.path.parent),
            )
            tmp = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, self.path)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass

    def _ensure_provider_unlocked(self, prov: str) -> dict[str, Any]:
        pn = (prov or "other").strip().lower() or "other"
        if pn not in self.providers:
            self.providers[pn] = {
                "cycle_usd": 0.0,
                "cycle_llm_usd": 0.0,
                "cycle_image_usd": 0.0,
                "cycle_voice_usd": 0.0,
                "lifetime_usd": 0.0,
                "last_reset_at": "",
                "payment_history": [],
            }
        return self.providers[pn]

    def record(self, event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        kind = str(event.get("kind") or "llm").lower()
        cost = max(0.0, float(event.get("cost_usd", 0.0) or 0.0))
        prov = str(event.get("provider") or "other").strip().lower() or "other"
        with self._lock:
            lock_p = self._acquire_file_lock()
            try:
                loaded_ok = self.load()
                if not loaded_ok and self._persist and self.path.is_file():
                    # Never overwrite an existing billing ledger with stale/zeroed RAM if disk read failed!
                    return
                self.lifetime_total_usd += cost
                entry = self._ensure_provider_unlocked(prov)
                entry["cycle_usd"] = round(float(entry.get("cycle_usd", 0.0)) + cost, 8)
                entry["lifetime_usd"] = round(float(entry.get("lifetime_usd", 0.0)) + cost, 8)
                if kind == "llm":
                    self.lifetime_llm_usd += cost
                    entry["cycle_llm_usd"] = round(float(entry.get("cycle_llm_usd", 0.0)) + cost, 8)
                elif kind == "image":
                    self.lifetime_image_count += 1
                    self.lifetime_image_usd += cost
                    entry["cycle_image_usd"] = round(float(entry.get("cycle_image_usd", 0.0)) + cost, 8)
                elif kind == "tts":
                    self.lifetime_tts_usd += cost
                    entry["cycle_voice_usd"] = round(float(entry.get("cycle_voice_usd", 0.0)) + cost, 8)
                elif kind == "stt":
                    self.lifetime_stt_usd += cost
                    entry["cycle_voice_usd"] = round(float(entry.get("cycle_voice_usd", 0.0)) + cost, 8)
                self.save()
            finally:
                self._release_file_lock(lock_p)

    def mark_provider_paid(self, provider_name: str, note: str = "") -> dict[str, Any]:
        pn = (provider_name or "").strip().lower()
        if not pn:
            raise ValueError("Provider name required.")
        with self._lock:
            self.load()
            entry = self._ensure_provider_unlocked(pn)
            prev_cycle = float(entry.get("cycle_usd", 0.0) or 0.0)
            now_iso = datetime.now().astimezone().isoformat()
            hist = list(entry.get("payment_history") or [])
            hist.append({
                "paid_at": now_iso,
                "cleared_cycle_usd": round(prev_cycle, 8),
                "note": str(note or "").strip()[:160],
            })
            entry["payment_history"] = hist[-20:]
            entry["cycle_usd"] = 0.0
            entry["cycle_llm_usd"] = 0.0
            entry["cycle_image_usd"] = 0.0
            entry["cycle_voice_usd"] = 0.0
            entry["last_reset_at"] = now_iso
            self.save()
            return dict(entry)

    def set_provider_cycle_usd(self, provider_name: str, new_cycle_usd: float, note: str = "") -> dict[str, Any]:
        """Manually calibrate/sync a provider's current cycle spend to match actual provider console billing."""
        pn = (provider_name or "").strip().lower()
        if not pn:
            raise ValueError("Provider name required.")
        target = round(max(0.0, float(new_cycle_usd or 0.0)), 8)
        with self._lock:
            self.load()
            entry = self._ensure_provider_unlocked(pn)
            prev_cycle = float(entry.get("cycle_usd", 0.0) or 0.0)
            delta = round(target - prev_cycle, 8)
            now_iso = datetime.now().astimezone().isoformat()
            entry["cycle_usd"] = target
            if delta >= 0.0:
                entry["cycle_llm_usd"] = round(float(entry.get("cycle_llm_usd", 0.0)) + delta, 8)
                entry["lifetime_usd"] = round(float(entry.get("lifetime_usd", 0.0)) + delta, 8)
                self.lifetime_llm_usd = round(self.lifetime_llm_usd + delta, 8)
                self.lifetime_total_usd = round(self.lifetime_total_usd + delta, 8)
            else:
                # Scale sub-buckets proportionally when syncing downward
                if prev_cycle > 0.0:
                    ratio = target / prev_cycle
                    entry["cycle_llm_usd"] = round(float(entry.get("cycle_llm_usd", 0.0)) * ratio, 8)
                    entry["cycle_image_usd"] = round(float(entry.get("cycle_image_usd", 0.0)) * ratio, 8)
                    entry["cycle_voice_usd"] = round(float(entry.get("cycle_voice_usd", 0.0)) * ratio, 8)
                else:
                    entry["cycle_llm_usd"] = target
            hist = list(entry.get("payment_history") or [])
            hist.append({
                "paid_at": now_iso,
                "synced_from_usd": round(prev_cycle, 8),
                "synced_to_usd": target,
                "note": str(note or "Manual console sync").strip()[:160],
            })
            entry["payment_history"] = hist[-20:]
            self.save()
            return dict(entry)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self.load()
            return {
                "lifetime_total_usd": self.lifetime_total_usd,
                "lifetime_llm_usd": self.lifetime_llm_usd,
                "lifetime_image_usd": self.lifetime_image_usd,
                "lifetime_tts_usd": self.lifetime_tts_usd,
                "lifetime_stt_usd": self.lifetime_stt_usd,
                "lifetime_voice_usd": self.lifetime_tts_usd + self.lifetime_stt_usd,
                "lifetime_image_count": self.lifetime_image_count,
                "providers": {k: dict(v) for k, v in self.providers.items()},
            }


_GLOBAL_BILLING_LEDGER: GlobalBillingLedger | None = None
_GLOBAL_LEDGER_LOCK = threading.RLock()


def get_global_billing_ledger() -> GlobalBillingLedger:
    global _GLOBAL_BILLING_LEDGER
    with _GLOBAL_LEDGER_LOCK:
        if _GLOBAL_BILLING_LEDGER is None:
            _GLOBAL_BILLING_LEDGER = GlobalBillingLedger()
            register_cost_listener(_GLOBAL_BILLING_LEDGER.record)
        return _GLOBAL_BILLING_LEDGER
