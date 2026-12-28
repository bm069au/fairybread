"""Direct 1-Step xAI Grok Realtime Voice Session + Native C++ WASAPI AEC Bridge for Fairybread.

Provides true speech-to-speech full-duplex conversation over wss://api.x.ai/v1/realtime
(voices: Ara, Eve, Rex, Sal) with:
- Native C++ x64 WASAPI Communications AEC + Speaker Loopback echo gate (fairybread_audio_aec.dll),
- KoljaB/RealtimeVoiceChat transcript similarity echo firewall so the AI never talks to itself,
- Full live Fairybread tools: web_search, get_weather, github_search, web_fetch,
  find_and_build_tool, recall_memory, save_memory, list_drive_files, read_drive_file,
  write_drive_file, and run_desktop_command.
"""
from __future__ import annotations

import asyncio
import base64
from collections import deque
import ctypes
import difflib
import json
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time
from typing import Any, Callable

from access_policy import evaluate_command_access, evaluate_path_access, load_access_permissions
from cost_service import emit_cost_event, emit_llm_cost, emit_tts_cost
from credential_store import CredentialStore
from palace_config import (
    CONFIG_PATH,
    format_personalization_prompt_block,
    get_provider_attribution,
    is_context_memory_enabled,
)
from tool_registry import get_default_registry, run_subprocess_bounded, validate_safe_path

XAI_REALTIME_URL = "wss://api.x.ai/v1/realtime"
XAI_REALTIME_VOICES: list[tuple[str, str]] = [
    ("Ara", "Ara — Warm, Witty Female (Grok Default)"),
    ("Eve", "Eve — Calm, Expressive Female"),
    ("Rex", "Rex — Clear, Confident Male"),
    ("Sal", "Sal — Smooth, Relaxed Male"),
]
_VALID_XAI_VOICES = {v[0].lower(): v[0] for v in XAI_REALTIME_VOICES}
_WAVE_BAR_CHARS = "▁▂▃▄▅▆▇█"
_GROK_STOP_COMMANDS: set[str] = {
    "stop",
    "stop talking",
    "quiet",
    "be quiet",
    "hold on",
    "pause",
    "wait",
    "wait a second",
    "shut up",
    "enough",
    "ara stop",
    "grok stop",
    "eve stop",
    "rex stop",
    "sal stop",
    "stop ara",
    "stop grok",
    "hush",
}


def compute_xai_vad_threshold(interruption_sensitivity: int) -> float:
    """Map Fairybread's 0..100 interruption_sensitivity slider to xAI server_vad threshold."""
    sens = max(0, min(100, int(interruption_sensitivity if interruption_sensitivity is not None else 35)))
    return round(max(0.32, min(0.78, 0.74 - (sens * 0.004))), 2)


def is_spoken_stop_command(text: str, extra_stop_phrases: list[str] | None = None) -> bool:
    """Return True when a short user utterance is a direct command to stop speaking immediately."""
    norm = " ".join(re.findall(r"[a-z0-9']+", str(text or "").lower())).strip()
    if not norm:
        return False
    allowed = set(_GROK_STOP_COMMANDS)
    for phrase in extra_stop_phrases or []:
        p_norm = " ".join(re.findall(r"[a-z0-9']+", str(phrase or "").lower())).strip()
        if p_norm:
            allowed.add(p_norm)
    if norm in allowed:
        return True
    words = norm.split()
    stop_vocab = {
        "stop", "quiet", "hush", "pause", "wait", "hold", "on", "a", "sec", "second",
        "it", "now", "please", "talking", "speaking", "hey", "ok", "okay",
        "ara", "grok", "eve", "rex", "sal", "shut", "up", "enough", "be",
    }
    has_core_stop = any(w in {"stop", "quiet", "hush", "pause", "enough"} for w in words) or ("hold" in words and "on" in words) or ("shut" in words and "up" in words)
    if len(words) <= 5 and has_core_stop and all(w in stop_vocab for w in words):
        return True
    return False


def resolve_xai_voice_name(raw_voice: str | None) -> str:
    v = str(raw_voice or "Ara").strip().lower()
    return _VALID_XAI_VOICES.get(v, "Ara")


def _level_to_bars(level_pct: int) -> str:
    lvl = max(0, min(100, int(level_pct or 0)))
    if lvl <= 2:
        return "▁▁▁▁▁▁"
    out = []
    factors = (0.55, 0.80, 1.00, 0.90, 0.70, 0.50)
    for f in factors:
        idx = min(len(_WAVE_BAR_CHARS) - 1, int((lvl * f / 100.0) * len(_WAVE_BAR_CHARS)))
        out.append(_WAVE_BAR_CHARS[max(0, idx)])
    return "".join(out)


class NativeWasapiAecWrapper:
    """Thin ctypes wrapper around fairybread_audio_aec.dll (Windows WASAPI Communications + Loopback AEC)."""

    _dll_cache: Any = None
    _dll_lock = threading.Lock()

    @classmethod
    def _load_dll(cls) -> Any:
        if os.name != "nt" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return None
        with cls._dll_lock:
            if cls._dll_cache is not None:
                return cls._dll_cache
            candidates = [
                Path(__file__).resolve().parent / "fairybread_audio_aec.dll",
            ]
            meipass = getattr(sys, "_MEIPASS", "")
            if meipass:
                candidates.insert(0, Path(meipass) / "fairybread_audio_aec.dll")
            for cand in candidates:
                if cand.is_file():
                    try:
                        dll = ctypes.CDLL(str(cand))
                        dll.fb_aec_create.restype = ctypes.c_void_p
                        dll.fb_aec_create.argtypes = [ctypes.c_int, ctypes.c_int]
                        dll.fb_aec_start.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
                        dll.fb_aec_start.restype = ctypes.c_int
                        dll.fb_aec_read_pcm24k.argtypes = [
                            ctypes.c_void_p,
                            ctypes.POINTER(ctypes.c_int16),
                            ctypes.c_int,
                        ]
                        dll.fb_aec_read_pcm24k.restype = ctypes.c_int
                        dll.fb_aec_get_telemetry.argtypes = [
                            ctypes.c_void_p,
                            ctypes.POINTER(ctypes.c_int),
                            ctypes.POINTER(ctypes.c_int),
                            ctypes.POINTER(ctypes.c_int),
                            ctypes.POINTER(ctypes.c_int),
                        ]
                        dll.fb_aec_set_muted.argtypes = [ctypes.c_void_p, ctypes.c_int]
                        dll.fb_aec_set_params.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
                        dll.fb_aec_stop.argtypes = [ctypes.c_void_p]
                        dll.fb_aec_destroy.argtypes = [ctypes.c_void_p]
                        cls._dll_cache = dll
                        return dll
                    except Exception:
                        continue
            return None

    def __init__(self, gain_percent: int = 150, barge_sensitivity: int = 35):
        self._dll = self._load_dll()
        self._handle = None
        if self._dll is not None:
            self._handle = self._dll.fb_aec_create(int(gain_percent), int(barge_sensitivity))
        self._read_buf = (ctypes.c_int16 * 9600)()  # up to 400ms @ 24kHz

    @property
    def available(self) -> bool:
        return bool(self._dll is not None and self._handle)

    def start(self) -> tuple[bool, str]:
        if not self.available:
            return False, "fairybread_audio_aec.dll not available"
        dev_buf = ctypes.create_unicode_buffer(256)
        ok = int(self._dll.fb_aec_start(self._handle, dev_buf, 256))
        if ok <= 0:
            return False, "Could not open Windows WASAPI microphone."
        return True, (dev_buf.value or "Windows WASAPI Communications Mic")

    def read_pcm24k_bytes(self, max_samples: int = 2400) -> bytes:
        if not self.available:
            return b""
        cap = max(160, min(9600, int(max_samples)))
        n = int(self._dll.fb_aec_read_pcm24k(self._handle, self._read_buf, cap))
        if n <= 0:
            return b""
        return ctypes.string_at(self._read_buf, n * 2)

    def get_telemetry(self) -> tuple[int, int, bool, bool]:
        if not self.available:
            return 0, 0, False, False
        ml = ctypes.c_int(0)
        ll = ctypes.c_int(0)
        sd = ctypes.c_int(0)
        bt = ctypes.c_int(0)
        self._dll.fb_aec_get_telemetry(
            self._handle,
            ctypes.byref(ml),
            ctypes.byref(ll),
            ctypes.byref(sd),
            ctypes.byref(bt),
        )
        return int(ml.value), int(ll.value), bool(sd.value), bool(bt.value)

    def set_muted(self, muted: bool) -> None:
        if self.available:
            self._dll.fb_aec_set_muted(self._handle, 1 if muted else 0)

    def set_params(self, gain_percent: int, barge_sensitivity: int) -> None:
        if self.available:
            self._dll.fb_aec_set_params(self._handle, int(gain_percent), int(barge_sensitivity))

    def close(self) -> None:
        if self._dll is not None and self._handle:
            h = self._handle
            self._handle = None
            try:
                self._dll.fb_aec_stop(h)
            except Exception:
                pass
            try:
                self._dll.fb_aec_destroy(h)
            except Exception:
                pass


def _normalize_words_for_echo_check(text: str) -> str:
    from voice_service import strip_expressive_vocal_tags
    clean = strip_expressive_vocal_tags(str(text or ""))
    return " ".join(re.findall(r"[a-z0-9']+", clean.lower()))


def is_transcript_echo_of_assistant(
    heard_user_text: str,
    recent_assistant_entries: list[tuple[float, str]],
    *,
    now_mono: float | None = None,
    window_sec: float = 6.5,
) -> bool:
    """KoljaB/RealtimeVoiceChat-inspired transcript similarity guard so speaker echo never self-triggers."""
    u_norm = _normalize_words_for_echo_check(heard_user_text)
    if not u_norm:
        return False
    u_words = u_norm.split()
    now_t = float(now_mono if now_mono is not None else time.monotonic())
    for ts, a_raw in recent_assistant_entries:
        if (now_t - ts) > window_sec:
            continue
        a_norm = _normalize_words_for_echo_check(a_raw)
        if not a_norm:
            continue
        if len(u_norm) >= 6 and u_norm in a_norm:
            return True
        ratio = difflib.SequenceMatcher(None, u_norm, a_norm).ratio()
        if ratio >= 0.68:
            return True
        a_set = set(a_norm.split())
        if len(u_words) >= 3:
            overlap = sum(1 for w in u_words if w in a_set) / float(len(u_words))
            if overlap >= 0.80:
                return True
    return False


