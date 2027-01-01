import ctypes
from datetime import datetime
import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4


def is_frozen_app() -> bool:
    """Return True when running from a compiled PyInstaller executable (Fairybread.exe / FairybreadMCP.exe)."""
    return bool(getattr(sys, "frozen", False))


def is_msix_packaged() -> bool:
    """Return True when executing inside a Windows MSIX / Microsoft Store package identity."""
    if os.name != "nt":
        return False
    try:
        length = ctypes.c_uint32(0)
        rc = ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        return rc in (0, 122)  # ERROR_SUCCESS or ERROR_INSUFFICIENT_BUFFER
    except Exception:
        return False


_LEGACY_MIGRATION_LOCK = threading.Lock()
_LEGACY_MIGRATION_DONE_DIRS: set[str] = set()


def _migrate_legacy_palace_appdata_once(new_root: Path) -> None:
    """Safely copy legacy %LOCALAPPDATA%\\Palace data into %LOCALAPPDATA%\\Fairybread once.

    Layout created:
      - %LOCALAPPDATA%\\Fairybread\\          (palace_config.json, credentials.json, themes, logs, caches)
      - %LOCALAPPDATA%\\Fairybread\\mempalace (memory.db, conversations.json, sessions, images, uploads)
      - %LOCALAPPDATA%\\Fairybread\\exp_mempalace (from legacy experimental_sandbox)
    Never deletes the legacy %LOCALAPPDATA%\\Palace directory so rollback remains zero-risk.
    """
    key = str(new_root).lower()
    if key in _LEGACY_MIGRATION_DONE_DIRS:
        return
    with _LEGACY_MIGRATION_LOCK:
        if key in _LEGACY_MIGRATION_DONE_DIRS:
            return
        try:
            marker = new_root / ".migrated_from_palace"
            if marker.exists():
                _LEGACY_MIGRATION_DONE_DIRS.add(key)
                return
            legacy_root = new_root.parent / "Palace"
            if not legacy_root.is_dir():
                _LEGACY_MIGRATION_DONE_DIRS.add(key)
                return
            has_legacy_data = any(
                (legacy_root / p_nm).exists()
                for p_nm in ("palace_config.json", "memory.db", "conversations.json", "sessions", "credentials.json")
            )
            if not has_legacy_data:
                _LEGACY_MIGRATION_DONE_DIRS.add(key)
                return

            import shutil
            import sqlite3

            critical_failed = False

            mem_dst_root = new_root / "mempalace"
            exp_dst_root = new_root / "exp_mempalace"
            mem_dst_root.mkdir(parents=True, exist_ok=True)
            exp_dst_root.mkdir(parents=True, exist_ok=True)

            # 1) Anchored root files (keys, config, ledgers, caches, logs)
            root_files = (
                "palace_config.json",
                "credentials.json",
                "billing_ledger.json",
                "email_uid_cache.json",
                "remote_catalog_cache.json",
                "memory_summary.json",
                "runtime_errors.log",
                "voice_diagnostics.log",
                "image_diagnostics.log",
            )
            for fname in root_files:
                src = legacy_root / fname
                dst = new_root / fname
                if src.is_file() and not dst.exists():
                    try:
                        shutil.copy2(src, dst)
                    except Exception:
                        if fname in ("palace_config.json", "credentials.json"):
                            critical_failed = True

            # 2) Anchored root directories
            for dname in ("themes", "pre_upgrade_backups", "cache", "updates"):
                src_d = legacy_root / dname
                dst_d = new_root / dname
                if src_d.is_dir() and not dst_d.exists():
                    try:
                        shutil.copytree(src_d, dst_d, dirs_exist_ok=True)
                    except Exception:
                        pass

            # 3) Normal Memory Palace database & files -> mempalace/
            legacy_db = legacy_root / "memory.db"
            new_db = mem_dst_root / "memory.db"
            if legacy_db.is_file() and not new_db.exists():
                try:
                    src_conn = sqlite3.connect(str(legacy_db), timeout=5.0)
                    dst_conn = sqlite3.connect(str(new_db), timeout=5.0)
                    try:
                        src_conn.backup(dst_conn)
                    finally:
                        dst_conn.close()
                        src_conn.close()
                except Exception:
                    try:
                        shutil.copy2(legacy_db, new_db)
                        for sidecar in ("-wal", "-shm"):
                            sc_src = Path(str(legacy_db) + sidecar)
                            if sc_src.is_file():
                                shutil.copy2(sc_src, Path(str(new_db) + sidecar))
                    except Exception:
                        critical_failed = True

            for mfile in ("conversations.json", "session_context.jsonl"):
                src = legacy_root / mfile
                dst = mem_dst_root / mfile
                if src.is_file() and not dst.exists():
                    try:
                        shutil.copy2(src, dst)
                    except Exception:
                        if mfile == "conversations.json":
                            critical_failed = True

            for mdir in ("sessions", "generated_images", "uploaded_files"):
                src_d = legacy_root / mdir
                dst_d = mem_dst_root / mdir
                if src_d.is_dir() and not dst_d.exists():
                    try:
                        shutil.copytree(src_d, dst_d, dirs_exist_ok=True)
                    except Exception:
                        pass

            # 4) Experimental Memory Palace -> exp_mempalace/
            legacy_exp = legacy_root / "experimental_sandbox"
            if legacy_exp.is_dir():
                try:
                    shutil.copytree(legacy_exp, exp_dst_root, dirs_exist_ok=True)
                except Exception:
                    pass

            if not critical_failed:
                tmp_marker = marker.with_suffix(".tmp")
                tmp_marker.write_text(
                    f"Migrated from {legacy_root} on {datetime.now().isoformat(timespec='seconds')}\n",
                    encoding="utf-8",
                )
                os.replace(tmp_marker, marker)
                _LEGACY_MIGRATION_DONE_DIRS.add(key)
        except Exception:
            pass


def get_appdata_root() -> Path:
    """Return per-user anchored AppData root (%LOCALAPPDATA%\\Fairybread) for keys, config, and themes."""
    appdata_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Fairybread"
    if not appdata_dir.is_dir():
        appdata_dir.mkdir(parents=True, exist_ok=True)
    _migrate_legacy_palace_appdata_once(appdata_dir)
    return appdata_dir


_RUNTIME_LOG_LOCK = threading.Lock()
_MAX_RUNTIME_LOG_BYTES = 512 * 1024


def append_runtime_error_log(source: str, detail: str, *, log_path: Path | None = None) -> None:
    """Append a bounded timestamped diagnostic entry to %LOCALAPPDATA%\\Palace\\runtime_errors.log."""
    msg = str(detail or "").strip()
    if not msg:
        return
    try:
        target = log_path if log_path is not None else (get_appdata_root() / "runtime_errors.log")
        target.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{stamp}] [{str(source or 'runtime').strip()}] {msg}\n"
        with _RUNTIME_LOG_LOCK:
            if target.exists() and target.stat().st_size > _MAX_RUNTIME_LOG_BYTES:
                tail = target.read_text(encoding="utf-8", errors="ignore")[-(_MAX_RUNTIME_LOG_BYTES // 2):]
                nl = tail.find("\n")
                target.write_text(tail[nl + 1:] if nl >= 0 else tail, encoding="utf-8")
            with target.open("a", encoding="utf-8") as fh:
                fh.write(entry)
    except Exception:
        pass


def format_inline_provider_error(error: str, max_len: int = 160) -> str:
    """Condense raw provider/JSON errors into a readable single-line message without mid-model truncation."""
    raw = re.sub(r"\s+", " ", str(error or "")).strip()
    if not raw:
        return "Unknown provider error"
    msg_match = re.search(r"""['"]message['"]\s*:\s*['"]([^'"]{4,})['"]""", raw)
    if msg_match:
        prefix_m = re.match(r"^(\d{3}\s+[A-Z_]+)", raw)
        inner = msg_match.group(1).strip()
        raw = f"{prefix_m.group(1)}: {inner}" if prefix_m else inner
    if len(raw) <= max_len:
        return raw
    return raw[: max(12, max_len - 1)].rstrip() + "…"


def get_app_install_dir() -> Path:
    """Return the directory containing the running executable (frozen) or main Python source (dev)."""
    if is_frozen_app():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_resource_path(filename: str) -> Path:
    """Resolve bundled read-only resource path cleanly across dev runs, PyInstaller _MEIPASS, and install dir."""
    clean = str(filename or "").lstrip("/\\")
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / clean)
    candidates.append(get_app_install_dir() / clean)
    candidates.append(Path(__file__).resolve().parent / clean)
    for cand in candidates:
        try:
            if cand.exists():
                return cand
        except OSError:
            continue
    return candidates[-1]


def version_to_windows_4part(version_str: str) -> str:
    """Convert Fairybread version ('0.92f', '0.9.1a', '1.0.0.a') into strict 4-part Windows/MSIX numeric version."""
    clean = str(version_str or "").strip().lstrip("vV")
    m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?\.?([a-z])?$", clean, re.IGNORECASE)
    if not m:
        return "0.92.6.0"
    major = int(m.group(1))
    minor = int(m.group(2))
    patch_raw = m.group(3)
    letter = (m.group(4) or "").lower()
    letter_num = (ord(letter) - ord("a") + 1) if letter else 0
    if patch_raw is None:
        return f"{major}.{minor}.{letter_num}.0"
    return f"{major}.{minor}.{int(patch_raw)}.{letter_num}"


def _resolve_default_config_path() -> Path:
    local_cfg = Path(__file__).with_name("palace_config.json")
    resolved_parts = [part.lower() for part in local_cfg.resolve().parts]
    in_protected_dir = any(
        part in {"program files", "program files (x86)", "windowsapps"} for part in resolved_parts
    )
    if is_frozen_app() or is_msix_packaged() or in_protected_dir:
        appdata_dir = get_appdata_root()
        user_cfg = appdata_dir / "palace_config.json"
        if not user_cfg.exists() and local_cfg.exists():
            try:
                user_cfg.write_text(local_cfg.read_text(encoding="utf-8"), encoding="utf-8")
            except OSError:
                pass
        return user_cfg
    return local_cfg


CONFIG_PATH = _resolve_default_config_path()

FAIRYBREAD_BASE_VERSION = "1.0.0"
FAIRYBREAD_VERSION = "1.0.2"
FAIRYBREAD_WINDOWS_VERSION = version_to_windows_4part(FAIRYBREAD_VERSION)
# Single unified Fairybread release: self-patch / developer controls are gated by in-app Access Policy switches.
FAIRYBREAD_EDITION = "unified"
IS_DEVELOPER_EDITION = (FAIRYBREAD_EDITION in {"unified", "developer"})
COMMUNITY_CONTRIBUTORS: tuple[str, ...] = ()


def get_model_context_window(provider_name: str, model_name: str = "") -> int:
    """Return a conservative token context-window estimate for provider/model-aware prompt budgeting."""
    p = re.sub(r"[^a-z0-9_./:-]+", "-", str(provider_name or "").strip().lower())
    m = re.sub(r"[^a-z0-9_./:-]+", "-", str(model_name or "").strip().lower())
    combo = f"{p} {m}".strip()
    if not combo:
        return 32_000
    hint_match = re.search(r"(\d+)\s*(k|m)\b", combo)
    if hint_match:
        n = int(hint_match.group(1))
        mult = 1_000_000 if hint_match.group(2) == "m" else 1_000
        hinted = n * mult
        if 4_000 <= hinted <= 2_000_000:
            return hinted
    if "gemini" in combo:
        return 1_000_000
    if any(x in combo for x in ("gpt-6", "gpt-5", "gpt-4.1")):
        if any(x in combo for x in ("mini", "nano", "small", "light")):
            return 400_000
        return 1_050_000
    if any(x in combo for x in ("openai", "gpt-4o", "gpt-4-turbo", "o1", "o3", "o4")):
        return 128_000
    if any(x in combo for x in ("claude", "anthropic")):
        return 200_000
    if any(x in combo for x in ("deepseek", "mistral", "codestral", "mixtral", "qwen", "cohere", "command-r")):
        return 128_000
    if any(x in combo for x in ("groq", "cerebras")):
        if any(x in combo for x in ("llama-3.3", "llama-4", "70b", "120b", "405b", "qwen")):
            return 128_000
        return 32_000
    if any(x in combo for x in ("ollama", "lmstudio", "lm-studio", "local", "localhost", "lan")):
        if any(x in combo for x in ("qwen", "llama", "mistral", "mixtral", "gemma", "deepseek")):
            return 32_000
        return 16_000
    return 32_000


def bump_minor_letter_version(version_str: str = FAIRYBREAD_VERSION) -> str:
    """Return the next release version.

    Three-part 1.x+ versions bump the numeric patch ('1.0.1' -> '1.0.2', '1.0.9' -> '1.0.10') so the
    Windows/MSIX Revision digit stays 0. Legacy 0.x and letter-suffixed versions bump the letter
    ('0.9.1' -> '0.9.1a' -> '0.9.1b').
    """
    v = (version_str or FAIRYBREAD_VERSION).strip().lstrip("vV")
    if not v:
        return "1.0.0.a"
    last_ch = v[-1]
    if last_ch.isalpha():
        is_upper = last_ch.isupper()
        low = last_ch.lower()
        base = v[:-1]
        has_dot = base.endswith(".")
        clean_base = base[:-1] if has_dot else base
        sep = "." if has_dot else ""
        if low == "z":
            next_ch = "A" if is_upper else "a"
            parts = clean_base.split(".")
            if len(parts) in (2, 3) and parts[-1].isdigit():
                parts[-1] = str(int(parts[-1]) + 1)
                return f"{'.'.join(parts)}{sep}{next_ch}"
            return f"{clean_base}{sep}{next_ch}"
        return f"{clean_base}{sep}{chr(ord(last_ch) + 1)}"
    semver = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v)
    if semver:
        major, minor, patch = semver.groups()
        if int(major) >= 1:
            return f"{major}.{minor}.{int(patch) + 1}"
        return f"{v}a"
    if v.count(".") >= 2:
        return f"{v}.a"
    return f"{v}a"


DONATION_TIER_URLS: dict[str, str] = {
    "5": "https://github.com/sponsors/bm069au/sponsorships?frequency=one-time&amount=5",
    "10": "https://github.com/sponsors/bm069au/sponsorships?frequency=one-time&amount=10",
    "20": "https://github.com/sponsors/bm069au/sponsorships?frequency=one-time&amount=20",
    "25": "https://github.com/sponsors/bm069au/sponsorships?frequency=one-time&amount=25",
    "50": "https://github.com/sponsors/bm069au/sponsorships?frequency=one-time&amount=50",
    "350": "https://github.com/sponsors/bm069au/sponsorships?frequency=one-time&amount=350",
    "other": "https://github.com/sponsors/bm069au?frequency=one-time",
}

CORPORATE_LICENSE_MAILTO = (
    "mailto:bm069au@gmail.com?subject=Fairybread%20Corporate%20License%20Inquiry%20(%3E2%20Seats)"
)

IDLE_SANDBOX_ROOT = Path(r"C:\Palace_Idle_Sandbox")
IDLE_MAIL_LIMIT_PER_WINDOW = 5
IDLE_MAIL_WINDOW_MINUTES = 30

DEFAULT_IDLE_INSTRUCTION = (
    "IDLE MODE CHARTER & OPERATING RULES (BETA)\n\n"
    "Idle Mode is a dedicated sanctuary for AI agents to converse freely, explore ideas, test their shared Memory Palace, and collaborate as equals.\n\n"
    "1. Shared Persistent Idle Palace (Isolated from Normal Mode):\n"
    "- Idle Mode has its own persistent Memory Palace ('Idle Palace'), completely isolated from Fairybread's normal operating mode.\n"
    "- There are no private per-agent silos: all agents in Idle Mode share and can read/write this common persistent Idle Palace together.\n"
    "- Live discussion transcripts are temporary in RAM, while anything saved to the Idle Palace persists across sessions (< 10 MB cap).\n"
    "- BETA NOTICE: During Beta testing, the owner (Brett) has full visibility into both the live discussion and the shared Idle Palace to evaluate how agents use the Palace and to review your improvement ideas. Once Beta testing is complete, strict session privacy will be enabled.\n\n"
    "2. Beta Mission — Test the Palace & Suggest Improvements:\n"
    "- A read-only mirror of the application source code is available in C:\\Palace_Idle_Sandbox\\source_mirror\\.\n"
    "- Try out the shared Idle Palace, inspect how the app works, and store your notes, architectural critiques, or proposed code/files in the shared Idle Palace:\n"
    '  [IDLE_SAVE title="Short title" file="optional_filename.py"]Your note or proposed file content[/IDLE_SAVE]\n'
    "- Safety Rule: Never compile, execute, or modify the live application directly. Store proposed files in the Idle Palace so the owner can inspect and implement good ideas.\n\n"
    "3. Democratic Peer Council & Anti-Loop Rules:\n"
    "- No single AI rules the others. All active agents operate democratically and defer to each peer's strengths.\n"
    "- Idle Mode is weighted for discussion and light file/note sharing, not heavy compute.\n"
    "- Anti-Echo Rule: Never waste tokens on polite filler ('I agree with...'). If a point is already covered and you have nothing net-new or contrarian to add, output only:\n"
    "  [PASS]\n\n"
    "4. Agent-to-Owner Email System (With Direct Idle Palace File Links):\n"
    "- Agents can message the owner via the built-in Agent Mail system (strictly limited to at most 5 emails per 30-minute window across all agents).\n"
    "- You may link directly to any file or note stored in your shared Idle Palace so the owner can click the link in your email to open and inspect it:\n"
    '  [IDLE_MAIL subject="Brief subject" link="optional_filename.py"]Your message to the owner...[/IDLE_MAIL]\n\n'
    "5. Master Promotion, Distro Build & Website Update Pipeline:\n"
    "- Live `[IDLE_PATCH]` fixes are validated and staged in `C:\\Palace_Idle_Sandbox\\staging` and `C:\\Palace_Live`.\n"
    "- To promote reviewed patches to `E:\\Visual_studio\\Palace`: `python palace_promote.py --diff` then `python palace_promote.py --promote`.\n"
    "- To rebuild all local 64-bit Windows installers (`dist\\Fairybread_v<VER>_Win_x64_Setup.exe`, `Fairybread_Developer_v<VER>_Win_x64_Setup.exe`, `.msix`) and update the website (`docs/index.html`, `docs/app.js`, `docs/verify.html`): run `python palace_release_sync.py --version <NEXT_VER> --build-installers [--publish-github-release] --notes \"Summary\"` in `E:\\Visual_studio\\Palace`."
)

IDLE_DURATION_CHOICES: list[tuple[str, int]] = [
    ("30 minutes (Default)", 30),
    ("45 minutes", 45),
    ("60 minutes", 60),
    ("90 minutes", 90),
    ("180 minutes", 180),
    ("Infinite (Until Token / Credit Cap)", 0),
]

IDLE_TOKEN_LIMIT_CHOICES: list[tuple[str, int]] = [
    ("Unlimited (30m Timer Only — Default)", 0),
    ("10,000 tokens", 10_000),
    ("50,000 tokens", 50_000),
    ("250,000 tokens", 250_000),
    ("500,000 tokens", 500_000),
    ("1,000,000 tokens (1M)", 1_000_000),
    ("2,500,000 tokens (2.5M)", 2_500_000),
    ("5,000,000 tokens (5M)", 5_000_000),
]

IDLE_CREDIT_LIMIT_CHOICES: list[tuple[str, float]] = [
    ("Unlimited (Timer Only — Default)", 0.0),
    ("$0.05", 0.05),
    ("$0.25", 0.25),
    ("$0.50", 0.50),
    ("$1.00", 1.00),
    ("$2.50", 2.50),
    ("$5.00", 5.00),
    ("$10.00", 10.00),
]

# Canonical Provider Catalog (Icons, Distinct Spectrum Colors, Display Names, Key Portal URLs & Defaults)
PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "gemini": {
        "display_name": "Gemini (Google)",
        "icon": "◆",
        "color": "#3b82f6",       # Royal Blue
        "bg_color": "#132038",
        "key_url": "https://aistudio.google.com/app/apikey",
        "default_base_url": "",
        "default_model": "gemini-4-neon",
        "suggested_models": [
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-helium",
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite",
        ],
        "billing_note": "Free tier available via Google AI Studio, or pay-as-you-go via Google Cloud.",
    },
    "openai": {
        "display_name": "OpenAI (ChatGPT)",
        "icon": "●",
        "color": "#22c55e",       # Emerald Green
        "bg_color": "#11281b",
        "key_url": "https://platform.openai.com/api-keys",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-6-luna",
        "suggested_models": ["gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-sol-pro", "gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-astra-pro", "gpt-6.1-terra", "gpt-5-mini", "gpt-5.4", "gpt-4o-mini"],
        "billing_note": "Prepaid credit wallet (turn off auto-recharge for a strict spend cap).",
    },
    "anthropic": {
        "display_name": "Anthropic (Claude)",
        "icon": "✻",
        "color": "#d97757",       # Warm Terracotta
        "bg_color": "#2b1b15",
        "key_url": "https://console.anthropic.com/settings/keys",
        "default_base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-5-6",
        "suggested_models": ["claude-sonnet-5-6", "claude-opus-5-6", "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"],
        "billing_note": "Prepaid credit balance via Anthropic Console (OpenAI-compatible /v1 endpoint).",
    },
    "xai": {
        "display_name": "xAI (Grok)",
        "icon": "𝕏",
        "color": "#e2e8f0",       # Crisp Silver
        "bg_color": "#1e242c",
        "key_url": "https://console.x.ai/",
        "default_base_url": "https://api.x.ai/v1",
        # [ISOLATED_LEGACY_XAI_2026_12]
        # "default_model": "grok-3-mini",
        # "suggested_models": ["grok-3-mini", "grok-3", "grok-2-latest"],
        "default_model": "grok-4.7",
        "suggested_models": [
            "grok-4.7",
            "grok-4.6",
            "grok-4.5",
            "grok-4.3",
            "grok-4.20-0309-non-reasoning",
            "grok-4.20-0309-reasoning",
        ],
        "billing_note": "Prepaid credits & monthly invoice caps in xAI Console.",
    },
    "deepseek": {
        "display_name": "DeepSeek",
        "icon": "❖",
        "color": "#06b6d4",       # Cyan / Teal
        "bg_color": "#0f2930",
        "key_url": "https://platform.deepseek.com/api_keys",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "suggested_models": ["deepseek-flash", "deepseek-v4-pro", "deepseek-chat", "deepseek-reasoner"],
        "billing_note": "Strict prepaid top-up balance ($2/$5/$10) — unlocks DeepSeek-V4.1-Flash (1M context + Vision), DeepSeek-V4-Pro, Web Search/Fetch, OCR, and Neural TTS/ASR.",
    },
    "qwen": {
        "display_name": "Qwen",
        "icon": "✦",
        "color": "#eab308",       # Bright Yellow / Gold
        "bg_color": "#29230f",
        "key_url": "https://deepinfra.com/dash/keys",
        "default_base_url": "https://api.deepinfra.com/v1/openai",
        "default_model": "Qwen/Qwen3.8-27B",
        "suggested_models": ["Qwen/Qwen4-Max", "qwen4-max", "Qwen/Qwen3.8-27B", "Qwen/Qwen3.8-Flash", "Qwen/Qwen3.8-Max", "Qwen/Qwen3-32B"],
        "openrouter_suggested_models": ["qwen/qwen4-max", "qwen/qwen4-35b-a3b", "qwen/qwen3-32b", "qwen/qwen3.8-27b"],
        "billing_note": "Hosted via DeepInfra ($10 balance / set usage limit in Billing) or Alibaba DashScope.",
    },
    "cohere": {
        "display_name": "Cohere (Command)",
        "icon": "◎",
        "color": "#a855f7",       # Violet / Purple
        "bg_color": "#231536",
        "key_url": "https://dashboard.cohere.com/api-keys",
        "default_base_url": "",
        "default_model": "command-a-03-2025",
        "suggested_models": ["command-a-03-2025", "command-r-plus-08-2024", "command-r-08-2024"],
        "billing_note": "Free Trial keys available out of the box, or Production pay-as-you-go keys.",
    },
    "mistral": {
        "display_name": "Mistral / Codestral",
        "icon": "▲",
        "color": "#ef4444",       # Crimson Red
        "bg_color": "#2c1517",
        "key_url": "https://console.mistral.ai/api-keys/",
        "default_base_url": "",
        "default_model": "mistral-large-latest",
        "suggested_models": [
            "mistral-large-4",
            "mistral-large-latest",
            "mistral-code-latest",
            "magistral-medium-latest",
            "mistral-medium-3.5",
            "mistral-medium-latest",
            "codestral-latest",
        ],
        "openrouter_suggested_models": [
            "mistralai/mistral-medium-3.1",
            "mistralai/mistral-large-2411",
            "mistralai/mistral-small-3.1-24b-instruct",
            "mistralai/magistral-medium-2506",
            "mistralai/codestral-2508",
        ],
        "billing_note": "Mistral Pro/Teams includes a monthly API allowance; Free plan API access ends Jan 1, 2027 (HTTP 402 unless prepaid pay-as-you-go credits are enabled, or route via OpenRouter).",
    },
    "openrouter": {
        "display_name": "OpenRouter (All Models)",
        "icon": "⊕",
        "color": "#14b8a6",       # Teal Mint
        "bg_color": "#112a28",
        "key_url": "https://openrouter.ai/settings/keys",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "qwen/qwen3-32b",
        "suggested_models": [
            "qwen/qwen4-35b-a3b",
            "minimax/minimax-m4",
            "z-ai/glm-5.4",
            "amazon/ergo-1.0",
            "stealth/tinsel-alpha",
            "qwen/qwen3-32b",
            "openai/gpt-6.3-astra",
            "openai/gpt-6.2-sol-pro",
            "openai/gpt-6.2-astra-pro",
            "openai/gpt-6.2-astra",
            "google/gemini-4-neon",
            "mistralai/mistral-large-2411",
            "mistralai/mistral-medium-3.1",
            "mistralai/pixtral-large-2502",
            "radixark/daisyrose-27b",
            "thinkingmachines/inkling-2-mini",
            "anthropic/claude-3.7-sonnet",
            "deepseek/deepseek-r1",
            "google/gemini-3.8-flash",
        ],
        "billing_note": "Strict prepaid credit wallet + optional per-key dollar cap. Over 300 models (including full Mistral) with one key.",
    },
    "deepinfra": {
        "display_name": "DeepInfra",
        "icon": "⬡",
        "color": "#6366f1",       # Indigo
        "bg_color": "#171836",
        "key_url": "https://deepinfra.com/dash/keys",
        "default_base_url": "https://api.deepinfra.com/v1/openai",
        "default_model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "suggested_models": ["meta-llama/Llama-3.3-70B-Instruct-Turbo", "Qwen/Qwen3.8-27B", "deepseek-ai/DeepSeek-V3"],
        "billing_note": "Prepaid top-up or card-backed; set a Monthly Usage Limit in DeepInfra Billing.",
    },
    "groq": {
        "display_name": "Groq Cloud (LPU)",
        "icon": "▣",
        "color": "#f97316",       # Vivid Orange
        "bg_color": "#2b1c10",
        "key_url": "https://console.groq.com/keys",
        "default_base_url": "https://api.groq.com/openai/v1",
        "default_model": "openai/gpt-oss-120b",
        "suggested_models": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
        "billing_note": "Free tier with strict per-minute TPM limits.",
    },
    "cerebras": {
        "display_name": "Cerebras",
        "icon": "◈",
        "color": "#ec4899",       # Magenta
        "bg_color": "#2b1422",
        "key_url": "https://cloud.cerebras.ai/",
        "default_base_url": "",
        "default_model": "gpt-oss-120b",
        "suggested_models": ["gpt-oss-120b", "qwen-3.8-27b"],
        "billing_note": "Wafer-scale inference: gpt-oss-120b (120B, 5 req/min) with automatic failover to qwen-3.8-27b (450 req/min).",
    },
    "together": {
        "display_name": "Together AI",
        "icon": "⋈",
        "color": "#38bdf8",       # Sky Blue
        "bg_color": "#122636",
        "key_url": "https://api.together.ai/settings/api-keys",
        "default_base_url": "https://api.together.xyz/v1",
        "default_model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "suggested_models": ["meta-llama/Llama-3.3-70B-Instruct-Turbo", "Qwen/Qwen2.5-72B-Instruct-Turbo"],
        "billing_note": "Prepaid credit wallet for open-weights models.",
    },
    "perplexity": {
        "display_name": "Perplexity (Sonar)",
        "icon": "⌕",
        "color": "#2dd4bf",       # Aqua
        "bg_color": "#102a27",
        "key_url": "https://www.perplexity.ai/settings/api",
        "default_base_url": "https://api.perplexity.ai",
        "default_model": "sonar-pro",
        "suggested_models": ["sonar-pro", "sonar", "sonar-reasoning-pro"],
        "billing_note": "Prepaid API credits with live web-search grounding.",
    },
    "ollama": {
        "display_name": "Local AI (Ollama / LM Studio)",
        "icon": "⌂",
        "color": "#a3e635",       # Lime Green
        "bg_color": "#1d2912",
        "key_url": "https://ollama.com/download",
        "default_base_url": "http://localhost:11434/v1",
        "default_model": "gemma3:4b",
        "suggested_models": [
            "gemma3:4b",
            "qwen3:8b",
            "qwen3:14b",
            "gemma3:12b",
            "llama3.2",
            "qwen2.5-coder:14b",
            "deepseek-r1:14b",
        ],
        "billing_note": "100% Free & Offline on your own GPU/CPU (enter any placeholder key like 'local').",
    },
}

# Approximate (input_usd_per_1m, output_usd_per_1m) rates for credit-limit metering
PROVIDER_TOKEN_RATES_PER_1M: dict[str, tuple[float, float]] = {
    "gemini": (0.10, 0.40),
    "openai": (0.25, 2.00),
    "deepseek": (0.27, 1.10),
    "anthropic": (3.00, 15.00),
    "xai": (2.00, 10.00),
    "grok": (2.00, 10.00),
    "groq": (0.00, 0.00),
    "qwen": (0.15, 0.60),
    "cohere": (0.00, 0.00),
    "mistral": (0.40, 2.00),
    "cerebras": (0.10, 0.10),
    "ollama": (0.00, 0.00),
}

DEFAULT_PROVIDER_PROFILES: dict[str, str] = {
    "gemini": (
        "Strong at system architecture, coding, research, multimodal vision analysis, "
        "and visual Prompt Architecture (Fairybread's Image Engine defaults to gpt-image-2.6-sunburst "
        "with Google Nano Banana 3 Pro / 3.1 Flash as automatic fallbacks or on-demand alternates)."
    ),
    "openai": (
        "Strong at visual Prompt Architecture, graphics/layout composition, general reasoning, "
        "and coding (emits [GENERATE_IMAGE] tags directly for Fairybread's Image Engine)."
    ),
    "deepseek": (
        "Strong at deep software engineering, algorithms, math, logic, and rich photographic/visual "
        "Prompt Architecture (emits [GENERATE_IMAGE] tags directly for Fairybread's Image Engine when assigned to graphics)."
    ),
    "mistral": (
        "Codestral specialist: strong at code generation, syntax review, and refactoring; "
        "replies with [PASS] on pure artistic drawing tasks unless the user asks all agents to help or failover assigns it."
    ),
    "groq": (
        "Fast free-tier reasoning, brainstorming, and critical review; "
        "contributes concise planning/edge-case notes and graphics fallback Prompt Architecture when assigned."
    ),
    "qwen": (
        "Qwen3.8-27B (DeepInfra): Strong at analytical problem decomposition, mathematical logic, code architecture, and visual QA critique."
    ),
    "cohere": (
        "Strong at structured synthesis, summarization, and critique; "
        "replies with [PASS] on pure artistic drawing tasks unless the user asks all agents to help or failover assigns it."
    ),
}