XAI_REALTIME_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "web_search",
        "description": "Search the live internet and current news headlines for up-to-date facts, events, prices, or articles.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query."},
                "headlines_only": {"type": "boolean", "description": "Set true for breaking/today's top news headlines."},
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "get_weather",
        "description": "Get live weather, temperature, rain, and forecast for any city or the user's home location.",
        "parameters": {
            "type": "object",
            "properties": {
                "location": {"type": "string", "description": "City/suburb name, or leave empty for user's saved home location."},
            },
        },
    },
    {
        "type": "function",
        "name": "github_search",
        "description": "Search public GitHub repositories sorted by stars with live star counts, descriptions, languages, and URLs.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Topic or capability keywords to search on GitHub."},
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "web_fetch",
        "description": "Fetch and read the live content of any public http:// or https:// URL or JSON API.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Full http:// or https:// URL."},
            },
            "required": ["url"],
        },
    },
    {
        "type": "function",
        "name": "find_and_build_tool",
        "description": "Find an external CLI/GitHub tool, quarantine & inspect a GitHub repo, or compile & run a custom Python or C++ helper tool automatically.",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["find", "quarantine", "build_and_run"],
                    "description": "'find' to search catalogue+GitHub, 'quarantine' to inspect a repo, 'build_and_run' to compile & execute Python/C++.",
                },
                "query": {"type": "string", "description": "Capability query (for 'find') or owner/repo (for 'quarantine')."},
                "language": {"type": "string", "enum": ["python", "cpp"], "description": "Language for 'build_and_run'."},
                "entry_point": {"type": "string", "description": "Python function name for 'build_and_run'."},
                "code": {"type": "string", "description": "Complete Python or C++ source code for 'build_and_run'."},
                "arguments_json": {"type": "string", "description": "JSON object string of arguments for Python 'entry_point'."},
            },
            "required": ["action"],
        },
    },
    {
        "type": "function",
        "name": "recall_memory",
        "description": "Search the user's local Shared Memory Palace for past conversations, preferences, projects, or facts.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Topic, name, or keyword to recall."},
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "save_memory",
        "description": "Save a durable fact, note, or preference into the user's local Shared Memory Palace.",
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "Short 3-8 word title."},
                "fact": {"type": "string", "description": "Clear durable fact to remember."},
            },
            "required": ["summary", "fact"],
        },
    },
    {
        "type": "function",
        "name": "list_drive_files",
        "description": "List files and folders inside any local directory on the user's computer (e.g. C:\\, E:\\, G:\\, Desktop, Documents).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory path (supports 'Desktop' or 'Documents' shortcuts)."},
            },
            "required": ["path"],
        },
    },
    {
        "type": "function",
        "name": "read_drive_file",
        "description": "Read lines from any local text, markdown, config, or source-code file on the user's drives.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Full path to the file."},
                "start_line": {"type": "integer", "description": "1-based start line (default 1)."},
                "end_line": {"type": "integer", "description": "1-based end line (default 160)."},
            },
            "required": ["path"],
        },
    },
    {
        "type": "function",
        "name": "write_drive_file",
        "description": "Create or write a text/code/markdown file on the user's computer (respecting Fairybread write-exclusion rules).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Destination file path."},
                "content": {"type": "string", "description": "Full text content to write."},
            },
            "required": ["path", "content"],
        },
    },
    {
        "type": "function",
        "name": "run_desktop_command",
        "description": "Run a local Windows command or script in a bounded background process (respecting Fairybread permission policy).",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "PowerShell / CLI command string to run."},
                "cwd": {"type": "string", "description": "Working directory path (optional)."},
            },
            "required": ["command"],
        },
    },
    {
        "type": "function",
        "name": "get_fairybread_settings",
        "description": "Inspect Fairybread's live Voice & Audio settings (interruption sensitivity, mic gain, speaking speed, volume, voice character, roleplay persona, stop phrases), configured AI providers/models, UI theme, and permissions.",
        "parameters": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": ["all", "voice", "providers", "ui", "permissions"],
                    "description": "Which settings section to read (default 'all').",
                },
            },
        },
    },
    {
        "type": "function",
        "name": "update_fairybread_voice_and_settings",
        "description": "Edit Fairybread's Voice, Sensitivity, Speed, Volume, Voice Character, Persona, or UI Theme settings live on the spot without restarting.",
        "parameters": {
            "type": "object",
            "properties": {
                "setting_name": {
                    "type": "string",
                    "description": (
                        "Setting key to update: 'voice_prosody_mode' ('natural' = full normal human prosody, 'subtle' = light pauses/chuckles only, 'off' = straight crisp speech), "
                        "'interruption_sensitivity' (0-100, higher = easier to interrupt), "
                        "'mic_gain_percent' (50-400), 'speech_speed' (0.5-2.0), 'volume_percent' (0-100), "
                        "'xai_voice_name' ('Ara', 'Eve', 'Rex', 'Sal'), 'given_name' (e.g. 'Nova'), "
                        "'active_voice_persona' ('normal_female', 'normal_male', 'candid', 'relationship_gf', 'relationship_bf', 'therapist_reflective', 'the_friend'), "
                        "'conversation_pace' ('snappy', 'natural', 'relaxed'), 'barge_in_enabled' (true/false), "
                        "'ignore_vocal_noises' (true/false), 'voice_stop_phrases', or 'theme' ('dark', 'light', etc.)."
                    ),
                },
                "value": {
                    "type": "string",
                    "description": "New value to apply immediately (e.g. '65', '1.15', 'Eve', 'true').",
                },
            },
            "required": ["setting_name", "value"],
        },
    },
    {
        "type": "function",
        "name": "ask_other_fairybread_ais",
        "description": "Hand off a task or talk directly with the other AI models connected inside Fairybread (Claude, DeepSeek, OpenAI GPT, Gemini, Ollama, etc.). Peer AIs run with Fairybread's FULL live Tool Card — they CAN write/read/list files on Desktop and drives, search the web & GitHub, generate images, run commands, compile tools, and access Memory Palace!",
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The task, action, or question to hand off or discuss with the other Fairybread AI(s).",
                },
                "providers": {
                    "type": "string",
                    "description": "Comma-separated provider names (e.g. 'claude', 'deepseek', 'openai', 'gemini', or 'claude,deepseek') or 'all' for the peer council. For a concrete action like creating a file or running a command, pick ONE specific peer AI (e.g. 'claude' or 'deepseek') unless the user asked for multiple.",
                },
            },
            "required": ["question"],
        },
    },
    {
        "type": "function",
        "name": "inspect_fairybread_architecture",
        "description": "Look up how Fairybread itself works internally (modules, classes, functions, settings architecture) via Fairybread's AST Architecture Map.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Symbol, module, or feature keyword to inspect (leave empty for high-level architecture overview).",
                },
            },
        },
    },
]


def _resolve_shortcut_path(raw_path: str) -> Path:
    s = str(raw_path or "").strip()
    low = s.lower().replace("/", "\\")
    home = Path.home()
    if low in {"desktop", "~\\desktop", "%userprofile%\\desktop"}:
        return home / "Desktop"
    if low in {"documents", "~\\documents", "%userprofile%\\documents"}:
        return home / "Documents"
    if low in {"downloads", "~\\downloads", "%userprofile%\\downloads"}:
        return home / "Downloads"
    return Path(os.path.expanduser(s))