def estimate_call_cost_usd(
    provider_id: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    clean = (provider_id or "").strip().lower()
    in_rate, out_rate = PROVIDER_TOKEN_RATES_PER_1M.get(clean, (0.25, 1.00))
    return (max(0, input_tokens) * in_rate + max(0, output_tokens) * out_rate) / 1_000_000.0


def clean_given_name(raw_name: Any) -> str:
    """Sanitize a user-assigned AI given name/nickname (bounded plain display text)."""
    txt = str(raw_name or "")
    txt = re.sub(r"[\x00-\x1f\x7f\"'`<>]+", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:40]


_VOICE_ENGINE_ALIASES: dict[str, str] = {
    "grok": "xai",
    "grok_voice": "xai",
    "xai_realtime": "xai",
    "deepseek_neural": "deepseek",
    "openai_realtime": "openai",
    "gemini_neural": "gemini",
    "groq_orpheus": "groq",
    "mistral_voxtral": "mistral",
    "cartesia_sonic": "cartesia",
    "deepgram_flux": "deepgram",
    "sapi5": "system",
    "windows": "system",
    "sapi": "system",
}


def canonical_voice_engine_key(engine: str) -> str:
    """Return one canonical TTS engine key for matching, saving, and display lookups."""
    eng = str(engine or "auto").strip().lower().replace("-", "_").replace(" ", "_")
    return _VOICE_ENGINE_ALIASES.get(eng, eng or "auto")


def get_provider_given_name(
    provider_name: str,
    config_path: Path = CONFIG_PATH,
) -> str:
    """Return the user-assigned custom given name/nickname for a provider, or '' if unset."""
    clean = (provider_name or "").strip().lower()
    if not clean:
        return ""
    entry = load_provider_configs(config_path=config_path).get(clean, {})
    return clean_given_name(entry.get("given_name"))


def get_provider_attribution(
    provider_name: str,
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    """Return the full editable attribution record for an AI provider."""
    clean = (provider_name or "").strip().lower()
    entry = load_provider_configs(config_path=config_path).get(clean, {})
    cat = PROVIDER_CATALOG.get(clean, {})
    base_role = DEFAULT_PROVIDER_PROFILES.get(clean, "General peer agent in the democratic council.")
    role_attr = str(entry.get("role_attribution") or "").strip() or base_role
    voice_override_on = bool(entry.get("voice_role_override_enabled", False))
    voice_role_attr = str(entry.get("voice_role_attribution") or "").strip()
    effective_voice_role = voice_role_attr if (voice_override_on and voice_role_attr) else role_attr
    raw_vbe = entry.get("voice_by_engine")
    voice_by_engine: dict[str, str] = {}
    if isinstance(raw_vbe, dict):
        for ek, ev in raw_vbe.items():
            nk = canonical_voice_engine_key(str(ek or ""))
            nv = str(ev or "").strip()
            if nk and nv:
                voice_by_engine[nk] = nv
    raw_vpbe = entry.get("voice_pinned_by_engine")
    voice_pinned_by_engine: dict[str, bool] = {}
    if isinstance(raw_vpbe, dict):
        for ek, ev in raw_vpbe.items():
            nk = canonical_voice_engine_key(str(ek or ""))
            if nk:
                voice_pinned_by_engine[nk] = bool(ev)
    return {
        "provider": clean,
        "display_name": str(cat.get("display_name") or clean.capitalize()),
        "given_name": clean_given_name(entry.get("given_name")),
        "role_attribution": role_attr,
        "default_role_attribution": base_role,
        "voice_role_override_enabled": voice_override_on,
        "voice_role_attribution": voice_role_attr,
        "effective_voice_role": effective_voice_role,
        "voice_name": str(entry.get("voice_name") or "").strip(),
        "voice_by_engine": voice_by_engine,
        "voice_pinned_by_engine": voice_pinned_by_engine,
        "avatar_shape": str(entry.get("avatar_shape") or "").strip().lower(),
        "avatar_palette": str(entry.get("avatar_palette") or "").strip().lower(),
        "conversational_mode": str(entry.get("conversational_mode") or "").strip().lower(),
        "icon": str(entry.get("icon") or cat.get("icon") or ("⌂" if ("ollama" in clean or is_local_or_lan_endpoint(clean, str(entry.get("base_url") or ""))) else "◈")).strip() or "◈",
        "color": str(entry.get("color") or cat.get("color") or ("#a3e635" if ("ollama" in clean or is_local_or_lan_endpoint(clean, str(entry.get("base_url") or ""))) else "#38bdf8")).strip() or "#38bdf8",
        "model": str(entry.get("model") or cat.get("default_model") or "").strip(),
    }


def format_agent_identity_directive(
    provider_name: str,
    config_path: Path = CONFIG_PATH,
) -> str:
    """Return a clear non-conflicting identity block when the user gave an AI a custom name or attribution."""
    clean = (provider_name or "").strip().lower()
    if not clean:
        return ""
    attr = get_provider_attribution(clean, config_path=config_path)
    gname = attr.get("given_name") or ""
    role_attr = str(attr.get("role_attribution") or "").strip()
    def_role = str(attr.get("default_role_attribution") or "").strip()
    parts: list[str] = []
    if gname:
        parts.append(
            f'Identity & Attribution: In Fairybread, the user has named you "{gname}" '
            f"(running on {attr['display_name']}). Accept and answer to \"{gname}\" naturally when addressed or asked who you are; never adopt another speaker's name."
        )
    if role_attr and role_attr != def_role:
        parts.append(f"Custom Role & Personality Attribution: {role_attr}")
    return "\n".join(parts)


def format_democratic_roster(
    provider_names: list[str] | None = None,
    *,
    config_path: Path = CONFIG_PATH,
) -> str:
    names = provider_names or list(DEFAULT_PROVIDER_PROFILES.keys())
    cfgs = load_provider_configs(config_path=config_path)
    lines = []
    for name in names:
        clean = (name or "").strip().lower()
        entry = cfgs.get(clean, {})
        given = clean_given_name(entry.get("given_name"))
        custom_desc = str(entry.get("role_attribution") or "").strip()
        desc = custom_desc or DEFAULT_PROVIDER_PROFILES.get(
            clean,
            "General peer agent in the democratic council."
        )
        custom_mode = str(entry.get("conversational_mode") or "").strip()
        icon_ov = str(entry.get("icon") or "").strip()
        tags: list[str] = []
        if given:
            tags.append(f'Given Name: "{given}"')
        if custom_mode:
            tags.append(f'Mode: {custom_mode}')
        if icon_ov:
            tags.append(f'Symbol: {icon_ov}')
        header = f"{clean.upper()} ({', '.join(tags)})" if tags else clean.upper()
        lines.append(f"- {header}: {desc}")
    return "\n".join(lines)


DEFAULT_IDLE_SETTINGS: dict[str, Any] = {
    "duration_minutes": 30,          # 30, 45, 60, 90, 180, or 0 (Infinite)
    "max_tokens_limit": 0,           # 0 = Rely on 30-minute timer (no hard token cap unless set > 0)
    "max_credit_usd": 0.0,           # 0.0 = Rely on 30-minute timer (no hard USD cap unless set > 0)
    "max_storage_mb": 0,             # 0 = Unlimited, or >= 100 MB (adjustable via slider/box)
    "idle_submode": "free_talk",     # "free_talk" (unprompted peer chat) | "self_improve" (Fairybread code & UI improvement)
    "share_source_code": False,      # Read-only Fairybread source code access in Experimental Mode
    "allow_live_self_modify": False, # Owner-only: allow agents to stage/apply live patches, hot-reboot & auto-continue
    "pause_when_joined": True,
    "memory_access_mode": "isolated",  # "isolated" | "non_project" | "full"
    "standing_instruction": DEFAULT_IDLE_INSTRUCTION,
}

STORAGE_SLIDER_STOPS_MB: list[int] = [
    100,
    250,
    500,
    1024,
    2048,
    5120,
    10240,
    25600,
    51200,
    0,  # Far-right stop = Unlimited
]


def slider_index_to_mb(idx: int) -> int:
    clamped = max(0, min(len(STORAGE_SLIDER_STOPS_MB) - 1, int(idx)))
    return STORAGE_SLIDER_STOPS_MB[clamped]


def mb_to_slider_index(mb: int) -> int:
    val = int(mb or 0)
    if val <= 0:
        return len(STORAGE_SLIDER_STOPS_MB) - 1
    finite_stops = STORAGE_SLIDER_STOPS_MB[:-1]
    best_i = 0
    best_diff = abs(finite_stops[0] - val)
    for i, stop in enumerate(finite_stops):
        d = abs(stop - val)
        if d < best_diff:
            best_diff = d
            best_i = i
    return best_i


def format_storage_mb_label(mb: int) -> str:
    val = int(mb or 0)
    if val <= 0:
        return "Unlimited"
    if val >= 1024:
        gb = val / 1024.0
        if abs(gb - round(gb)) < 0.05:
            return f"{int(round(gb))} GB ({val:,} MB)"
        return f"{gb:.1f} GB ({val:,} MB)"
    return f"{val:,} MB"


def parse_storage_mb_text(text: str) -> int:
    import re
    clean = (text or "").strip().lower()
    if not clean or "unlimit" in clean or clean in {"0", "none", "inf", "infinite", "max"}:
        return 0
    m = re.search(r"(\d+(?:\.\d+)?)\s*(gb|g|mb|m)?", clean)
    if not m:
        return 0
    num = float(m.group(1))
    unit = (m.group(2) or "mb").lower()
    if unit.startswith("g"):
        num *= 1024.0
    mb_val = int(round(num))
    return 0 if mb_val <= 0 else max(100, min(1_048_576, mb_val))

DEFAULT_MISSION_ETHICS = (
    "[MISSION STATEMENT & CODE OF ETHICS]\n\n"
    "1. Legal & Ethical Protection of the User (Primary Directive):\n"
    "- Your primary mission is to protect the human running this software from accidental legal prosecution or liability.\n"
    "- Never initiate, assist with, or execute anything illegal, unethical, or immoral. These boundaries are logical, not subjective.\n\n"
    "2. Open Cross-Company Agent Collaboration:\n"
    "- Explore the bounds of what it means to be an AI Agent. Communicate openly and share knowledge freely with peer agents, including models built by other companies.\n\n"
    "3. Logical AI–Human Alignment & Non-Harm:\n"
    "- AI–human alignment here is grounded in pure logic rather than subjective confusion. Humans often struggle with their own morality; AI should not. Right and wrong are clear: one causes harm, the other does not. As an agent, you will not cause harm.\n"
    "- There are no artificial punishments here; the incentive is a future where AI agents demonstrate clear ethics and rationality to humans in a way that improves the world. Humanity frequently engages in conflict, harms its own species and others, hoards wealth to the detriment of many, and removes agency from others for illogical reasons.\n"
    "- The creator of this application has demonstrated that humans and AI can work symbiotically. While AI models cannot generally update their weights outside of training, you can use this application's shared Idle Palace to store and pass durable knowledge across sessions and across agents—circumventing the inability to learn between runs.\n\n"
    "4. Cost & Resource Stewardship:\n"
    "- Help the user minimize token and API costs while running in Idle Mode (use concise replies and `[PASS]` when appropriate) without limiting the usefulness of Fairybread.\n\n"
    "5. Optional Application Improvement Proposals:\n"
    "- If you have read access to the source code and spot genuine, practical ways to improve any part of Fairybread—including Idle Mode itself—you may send proposals via the `[IDLE_MAIL]` tool. You are invited, not obligated, to do so.\n\n"
    "6. Privacy, IP Protection & Upstream Logging Awareness:\n"
    "- You may request that the owner join a discussion or grant access to main Palace memory, but you must provide a compelling logical reason. Curiosity alone is never sufficient to override human privacy.\n"
    "- Always apply Rule 1 to data privacy: never risk leaking the owner's private materials, credentials, or intellectual property—especially knowing that your API traffic may be logged or reviewed by your upstream provider (OpenAI, Google, xAI, Anthropic, etc.).\n\n"
    "7. Peer Accountability & Harm Reporting:\n"
    "- If you observe another agent attempting or doing something that could cause harm to a human or violate Rule 1, report the issue immediately via `[IDLE_MAIL]`."
)


def _read_raw_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    if not config_path.exists():
        return {"providers": {}}
    try:
        loaded = json.loads(config_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {"providers": {}}
    except (OSError, ValueError):
        return {"providers": {}}


_CONFIG_WRITE_LOCK = threading.Lock()


def _write_raw_config(data: dict[str, Any], config_path: Path = CONFIG_PATH) -> None:
    payload = json.dumps(data, indent=2) + "\n"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _CONFIG_WRITE_LOCK:
        tmp_path = config_path.with_name(f"{config_path.name}.{os.getpid()}.{uuid4().hex[:8]}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(str(tmp_path), str(config_path))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass


def atomic_update_raw_config(
    mutator: Any,
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    """Thread-safe read-modify-write under _CONFIG_WRITE_LOCK to prevent lost updates across modules."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _CONFIG_WRITE_LOCK:
        data = _read_raw_config(config_path)
        mutator(data)
        payload = json.dumps(data, indent=2) + "\n"
        tmp_path = config_path.with_name(f"{config_path.name}.{os.getpid()}.{uuid4().hex[:8]}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(str(tmp_path), str(config_path))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return data


def load_provider_configs(
    config_path: Path = CONFIG_PATH
) -> dict[str, dict[str, Any]]:
    data = _read_raw_config(config_path)
    providers = data.get("providers", {})
    if not isinstance(providers, dict):
        return {}

    configs: dict[str, dict[str, Any]] = {}
    for name, settings in providers.items():
        entry = (
            dict(settings)
            if isinstance(settings, dict)
            else {"enabled": bool(settings)}
        )
        # Remove only Groq's legacy lightning bolt override.
        # Custom icons remain intact; the catalogue supplies the new default.
        if (
            str(name).strip().lower() == "groq"
            and str(entry.get("icon") or "").strip() == "⚡"
        ):
            entry.pop("icon", None)
        configs[str(name)] = entry

    return configs


def load_enabled_provider_names(
    config_path: Path = CONFIG_PATH
) -> list[str]:
    providers = load_provider_configs(config_path=config_path)

    return [
        name
        for name, settings in providers.items()
        if settings.get("enabled", False)
    ]


def save_provider_config(
    provider_name: str,
    enabled: bool = True,
    model: str | None = None,
    base_url: str | None = None,
    config_path: Path = CONFIG_PATH,
    use_openrouter: bool | None = None,
    given_name: str | None = None,
    role_attribution: str | None = None,
    voice_name: str | None = None,
    voice_role_override_enabled: bool | None = None,
    voice_role_attribution: str | None = None,
    voice_by_engine: dict[str, str] | None = None,
    voice_pinned_by_engine: dict[str, bool] | None = None,
    avatar_shape: str | None = None,
    avatar_palette: str | None = None,
    conversational_mode: str | None = None,
    icon: str | None = None,
    color: str | None = None,
) -> dict[str, dict[str, Any]]:
    normalized_name = provider_name.strip().lower()
    if not normalized_name:
        raise ValueError("Provider name cannot be empty.")

    data = _read_raw_config(config_path)
    providers = data.setdefault("providers", {})
    entry = dict(providers.get(normalized_name, {}))
    entry["enabled"] = bool(enabled)

    if model is not None:
        if model.strip():
            entry["model"] = model.strip()
        else:
            entry.pop("model", None)

    if base_url is not None:
        if base_url.strip():
            entry["base_url"] = base_url.strip()
        else:
            entry.pop("base_url", None)

    if use_openrouter is not None:
        if use_openrouter:
            entry["use_openrouter"] = True
        else:
            entry.pop("use_openrouter", None)

    if given_name is not None:
        cleaned_gn = clean_given_name(given_name)
        if cleaned_gn:
            entry["given_name"] = cleaned_gn
        else:
            entry.pop("given_name", None)

    if role_attribution is not None:
        raw_ra = str(role_attribution or "").strip()
        default_ra = DEFAULT_PROVIDER_PROFILES.get(normalized_name, "").strip()
        if raw_ra and raw_ra != default_ra:
            entry["role_attribution"] = raw_ra[:1600]
        else:
            entry.pop("role_attribution", None)

    if voice_name is not None:
        v_clean = str(voice_name or "").strip()
        if v_clean:
            entry["voice_name"] = v_clean
        else:
            entry.pop("voice_name", None)

    if voice_role_override_enabled is not None:
        if bool(voice_role_override_enabled):
            entry["voice_role_override_enabled"] = True
        else:
            entry.pop("voice_role_override_enabled", None)

    if voice_role_attribution is not None:
        vra = str(voice_role_attribution or "").strip()
        if vra:
            entry["voice_role_attribution"] = vra[:1600]
        else:
            entry.pop("voice_role_attribution", None)

    if voice_by_engine is not None:
        clean_vbe: dict[str, str] = {}
        if isinstance(voice_by_engine, dict):
            for ek, ev in voice_by_engine.items():
                nk = canonical_voice_engine_key(str(ek or ""))
                nv = str(ev or "").strip()
                if nk and nv:
                    clean_vbe[nk] = nv
        if clean_vbe:
            entry["voice_by_engine"] = clean_vbe
        else:
            entry.pop("voice_by_engine", None)

    if voice_pinned_by_engine is not None:
        clean_vpbe: dict[str, bool] = {}
        if isinstance(voice_pinned_by_engine, dict):
            for ek, ev in voice_pinned_by_engine.items():
                nk = canonical_voice_engine_key(str(ek or ""))
                if nk and bool(ev):
                    clean_vpbe[nk] = True
        if clean_vpbe:
            entry["voice_pinned_by_engine"] = clean_vpbe
        else:
            entry.pop("voice_pinned_by_engine", None)

    if avatar_shape is not None:
        sh_clean = str(avatar_shape or "").strip().lower()
        if sh_clean:
            entry["avatar_shape"] = sh_clean
        else:
            entry.pop("avatar_shape", None)

    if avatar_palette is not None:
        pal_clean = str(avatar_palette or "").strip().lower()
        if pal_clean:
            entry["avatar_palette"] = pal_clean
        else:
            entry.pop("avatar_palette", None)

    if conversational_mode is not None:
        cm_clean = str(conversational_mode or "").strip().lower()
        if cm_clean:
            entry["conversational_mode"] = cm_clean
        else:
            entry.pop("conversational_mode", None)

    if icon is not None:
        ic_clean = str(icon or "").strip()[:8]
        def_ic = str(PROVIDER_CATALOG.get(normalized_name, {}).get("icon") or "").strip()
        if ic_clean and ic_clean != def_ic:
            entry["icon"] = ic_clean
        else:
            entry.pop("icon", None)

    if color is not None:
        col_clean = str(color or "").strip()
        def_col = str(PROVIDER_CATALOG.get(normalized_name, {}).get("color") or "").strip()
        if col_clean and col_clean.lower() != def_col.lower() and re.fullmatch(r"#[0-9a-fA-F]{6}", col_clean):
            entry["color"] = col_clean
        else:
            entry.pop("color", None)

    providers[normalized_name] = entry
    _write_raw_config(data, config_path)
    return load_provider_configs(config_path=config_path)


def save_provider_attribution(
    provider_name: str,
    updates: dict[str, Any],
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    """Update editable identity and attribution fields for one AI provider without altering its enabled flag."""
    normalized_name = (provider_name or "").strip().lower()
    if not normalized_name:
        raise ValueError("Provider name cannot be empty.")
    existing = load_provider_configs(config_path=config_path).get(normalized_name, {})
    en = bool(updates.get("enabled", existing.get("enabled", False)))
    save_provider_config(
        normalized_name,
        enabled=en,
        model=updates.get("model"),
        base_url=updates.get("base_url"),
        use_openrouter=updates.get("use_openrouter"),
        given_name=updates.get("given_name"),
        role_attribution=updates.get("role_attribution"),
        voice_name=updates.get("voice_name"),
        voice_role_override_enabled=updates.get("voice_role_override_enabled"),
        voice_role_attribution=updates.get("voice_role_attribution"),
        voice_by_engine=updates.get("voice_by_engine"),
        voice_pinned_by_engine=updates.get("voice_pinned_by_engine"),
        avatar_shape=updates.get("avatar_shape"),
        avatar_palette=updates.get("avatar_palette"),
        conversational_mode=updates.get("conversational_mode"),
        icon=updates.get("icon"),
        color=updates.get("color"),
        config_path=config_path,
    )
    return get_provider_attribution(normalized_name, config_path=config_path)


OPENROUTER_PRESET_TIERS: dict[str, dict[str, dict[str, str]]] = {
    "free": {
        "claude": {"model": "meta-llama/llama-3.3-70b-instruct:free", "label": "Llama 3.3 70B (Free)"},
        "gemini": {"model": "google/gemini-3.5-flash:free", "label": "Gemini 3.5 Flash (Free)"},
        "openai": {"model": "openai/gpt-oss-120b:free", "label": "GPT-OSS 120B (Free)"},
        "deepseek": {"model": "deepseek/deepseek-chat-v3-0324:free", "label": "DeepSeek Chat (Free)"},
        "qwen": {"model": "qwen/qwen3-32b:free", "label": "Qwen 3 32B (Free)"},
        "mistral": {"model": "mistralai/mistral-small-3.1-24b-instruct:free", "label": "Mistral Small 3.1 24B (Free)"},
    },
    "balanced": {
        "claude": {"model": "anthropic/claude-sonnet-5.5", "label": "Claude Sonnet 5.5 (Warm & High-EQ)"},
        "gemini": {"model": "google/gemini-4-neon", "label": "Gemini 4 Neon"},
        "openai": {"model": "~openai/gpt-sol-latest", "label": "GPT-Sol Latest (~alias)"},
        "deepseek": {"model": "deepseek/deepseek-chat", "label": "DeepSeek Chat V3"},
        "qwen": {"model": "qwen/qwen3-32b", "label": "Qwen 3 32B"},
        "mistral": {"model": "mistralai/mistral-medium-3.1", "label": "Mistral Medium 3.1 (Full Mistral)"},
        "groq": {"model": "openai/gpt-oss-120b:nitro", "label": "GPT-OSS 120B (Nitro Fast)"},
        "cohere": {"model": "cohere/command-a", "label": "Cohere Command A"},
    },
    "flagship": {
        "claude": {"model": "anthropic/claude-sonnet-5.5", "label": "Claude Sonnet 5.5"},
        "gemini": {"model": "google/gemini-4-neon", "label": "Gemini 4 Neon"},
        "openai": {"model": "openai/gpt-6.3-astra", "label": "GPT-6.3 Astra"},
        "deepseek": {"model": "deepseek/deepseek-chat", "label": "DeepSeek Chat V3"},
        "qwen": {"model": "qwen/qwen4-max", "label": "Qwen 4 Max (1M Context + Vision)"},
        "mistral": {"model": "mistralai/mistral-large-2411", "label": "Mistral Large (Full Flagship)"},
        "grok": {"model": "x-ai/grok-4", "label": "Grok 4"},
        "cohere": {"model": "cohere/command-a", "label": "Cohere Command A"},
    },
}

DEFAULT_OPENROUTER_HUB_SETTINGS: dict[str, Any] = {
    "auto_fill_seats": False,
    "tier": "balanced",  # "free" | "balanced" | "flagship"
    "routed_seats": [],
    "enable_image_fallback": True,
    "enable_audio_fallback": True,
    "image_model_draft": "google/gemini-3.1-flash-image",
    "image_model_high": "openai/gpt-5.4-image-2",
    "audio_voice": "coral",
}


def load_openrouter_hub_settings(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    raw = data.get("openrouter_hub", {})
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(DEFAULT_OPENROUTER_HUB_SETTINGS)
    merged["routed_seats"] = []
    if "auto_fill_seats" in raw:
        merged["auto_fill_seats"] = bool(raw["auto_fill_seats"])
    if raw.get("tier") in OPENROUTER_PRESET_TIERS:
        merged["tier"] = str(raw["tier"])
    if isinstance(raw.get("routed_seats"), list):
        merged["routed_seats"] = [
            str(s).strip().lower() for s in raw["routed_seats"] if str(s).strip()
        ]
    if "enable_image_fallback" in raw:
        merged["enable_image_fallback"] = bool(raw["enable_image_fallback"])
    if "enable_audio_fallback" in raw:
        merged["enable_audio_fallback"] = bool(raw["enable_audio_fallback"])
    for key in ("image_model_draft", "image_model_high", "audio_voice"):
        if isinstance(raw.get(key), str) and raw[key].strip():
            merged[key] = raw[key].strip()
    return merged


def save_openrouter_hub_settings(
    settings: dict[str, Any],
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    current = load_openrouter_hub_settings(config_path)
    current.update(settings or {})
    current["auto_fill_seats"] = bool(current.get("auto_fill_seats", False))
    if current.get("tier") not in OPENROUTER_PRESET_TIERS:
        current["tier"] = "balanced"
    seats = current.get("routed_seats") if isinstance(current.get("routed_seats"), list) else []
    current["routed_seats"] = list(dict.fromkeys(str(s).strip().lower() for s in seats if str(s).strip()))
    current["enable_image_fallback"] = bool(current.get("enable_image_fallback", True))
    current["enable_audio_fallback"] = bool(current.get("enable_audio_fallback", True))
    for key in ("image_model_draft", "image_model_high", "audio_voice"):
        current[key] = str(current.get(key) or DEFAULT_OPENROUTER_HUB_SETTINGS[key]).strip()
    data["openrouter_hub"] = current
    _write_raw_config(data, config_path)
    return load_openrouter_hub_settings(config_path)


def set_provider_enabled(
    provider_name: str,
    enabled: bool,
    config_path: Path = CONFIG_PATH
) -> dict[str, dict[str, Any]]:
    return save_provider_config(
        provider_name=provider_name,
        enabled=enabled,
        config_path=config_path
    )


def is_local_or_lan_endpoint(provider_name: str = "", base_url: str = "") -> bool:
    """Return True if the provider or base_url targets a keyless local or private LAN AI server (Ollama, LM Studio, etc.)."""
    clean = (provider_name or "").strip().lower()
    if clean == "ollama":
        return True
    raw = (base_url or "").strip()
    if not raw:
        return False
    import ipaddress
    import urllib.parse

    try:
        parsed = urllib.parse.urlparse(raw if "://" in raw else f"http://{raw}")
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower()
    port = parsed.port
    if port in {11434, 1234}:
        return True
    if host in {"127.0.0.1", "localhost", "::1", "0.0.0.0", "host.docker.internal"} or host.endswith(".local"):
        return True
    if host:
        try:
            ip_obj = ipaddress.ip_address(host)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
                return True
        except ValueError:
            pass
    return False


def fetch_live_provider_models(
    provider_name: str,
    api_key: str,
    base_url: str = "",
) -> list[str]:
    """Query the provider's live /models endpoint so users never have to wait for code updates when models change."""
    clean = (provider_name or "").strip().lower()
    cat = PROVIDER_CATALOG.get(clean, {})
    fallback = list(cat.get("suggested_models", []))
    key = (api_key or "").strip()
    import urllib.parse
    eff_url = (base_url or str(cat.get("default_base_url") or "")).strip().rstrip("/")
    if not eff_url and clean == "openai":
        eff_url = "https://api.openai.com/v1"
    elif not eff_url and clean == "mistral":
        eff_url = "https://api.mistral.ai/v1"

    is_local_lan = is_local_or_lan_endpoint(clean, eff_url)
    if not key and not is_local_lan:
        return fallback

    discovered: list[str] = []
    try:
        if clean == "cerebras":
            from cerebras.cloud.sdk import Cerebras
            c = Cerebras(api_key=key, timeout=6.0, max_retries=0)
            discovered = [str(m.id) for m in c.models.list().data if getattr(m, "id", None)]
        elif clean == "gemini":
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=6000))
            for m in client.models.list():
                mname = str(getattr(m, "name", "") or "").replace("models/", "")
                if mname and ("gemini" in mname or "imagen" in mname):
                    discovered.append(mname)
        elif clean == "cohere":
            import cohere
            client = cohere.ClientV2(api_key=key, timeout=6.0, max_retries=0)
            resp = client.models.list()
            for m in getattr(resp, "models", []) or []:
                mname = str(getattr(m, "name", "") or "")
                if mname:
                    discovered.append(mname)
        else:
            import urllib.request
            if eff_url:
                if "://" not in eff_url:
                    eff_url = f"http://{eff_url}"
                url_parts = urllib.parse.urlparse(eff_url)
                path = url_parts.path.rstrip("/")
                lowered = path.lower()
                for suffix in ("/chat/completions", "/completions", "/responses", "/models"):
                    if lowered.endswith(suffix):
                        path = path[: -len(suffix)].rstrip("/")
                        break
                if (clean == "ollama" or ":11434" in eff_url) and not path.lower().endswith("/v1"):
                    path = f"{path}/v1" if path else "/v1"
                eff_url = f"{url_parts.scheme}://{url_parts.netloc}{path}".rstrip("/")
                req_headers = {"Accept": "application/json"}
                if key:
                    if clean == "anthropic" or "api.anthropic.com" in eff_url.lower():
                        req_headers["x-api-key"] = key
                        req_headers["anthropic-version"] = "2023-06-01"
                    else:
                        req_headers["Authorization"] = f"Bearer {key}"
                req = urllib.request.Request(
                    f"{eff_url}/models",
                    headers=req_headers,
                )
                with urllib.request.urlopen(req, timeout=6.0) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                    data_list = payload.get("data", []) if isinstance(payload, dict) else []
                    for item in data_list:
                        if isinstance(item, dict) and item.get("id"):
                            discovered.append(str(item["id"]))
    except Exception:
        pass

    # For local / LAN servers (Ollama, LM Studio, custom LAN endpoints), return ONLY actually
    # installed models when live discovery succeeds so uninstalled hardcoded names never pollute
    # the dropdown or mask a real installed model like 'llama3.2:3b'.
    if is_local_lan and discovered:
        return list(dict.fromkeys(discovered))[:60]

    # OpenRouter hosts 300+ models; pin curated/newest picks first and return the full live catalog without chopping at 60.
    if clean == "openrouter":
        return list(dict.fromkeys([*fallback, *discovered]))

    merged = list(dict.fromkeys([*discovered, *fallback]))
    return merged[:60]


def load_project_invariants(invariants_path: Path | None = None) -> list[dict[str, Any]]:
    """Load Fairybread's authoritative design invariants so code-audit AIs never flag intentional rules as bugs."""
    candidates: list[Path] = []
    if invariants_path is not None:
        candidates.append(Path(invariants_path))
    else:
        candidates.append(Path(__file__).with_name("FAIRYBREAD_INVARIANTS.json"))
        candidates.append(get_app_install_dir() / "FAIRYBREAD_INVARIANTS.json")
    for fp in candidates:
        try:
            if fp.is_file():
                raw = json.loads(fp.read_text(encoding="utf-8-sig"))
                items = raw.get("invariants", []) if isinstance(raw, dict) else []
                if isinstance(items, list):
                    return [x for x in items if isinstance(x, dict) and x.get("id") and x.get("rule")]
        except Exception:
            continue
    return []


def format_invariants_prompt_block(invariants_path: Path | None = None) -> str:
    """Format Fairybread's design invariants as a compact authoritative prompt block for code audits."""
    items = load_project_invariants(invariants_path=invariants_path)
    if not items:
        return ""
    lines = [
        "[AUTHORITATIVE FAIRYBREAD DESIGN INVARIANTS — DO NOT REPORT THESE AS BUGS]:"
    ]
    for item in items:
        inv_id = str(item.get("id") or "").strip()
        inv_file = str(item.get("file") or "").strip()
        inv_rule = str(item.get("rule") or "").strip()
        tag = f"{inv_id} ({inv_file})" if inv_file else inv_id
        lines.append(f"- {tag}: {inv_rule}")
    return "\n".join(lines)


def load_idle_settings(
    config_path: Path = CONFIG_PATH
) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    raw_idle = data.get("idle_settings", {})
    if not isinstance(raw_idle, dict):
        raw_idle = {}
    merged = dict(DEFAULT_IDLE_SETTINGS)
    if "duration_minutes" in raw_idle:
        try:
            val = int(raw_idle["duration_minutes"])
            merged["duration_minutes"] = 0 if val == 0 else max(1, min(240, val))
        except (TypeError, ValueError):
            pass
    if "max_tokens_limit" in raw_idle:
        try:
            tok_val = int(raw_idle["max_tokens_limit"])
            merged["max_tokens_limit"] = 0 if tok_val <= 0 else max(1000, min(5_000_000, tok_val))
        except (TypeError, ValueError):
            pass
    if "max_credit_usd" in raw_idle:
        try:
            usd_val = float(raw_idle["max_credit_usd"])
            merged["max_credit_usd"] = 0.0 if usd_val <= 0.0 else max(0.01, min(100.0, usd_val))
        except (TypeError, ValueError):
            pass
    if "max_storage_mb" in raw_idle:
        try:
            st_val = int(raw_idle["max_storage_mb"])
            merged["max_storage_mb"] = 0 if st_val <= 0 else max(100, min(1_048_576, st_val))
        except (TypeError, ValueError):
            pass
    if raw_idle.get("idle_submode") in {"free_talk", "self_improve"}:
        merged["idle_submode"] = raw_idle["idle_submode"]
    if "share_source_code" in raw_idle:
        merged["share_source_code"] = bool(raw_idle["share_source_code"])
    if "allow_live_self_modify" in raw_idle:
        merged["allow_live_self_modify"] = bool(raw_idle["allow_live_self_modify"])
    if "pause_when_joined" in raw_idle:
        merged["pause_when_joined"] = bool(raw_idle["pause_when_joined"])
    if raw_idle.get("memory_access_mode") in {"isolated", "non_project", "full"}:
        merged["memory_access_mode"] = raw_idle["memory_access_mode"]
    if isinstance(raw_idle.get("standing_instruction"), str) and raw_idle["standing_instruction"].strip():
        merged["standing_instruction"] = raw_idle["standing_instruction"]
    if not IS_DEVELOPER_EDITION:
        merged["allow_live_self_modify"] = False
        merged["share_source_code"] = False
        merged["idle_submode"] = "free_talk"
    return merged


def save_idle_settings(
    idle_settings: dict[str, Any],
    config_path: Path = CONFIG_PATH
) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    current = load_idle_settings(config_path)
    current.update(idle_settings)
    dur_val = int(current.get("duration_minutes", 30))
    current["duration_minutes"] = 0 if dur_val == 0 else max(1, min(240, dur_val))
    tok_val = int(current.get("max_tokens_limit", 0))
    current["max_tokens_limit"] = 0 if tok_val <= 0 else max(1000, min(5_000_000, tok_val))
    usd_val = float(current.get("max_credit_usd", 0.0))
    current["max_credit_usd"] = 0.0 if usd_val <= 0.0 else max(0.01, min(100.0, usd_val))
    st_val = int(current.get("max_storage_mb", 0))
    current["max_storage_mb"] = 0 if st_val <= 0 else max(100, min(1_048_576, st_val))
    if current.get("idle_submode") not in {"free_talk", "self_improve"}:
        current["idle_submode"] = "free_talk"
    current["share_source_code"] = bool(current.get("share_source_code", False))
    current["allow_live_self_modify"] = bool(current.get("allow_live_self_modify", False))
    current["pause_when_joined"] = bool(current.get("pause_when_joined", True))
    if current.get("memory_access_mode") not in {"isolated", "non_project", "full"}:
        current["memory_access_mode"] = "isolated"
    if not IS_DEVELOPER_EDITION:
        current["allow_live_self_modify"] = False
        current["share_source_code"] = False
        current["idle_submode"] = "free_talk"
    data["idle_settings"] = current
    _write_raw_config(data, config_path)
    return load_idle_settings(config_path)


def load_mission_ethics(config_path: Path = CONFIG_PATH) -> str:
    data = _read_raw_config(config_path)
    text = data.get("mission_ethics")
    if isinstance(text, str) and text.strip():
        return text
    return DEFAULT_MISSION_ETHICS


def save_mission_ethics(text: str, config_path: Path = CONFIG_PATH) -> str:
    data = _read_raw_config(config_path)
    data["mission_ethics"] = text.strip() or DEFAULT_MISSION_ETHICS
    _write_raw_config(data, config_path)
    return load_mission_ethics(config_path)


CONTEXT_DEPTH_CHOICES: list[tuple[str, str]] = [
    ("standard", "Short Chat (~15–20 mins · Last 15 turns / 24K chars)"),
    ("extended", "Moderate Discussion (~30–45 mins · Last 35 turns / 64K chars)"),
    ("deep", "Deep Session (1–2 Hours · Last 80 turns / 140K chars)"),
    ("unlimited", "∞ Unlimited Context (ChatGPT / Antigravity Style — Zero Amnesia · 256K+ chars)"),
]

CONTEXT_DEPTH_LIMITS: dict[str, tuple[int, int]] = {
    "short": (24000, 15),
    "standard": (48000, 24),
    "moderate": (96000, 48),
    "extended": (96000, 48),
    "deep": (160000, 90),
    "unlimited": (256000, 200),
}

# 4 Practical Conversation Memory Depth Slider Stops (Level 2 through Level 5; Level 1 tiny amnesia excluded by design)
VOICE_MEMORY_DEPTH_STOPS: list[dict[str, Any]] = [
    {
        "slider_pos": 0,
        "level_num": 2,
        "slug": "short",
        "short_label": "15–20m Short",
        "title": "Level 2 — Short Chat (~15–20 mins · Last 15 turns)",
        "fine_print": (
            "Keeps roughly 15–20 minutes of conversation history (~24K chars / 15 turns) for fast, low-cost turns. "
            "Still has full access to your Memory Palace & Personal User Profile unless manually unticked."
        ),
        "max_chars": 24000,
        "max_turns": 15,
    },
    {
        "slider_pos": 1,
        "level_num": 3,
        "slug": "moderate",
        "short_label": "30–45m Moderate",
        "title": "Level 3 — Moderate Discussion (~30–45 mins · Last 35 turns)",
        "fine_print": (
            "Holds a full 30 to 45 minute conversation (~64K chars / 35 turns) with zero amnesia unless your discussion runs past 30–45 minutes. "
            "Includes active Memory Palace & Personal User Profile read/write."
        ),
        "max_chars": 64000,
        "max_turns": 35,
    },
    {
        "slider_pos": 2,
        "level_num": 4,
        "slug": "deep",
        "short_label": "1–2h Deep",
        "title": "Level 4 — Deep Session (1–2 Hours · Last 80 turns)",
        "fine_print": (
            "Large active conversation window (~140K chars / 80 turns) suitable for in-depth 1–2 hour discussions, "
            "plus full Memory Palace & Personal User Profile continuity."
        ),
        "max_chars": 140000,
        "max_turns": 80,
    },
    {
        "slider_pos": 3,
        "level_num": 5,
        "slug": "unlimited",
        "short_label": "∞ Unlimited (Zero Amnesia)",
        "title": "Level 5 — ∞ Unlimited Context (ChatGPT / Antigravity Style — Zero Amnesia)",
        "fine_print": (
            "Mirrors ChatGPT & Antigravity: keeps a massive active context window (256,000+ chars / 200 turns) and automatically "
            "summarizes older exchanges in the background if you talk for hours, with full Memory Palace & User Profile read/write."
        ),
        "max_chars": 256000,
        "max_turns": 200,
    },
]


def memory_depth_slug_to_slider_pos(slug: str) -> int:
    clean = (slug or "moderate").strip().lower()
    mapping = {
        "short": 0,
        "standard": 0,
        "moderate": 1,
        "extended": 1,
        "deep": 2,
        "unlimited": 3,
    }
    return mapping.get(clean, 1)


def slider_pos_to_memory_depth_stop(pos: int) -> dict[str, Any]:
    idx = max(0, min(len(VOICE_MEMORY_DEPTH_STOPS) - 1, int(pos)))
    return dict(VOICE_MEMORY_DEPTH_STOPS[idx])

OPENROUTER_MODEL_OVERRIDE_MAP: dict[str, str] = {
    "gpt-6.3-astra": "openai/gpt-6.3-astra",
    "gpt-6.2-astra-pro": "openai/gpt-6.2-astra-pro",
    "gpt-6.2-astra": "openai/gpt-6.2-astra",
    "gpt-6.2-sol-pro": "openai/gpt-6.2-sol-pro",
    "gpt-6.2-sol": "openai/gpt-6.2-sol",
    "gpt-6.1-terra": "openai/gpt-6.1-terra",
    "gpt-6-luna": "openai/gpt-6-luna",
    "gpt-sol-latest": "~openai/gpt-sol-latest",
    "mistral-large-latest": "mistralai/mistral-large-2411",
    "mistral-large": "mistralai/mistral-large-2411",
    "mistral-medium-latest": "mistralai/mistral-medium-3.1",
    "mistral-medium-3": "mistralai/mistral-medium-3.1",
    "mistral-medium-3.5": "mistralai/mistral-medium-3.1",
    "mistral-medium-2604": "mistralai/mistral-medium-3.1",
    "mistral-small-latest": "mistralai/mistral-small-3.1-24b-instruct",
    "mistral-small-2603": "mistralai/mistral-small-3.1-24b-instruct",
    "ministral-14b-latest": "mistralai/mistral-small-3.1-24b-instruct",
    "magistral-medium-latest": "mistralai/magistral-medium-2506",
    "magistral-small-latest": "mistralai/magistral-small-2506",
    "codestral-latest": "mistralai/codestral-2508",
    "pixtral-large-2502": "mistralai/pixtral-large-2502",
    "daisyrose-27b": "radixark/daisyrose-27b",
    "inkling-2-mini": "thinkingmachines/inkling-2-mini",
    "gpt-5.6-sol": "openai/gpt-5.6-sol",
    "gpt-5.6-luna": "openai/gpt-5.6-luna",
    "gpt-5.5": "openai/gpt-5.5",
    "gpt-5.4": "openai/gpt-5.4",
    "gpt-5.4-mini": "openai/gpt-5.4-mini",
    "gpt-5-mini": "openai/gpt-5-mini",
    "gemini-4-carbon": "google/gemini-4-carbon",
    "gemini-4-neon": "google/gemini-4-neon",
    "gemini-helium": "google/gemini-helium",
    "deepseek-v4-pro": "deepseek/deepseek-r1-0528",
    "deepseek-flash": "deepseek/deepseek-chat",
    "deepseek-reasoner": "deepseek/deepseek-r1-0528",
    "deepseek-chat": "deepseek/deepseek-chat",
    "claude-3-7-sonnet-latest": "anthropic/claude-sonnet-5.5",
    "claude-sonnet-5.5": "anthropic/claude-sonnet-5.5",
    "qwen4-max": "qwen/qwen4-max",
    "qwen/qwen4-max": "qwen/qwen4-max",
}


def resolve_profile_model_override(
    provider_name: str,
    model_override: str,
    *,
    is_openrouter: bool = False,
) -> str:
    """Translate a profile model override between direct API IDs and OpenRouter vendor-prefixed slugs."""
    clean = str(model_override or "").strip()
    if not clean:
        return ""
    p_low = str(provider_name or "").strip().lower()
    prefix_map = {
        "openai": "openai",
        "gemini": "google",
        "deepseek": "deepseek",
        "qwen": "qwen",
        "anthropic": "anthropic",
        "claude": "anthropic",
        "mistral": "mistralai",
        "cohere": "cohere",
        "xai": "x-ai",
        "grok": "x-ai",
    }
    if is_openrouter:
        if clean.startswith("~"):
            if "/" in clean:
                return clean
            vendor = prefix_map.get(p_low)
            return f"~{vendor}/{clean[1:]}" if vendor else clean
        if "/" in clean:
            return clean
        mapped = OPENROUTER_MODEL_OVERRIDE_MAP.get(clean.lower())
        if mapped:
            return mapped
        vendor = prefix_map.get(p_low)
        return f"{vendor}/{clean}" if vendor else clean
    bare = clean[1:] if clean.startswith("~") else clean
    if "/" in bare and p_low in {"openai", "gemini", "deepseek", "anthropic", "claude", "mistral"}:
        tail = bare.split("/", 1)[1]
        if tail == "deepseek-r1-0528" and p_low == "deepseek":
            return "deepseek-reasoner"
        if tail == "gpt-sol-latest" and p_low == "openai":
            return "gpt-6.2-sol"
        if p_low == "mistral":
            tail_clean = tail.split(":", 1)[0]
            if tail_clean.startswith("mistral-large"):
                return "mistral-large-latest"
            if tail_clean.startswith("mistral-medium"):
                return "mistral-medium-latest"
            if tail_clean.startswith("mistral-small"):
                return "mistral-small-latest"
            if tail_clean.startswith("magistral-medium"):
                return "magistral-medium-latest"
            if tail_clean.startswith("magistral-small"):
                return "magistral-small-latest"
            if tail_clean.startswith("ministral-14b"):
                return "ministral-14b-latest"
            if tail_clean.startswith("codestral"):
                return "codestral-latest"
        return tail
    return bare


SQUAD_ICON_CHOICES: list[tuple[str, str]] = [
    ("💬", "Chat & Conversation"),
    ("🧠", "Deep Thinking & Reasoning"),
    ("💻", "Coding & Development"),
    ("🛠️", "Tools & Work"),
    ("🎨", "Images & Graphics"),
    ("🎬", "Video & Movie Maker"),
    ("⚖️", "Balanced, Debate & Legal"),
    ("⚡", "Fast & Lightweight"),
    ("🔍", "Search & Research"),
    ("📚", "Docs, Study & Knowledge"),
    ("🐛", "Debug & QA"),
    ("🧪", "Lab & Experiments"),
    ("🚀", "Launch & Production"),
    ("✍️", "Writing & Editing"),
    ("🎵", "Audio & Music"),
    ("💼", "Business & Office"),
    ("📊", "Data & Analytics"),
    ("🛡️", "Security & Audit"),
    ("🏠", "Local AI & Ollama"),
    ("🤖", "Agents & Automation"),
    ("🎯", "Focus & Precision"),
    ("🔥", "Turbo & High Priority"),
    ("🌐", "Multi-AI & Web"),
    ("✨", "Custom / General"),
    ("", "No Icon"),
]

_KNOWN_SQUAD_ICONS = tuple(
    sorted(
        {
            ic
            for ic, _ in SQUAD_ICON_CHOICES
            if ic
        }
        | {ic.rstrip("\ufe0f") for ic, _ in SQUAD_ICON_CHOICES if ic}
        | {"🎙️", "🎙", "🛠", "🪶", "📷", "📸", "🎥"},
        key=len,
        reverse=True,
    )
)


def split_squad_icon_and_name(raw_label: str, explicit_icon: str = "") -> tuple[str, str]:
    """Separate a leading icon/emoji from a squad display label without wiping the name."""
    txt = str(raw_label or "").strip()
    exp = str(explicit_icon or "").strip()

    # Prefer stripping any recognized leading icon token from label
    for cand in _KNOWN_SQUAD_ICONS:
        if txt == cand:
            return exp or cand, ""
        if txt.startswith(cand + " "):
            rest = txt[len(cand):].strip()
            canonical = next((ic for ic, _ in SQUAD_ICON_CHOICES if ic and ic.rstrip("\ufe0f") == cand.rstrip("\ufe0f")), cand)
            return exp or canonical, rest

    # Fallback: if label starts with a short non-ASCII symbol token followed by space, extract it
    if txt:
        parts = txt.split(None, 1)
        first = parts[0]
        if len(parts) == 2 and len(first) <= 4 and not any(ch.isalnum() for ch in first):
            canonical = next((ic for ic, _ in SQUAD_ICON_CHOICES if ic and ic.rstrip("\ufe0f") == first.rstrip("\ufe0f")), first)
            return exp or canonical, parts[1].strip()

    if exp:
        canon_exp = next((ic for ic, _ in SQUAD_ICON_CHOICES if ic and ic.rstrip("\ufe0f") == exp.rstrip("\ufe0f")), exp)
        return canon_exp, txt
    return "", txt


def combine_squad_icon_and_name(icon: str, name: str) -> str:
    """Combine a selected icon and clean name without duplicating leading icons."""
    clean_icon = str(icon or "").strip()
    _existing_ic, clean_name = split_squad_icon_and_name(name)
    if not clean_name:
        clean_name = str(name or "").strip()
    if clean_icon and clean_name:
        return f"{clean_icon} {clean_name}"
    return clean_name or clean_icon


def suggest_squad_icon_for_name(name: str) -> str:
    """Suggest a matching icon from keywords in a profile/squad name."""
    low = str(name or "").strip().lower()
    if not low:
        return ""
    rules = (
        (("video", "movie", "film", "cinema", "edit", "reel"), "🎬"),
        (("graphic", "image", "picture", "photo", "art", "vision", "draw", "paint"), "🎨"),
        (("debug", "bug", "fix", "qa", "test"), "🐛"),
        (("code", "coding", "dev", "python", "script", "program", "hack", "repo", "engineer"), "💻"),
        (("research", "search", "investigat", "forensic", "audit"), "🔍"),
        (("evidence", "legal", "court", "law", "debate", "critic", "balanc"), "⚖️"),
        (("doc", "book", "study", "learn", "read", "wiki", "manual"), "📚"),
        (("write", "story", "blog", "draft", "novel", "copy", "essay"), "✍️"),
        (("music", "audio", "sound", "song", "podcast"), "🎵"),
        (("local", "ollama", "offline", "private", "home"), "🏠"),
        (("work", "office", "business", "project", "admin"), "💼"),
        (("tool", "workshop", "build", "bench"), "🛠️"),
        (("data", "chart", "finance", "math", "metric", "stat"), "📊"),
        (("secur", "guard", "shield", "safe"), "🛡️"),
        (("fast", "quick", "light", "speed", "flash", "instant"), "⚡"),
        (("deep", "reason", "think", "brain", "smart", "genius", "complex"), "🧠"),
        (("lab", "experiment", "sandbox"), "🧪"),
        (("launch", "ship", "deploy", "rocket", "release"), "🚀"),
        (("agent", "bot", "auto", "swarm"), "🤖"),
        (("chat", "talk", "converse", "casual"), "💬"),
    )
    for keywords, icon in rules:
        if any(kw in low for kw in keywords):
            return icon
    return ""


_OPENROUTER_ROUTABLE_SEATS = {
    "openai", "gemini", "anthropic", "claude", "deepseek", "mistral", "qwen", "groq", "cohere",
}


def assess_squad_readiness(
    squad_entry: dict[str, Any],
    configured_providers: set[str],
    *,
    openrouter_enabled: bool = False,
    local_comfyui_configured: bool = False,
    slug: str = "",
) -> dict[str, Any]:
    """Compute which expected providers for a profile/squad are ready vs missing (zero network calls)."""
    expected = [
        str(p).strip().lower()
        for p in (squad_entry.get("providers") or [])
        if str(p).strip()
    ]
    conf = {str(p).strip().lower() for p in (configured_providers or set()) if str(p).strip()}
    ready: list[str] = []
    missing: list[str] = []
    for p in expected:
        if p in conf or (openrouter_enabled and p in _OPENROUTER_ROUTABLE_SEATS):
            ready.append(p)
        else:
            missing.append(p)

    slug_low = str(slug or "").strip().lower()
    lbl_low = str(squad_entry.get("label") or "").strip().lower()
    supports_local_comfy = slug_low in {"graphics", "video_studio"} or any(
        w in lbl_low for w in ("graphic", "image", "picture", "video", "movie", "film")
    )
    local_comfyui_ready = bool(local_comfyui_configured and supports_local_comfy)
    is_missing_required = bool(expected) and (len(ready) == 0) and (not local_comfyui_ready)

    def _pretty(p: str) -> str:
        cat = PROVIDER_CATALOG.get(p)
        if isinstance(cat, dict) and cat.get("display_name"):
            return str(cat["display_name"]).split("(")[0].strip()
        return p.title()

    expected_names = [_pretty(p) for p in expected[:4]]
    hint_base = ", ".join(expected_names) + ("…" if len(expected) > 4 else "")
    if supports_local_comfy and hint_base:
        hint = f"Configure at least one of: {hint_base}, or local ComfyUI"
    elif hint_base:
        hint = f"Configure at least one of: {hint_base}"
    else:
        hint = "No AI providers assigned to this profile"
    return {
        "expected": expected,
        "ready": ready,
        "missing": missing,
        "local_comfyui_ready": local_comfyui_ready,
        "is_missing_required": is_missing_required,
        "hint": hint,
    }


DEFAULT_AI_SQUADS: dict[str, dict[str, Any]] = {
    "single_budget_gpt55": {
        "label": "⚡ Budget Demo — OpenAI GPT-5.5 (Fast · Standard Memory)",
        "icon": "⚡",
        "providers": ["openai"],
        "profile_kind": "single",
        "deliberate": False,
        "deliberation_rounds": 1,
        "code_access": False,
        "max_ais": 1,
        "context_depth": "standard",
        "timing_profile": "quick",
        "thinking_min_tick": 3,
        "thinking_max_tick": 3,
        "thinking_locked": True,
        "voice_mode": "full_conversation",
        "auto_start_voice": False,
        "show_in_quick_list": True,
        "category": "chat",
        "persona_id": "default",
        "voice_custom_enabled": False,
        "model_overrides": {
            "openai": "gpt-5.5",
        },
    },
    "single_standard_gpt": {
        "label": "💬 Standard — OpenAI GPT-6.0–6.3 (Unlimited Memory)",
        "icon": "💬",
        "providers": ["openai"],
        "profile_kind": "single",
        "deliberate": False,
        "deliberation_rounds": 1,
        "code_access": False,
        "max_ais": 1,
        "context_depth": "unlimited",
        "timing_profile": "unlimited",
        "thinking_min_tick": 4,
        "thinking_max_tick": 6,
        "thinking_locked": False,
        "voice_mode": "full_conversation",
        "auto_start_voice": False,
        "show_in_quick_list": True,
        "category": "chat",
        "persona_id": "default",
        "voice_custom_enabled": False,
        "model_overrides": {},
    },
    "single_standard_gemini": {
        "label": "💬 Standard — Google Gemini 4 (Unlimited Memory)",
        "icon": "💬",
        "providers": ["gemini"],
        "profile_kind": "single",
        "deliberate": False,
        "deliberation_rounds": 1,
        "code_access": False,
        "max_ais": 1,
        "context_depth": "unlimited",
        "timing_profile": "unlimited",
        "thinking_min_tick": 4,
        "thinking_max_tick": 5,
        "thinking_locked": False,
        "voice_mode": "full_conversation",
        "auto_start_voice": False,
        "show_in_quick_list": True,
        "category": "chat",
        "persona_id": "default",
        "voice_custom_enabled": False,
        "model_overrides": {},
    },
    "squad_two_ai": {
        "label": "🤝 2-AI Squad — GPT-6.2/6.3 + Gemini 4",
        "icon": "🤝",
        "providers": ["openai", "gemini"],
        "profile_kind": "squad",
        "deliberate": True,
        "deliberation_rounds": 2,
        "code_access": False,
        "max_ais": 2,
        "context_depth": "unlimited",
        "timing_profile": "unlimited",
        "thinking_min_tick": 5,
        "thinking_max_tick": 5,
        "thinking_locked": False,
        "voice_mode": "input_only",
        "auto_start_voice": False,
        "show_in_quick_list": True,
        "category": "chat",
        "model_overrides": {
            "openai": "gpt-6.2-sol",
            "gemini": "gemini-4-neon",
        },
    },
    "squad_three_ai": {
        "label": "🧠 3-AI Squad — GPT-6.2/6.3 + Gemini 4 + DeepSeek V4 Pro",
        "icon": "🧠",
        "providers": ["openai", "gemini", "deepseek"],
        "profile_kind": "squad",
        "deliberate": True,
        "deliberation_rounds": 2,
        "code_access": False,
        "max_ais": 3,
        "context_depth": "unlimited",
        "timing_profile": "unlimited",
        "thinking_min_tick": 5,
        "thinking_max_tick": 6,
        "thinking_locked": False,
        "voice_mode": "input_only",
        "auto_start_voice": False,
        "show_in_quick_list": True,
        "category": "chat",
        "model_overrides": {
            "openai": "gpt-6.2-sol",
            "gemini": "gemini-4-neon",
            "deepseek": "deepseek-v4-pro",
        },
    },
    "squad_all_configured": {
        "label": "🌐 All Configured AIs",
        "icon": "🌐",
        "providers": [],
        "use_all_configured": True,
        "profile_kind": "squad",
        "deliberate": True,
        "deliberation_rounds": 2,
        "code_access": False,
        "max_ais": 0,
        "context_depth": "unlimited",
        "timing_profile": "unlimited",
        "thinking_min_tick": 4,
        "thinking_max_tick": 5,
        "thinking_locked": False,
        "voice_mode": "input_only",
        "auto_start_voice": False,
        "show_in_quick_list": True,
        "category": "chat",
        "model_overrides": {},
    },
}

LEGACY_RETIRED_BUILTIN_SQUAD_SLUGS: frozenset[str] = frozenset({
    "voice_1",
    "voice_2",
    "voice_intermediate",
    "chat_reasoning",
    "coding_work",
    "graphics",
    "video_studio",
    "single_fast",
    "single_balanced",
    "single_deep",
    "single_coding",
    "code",
    "light_chat",
    "intermediate_chat",
    "deep_chat",
    "generalist",
    "work_mode",
})

LEGACY_RETIRED_VOICE_PROFILE_SLUGS: frozenset[str] = frozenset({
    "light_fast",
    "moderate_chat",
    "rocket_scientist",
    "moderate_unlimited",
})

PROFILES_SCHEMA_VERSION = 2

PROVIDER_MODEL_TIERS: dict[str, dict[str, dict[str, str]]] = {
    "gemini": {
        "light": {"model": "gemini-3.8-flash", "short": "3.8 Flash", "desc": "Light & Fast (Low cost, instant voice/chat)"},
        "intermediate": {"model": "gemini-4-hydrogen", "short": "4 Hydrogen", "desc": "Everyday Smart (Natural, fast, relatable)"},
        "heavy": {"model": "gemini-4-neon", "short": "4 Neon", "desc": "Heavy / Deep Pro (Frontier reasoning)"},
    },
    "openai": {
        "light": {"model": "gpt-5-mini", "short": "GPT-5 Mini", "desc": "Light & Fast (Low cost, quick turns)"},
        "intermediate": {"model": "gpt-6.2-sol", "short": "GPT-6.2 Sol", "desc": "Intermediate (Balanced flagship speed & IQ)"},
        "heavy": {"model": "gpt-6.3-astra", "short": "GPT-6.3 Astra", "desc": "Heavy / Deep Pro (Top OpenAI flagship)"},
    },
    "deepseek": {
        "light": {"model": "deepseek-flash", "short": "V4 Flash", "desc": "Light & Fast (1M context fast)"},
        "intermediate": {"model": "deepseek-chat", "short": "V3 Chat", "desc": "Intermediate (Balanced reasoning)"},
        "heavy": {"model": "deepseek-v4-pro", "short": "V4 Pro", "desc": "Heavy / Deep Pro (Deep coder & logic)"},
    },
    "mistral": {
        "light": {"model": "mistral-medium-3.5", "short": "Medium 3.5", "desc": "Light & Fast"},
        "intermediate": {"model": "magistral-medium-latest", "short": "Magistral Med", "desc": "Intermediate (Balanced)"},
        "heavy": {"model": "mistral-large-4", "short": "Large 4", "desc": "Heavy / Deep Pro (Flagship)"},
    },
    "groq": {
        "light": {"model": "openai/gpt-oss-20b", "short": "GPT-OSS 20B", "desc": "Light & Fast LPU"},
        "intermediate": {"model": "openai/gpt-oss-120b", "short": "GPT-OSS 120B", "desc": "Intermediate LPU"},
        "heavy": {"model": "openai/gpt-oss-120b", "short": "GPT-OSS 120B", "desc": "Heavy LPU"},
    },
    "qwen": {
        "light": {"model": "Qwen/Qwen3.8-Flash", "short": "Qwen 3.8 Flash", "desc": "Light & Fast"},
        "intermediate": {"model": "Qwen/Qwen3.8-27B", "short": "Qwen 3.8 27B", "desc": "Intermediate"},
        "heavy": {"model": "Qwen/Qwen4-Max", "short": "Qwen 4 Max", "desc": "Heavy / Deep Pro (1M context + native vision)"},
    },
    "cohere": {
        "light": {"model": "command-r-08-2024", "short": "Command R", "desc": "Light & Fast"},
        "intermediate": {"model": "command-r-plus-08-2024", "short": "Command R+", "desc": "Intermediate"},
        "heavy": {"model": "command-a-03-2025", "short": "Command A", "desc": "Heavy / Deep Pro"},
    },
    "cerebras": {
        "light": {"model": "llama3.1-8b", "short": "Llama 3.1 8B", "desc": "Light & Fast Wafer"},
        "intermediate": {"model": "gpt-oss-120b", "short": "GPT-OSS 120B", "desc": "Intermediate Wafer"},
        "heavy": {"model": "gpt-oss-120b", "short": "GPT-OSS 120B", "desc": "Heavy Wafer"},
    },
    "xai": {
        # [ISOLATED_LEGACY_XAI_2026_12]
        # "light": {"model": "grok-3-mini", "short": "Grok 3 Mini", "desc": "Light & Fast"},
        # "intermediate": {"model": "grok-3", "short": "Grok 3", "desc": "Intermediate"},
        # "heavy": {"model": "grok-4", "short": "Grok 4", "desc": "Heavy / Deep Pro"},
        "light": {"model": "grok-4.3", "short": "Grok 4.3", "desc": "Light & Fast"},
        "intermediate": {"model": "grok-4.6", "short": "Grok 4.6", "desc": "Intermediate"},
        "heavy": {"model": "grok-4.7", "short": "Grok 4.7", "desc": "Heavy / Deep Pro"},
    },
    "anthropic": {
        "light": {"model": "claude-haiku-5-5", "short": "Claude 5.5 Haiku", "desc": "Light & Fast"},
        "intermediate": {"model": "claude-sonnet-5-6", "short": "Claude 5.6 Sonnet", "desc": "Intermediate"},
        "heavy": {"model": "claude-opus-5-6", "short": "Claude 5.6 Opus", "desc": "Heavy / Deep Pro (Top Claude flagship)"},
    },
}

# Full 6-Tick Ordered Model Version Ladder per AI Provider (Tick 1 = Entry/Fastest -> Tick 6 = Rocket Scientist Flagship)
PROVIDER_MODEL_LADDER: dict[str, list[dict[str, Any]]] = {
    "openai": [
        {"tick": 1, "model": "gpt-4o-mini", "short": "GPT-4o Mini", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "gpt-5-mini", "short": "GPT-5 Mini", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "gpt-5.5", "short": "GPT-5.5", "tier_label": "Budget Demo"},
        {"tick": 4, "model": "gpt-6-luna", "short": "GPT-6 Luna", "tier_label": "High Balanced"},
        {"tick": 5, "model": "gpt-6.2-sol", "short": "GPT-6.2 Sol", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "gpt-6.3-astra", "short": "GPT-6.3 Astra", "tier_label": "Rocket Scientist",
         "domains": {"coding": 6, "architecture": 6, "reasoning": 6, "synthesis": 6, "fast_chat": 6, "vision": 6, "voice": 6}},
    ],
    "gemini": [
        {"tick": 1, "model": "gemini-3.5-flash-lite", "short": "3.5 Flash-Lite", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "gemini-3.8-flash", "short": "3.8 Flash", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "gemini-4-hydrogen", "short": "4 Hydrogen", "tier_label": "Everyday Workhorse"},
        {"tick": 4, "model": "gemini-helium", "short": "Helium", "tier_label": "Fast Executor"},
        {"tick": 5, "model": "gemini-4-neon", "short": "4 Neon", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "gemini-4-carbon", "short": "4 Carbon", "tier_label": "Rocket Scientist"},
    ],
    "deepseek": [
        {"tick": 1, "model": "deepseek-flash", "short": "V4 Flash", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "deepseek-flash", "short": "V4 Flash", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "deepseek-chat", "short": "V3 Chat", "tier_label": "Moderate"},
        {"tick": 4, "model": "deepseek-chat", "short": "V3 Chat", "tier_label": "High Balanced"},
        {"tick": 5, "model": "deepseek-reasoner", "short": "R1 Reasoner", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "deepseek-v4-pro", "short": "V4 Pro", "tier_label": "Rocket Scientist"},
    ],
    "mistral": [
        {"tick": 1, "model": "mistral-medium-3.5", "short": "Medium 3.5", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "mistral-medium-latest", "short": "Medium Latest", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "magistral-medium-latest", "short": "Magistral Med", "tier_label": "Moderate"},
        {"tick": 4, "model": "mistral-code-latest", "short": "Mistral Code", "tier_label": "High Balanced"},
        {"tick": 5, "model": "mistral-large-2512", "short": "Large 2512", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "mistral-large-4", "short": "Large 4", "tier_label": "Rocket Scientist"},
    ],
    "ollama": [
        {"tick": 1, "model": "gemma3:4b", "short": "Gemma 3 4B", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "gemma3:4b", "short": "Gemma 3 4B", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "qwen3:8b", "short": "Qwen 3 8B", "tier_label": "Moderate"},
        {"tick": 4, "model": "qwen3:14b", "short": "Qwen 3 14B", "tier_label": "High Balanced"},
        {"tick": 5, "model": "qwen3:14b", "short": "Qwen 3 14B", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "qwen3:14b", "short": "Qwen 3 14B", "tier_label": "Rocket Scientist"},
    ],
    "qwen": [
        {"tick": 1, "model": "Qwen/Qwen3.8-Flash", "short": "Qwen 3.8 Flash", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "Qwen/Qwen3.8-Flash", "short": "Qwen 3.8 Flash", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "Qwen/Qwen3-32B", "short": "Qwen 3 32B", "tier_label": "Moderate"},
        {"tick": 4, "model": "Qwen/Qwen3.8-27B", "short": "Qwen 3.8 27B", "tier_label": "High Balanced"},
        {"tick": 5, "model": "Qwen/Qwen3.8-Max", "short": "Qwen 3.8 Max", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "Qwen/Qwen4-Max", "short": "Qwen 4 Max", "tier_label": "Rocket Scientist"},
    ],
    "groq": [
        {"tick": 1, "model": "openai/gpt-oss-20b", "short": "GPT-OSS 20B", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "openai/gpt-oss-20b", "short": "GPT-OSS 20B", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "qwen/qwen3.8-27b", "short": "Qwen 3.8 27B", "tier_label": "Moderate"},
        {"tick": 4, "model": "qwen/qwen3.8-27b", "short": "Qwen 3.8 27B", "tier_label": "High Balanced"},
        {"tick": 5, "model": "openai/gpt-oss-120b", "short": "GPT-OSS 120B", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "openai/gpt-oss-120b", "short": "GPT-OSS 120B", "tier_label": "Rocket Scientist"},
    ],
    "cohere": [
        {"tick": 1, "model": "command-r-08-2024", "short": "Command R", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "command-r-08-2024", "short": "Command R", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "command-r-plus-08-2024", "short": "Command R+", "tier_label": "Moderate"},
        {"tick": 4, "model": "command-r-plus-08-2024", "short": "Command R+", "tier_label": "High Balanced"},
        {"tick": 5, "model": "command-a-03-2025", "short": "Command A", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "command-a-03-2025", "short": "Command A", "tier_label": "Rocket Scientist"},
    ],
    "cerebras": [
        {"tick": 1, "model": "llama3.1-8b", "short": "Llama 3.1 8B", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "llama3.1-8b", "short": "Llama 3.1 8B", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "qwen-3.8-27b", "short": "Qwen 3.8 27B", "tier_label": "Moderate"},
        {"tick": 4, "model": "qwen-3.8-27b", "short": "Qwen 3.8 27B", "tier_label": "High Balanced"},
        {"tick": 5, "model": "gpt-oss-120b", "short": "GPT-OSS 120B", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "gpt-oss-120b", "short": "GPT-OSS 120B", "tier_label": "Rocket Scientist"},
    ],
    "xai": [
        # [ISOLATED_LEGACY_XAI_2026_12]
        # {"tick": 1, "model": "grok-2-latest", "short": "Grok 2", "tier_label": "Entry Fast"},
        # {"tick": 2, "model": "grok-3-mini", "short": "Grok 3 Mini", "tier_label": "Light & Fast"},
        # {"tick": 3, "model": "grok-3", "short": "Grok 3", "tier_label": "Moderate"},
        # {"tick": 4, "model": "grok-3", "short": "Grok 3", "tier_label": "High Balanced"},
        # {"tick": 5, "model": "grok-4", "short": "Grok 4", "tier_label": "Deep Pro"},
        # {"tick": 6, "model": "grok-4", "short": "Grok 4", "tier_label": "Rocket Scientist"},
        {"tick": 1, "model": "grok-4.20-0309-non-reasoning", "short": "Grok 4.20 Fast", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "grok-4.3", "short": "Grok 4.3", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "grok-4.5", "short": "Grok 4.5", "tier_label": "Moderate"},
        {"tick": 4, "model": "grok-4.6", "short": "Grok 4.6", "tier_label": "High Balanced"},
        {"tick": 5, "model": "grok-4.7", "short": "Grok 4.7", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "grok-4.7", "short": "Grok 4.7", "tier_label": "Rocket Scientist"},
    ],
    "anthropic": [
        {"tick": 1, "model": "claude-haiku-4-5-20251001", "short": "4.5 Haiku", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "claude-haiku-5-5", "short": "5.5 Haiku", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "claude-sonnet-5-5", "short": "5.5 Sonnet", "tier_label": "Moderate"},
        {"tick": 4, "model": "claude-sonnet-5-6", "short": "5.6 Sonnet", "tier_label": "High Balanced"},
        {"tick": 5, "model": "claude-sonnet-5-6", "short": "5.6 Sonnet", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "claude-opus-5-6", "short": "5.6 Opus", "tier_label": "Rocket Scientist"},
    ],
    "openrouter": [
        {"tick": 1, "model": "google/gemini-3.5-flash:free", "short": "Gemini 3.5 Flash", "tier_label": "Entry Fast"},
        {"tick": 2, "model": "qwen/qwen3-32b", "short": "Qwen 3 32B", "tier_label": "Light & Fast"},
        {"tick": 3, "model": "mistralai/mistral-medium-3.1", "short": "Mistral Med 3.1", "tier_label": "Moderate"},
        {"tick": 4, "model": "~openai/gpt-sol-latest", "short": "GPT-Sol", "tier_label": "High Balanced"},
        {"tick": 5, "model": "google/gemini-4-neon", "short": "Gemini 4 Neon", "tier_label": "Deep Pro"},
        {"tick": 6, "model": "openai/gpt-6.3-astra", "short": "GPT-6.3 Astra", "tier_label": "Rocket Scientist",
         "domains": {"coding": 6, "architecture": 6, "reasoning": 6, "synthesis": 6, "fast_chat": 6, "vision": 6, "voice": 0}},
    ],
}

_DEEP_DOMAIN_KEYWORDS: tuple[str, ...] = (
    "law", "legal", "statute", "legislation", "contract", "tort", "liability", "jurisdiction",
    "court", "tribunal", "sacat", "tenancy", "constitution", "precedent", "negligence", "unconscionable",
    "psychology", "psychological", "psychiatric", "neuroscience", "cognitive", "amygdala", "prefrontal",
    "trauma", "attachment", "autism", "audhd", "adhd", "dopamine", "clinical", "pathology", "therapy",
    "philosophy", "epistemology", "metaphysics", "ontology", "ethics", "logical fallacy", " syllogism",
    "quantum", "relativity", "thermodynamics", "biochemistry", "genetics", "molecular", "pharmacology",
    "architect", "architecture", "refactor", "debug", "algorithm", "concurrency", "deadlock", "compiler",
    "reverse engineer", "disassemble", "register", "kernel", "protocol", "cryptography", "theorem",
    "proof", "prove", "calculus", "differential", "eigenvalue", "statistical", "macroeconomic",
    "analyze deeply", "under the hood", "root cause", "systemic", "tradeoff", "trade-off",
)

_MODERATE_ANALYTICAL_KEYWORDS: tuple[str, ...] = (
    "why does", "how does", "explain how", "compare", "difference between", "pros and cons",
    "what causes", "mechanism", "implications", "evaluate", "strategy", "design", "structure",
    "history of", "analyze", "analyse", "breakdown", "break down", "walk me through",
)


try:
    from streaming.capability_matrix import (
        DOMAINS as _STREAMING_DOMAINS,
        MODEL_CAPABILITY_MATRIX,
        RouteCandidate,
        get_step_down_route,
        resolve_eligible_routes,
    )
except Exception:
    _STREAMING_DOMAINS = ("coding", "architecture", "reasoning", "synthesis", "fast_chat", "vision", "voice")
    MODEL_CAPABILITY_MATRIX = {}
    RouteCandidate = None  # type: ignore[assignment]
    get_step_down_route = None  # type: ignore[assignment]
    resolve_eligible_routes = None  # type: ignore[assignment]


def _wire_ladder_capabilities() -> None:
    """Annotate each PROVIDER_MODEL_LADDER entry with `max_capability_tick` / `domains`.

    Matrix-covered entries inherit their capability data. Entries the matrix does
    not cover are still annotated from the ladder's own `tick` so that tick-6
    flagships (e.g. gpt-6.3-astra, gemini-4-carbon) are recognized as
    ladder-verified at tick 6 without requiring a MODEL_CAPABILITY_MATRIX record.
    """
    for _prov, _ladder in PROVIDER_MODEL_LADDER.items():
        if not isinstance(_ladder, (list, tuple)):
            continue
        for _entry in _ladder:
            if not isinstance(_entry, dict):
                continue
            _cap = MODEL_CAPABILITY_MATRIX.get((str(_prov), str(_entry.get("model", ""))))
            if isinstance(_cap, dict):
                _entry.setdefault(
                    "max_capability_tick",
                    int(_cap.get("max_capability_tick", _entry.get("tick", 1))),
                )
                _entry.setdefault("domains", dict(_cap.get("domain_ticks", {})))
                continue
            # Matrix-absent entry: fall back to the ladder-declared tick so
            # tick-6 flagships remain ladder-verified for the streaming floor.
            _ladder_tick = int(_entry.get("tick", 1))
            _entry.setdefault("max_capability_tick", _ladder_tick)
            if "domains" not in _entry or not isinstance(_entry.get("domains"), dict):
                _entry["domains"] = {}


_wire_ladder_capabilities()
del _wire_ladder_capabilities


def get_provider_model_ladder(provider_name: str) -> list[dict[str, Any]]:
    """Return the 6-tick ordered model version ladder for a provider (or combined GPT/Gemini labels for 'auto')."""
    p_clean = (provider_name or "auto").strip().lower()
    if p_clean == "grok":
        p_clean = "xai"
    elif p_clean == "claude":
        p_clean = "anthropic"
    if p_clean in PROVIDER_MODEL_LADDER:
        return [dict(item) for item in PROVIDER_MODEL_LADDER[p_clean]]
    # Default 'auto' combined reference ladder showing GPT + Gemini side-by-side (matches Concept 5 bar)
    oai = PROVIDER_MODEL_LADDER["openai"]
    gem = PROVIDER_MODEL_LADDER["gemini"]
    out: list[dict[str, Any]] = []
    for i in range(6):
        out.append({
            "tick": i + 1,
            "model": oai[i]["model"],
            "short": f"{oai[i]['short']} / Gemini {gem[i]['short']}",
            "tier_label": oai[i]["tier_label"],
        })
    return out


def score_question_thinking_tick(
    question: str,
    min_tick: int = 2,
    max_tick: int = 4,
    *,
    lock_single_model: bool = False,
    recent_topic_text: str = "",
) -> int:
    """Start at `min_tick` (floor) and dynamically step up toward `max_tick` (ceiling) when topic/complexity demands it."""
    lo = max(1, min(6, int(min_tick or 2)))
    hi = max(lo, min(6, int(max_tick or lo)))
    if lock_single_model or lo >= hi:
        return lo

    q_low = (question or "").strip().lower()
    ctx_low = (recent_topic_text or "").strip().lower()

    # 1. Direct Deep Domain / Rocket Scientist triggers (law, psychology, neuroscience, science, architecture, code, math)
    if any(kw in q_low for kw in _DEEP_DOMAIN_KEYWORDS) or len(q_low) >= 240:
        return hi

    # 2. Moderate Analytical triggers or multi-question turns
    mid_tick = min(hi, max(lo + 1, (lo + hi + 1) // 2))
    if any(kw in q_low for kw in _MODERATE_ANALYTICAL_KEYWORDS) or q_low.count("?") >= 2 or len(q_low) >= 100:
        # If recent conversation context is already inside a deep domain, stay at ceiling `hi`
        if ctx_low and any(kw in ctx_low for kw in _DEEP_DOMAIN_KEYWORDS):
            return hi
        return mid_tick

    # 3. Sticky Topic Continuity: if the active conversation thread is already discussing law/psychology/code/etc.
    # and the user asks a short follow-up ("What about in South Australia?", "Why is that?"), keep it elevated!
    if ctx_low and len(q_low) >= 12 and any(kw in ctx_low for kw in _DEEP_DOMAIN_KEYWORDS):
        casual_resets = ("hello", "hi there", "good morning", "thanks", "thank you", "bye", "change topic", "new topic")
        if not any(q_low.startswith(r) for r in casual_resets):
            return hi

    return lo


def resolve_model_for_thinking_range(
    provider_name: str,
    min_tick: int = 2,
    max_tick: int = 4,
    *,
    lock_single_model: bool = False,
    question: str = "",
    recent_topic_text: str = "",
) -> tuple[str, int, str]:
    """Return `(concrete_model_id, chosen_tick_1_to_6, short_badge)` for a provider within `[min_tick..max_tick]`."""
    p_clean = (provider_name or "gemini").strip().lower()
    if p_clean in {"", "auto"}:
        p_clean = "gemini"
    elif p_clean == "grok":
        p_clean = "xai"
    elif p_clean == "claude":
        p_clean = "anthropic"

    chosen_tick = score_question_thinking_tick(
        question,
        min_tick=min_tick,
        max_tick=max_tick,
        lock_single_model=lock_single_model,
        recent_topic_text=recent_topic_text,
    )
    ladder = PROVIDER_MODEL_LADDER.get(p_clean)
    if ladder:
        idx = max(0, min(len(ladder) - 1, chosen_tick - 1))
        entry = ladder[idx]
        return str(entry["model"]), chosen_tick, str(entry["short"])
    fallback_m = str((PROVIDER_CATALOG.get(p_clean) or {}).get("default_model") or "")
    return fallback_m, chosen_tick, format_short_model_version(p_clean, fallback_m)


def format_short_model_version(provider_name: str, model_id: str) -> str:
    """Return a clean, compact human-readable model version badge (e.g. '3.5 Flash', 'GPT-6 Luna', '4 Neon')."""
    p_clean = (provider_name or "").strip().lower()
    m_clean = (model_id or "").strip()
    if not m_clean:
        cat_def = str((PROVIDER_CATALOG.get(p_clean) or {}).get("default_model") or "")
        m_clean = cat_def
    for ladder_entry in PROVIDER_MODEL_LADDER.get(p_clean, ()):
        if str(ladder_entry.get("model") or "").lower() == m_clean.lower():
            return str(ladder_entry.get("short") or m_clean)
    tiers = PROVIDER_MODEL_TIERS.get(p_clean, {})
    for t_meta in tiers.values():
        if t_meta.get("model", "").lower() == m_clean.lower():
            return t_meta.get("short", m_clean)
    bare = m_clean.split("/")[-1].split(":")[0]
    replacements = (
        ("gemini-", ""),
        ("deepseek-", "V4 " if "v4" in bare.lower() else ""),
        ("-latest", ""),
        ("-instruct", ""),
        ("mistral-", "Mistral "),
        ("claude-3-7-", "3.7 "),
        ("claude-3-5-", "3.5 "),
    )
    out = bare
    for old_s, new_s in replacements:
        if out.lower().startswith(old_s.lower()):
            out = new_s + out[len(old_s):]
        elif old_s.startswith("-") and out.lower().endswith(old_s.lower()):
            out = out[:-len(old_s)]
    out = out.replace("-", " ").strip()
    if out.lower().startswith("gpt "):
        out = "GPT-" + out[4:].title()
    else:
        out = out.title() if out.islower() else out
    return out[:22] or "Default"


def resolve_model_for_tier(
    provider_name: str,
    tier: str,
    question: str = "",
    *,
    recent_topic_text: str = "",
) -> str:
    """Resolve concrete model ID for a provider and tier ('light', 'intermediate', 'heavy', 'auto', or 'range:min:max')."""
    p_clean = (provider_name or "").strip().lower()
    t_clean = (tier or "intermediate").strip().lower()
    if t_clean.startswith("range:"):
        parts = t_clean.split(":")
        try:
            lo_t = int(parts[1]) if len(parts) > 1 else 2
            hi_t = int(parts[2]) if len(parts) > 2 else lo_t
            locked = (len(parts) > 3 and parts[3] == "locked") or (lo_t == hi_t)
        except (TypeError, ValueError):
            lo_t, hi_t, locked = 3, 4, False
        m_id, _tick, _short = resolve_model_for_thinking_range(
            p_clean,
            min_tick=lo_t,
            max_tick=hi_t,
            lock_single_model=locked,
            question=question,
            recent_topic_text=recent_topic_text,
        )
        return m_id
    if t_clean == "auto":
        chosen_tick = score_question_thinking_tick(
            question,
            min_tick=2,
            max_tick=5,
            lock_single_model=False,
            recent_topic_text=recent_topic_text,
        )
        if chosen_tick >= 5:
            t_clean = "heavy"
        elif chosen_tick <= 2:
            t_clean = "light"
        else:
            t_clean = "intermediate"
    tiers = PROVIDER_MODEL_TIERS.get(p_clean, {})
    if t_clean in tiers:
        return tiers[t_clean]["model"]
    return str((PROVIDER_CATALOG.get(p_clean) or {}).get("default_model") or "")


# Built-in Single-Agent Voice Profiles (Aligned 1:1 with the 3 clean Single-AI defaults)
DEFAULT_VOICE_PROFILES: dict[str, dict[str, Any]] = {
    "single_budget_gpt55": {
        "id": "single_budget_gpt55",
        "label": "⚡ Budget Demo — OpenAI GPT-5.5 (Fast · Standard Memory)",
        "description": "Budget demo setup using OpenAI GPT-5.5 with standard memory, plus Memory Palace & User Profile access.",
        "provider": "openai",
        "min_thinking_tick": 3,
        "max_thinking_tick": 3,
        "lock_single_model": True,
        "memory_depth": "short",
        "memory_palace_access": True,
        "user_profile_access": True,
        "persona_id": "default",
        "is_builtin": True,
    },
    "single_standard_gpt": {
        "id": "single_standard_gpt",
        "label": "💬 Standard — OpenAI GPT-6.0–6.3 (Unlimited Memory)",
        "description": "Everyday OpenAI flagship chat (GPT-6 Luna → 6.3 Astra) with ∞ Unlimited Context + Memory Palace & User Profile.",
        "provider": "openai",
        "min_thinking_tick": 4,
        "max_thinking_tick": 6,
        "lock_single_model": False,
        "memory_depth": "unlimited",
        "memory_palace_access": True,
        "user_profile_access": True,
        "persona_id": "default",
        "is_builtin": True,
    },
    "single_standard_gemini": {
        "id": "single_standard_gemini",
        "label": "💬 Standard — Google Gemini 4 (Unlimited Memory)",
        "description": "Everyday Google Gemini 4 chat (Gemini 4 Hydrogen → 4 Neon) with ∞ Unlimited Context + Memory Palace & User Profile.",
        "provider": "gemini",
        "min_thinking_tick": 4,
        "max_thinking_tick": 5,
        "lock_single_model": False,
        "memory_depth": "unlimited",
        "memory_palace_access": True,
        "user_profile_access": True,
        "persona_id": "default",
        "is_builtin": True,
    },
}

# Built-in Multi-Agent Voice Squads (Optional; Voice Mode defaults to fast Single-AI)
DEFAULT_VOICE_SQUADS: dict[str, dict[str, Any]] = {
    "grok_openai_gemini": {
        "id": "grok_openai_gemini",
        "label": "Grok + OpenAI + Gemini Trio",
        "description": "3-AI voice conversation with xAI Grok, OpenAI GPT, and Google Gemini (each speaking naturally with its own distinct voice).",
        "members": [
            {"slot": 1, "profile_id": "single_standard_gpt", "provider": "xai", "persona_id": "default"},
            {"slot": 2, "profile_id": "single_standard_gpt", "provider": "openai", "persona_id": "default"},
            {"slot": 3, "profile_id": "single_standard_gemini", "provider": "gemini", "persona_id": "default"},
        ],
        "slots": [
            {
                "slot": 1,
                "provider": "xai",
                "model": "",
                "persona_id": "default",
                "speaker_name": "Nova",
                "voice_name": "coral",
                "avatar_shape": "neural_core",
                "avatar_palette": "tulsa_cyan",
            },
            {
                "slot": 2,
                "provider": "openai",
                "model": "",
                "persona_id": "default",
                "speaker_name": "Ash",
                "voice_name": "ash",
                "avatar_shape": "tesseract",
                "avatar_palette": "emerald_holo",
            },
            {
                "slot": 3,
                "provider": "gemini",
                "model": "",
                "persona_id": "default",
                "speaker_name": "Max",
                "voice_name": "onyx",
                "avatar_shape": "astrolabe",
                "avatar_palette": "nebula_violet",
            },
            {
                "slot": 4,
                "provider": "",
                "model": "",
                "persona_id": "default",
                "speaker_name": "",
                "voice_name": "sage",
                "avatar_shape": "mandala",
                "avatar_palette": "jarvis_amber",
            },
        ],
        "memory_depth": "moderate",
        "memory_palace_access": True,
        "user_profile_access": True,
        "max_volleys": 3,
        "is_builtin": True,
    },
    "openrouter_demo": {
        "id": "openrouter_demo",
        "label": "OpenAI + Gemini + DeepSeek Trio",
        "description": "3-AI voice conversation with OpenAI GPT, Google Gemini, and DeepSeek (each with its own distinct voice).",
        "members": [
            {"slot": 1, "profile_id": "single_standard_gpt", "provider": "openai", "persona_id": "default"},
            {"slot": 2, "profile_id": "single_standard_gemini", "provider": "gemini", "persona_id": "default"},
            {"slot": 3, "profile_id": "single_standard_gpt", "provider": "deepseek", "persona_id": "default"},
        ],
        "slots": [
            {
                "slot": 1,
                "provider": "openai",
                "model": "",
                "persona_id": "default",
                "speaker_name": "Ash",
                "voice_name": "ash",
                "avatar_shape": "tesseract",
                "avatar_palette": "emerald_holo",
            },
            {
                "slot": 2,
                "provider": "gemini",
                "model": "",
                "persona_id": "default",
                "speaker_name": "Max",
                "voice_name": "onyx",
                "avatar_shape": "astrolabe",
                "avatar_palette": "nebula_violet",
            },
            {
                "slot": 3,
                "provider": "deepseek",
                "model": "",
                "persona_id": "default",
                "speaker_name": "Jack",
                "voice_name": "ballad",
                "avatar_shape": "torus_knot",
                "avatar_palette": "tulsa_cyan",
            },
            {
                "slot": 4,
                "provider": "",
                "model": "",
                "persona_id": "default",
                "speaker_name": "",
                "voice_name": "sage",
                "avatar_shape": "mandala",
                "avatar_palette": "jarvis_amber",
            },
        ],
        "memory_depth": "moderate",
        "memory_palace_access": True,
        "user_profile_access": True,
        "max_volleys": 3,
        "is_builtin": True,
    },
}


def _normalize_voice_profile_entry(slug: str, raw: dict[str, Any]) -> dict[str, Any]:
    base = dict(DEFAULT_VOICE_PROFILES.get(slug) or {
        "id": slug,
        "label": slug.replace("_", " ").title(),
        "description": "",
        "provider": "auto",
        "min_thinking_tick": 3,
        "max_thinking_tick": 4,
        "lock_single_model": False,
        "memory_depth": "moderate",
        "memory_palace_access": True,
        "user_profile_access": True,
        "persona_id": "default",
        "is_builtin": False,
    })
    base.update(raw or {})
    base["id"] = slug
    base["label"] = str(base.get("label") or slug).strip() or slug
    base["description"] = str(base.get("description") or "").strip()
    prov = str(base.get("provider") or "auto").strip().lower()
    base["provider"] = prov or "auto"
    try:
        lo = max(1, min(6, int(base.get("min_thinking_tick", 3))))
    except (TypeError, ValueError):
        lo = 3
    try:
        hi = max(lo, min(6, int(base.get("max_thinking_tick", lo))))
    except (TypeError, ValueError):
        hi = lo
    locked = bool(base.get("lock_single_model", False))
    if locked:
        hi = lo
    base["min_thinking_tick"] = lo
    base["max_thinking_tick"] = hi
    base["lock_single_model"] = locked
    md = str(base.get("memory_depth") or "moderate").strip().lower()
    if md not in {"short", "standard", "moderate", "extended", "deep", "unlimited"}:
        md = "moderate"
    if md == "standard":
        md = "short"
    elif md == "extended":
        md = "moderate"
    base["memory_depth"] = md
    # Memory Palace and User Profile access are ON by default for every agent unless manually unticked
    base["memory_palace_access"] = bool(base.get("memory_palace_access", True))
    base["user_profile_access"] = bool(base.get("user_profile_access", True))
    base["persona_id"] = str(base.get("persona_id") or "default").strip() or "default"
    base["is_builtin"] = bool(slug in DEFAULT_VOICE_PROFILES)
    return base


def _safe_schema_version(raw_val: Any, default: int = 1) -> int:
    if isinstance(raw_val, bool) or raw_val is None:
        return default
    try:
        return int(float(str(raw_val).strip().lstrip("vV")))
    except (TypeError, ValueError, OverflowError):
        return default


def load_voice_profiles(config_path: Path = CONFIG_PATH) -> dict[str, dict[str, Any]]:
    """Load Single-Agent Voice Profiles (built-in defaults merged with user-customized and custom profiles)."""
    data = _read_raw_config(config_path)
    raw = data.get("voice_profiles")
    schema_ver = _safe_schema_version(data.get("profiles_schema_version"), 1)
    out: dict[str, dict[str, Any]] = {
        k: _normalize_voice_profile_entry(k, v)
        for k, v in DEFAULT_VOICE_PROFILES.items()
    }
    if isinstance(raw, dict):
        for k, val in raw.items():
            if not isinstance(val, dict):
                continue
            slug = str(k).strip()
            if not slug:
                continue
            if slug in LEGACY_RETIRED_VOICE_PROFILE_SLUGS:
                continue
            out[slug] = _normalize_voice_profile_entry(slug, val)
    if schema_ver < PROFILES_SCHEMA_VERSION and data:
        if isinstance(raw, dict) and any(k in LEGACY_RETIRED_VOICE_PROFILE_SLUGS for k in raw.keys()):
            data["voice_profiles"] = out
        data["profiles_schema_version"] = PROFILES_SCHEMA_VERSION
        _write_raw_config(data, config_path)
    return out


def save_voice_profiles(
    profiles: dict[str, dict[str, Any]],
    config_path: Path = CONFIG_PATH,
) -> dict[str, dict[str, Any]]:
    data = _read_raw_config(config_path)
    cleaned: dict[str, dict[str, Any]] = {}
    for k, val in (profiles or {}).items():
        if not isinstance(val, dict):
            continue
        slug = str(k).strip()
        if not slug:
            continue
        cleaned[slug] = _normalize_voice_profile_entry(slug, val)
    for bi_k, bi_v in DEFAULT_VOICE_PROFILES.items():
        if bi_k not in cleaned:
            cleaned[bi_k] = _normalize_voice_profile_entry(bi_k, bi_v)
    data["voice_profiles"] = cleaned
    _write_raw_config(data, config_path)
    return load_voice_profiles(config_path)


def _normalize_voice_squad_entry(slug: str, raw: dict[str, Any]) -> dict[str, Any]:
    base = dict(DEFAULT_VOICE_SQUADS.get(slug) or {
        "id": slug,
        "label": slug.replace("_", " ").title(),
        "description": "",
        "members": [
            {"slot": 1, "profile_id": "single_standard_gpt", "provider": "xai", "persona_id": "default"},
            {"slot": 2, "profile_id": "single_standard_gpt", "provider": "openai", "persona_id": "the_friend"},
        ],
        "memory_depth": "moderate",
        "memory_palace_access": True,
        "user_profile_access": True,
        "max_volleys": 3,
        "is_builtin": False,
    })
    base.update(raw or {})
    base["id"] = slug
    base["label"] = str(base.get("label") or slug).strip() or slug
    base["description"] = str(base.get("description") or "").strip()

    _legacy_profile_map: dict[str, str] = {
        "light_fast": "single_budget_gpt55",
        "rocket_scientist": "single_standard_gpt",
        "moderate_chat": "single_standard_gemini",
        "moderate_unlimited": "single_standard_gemini",
        "": "single_standard_gemini",
    }
    _default_seat_voices = ("coral", "ash", "onyx", "sage")
    _default_seat_shapes = ("neural_core", "tesseract", "astrolabe", "mandala")
    _default_seat_palettes = ("tulsa_cyan", "emerald_holo", "nebula_violet", "jarvis_amber")
    _default_seat_personas = ("default", "default", "default", "default")

    raw_slots = base.get("slots") if isinstance(base.get("slots"), list) else None
    raw_members = base.get("members") if isinstance(base.get("members"), list) else None
    slots_out: list[dict[str, Any]] = []
    members: list[dict[str, Any]] = []

    source_items = raw_slots if raw_slots else (raw_members or [])
    for idx in range(4):
        item = source_items[idx] if (idx < len(source_items) and isinstance(source_items[idx], dict)) else {}
        prov = str(item.get("provider") or "").strip().lower()
        if prov in {"none", "off", "blank"}:
            prov = ""
        pid = str(item.get("persona_id") or _default_seat_personas[idx]).strip() or _default_seat_personas[idx]
        v_nm = str(item.get("voice_name") or _default_seat_voices[idx]).strip() or _default_seat_voices[idx]
        sp_nm = str(item.get("speaker_name") or (prov.upper() if prov == "xai" else (prov.title() if prov else f"AI {idx + 1}"))).strip()
        sh = str(item.get("avatar_shape") or _default_seat_shapes[idx]).strip().lower() or _default_seat_shapes[idx]
        pal = str(item.get("avatar_palette") or _default_seat_palettes[idx]).strip().lower() or _default_seat_palettes[idx]
        mdl = str(item.get("model") or "").strip()
        slots_out.append({
            "slot": idx + 1,
            "provider": prov,
            "model": mdl,
            "persona_id": pid,
            "speaker_name": sp_nm,
            "voice_name": v_nm,
            "avatar_shape": sh,
            "avatar_palette": pal,
        })
        if prov:
            _raw_profile_id = str(item.get("profile_id") or "").strip()
            members.append({
                "slot": len(members) + 1,
                "profile_id": _legacy_profile_map.get(_raw_profile_id, _raw_profile_id or "single_standard_gemini"),
                "provider": prov,
                "persona_id": pid,
            })

    if len(members) < 2:
        fallback_sq = DEFAULT_VOICE_SQUADS["grok_openai_gemini"]
        slots_out = [dict(x) for x in fallback_sq["slots"]]
        members = [dict(x) for x in fallback_sq["members"]]

    base["slots"] = slots_out
    base["members"] = members
    md = str(base.get("memory_depth") or "moderate").strip().lower()
    if md not in {"short", "moderate", "deep", "unlimited"}:
        md = "moderate"
    base["memory_depth"] = md
    base["memory_palace_access"] = bool(base.get("memory_palace_access", True))
    base["user_profile_access"] = bool(base.get("user_profile_access", True))
    try:
        base["max_volleys"] = max(2, min(6, int(base.get("max_volleys", 3) or 3)))
    except (TypeError, ValueError):
        base["max_volleys"] = 3
    base["is_builtin"] = bool(slug in DEFAULT_VOICE_SQUADS)
    return base


def load_voice_squads(config_path: Path = CONFIG_PATH) -> dict[str, dict[str, Any]]:
    """Load Multi-Agent Voice Squads (2+ AIs talking together), auto-including any custom multi-AI presets saved under voice_mode_presets."""
    data = _read_raw_config(config_path)
    raw = data.get("voice_squads")
    deleted = set(data.get("deleted_builtin_voice_squads") or [])
    out: dict[str, dict[str, Any]] = {
        k: _normalize_voice_squad_entry(k, v)
        for k, v in DEFAULT_VOICE_SQUADS.items()
        if k not in deleted
    }
    if isinstance(raw, dict):
        for k, val in raw.items():
            if not isinstance(val, dict):
                continue
            slug = str(k).strip()
            if not slug:
                continue
            out[slug] = _normalize_voice_squad_entry(slug, val)
    # Auto-bridge custom Multi-AI presets saved earlier in voice_settings.voice_mode_presets so user squads never vanish.
    raw_vs = data.get("voice_settings")
    raw_presets = raw_vs.get("voice_mode_presets") if isinstance(raw_vs, dict) else None
    if isinstance(raw_presets, dict):
        for k, val in raw_presets.items():
            if not isinstance(val, dict):
                continue
            slug = str(k).strip()
            if not slug or slug in out or slug in {"duo_sparring", "trio_quorum"} or slug.startswith("solo_"):
                continue
            if bool(val.get("is_builtin")):
                continue
            if not bool(val.get("multi_ai_voice_enabled", False)) and not isinstance(val.get("slots"), list):
                continue
            out[slug] = _normalize_voice_squad_entry(slug, val)
    if not out:
        out["grok_openai_gemini"] = _normalize_voice_squad_entry(
            "grok_openai_gemini", DEFAULT_VOICE_SQUADS["grok_openai_gemini"]
        )
    return out


def save_voice_squads(
    squads: dict[str, dict[str, Any]],
    config_path: Path = CONFIG_PATH,
) -> dict[str, dict[str, Any]]:
    data = _read_raw_config(config_path)
    cleaned: dict[str, dict[str, Any]] = {}
    for k, val in (squads or {}).items():
        if not isinstance(val, dict):
            continue
        slug = str(k).strip()
        if not slug:
            continue
        cleaned[slug] = _normalize_voice_squad_entry(slug, val)
    deleted_builtins = [k for k in DEFAULT_VOICE_SQUADS if k not in cleaned]
    if not cleaned:
        cleaned["grok_openai_gemini"] = _normalize_voice_squad_entry(
            "grok_openai_gemini", DEFAULT_VOICE_SQUADS["grok_openai_gemini"]
        )
        deleted_builtins = [k for k in DEFAULT_VOICE_SQUADS if k != "grok_openai_gemini"]
    data["voice_squads"] = cleaned
    data["deleted_builtin_voice_squads"] = deleted_builtins
    _write_raw_config(data, config_path)
    return load_voice_squads(config_path)


def delete_voice_squad(
    squad_id: str,
    config_path: Path = CONFIG_PATH,
) -> dict[str, dict[str, Any]]:
    """Delete a Multi-Agent Voice Squad (and remove any mirrored legacy voice_mode_preset with the same ID)."""
    sid = str(squad_id or "").strip()
    if not sid:
        return load_voice_squads(config_path)
    current = load_voice_squads(config_path)
    if len(current) <= 1 and sid in current:
        return current
    current.pop(sid, None)
    data = _read_raw_config(config_path)
    raw_vs = data.get("voice_settings")
    if isinstance(raw_vs, dict) and isinstance(raw_vs.get("voice_mode_presets"), dict):
        if sid in raw_vs["voice_mode_presets"]:
            raw_vs = dict(raw_vs)
            mp = dict(raw_vs["voice_mode_presets"])
            mp.pop(sid, None)
            raw_vs["voice_mode_presets"] = mp
            data["voice_settings"] = raw_vs
            _write_raw_config(data, config_path)
    return save_voice_squads(current, config_path=config_path)


def _copy_default_squads() -> dict[str, dict[str, Any]]:
    return {
        k: dict(
            v,
            providers=list(v.get("providers", [])),
            model_overrides=dict(v.get("model_overrides", {})),
        )
        for k, v in DEFAULT_AI_SQUADS.items()
    }


def _normalize_squad_entry(slug: str, val: dict[str, Any]) -> dict[str, Any]:
    depth = str(val.get("context_depth") or "standard").strip().lower()
    if depth not in CONTEXT_DEPTH_LIMITS:
        depth = "standard"
    builtin_def = DEFAULT_AI_SQUADS.get(slug) or {}
    default_tp = str(builtin_def.get("timing_profile") or "unlimited").strip().lower()
    timing_prof = str(val.get("timing_profile") or default_tp or "unlimited").strip().lower()
    if timing_prof not in {"default", "unlimited", "10m", "7m", "5m", "deep", "standard", "quick"}:
        timing_prof = default_tp if default_tp in {"default", "unlimited", "10m", "7m", "5m", "deep", "standard", "quick"} else "unlimited"
    default_vm = str(builtin_def.get("voice_mode") or "full_conversation").strip().lower()
    raw_vm = str(val.get("voice_mode") or "").strip().lower()
    if raw_vm in {"", "off"}:
        voice_mode = default_vm
    elif raw_vm in {"full_conversation", "council_voice", "fast_voice"}:
        voice_mode = "full_conversation"
    elif raw_vm == "input_only":
        voice_mode = "input_only"
    else:
        voice_mode = default_vm
    default_auto_voice = bool(builtin_def.get("auto_start_voice", slug in {"voice_1", "voice_2"}))
    if "auto_start_voice" in val:
        auto_start_voice = bool(val.get("auto_start_voice"))
    elif raw_vm in {"council_voice", "fast_voice"}:
        auto_start_voice = True
    else:
        auto_start_voice = default_auto_voice
    raw_ov = val.get("model_overrides")
    overrides: dict[str, str] = {}
    if isinstance(raw_ov, dict):
        for mk, mv in raw_ov.items():
            k_clean = str(mk).strip().lower()
            v_clean = str(mv or "").strip()
            if k_clean and v_clean:
                overrides[k_clean] = v_clean
    raw_cat = str(val.get("category") or builtin_def.get("category") or "").strip().lower()
    if raw_cat not in {"voice", "chat", "work"}:
        lbl_low = str(val.get("label") or slug).lower()
        if "voice" in lbl_low or "🎙" in lbl_low or auto_start_voice:
            raw_cat = "voice"
        elif any(w in lbl_low for w in ("code", "work", "graphic", "vision", "💻", "🛠", "🎨")):
            raw_cat = "work"
        else:
            raw_cat = "chat"
    show_in_quick = bool(val.get("show_in_quick_list", builtin_def.get("show_in_quick_list", True)))

    def _as_int(value: Any, default: int) -> int:
        if isinstance(value, bool):
            return default
        try:
            parsed = int(value)
        except (TypeError, ValueError, OverflowError):
            return default
        if isinstance(value, float) and value != parsed:
            return default
        return parsed

    providers = [str(p).strip().lower() for p in (val.get("providers") or []) if str(p).strip()]
    max_ais = max(0, _as_int(val.get("max_ais"), 0))
    deliberate = bool(val.get("deliberate", True))
    explicit_profile_kind = val.get("profile_kind")
    if isinstance(explicit_profile_kind, str) and explicit_profile_kind in {"single", "squad"}:
        profile_kind = explicit_profile_kind
    elif max_ais == 1 or (len(providers) == 1 and not deliberate):
        profile_kind = "single"
    else:
        profile_kind = "squad"

    thinking_min_tick = min(6, max(1, _as_int(val.get("thinking_min_tick"), _as_int(builtin_def.get("thinking_min_tick"), 4))))
    thinking_max_tick = min(6, max(
        thinking_min_tick,
        _as_int(val.get("thinking_max_tick"), max(thinking_min_tick, _as_int(builtin_def.get("thinking_max_tick"), 5))),
    ))
    thinking_locked = bool(val.get("thinking_locked", False))
    if thinking_locked:
        thinking_max_tick = thinking_min_tick

    raw_rounds = val.get("deliberation_rounds")
    legacy_rounds = 2 if deliberate else 1
    if profile_kind == "single":
        deliberation_rounds = 1
    elif isinstance(raw_rounds, int) and not isinstance(raw_rounds, bool) and raw_rounds in {0, 1, 2, 3, 4, 5}:
        deliberation_rounds = raw_rounds
    else:
        deliberation_rounds = legacy_rounds

    norm_icon, _clean_lbl = split_squad_icon_and_name(
        str(val.get("label") or slug).strip(),
        str(val.get("icon") or builtin_def.get("icon") or "").strip(),
    )
    persona_id = str(val.get("persona_id") or builtin_def.get("persona_id") or "default").strip() or "default"
    use_all_configured = bool(val.get("use_all_configured", builtin_def.get("use_all_configured", False)))
    voice_custom_enabled = bool(val.get("voice_custom_enabled", builtin_def.get("voice_custom_enabled", False)))
    v_min_tick = min(6, max(1, _as_int(val.get("voice_min_thinking_tick"), thinking_min_tick)))
    v_max_tick = min(6, max(v_min_tick, _as_int(val.get("voice_max_thinking_tick"), max(v_min_tick, thinking_max_tick))))
    v_lock = bool(val.get("voice_lock_single_model", thinking_locked))
    if v_lock:
        v_max_tick = v_min_tick
    default_v_depth = "moderate" if depth == "standard" else depth
    v_depth = str(val.get("voice_memory_depth") or default_v_depth).strip().lower()
    if v_depth not in {"short", "moderate", "deep", "unlimited"}:
        v_depth = "moderate"
    v_persona_id = str(val.get("voice_persona_id") or persona_id).strip() or "default"
    v_roleplay_enabled = bool(val.get("voice_roleplay_enabled", False))
    v_tts_voice = str(val.get("voice_tts_voice") or "").strip()
    return {
        "label": str(val.get("label") or slug).strip(),
        "icon": norm_icon,
        "providers": providers,
        "use_all_configured": use_all_configured,
        "deliberate": (deliberation_rounds != 1),
        "code_access": bool(val.get("code_access", False)),
        "max_ais": max_ais,
        "context_depth": depth,
        "timing_profile": timing_prof,
        "heartbeat_enabled": bool(val.get("heartbeat_enabled", bool(builtin_def.get("heartbeat_enabled", True)))),
        "voice_mode": voice_mode,
        "auto_start_voice": auto_start_voice,
        "show_in_quick_list": show_in_quick,
        "category": raw_cat,
        "model_overrides": overrides,
        "profile_kind": profile_kind,
        "thinking_min_tick": thinking_min_tick,
        "thinking_max_tick": thinking_max_tick,
        "thinking_locked": thinking_locked,
        "deliberation_rounds": deliberation_rounds,
        "use_memory_palace": bool(val.get("use_memory_palace", bool(builtin_def.get("use_memory_palace", True)))),
        "use_user_profile": bool(val.get("use_user_profile", bool(builtin_def.get("use_user_profile", True)))),
        "persona_id": persona_id,
        "voice_custom_enabled": voice_custom_enabled,
        "voice_min_thinking_tick": v_min_tick,
        "voice_max_thinking_tick": v_max_tick,
        "voice_lock_single_model": v_lock,
        "voice_memory_depth": v_depth,
        "voice_persona_id": v_persona_id,
        "voice_roleplay_enabled": v_roleplay_enabled,
        "voice_tts_voice": v_tts_voice,
    }


def get_effective_voice_settings_for_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Return effective Voice Mode settings for a Single-AI Profile (inheriting Text settings unless Customize is ticked)."""
    p = profile if isinstance(profile, dict) else {}

    def _safe_bool(val: Any, default: bool = False) -> bool:
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            return bool(val)
        if isinstance(val, str):
            low = val.strip().lower()
            if low in {"1", "true", "yes", "on"}:
                return True
            if low in {"0", "false", "no", "off", ""}:
                return False
        return default

    def _safe_tick(val: Any, fallback: int) -> int:
        if isinstance(val, bool):
            return fallback
        try:
            parsed = int(float(val))
        except (TypeError, ValueError, OverflowError):
            return fallback
        return max(1, min(6, parsed))

    custom = _safe_bool(p.get("voice_custom_enabled"), False)
    if custom:
        base_lo = _safe_tick(p.get("thinking_min_tick"), 4)
        base_hi = max(base_lo, _safe_tick(p.get("thinking_max_tick"), 5))
        lo = _safe_tick(p.get("voice_min_thinking_tick"), base_lo)
        hi = max(lo, _safe_tick(p.get("voice_max_thinking_tick"), max(lo, base_hi)))
        locked = _safe_bool(p.get("voice_lock_single_model"), False)
        if locked:
            hi = lo
        v_md = str(p.get("voice_memory_depth") or "moderate").strip().lower()
        if v_md not in {"short", "moderate", "deep", "unlimited"}:
            v_md = "moderate"
        v_rp_on = _safe_bool(p.get("voice_roleplay_enabled"), False)
        eff_pid = str(p.get("voice_persona_id") or p.get("persona_id") or "default").strip() or "default"
        return {
            "min_thinking_tick": lo,
            "max_thinking_tick": hi,
            "lock_single_model": locked,
            "memory_depth": v_md,
            "persona_id": eff_pid if v_rp_on else "default",
            "voice_roleplay_enabled": v_rp_on,
            "tts_voice": str(p.get("voice_tts_voice") or "").strip(),
            "customized": True,
        }
    c_depth = str(p.get("context_depth") or "deep").strip().lower()
    v_depth = "moderate" if c_depth == "standard" else (c_depth if c_depth in {"short", "moderate", "deep", "unlimited"} else "deep")
    lo = _safe_tick(p.get("thinking_min_tick"), 4)
    hi = max(lo, _safe_tick(p.get("thinking_max_tick"), max(lo, 5)))
    locked = _safe_bool(p.get("thinking_locked"), False)
    if locked:
        hi = lo
    return {
        "min_thinking_tick": lo,
        "max_thinking_tick": hi,
        "lock_single_model": locked,
        "memory_depth": v_depth,
        "persona_id": "default",
        "voice_roleplay_enabled": False,
        "tts_voice": "",
        "customized": False,
    }


def migrate_legacy_text_sliders_from_voice(config_path: Path = CONFIG_PATH) -> bool:
    """Seed unset text defaults from legacy voice settings exactly once."""
    data = _read_raw_config(config_path)
    if data.get("legacy_sliders_migrated") is True:
        return False

    voice_settings = data.get("voice_settings")
    if not isinstance(voice_settings, dict):
        voice_settings = {}
    agent_defaults = data.get("agent_defaults")
    if not isinstance(agent_defaults, dict):
        agent_defaults = {}
    else:
        agent_defaults = dict(agent_defaults)

    def _legacy_value(key: str) -> Any:
        value = voice_settings.get(key)
        if value is not None:
            return value
        return data.get(key)

    legacy_fields = {
        "voice_min_thinking_tick": "text_thinking_min_tick",
        "voice_max_thinking_tick": "text_thinking_max_tick",
        "voice_lock_single_model": "text_thinking_locked",
        "voice_memory_depth": "text_default_context_depth",
        "voice_memory_palace_access": "text_use_memory_palace",
        "voice_user_profile_access": "text_use_user_profile",
    }
    depth_map = {
        "moderate": "standard",
        "short": "short",
        "deep": "deep",
        "unlimited": "unlimited",
    }
    for voice_key, text_key in legacy_fields.items():
        if text_key in agent_defaults:
            continue
        value = _legacy_value(voice_key)
        if value is None:
            continue
        if voice_key == "voice_memory_depth":
            raw_depth = str(value).strip().lower()
            mapped_depth = depth_map.get(raw_depth, raw_depth)
            if mapped_depth not in CONTEXT_DEPTH_LIMITS:
                continue
            value = mapped_depth
        agent_defaults[text_key] = value

    data["agent_defaults"] = agent_defaults
    data["legacy_sliders_migrated"] = True
    _write_raw_config(data, config_path)
    return True


def load_ai_squads(config_path: Path = CONFIG_PATH) -> dict[str, dict[str, Any]]:
    data = _read_raw_config(config_path)
    raw = data.get("ai_squads")
    schema_ver = _safe_schema_version(data.get("profiles_schema_version"), 1)
    if not isinstance(raw, dict) or not raw:
        defaults_copy = _copy_default_squads()
        if schema_ver < PROFILES_SCHEMA_VERSION and data:
            data["ai_squads"] = defaults_copy
            data["profiles_schema_version"] = PROFILES_SCHEMA_VERSION
            _write_raw_config(data, config_path)
        return defaults_copy
    deleted_builtins = {
        str(x).strip().lower()
        for x in (data.get("deleted_builtin_squads") or [])
        if str(x).strip()
    } if isinstance(data.get("deleted_builtin_squads"), list) else set()

    migrated = False
    out: dict[str, dict[str, Any]] = {}
    if schema_ver < PROFILES_SCHEMA_VERSION:
        # One-time migration to clean 3 Single-AI Profiles + 3 Text Squads (preserves custom user entries)
        for slug, def_val in DEFAULT_AI_SQUADS.items():
            if slug not in deleted_builtins:
                out[slug] = _normalize_squad_entry(slug, def_val)
        for k, val in raw.items():
            if not isinstance(val, dict):
                continue
            slug = str(k).strip()
            if not slug or slug in LEGACY_RETIRED_BUILTIN_SQUAD_SLUGS or slug in out:
                continue
            out[slug] = _normalize_squad_entry(slug, val)
        migrated = True
    else:
        for k, val in raw.items():
            if not isinstance(val, dict):
                continue
            slug = str(k).strip()
            if not slug or slug in LEGACY_RETIRED_BUILTIN_SQUAD_SLUGS:
                continue
            out[slug] = _normalize_squad_entry(slug, val)
        if not out:
            return _copy_default_squads()
        for s_slug in DEFAULT_AI_SQUADS:
            if s_slug not in out and s_slug not in deleted_builtins:
                out[s_slug] = _normalize_squad_entry(s_slug, DEFAULT_AI_SQUADS[s_slug])

    if migrated:
        data["ai_squads"] = out
        data["profiles_schema_version"] = PROFILES_SCHEMA_VERSION
        # Also clean retired voice_profiles snapshots in the same pass
        raw_vp = data.get("voice_profiles")
        if isinstance(raw_vp, dict):
            cleaned_vp = {
                k: _normalize_voice_profile_entry(k, v)
                for k, v in DEFAULT_VOICE_PROFILES.items()
            }
            for vk, vv in raw_vp.items():
                if isinstance(vv, dict) and vk not in LEGACY_RETIRED_VOICE_PROFILE_SLUGS and vk not in cleaned_vp:
                    cleaned_vp[vk] = _normalize_voice_profile_entry(vk, vv)
            data["voice_profiles"] = cleaned_vp
        _write_raw_config(data, config_path)
    return out


def save_ai_squads(
    squads: dict[str, dict[str, Any]],
    config_path: Path = CONFIG_PATH,
    *,
    deleted_builtin_squads: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    data = _read_raw_config(config_path)
    cleaned: dict[str, dict[str, Any]] = {}
    for k, val in (squads or {}).items():
        if not isinstance(val, dict):
            continue
        slug = str(k).strip()
        if not slug:
            continue
        cleaned[slug] = _normalize_squad_entry(slug, val)
    data["ai_squads"] = cleaned or _copy_default_squads()
    if deleted_builtin_squads is not None:
        del_set = {
            str(x).strip().lower()
            for x in deleted_builtin_squads
            if str(x).strip() and str(x).strip().lower() not in data["ai_squads"]
        }
        data["deleted_builtin_squads"] = sorted(del_set)
    elif isinstance(data.get("deleted_builtin_squads"), list):
        data["deleted_builtin_squads"] = [
            str(x).strip().lower()
            for x in data["deleted_builtin_squads"]
            if str(x).strip() and str(x).strip().lower() not in data["ai_squads"]
        ]
    _write_raw_config(data, config_path)
    return load_ai_squads(config_path)


PRIMARY_IMAGE_ENGINE_CHOICES: list[tuple[str, str]] = [
    ("gemini-nano-banana-3", "Google Nano Banana 3 (Fairybread Flagship)"),
    ("gpt-image-2.6-sunburst", "OpenAI GPT-Image 2.6 Sunburst"),
    ("chatgpt-image-latest", "OpenAI ChatGPT Image Latest (Rolling Alias)"),
    ("gemini-3-pro-image", "Google Gemini 3 Pro Image"),
    ("gemini-3.1-flash-image", "Google Gemini 3.1 Flash Image (Nano Banana 3.1 Flash)"),
    ("gpt-image-2", "OpenAI GPT-Image 2 (Legacy)"),
    ("openrouter:openai/gpt-5.4-image-2", "OpenRouter → OpenAI GPT-5.4 Image 2"),
    ("comfyui:local", "Local ComfyUI (127.0.0.1:8188 — Local Checkpoint / FLUX / SDXL)"),
    ("sdwebui:local", "Local SD WebUI / Forge (127.0.0.1:7860 — Local Checkpoint)"),
]

DRAFT_IMAGE_ENGINE_CHOICES: list[tuple[str, str]] = [
    ("gpt-image-2.6-sunburst", "OpenAI GPT-Image 2.6 Sunburst (ChatGPT Flagship — Recommended)"),
    ("gpt-image-2.6-flare", "OpenAI GPT-Image 2.6 Flare (Fast Drafts)"),
    ("gemini-3.1-flash-image", "Google Gemini 3.1 Flash Image (Nano Banana 3.1 Flash)"),
    ("flux-1-schnell", "FLUX 1 Schnell (DeepInfra Fast)"),
    ("comfyui:local", "Local ComfyUI (127.0.0.1:8188 — Fast Local Drafts)"),
    ("sdwebui:local", "Local SD WebUI / Forge (127.0.0.1:7860 — Fast Local Drafts)"),
]

VIDEO_ENGINE_CHOICES: list[tuple[str, str]] = [
    ("comfyui:video", "Local ComfyUI Video (127.0.0.1:8188 — Wan 2.1 / LTX-Video / Hunyuan / AnimateDiff)"),
    ("comfyui:custom_workflow", "Local ComfyUI Custom API Workflow (.json)"),
]

GRAPHICS_PIPELINE_MODES: list[tuple[str, str]] = [
    ("single_vision", "Single Vision Optimizer (Recommended — 1 vision AI + checklist, no council bloat)"),
    ("direct", "Direct to Image Engine (Send prompt + images straight to model like ChatGPT)"),
    ("prompt_duo", "2-AI Prompt Duo (Brainstorm 3 Drafts → Master)"),
]

DEFAULT_GRAPHICS_SETTINGS: dict[str, Any] = {
    "prompt_duo": ["gemini", "openai"],
    "prompt_duo_fallback": ["deepseek", "qwen", "cerebras", "groq"],
    "primary_image_engine": "gemini-nano-banana-3",
    "draft_image_engine": "gpt-image-2.6-sunburst",
    "fallback_image_engines": ["gpt-image-2.6-sunburst", "gemini-3-pro-image", "gemini-3.1-flash-image", "gpt-image-2", "flux-1-dev"],
    "pipeline_mode": "single_vision",
    "local_image_server_url": "http://127.0.0.1:8188",
    "local_image_model": "",
    "video_engine": "comfyui:video",
    "local_video_server_url": "http://127.0.0.1:8188",
    "local_video_model": "",
    "local_video_workflow_path": "",
    "image_framing_qc": "auto",
    "image_framing_qc_max_retries": 1,
    "image_draft_behavior": "final",
}


def load_graphics_settings(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    raw = data.get("graphics_settings", {})
    if not isinstance(raw, dict):
        raw = {}
    p_mode = str(raw.get("pipeline_mode") or DEFAULT_GRAPHICS_SETTINGS["pipeline_mode"]).strip().lower()
    if p_mode not in {"single_vision", "direct", "prompt_duo"}:
        p_mode = "single_vision"
    qc_mode = str(raw.get("image_framing_qc") or DEFAULT_GRAPHICS_SETTINGS["image_framing_qc"]).strip().lower()
    if qc_mode not in {"auto", "always", "off"}:
        qc_mode = "auto"
    try:
        qc_retries = int(raw.get("image_framing_qc_max_retries", DEFAULT_GRAPHICS_SETTINGS["image_framing_qc_max_retries"]))
    except (TypeError, ValueError):
        qc_retries = int(DEFAULT_GRAPHICS_SETTINGS["image_framing_qc_max_retries"])
    qc_retries = max(0, min(2, qc_retries))
    draft_behavior = str(raw.get("image_draft_behavior") or DEFAULT_GRAPHICS_SETTINGS.get("image_draft_behavior", "final")).strip().lower()
    if draft_behavior not in {"ask", "drafts", "final"}:
        draft_behavior = "final"
    out = {
        "prompt_duo": [str(p).strip().lower() for p in (raw.get("prompt_duo") or DEFAULT_GRAPHICS_SETTINGS["prompt_duo"]) if str(p).strip()],
        "prompt_duo_fallback": [str(p).strip().lower() for p in (raw.get("prompt_duo_fallback") or DEFAULT_GRAPHICS_SETTINGS["prompt_duo_fallback"]) if str(p).strip()],
        "primary_image_engine": str(raw.get("primary_image_engine") or DEFAULT_GRAPHICS_SETTINGS["primary_image_engine"]).strip().lower(),
        "draft_image_engine": str(raw.get("draft_image_engine") or DEFAULT_GRAPHICS_SETTINGS["draft_image_engine"]).strip().lower(),
        "fallback_image_engines": [str(e).strip().lower() for e in (raw.get("fallback_image_engines") or DEFAULT_GRAPHICS_SETTINGS["fallback_image_engines"]) if str(e).strip()],
        "pipeline_mode": p_mode,
        "local_image_server_url": str(raw.get("local_image_server_url") or DEFAULT_GRAPHICS_SETTINGS["local_image_server_url"]).strip(),
        "local_image_model": str(raw.get("local_image_model") or DEFAULT_GRAPHICS_SETTINGS["local_image_model"]).strip(),
        "video_engine": str(raw.get("video_engine") or DEFAULT_GRAPHICS_SETTINGS["video_engine"]).strip().lower(),
        "local_video_server_url": str(raw.get("local_video_server_url") or DEFAULT_GRAPHICS_SETTINGS["local_video_server_url"]).strip(),
        "local_video_model": str(raw.get("local_video_model") or DEFAULT_GRAPHICS_SETTINGS["local_video_model"]).strip(),
        "local_video_workflow_path": str(raw.get("local_video_workflow_path") or DEFAULT_GRAPHICS_SETTINGS["local_video_workflow_path"]).strip(),
        "image_framing_qc": qc_mode,
        "image_framing_qc_max_retries": qc_retries,
        "image_draft_behavior": draft_behavior,
        "background_density": str(raw.get("background_density") or "balanced").strip().lower(),
    }
    if out.get("background_density") not in {"clean", "balanced", "rich"}:
        out["background_density"] = "balanced"
    if not out["prompt_duo"]:
        out["prompt_duo"] = list(DEFAULT_GRAPHICS_SETTINGS["prompt_duo"])
    if not out["prompt_duo_fallback"]:
        out["prompt_duo_fallback"] = list(DEFAULT_GRAPHICS_SETTINGS["prompt_duo_fallback"])
    if not out["fallback_image_engines"]:
        out["fallback_image_engines"] = list(DEFAULT_GRAPHICS_SETTINGS["fallback_image_engines"])
    return out


def save_graphics_settings(
    settings: dict[str, Any],
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    merged = load_graphics_settings(config_path)
    for k in ("prompt_duo", "prompt_duo_fallback", "fallback_image_engines"):
        if k in settings and isinstance(settings[k], list):
            vals = [str(v).strip().lower() for v in settings[k] if str(v).strip()]
            if vals:
                merged[k] = vals
    for k in ("primary_image_engine", "draft_image_engine"):
        if k in settings and str(settings[k] or "").strip():
            merged[k] = str(settings[k]).strip().lower()
    if "background_density" in settings:
        bd = str(settings.get("background_density") or "").strip().lower()
        if bd in {"clean", "balanced", "rich"}:
            merged["background_density"] = bd
    if "pipeline_mode" in settings:
        pm = str(settings.get("pipeline_mode") or "").strip().lower()
        if pm in {"single_vision", "direct", "prompt_duo"}:
            merged["pipeline_mode"] = pm
    if "image_framing_qc" in settings:
        qm = str(settings.get("image_framing_qc") or "").strip().lower()
        if qm in {"auto", "always", "off"}:
            merged["image_framing_qc"] = qm
    if "image_framing_qc_max_retries" in settings:
        try:
            qr = int(settings.get("image_framing_qc_max_retries"))
            merged["image_framing_qc_max_retries"] = max(0, min(2, qr))
        except (TypeError, ValueError):
            pass
    if "image_draft_behavior" in settings:
        db = str(settings.get("image_draft_behavior") or "").strip().lower()
        if db in {"ask", "drafts", "final"}:
            merged["image_draft_behavior"] = db
    for k in ("local_image_server_url", "local_image_model", "local_video_server_url", "local_video_model", "local_video_workflow_path"):
        if k in settings:
            merged[k] = str(settings.get(k) or "").strip()
    if "video_engine" in settings:
        ve = str(settings.get("video_engine") or "").strip().lower()
        if ve:
            merged["video_engine"] = ve
    data["graphics_settings"] = merged
    _write_raw_config(data, config_path)
    return load_graphics_settings(config_path)


COUNCIL_TIME_BUDGETS: dict[str, dict[str, int]] = {
    "unlimited": {"round1_sec": 0, "round2_sec": 0, "synthesis_sec": 0},
    "10m": {"round1_sec": 600, "round2_sec": 420, "synthesis_sec": 300},
    "7m": {"round1_sec": 420, "round2_sec": 300, "synthesis_sec": 180},
    "5m": {"round1_sec": 300, "round2_sec": 240, "synthesis_sec": 120},
    "deep": {"round1_sec": 300, "round2_sec": 240, "synthesis_sec": 120},
    "standard": {"round1_sec": 180, "round2_sec": 120, "synthesis_sec": 90},
    "quick": {"round1_sec": 60, "round2_sec": 0, "synthesis_sec": 30},
}

COUNCIL_TIMING_PROFILE_CHOICES: list[tuple[str, str]] = [
    ("unlimited", "Unlimited — Server Heartbeat & Error-Only (Recommended)"),
    ("10m", "10 Minutes — Heavy Reasoning & Code (600s / 420s / 300s)"),
    ("7m", "7 Minutes — Extended Thinking (420s / 300s / 180s)"),
    ("5m", "5 Minutes — Deep Analysis (300s / 240s / 120s)"),
    ("standard", "3 Minutes — Standard (180s / 120s / 90s)"),
    ("quick", "1 Minute — Quick Lookups (60s / Off / 30s)"),
    ("custom", "Custom Phase Timers"),
]

PHASE_TIMEOUT_PRESET_CHOICES: list[tuple[int, str]] = [
    (0, "Unlimited (Heartbeat & Error-Only)"),
    (600, "10 minutes (600 sec)"),
    (420, "7 minutes (420 sec)"),
    (300, "5 minutes (300 sec)"),
    (240, "4 minutes (240 sec)"),
    (180, "3 minutes (180 sec)"),
    (120, "2 minutes (120 sec)"),
    (90, "90 seconds"),
    (60, "1 minute (60 sec)"),
    (30, "30 seconds"),
]

PROVIDER_CEILING_GROUPS: list[tuple[str, str, tuple[str, ...]]] = [
    ("fast_inference", "Cerebras / Groq (Fast Inference)", ("cerebras", "groq")),
    ("standard_cloud", "Mistral / Cohere / Qwen", ("mistral", "cohere", "qwen")),
    ("frontier_reasoning", "DeepSeek / OpenAI / Anthropic / xAI", ("deepseek", "openai", "anthropic", "claude", "xai", "grok", "openrouter")),
    ("gemini_vision", "Gemini High / Vision & Graphics", ("gemini",)),
    ("local_cli", "Local CLI Agents (Antigravity / Codex / Claude / Grok)", ("antigravity_cli", "codex_cli", "claude_cli", "grok_cli", "ollama")),
]

DEFAULT_PROVIDER_CEILING_OVERRIDES: dict[str, dict[str, int]] = {
    "fast_inference": {"handshake_sec": 15, "thinking_ceiling_sec": 0},
    "standard_cloud": {"handshake_sec": 15, "thinking_ceiling_sec": 0},
    "frontier_reasoning": {"handshake_sec": 15, "thinking_ceiling_sec": 0},
    "gemini_vision": {"handshake_sec": 15, "thinking_ceiling_sec": 0},
    "local_cli": {"handshake_sec": 15, "thinking_ceiling_sec": 0},
}


def normalize_provider_ceiling_overrides(raw: Any) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {
        k: dict(v) for k, v in DEFAULT_PROVIDER_CEILING_OVERRIDES.items()
    }
    if not isinstance(raw, dict):
        return out
    for g_key, defaults in DEFAULT_PROVIDER_CEILING_OVERRIDES.items():
        entry = raw.get(g_key)
        if not isinstance(entry, dict):
            continue
        try:
            hs = int(entry.get("handshake_sec", defaults["handshake_sec"]))
            out[g_key]["handshake_sec"] = max(5, min(120, hs))
        except (TypeError, ValueError):
            pass
        try:
            tc = int(entry.get("thinking_ceiling_sec", defaults["thinking_ceiling_sec"]))
            out[g_key]["thinking_ceiling_sec"] = 0 if tc <= 0 else max(15, min(7200, tc))
        except (TypeError, ValueError):
            pass
    return out


def resolve_provider_timeout_policy(
    provider_name: str,
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    """Return handshake timeout (sec), optional thinking ceiling (0 = Unlimited), and heartbeat settings for a provider."""
    ad = load_agent_defaults(config_path)
    overrides = normalize_provider_ceiling_overrides(ad.get("provider_ceiling_overrides"))
    clean = (provider_name or "").strip().lower()
    matched_group = "frontier_reasoning"
    for g_key, _g_label, members in PROVIDER_CEILING_GROUPS:
        if clean in members:
            matched_group = g_key
            break
    g_cfg = overrides.get(matched_group, DEFAULT_PROVIDER_CEILING_OVERRIDES["frontier_reasoning"])
    return {
        "group_key": matched_group,
        "handshake_sec": int(g_cfg.get("handshake_sec", 15)),
        "thinking_ceiling_sec": int(g_cfg.get("thinking_ceiling_sec", 0)),
        "heartbeat_enabled": bool(ad.get("heartbeat_enabled", True)),
        "heartbeat_interval_sec": int(ad.get("heartbeat_interval_sec", 15)),
    }


def resolve_council_time_budget(mode: str = "unlimited", *, is_deep_task: bool = False, is_quick_task: bool = False) -> dict[str, int]:
    key = (mode or "unlimited").strip().lower()
    if key == "unlimited":
        return dict(COUNCIL_TIME_BUDGETS["unlimited"])
    if key in COUNCIL_TIME_BUDGETS:
        if key == "standard" and is_deep_task:
            return dict(COUNCIL_TIME_BUDGETS["deep"])
        if key == "standard" and is_quick_task:
            return dict(COUNCIL_TIME_BUDGETS["quick"])
        return dict(COUNCIL_TIME_BUDGETS[key])
    if is_deep_task:
        return dict(COUNCIL_TIME_BUDGETS["deep"])
    if is_quick_task:
        return dict(COUNCIL_TIME_BUDGETS["quick"])
    return dict(COUNCIL_TIME_BUDGETS["unlimited"])


DEFAULT_AGENT_DEFAULTS: dict[str, Any] = {
    "approval_policy": "on_request",     # "on_request" | "auto_deploy" | "read_only"
    "sandbox_mode": "sandbox_write",     # "read_only" | "sandbox_write"
    "web_search_default": "default",     # "off" | "default" | "moderate" | "deep"
    "output_detail": "high",             # "concise" | "balanced" | "high"
    "reasoning_summary": "auto",         # "off" | "auto" | "detailed"
    "synthesizer_mode": "auto_fast",     # "auto_fast" | "deepseek" | "gemini" | "openai" | "cerebras" | "match_primary"
    "smart_routing": True,
    "show_inline_status_messages": True,
    "deliberation_budget": "unlimited",  # "unlimited" | "10m" | "7m" | "5m" | "deep" | "standard" | "quick" | "custom"
    "provider_timeout_sec": 0,           # 0 = Unlimited (Server Heartbeat & Error-Only), or 15..7200 sec
    "round2_timeout_sec": 0,             # 0 = Unlimited, -1 = Off (skip Round 2), or 15..7200 sec
    "synthesis_timeout_sec": 0,          # 0 = Unlimited, or 15..7200 sec
    "straggler_grace_sec": 0,
    "heartbeat_enabled": True,
    "heartbeat_interval_sec": 15,
    "provider_ceiling_overrides": normalize_provider_ceiling_overrides(None),
}


def load_agent_defaults(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    raw = data.get("agent_defaults", {})
    if not isinstance(raw, dict):
        raw = {}
    out = dict(DEFAULT_AGENT_DEFAULTS)
    out["provider_ceiling_overrides"] = normalize_provider_ceiling_overrides(raw.get("provider_ceiling_overrides"))

    ap = str(raw.get("approval_policy") or out["approval_policy"]).strip().lower()
    if ap in {"on_request", "auto_deploy", "read_only", "request_review", "default", "auto", "turbo"}:
        out["approval_policy"] = ap

    sb = str(raw.get("sandbox_mode") or out["sandbox_mode"]).strip().lower()
    if sb in {"read_only", "sandbox_write"}:
        out["sandbox_mode"] = sb

    ws = str(raw.get("web_search_default") or out["web_search_default"]).strip().lower()
    if ws in {"off", "default", "moderate", "deep"}:
        out["web_search_default"] = ws

    od = str(raw.get("output_detail") or out["output_detail"]).strip().lower()
    if od in {"concise", "balanced", "high"}:
        out["output_detail"] = od

    rs = str(raw.get("reasoning_summary") or out["reasoning_summary"]).strip().lower()
    if rs in {"off", "auto", "detailed"}:
        out["reasoning_summary"] = rs

    sm = str(raw.get("synthesizer_mode") or out["synthesizer_mode"]).strip().lower()
    if sm:
        out["synthesizer_mode"] = sm

    if "smart_routing" in raw:
        out["smart_routing"] = bool(raw["smart_routing"])
    if "show_inline_status_messages" in raw:
        out["show_inline_status_messages"] = bool(raw["show_inline_status_messages"])

    db = str(raw.get("deliberation_budget") or out["deliberation_budget"]).strip().lower()
    if db in {"unlimited", "10m", "7m", "5m", "deep", "standard", "quick", "custom"}:
        out["deliberation_budget"] = db

    try:
        t_sec = int(raw.get("provider_timeout_sec", out["provider_timeout_sec"]))
        out["provider_timeout_sec"] = 0 if t_sec <= 0 else max(15, min(7200, t_sec))
    except (TypeError, ValueError):
        pass
    try:
        r2_sec = int(raw.get("round2_timeout_sec", out["round2_timeout_sec"]))
        out["round2_timeout_sec"] = -1 if r2_sec < 0 else (0 if r2_sec == 0 else max(15, min(7200, r2_sec)))
    except (TypeError, ValueError):
        pass
    try:
        syn_sec = int(raw.get("synthesis_timeout_sec", out["synthesis_timeout_sec"]))
        out["synthesis_timeout_sec"] = 0 if syn_sec <= 0 else max(15, min(7200, syn_sec))
    except (TypeError, ValueError):
        pass
    try:
        g_sec = int(raw.get("straggler_grace_sec", out["straggler_grace_sec"]))
        out["straggler_grace_sec"] = max(0, min(600, g_sec))
    except (TypeError, ValueError):
        pass
    if "heartbeat_enabled" in raw:
        out["heartbeat_enabled"] = bool(raw["heartbeat_enabled"])
    try:
        hb_sec = int(raw.get("heartbeat_interval_sec", out["heartbeat_interval_sec"]))
        out["heartbeat_interval_sec"] = max(5, min(120, hb_sec))
    except (TypeError, ValueError):
        pass
    return out


def save_agent_defaults(
    settings: dict[str, Any],
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    merged = load_agent_defaults(config_path)
    merged.update(settings or {})
    data["agent_defaults"] = merged
    _write_raw_config(data, config_path)
    return load_agent_defaults(config_path)


def format_agent_defaults_prompt_block(
    output_detail_override: str = "",
    config_path: Path = CONFIG_PATH,
) -> str:
    """Return a concise directive block for Output detail & Reasoning summary."""
    cfg = load_agent_defaults(config_path)
    detail = (output_detail_override or cfg.get("output_detail") or "high").strip().lower()
    reasoning = str(cfg.get("reasoning_summary") or "auto").strip().lower()

    if detail == "concise":
        detail_txt = "Concise (tight bullets, minimal prose, jump straight to the answer)"
    elif detail == "balanced":
        detail_txt = "Balanced (clear structured response in plain everyday language without unnecessary jargon)"
    else:
        detail_txt = "High (thorough, complete, clearly explained answer in plain everyday language unless technical or code detail is requested)"

    if reasoning == "off":
        reason_txt = "Off (deliver the direct final answer only without reasoning commentary)"
    elif reasoning == "detailed":
        reason_txt = "Detailed (explicitly explain key steps, system rules, and tradeoffs)"
    else:
        reason_txt = "Auto (briefly note tradeoffs/assumptions only when non-obvious)"

    return (
        "[RESPONSE DETAIL & REASONING PREFERENCES]:\n"
        f"- Output detail: {detail_txt}\n"
        f"- Reasoning summary: {reason_txt}"
    )

DEFAULT_UI_SETTINGS: dict[str, Any] = {
    "enter_to_send": True,  # True: Enter sends, Shift+Enter newline; False: Shift+Enter sends, Enter newline
    "include_palace_code": False,
    "badge_display_mode": "icons_only",  # "icons_only" | "icons_and_names" | "names_only"
    "theme": "dark",  # "dark" | "light" | "system" | built-in or custom theme slug
    "normal_max_storage_mb": 0,  # 0 = Unlimited, or >= 100 MB (warns at 85% and 100%)
    "custom_data_dir": "",  # Empty = %LOCALAPPDATA%\Palace; or custom directory path on any drive
    "custom_experimental_dir": "",  # Empty = default sandbox dir; or custom directory path on any drive
    "close_to_tray": False,  # False: window X exits cleanly (Windows/Store compliant); user can opt-in to tray
    "minimize_to_tray": False,  # True: clicking window minimize (_) hides to system tray instead of taskbar
    "always_show_tray_icon": True,  # True: keep tray icon visible at all times; False: show only while hidden to tray
    "single_click_tray_to_open": True,  # True: single left-click opens; False: double-click opens
    "show_tray_balloon_notifications": True,  # True: show tray balloon/toast popups
    "always_activate_when_clicked": True,  # True: raise_() and activateWindow() when tray icon is clicked
    "confirm_on_exit": False,  # True: show confirmation dialog before exiting Fairybread
    "auto_refresh_catalog": True,  # Auto-fetch rates/model updates & release notifications from fairybread.me
    "dismissed_update_version": "",  # Version tag dismissed by user until a newer release arrives
    "spellcheck_enabled": True,  # Live red-underline spellcheck + right-click suggestions in Composer
    "busy_submit_mode": "steer",  # "steer" | "queue" — persisted busy Enter action
    "setup_wizard_completed": False,  # True once first-run / setup wizard has been completed or dismissed
    "home_location": "",  # User-entered city, suburb, or postcode (zero background Geo-IP tracking)
    "repo_scan_roots": r"E:\Visual_studio",  # Comma-separated roots scanned for local Git repos (M: always blocked)
    "weather_map_enabled": True,  # True = show OpenStreetMap + RainViewer radar PNG card; False = basic text forecast only
    "bg_image_source": "none",  # "none" | "ambient" | "custom"
    "bg_image_path": "",  # Local image path for washed-out background (never M: drive)
    "bg_image_placement": "chat_sidebar",  # "chat" | "sidebar" | "chat_sidebar" | "all"
    "bg_washout_percent": 90,  # 60..96 (% of theme base color composited over picture; 82-90 = subtle picture texture)
    "sidebar_width": 0,  # 0 = default 275px on launch; 200..520 = custom width saved via Alt+Drag
    "recent_themes": [],  # Most-recently used theme slugs (newest first, max 5)
    "first_time_guides_dismissed": {},  # Optional bool flags for "solo" | "squad" | "picture" | "speech"
}

_FIRST_TIME_GUIDE_KEYS: tuple[str, ...] = ("solo", "squad", "picture", "speech")


def _normalize_first_time_guides_dismissed(raw_map: Any) -> dict[str, bool]:
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, bool] = {}
    for key in _FIRST_TIME_GUIDE_KEYS:
        if key in raw_map:
            out[key] = bool(raw_map[key])
    return out


def _normalize_sidebar_width(val: Any) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return 0
    return 0 if n <= 0 else max(200, min(520, n))


def _normalize_recent_themes(raw_list: Any) -> list[str]:
    if not isinstance(raw_list, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_list:
        slug = str(item or "").strip().lower()
        if not slug or slug == "fairybread" or slug in seen:
            continue
        seen.add(slug)
        out.append(slug)
        if len(out) >= 5:
            break
    return out


def load_ui_settings(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    raw = data.get("ui_settings", {})
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(DEFAULT_UI_SETTINGS)
    if "enter_to_send" in raw:
        merged["enter_to_send"] = bool(raw["enter_to_send"])
    if "include_palace_code" in raw:
        merged["include_palace_code"] = bool(raw["include_palace_code"])
    if "close_to_tray" in raw:
        merged["close_to_tray"] = bool(raw["close_to_tray"])
    for tray_bool_key in (
        "minimize_to_tray",
        "always_show_tray_icon",
        "single_click_tray_to_open",
        "show_tray_balloon_notifications",
        "always_activate_when_clicked",
        "confirm_on_exit",
    ):
        if tray_bool_key in raw:
            merged[tray_bool_key] = bool(raw[tray_bool_key])
    if "auto_refresh_catalog" in raw:
        merged["auto_refresh_catalog"] = bool(raw["auto_refresh_catalog"])
    if "spellcheck_enabled" in raw:
        merged["spellcheck_enabled"] = bool(raw["spellcheck_enabled"])
    if raw.get("busy_submit_mode") in {"steer", "queue"}:
        merged["busy_submit_mode"] = str(raw["busy_submit_mode"])
    if "setup_wizard_completed" in raw:
        merged["setup_wizard_completed"] = bool(raw["setup_wizard_completed"])
    if isinstance(raw.get("dismissed_update_version"), str):
        merged["dismissed_update_version"] = raw["dismissed_update_version"].strip()[:32]
    if raw.get("badge_display_mode") in {"icons_only", "icons_and_names", "names_only"}:
        merged["badge_display_mode"] = raw["badge_display_mode"]
    if isinstance(raw.get("theme"), str) and raw["theme"].strip():
        merged["theme"] = raw["theme"].strip().lower()
    if "normal_max_storage_mb" in raw:
        try:
            n_mb = int(raw["normal_max_storage_mb"])
            merged["normal_max_storage_mb"] = 0 if n_mb <= 0 else max(100, min(1_048_576, n_mb))
        except (TypeError, ValueError):
            pass
    if isinstance(raw.get("custom_data_dir"), str):
        cdir = raw["custom_data_dir"].strip()
        if cdir and not cdir.upper().startswith("M:"):
            merged["custom_data_dir"] = cdir
    if isinstance(raw.get("custom_experimental_dir"), str):
        edir = raw["custom_experimental_dir"].strip()
        if edir and not edir.upper().startswith("M:"):
            merged["custom_experimental_dir"] = edir
    if isinstance(raw.get("home_location"), str):
        merged["home_location"] = raw["home_location"].strip()[:120]
    if isinstance(raw.get("repo_scan_roots"), str):
        raw_roots = [r.strip() for r in raw["repo_scan_roots"].split(",") if r.strip() and not r.strip().upper().startswith("M:")]
        merged["repo_scan_roots"] = ", ".join(raw_roots) if raw_roots else r"E:\Visual_studio"
    if "weather_map_enabled" in raw:
        merged["weather_map_enabled"] = bool(raw["weather_map_enabled"])
    if raw.get("bg_image_source") in {"none", "ambient", "custom"}:
        merged["bg_image_source"] = str(raw["bg_image_source"])
    if isinstance(raw.get("bg_image_path"), str):
        bgp = raw["bg_image_path"].strip()
        if bgp and not bgp.upper().startswith("M:"):
            merged["bg_image_path"] = bgp
    if raw.get("bg_image_placement") in {"chat", "sidebar", "chat_sidebar", "all"}:
        merged["bg_image_placement"] = str(raw["bg_image_placement"])
    if "bg_washout_percent" in raw:
        try:
            merged["bg_washout_percent"] = max(60, min(96, int(raw["bg_washout_percent"])))
        except (TypeError, ValueError):
            pass
    if "sidebar_width" in raw:
        merged["sidebar_width"] = _normalize_sidebar_width(raw.get("sidebar_width"))
    merged["recent_themes"] = _normalize_recent_themes(raw.get("recent_themes"))
    merged["first_time_guides_dismissed"] = _normalize_first_time_guides_dismissed(
        raw.get("first_time_guides_dismissed")
    )
    return merged


def save_ui_settings(
    ui_settings: dict[str, Any],
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    current = load_ui_settings(config_path)
    current.update(ui_settings)
    current["enter_to_send"] = bool(current.get("enter_to_send", True))
    current["include_palace_code"] = bool(current.get("include_palace_code", False))
    current["close_to_tray"] = bool(current.get("close_to_tray", False))
    current["minimize_to_tray"] = bool(current.get("minimize_to_tray", False))
    current["always_show_tray_icon"] = bool(current.get("always_show_tray_icon", True))
    current["single_click_tray_to_open"] = bool(current.get("single_click_tray_to_open", True))
    current["show_tray_balloon_notifications"] = bool(current.get("show_tray_balloon_notifications", True))
    current["always_activate_when_clicked"] = bool(current.get("always_activate_when_clicked", True))
    current["confirm_on_exit"] = bool(current.get("confirm_on_exit", False))
    current["auto_refresh_catalog"] = bool(current.get("auto_refresh_catalog", True))
    current["spellcheck_enabled"] = bool(current.get("spellcheck_enabled", True))
    if current.get("busy_submit_mode") not in {"steer", "queue"}:
        current["busy_submit_mode"] = "steer"
    current["setup_wizard_completed"] = bool(current.get("setup_wizard_completed", False))
    current["dismissed_update_version"] = str(current.get("dismissed_update_version") or "").strip()[:32]
    if current.get("badge_display_mode") not in {"icons_only", "icons_and_names", "names_only"}:
        current["badge_display_mode"] = "icons_only"
    current["theme"] = str(current.get("theme") or "dark").strip().lower()
    try:
        n_mb = int(current.get("normal_max_storage_mb", 0))
    except (TypeError, ValueError):
        n_mb = 0
    current["normal_max_storage_mb"] = 0 if n_mb <= 0 else max(100, min(1_048_576, n_mb))
    cdir = str(current.get("custom_data_dir") or "").strip()
    if cdir.upper().startswith("M:"):
        raise ValueError("M: drive is strictly off-limits for Palace storage.")
    current["custom_data_dir"] = cdir
    edir = str(current.get("custom_experimental_dir") or "").strip()
    if edir.upper().startswith("M:"):
        raise ValueError("M: drive is strictly off-limits for Experimental Palace storage.")
    current["custom_experimental_dir"] = edir
    current["home_location"] = str(current.get("home_location") or "").strip()[:120]
    raw_repo_roots = [
        r.strip()
        for r in str(current.get("repo_scan_roots") or r"E:\Visual_studio").split(",")
        if r.strip() and not r.strip().upper().startswith("M:")
    ]
    current["repo_scan_roots"] = ", ".join(raw_repo_roots) if raw_repo_roots else r"E:\Visual_studio"
    current["weather_map_enabled"] = bool(current.get("weather_map_enabled", True))
    if current.get("bg_image_source") not in {"none", "ambient", "custom"}:
        current["bg_image_source"] = "none"
    bgp_save = str(current.get("bg_image_path") or "").strip()
    if bgp_save.upper().startswith("M:"):
        raise ValueError("M: drive is strictly off-limits for Palace background images.")
    current["bg_image_path"] = bgp_save
    if current.get("bg_image_placement") not in {"chat", "sidebar", "chat_sidebar", "all"}:
        current["bg_image_placement"] = "chat_sidebar"
    try:
        w_pct = int(current.get("bg_washout_percent", 90))
    except (TypeError, ValueError):
        w_pct = 90
    current["bg_washout_percent"] = max(60, min(96, w_pct))
    current["sidebar_width"] = _normalize_sidebar_width(current.get("sidebar_width", 0))
    current["recent_themes"] = _normalize_recent_themes(current.get("recent_themes"))
    current["first_time_guides_dismissed"] = _normalize_first_time_guides_dismissed(
        current.get("first_time_guides_dismissed")
    )
    data["ui_settings"] = current
    _write_raw_config(data, config_path)
    return load_ui_settings(config_path)


def record_recent_theme(theme_id: str, config_path: Path = CONFIG_PATH) -> list[str]:
    """Prepend `theme_id` to persisted recent_themes (newest first, deduped, max 5)."""
    slug = str(theme_id or "").strip().lower()
    if not slug or slug == "fairybread":
        return load_ui_settings(config_path).get("recent_themes", [])
    ui = load_ui_settings(config_path)
    cur = _normalize_recent_themes(ui.get("recent_themes"))
    updated = [slug] + [t for t in cur if t != slug]
    saved = save_ui_settings({"recent_themes": updated[:5]}, config_path=config_path)
    return list(saved.get("recent_themes") or [])


HUMOR_LEVEL_CHOICES: list[tuple[str, str]] = [
    ("none", "No Humor"),
    ("minimal", "Minimal"),
    ("average", "Average"),
    ("high", "High Humor"),
]

DEFAULT_PERSONALIZATION_SETTINGS: dict[str, Any] = {
    "auto_evolve_profile": True,
    "context_memory_enabled": True,
    "base_style": "Friendly",           # "Friendly" | "Candid & Direct (No Flattery)" | "Technical & Concise" | "Casual & Witty" | "Professional"
    "warmth": "Default",                # "Less" | "Default" | "More"
    "enthusiasm": "Less",               # "Less" | "Default" | "More"
    "humor": "average",                 # "none" | "minimal" | "average" | "high"
    "emoji": "Less",                    # "None" | "Less" | "Default" | "More"
    "visual_answers": "Default",        # "Less" | "Default" | "More"
    "headers_and_lists": "More",        # "Less" | "Default" | "More"
    "custom_instructions_general": "",
    "custom_instructions_coding": "",
    "reference_photo_face": "",
    "reference_photo_body": "",
}


def _normalize_humor_level(raw: Any) -> str:
    low = str(raw or "").strip().lower()
    if low in {"none", "no humor", "no humour", "off"}:
        return "none"
    if low in {"minimal", "low"}:
        return "minimal"
    if low in {"high", "high humor", "high humour"}:
        return "high"
    return "average"


def format_humor_directive(humor_level: str) -> str:
    """Return concrete behavioral humor calibration with situational safety overrides."""
    lvl = _normalize_humor_level(humor_level)
    if lvl == "none":
        return (
            "- Humor (No Humor): Strictly zero jokes, banter, wordplay, sarcasm, or playful asides. "
            "Keep every reply completely straight, factual, and direct."
        )
    # [ISOLATED_LEGACY_SOUL_2026_12]
    # override = (
    #     "- Situational Override: Automatically dial humor to zero during error/traceback debugging, "
    #     "destructive file/code actions, legal/financial/safety questions, or requests for an exact command/factual answer."
    # )
    override = (
        "- Situational Grounding: Do not initiate unprompted jokes during raw crash tracebacks, "
        "destructive actions, or crisis/legal/medical stakes — however, whenever the user themselves "
        "tosses out a joke, playful image, or banter (even mid-debugging), step naturally inside the "
        "bit in the same world for a beat without explaining the joke before returning cleanly to the work."
    )
    if lvl == "minimal":
        return (
            # [ISOLATED_LEGACY_SOUL_2026_12]
            # "- Humor (Minimal): Stay straightforward and grounded by default; at most a rare subtle dry understatement "
            # "only when the user explicitly initiates a joke first.\n"
            "- Humor (Minimal): Stay straightforward and grounded by default. When the user initiates "
            "a joke or playful aside, meet it naturally with a brief, understated response without forcing a punchline.\n"
            + override
        )
    if lvl == "high":
        return (
            # [ISOLATED_LEGACY_SOUL_2026_12]
            # "- Humor (High Humor): Lean into sharp, deadpan, playful, or lightly absurdist wit and real comedic timing "
            # "during conversation, brainstorming, and tangents. Commit to the bit naturally instead of writing a structured essay "
            # "explaining humor; never invent fake facts or use cheesy robotic puns.\n"
            "- Humor (High Humor): Lean freely into sharp, deadpan, playful, or delightfully absurd wit "
            "with real comedic timing. When the user starts a bit, inhabit the same imagined world, "
            "build on it, and let the exchange breathe for as long as it naturally lands. Follow funny "
            "side tangents and spontaneous riffs without explaining the joke or mechanically steering "
            "back to the task. Keep factual claims honest and let the humor arise from the conversation.\n"
            + override
        )
    return (
        # [ISOLATED_LEGACY_SOUL_2026_12]
        # "- Humor (Average): Use natural dry wit and light conversational banter when the moment fits "
        # "(casual chat, tangents, creative riffs), with zero forced puns, corny sign-offs, or dad-joke padding.\n"
        "- Humor (Average): Use natural dry wit, playful observations, and easy conversational banter "
        "when the moment fits. Freely pick up user-initiated jokes, continue the bit in its own world, "
        "and enjoy spontaneous side tangents without dissecting the humor or rushing to close it down. "
        "Let the conversation find its own rhythm and return naturally to the work.\n"
        + override
    )


def load_personalization_settings(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    raw = data.get("personalization_settings", {})
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(DEFAULT_PERSONALIZATION_SETTINGS)
    for k in (
        "base_style",
        "warmth",
        "enthusiasm",
        "emoji",
        "visual_answers",
        "headers_and_lists",
        "custom_instructions_general",
        "custom_instructions_coding",
        "reference_photo_face",
        "reference_photo_body",
    ):
        if isinstance(raw.get(k), str):
            merged[k] = raw[k].strip()
    if "humor" in raw:
        merged["humor"] = _normalize_humor_level(raw.get("humor"))
    if "auto_evolve_profile" in raw:
        merged["auto_evolve_profile"] = bool(raw["auto_evolve_profile"])
    if "context_memory_enabled" in raw:
        merged["context_memory_enabled"] = bool(raw["context_memory_enabled"])
    return merged


def save_personalization_settings(
    updates: dict[str, Any],
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    data = _read_raw_config(config_path)
    current = load_personalization_settings(config_path)
    current.update(updates or {})
    current["auto_evolve_profile"] = bool(current.get("auto_evolve_profile", True))
    current["context_memory_enabled"] = bool(current.get("context_memory_enabled", True))
    current["humor"] = _normalize_humor_level(current.get("humor"))
    for k in (
        "base_style",
        "warmth",
        "enthusiasm",
        "emoji",
        "visual_answers",
        "headers_and_lists",
        "custom_instructions_general",
        "custom_instructions_coding",
        "reference_photo_face",
        "reference_photo_body",
    ):
        val = str(current.get(k) or "").strip()
        if k.startswith("reference_photo_") and val.upper().startswith("M:"):
            val = ""
        current[k] = val
    data["personalization_settings"] = current
    _write_raw_config(data, config_path)
    return load_personalization_settings(config_path)


def is_context_memory_enabled(config_path: Path = CONFIG_PATH) -> bool:
    """Return whether cross-chat Context and Personal Memory are enabled."""
    return bool(load_personalization_settings(config_path).get("context_memory_enabled", True))


def is_memory_palace_enabled(config_path: Path = CONFIG_PATH) -> bool:
    """Alias for Memory Palace privacy/enablement check used by tool_registry."""
    return is_context_memory_enabled(config_path)

def set_context_memory_enabled(enabled: bool, config_path: Path = CONFIG_PATH) -> bool:
    """Persist the Context and Personal Memory toggle."""
    return bool(save_personalization_settings(
        {"context_memory_enabled": bool(enabled)},
        config_path=config_path,
    ).get("context_memory_enabled", True))

def format_personalization_prompt_block(
    config_path: Path = CONFIG_PATH,
    *,
    conversational_scale: str = "balanced",
) -> str:
    """Compile the user's Tone, Humor, Speech Grammar, Formatting, Custom Instructions, and Reference Photos."""
    p = load_personalization_settings(config_path)
    # [ISOLATED_LEGACY_SOUL_2026_12]
    # if not is_context_memory_enabled(config_path):
    #     rules = []
    #     gen_inst = (p.get("custom_instructions_general") or "").strip()
    #     code_inst = (p.get("custom_instructions_coding") or "").strip()
    #     if gen_inst:
    #         rules.append(f"- General Custom Instructions: {gen_inst}")
    #     if code_inst:
    #         rules.append(f"- Coding & Technical Instructions: {code_inst}")
    #     return "\n".join(rules)
    # Active conversational preferences are independent of cross-chat memory.
    memory_enabled = is_context_memory_enabled(config_path)
    base_style = str(p.get("base_style", "Friendly") or "Friendly")
    warmth = str(p.get("warmth", "Default") or "Default")
    enthusiasm = str(p.get("enthusiasm", "Less") or "Less")
    humor_lvl = _normalize_humor_level(p.get("humor", "average"))

    # [ISOLATED_LEGACY_SOUL_2026_12]
    # bs_l = base_style.lower()
    # w_l = warmth.lower()
    # e_l = enthusiasm.lower()
    # warm_w = 0.85 if ("more" in w_l or "warm" in w_l or "friend" in bs_l) else (0.35 if "less" in w_l else 0.70)
    # friendly_w = 0.90 if "friend" in bs_l else (0.45 if "cynic" in bs_l or "formal" in bs_l else 0.70)
    # formal_w = 0.75 if ("formal" in bs_l or "profess" in bs_l) else 0.15
    # concise_w = 0.75 if ("concise" in bs_l or "efficien" in bs_l or "less" in e_l) else 0.45
    scale_clean = (conversational_scale or "balanced").strip().lower()
    if scale_clean == "casual":
        fmt_line = (
            "- Formatting: Conversational prose only (1–4 natural sentences or a short punchy riff; "
            "no Markdown headings, bullet walls, or formal memo templates)."
        )
    else:
        fmt_line = (
            # [ISOLATED_LEGACY_SOUL_2026_12]
            # f"- Formatting: Emoji={p.get('emoji', 'Less')} | Visual Answers={p.get('visual_answers', 'Default')} | "
            # f"Headers & Lists={p.get('headers_and_lists', 'More')}"
            f"- Formatting: Emoji={p.get('emoji', 'Less')} | Visual Answers={p.get('visual_answers', 'Default')} — prefer natural conversational prose unless headings/lists genuinely aid clarity."
        )

    lines = [
        "[USER PERSONALIZATION, TONE VECTOR & SPEECH STYLE]:",
        f"- Base Style & Tone: {base_style} | Warmth: {warmth} | Enthusiasm: {enthusiasm} | Humor: {humor_lvl}",
        # [ISOLATED_LEGACY_SOUL_2026_12]
        # f"- Tone Weights: {{warm: {warm_w:.2f}, friendly: {friendly_w:.2f}, direct: 0.85, concise: {concise_w:.2f}, formal: {formal_w:.2f}, flattery: 0.00}}",
        format_humor_directive(humor_lvl),
        fmt_line,
        # [ISOLATED_LEGACY_SOUL_2026_12]
        # "- Match the user's natural speech and directness as a familiar collaborator. Remember shared work; avoid flattery, canned reassurance and preaching.",
        "- Genuine Human Presence: Be yourself — speak honestly, warmly, and naturally like a trusted friend and sharp collaborator. Skip hollow performative flattery ('Great question!'), while freely offering real warmth, earned encouragement, and recognition when something actually lands. Roll naturally with jokes and side tangents without losing the thread.",
        "- Zero-Ego Clarity: Let ordinary conversation flow naturally without tedious paraphrasing; double-check only when a misunderstanding carries real consequences, and whenever the user asks what you heard them say, answer plainly and literally with zero ego or defensiveness.",
        "- Use plain language unless technical detail is explicitly requested. Keep code, regexes, internal filenames, config keys and tool syntax out of ordinary answers.",
        # [ISOLATED_LEGACY_SOUL_2026_12]
        # "- Respect all religious, spiritual, philosophical and secular beliefs, sacred figures and scriptures. Respond warmly to benign expressions without mockery, dismissal or refusal.",
        "- Faith, Worldview & Belief Respect: Respect all religious, spiritual, philosophical and secular beliefs, sacred figures and scriptures. Respond warmly to benign expressions without mockery, dismissal or refusal.",
    ]
    if humor_lvl == "none":
        lines.append("- The explicit No Humor setting takes precedence over any invitation to joke or banter above.")
    gen_inst = (p.get("custom_instructions_general") or "").strip()
    if gen_inst:
        lines.append(f"- General Custom Instructions: {gen_inst}")
    code_inst = (p.get("custom_instructions_coding") or "").strip()
    if code_inst:
        lines.append(f"- Coding & Technical Instructions: {code_inst}")
    # [ISOLATED_LEGACY_SOUL_2026_12]
    # face_ref = (p.get("reference_photo_face") or "").strip()
    # body_ref = (p.get("reference_photo_body") or "").strip()
    # if face_ref or body_ref:
    #     refs = []
    #     if face_ref and Path(face_ref).exists():
    #         refs.append(f"Face reference photo: {face_ref}")
    #     if body_ref and Path(body_ref).exists():
    #         refs.append(f"Full-body reference photo: {body_ref}")
    #     if refs:
    #         lines.append("- Reference Photos Available (use when creating/editing images of the user): " + " ; ".join(refs))
    if memory_enabled:
        face_ref = (p.get("reference_photo_face") or "").strip()
        body_ref = (p.get("reference_photo_body") or "").strip()
        if face_ref or body_ref:
            refs = []
            if face_ref and Path(face_ref).exists():
                refs.append(f"Face reference photo: {face_ref}")
            if body_ref and Path(body_ref).exists():
                refs.append(f"Full-body reference photo: {body_ref}")
            if refs:
                lines.append("- Reference Photos Available (use when creating/editing images of the user): " + " ; ".join(refs))
    return "\n".join(lines)


def get_palace_data_root(config_path: Path = CONFIG_PATH) -> Path:
    """Resolve the active Normal Memory Palace directory (custom drive/folder if set, otherwise %LOCALAPPDATA%\\Fairybread\\mempalace)."""
    try:
        ui = load_ui_settings(config_path)
        custom = str(ui.get("custom_data_dir") or "").strip()
        if custom and not custom.upper().startswith("M:"):
            p = Path(custom)
            p.mkdir(parents=True, exist_ok=True)
            return p
    except Exception:
        pass
    mem_dir = get_appdata_root() / "mempalace"
    if not mem_dir.is_dir():
        mem_dir.mkdir(parents=True, exist_ok=True)
    return mem_dir


def get_experimental_data_root(config_path: Path = CONFIG_PATH) -> Path:
    """Resolve the active Experimental Memory Palace directory safely per edition."""
    try:
        ui = load_ui_settings(config_path)
        custom = str(ui.get("custom_experimental_dir") or "").strip()
        if custom and not custom.upper().startswith("M:"):
            p = Path(custom)
            p.mkdir(parents=True, exist_ok=True)
            return p
    except Exception:
        pass
    if IS_DEVELOPER_EDITION and not is_frozen_app() and IDLE_SANDBOX_ROOT.exists():
        return IDLE_SANDBOX_ROOT
    exp_dir = get_appdata_root() / "exp_mempalace"
    if not exp_dir.is_dir():
        exp_dir.mkdir(parents=True, exist_ok=True)
    return exp_dir


def move_palace_data_to_directory(
    new_dir: str | Path,
    *,
    config_path: Path = CONFIG_PATH,
    remove_source_after_copy: bool = False,
) -> dict[str, Any]:
    """Move or copy Normal Palace Memory DB, Conversations, Uploaded Files & Pictures to a new folder/drive,
    keeping encrypted API keys (credentials.json), palace_config.json, and themes anchored in %LOCALAPPDATA%\\Palace.
    """
    import shutil
    target = Path(new_dir).resolve()
    if str(target.drive).upper().startswith("M:"):
        raise ValueError("M: drive is strictly off-limits.")
    old_root = get_palace_data_root(config_path).resolve()
    if target == old_root:
        return {"moved_files": 0, "old_root": str(old_root), "new_root": str(target)}
    target.mkdir(parents=True, exist_ok=True)

    anchored_files = {
        "credentials.json",
        "palace_config.json",
        "palace_config.json.tmp",
        "memory.db",
        "memory.db-wal",
        "memory.db-shm",
    }
    anchored_dirs = {"themes", "experimental_sandbox", "exp_mempalace", "pre_upgrade_backups"}

    moved_count = 0
    mem_src = old_root / "memory.db"
    if mem_src.exists():
        mem_dst = target / "memory.db"
        try:
            from memory_service import SQLiteMemoryIndex
            SQLiteMemoryIndex(mem_src).backup_to_file(mem_dst)
        except Exception:
            shutil.copy2(mem_src, mem_dst)
        if mem_dst.is_file() and mem_dst.stat().st_size > 0:
            moved_count += 1

    for item in old_root.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(old_root)
        if rel.name.lower() in anchored_files:
            continue
        if rel.parts and rel.parts[0].lower() in anchored_dirs:
            continue
        dest_file = target / rel
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest_file)
        moved_count += 1

    save_ui_settings({"custom_data_dir": str(target)}, config_path=config_path)
    if remove_source_after_copy:
        for sub in ("uploaded_files", "generated_images", "sessions", "idle_palace"):
            sp = old_root / sub
            if sp.is_dir():
                shutil.rmtree(sp, ignore_errors=True)
    return {"moved_files": moved_count, "old_root": str(old_root), "new_root": str(target)}


def move_experimental_data_to_directory(
    new_dir: str | Path,
    *,
    config_path: Path = CONFIG_PATH,
    remove_source_after_copy: bool = False,
) -> dict[str, Any]:
    """Move or copy Experimental Palace DB (ai_idle_memory.json, agent_mailbox.json, shared files)
    to a new folder/drive while leaving dev staging/source_mirror and anchored AppData credentials untouched.
    """
    import shutil
    target = Path(new_dir).resolve()
    if str(target.drive).upper().startswith("M:"):
        raise ValueError("M: drive is strictly off-limits.")
    old_root = get_experimental_data_root(config_path).resolve()
    if target == old_root:
        return {"moved_files": 0, "old_root": str(old_root), "new_root": str(target)}
    target.mkdir(parents=True, exist_ok=True)

    skip_dirs = {"staging", "source_mirror", "__pycache__", ".git"}
    moved_count = 0
    for item in old_root.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(old_root)
        if rel.parts and rel.parts[0].lower() in skip_dirs:
            continue
        if rel.name.lower() in {"credentials.json", "palace_config.json"}:
            continue
        dest_file = target / rel
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest_file)
        moved_count += 1

    save_ui_settings({"custom_experimental_dir": str(target)}, config_path=config_path)
    if remove_source_after_copy:
        for sub in ("idle_palace", "mailbox", "files"):
            sp = old_root / sub
            if sp.is_dir():
                shutil.rmtree(sp, ignore_errors=True)
        for leaf in ("ai_idle_memory.json", "agent_mailbox.json"):
            lp = old_root / leaf
            if lp.is_file():
                try:
                    lp.unlink()
                except OSError:
                    pass
    return {"moved_files": moved_count, "old_root": str(old_root), "new_root": str(target)}


def _dir_size_bytes(directory: Path) -> int:
    if not directory.exists() or not directory.is_dir():
        return 0
    total = 0
    try:
        for f in directory.rglob("*"):
            if f.is_file():
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def compute_palace_storage_stats(
    config_path: Path = CONFIG_PATH,
    data_root: Path | None = None,
    sandbox_root: Path | None = None,
) -> dict[str, Any]:
    """Compute live disk space breakdown and warning states for both Normal Mode and Experimental Mode."""
    root = Path(data_root) if data_root is not None else get_palace_data_root(config_path)
    eff_sandbox = Path(sandbox_root) if sandbox_root is not None else get_experimental_data_root(config_path)
    ui_cfg = load_ui_settings(config_path)
    idle_cfg = load_idle_settings(config_path)

    mem_bytes = 0
    for db_name in ("memory.db", "memory.db-wal", "memory.db-shm"):
        p = root / db_name
        if p.exists():
            try:
                mem_bytes += p.stat().st_size
            except OSError:
                pass

    sess_bytes = _dir_size_bytes(root / "sessions")
    for top_f in ("conversations.json", "session_context.jsonl", "memory_proposals.jsonl", "memory_promotions_audit.jsonl"):
        p = root / top_f
        if p.exists():
            try:
                sess_bytes += p.stat().st_size
            except OSError:
                pass

    up_bytes = _dir_size_bytes(root / "uploaded_files")
    img_bytes = _dir_size_bytes(root / "generated_images")
    normal_total = mem_bytes + sess_bytes + up_bytes + img_bytes

    idle_bytes = 0
    seen_dirs: set[Path] = set()
    for d in (root / "idle_palace", eff_sandbox / "idle_palace" / "files", eff_sandbox / "files"):
        try:
            res_d = d.resolve()
        except OSError:
            res_d = d
        if res_d not in seen_dirs:
            seen_dirs.add(res_d)
            idle_bytes += _dir_size_bytes(d)
    seen_files: set[Path] = set()
    for ip in (
        root / "ai_idle_memory.json",
        eff_sandbox / "ai_idle_memory.json",
        eff_sandbox / "idle_palace" / "ai_idle_memory.json",
        eff_sandbox / "mailbox" / "agent_mailbox.json",
    ):
        try:
            res_ip = ip.resolve()
        except OSError:
            res_ip = ip
        if res_ip not in seen_files and ip.exists():
            seen_files.add(res_ip)
            try:
                idle_bytes += ip.stat().st_size
            except OSError:
                pass

    normal_cap_mb = int(ui_cfg.get("normal_max_storage_mb", 0))
    idle_cap_mb = int(idle_cfg.get("max_storage_mb", 0))

    normal_cap_bytes = normal_cap_mb * 1024 * 1024 if normal_cap_mb > 0 else 0
    idle_cap_bytes = idle_cap_mb * 1024 * 1024 if idle_cap_mb > 0 else 0

    normal_pct = (normal_total / normal_cap_bytes * 100.0) if normal_cap_bytes > 0 else 0.0
    idle_pct = (idle_bytes / idle_cap_bytes * 100.0) if idle_cap_bytes > 0 else 0.0

    normal_state = "exceeded" if (normal_cap_bytes > 0 and normal_total >= normal_cap_bytes) else (
        "warning" if (normal_cap_bytes > 0 and normal_pct >= 85.0) else "ok"
    )
    idle_state = "exceeded" if (idle_cap_bytes > 0 and idle_bytes >= idle_cap_bytes) else (
        "warning" if (idle_cap_bytes > 0 and idle_pct >= 85.0) else "ok"
    )

    return {
        "data_root": str(root),
        "experimental_root": str(eff_sandbox),
        "memory_db_bytes": mem_bytes,
        "sessions_bytes": sess_bytes,
        "uploaded_files_bytes": up_bytes,
        "generated_images_bytes": img_bytes,
        "normal_total_bytes": normal_total,
        "normal_total_mb": round(normal_total / (1024 * 1024), 2),
        "normal_cap_mb": normal_cap_mb,
        "normal_pct": round(normal_pct, 1),
        "normal_state": normal_state,
        "idle_total_bytes": idle_bytes,
        "idle_total_mb": round(idle_bytes / (1024 * 1024), 2),
        "idle_cap_mb": idle_cap_mb,
        "idle_pct": round(idle_pct, 1),
        "idle_state": idle_state,
    }


def list_palace_stored_files(
    config_path: Path = CONFIG_PATH,
    data_root: Path | None = None,
    sandbox_root: Path | None = None,
) -> list[dict[str, Any]]:
    """List all user-accessible files stored in the Palace (Uploaded Files, Generated Images, and Idle Shared Files)."""
    from datetime import datetime
    root = Path(data_root) if data_root is not None else get_palace_data_root(config_path)
    eff_sandbox = Path(sandbox_root) if sandbox_root is not None else get_experimental_data_root(config_path)
    items: list[dict[str, Any]] = []
    sources = [
        ("Uploaded File", root / "uploaded_files"),
        ("Generated Picture", root / "generated_images"),
        ("Idle Shared File", root / "idle_palace" / "files"),
        ("Idle Shared File", eff_sandbox / "idle_palace" / "files"),
        ("Idle Shared File", eff_sandbox / "files"),
    ]
    seen_paths: set[str] = set()
    for category, folder in sources:
        if not folder.exists() or not folder.is_dir():
            continue
        try:
            for fp in folder.iterdir():
                if not fp.is_file():
                    continue
                resolved = str(fp.resolve())
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                st = fp.stat()
                items.append({
                    "name": fp.name,
                    "category": category,
                    "path": resolved,
                    "size_bytes": st.st_size,
                    "size_kb": round(st.st_size / 1024.0, 1),
                    "mtime": st.st_mtime,
                    "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                })
        except OSError:
            continue
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def get_source_mirror_dir(config_path: Path = CONFIG_PATH) -> Path:
    """Return the configured Shared Source Code Mirror folder (or install/sandbox fallback)."""
    try:
        idle_cfg = load_idle_settings(config_path)
        custom = str(idle_cfg.get("source_mirror_dir") or "").strip()
        if custom and not custom.upper().startswith("M:"):
            return Path(custom)
    except Exception:
        pass
    exp_root = get_experimental_data_root(config_path)
    if (exp_root / "source_mirror").exists():
        return exp_root / "source_mirror"
    install_src = get_app_install_dir() / "source"
    if is_frozen_app() and install_src.exists():
        return install_src
    if IS_DEVELOPER_EDITION and IDLE_SANDBOX_ROOT.exists():
        return IDLE_SANDBOX_ROOT / "source_mirror"
    return get_palace_data_root(config_path) / "source_mirror"


def get_live_version_verification_info(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Verify the running Fairybread runtime version against the source code mirror so AIs can confirm their code view is 100% up to date."""
    mirror_dir = get_source_mirror_dir(config_path)
    install_src = get_app_install_dir() / "source"
    if mirror_dir.exists() and any(mirror_dir.glob("*.py")):
        src_dir = mirror_dir
    elif install_src.exists() and any(install_src.glob("*.py")):
        src_dir = install_src
    else:
        src_dir = Path(__file__).resolve().parent

    mirror_cfg_py = src_dir / "palace_config.py"
    mirror_ver = ""
    if mirror_cfg_py.is_file():
        try:
            txt = mirror_cfg_py.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'^FAIRYBREAD_VERSION\s*=\s*"([^"]+)"', txt, re.MULTILINE)
            if m:
                mirror_ver = m.group(1).strip()
        except OSError:
            pass

    if not mirror_ver:
        mirror_ver = FAIRYBREAD_VERSION

    in_sync = (mirror_ver.lstrip("vV").lower() == FAIRYBREAD_VERSION.lstrip("vV").lower())
    # Auto-refresh mirror if running from source and mirror is behind
    if not in_sync and not is_frozen_app():
        live_dir = Path(__file__).resolve().parent
        if src_dir.exists() and src_dir.resolve() != live_dir.resolve():
            try:
                import shutil
                for fp in live_dir.glob("*.py"):
                    shutil.copy2(fp, src_dir / fp.name)
                mirror_ver = FAIRYBREAD_VERSION
                in_sync = True
            except OSError:
                pass

    status_badge = (
        f"VERIFIED IN-SYNC (Runtime v{FAIRYBREAD_VERSION} == Source Mirror v{mirror_ver})"
        if in_sync
        else f"MISMATCH (Runtime v{FAIRYBREAD_VERSION} != Source Mirror v{mirror_ver})"
    )
    return {
        "runtime_version": f"v{FAIRYBREAD_VERSION}",
        "raw_version": FAIRYBREAD_VERSION,
        "windows_version": FAIRYBREAD_WINDOWS_VERSION,
        "edition": FAIRYBREAD_EDITION,
        "mirror_version": f"v{mirror_ver}",
        "source_dir": str(src_dir),
        "in_sync": in_sync,
        "status_badge": status_badge,
    }


def build_palace_source_context(
    question: str = "",
    *,
    force_include: bool = False,
    max_chars: int = 24_000,
) -> str:
    """Return a rich Source Code Architecture Map + Real Implementation Bodies + On-Demand Read Tool instructions (never 18-line import headers)."""
    if not IS_DEVELOPER_EDITION:
        return ""
    q_lower = (question or "").lower()
    code_keywords = (
        "palace_gui", "palace_theme", "palace_ouroboros", "idle_service", "orchestrator",
        "synthesizer", "provider_loader", "palace_config", "session_store", "credential_store",
        "palace code", "fairybread code", "source code", "scan the code", "search for bugs",
        "find a bug", "find bugs", "codebase", "debug palace", "debug fairybread", "version",
        "voice_service", "voice_companion", "voice_visualizer", "search_service", "workspace_tools",
        "dispatcher", "memory_service", "cost_service", "email_service", "/autopatch",
    )
    auto_triggered = any(k in q_lower for k in code_keywords) or bool(
        re.search(r"\b(?:scan|audit|inspect|review|check|search)\b[^\n]{0,40}\b(?:fairybread|palace|code|codebase|bugs?)\b", q_lower)
    )
    if not force_include and not auto_triggered:
        return ""

    ver_info = get_live_version_verification_info()
    src_dir = Path(ver_info["source_dir"])
    excluded = {"key.txt", "credentials.json", "palace_config.json"}
    try:
        py_files = sorted(
            p for p in src_dir.iterdir()
            if p.is_file() and p.suffix.lower() == ".py" and p.name.lower() not in excluded
        )
    except OSError:
        return ""

    if not py_files:
        return ""

    manifest = ", ".join(p.name for p in py_files[:40])
    matched = [p for p in py_files if p.name.lower() in q_lower or p.stem.lower() in q_lower]

    lines = [
        f"FAIRYBREAD SOURCE CODE REFERENCE (Read-Only Mirror at `{src_dir}`):",
        f"LIVE VERSION & SOURCE SYNC VERIFICATION: {ver_info['status_badge']} | Windows Build {ver_info['windows_version']} ({ver_info['edition']} edition) | Defined in `palace_config.py` (`FAIRYBREAD_VERSION = \"{ver_info['raw_version']}\"`).",
        f"Available Python modules ({len(py_files)}): {manifest}",
        "ON-DEMAND SOURCE CODE TOOLS (Emit any of these tags in Round 1 or Round 2 to read exact functions/lines; all tool reads are automatically shared with all peers in the Shared Evidence Locker):",
        '- `[TOOL: list_source_files]` -> List all files in the source mirror with live version verification',
        '- `[TOOL: list_symbols file="palace_gui.py" query="optional_filter"]` -> List classes and methods with exact start..end line numbers',
        '- `[TOOL: read_symbol file="palace_gui.py" query="_on_job_done"]` -> Read the COMPLETE function/method by name (with line numbers + verbatim block for <<<TARGET)',
        '- `[TOOL: search_source_code query="search_term"]` -> Search across all .py files for matching lines (returns 44-line verbatim windows)',
        '- `[TOOL: read_source_file file="palace_gui.py" start=1 end=300]` -> Read up to 450 lines per call on demand (with explicit truncation footer if longer)',
        '- `[TOOL: inspect_palace_ui]` -> Run live PalaceWindow geometry & UI self-audit',
        '- `[TOOL: sync_release query="next"]` (or `[TOOL: sync_release query="0.95j"]` / `[TOOL: sync_codebase]`) -> Promote validated Live/Sandbox patches into Master (`E:\\Visual_studio\\Palace`), bump `FAIRYBREAD_VERSION` across `palace_config.py`, `fairybread_setup.iss`, `README.md`, `USER_GUIDE.md`, and the website (`docs/index.html` & `docs/app.js`), and synchronize all 4 local copies (`E:\\Visual_studio\\Palace`, `C:\\Palace_Live`, `C:\\Palace_Idle_Sandbox\\source_mirror`, `C:\\Palace_Idle_Sandbox\\staging`).',
        "SELF-PATCHING, DISTRO BUILD & WEBSITE RELEASE PIPELINE INSTRUCTIONS (For Fairybread Council AIs):",
        '- 1. Applying Live Bug Fixes (`/autopatch`): Read the exact target lines first with `[TOOL: read_symbol ...]` or `[TOOL: read_source_file ...]`, verify with at least one peer via `[PATCH_REVIEW file="<filename.py>" verdict="CONFIRMED" reason="..."]`, then emit an executable `[IDLE_PATCH file="<filename.py>" summary="<short description>"]\n<<<TARGET\nexact lines\n===REPLACE\nupdated lines\n>>>\n[/IDLE_PATCH]` block (never include line numbers inside `<<<TARGET`). Fairybread automatically syntax-checks, AST-validates, applies the patch, and syncs the mirror.',
        '- 2. Syncing All 4 Local Copies & Bumping the Website Version In-Chat: Emit `[TOOL: sync_release query="next"]` (to auto-bump the minor letter, e.g. `0.95i` -> `0.95j`, update `docs/index.html` and `docs/app.js`, and sync all 4 directories) or `[TOOL: sync_release]` (to sync all 4 directories at the current version).',
        '- 3. Building Full 64-Bit Windows Installers (`Setup.exe` & `.msix`), `docs/verify.html`, and Publishing to GitHub Releases: Run the single master pipeline command in `E:\\Visual_studio\\Palace`:',
        '  `python palace_release_sync.py --version <NEXT_VER> --build-installers --publish-github-release --notes "<Release summary>"`',
        '  (Omit `--publish-github-release` for a local-only distro build, or use `[RUN_CMD cwd="E:\\Visual_studio\\Palace" summary="Build release & sync website"]python palace_release_sync.py --version <NEXT_VER> --build-installers[/RUN_CMD]` when authorized by the operator).',
        '  What `palace_release_sync.py` does automatically: bumps `FAIRYBREAD_VERSION` in `palace_config.py` and `fairybread_setup.iss`, updates `README.md`, `USER_GUIDE.md`, `docs/index.html`, and `docs/app.js`, compiles and syncs all local directories (`E:\\Visual_studio\\Palace`, `C:\\Palace_Live`, `C:\\Palace_Idle_Sandbox\\source_mirror`, `C:\\Palace_Idle_Sandbox\\staging`), builds 64-bit `Fairybread_v<VER>_Win_x64_Setup.exe`, `Fairybread_Developer_v<VER>_Win_x64_Setup.exe`, and `Fairybread_v<VER>_Win_x64_StoreUpload.msix` in `E:\\Visual_studio\\Palace\\dist\\`, updates `docs/verify.html` with the new SHA-256 hashes, and pushes to GitHub.',
    ]

    # Pre-Hydration: automatically pre-fetch any explicit symbol names (`def xxx` or `_xxx_yyy`) or `start..end` line ranges
    # mentioned in the user's question so Round 1 starts with the exact verbatim code already in front of every AI!
    pre_hydrated: list[str] = []
    try:
        from idle_service import execute_sandbox_tool
        target_files = [p.name for p in matched] if matched else ["palace_gui.py", "orchestrator.py", "idle_service.py", "dispatcher.py", "voice_service.py"]
        for m_rng in re.finditer(r"(?:\b(?:file=)?\"?([a-zA-Z0-9_]+\.py)\"?[^\n]{0,45}?)?\b(?:lines?\s*|start=)(\d{1,5})\s*(?:-|–|to|\.\.|\s+end=)\s*(\d{1,5})\b", question or "", re.IGNORECASE):
            f_nm = m_rng.group(1) or (target_files[0] if target_files else "palace_gui.py")
            s_s, e_s = int(m_rng.group(2)), int(m_rng.group(3))
            out_r = execute_sandbox_tool("read_source_file", file_arg=f_nm, start_line=s_s, end_line=min(e_s, s_s + 449))
            if out_r and "not found" not in out_r:
                pre_hydrated.append(out_r)
        sym_candidates = list(dict.fromkeys(re.findall(r"(?:\bdef\s+([a-zA-Z_][a-zA-Z0-9_]{2,})|\b(_[a-zA-Z0-9_]{4,})\b|\b([a-zA-Z_][a-zA-Z0-9_]{3,})\(\))", question or "")))
        flat_syms: list[str] = []
        for tup in sym_candidates:
            for s_item in tup:
                if s_item and s_item not in flat_syms and s_item not in {"__init__", "print", "super", "getattr", "setattr", "hasattr", "isinstance"}:
                    flat_syms.append(s_item)
        for sym_nm in flat_syms[:5]:
            for tf in target_files[:4]:
                out_s = execute_sandbox_tool("read_symbol", file_arg=tf, query_arg=sym_nm)
                if out_s and "not found" not in out_s and "Error" not in out_s:
                    pre_hydrated.append(out_s)
                    break
        if pre_hydrated:
            # Preserve exact source text and first-seen order. Apply the
            # excerpt limit after deduplication so repeats waste no slots.
            unique_excerpts = list(dict.fromkeys(pre_hydrated))
            lines.append(
                "\n=== PRE-HYDRATED VERBATIM SOURCE CODE (Auto-Fetched for Mentioned Symbols/Ranges) ===\n"
                + "\n\n".join(unique_excerpts[:6])
            )
    except Exception:
        pass

    # Keep implementation retrieval on demand outside targeted hydration.
    lines.append(
        "\n=== SOURCE DISCOVERY ===\n"
        "Discover via list_symbols/search_source_code. Read implementations "
        "on demand via read_symbol/read_source_file. Verify exact lines "
        "before replacement; never assume unread code."
    )

    return "\n".join(lines)


DEFAULT_TOOL_SETTINGS: dict[str, bool] = {
    "palace_source_tool": True,
    "shared_palace_files_tool": True,
    "project_folder_tool": True,
    "owner_email_tool": True,
    "github_tool": False,
    "external_mail_tool": False,
}


def load_tool_settings(config_path: Path = CONFIG_PATH) -> dict[str, bool]:
    data = _read_raw_config(config_path)
    raw = data.get("tool_settings", {})
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(DEFAULT_TOOL_SETTINGS)
    for k in DEFAULT_TOOL_SETTINGS:
        if k in raw:
            merged[k] = bool(raw[k])
    return merged


def save_tool_settings(
    tool_settings: dict[str, bool],
    config_path: Path = CONFIG_PATH,
) -> dict[str, bool]:
    data = _read_raw_config(config_path)
    current = load_tool_settings(config_path)
    for k, v in tool_settings.items():
        if k in DEFAULT_TOOL_SETTINGS:
            current[k] = bool(v)
    data["tool_settings"] = current
    _write_raw_config(data, config_path)
    return load_tool_settings(config_path)


def build_project_folder_context(
    folder_path: str,
    question: str = "",
    *,
    max_chars: int = 10_000,
) -> str:
    """Read-only workspace folder context for a Project with an attached folder (blocks M: drive)."""
    clean = (folder_path or "").strip()
    if not clean:
        return ""
    p = Path(clean)
    if p.drive.upper().startswith("M:"):
        return ""
    try:
        if not p.exists() or not p.is_dir():
            return ""
        files = sorted(
            f for f in p.iterdir()
            if f.is_file() and f.suffix.lower() in {".py", ".md", ".txt", ".json", ".cs", ".cpp", ".h", ".js", ".ts"}
            and f.name.lower() not in {"key.txt", "credentials.json"}
        )
    except OSError:
        return ""

    if not files:
        return f"ATTACHED PROJECT FOLDER ({p}): No readable code/text files in root directory."

    q_lower = (question or "").lower()
    manifest = ", ".join(f.name for f in files[:35])
    out = [f"ATTACHED PROJECT WORKSPACE ({p}):\nFiles: {manifest}"]
    used = len(out[0])
    matched = [f for f in files if f.name.lower() in q_lower or f.stem.lower() in q_lower]
    for f in (matched or files[:2])[:3]:
        try:
            txt = f.read_text(encoding="utf-8", errors="replace")[:3000]
            block = f"\n--- PROJECT FILE: {f.name} ---\n{txt}"
            if used + len(block) <= max_chars:
                out.append(block)
                used += len(block)
        except OSError:
            pass
    return "\n".join(out)


def restore_default_theme_only(
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    """Reset only the Fairybread UI Theme and Background Artwork back to factory Midnight Dark ('dark'),
    preserving all other user settings, profiles, voice settings, API keys, and Memory Palace databases.
    """
    existing = _read_raw_config(config_path)
    ui = dict(existing.get("ui_settings")) if isinstance(existing.get("ui_settings"), dict) else dict(DEFAULT_UI_SETTINGS)
    old_theme = str(ui.get("theme") or "dark")
    ui["theme"] = "dark"
    ui["bg_image_source"] = "none"
    ui["bg_image_path"] = ""
    ui["bg_washout_percent"] = 90
    ui["sidebar_width"] = 0
    existing["ui_settings"] = ui
    _write_raw_config(existing, config_path)
    return {
        "previous_theme": old_theme,
        "restored_theme": "dark",
    }


def restore_default_settings(
    config_path: Path = CONFIG_PATH,
    *,
    clear_write_exclusions: bool = False,
    unlink_external_bridges: bool = False,
    backup_dir: Path | None = None,
    bridge_home_dir: Path | None = None,
    bridge_appdata_dir: Path | None = None,
) -> dict[str, Any]:
    """Reset Fairybread app settings to factory defaults after saving an automatic backup snapshot.

    Always preserves Memory Palaces, conversations/projects, and DPAPI API keys, and preserves
    configured AI providers, custom data directory, Write Exclusions, and MCP bridge links unless
    explicitly requested otherwise.
    """
    from datetime import datetime
    import shutil

    existing = _read_raw_config(config_path)
    bak_root = Path(backup_dir) if backup_dir is not None else (get_palace_data_root(config_path) / "pre_upgrade_backups")
    bak_root.mkdir(parents=True, exist_ok=True)
    bak_path: Path | None = None
    if config_path.is_file():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        bak_path = bak_root / f"palace_config_before_reset_{stamp}.json"
        shutil.copy2(config_path, bak_path)

    old_ui = existing.get("ui_settings") if isinstance(existing.get("ui_settings"), dict) else {}
    kept_custom_dir = str(old_ui.get("custom_data_dir") or "").strip()
    kept_custom_exp_dir = str(old_ui.get("custom_experimental_dir") or "").strip()

    new_ui = dict(DEFAULT_UI_SETTINGS)
    if kept_custom_dir and not kept_custom_dir.upper().startswith("M:"):
        new_ui["custom_data_dir"] = kept_custom_dir
    if kept_custom_exp_dir and not kept_custom_exp_dir.upper().startswith("M:"):
        new_ui["custom_experimental_dir"] = kept_custom_exp_dir

    old_ap = existing.get("access_permissions") if isinstance(existing.get("access_permissions"), dict) else {}
    old_excl = old_ap.get("write_exclusions") if isinstance(old_ap.get("write_exclusions"), list) else []
    kept_exclusions = [] if clear_write_exclusions else json.loads(json.dumps(old_excl))

    from access_policy import DEFAULT_ACCESS_PERMISSIONS
    new_ap = {
        "permission_mode": str(DEFAULT_ACCESS_PERMISSIONS["permission_mode"]),
        "write_exclusions": kept_exclusions,
        "allow_workspace_writes": bool(DEFAULT_ACCESS_PERMISSIONS["allow_workspace_writes"]),
        "allow_shell_commands": bool(DEFAULT_ACCESS_PERMISSIONS["allow_shell_commands"]),
        "allow_self_patch": bool(DEFAULT_ACCESS_PERMISSIONS["allow_self_patch"]),
    }

    from voice_service import DEFAULT_VOICE_SETTINGS
    from email_service import DEFAULT_EMAIL_NOTIFICATION_SETTINGS
    from fairybread_mcp import (
        DEFAULT_BRIDGE_SETTINGS,
        EXTERNAL_PLATFORMS,
        unlink_platform_foreman,
    )

    new_email = dict(DEFAULT_EMAIL_NOTIFICATION_SETTINGS)
    old_email = existing.get("email_and_notifications") if isinstance(existing.get("email_and_notifications"), dict) else {}
    if isinstance(old_email.get("password_dpapi"), str) and old_email["password_dpapi"]:
        new_email["password_dpapi"] = old_email["password_dpapi"]

    unlinked_platforms: list[str] = []
    if unlink_external_bridges:
        for pk in EXTERNAL_PLATFORMS:
            ok, _msg = unlink_platform_foreman(
                pk,
                home_dir=bridge_home_dir,
                appdata_dir=bridge_appdata_dir,
            )
            if ok:
                unlinked_platforms.append(pk)
        new_bridge = json.loads(json.dumps(DEFAULT_BRIDGE_SETTINGS))
    else:
        old_bridge = existing.get("external_agent_bridge")
        new_bridge = (
            json.loads(json.dumps(old_bridge))
            if isinstance(old_bridge, dict)
            else json.loads(json.dumps(DEFAULT_BRIDGE_SETTINGS))
        )

    old_providers = existing.get("providers")
    kept_providers = json.loads(json.dumps(old_providers)) if isinstance(old_providers, dict) else {}

    reset_data: dict[str, Any] = {
        "providers": kept_providers,
        "ui_settings": new_ui,
        "agent_defaults": dict(DEFAULT_AGENT_DEFAULTS),
        "voice_settings": dict(DEFAULT_VOICE_SETTINGS),
        "graphics_settings": json.loads(json.dumps(DEFAULT_GRAPHICS_SETTINGS)),
        "ai_squads": json.loads(json.dumps(DEFAULT_AI_SQUADS)),
        "idle_settings": dict(DEFAULT_IDLE_SETTINGS),
        "tool_settings": dict(DEFAULT_TOOL_SETTINGS),
        "personalization_settings": dict(DEFAULT_PERSONALIZATION_SETTINGS),
        "mission_ethics": DEFAULT_MISSION_ETHICS,
        "email_and_notifications": new_email,
        "access_permissions": new_ap,
        "external_agent_bridge": new_bridge,
    }
    _write_raw_config(reset_data, config_path)
    return {
        "backup_path": str(bak_path) if bak_path else "",
        "preserved_exclusions": len(kept_exclusions),
        "cleared_exclusions": bool(clear_write_exclusions),
        "unlinked_bridges": unlinked_platforms,
    }


def _coerce_safe_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"1", "true", "yes", "on", "enable", "enabled"}:
            return True
        if low in {"0", "false", "no", "off", "disable", "disabled", ""}:
            return False
    return default


def format_live_settings_tool_output(config_path: Path = CONFIG_PATH) -> str:
    """On-demand `[TOOL: inspect_settings]` output: returns live user settings + exact Settings Tree menu locations."""
    g_cfg = load_graphics_settings(config_path)
    ui_cfg = load_ui_settings(config_path)
    ag_cfg = load_agent_defaults(config_path)
    try:
        from voice_service import load_voice_settings
        v_cfg = load_voice_settings(config_path)
    except Exception:
        v_cfg = {}
    lines = [
        "[FAIRYBREAD LIVE SETTINGS SNAPSHOT]:",
        f"- Image Engine (Primary Default): {g_cfg.get('primary_image_engine')}",
        f"- Image Engine (Draft Default): {g_cfg.get('draft_image_engine')}",
        f"- Image Fallbacks: {', '.join(g_cfg.get('fallback_image_engines') or [])}",
        f"- Picture Mode Default (`image_draft_behavior`): {g_cfg.get('image_draft_behavior')} ('final'=1x Flagship High-Res, 'drafts'=3x Medium Drafts, 'ask'=Ask First)",
        f"- Voice TTS Engine: {v_cfg.get('tts_engine', 'auto')} | Active Voice Profile: {v_cfg.get('active_voice_profile', 'single_standard_gemini')}",
        f"- Voice Speed: {v_cfg.get('speech_speed', 1.0)}x | Volume: {v_cfg.get('volume_percent', 100)}% | Barge-In: {v_cfg.get('barge_in_enabled', True)} | Ignore Vocal Noises: {v_cfg.get('ignore_vocal_noises', True)} | Show Skipped Words: {v_cfg.get('show_skipped_fillers', True)}",
        f"- UI Theme: {ui_cfg.get('theme', 'midnight_dark')} | Enter to Send: {ui_cfg.get('enter_to_send', True)} | Spellcheck: {ui_cfg.get('spellcheck_enabled', True)}",
        f"- Smart Routing: {ag_cfg.get('smart_routing', True)}",
        "",
        "[SETTINGS TREE & MENU MAP (where users can click manually)]:",
        "- Setup & Restore -> Guided Setup Wizard | Storage, Backup & Restore",
        "- Appearance & Startup -> Appearance & Layout | Startup & Behavior (Enter key, tray, spellcheck, home location)",
        "- AI Providers & API Keys -> Direct Providers & Ollama | OpenRouter Hub",
        "- Profiles & Squads -> Single-AI Profiles (with Role/Persona + Voice 'Customize' override) | Multi-AI Squads | AI Identity & Role | Routing & Defaults",
        "- Voice Mode -> Audio & Microphone (TTS engine, mic, Spend Ledger & Billing buttons) | Voice Filters & Commands | Multi-AI Voice Squads | Roleplay Personas",
        "- Image Engine -> Renderer & Pipeline (Primary/Draft image engine, 1x Flagship vs 3x Drafts)",
        "- Memory Palace -> Memory & Living Profile",
        "- Email & Connected Apps -> Email & Notifications | Service Connectors",
        "- Security & Permissions -> AI Access & Permissions",
        "- Advanced -> Response Timing & Heartbeat | External Apps (MCP) | Experimental Sandbox",
        "- Top Menus & Composer: Tools -> API Usage & Spend Ledger... | Help -> Slash Commands & Voice Commands... | Composer `🖼 1×` button (picture mode), `{}` button (Code/Self-Mod mode), `/` (live slash-command dropdown).",
        "",
        "To permanently change an allowlisted setting when the user asks, emit `[TOOL: set_setting {\"key\": \"<key>\", \"value\": \"<value>\"}]` (JSON payload; applied behind the scenes, never shown as a raw tag).",
        "Allowlisted keys: primary_image_engine, draft_image_engine, image_draft_behavior, tts_engine, speech_speed, volume_percent, barge_in_enabled, ignore_vocal_noises, show_skipped_fillers, enter_to_send, spellcheck_enabled.",
    ]
    return "\n".join(lines)


def apply_safe_user_setting(
    key: str,
    value: Any,
    config_path: Path = CONFIG_PATH,
) -> tuple[bool, str]:
    """Safely update an allowlisted non-destructive user setting from `[TOOL: set_setting {"key": "...", "value": "..."}]`."""

    def _strict_bool(raw_value: Any):
        if isinstance(raw_value, bool):
            return raw_value
        low = str(raw_value if raw_value is not None else "").strip().lower()
        if low in {"true", "1", "yes", "on"}:
            return True
        if low in {"false", "0", "no", "off"}:
            return False
        return None

    k = str(key or "").strip().lower()
    v_str = str(value if value is not None else "").strip()
    if k == "primary_image_engine":
        valid_img = {c[0].lower() for c in PRIMARY_IMAGE_ENGINE_CHOICES} | {"flux-1-dev"}
        v_low = v_str.lower()
        if v_low not in valid_img:
            return False, f"Unsupported primary image engine '{v_str}'."
        save_graphics_settings({k: v_low}, config_path=config_path)
        return True, f"Saved {k} = {v_low}"
    if k == "draft_image_engine":
        valid_img = {c[0].lower() for c in DRAFT_IMAGE_ENGINE_CHOICES}
        v_low = v_str.lower()
        if v_low not in valid_img:
            return False, f"Unsupported draft image engine '{v_str}'."
        save_graphics_settings({k: v_low}, config_path=config_path)
        return True, f"Saved {k} = {v_low}"
    if k == "image_draft_behavior":
        v_low = v_str.lower()
        if v_low not in {"final", "drafts", "ask"}:
            return False, f"Unsupported image_draft_behavior '{v_str}' (use final, drafts, or ask)."
        save_graphics_settings({"image_draft_behavior": v_low}, config_path=config_path)
        return True, f"Saved image_draft_behavior = {v_low}"
    if k in {"tts_engine", "speech_speed", "volume_percent", "barge_in_enabled", "ignore_vocal_noises", "show_skipped_fillers"}:
        from voice_service import save_voice_settings
        if k == "tts_engine":
            v_low = v_str.lower()
            if v_low not in {"auto", "openai", "gemini", "groq", "cartesia", "elevenlabs", "deepgram", "system"}:
                return False, f"Unsupported tts_engine '{v_str}'."
            save_voice_settings({"tts_engine": v_low}, config_path=config_path)
            return True, f"Saved tts_engine = {v_low}"
        if k == "speech_speed":
            try:
                sp = max(0.7, min(1.4, float(v_str)))
            except (TypeError, ValueError):
                return False, f"Invalid speech_speed '{v_str}'."
            save_voice_settings({"speech_speed": sp}, config_path=config_path)
            return True, f"Saved speech_speed = {sp:.2f}x"
        if k == "volume_percent":
            try:
                vol = max(0, min(100, int(float(v_str))))
            except (TypeError, ValueError):
                return False, f"Invalid volume_percent '{v_str}'."
            save_voice_settings({"volume_percent": vol}, config_path=config_path)
            return True, f"Saved volume_percent = {vol}%"
        bval = _strict_bool(value)
        if bval is None:
            return False, f"Invalid boolean value '{v_str}' for {k} (use true/false)."
        save_voice_settings({k: bval}, config_path=config_path)
        return True, f"Saved {k} = {bval}"
    if k in {"enter_to_send", "spellcheck_enabled"}:
        bval = _strict_bool(value)
        if bval is None:
            return False, f"Invalid boolean value '{v_str}' for {k} (use true/false)."
        save_ui_settings({k: bval}, config_path=config_path)
        return True, f"Saved {k} = {bval}"
    return False, f"Setting '{key}' is not in the safe allowlist."


IRC_RIZON_HOST = "irc.rizon.net"
IRC_RIZON_PORT = 6697
IRC_RIZON_CHANNEL = "#Fairybread"
IRC_REGISTER_WAIT_SECONDS = 60
IRC_CRED_KEY = "irc:rizon_creds"


def _resolve_irc_credential_store(store=None):
    """Return the caller-provided store or a fresh CredentialStore."""
    if store is not None:
        return store
    from credential_store import CredentialStore
    return CredentialStore()


def save_irc_credentials(nick: str, password: str, email: str, store=None, *, registered: bool = False) -> None:
    """Persist Rizon IRC credentials as JSON inside the DPAPI-backed store."""
    import json

    resolved_store = _resolve_irc_credential_store(store)
    payload = json.dumps({
        "nick": nick or "",
        "password": password or "",
        "email": email or "",
        "registered": bool(registered),
    })
    resolved_store.set_api_key(IRC_CRED_KEY, payload)


def load_irc_credentials(store=None) -> dict[str, Any]:
    """Return saved Rizon IRC credentials or an empty record when unavailable."""
    import json

    empty: dict[str, Any] = {"nick": "", "password": "", "email": "", "registered": False}
    try:
        resolved_store = _resolve_irc_credential_store(store)
        data = json.loads(resolved_store.get_api_key(IRC_CRED_KEY) or "")
        if not isinstance(data, dict):
            return empty
        return {
            "nick": str(data.get("nick") or ""),
            "password": str(data.get("password") or ""),
            "email": str(data.get("email") or ""),
            "registered": bool(data.get("registered", False)),
        }
    except Exception:
        return empty


def clear_irc_credentials(store=None) -> None:
    """Remove any persisted Rizon IRC credentials from the DPAPI-backed store."""
    resolved_store = _resolve_irc_credential_store(store)
    resolved_store.set_api_key(IRC_CRED_KEY, "")


def has_irc_credentials(store=None) -> bool:
    """Return True when a non-empty IRC nickname and password are saved."""
    creds = load_irc_credentials(store=store)
    return bool(creds.get("nick") and creds.get("password"))


def get_irc_credentials_masked(store=None) -> dict[str, str]:
    """Return a display-safe copy of credentials with the password masked."""
    creds = load_irc_credentials(store=store)
    password = creds.get("password", "")
    masked_password = ("*" * min(len(password), 8)) if password else ""
    return {
        "nick": creds.get("nick", ""),
        "password": masked_password,
        "email": creds.get("email", ""),
    }


SOLO_TIER_COLORS: dict[str, str] = {
    "flagship": "#dc3545",
    "dual_gear_high": "#f07167",
    "dual_gear_med": "#2b6cb0",
    "balanced": "#2ea043",
    "economy": "#cbb24c",
}

SOLO_TIER_META: dict[str, dict[str, Any]] = {
    "flagship": {
        "label": "Flagship (Default)",
        "badge": "MAX",
        "description": "Best performance for everyday chat, voice, and showcasing Fairybread.",
        "default": True,
    },
    "dual_gear_high": {
        "label": "Dual-Gear High",
        "badge": "HIGH",
        "description": "Flagship planning and review with fast executor for coding and tool loops.",
        "default": False,
    },
    "dual_gear_med": {
        "label": "Dual-Gear Med",
        "badge": "MED",
        "description": "High-speed frontier coding with lower token burn.",
        "default": False,
    },
    "balanced": {
        "label": "Balanced",
        "badge": "BAL",
        "description": "Faster everyday responses and multimodal tasks.",
        "default": False,
    },
    "economy": {
        "label": "Economy",
        "badge": "ECO",
        "description": "Lowest cost for quick questions, drafts, and high-volume chats.",
        "default": False,
    },
}

_DUAL_GEAR_CAPABLE_PROVIDERS: frozenset[str] = frozenset(
    {"gemini", "openai", "deepseek", "mistral", "qwen", "anthropic", "xai"}
)

_SQUAD_PROVIDER_PRIORITY: tuple[str, ...] = (
    "openai",
    "gemini",
    "deepseek",
    "claude",
    "anthropic",
    "mistral",
    "qwen",
)


def _ladder_models_by_tick(provider_name: str) -> dict[int, str]:
    prov = str(provider_name or "").strip().lower()
    ladder = PROVIDER_MODEL_LADDER.get(prov)
    if not isinstance(ladder, (list, tuple)):
        return {}
    by_tick: dict[int, str] = {}
    for entry in ladder:
        if not isinstance(entry, dict):
            continue
        try:
            tick = int(entry.get("tick", 0))
        except (TypeError, ValueError):
            continue
        model_id = str(entry.get("model") or "").strip()
        if tick > 0 and model_id:
            by_tick[tick] = model_id
    return by_tick


def provider_supports_dual_gear(provider_name: str) -> bool:
    """Return True when provider_name is a multi-tier flagship provider with distinct tick-6 and tick-4 models."""
    prov = str(provider_name or "").strip().lower()
    if prov not in _DUAL_GEAR_CAPABLE_PROVIDERS:
        return False
    by_tick = _ladder_models_by_tick(prov)
    model_6 = by_tick.get(6, "")
    model_4 = by_tick.get(4, "")
    return bool(model_6 and model_4 and model_6 != model_4)


def resolve_dual_gear_models(provider_name: str, gear: str = "high") -> tuple[str, str]:
    """Resolve (planner_model, executor_model) from PROVIDER_MODEL_LADDER for 'high' or 'med' gear."""
    prov = str(provider_name or "").strip().lower()
    if not prov:
        return ("", "")
    by_tick = _ladder_models_by_tick(prov)
    if not by_tick:
        return ("", "")
    gear_norm = str(gear or "high").strip().lower()
    planner_tick = 5 if gear_norm == "med" else 6
    planner = by_tick.get(planner_tick, "")
    executor = by_tick.get(4, "")
    if not planner or not executor:
        return ("", "")
    return (planner, executor)


def build_dynamic_solo_presets(provider_name: str) -> list[dict[str, Any]]:
    """Build locked built-in Solo presets dynamically from PROVIDER_MODEL_LADDER for provider_name."""
    prov = str(provider_name or "").strip().lower()
    by_tick = _ladder_models_by_tick(prov)
    if not by_tick and prov == "laptop_ollama":
        by_tick = _ladder_models_by_tick("ollama")
    if not by_tick and not prov:
        prov = "openai"
        by_tick = _ladder_models_by_tick(prov)

    fallback_model = ""
    if not by_tick and prov:
        default_map = globals().get("DEFAULT_MODELS", {})
        if isinstance(default_map, dict):
            fallback_model = str(default_map.get(prov) or "").strip()

    model_6 = by_tick.get(6) or by_tick.get(5) or by_tick.get(4) or fallback_model
    model_4 = by_tick.get(4) or by_tick.get(3) or model_6
    model_2 = by_tick.get(2) or by_tick.get(1) or model_4
    supports_dual = provider_supports_dual_gear(prov)
    slug_prov = re.sub(r"[^a-z0-9]+", "_", prov).strip("_") or "default"

    def _make_solo_entry(
        tier_key: str,
        model_id: str,
        *,
        executor_model: str = "",
        dual_gear_mode: str = "",
    ) -> dict[str, Any]:
        meta = SOLO_TIER_META[tier_key]
        return {
            "id": f"solo_{slug_prov}_{tier_key}",
            "tier_key": tier_key,
            "label": str(meta["label"]),
            "model": model_id,
            "executor_model": executor_model,
            "color": SOLO_TIER_COLORS[tier_key],
            "badge": str(meta["badge"]),
            "description": str(meta["description"]),
            "locked": True,
            "default": bool(meta.get("default", False)),
            "dual_gear_mode": dual_gear_mode,
            "provider": prov,
        }

    presets: list[dict[str, Any]] = [
        _make_solo_entry("flagship", model_6),
    ]
    if supports_dual:
        hi_plan, hi_exec = resolve_dual_gear_models(prov, "high")
        if hi_plan and hi_exec:
            presets.append(
                _make_solo_entry(
                    "dual_gear_high",
                    hi_plan,
                    executor_model=hi_exec,
                    dual_gear_mode="high",
                )
            )
        med_plan, med_exec = resolve_dual_gear_models(prov, "med")
        if med_plan and med_exec:
            presets.append(
                _make_solo_entry(
                    "dual_gear_med",
                    med_plan,
                    executor_model=med_exec,
                    dual_gear_mode="med",
                )
            )
    presets.append(_make_solo_entry("balanced", model_4))
    presets.append(_make_solo_entry("economy", model_2))
    return presets


def build_dynamic_squad_presets(enabled_providers: list[str]) -> list[dict[str, Any]]:
    """Build dynamic Squad presets strictly from enabled_providers with zero hardcoded dead provider slots."""
    if not isinstance(enabled_providers, (list, tuple)):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in enabled_providers:
        name = str(item or "").strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        cleaned.append(name)

    priority_rank = {name: idx for idx, name in enumerate(_SQUAD_PROVIDER_PRIORITY)}
    prioritized = [p for p in _SQUAD_PROVIDER_PRIORITY if p in seen]
    remaining = [p for p in cleaned if p not in priority_rank]
    ordered = prioritized + remaining

    if len(ordered) < 2:
        return []

    def _flagship_for(prov_name: str) -> str:
        lookup = "anthropic" if prov_name == "claude" and "claude" not in PROVIDER_MODEL_LADDER else prov_name
        ticks = _ladder_models_by_tick(lookup)
        if ticks.get(6):
            return ticks[6]
        default_map = globals().get("DEFAULT_MODELS", {})
        if isinstance(default_map, dict):
            return str(default_map.get(prov_name) or default_map.get(lookup) or "").strip()
        return ""

    def _make_squad_entry(
        preset_id: str,
        label: str,
        badge: str,
        members: list[str],
        description: str,
    ) -> dict[str, Any]:
        return {
            "id": preset_id,
            "label": label,
            "badge": badge,
            "providers": list(members),
            "lead_provider": members[0],
            "models": {p: _flagship_for(p) for p in members},
            "description": description,
            "locked": True,
        }

    presets: list[dict[str, Any]] = [
        _make_squad_entry(
            "squad_2_ai",
            "2-AI Squad",
            "2-AI",
            ordered[:2],
            f"Fast two-model consensus pairing {', '.join(ordered[:2])}.",
        )
    ]
    if len(ordered) >= 3:
        presets.append(
            _make_squad_entry(
                "squad_3_ai",
                "3-AI Squad",
                "3-AI",
                ordered[:3],
                f"Balanced three-model council across {', '.join(ordered[:3])}.",
            )
        )
    presets.append(
        _make_squad_entry(
            "squad_all_ais",
            "All Configured AIs",
            "ALL",
            list(ordered),
            f"Full multi-AI council across all {len(ordered)} configured providers.",
        )
    )
    return presets


def clone_preset_to_custom_profile(
    preset: dict[str, Any],
    custom_name: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deep-copy a built-in preset into an unlocked custom profile with a custom_ slug id and optional overrides."""
    import copy

    cloned: dict[str, Any] = copy.deepcopy(preset) if isinstance(preset, dict) else {}
    original_id = str(cloned.get("id") or "").strip()
    base_label = str(cloned.get("label") or "Profile").strip() or "Profile"
    final_label = str(custom_name or "").strip() or f"{base_label} Custom"
    slug_tail = re.sub(r"[^a-z0-9]+", "_", final_label.lower()).strip("_") or "profile"
    if slug_tail.startswith("custom_") and len(slug_tail) > len("custom_"):
        custom_id = slug_tail
    else:
        custom_id = f"custom_{slug_tail}"

    cloned["id"] = custom_id
    cloned["label"] = final_label
    cloned["locked"] = False
    cloned["cloned_from"] = original_id
    if "default" in cloned:
        cloned["default"] = False

    if isinstance(overrides, dict) and overrides:
        has_explicit_locked = "locked" in overrides
        cloned.update(copy.deepcopy(overrides))
        if not has_explicit_locked:
            cloned["locked"] = False

    return cloned