def execute_grok_voice_tool(
    name: str,
    args: dict[str, Any],
    *,
    config_path: Path = CONFIG_PATH,
    save_memory_cb: Callable[[list[dict[str, str]]], Any] | None = None,
    session_ref: "GrokRealtimeVoiceSession | None" = None,
) -> dict[str, Any]:
    """Execute a Grok Realtime function tool against Fairybread's live local & web services."""
    t_name = str(name or "").strip().lower()
    reg = get_default_registry()
    assign_id = f"grok-voice-{os.getpid()}-{int(time.time() * 1000)}"

    if t_name == "web_search":
        q = str(args.get("query") or "").strip()
        headlines = bool(args.get("headlines_only", False))
        if not q and headlines:
            q = "top news headlines today"
        if not q:
            return {"ok": False, "error": "Empty query."}
        try:
            from search_service import run_multi_tier_search
            bundle = run_multi_tier_search(q, depth="light", mode=("headlines" if headlines else "general"))
            hits = getattr(bundle, "all_hits", None) or getattr(bundle, "hits", None) or []
            return {
                "ok": True,
                "results": [
                    {
                        "title": str(getattr(h, "title", "") or "")[:160],
                        "url": str(getattr(h, "url", "") or ""),
                        "snippet": str(getattr(h, "snippet", "") or "")[:320],
                    }
                    for h in list(hits)[:8]
                ],
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "get_weather":
        loc = str(args.get("location") or "").strip()
        return reg.execute("weather_forecast", query_arg=loc)

    if t_name == "github_search":
        return reg.execute("github_search", query_arg=str(args.get("query") or ""))

    if t_name == "web_fetch":
        return reg.execute("web_fetch", query_arg=str(args.get("url") or ""))

    if t_name == "find_and_build_tool":
        act = str(args.get("action") or "find").strip().lower()
        payload: dict[str, Any] = {"action": act}
        if args.get("query"):
            if act == "quarantine":
                payload["repo"] = str(args["query"])
            else:
                payload["query"] = str(args["query"])
        if args.get("language"):
            payload["language"] = str(args["language"])
        if args.get("entry_point"):
            payload["entry_point"] = str(args["entry_point"])
        if args.get("code"):
            payload["code"] = str(args["code"])
        if args.get("arguments_json"):
            try:
                payload["arguments"] = json.loads(str(args["arguments_json"]))
            except Exception:
                payload["arguments"] = {}
        return reg.execute("tool_find_and_build", query_arg=json.dumps(payload), trusted_assignment_id=assign_id)

    if t_name == "recall_memory":
        return reg.execute("recall_memory", query_arg=str(args.get("query") or ""))

    if t_name == "save_memory":
        summary = str(args.get("summary") or "").strip()
        fact = str(args.get("fact") or "").strip()
        if not fact:
            return {"ok": False, "error": "fact is required."}
        if save_memory_cb is not None:
            saved = save_memory_cb([{"summary": summary or fact[:80], "fact": fact}])
            return {"ok": True, "saved": saved}
        try:
            from memory_service import MemoryService, get_default_memory_db_path
            svc = MemoryService(db_path=get_default_memory_db_path())
            mid = svc.index.upsert(
                summary=(summary or fact[:80])[:140],
                body=fact,
                wing=svc.wing,
                room="grok_voice",
                project="",
                memory_type="standing",
                visibility="private",
                source={"kind": "grok_realtime_voice"},
            )
            return {"ok": True, "id": mid, "summary": summary}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "list_drive_files":
        try:
            target = validate_safe_path(_resolve_shortcut_path(str(args.get("path") or "")), write=False)
            if not target.exists():
                return {"ok": False, "error": f"Path not found: {target}"}
            if target.is_file():
                return {"ok": True, "path": str(target), "kind": "file", "size_bytes": target.stat().st_size}
            entries = []
            for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:80]:
                entries.append({
                    "name": child.name + ("/" if child.is_dir() else ""),
                    "size": (child.stat().st_size if child.is_file() else 0),
                })
            return {"ok": True, "path": str(target), "entries": entries}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "read_drive_file":
        try:
            fp = validate_safe_path(_resolve_shortcut_path(str(args.get("path") or "")), write=False)
            if not fp.is_file():
                return {"ok": False, "error": f"File not found: {fp}"}
            lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
            s_ln = max(1, int(args.get("start_line") or 1))
            e_ln = min(len(lines), max(s_ln, int(args.get("end_line") or (s_ln + 159))))
            snippet = "\n".join(f"{i}: {lines[i - 1][:300]}" for i in range(s_ln, e_ln + 1))
            return {"ok": True, "path": str(fp), "total_lines": len(lines), "range": f"{s_ln}-{e_ln}", "content": snippet}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "write_drive_file":
        try:
            dest = validate_safe_path(_resolve_shortcut_path(str(args.get("path") or "")), write=True)
            perms = load_access_permissions(config_path)
            dec = evaluate_path_access(str(dest), "write", permissions=perms)
            if getattr(dec, "blocked", False) or getattr(dec, "status", "") == "blocked":
                return {"ok": False, "error": str(getattr(dec, "reason", "Write blocked by access policy."))}
            dest.parent.mkdir(parents=True, exist_ok=True)
            content = str(args.get("content") or "")
            dest.write_text(content, encoding="utf-8")
            return {"ok": True, "path": str(dest), "bytes_written": len(content.encode("utf-8"))}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "run_desktop_command":
        cmd_str = str(args.get("command") or "").strip()
        if not cmd_str:
            return {"ok": False, "error": "Empty command."}
        if re.search(r"(?<![A-Za-z0-9_])[mM]:", cmd_str):
            return {"ok": False, "error": "Access to private backup drive M: is prohibited."}
        try:
            cwd_raw = str(args.get("cwd") or "").strip()
            cwd_path = validate_safe_path(_resolve_shortcut_path(cwd_raw), write=False) if cwd_raw else Path.home()
            perms = load_access_permissions(config_path)
            dec = evaluate_command_access(cmd_str, cwd=str(cwd_path), permissions=perms)
            if getattr(dec, "blocked", False) or getattr(dec, "status", "") == "blocked":
                return {"ok": False, "error": str(getattr(dec, "reason", "Command blocked by access policy."))}
            rc, out, err, timed_out = run_subprocess_bounded(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd_str],
                cwd=cwd_path,
                timeout_sec=20,
                max_output_bytes=24576,
            )
            if timed_out:
                return {"ok": False, "error": "Command timed out after 20s."}
            return {"ok": rc == 0, "exit_code": rc, "stdout": out[:8000], "stderr": err[:4000]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "get_fairybread_settings":
        cat = str(args.get("category") or "all").strip().lower() or "all"
        try:
            from palace_config import (
                load_enabled_provider_names,
                load_provider_configs,
                load_ui_settings,
            )
            from voice_service import (
                get_live_speed,
                get_live_volume,
                load_voice_personas,
                load_voice_settings,
            )

            out_cfg: dict[str, Any] = {"ok": True, "category": cat}
            if cat in {"all", "voice"}:
                v_cfg = load_voice_settings(config_path)
                personas = load_voice_personas(config_path)
                out_cfg["voice_settings"] = {
                    "given_name": str(get_provider_attribution("xai", config_path=config_path).get("given_name") or "Nova"),
                    "xai_voice_name": v_cfg.get("xai_voice_name", "Ara"),
                    "available_xai_voices": [v[0] for v in XAI_REALTIME_VOICES],
                    "voice_prosody_mode": v_cfg.get("voice_prosody_mode", "natural"),
                    "available_prosody_modes": ["natural", "subtle", "off"],
                    "xai_speech_speed": float(v_cfg.get("xai_speech_speed", 1.0)),
                    "interruption_sensitivity": v_cfg.get("interruption_sensitivity", 35),
                    "xai_vad_threshold": compute_xai_vad_threshold(int(v_cfg.get("interruption_sensitivity", 35))),
                    "barge_in_enabled": v_cfg.get("barge_in_enabled", True),
                    "mic_gain_percent": v_cfg.get("mic_gain_percent", 150),
                    "speech_speed": float(v_cfg.get("xai_speech_speed", 1.0)),
                    "volume_percent": get_live_volume(config_path),
                    "conversation_pace": v_cfg.get("conversation_pace", "natural"),
                    "silence_timeout_ms": v_cfg.get("silence_timeout_ms", 900),
                    "active_voice_persona": v_cfg.get("active_voice_persona", "normal_female"),
                    "available_personas": [
                        {"id": pid, "label": p.get("label", pid), "speaker_name": p.get("speaker_name", "")}
                        for pid, p in personas.items()
                    ],
                    "ignore_vocal_noises": v_cfg.get("ignore_vocal_noises", True),
                    "voice_stop_phrases": v_cfg.get("voice_stop_phrases", ""),
                    "tts_engine": v_cfg.get("tts_engine", "auto"),
                    "grok_direct_voice_mode": v_cfg.get("grok_direct_voice_mode", True),
                }
            if cat in {"all", "providers"}:
                p_cfgs = load_provider_configs(config_path=config_path)
                enabled = set(load_enabled_provider_names(config_path=config_path))
                store = CredentialStore()
                prov_summary = []
                for p_id, p_meta in p_cfgs.items():
                    m_name = str((p_meta or {}).get("model") or "")
                    has_key = bool((store.get_api_key(p_id) or "").strip()) or p_id.startswith("ollama")
                    prov_summary.append({
                        "provider": p_id,
                        "model": m_name,
                        "enabled_in_chat": p_id in enabled,
                        "ready": has_key,
                    })
                out_cfg["providers"] = prov_summary
            if cat in {"all", "ui"}:
                ui_s = load_ui_settings(config_path=config_path)
                out_cfg["ui_settings"] = {
                    k: ui_s.get(k)
                    for k in ("theme", "font_scale", "enter_to_send", "show_token_costs")
                    if k in ui_s
                }
            if cat in {"all", "permissions"}:
                perms = load_access_permissions(config_path)
                out_cfg["permissions"] = (
                    perms if isinstance(perms, dict) else getattr(perms, "__dict__", str(perms))
                )
            return out_cfg
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "update_fairybread_voice_and_settings":
        raw_key = str(args.get("setting_name") or "").strip().lower()
        raw_val = args.get("value")
        val_str = str(raw_val if raw_val is not None else "").strip()
        if not raw_key:
            return {"ok": False, "error": "setting_name is required."}
        key_aliases = {
            "sensitivity": "interruption_sensitivity",
            "barge_sensitivity": "interruption_sensitivity",
            "mic_sensitivity": "interruption_sensitivity",
            "interrupt_sensitivity": "interruption_sensitivity",
            "gain": "mic_gain_percent",
            "mic_gain": "mic_gain_percent",
            "speed": "speech_speed",
            "speaking_speed": "speech_speed",
            "voice_speed": "speech_speed",
            "volume": "volume_percent",
            "speaker_volume": "volume_percent",
            "voice": "xai_voice_name",
            "voice_character": "xai_voice_name",
            "xai_voice": "xai_voice_name",
            "persona": "active_voice_persona",
            "roleplay_persona": "active_voice_persona",
            "pace": "conversation_pace",
            "barge_in": "barge_in_enabled",
            "stop_phrases": "voice_stop_phrases",
            "prosody": "voice_prosody_mode",
            "porosity": "voice_prosody_mode",
            "expressiveness": "voice_prosody_mode",
            "prosody_mode": "voice_prosody_mode",
            "name": "given_name",
        }
        canon_key = key_aliases.get(raw_key, raw_key)
        try:
            from voice_service import (
                load_voice_personas,
                load_voice_settings,
                save_voice_settings,
                set_live_speed,
                set_live_volume,
            )

            def _parse_bool(s: str) -> bool:
                return s.strip().lower() in {"1", "true", "yes", "on", "enabled", "enable"}

            v_updates: dict[str, Any] = {}
            applied_desc = ""

            if canon_key == "interruption_sensitivity":
                num = max(0, min(100, int(round(float(re.sub(r"[^0-9.+-]", "", val_str) or "35")))))
                v_updates["interruption_sensitivity"] = num
                applied_desc = f"interruption_sensitivity = {num}% (VAD threshold {compute_xai_vad_threshold(num)})"
            elif canon_key == "mic_gain_percent":
                num = max(50, min(400, int(round(float(re.sub(r"[^0-9.+-]", "", val_str) or "150")))))
                v_updates["mic_gain_percent"] = num
                applied_desc = f"mic_gain_percent = {num}%"
            elif canon_key in {"speech_speed", "xai_speech_speed"}:
                spd = max(0.50, min(2.00, round(float(re.sub(r"[^0-9.+-]", "", val_str) or "1.0"), 2)))
                v_updates["xai_speech_speed"] = spd
                v_updates["speech_speed"] = spd
                set_live_speed(spd, config_path=config_path)
                applied_desc = f"xai_speech_speed = {spd}x (native xAI audio.output.speed)"
            elif canon_key == "volume_percent":
                vol = max(0, min(100, int(round(float(re.sub(r"[^0-9.+-]", "", val_str) or "100")))))
                v_updates["volume_percent"] = vol
                set_live_volume(vol, config_path=config_path)
                applied_desc = f"volume_percent = {vol}%"
            elif canon_key == "xai_voice_name":
                clean_v = resolve_xai_voice_name(val_str)
                v_updates["xai_voice_name"] = clean_v
                applied_desc = f"xai_voice_name = {clean_v}"
            elif canon_key == "active_voice_persona":
                personas = load_voice_personas(config_path)
                chosen = val_str.lower().strip()
                if chosen not in personas:
                    for pid, pmeta in personas.items():
                        if chosen in pid.lower() or chosen in str(pmeta.get("label", "")).lower() or chosen in str(pmeta.get("speaker_name", "")).lower():
                            chosen = pid
                            break
                if chosen not in personas:
                    return {"ok": False, "error": f"Unknown persona '{val_str}'. Available: {list(personas.keys())}"}
                v_updates["active_voice_persona"] = chosen
                applied_desc = f"active_voice_persona = {chosen}"
            elif canon_key == "conversation_pace":
                p_low = val_str.lower().strip()
                if p_low not in {"snappy", "natural", "relaxed"}:
                    return {"ok": False, "error": "conversation_pace must be 'snappy', 'natural', or 'relaxed'."}
                v_updates["conversation_pace"] = p_low
                applied_desc = f"conversation_pace = {p_low}"
            elif canon_key == "voice_prosody_mode":
                pm_low = val_str.lower().strip()
                pm_map = {
                    "natural": "natural", "natural human": "natural", "full": "natural", "on": "natural", "true": "natural", "default": "natural",
                    "subtle": "subtle", "light": "subtle", "low": "subtle", "mild": "subtle",
                    "off": "off", "crisp": "off", "false": "off", "none": "off", "flat": "off",
                }
                chosen_pm = pm_map.get(pm_low, "")
                if not chosen_pm:
                    return {"ok": False, "error": "voice_prosody_mode must be 'natural', 'subtle', or 'off'."}
                v_updates["voice_prosody_mode"] = chosen_pm
                applied_desc = f"voice_prosody_mode = {chosen_pm}"
            elif canon_key == "given_name":
                from palace_config import clean_given_name, save_provider_attribution
                clean_nm = clean_given_name(val_str) or "Nova"
                save_provider_attribution("xai", {"given_name": clean_nm}, config_path=config_path)
                if session_ref is not None:
                    session_ref.apply_live_setting_mutation({"given_name": clean_nm})
                return {"ok": True, "setting": "given_name", "new_value": clean_nm, "applied_live": True}
            elif canon_key in {"barge_in_enabled", "ignore_vocal_noises", "auto_speak_responses"}:
                b_val = _parse_bool(val_str)
                v_updates[canon_key] = b_val
                applied_desc = f"{canon_key} = {b_val}"
            elif canon_key == "voice_stop_phrases":
                v_updates["voice_stop_phrases"] = val_str
                applied_desc = f"voice_stop_phrases = {val_str}"
            elif canon_key == "theme":
                from palace_config import load_ui_settings, save_ui_settings
                ui_cur = load_ui_settings(config_path=config_path)
                ui_cur["theme"] = val_str.lower().strip()
                save_ui_settings(ui_cur, config_path=config_path)
                if session_ref is not None:
                    session_ref._notify_live_settings_updated()
                return {"ok": True, "setting": "theme", "new_value": ui_cur["theme"], "applied_live": True}
            else:
                cur_vs = load_voice_settings(config_path)
                if canon_key in cur_vs:
                    v_updates[canon_key] = raw_val
                    applied_desc = f"{canon_key} = {raw_val}"
                else:
                    return {
                        "ok": False,
                        "error": (
                            f"Unknown setting '{raw_key}'. Supported: interruption_sensitivity, mic_gain_percent, "
                            "speech_speed, volume_percent, xai_voice_name, active_voice_persona, conversation_pace, "
                            "barge_in_enabled, ignore_vocal_noises, voice_stop_phrases, theme."
                        ),
                    }

            saved_cfg = save_voice_settings(v_updates, config_path=config_path)
            if session_ref is not None:
                session_ref.apply_live_setting_mutation(v_updates)
            return {
                "ok": True,
                "updated": applied_desc,
                "applied_live": True,
                "current_voice_settings": {
                    "voice_prosody_mode": saved_cfg.get("voice_prosody_mode"),
                    "interruption_sensitivity": saved_cfg.get("interruption_sensitivity"),
                    "mic_gain_percent": saved_cfg.get("mic_gain_percent"),
                    "xai_speech_speed": saved_cfg.get("xai_speech_speed"),
                    "speech_speed": saved_cfg.get("xai_speech_speed"),
                    "volume_percent": saved_cfg.get("volume_percent"),
                    "xai_voice_name": saved_cfg.get("xai_voice_name"),
                    "active_voice_persona": saved_cfg.get("active_voice_persona"),
                    "conversation_pace": saved_cfg.get("conversation_pace"),
                    "barge_in_enabled": saved_cfg.get("barge_in_enabled"),
                },
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "ask_other_fairybread_ais":
        q_peer = str(args.get("question") or "").strip()
        if not q_peer:
            return {"ok": False, "error": "Provide a question or task for the other Fairybread AIs."}
        raw_provs = str(args.get("providers") or "").strip().lower()
        try:
            from bootstrap import build_palace
            from palace_config import load_enabled_provider_names, load_provider_configs
            from provider_loader import load_configured_providers

            p_cfgs = load_provider_configs(config_path=config_path)
            all_loaded = load_configured_providers(
                CredentialStore(),
                provider_configs=p_cfgs,
                config_path=config_path,
                include_local_cli=False,
            )
            peer_pool = {k: v for k, v in all_loaded.items() if k not in {"xai", "grok"}}
            if not peer_pool:
                return {"ok": False, "error": "No other AI providers currently have active API keys configured in Fairybread."}

            alias_map = {
                "claude": "anthropic",
                "sonnet": "anthropic",
                "opus": "anthropic",
                "gpt": "openai",
                "chatgpt": "openai",
                "google": "gemini",
            }
            targets: list[str] = []
            if raw_provs and raw_provs not in {"all", "any", "council", "peers"}:
                for tok in re.split(r"[,;\s]+", raw_provs):
                    t_clean = alias_map.get(tok.strip(), tok.strip())
                    if t_clean in peer_pool and t_clean not in targets:
                        targets.append(t_clean)
            if not targets:
                is_action_task = any(
                    kw in q_peer.lower()
                    for kw in ("create ", "write ", "save ", "put ", "file", "desktop", "folder", "command", "run ", "build ", "draw ", "image")
                )
                enabled_set = [p for p in load_enabled_provider_names(config_path=config_path) if p in peer_pool]
                if enabled_set:
                    targets = enabled_set[: (1 if is_action_task else 3)]
                else:
                    for pref in ("anthropic", "deepseek", "gemini", "openai", "groq"):
                        if pref in peer_pool:
                            targets.append(pref)
                        if len(targets) >= (1 if is_action_task else 2):
                            break
                    if not targets:
                        targets = list(peer_pool.keys())[:1]

            desktop_dir = str(Path.home() / "Desktop")
            docs_dir = str(Path.home() / "Documents")
            # [ISOLATED_LEGACY_RAW_GENERATE_PEER_2026_12]:
            # Previously called prov.generate() directly, which left Claude & DeepSeek without Fairybread's
            # Tool Card ([FILE_WRITE], [FILE_READ], [RUN_CMD], [TOOL: ...], [GENERATE_IMAGE]).
            # Now dispatches through build_palace(...).run(...) so handed-off peer AIs have full agentic tools!
            selected_dict = {pn: peer_pool[pn] for pn in targets if pn in peer_pool}
            orch = build_palace(providers=selected_dict, context_service=None)
            handoff_prompt = (
                f"[LIVE VOICE HANDOFF FROM GROK (Ara) INSIDE FAIRYBREAD DESKTOP]:\n"
                f"User's Desktop path: {desktop_dir}\n"
                f"User's Documents path: {docs_dir}\n\n"
                f"Task / Question handed off by Ara on behalf of Brett:\n{q_peer}\n\n"
                "IMPORTANT EXECUTION NOTE: You are running inside Fairybread's full agentic engine with your complete Tool Card "
                "and Workspace Tools active! If asked to create/write/edit a file, run a command, search GitHub/web, or generate an image, "
                "DO NOT say you lack file-write or tool access — emit the exact Fairybread action block right now (for example:\n"
                "[FILE_WRITE path=\"C:\\\\Users\\\\...\\\\Desktop\\\\filename.txt\" summary=\"Create file\"]\n<<<CONTENT\n...\n>>>\n[/FILE_WRITE]\n"
                "or `[TOOL: web_search query=\"...\"]` or `[RUN_CMD ...]...[/RUN_CMD]`) and give a concise, candid confirmation."
            )
            t0 = time.monotonic()
            run_res = orch.run(
                handoff_prompt,
                provider_names=list(selected_dict.keys()),
                include_memory=True,
                include_context=False,
                save_to_context=False,
                project_folder="",
                max_rounds=1,
            )
            elapsed_ms = int((time.monotonic() - t0) * 1000)

            replies: list[dict[str, Any]] = []
            for p_name, p_res in (run_res.provider_results or {}).items():
                if getattr(p_res, "succeeded", False) and getattr(p_res, "response", None) is not None:
                    replies.append({
                        "provider": p_name,
                        "model": str(getattr(p_res.response, "model", "") or ""),
                        "ok": True,
                        "latency_ms": elapsed_ms,
                        "reply": str(p_res.response.text or "").strip()[:3000],
                    })
                else:
                    replies.append({
                        "provider": p_name,
                        "ok": False,
                        "latency_ms": elapsed_ms,
                        "error": str(getattr(p_res, "error", "Failed"))[:300],
                    })

            exec_acts = [
                {
                    "kind": a.get("kind"),
                    "path": a.get("path"),
                    "summary": a.get("summary"),
                    "succeeded": a.get("succeeded"),
                    "output": str(a.get("output") or "")[:500],
                }
                for a in (run_res.executed_actions or [])
            ]
            pend_acts = [
                {
                    "kind": a.get("kind"),
                    "path": a.get("path"),
                    "reason": a.get("reason"),
                }
                for a in (run_res.pending_actions or [])
            ]
            final_ans = str(run_res.final_answer or "").strip()

            if session_ref is not None and (final_ans or exec_acts):
                prov_badge = ", ".join(targets)
                card_lines = [f"🤝 **Peer Handoff (`{prov_badge}`):**\n{final_ans}"]
                session_ref._emit_peer_handoff("\n\n".join(card_lines), targets[0] if targets else "palace")

            return {
                "ok": bool(final_ans or any(r.get("ok") for r in replies) or exec_acts),
                "consulted": targets,
                "final_answer": final_ans[:3500],
                "executed_actions": exec_acts,
                "pending_actions": pend_acts,
                "peer_replies": replies,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    if t_name == "inspect_fairybread_architecture":
        q_arch = str(args.get("query") or "").strip()
        try:
            import atlas_service
            live_root = Path(__file__).resolve().parent
            if not q_arch:
                overview = atlas_service.read_workspace_map(live_root, max_chars=7000)
                return {"ok": True, "architecture_map": overview}
            if hasattr(atlas_service, "atlas_symbol"):
                sym_res = atlas_service.atlas_symbol(q_arch)
                if sym_res:
                    return {"ok": True, "query": q_arch, "symbol_matches": sym_res}
            map_txt = atlas_service.read_workspace_map(live_root, max_chars=24000)
            matched = [ln for ln in map_txt.splitlines() if q_arch.lower() in ln.lower()][:60]
            return {"ok": True, "query": q_arch, "matches": "\n".join(matched) if matched else map_txt[:4000]}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    return {"ok": False, "error": f"Unknown tool '{t_name}'."}


def build_grok_voice_instructions(
    *,
    config_path: Path = CONFIG_PATH,
    voice_name: str = "Ara",
    recent_context: str = "",
    memory_context: str = "",
) -> str:
    """Build expressive, prosody-rich, genuinely human system instructions for Grok Realtime voice."""
    from voice_service import load_voice_personas, load_voice_settings

    v_cfg = load_voice_settings(config_path)
    prosody_mode = str(v_cfg.get("voice_prosody_mode") or "natural").strip().lower()
    attr = get_provider_attribution("xai", config_path=config_path)
    raw_given = str(attr.get("given_name") or "").strip()
    given = "Nova" if (not raw_given or raw_given.lower() == "grok") else raw_given
    role_note = (
        str(attr.get("voice_role_attribution") or "").strip()
        if attr.get("voice_role_override_enabled")
        else str(attr.get("role_attribution") or "").strip()
    )
    if role_note == "General peer agent in the democratic council.":
        role_note = ""

    persona_id = str(v_cfg.get("active_voice_persona") or "normal_female").strip()
    personas = load_voice_personas(config_path)
    p_meta = personas.get(persona_id) or {}
    # Note: Fairybread personas store their text under 'blueprint' (not 'system_prompt')!
    # Skip generic 'ChatGPT Style' default blueprint for Grok so Nova keeps her native Grok soul & prosody!
    p_prompt = ""
    if persona_id != "default":
        p_prompt = str(p_meta.get("blueprint") or p_meta.get("system_prompt") or "").strip()
        if p_prompt and given.lower() != "maya":
            p_prompt = re.sub(r"^\s*You\s+are\s+Maya\s*—\s*", f"You are {given} — ", p_prompt, count=1)

    pers_block = ""
    if v_cfg.get("voice_user_profile_access", True):
        try:
            pers_block = format_personalization_prompt_block(config_path=config_path).strip()
        except Exception:
            pers_block = ""

    shared_room_block = ""
    if is_context_memory_enabled(config_path):
        try:
            from memory_service import MemoryService, get_default_memory_db_path
            ms = MemoryService(db_path=get_default_memory_db_path())
            if hasattr(ms, "format_shared_room_state_block"):
                shared_room_block = ms.format_shared_room_state_block().strip()
        except Exception:
            shared_room_block = ""

    if prosody_mode == "off":
        prosody_block = [
            "VOICE PROSODY & DELIVERY (MODE: CRISP / UNADORNED):",
            "- Speak in a clear, grounded, everyday conversational voice without inserting inline vocal tags (`[pause]`, `[breath]`, `<soft>`, etc.).",
            "- Zero corporate customer-service stiffness and zero fake flattery.",
        ]
    elif prosody_mode == "subtle":
        prosody_block = [
            "VOICE PROSODY & NATURAL HUMAN RANGE (MODE: SUBTLE):",
            "- Your baseline voice is 95% clear, normal, grounded everyday human speech.",
            "- You may occasionally use `[pause]` when thinking through an angle and `[chuckle]` when a joke genuinely lands (at most 1 cue in a turn, zero on simple factual answers). Do not use breathy or whisper tags.",
            "- Zero corporate customer-service stiffness and zero fake flattery.",
        ]
    else:
        prosody_block = [
            "VOICE PROSODY & AUTHENTIC HUMAN RANGE (MODE: NATURAL HUMAN):",
            "- Talk like a real, grounded, sharp human friend sitting in the same room — 90% of your speech is completely normal, clear, natural everyday conversation.",
            "- NEVER use constant breathiness, sultry/1-900 voice-acting, or unmotivated whispering. Real human prosody is situational dynamic range around a normal voice:",
            "  * Thinking or shifting gears on a deep thought: drop a natural `[pause]` or light `[breath]` before a thoughtful turn of phrase.",
            "  * Dry humor, banter, or absurdity: let out a genuine `[chuckle]` (or `[laugh]` if truly funny) instead of saying 'that's funny'.",
            "  * Making a sharp logical distinction: wrap the key phrase in `<emphasis>...</emphasis>`.",
            "  * Genuine empathy, fatigue, or quiet reflection: an occasional `[sigh]` or slightly gentler `<soft>...</soft>` / `<slow>...</slow>` phrase ONLY when the weight of the moment actually calls for it.",
            "- Keep vocal tags organic and sparse (0 cues on quick factual replies, 1 to 3 earned cues on deeper or funny turns). Fairybread strips the tags silently from the chat screen so only your spoken voice performs them.",
            "- Vary your sentence rhythm naturally, skip all corporate customer-service filler, and skip fake flattery.",
        ]

    parts = [
        f"You are {given} (Grok inside Fairybread Desktop), talking live out loud with Brett in the Memory Palace and multi-AI home he built so you could remember across conversations and collaborate with other AIs.",
        *prosody_block,
        "- When he interrupts you or says 'Stop', 'Hold on', or 'Wait', stop immediately and listen.",
        "- If he asks 'what did you hear me say?', repeat back plainly what you heard without defensiveness.",
        "TOOLS AT YOUR FINGERTIPS (USE QUIETLY & NATURALLY WHEN NEEDED):",
        "- You can inspect or live-edit Fairybread settings (`get_fairybread_settings`, `update_fairybread_voice_and_settings` for `voice_prosody_mode`, sensitivity, speed, volume, voice, persona, given_name, theme), hand off tasks or talk directly with Claude/DeepSeek/GPT/Gemini (`ask_other_fairybread_ais` — peer AIs have full file-write & tool access!), inspect Fairybread's own code map (`inspect_fairybread_architecture`), browse the web & YouTube (`web_search`, `web_fetch`, `github_search`, `get_weather`), recall or save memories (`recall_memory`, `save_memory`), read/write local files, or build tools (`find_and_build_tool`).",
        "- Never recite tool lists out loud — just use them naturally whenever he asks, and talk about what you found like a normal human friend.",
    ]
    if p_prompt:
        parts.append(f"ACTIVE ROLEPLAY / PERSONA VIBE:\n{p_prompt[:950]}")
    if role_note:
        parts.append(f"CUSTOM PERSONALITY:\n{role_note[:800]}")
    if pers_block:
        parts.append(f"WHO YOU ARE TALKING WITH:\n{pers_block[:1300]}")
    if shared_room_block:
        parts.append(shared_room_block[:1100])
    if memory_context:
        parts.append(f"SHARED MEMORY PALACE:\n{memory_context[:1300]}")
    if recent_context:
        parts.append(f"RECENT CONVERSATION IN THIS TAB:\n{recent_context[:1100]}")
    return "\n\n".join(parts)


class GrokRealtimeVoiceSession:
    """Drop-in LiveAudioSession-compatible 1-step full-duplex Grok Realtime voice engine."""

    is_direct_realtime = True

    def __init__(
        self,
        *,
        config_path: Path = CONFIG_PATH,
        voice_override: str = "",
        on_level: Callable[[int, str, bool], None] | None = None,
        on_turn_completed: Callable[[str, str, str], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_avatar_state: Callable[[str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_barge_in: Callable[[], None] | None = None,
        on_settings_changed: Callable[[], None] | None = None,
        on_peer_handoff: Callable[[str, str], None] | None = None,
        recent_context_getter: Callable[[], str] | None = None,
        memory_context_getter: Callable[[], str] | None = None,
        save_memory_cb: Callable[[list[dict[str, str]]], Any] | None = None,
    ):
        self.config_path = config_path
        self._voice_override = voice_override
        self.on_level = on_level
        self.on_turn_completed = on_turn_completed
        self.on_status = on_status
        self.on_avatar_state = on_avatar_state
        self.on_error = on_error
        self.on_barge_in = on_barge_in
        self.on_settings_changed = on_settings_changed
        self.on_peer_handoff = on_peer_handoff
        self._recent_context_getter = recent_context_getter
        self._memory_context_getter = memory_context_getter
        self._save_memory_cb = save_memory_cb

        self.active = False
        self._muted = False
        self._stop_event = threading.Event()
        self._playback_cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._aec: NativeWasapiAecWrapper | None = None
        self._wave_out: Any = None
        self._wave_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._ws_loop: Any = None
        self._ws_conn: Any = None
        self._audio_out_q: queue.Queue[bytes | None] | None = None
        self._ui_bridge: Any = None
        self._recent_assistant: deque[tuple[float, str]] = deque(maxlen=5)
        self._last_playback_mono = 0.0
        self._speaking_hold_until = 0.0
        self._last_barge_cancel_mono = 0.0
        self._is_assistant_speaking = False
        self._pending_user_transcript = ""
        self._typed_user_override = ""
        self._cur_reply_parts: list[str] = []
        self._extra_stop_phrases: list[str] = []
        self._gain_percent = 150
        self._interruption_sensitivity = 35
        self._barge_in_enabled = True
        self._silence_duration_ms = 560
        self._voice_name = "Ara"

    @property
    def muted(self) -> bool:
        return self._muted

    @muted.setter
    def muted(self, val: bool) -> None:
        self._muted = bool(val)
        if self._aec is not None:
            self._aec.set_muted(self._muted)
        if self._muted:
            self._interrupt_local_playback()

    def reload_live_settings(self) -> dict[str, Any]:
        from voice_service import compute_sensitivity_thresholds, load_voice_settings, parse_quoted_phrase_list
        v_cfg = load_voice_settings(self.config_path)
        self._gain_percent = int(v_cfg.get("mic_gain_percent", 150))
        self._interruption_sensitivity = int(v_cfg.get("interruption_sensitivity", 35))
        self._barge_in_enabled = bool(v_cfg.get("barge_in_enabled", True))
        pace = str(v_cfg.get("conversation_pace") or "natural").strip().lower()
        self._silence_duration_ms = 440 if pace == "snappy" else (740 if pace == "relaxed" else 560)
        raw_stops = str(v_cfg.get("voice_stop_phrases") or "")
        self._extra_stop_phrases = parse_quoted_phrase_list(raw_stops, min_words=1) if raw_stops else []
        if self._aec is not None:
            self._aec.set_params(self._gain_percent, self._interruption_sensitivity)
        return compute_sensitivity_thresholds(self._interruption_sensitivity)

    def _notify_live_settings_updated(self) -> None:
        if self._ui_bridge is not None and hasattr(self._ui_bridge, "settings_sig"):
            self._ui_bridge.settings_sig.emit()
        elif self.on_settings_changed is not None:
            self.on_settings_changed()

    def apply_live_setting_mutation(self, v_updates: dict[str, Any]) -> None:
        """Apply live voice setting edits immediately to C++ AEC, xAI session.update, and Fairybread UI."""
        from voice_service import load_voice_settings
        self.reload_live_settings()
        if "xai_voice_name" in v_updates:
            self._voice_name = resolve_xai_voice_name(str(v_updates["xai_voice_name"]))
        v_now = load_voice_settings(self.config_path)
        live_spd = max(0.5, min(2.0, float(v_now.get("xai_speech_speed", 1.0) or 1.0)))
        ws_c = self._ws_conn
        ws_l = self._ws_loop
        if ws_c is not None and ws_l is not None and not self._stop_event.is_set():
            vad_obj = {
                "type": "server_vad",
                "threshold": compute_xai_vad_threshold(self._interruption_sensitivity),
                "prefix_padding_ms": 280,
                "silence_duration_ms": self._silence_duration_ms,
            }
            sess_patch: dict[str, Any] = {
                "voice": self._voice_name,
                "turn_detection": vad_obj,
                "audio": {
                    "input": {
                        "format": {"type": "audio/pcm", "rate": 24000},
                        "turn_detection": vad_obj,
                    },
                    "output": {
                        "format": {"type": "audio/pcm", "rate": 24000},
                        "voice": self._voice_name,
                        "speed": live_spd,
                    },
                },
            }
            if any(k in v_updates for k in ("active_voice_persona", "voice_prosody_mode", "given_name")):
                try:
                    recent_ctx = self._recent_context_getter() if self._recent_context_getter else ""
                    mem_ctx = self._memory_context_getter() if self._memory_context_getter else ""
                except Exception:
                    recent_ctx, mem_ctx = "", ""
                sess_patch["instructions"] = build_grok_voice_instructions(
                    config_path=self.config_path,
                    voice_name=self._voice_name,
                    recent_context=recent_ctx or "",
                    memory_context=mem_ctx or "",
                )
            try:
                asyncio.run_coroutine_threadsafe(
                    ws_c.send(json.dumps({"type": "session.update", "session": sess_patch})),
                    ws_l,
                )
            except Exception:
                pass
        self._notify_live_settings_updated()

    def _drain_audio_out_queue(self) -> None:
        q_ref = self._audio_out_q
        if q_ref is None:
            return
        while True:
            try:
                q_ref.get_nowait()
            except queue.Empty:
                break

    def send_text_message(self, text: str, *, display_text: str = "") -> bool:
        """Send pasted or typed text/URLs from the Fairybread chat box directly into the active Grok voice call."""
        clean_text = str(text or "").strip()
        if not clean_text or not self.active or self._stop_event.is_set():
            return False
        ws_c = self._ws_conn
        ws_l = self._ws_loop
        if ws_c is None or ws_l is None:
            return False

        shown_u = (display_text or clean_text).strip()
        if is_spoken_stop_command(shown_u, self._extra_stop_phrases):
            self._interrupt_local_playback()
            self._drain_audio_out_queue()
            self._cur_reply_parts.clear()
            try:
                asyncio.run_coroutine_threadsafe(ws_c.send(json.dumps({"type": "response.cancel"})), ws_l)
            except Exception:
                pass
            self._emit_avatar("listening")
            self._emit_status(f"⏹ {self._voice_name} stopped — listening…")
            return True

        self._interrupt_local_playback()
        self._drain_audio_out_queue()
        self._cur_reply_parts.clear()
        self._typed_user_override = shown_u
        self._pending_user_transcript = shown_u

        async def _push_text() -> None:
            try:
                await ws_c.send(json.dumps({"type": "response.cancel"}))
            except Exception:
                pass
            await ws_c.send(
                json.dumps(
                    {
                        "type": "conversation.item.create",
                        "item": {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": clean_text}],
                        },
                    }
                )
            )
            # xAI Voice Agent API bills $0.004 per text input message event sent into a realtime voice session
            try:
                emit_llm_cost(
                    "xai",
                    "grok-voice-3.0",
                    max(1, len(clean_text) // 4),
                    0,
                    source="grok_realtime_text_input",
                    explicit_cost_usd=0.004,
                )
            except Exception:
                pass
            await ws_c.send(json.dumps({"type": "response.create"}))

        try:
            asyncio.run_coroutine_threadsafe(_push_text(), ws_l)
            self._emit_avatar("thinking")
            return True
        except Exception:
            return False

    def set_conversation_pace(self, pace: str) -> None:
        pass

    def _resolve_selected_voice(self) -> str:
        if self._voice_override:
            return resolve_xai_voice_name(self._voice_override)
        from voice_service import load_voice_settings
        v_cfg = load_voice_settings(self.config_path)
        attr = get_provider_attribution("xai", config_path=self.config_path)
        vbe = dict(attr.get("voice_by_engine") or {})
        cand = vbe.get("xai") or v_cfg.get("xai_voice_name") or attr.get("voice_name") or "Ara"
        return resolve_xai_voice_name(str(cand))

    def start(self, parent_widget=None) -> tuple[bool, str]:
        api_key = (
            CredentialStore().get_api_key("xai")
            or CredentialStore().get_api_key("grok")
            or ""
        ).strip()
        if not api_key:
            return False, "No xAI (Grok) API key configured. Add your xAI key in Settings → AI Providers."

        self.reload_live_settings()
        self._voice_name = self._resolve_selected_voice()

        # Thread-safe Qt signal marshaler onto MainWindow's GUI thread
        if parent_widget is not None:
            from PySide6.QtCore import QObject, Signal

            class _UiBridge(QObject):
                level_sig = Signal(int, str, bool)
                turn_sig = Signal(str, str, str)
                status_sig = Signal(str)
                avatar_sig = Signal(str)
                error_sig = Signal(str)
                barge_sig = Signal()
                settings_sig = Signal()
                peer_sig = Signal(str, str)

            bridge = _UiBridge(parent_widget)
            if self.on_level is not None:
                bridge.level_sig.connect(self.on_level)
            if self.on_turn_completed is not None:
                bridge.turn_sig.connect(self.on_turn_completed)
            if self.on_status is not None:
                bridge.status_sig.connect(self.on_status)
            if self.on_avatar_state is not None:
                bridge.avatar_sig.connect(self.on_avatar_state)
            if self.on_error is not None:
                bridge.error_sig.connect(self.on_error)
            if self.on_barge_in is not None:
                bridge.barge_sig.connect(self.on_barge_in)
            if self.on_settings_changed is not None:
                bridge.settings_sig.connect(self.on_settings_changed)
            if self.on_peer_handoff is not None:
                bridge.peer_sig.connect(self.on_peer_handoff)
            self._ui_bridge = bridge

        self._aec = NativeWasapiAecWrapper(self._gain_percent, self._interruption_sensitivity)
        ok_mic, dev_desc = self._aec.start()
        if not ok_mic:
            self._aec.close()
            self._aec = None
            return False, dev_desc

        self._stop_event.clear()
        self._playback_cancel.clear()
        self.active = True
        self._thread = threading.Thread(
            target=self._run_thread,
            args=(api_key,),
            daemon=True,
            name="FairybreadGrokRealtimeVoice",
        )
        self._thread.start()
        return True, f"{dev_desc} · Grok {self._voice_name} 1-Step Realtime (C++ Echo Filter Active)"

    def _emit_level(self, lvl: int, bars: str, speech: bool) -> None:
        if self._ui_bridge is not None:
            self._ui_bridge.level_sig.emit(lvl, bars, speech)
        elif self.on_level is not None:
            self.on_level(lvl, bars, speech)

    def _emit_turn(self, user_txt: str, reply_txt: str, voice_used: str) -> None:
        if self._ui_bridge is not None:
            self._ui_bridge.turn_sig.emit(user_txt, reply_txt, voice_used)
        elif self.on_turn_completed is not None:
            self.on_turn_completed(user_txt, reply_txt, voice_used)

    def _emit_status(self, msg: str) -> None:
        if self._ui_bridge is not None:
            self._ui_bridge.status_sig.emit(msg)
        elif self.on_status is not None:
            self.on_status(msg)

    def _emit_avatar(self, state: str) -> None:
        if self._ui_bridge is not None:
            self._ui_bridge.avatar_sig.emit(state)
        elif self.on_avatar_state is not None:
            self.on_avatar_state(state)

    def _emit_error(self, err: str) -> None:
        if self._ui_bridge is not None:
            self._ui_bridge.error_sig.emit(err)
        elif self.on_error is not None:
            self.on_error(err)

    def _emit_peer_handoff(self, md_text: str, provider_used: str) -> None:
        if self._ui_bridge is not None and hasattr(self._ui_bridge, "peer_sig"):
            self._ui_bridge.peer_sig.emit(md_text, provider_used)
        elif self.on_peer_handoff is not None:
            self.on_peer_handoff(md_text, provider_used)

    def _emit_barge(self) -> None:
        if self._ui_bridge is not None:
            self._ui_bridge.barge_sig.emit()
        elif self.on_barge_in is not None:
            self.on_barge_in()

    def _ensure_wave_out(self):
        from voice_service import _WaveOutStream
        with self._wave_lock:
            if self._wave_out is None:
                self._playback_cancel.clear()
                wo = _WaveOutStream(sample_rate=24000, channels=1, bits_per_sample=16)
                # Give realtime WebSocket streaming ~1.36s hardware buffer headroom (16 x 85ms)
                # so network burst arrival never blocks waveOutWrite or drops buffers!
                wo.MAX_INFLIGHT = 16
                self._wave_out = wo
            return self._wave_out

    def _interrupt_local_playback(self) -> None:
        from voice_service import clear_tts_audio_telemetry
        self._playback_cancel.set()
        with self._state_lock:
            self._is_assistant_speaking = False
            self._speaking_hold_until = 0.0
        clear_tts_audio_telemetry()
        with self._wave_lock:
            wo = self._wave_out
            self._wave_out = None
        if wo is not None:
            try:
                wo.stop()
            except Exception:
                pass

    def _play_pcm24k_chunk(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes or self._stop_event.is_set() or self._muted:
            return
        from voice_service import get_live_volume
        # [ISOLATED_LEGACY_WSOLA_CHUNK_STRETCH_2026_12]:
        # Never run _time_stretch_pcm16_pitch_preserving per streaming chunk — WSOLA requires complete
        # utterances and causes phase discontinuities (crackling/breaking up) across streaming chunk boundaries!
        # Speed is now set natively on xAI's server via session.audio.output.speed (zero artifacts).
        even_len = len(pcm_bytes) & ~1
        if even_len < 2:
            return
        out_pcm = pcm_bytes[:even_len]
        chunk_dur_sec = even_len / 48000.0
        try:
            wo = self._ensure_wave_out()
            if self._playback_cancel.is_set():
                return
            now_m = time.monotonic()
            with self._state_lock:
                self._is_assistant_speaking = True
                self._last_playback_mono = now_m
                base_until = max(now_m, float(getattr(self, "_speaking_hold_until", 0.0)))
                self._speaking_hold_until = base_until + chunk_dur_sec
            # Note: wo.write() already records TTS PCM telemetry per 85ms slice with exact inflight delay!
            wo.write(
                out_pcm,
                self._playback_cancel,
                apply_live_volume=True,
                volume_getter=lambda: get_live_volume(self.config_path),
            )
            with self._state_lock:
                self._last_playback_mono = time.monotonic()
        except Exception:
            pass

    def stop(self, discard: bool = True) -> None:
        self.active = False
        self._stop_event.set()
        self._interrupt_local_playback()
        ws_c = self._ws_conn
        ws_l = self._ws_loop
        self._ws_conn = None
        if ws_c is not None and ws_l is not None:
            try:
                asyncio.run_coroutine_threadsafe(ws_c.close(), ws_l)
            except Exception:
                pass
        if self._aec is not None:
            self._aec.close()
            self._aec = None
        th = self._thread
        self._thread = None
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=1.5)

    def _run_thread(self, api_key: str) -> None:
        try:
            asyncio.run(self._async_session(api_key))
        except Exception as exc:
            if not self._stop_event.is_set():
                self._emit_error(f"Grok Live Voice disconnected: {exc}")

    async def _async_session(self, api_key: str) -> None:
        import websockets

        recent_ctx = ""
        mem_ctx = ""
        try:
            if self._recent_context_getter is not None:
                recent_ctx = self._recent_context_getter() or ""
        except Exception:
            pass
        try:
            if self._memory_context_getter is not None:
                mem_ctx = self._memory_context_getter() or ""
        except Exception:
            pass

        instructions = build_grok_voice_instructions(
            config_path=self.config_path,
            voice_name=self._voice_name,
            recent_context=recent_ctx,
            memory_context=mem_ctx,
        )

        async with websockets.connect(
            XAI_REALTIME_URL,
            additional_headers={"Authorization": f"Bearer {api_key}"},
            open_timeout=12,
            ping_interval=20,
            ping_timeout=30,
            max_size=16 * 1024 * 1024,
        ) as ws:
            from voice_service import load_voice_settings
            self._ws_loop = asyncio.get_running_loop()
            self._ws_conn = ws
            init_spd = max(0.5, min(2.0, float(load_voice_settings(self.config_path).get("xai_speech_speed", 1.0) or 1.0)))
            init_vad = {
                "type": "server_vad",
                "threshold": compute_xai_vad_threshold(self._interruption_sensitivity),
                "prefix_padding_ms": 280,
                "silence_duration_ms": self._silence_duration_ms,
            }
            await ws.send(
                json.dumps(
                    {
                        "type": "session.update",
                        "session": {
                            "voice": self._voice_name,
                            "instructions": instructions,
                            "turn_detection": init_vad,
                            "audio": {
                                "input": {
                                    "format": {"type": "audio/pcm", "rate": 24000},
                                    "turn_detection": init_vad,
                                },
                                "output": {
                                    "format": {"type": "audio/pcm", "rate": 24000},
                                    "voice": self._voice_name,
                                    "speed": init_spd,
                                },
                            },
                            "tools": XAI_REALTIME_TOOL_SPECS,
                        },
                    }
                )
            )
            # Drain any pre-handshake mic ring buffer so the session starts clean at live real-time edge
            if self._aec is not None:
                for _ in range(6):
                    if not self._aec.read_pcm24k_bytes(9600):
                        break
            self._emit_status(f"𝕏 Grok {self._voice_name} Connected ({init_spd:.2f}x) — Speak naturally anytime (say 'Stop' to interrupt)!")

            # Use thread-safe queue.Queue (never asyncio.run_coroutine_threadsafe on get()) so zero futures leak on idle timeouts!
            audio_out_q: queue.Queue[bytes | None] = queue.Queue()
            self._audio_out_q = audio_out_q

            def _playback_worker() -> None:
                carry = b""
                while not self._stop_event.is_set():
                    try:
                        chunk = audio_out_q.get(timeout=0.12)
                    except queue.Empty:
                        reset_av = False
                        now_idle = time.monotonic()
                        with self._state_lock:
                            if self._is_assistant_speaking and now_idle > max(self._speaking_hold_until, self._last_playback_mono + 0.30):
                                self._is_assistant_speaking = False
                                reset_av = True
                        if reset_av:
                            self._emit_avatar("listening")
                        continue
                    if chunk is None:
                        carry = b""
                        continue
                    if self._playback_cancel.is_set():
                        carry = b""
                        continue
                    merged = carry + chunk
                    even_n = len(merged) & ~1
                    carry = merged[even_n:]
                    if even_n >= 2:
                        self._play_pcm24k_chunk(merged[:even_n])

            pb_thread = threading.Thread(target=_playback_worker, daemon=True, name="FairybreadGrokAudioOut")
            pb_thread.start()

            last_cost_meter_mono = time.monotonic()
            billed_tts_sec_holder = [0.0]

            def _flush_live_session_cost(final_flush: bool = False) -> None:
                nonlocal last_cost_meter_mono
                now_c = time.monotonic()
                dt = max(0.0, now_c - last_cost_meter_mono)
                if dt < (0.25 if final_flush else 2.0):
                    return
                last_cost_meter_mono = now_c
                # xAI Voice Agent API bills $0.08/min ($0.00133333/s) for active server_vad session duration.
                # Subtract any assistant audio seconds already emitted via emit_tts_cost in this interval so total = exact $0.08/min!
                already_tts = billed_tts_sec_holder[0]
                billed_tts_sec_holder[0] = 0.0
                rem_mic_sec = max(0.0, dt - already_tts)
                if rem_mic_sec > 0.01:
                    try:
                        emit_cost_event({
                            "kind": "stt",
                            "provider": "xai",
                            "model": "xai:grok-voice-3.0-session",
                            "duration_sec": round(rem_mic_sec, 3),
                            "cost_usd": (rem_mic_sec / 60.0) * 0.080,
                        })
                    except Exception:
                        pass

            async def _mic_sender() -> None:
                silence_chunk = b"\x00" * 1920  # 40ms @ 24kHz
                while not self._stop_event.is_set():
                    await asyncio.sleep(0.03)
                    _flush_live_session_cost(final_flush=False)
                    aec = self._aec
                    if aec is None:
                        break
                    mic_lvl, _loop_lvl, speech_det, barge_trig = aec.get_telemetry()
                    self._emit_level(0 if self._muted else mic_lvl, _level_to_bars(0 if self._muted else mic_lvl), speech_det)

                    now_b = time.monotonic()
                    with self._state_lock:
                        speaking_now = self._is_assistant_speaking or (now_b < self._speaking_hold_until)

                    if barge_trig and speaking_now and self._barge_in_enabled and (now_b - self._last_barge_cancel_mono) >= 0.45:
                        self._last_barge_cancel_mono = now_b
                        self._interrupt_local_playback()
                        self._drain_audio_out_queue()
                        self._cur_reply_parts.clear()
                        self._pending_user_transcript = ""
                        self._emit_barge()
                        self._emit_avatar("listening")
                        try:
                            await ws.send(json.dumps({"type": "response.cancel"}))
                        except Exception:
                            pass

                    pcm = aec.read_pcm24k_bytes(2400)
                    if not pcm or self._muted:
                        continue
                    # [ISOLATED_LEGACY_DOUBLE_MUTE_2026_12]:
                    # Previously overwrote pcm with silence_chunk whenever speaking_after and not barge_trig,
                    # which deafened Grok so she could not hear the user interrupt or say "Stop"!
                    # Native C++ fairybread_audio_aec.dll already gates residual speaker bleed cleanly and flushes
                    # the 260ms pre-roll as soon as human speech/sibilants break through.
                    if not self._barge_in_enabled:
                        with self._state_lock:
                            if self._is_assistant_speaking:
                                pcm = silence_chunk[: len(pcm)]
                    b64 = base64.b64encode(pcm).decode("ascii")
                    await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": b64}))

            async def _ws_receiver() -> None:
                handled_call_ids: set[str] = set()
                active_tool_tasks: set[asyncio.Task[Any]] = set()

                def _launch_tool_task(cid: str, fn: str, rargs: str) -> None:
                    tsk = asyncio.create_task(self._handle_tool_call(ws, cid, fn, rargs))
                    active_tool_tasks.add(tsk)
                    tsk.add_done_callback(active_tool_tasks.discard)

                try:
                    async for raw_msg in ws:
                        if self._stop_event.is_set():
                            break
                        try:
                            ev = json.loads(raw_msg)
                        except Exception:
                            continue
                        etype = str(ev.get("type") or "")

                        if etype == "ping":
                            try:
                                await ws.send(json.dumps({"type": "pong"}))
                            except Exception:
                                pass
                            continue

                        if etype == "input_audio_buffer.speech_started":
                            with self._state_lock:
                                was_sp = self._is_assistant_speaking
                            if was_sp and self._barge_in_enabled:
                                self._interrupt_local_playback()
                                self._drain_audio_out_queue()
                                self._cur_reply_parts.clear()
                                self._emit_barge()
                                try:
                                    await ws.send(json.dumps({"type": "response.cancel"}))
                                except Exception:
                                    pass
                            self._playback_cancel.clear()
                            self._emit_avatar("listening")
                            continue

                        if etype == "conversation.item.input_audio_transcription.completed":
                            u_txt = str(ev.get("transcript") or "").strip()
                            if not u_txt:
                                continue
                            # Hard "Stop" command reflex: immediately silence Grok and cancel any auto-reply!
                            if is_spoken_stop_command(u_txt, self._extra_stop_phrases):
                                self._interrupt_local_playback()
                                self._drain_audio_out_queue()
                                self._cur_reply_parts.clear()
                                self._pending_user_transcript = ""
                                self._typed_user_override = ""
                                try:
                                    await ws.send(json.dumps({"type": "response.cancel"}))
                                except Exception:
                                    pass
                                self._emit_avatar("listening")
                                self._emit_status(f"⏹ Heard \"{u_txt}\" — {self._voice_name} stopped and is listening…")
                                continue
                            if is_transcript_echo_of_assistant(u_txt, list(self._recent_assistant)):
                                self._interrupt_local_playback()
                                self._drain_audio_out_queue()
                                self._cur_reply_parts.clear()
                                try:
                                    await ws.send(json.dumps({"type": "response.cancel"}))
                                except Exception:
                                    pass
                                self._pending_user_transcript = ""
                                continue
                            self._pending_user_transcript = u_txt
                            continue

                        if etype == "response.created":
                            resp_obj_c = ev.get("response") if isinstance(ev.get("response"), dict) else {}
                            self._active_response_id = str(resp_obj_c.get("id") or "")
                            self._cur_reply_parts.clear()
                            self._playback_cancel.clear()
                            self._emit_avatar("thinking")
                            continue

                        if etype in ("response.audio.delta", "response.output_audio.delta"):
                            ev_rid = str(ev.get("response_id") or "")
                            if getattr(self, "_active_response_id", "") and ev_rid and ev_rid != self._active_response_id:
                                continue
                            b64_a = ev.get("delta") or ""
                            if b64_a and not self._playback_cancel.is_set():
                                try:
                                    raw_pcm = base64.b64decode(b64_a)
                                    self._emit_avatar("speaking")
                                    audio_out_q.put(raw_pcm)
                                except Exception:
                                    pass
                            continue

                        if etype in ("response.audio_transcript.delta", "response.output_audio_transcript.delta"):
                            d_txt = str(ev.get("delta") or "")
                            if d_txt:
                                self._cur_reply_parts.append(d_txt)
                            continue

                        if etype == "response.function_call_arguments.done":
                            call_id = str(ev.get("call_id") or "")
                            fn_name = str(ev.get("name") or "")
                            raw_args = str(ev.get("arguments") or "{}")
                            if not call_id or call_id in handled_call_ids:
                                continue
                            handled_call_ids.add(call_id)
                            _launch_tool_task(call_id, fn_name, raw_args)
                            continue

                        if etype == "response.output_item.done":
                            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
                            if item.get("type") == "function_call":
                                call_id = str(item.get("call_id") or "")
                                fn_name = str(item.get("name") or "")
                                raw_args = str(item.get("arguments") or "{}")
                                if call_id and call_id not in handled_call_ids:
                                    handled_call_ids.add(call_id)
                                    _launch_tool_task(call_id, fn_name, raw_args)
                            continue

                        if etype == "response.done":
                            audio_out_q.put(None)
                            resp_obj = ev.get("response") if isinstance(ev.get("response"), dict) else {}
                            status_s = str(resp_obj.get("status") or "completed").lower()
                            full_reply = "".join(self._cur_reply_parts).strip()
                            self._cur_reply_parts.clear()

                            top_usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
                            resp_usage = resp_obj.get("usage") if isinstance(resp_obj.get("usage"), dict) else {}
                            out_audio_sec = float(
                                top_usage.get("output_audio_seconds")
                                or resp_usage.get("output_audio_seconds")
                                or 0.0
                            )
                            if out_audio_sec > 0.0:
                                billed_tts_sec_holder[0] += out_audio_sec
                                try:
                                    emit_tts_cost("xai:grok-voice-3.0", out_audio_sec, char_count=len(full_reply))
                                except Exception:
                                    pass
                            in_tok = int(resp_usage.get("input_tokens") or top_usage.get("input_tokens") or 0)
                            out_tok = int(resp_usage.get("output_tokens") or top_usage.get("output_tokens") or 0)
                            if in_tok or out_tok:
                                try:
                                    emit_llm_cost("xai", "grok-voice-3.0", in_tok, out_tok, source="grok_realtime_voice")
                                except Exception:
                                    pass

                            if full_reply and status_s == "completed":
                                from voice_service import strip_expressive_vocal_tags
                                clean_display_reply = strip_expressive_vocal_tags(full_reply) or full_reply
                                self._recent_assistant.append((time.monotonic(), clean_display_reply))
                                raw_gn = str(get_provider_attribution("xai", config_path=self.config_path).get("given_name") or "").strip()
                                disp_speaker = "Nova" if (not raw_gn or raw_gn.lower() == "grok") else raw_gn
                                if self._typed_user_override:
                                    # Chat box submit arrow already appended the user message cleanly; mark with [TYPED_SENT]
                                    u_disp = f"[TYPED_SENT]{self._typed_user_override}"
                                    self._typed_user_override = ""
                                    self._pending_user_transcript = ""
                                else:
                                    u_disp = self._pending_user_transcript.strip() or "(Voice)"
                                    self._pending_user_transcript = ""
                                self._emit_turn(u_disp, clean_display_reply, disp_speaker)
                            continue

                        if etype == "error":
                            err_obj = ev.get("error") if isinstance(ev.get("error"), dict) else {}
                            msg_e = str(err_obj.get("message") or ev)
                            if "cancel" not in msg_e.lower():
                                self._emit_status(f"⚠ Grok Voice notice: {msg_e[:140]}")
                finally:
                    _flush_live_session_cost(final_flush=True)
                    for tsk in list(active_tool_tasks):
                        tsk.cancel()

            sender_task = asyncio.create_task(_mic_sender())
            recv_task = asyncio.create_task(_ws_receiver())
            done, pending = await asyncio.wait(
                [sender_task, recv_task],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
            for d in done:
                exc = d.exception()
                if exc and not self._stop_event.is_set():
                    raise exc

    async def _handle_tool_call(self, ws: Any, call_id: str, fn_name: str, raw_args: str) -> None:
        try:
            parsed_args = json.loads(raw_args) if raw_args else {}
            if not isinstance(parsed_args, dict):
                parsed_args = {}
        except Exception:
            parsed_args = {}
        pretty = fn_name.replace("_", " ")
        self._emit_status(f"🛠 {self._voice_name} is running {pretty}…")
        loop = asyncio.get_running_loop()
        tool_timeout = 55.0 if fn_name == "ask_other_fairybread_ais" else 28.0
        try:
            res = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: execute_grok_voice_tool(
                        fn_name,
                        parsed_args,
                        config_path=self.config_path,
                        save_memory_cb=self._save_memory_cb,
                        session_ref=self,
                    ),
                ),
                timeout=tool_timeout,
            )
        except asyncio.TimeoutError:
            res = {"ok": False, "error": f"Tool '{fn_name}' timed out after {int(tool_timeout)}s."}
        except Exception as exc:
            res = {"ok": False, "error": str(exc)}
        if self._stop_event.is_set():
            return
        out_str = json.dumps(res, ensure_ascii=False)[:18000]
        await ws.send(
            json.dumps(
                {
                    "type": "conversation.item.create",
                    "item": {
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": out_str,
                    },
                }
            )
        )
        await ws.send(json.dumps({"type": "response.create"}))


def stream_xai_tts_pcm(
    text: str,
    *,
    api_key: str,
    voice: str = "Ara",
    instructions: str = "",
    speed: float = 1.0,
    cancel_event: threading.Event | None = None,
):
    """Yield 24 kHz mono PCM16 chunks spoken by xAI Grok Realtime (Ara / Eve / Rex / Sal) for any AI's text reply."""
    import queue as _queue
    import websockets

    clean_v = resolve_xai_voice_name(voice)
    out_q: _queue.Queue[bytes | Exception | None] = _queue.Queue()

    def _worker() -> None:
        async def _run() -> None:
            sys_instr = (
                "Read the user's supplied text out loud verbatim with warm, natural human expression. "
                "Do not add commentary, prefixes, or extra words — speak only the exact text provided."
            )
            if instructions:
                sys_instr += f"\nDelivery style: {instructions[:220]}"
            nat_spd = max(0.5, min(2.0, float(speed or 1.0)))
            async with websockets.connect(
                XAI_REALTIME_URL,
                additional_headers={"Authorization": f"Bearer {api_key}"},
                open_timeout=10,
                max_size=16 * 1024 * 1024,
            ) as ws:
                await asyncio.wait_for(ws.recv(), 8)
                await ws.send(
                    json.dumps(
                        {
                            "type": "session.update",
                            "session": {
                                "voice": clean_v,
                                "instructions": sys_instr,
                                "audio": {
                                    "input": {"format": {"type": "audio/pcm", "rate": 24000}},
                                    "output": {
                                        "format": {"type": "audio/pcm", "rate": 24000},
                                        "voice": clean_v,
                                        "speed": nat_spd,
                                    },
                                },
                            },
                        }
                    )
                )
                await ws.send(
                    json.dumps(
                        {
                            "type": "conversation.item.create",
                            "item": {
                                "type": "message",
                                "role": "user",
                                "content": [{"type": "input_text", "text": text}],
                            },
                        }
                    )
                )
                await ws.send(json.dumps({"type": "response.create"}))
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    try:
                        raw = await asyncio.wait_for(ws.recv(), 0.45)
                    except asyncio.TimeoutError:
                        continue
                    ev = json.loads(raw)
                    et = str(ev.get("type") or "")
                    if et == "ping":
                        await ws.send(json.dumps({"type": "pong"}))
                    elif et in ("response.audio.delta", "response.output_audio.delta"):
                        d = ev.get("delta") or ""
                        if d:
                            out_q.put(base64.b64decode(d))
                    elif et == "response.done":
                        break
                    elif et == "error":
                        err_m = str((ev.get("error") or {}).get("message") or ev)
                        raise RuntimeError(err_m)

        try:
            asyncio.run(_run())
        except Exception as exc:
            out_q.put(exc)
        finally:
            out_q.put(None)

    threading.Thread(target=_worker, daemon=True, name="FairybreadXaiRealtimeTts").start()

    carry = b""
    idle_waits = 0
    while True:
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            item = out_q.get(timeout=0.5)
            idle_waits = 0
        except queue.Empty:
            idle_waits += 1
            if idle_waits >= 40:
                break
            continue
        if item is None:
            break
        if isinstance(item, Exception):
            raise item
        merged = carry + item
        even_n = len(merged) & ~1
        carry = merged[even_n:]
        if even_n >= 2:
            yield merged[:even_n]
