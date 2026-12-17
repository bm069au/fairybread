"""DPAPI-Backed App & Service API Connectors (Jellyfin, TMDB, Plex, Home Assistant, GitHub, Brave Search & Custom REST APIs).

All service API keys are stored encrypted in the local Windows DPAPI CredentialStore under `service:<service_id>`
and are NEVER injected into cloud LLM prompts. Fairybread executes service requests locally and returns sanitized results.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

from credential_store import CredentialStore
from palace_config import CONFIG_PATH, _read_raw_config, _write_raw_config


_IRC_FORMAT_COLOR_RE = re.compile(r"\x03\d{1,2}(?:,\d{1,2})?")
_IRC_FORMAT_HEX_COLOR_RE = re.compile(r"\x04(?:[0-9A-Fa-f]{6}(?:,[0-9A-Fa-f]{6})?)?")
_IRC_CONTROL_CHARS_RE = re.compile(r"[\x01\x02\x03\x04\x0f\x11\x16\x1d\x1e\x1f]")
_NICKSERV_CMD_RE = re.compile(
    r"^\s*(?:(?:/(?:msg|query)\s+|(?:msg|query)\s+)(?:nickserv|nickserve|ns)|/(?:nickserv|nickserve|ns)|(?:nickserv|nickserve|ns))\b(?:\s+(.*))?$",
    re.IGNORECASE | re.DOTALL,
)


def _strip_irc_formatting(text: Any) -> str:
    """Remove IRC mIRC color codes and formatting control bytes from text."""
    if text is None:
        return ""
    value = str(text)
    value = _IRC_FORMAT_COLOR_RE.sub("", value)
    value = _IRC_FORMAT_HEX_COLOR_RE.sub("", value)
    value = _IRC_CONTROL_CHARS_RE.sub("", value)
    return value


def _parse_nickserv_command(text: Any) -> tuple[bool, str]:
    """Return whether text addresses NickServ, plus its command arguments."""
    raw = _strip_irc_formatting(text).strip()
    if not raw:
        return False, ""
    match = _NICKSERV_CMD_RE.match(raw)
    if not match:
        return False, ""
    return True, (match.group(1) or "").strip()


def _mask_nickserv_notification(target: str, args: str) -> str:
    """Build a local command summary without exposing NickServ/ChanServ secrets."""
    clean_args = _strip_irc_formatting(args).strip()
    parts = clean_args.split()
    normalized_target = {
        "ns": "NickServ",
        "nickserv": "NickServ",
        "nickserve": "NickServ",
        "cs": "ChanServ",
        "chanserv": "ChanServ",
    }.get(str(target or "").casefold(), str(target or "").strip())
    if parts:
        verb = parts[0].casefold()
        sensitive_verbs = {
            "identify", "register", "confirm", "confirmemail", "resetpass",
            "entercode", "ghost", "recover", "release", "drop", "group",
        }
        if verb in sensitive_verbs:
            clean_args = f"{parts[0]} ********"
        elif verb == "set" and len(parts) > 1 and parts[1].casefold() == "password":
            clean_args = f"{parts[0]} {parts[1]} ********"
    return f"/msg {normalized_target} {clean_args}".rstrip()


def _extract_confirm_code(raw_text: Any) -> str:
    """Extract a clean passcode token from a bare code or full NickServ confirm line."""
    text = _strip_irc_formatting(raw_text).strip()
    if not text:
        return ""
    tokens = text.split()
    if not tokens:
        return ""
    for index, token in enumerate(tokens):
        if token.strip(":/,").casefold() == "confirm":
            if index + 1 < len(tokens):
                candidate = tokens[index + 1].strip(":/,")
                if candidate:
                    return candidate
            return ""
    leading = {"/msg", "msg", "/nickserv", "nickserv", "identify"}
    filtered = [
        tok.strip(":/,")
        for tok in tokens
        if tok.strip(":/,").casefold() not in leading
    ]
    if filtered:
        return filtered[-1]
    return ""


AUTH_STYLE_CHOICES: list[tuple[str, str]] = [
    ("jellyfin", 'Jellyfin / Emby Header (X-Emby-Token & MediaBrowser Token)'),
    ("bearer", 'Bearer Token (Authorization: Bearer <key>)'),
    ("x_api_key", 'X-Api-Key Header (X-Api-Key: <key>)'),
    ("x_plex_token", 'Plex Header (X-Plex-Token: <key>)'),
    ("x_subscription_token", 'Brave Header (X-Subscription-Token: <key>)'),
    ("tmdb", 'TMDB (Bearer v4 Token or ?api_key= v3 Key)'),
    ("query_api_key", 'URL Query Parameter (?api_key=<key>)'),
]

SERVICE_CONNECTOR_CATALOG: dict[str, dict[str, Any]] = {
    "jellyfin": {
        "display_name": "🎬 Jellyfin Media Server",
        "default_base_url": "http://localhost:8096",
        "auth_style": "jellyfin",
        "key_url": "http://localhost:8096/web/index.html#/dashboard/keys",
        "test_path": "/System/Info",
        "is_custom": False,
        "description": (
            "Local Jellyfin media server — inspect server status, libraries, shows/movies/episodes, "
            "missing NFO metadata, or trigger library scans (Dashboard → Advanced → API Keys → + New API Key)."
        ),
    },
    "tmdb": {
        "display_name": "🎞️ TMDB (The Movie Database)",
        "default_base_url": "https://api.themoviedb.org/3",
        "auth_style": "tmdb",
        "key_url": "https://www.themoviedb.org/settings/api",
        "test_path": "/configuration",
        "is_custom": False,
        "description": "Canonical TV & movie metadata lookup (episode titles, air dates, plots, and TMDB/IMDB IDs for NFO files).",
    },
    "plex": {
        "display_name": "📺 Plex Media Server",
        "default_base_url": "http://localhost:32400",
        "auth_style": "x_plex_token",
        "key_url": "https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/",
        "test_path": "/identity",
        "is_custom": False,
        "description": "Local Plex media server library inspection and refresh (X-Plex-Token).",
    },
    "home_assistant": {
        "display_name": "🏠 Home Assistant",
        "default_base_url": "http://homeassistant.local:8123",
        "auth_style": "bearer",
        "key_url": "http://homeassistant.local:8123/profile/security",
        "test_path": "/api/",
        "is_custom": False,
        "description": "Local Home Assistant smart-home states, sensors, and automation service calls (Long-Lived Access Token).",
    },
    "github": {
        "display_name": "🐙 GitHub API (Personal Access Token)",
        "default_base_url": "https://api.github.com",
        "auth_style": "bearer",
        "key_url": "https://github.com/settings/tokens",
        "test_path": "/user",
        "is_custom": False,
        "description": "GitHub REST API for repository, issue, pull request, and release inspection.",
    },
    "brave_search": {
        "display_name": "🔎 Brave Search API",
        "default_base_url": "https://api.search.brave.com",
        "auth_style": "x_subscription_token",
        "key_url": "https://api-dashboard.search.brave.com/app/keys",
        "test_path": "/res/v1/web/search?q=Fairybread&count=1",
        "is_custom": False,
        "description": "Optional commercial web search API index (X-Subscription-Token).",
    },
    "custom_1": {
        "display_name": "⚙ Custom Service 1 (Sonarr / Radarr / Local API)",
        "default_base_url": "http://localhost:8989",
        "auth_style": "x_api_key",
        "key_url": "",
        "test_path": "/",
        "is_custom": True,
        "description": "Custom local or web REST API slot 1 (set your own Name, Base URL, Auth style, and API key).",
    },
    "custom_2": {
        "display_name": "⚙ Custom Service 2",
        "default_base_url": "http://localhost:7878",
        "auth_style": "x_api_key",
        "key_url": "",
        "test_path": "/",
        "is_custom": True,
        "description": "Custom local or web REST API slot 2 (set your own Name, Base URL, Auth style, and API key).",
    },
    "custom_3": {
        "display_name": "⚙ Custom Service 3",
        "default_base_url": "http://localhost:8080",
        "auth_style": "bearer",
        "key_url": "",
        "test_path": "/",
        "is_custom": True,
        "description": "Custom local or web REST API slot 3 (set your own Name, Base URL, Auth style, and API key).",
    },
}


def get_service_cred_key(service_id: str) -> str:
    clean = str(service_id or "").strip().lower()
    return f"service:{clean}"


def load_service_connectors_config(config_path: Path = CONFIG_PATH) -> dict[str, dict[str, Any]]:
    raw = _read_raw_config(config_path)
    saved = raw.get("service_connectors") if isinstance(raw.get("service_connectors"), dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for sid, meta in SERVICE_CONNECTOR_CATALOG.items():
        entry = saved.get(sid) if isinstance(saved.get(sid), dict) else {}
        out[sid] = {
            "enabled": bool(entry.get("enabled", True)),
            "base_url": str(entry.get("base_url") or meta["default_base_url"]).strip().rstrip("/"),
            "custom_name": str(entry.get("custom_name") or "").strip(),
            "auth_style": str(entry.get("auth_style") or meta["auth_style"]).strip().lower(),
        }
    return out


def save_service_connector_config(
    service_id: str,
    *,
    enabled: bool = True,
    base_url: str = "",
    custom_name: str = "",
    auth_style: str = "",
    config_path: Path = CONFIG_PATH,
) -> None:
    sid = str(service_id or "").strip().lower()
    if sid not in SERVICE_CONNECTOR_CATALOG:
        return
    meta = SERVICE_CONNECTOR_CATALOG[sid]
    raw = _read_raw_config(config_path)
    sec = raw.get("service_connectors")
    if not isinstance(sec, dict):
        sec = {}
    sec[sid] = {
        "enabled": bool(enabled),
        "base_url": str(base_url or meta["default_base_url"]).strip().rstrip("/"),
        "custom_name": str(custom_name or "").strip(),
        "auth_style": str(auth_style or meta["auth_style"]).strip().lower(),
    }
    raw["service_connectors"] = sec
    _write_raw_config(raw, config_path)


def is_service_connector_configured(
    service_id: str,
    *,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
) -> bool:
    sid = str(service_id or "").strip().lower()
    if sid not in SERVICE_CONNECTOR_CATALOG:
        return False
    cfgs = load_service_connectors_config(config_path)
    entry = cfgs.get(sid, {})
    if not entry.get("enabled", True) or not entry.get("base_url"):
        return False
    store = credential_store or CredentialStore()
    return bool((store.get_api_key(get_service_cred_key(sid)) or "").strip())


def list_active_service_connectors(
    *,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
) -> list[dict[str, Any]]:
    store = credential_store or CredentialStore()
    cfgs = load_service_connectors_config(config_path)
    active: list[dict[str, Any]] = []
    for sid, meta in SERVICE_CONNECTOR_CATALOG.items():
        entry = cfgs.get(sid, {})
        if not entry.get("enabled", True):
            continue
        has_k = bool((store.get_api_key(get_service_cred_key(sid)) or "").strip())
        if not has_k:
            continue
        disp = entry.get("custom_name") or meta["display_name"]
        active.append({
            "service_id": sid,
            "display_name": disp,
            "base_url": entry.get("base_url") or meta["default_base_url"],
            "auth_style": entry.get("auth_style") or meta["auth_style"],
            "description": meta["description"],
        })
    return active


def _build_service_request(
    service_id: str,
    *,
    method: str = "GET",
    path: str = "/",
    query_params: dict[str, Any] | None = None,
    json_body: Any = None,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
) -> urllib_request.Request:
    sid = str(service_id or "").strip().lower()
    if sid not in SERVICE_CONNECTOR_CATALOG:
        raise ValueError(f"Unknown service connector '{service_id}'.")
    meta = SERVICE_CONNECTOR_CATALOG[sid]
    cfgs = load_service_connectors_config(config_path)
    entry = cfgs.get(sid, {})
    base_url = str(entry.get("base_url") or meta["default_base_url"]).strip().rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        raise ValueError(f"Service '{sid}' Base URL must start with http:// or https://.")
    store = credential_store or CredentialStore()
    api_key = (store.get_api_key(get_service_cred_key(sid)) or "").strip()
    allow_anon_public_github = sid == "github" and method.upper() == "GET" and not api_key
    if not api_key and not allow_anon_public_github:
        raise ValueError(f"No API key configured for '{meta['display_name']}'. Add it in Options → Providers → Option 3.")

    clean_path = str(path or "/").strip()
    if not clean_path.startswith("/"):
        clean_path = "/" + clean_path
    full_url = base_url + clean_path

    params = dict(query_params or {})
    auth_style = str(entry.get("auth_style") or meta["auth_style"]).strip().lower()
    headers: dict[str, str] = {
        "User-Agent": "Fairybread/0.95",
        "Accept": "application/json, text/plain;q=0.9, */*;q=0.5",
    }

    if auth_style == "jellyfin":
        headers["X-Emby-Token"] = api_key
        headers["Authorization"] = (
            f'MediaBrowser Client="Fairybread", Device="WindowsPC", '
            f'DeviceId="FairybreadDesktop", Version="0.95", Token="{api_key}"'
        )
    elif auth_style == "bearer":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
    elif auth_style == "x_api_key":
        headers["X-Api-Key"] = api_key
    elif auth_style == "x_plex_token":
        headers["X-Plex-Token"] = api_key
    elif auth_style == "x_subscription_token":
        headers["X-Subscription-Token"] = api_key
    elif auth_style == "tmdb":
        if len(api_key) > 45 or "." in api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        else:
            params["api_key"] = api_key
    elif auth_style == "query_api_key":
        params["api_key"] = api_key
    else:
        headers["Authorization"] = f"Bearer {api_key}"

    if params:
        sep = "&" if "?" in full_url else "?"
        full_url = full_url + sep + urllib_parse.urlencode(params)

    data_bytes = None
    if json_body is not None:
        data_bytes = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    return urllib_request.Request(full_url, data=data_bytes, headers=headers, method=method.upper())


def call_service_connector(
    service_id: str,
    *,
    method: str = "GET",
    path: str = "/",
    query_params: dict[str, Any] | None = None,
    json_body: Any = None,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Execute a local HTTP request against a configured service connector using its DPAPI-stored API key."""
    try:
        req = _build_service_request(
            service_id,
            method=method,
            path=path,
            query_params=query_params,
            json_body=json_body,
            config_path=config_path,
            credential_store=credential_store,
        )
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read(512_000).decode("utf-8", errors="replace")
        parsed: Any = None
        if raw.strip().startswith(("{", "[")):
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = None
        return {
            "ok": 200 <= status < 300,
            "status_code": status,
            "data": parsed,
            "text": raw[:12_000],
            "error": "",
        }
    except urllib_error.HTTPError as exc:
        body_txt = ""
        try:
            body_txt = exc.read(4096).decode("utf-8", errors="replace")
        except Exception:
            pass
        err_msg = f"HTTP {exc.code}: {exc.reason} {body_txt[:240]}".strip()
        if str(service_id or "").strip().lower() == "github" and int(exc.code) in {401, 403, 404}:
            store_chk = credential_store or CredentialStore()
            if not (store_chk.get_api_key(get_service_cred_key("github")) or "").strip():
                err_msg += " (Anonymous GitHub API request — if this is a private repository or rate-limited, add a GitHub PAT in Options → Providers → Option 3.)"
        return {
            "ok": False,
            "status_code": int(exc.code),
            "data": None,
            "text": body_txt,
            "error": err_msg,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status_code": 0,
            "data": None,
            "text": "",
            "error": str(exc),
        }


def test_service_connector(
    service_id: str,
    *,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Test connectivity and authentication for a configured service connector."""
    sid = str(service_id or "").strip().lower()
    if sid not in SERVICE_CONNECTOR_CATALOG:
        return {"ok": False, "summary": f"Unknown service '{service_id}'."}
    meta = SERVICE_CONNECTOR_CATALOG[sid]
    cfgs = load_service_connectors_config(config_path)
    entry = cfgs.get(sid, {})
    disp = entry.get("custom_name") or meta["display_name"]
    base_url = entry.get("base_url") or meta["default_base_url"]

    if sid == "jellyfin":
        info_res = call_service_connector(
            "jellyfin",
            method="GET",
            path="/System/Info",
            config_path=config_path,
            credential_store=credential_store,
            timeout=timeout,
        )
        if not info_res["ok"]:
            return {
                "ok": False,
                "summary": f"Jellyfin test failed at {base_url}: {info_res['error'] or 'Check server URL and API key.'}",
            }
        data = info_res.get("data") if isinstance(info_res.get("data"), dict) else {}
        srv_name = str(data.get("ServerName") or "Jellyfin").strip()
        ver = str(data.get("Version") or "?").strip()
        vf_res = call_service_connector(
            "jellyfin",
            method="GET",
            path="/Library/VirtualFolders",
            config_path=config_path,
            credential_store=credential_store,
            timeout=timeout,
        )
        libs: list[str] = []
        if vf_res["ok"] and isinstance(vf_res.get("data"), list):
            for item in vf_res["data"]:
                if isinstance(item, dict) and item.get("Name"):
                    libs.append(str(item["Name"]))
        lib_note = f" · Libraries ({len(libs)}): {', '.join(libs[:8])}" if libs else ""
        return {
            "ok": True,
            "summary": f"✓ Connected to Jellyfin v{ver} ({srv_name}) at {base_url}{lib_note}",
        }

    test_path = str(meta.get("test_path") or "/")
    res = call_service_connector(
        sid,
        method="GET",
        path=test_path,
        config_path=config_path,
        credential_store=credential_store,
        timeout=timeout,
    )
    if res["ok"]:
        return {"ok": True, "summary": f"✓ Connected to {disp} at {base_url} (HTTP {res['status_code']})"}
    return {"ok": False, "summary": f"Connection failed for {disp} at {base_url}: {res['error']}"}


def jellyfin_get_status(
    *,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
) -> str:
    """Return a structured plain-text summary of the local Jellyfin server and its configured libraries."""
    info_res = call_service_connector(
        "jellyfin",
        method="GET",
        path="/System/Info",
        config_path=config_path,
        credential_store=credential_store,
    )
    if not info_res["ok"]:
        return f"[JELLYFIN ERROR]: {info_res['error']}"
    info = info_res.get("data") if isinstance(info_res.get("data"), dict) else {}
    vf_res = call_service_connector(
        "jellyfin",
        method="GET",
        path="/Library/VirtualFolders",
        config_path=config_path,
        credential_store=credential_store,
    )
    counts_res = call_service_connector(
        "jellyfin",
        method="GET",
        path="/Items/Counts",
        config_path=config_path,
        credential_store=credential_store,
    )
    counts = counts_res.get("data") if (counts_res["ok"] and isinstance(counts_res.get("data"), dict)) else {}
    lines = [
        f"[JELLYFIN SERVER STATUS]:",
        f"- Server Name: {info.get('ServerName', 'Jellyfin')}",
        f"- Version: {info.get('Version', '?')} (OS: {info.get('OperatingSystemDisplayName') or info.get('OperatingSystem', '?')})",
    ]
    if counts:
        lines.append(
            f"- Item Counts: Movies={counts.get('MovieCount', 0)}, Series={counts.get('SeriesCount', 0)}, "
            f"Episodes={counts.get('EpisodeCount', 0)}, Songs={counts.get('SongCount', 0)}"
        )
    if vf_res["ok"] and isinstance(vf_res.get("data"), list):
        lines.append("- Configured Libraries:")
        for vf in vf_res["data"]:
            if not isinstance(vf, dict):
                continue
            locs = ", ".join(str(x) for x in (vf.get("Locations") or []))
            lines.append(f"  * {vf.get('Name', '?')} (Type: {vf.get('CollectionType', 'mixed')} | Folders: {locs})")
    return "\n".join(lines)


import queue as _irc_queue
import re as _irc_re
import socket as _irc_socket
import ssl as _irc_ssl
import threading as _irc_threading
import time as _irc_time

from palace_config import (
    FAIRYBREAD_VERSION,
    IRC_RIZON_CHANNEL,
    IRC_RIZON_HOST,
    IRC_RIZON_PORT,
    IRC_REGISTER_WAIT_SECONDS,
)


class RizonIrcClient:
    """TLS-only Rizon IRC client; chat and protocol state remain in RAM."""

    _PREFIX_RANK = {"~": 0, "&": 1, "@": 2, "%": 3, "+": 4}
    _MODE_PREFIX = {"q": "~", "a": "&", "o": "@", "h": "%", "v": "+"}
    _MODE_TAKES_ARG = frozenset("beIkqlqaohv")

    def __init__(
        self,
        nick: str,
        password: str = "",
        email: str = "",
        *,
        host: str = IRC_RIZON_HOST,
        port: int = IRC_RIZON_PORT,
        channel: str = IRC_RIZON_CHANNEL,
        wait_seconds: int = IRC_REGISTER_WAIT_SECONDS,
        on_status=None,
        on_notice=None,
        on_channel_message=None,
        on_users_changed=None,
        on_countdown_tick=None,
        on_need_confirmation=None,
        on_error=None,
        on_disconnected=None,
        is_first_time: bool | None = None,
        join_delay_seconds: float = 5.0,
        on_password_error=None,
        on_auth_confirmed=None,
        on_nick_in_use=None,
    ):
        self.nick, self.password, self.email = nick, password, email
        self.host, self.port, self.channel = host, port, channel
        self.wait_seconds = wait_seconds
        self.is_first_time = (
            bool(str(email or "").strip())
            if is_first_time is None
            else bool(is_first_time)
        )
        self.join_delay_seconds = max(0.0, float(join_delay_seconds))
        self.on_status = on_status
        self.on_notice = on_notice
        self.on_channel_message = on_channel_message
        self.on_users_changed = on_users_changed
        self.on_countdown_tick = on_countdown_tick
        self.on_need_confirmation = on_need_confirmation
        self.on_error = on_error
        self.on_disconnected = on_disconnected
        self.on_password_error = on_password_error
        self.on_auth_confirmed = on_auth_confirmed
        self.on_nick_in_use = on_nick_in_use
        self.countdown_started_at = None
        self._registration_sent = False
        self._identified = False
        self._joined = False
        self._pending_join_at = None
        self._users = {}
        self._outbound = _irc_queue.Queue()
        self._stop_event = _irc_threading.Event()
        self._state_lock = _irc_threading.Lock()
        self._socket = None
        self._thread = None

    def _emit(self, callback, *args):
        if callback:
            try:
                callback(*args)
            except Exception:
                pass

    def send_raw(self, line: str) -> None:
        clean = str(line or "").replace("\r", "").replace("\n", "")
        if clean:
            self._outbound.put(clean)

    def send_slash_command(self, text: str) -> tuple[bool, str]:
        raw = _strip_irc_formatting(text).strip()
        if not raw.startswith("/"):
            return False, ""
        command, _, remainder = raw[1:].partition(" ")
        cmd = command.casefold()
        args = remainder.strip()
        if not cmd:
            return True, "Empty IRC command."

        if cmd in {"msg", "query"}:
            pieces = args.split(maxsplit=1)
            if len(pieces) < 2:
                return True, f"Usage: /{cmd} <target> <text>"
            target, message = pieces[0], pieces[1]
            target = {
                "nickserve": "NickServ", "ns": "NickServ",
                "nickserv": "NickServ", "cs": "ChanServ",
                "chanserv": "ChanServ",
            }.get(target.casefold(), target)
            if target.casefold() == "nickserv" and message.split(maxsplit=1)[0].casefold() == "confirm":
                self.confirm_registration(message)
            else:
                self.send_raw(f"PRIVMSG {target} :{message}")
            if target.casefold() in {"nickserv", "chanserv"}:
                return True, _mask_nickserv_notification(target, message)
            return True, f"Sent to {target}: {message}"

        if cmd in {"ns", "nickserv", "nickserve", "cs", "chanserv"}:
            target = "ChanServ" if cmd in {"cs", "chanserv"} else "NickServ"
            if not args:
                return True, f"Usage: /{cmd} <command>"
            if target == "NickServ" and args.split(maxsplit=1)[0].casefold() == "confirm":
                self.confirm_registration(args)
            else:
                self.send_raw(f"PRIVMSG {target} :{args}")
            return True, _mask_nickserv_notification(target, args)

        if cmd == "notice":
            pieces = args.split(maxsplit=1)
            if len(pieces) < 2:
                return True, "Usage: /notice <target> <text>"
            self.send_raw(f"NOTICE {pieces[0]} :{pieces[1]}")
            return True, f"Notice sent to {pieces[0]}."
        if cmd == "nick":
            if not args:
                return True, "Usage: /nick <newnick>"
            self.send_raw(f"NICK {args.split()[0]}")
            return True, f"Changing nickname to {args.split()[0]}."
        if cmd == "me":
            if not args:
                return True, "Usage: /me <action>"
            self.send_raw(f"PRIVMSG {self.channel} :\x01ACTION {args}\x01")
            return True, f"ACTION:{self.nick} {args}"
        if cmd == "join":
            channel = args.split()[0] if args else ""
            if not channel.startswith(("#", "&")):
                return True, "Usage: /join <#channel> (channel must start with # or &)."
            self.channel = channel
            self.send_raw(f"JOIN {channel}")
            return True, f"Joining {channel}."
        if cmd == "part":
            if args:
                self.send_raw(f"PART {self.channel} :{args}")
            else:
                self.send_raw(f"PART {self.channel}")
            return True, f"Leaving {self.channel}."
        if cmd == "whois":
            if not args:
                return True, "Usage: /whois <nick>"
            self.send_raw(f"WHOIS {args.split()[0]}")
            return True, f"Looking up {args.split()[0]}."
        if cmd == "topic":
            self.send_raw(f"TOPIC {self.channel} :{args}" if args else f"TOPIC {self.channel}")
            return True, f"Topic requested for {self.channel}." if not args else f"Topic updated for {self.channel}."
        if cmd == "mode":
            if not args:
                return True, "Usage: /mode <args>"
            self.send_raw(f"MODE {args}")
            return True, f"Mode sent: {args}"
        if cmd == "quit":
            self.send_raw(f"QUIT :{args or 'Fairybread disconnecting'}")
            self._stop_event.set()
            return True, "Disconnecting from IRC."
        if cmd in {"raw", "quote"}:
            if not args:
                return True, f"Usage: /{cmd} <line>"
            self.send_raw(args)
            return True, "Raw IRC command sent."

        return False, (
            f"Unknown IRC command: /{cmd}. Supported: /connect, /msg, /nickserv, "
            "/ns, /cs, /notice, /nick, /me, /join, /part, /whois, /topic, "
            "/mode, /quit, /raw, /login"
        )

    def send_channel_message(self, text: str) -> None:
        if str(text or "").lstrip().startswith("/"):
            handled, notice_text = self.send_slash_command(text)
            if handled and notice_text:
                self._emit(self.on_notice, self.nick, notice_text)
            return
        is_nickserv, args = _parse_nickserv_command(text)
        if is_nickserv:
            if args and args.split(maxsplit=1)[0].casefold() == "confirm":
                self.confirm_registration(args)
            elif args:
                self.send_raw(f"PRIVMSG NickServ :{args}")
            if args:
                self._emit(self.on_notice, self.nick, _mask_nickserv_notification("NickServ", args))
            return
        self.send_raw(f"PRIVMSG {self.channel} :{_strip_irc_formatting(text)}")

    def confirm_registration(self, code: str) -> None:
        clean_code = _extract_confirm_code(code)
        if clean_code:
            self.send_raw(f"PRIVMSG NickServ :CONFIRM {clean_code}")

    def connect(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        with self._state_lock:
            self._joined = False
            self._registration_sent = False
            self._identified = False
            self._pending_join_at = None
            self.countdown_started_at = None
            self._users.clear()
        self._thread = _irc_threading.Thread(
            target=self._worker, name="RizonIrcClient", daemon=True
        )
        self._thread.start()

    def disconnect(self) -> None:
        thread = self._thread
        if thread and thread.is_alive():
            self.send_raw("QUIT :Fairybread disconnecting")
        self._stop_event.set()
        if (
            thread
            and thread.is_alive()
            and thread is not _irc_threading.current_thread()
        ):
            thread.join(timeout=2.0)

    def _worker(self) -> None:
        sock = None
        try:
            context = _irc_ssl.create_default_context()
            context.check_hostname = True
            context.verify_mode = _irc_ssl.CERT_REQUIRED
            raw_sock = _irc_socket.create_connection((self.host, self.port), timeout=15)
            sock = context.wrap_socket(raw_sock, server_hostname=self.host)
            sock.settimeout(0.25)
            with self._state_lock:
                self._socket = sock
            self._write_line(sock, f"NICK {self.nick}")
            self._write_line(sock, f"USER {self.nick or 'Fairybread'} 0 * :Fairybread")
            self._emit(self.on_status, f"Connected securely to {self.host}:{self.port}")
            pending = b""
            while True:
                while True:
                    try:
                        command = self._outbound.get_nowait()
                    except _irc_queue.Empty:
                        break
                    self._write_line(sock, command)
                if self._stop_event.is_set():
                    break
                try:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    pending += chunk
                    while b"\n" in pending:
                        raw_line, pending = pending.split(b"\n", 1)
                        self.handle_server_line(
                            raw_line.rstrip(b"\r").decode("utf-8", errors="replace")
                        )
                    self.check_registration_timer()
                except _irc_socket.timeout:
                    self.check_registration_timer()
        except Exception as exc:
            if not self._stop_event.is_set():
                self._emit(self.on_error, str(exc))
        finally:
            with self._state_lock:
                self._socket = None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self._emit(self.on_disconnected)

    @staticmethod
    def _write_line(sock, line: str) -> None:
        text = str(line or "")
        if "\r" in text or "\n" in text:
            raise ValueError("IRC command contains a line break")
        sock.sendall((text + "\r\n").encode("utf-8"))

    def check_registration_timer(self, now: float | None = None) -> None:
        current = _irc_time.time() if now is None else now
        if not self.is_first_time:
            with self._state_lock:
                pending_join_at = self._pending_join_at
                should_join = (
                    pending_join_at is not None
                    and not self._joined
                    and current >= pending_join_at
                )
                if should_join:
                    self._pending_join_at = None
                    self._joined = True
            if should_join:
                self.send_raw(f"JOIN {self.channel}")
                self._emit(self.on_status, f"Joining {self.channel}")
            return

        with self._state_lock:
            started = self.countdown_started_at
            if started is None:
                return
            elapsed = max(0.0, current - started)
            remaining = max(0, int(self.wait_seconds - elapsed))
            should_register = (
                elapsed >= self.wait_seconds
                and not self._registration_sent
                and not self._identified
            )
            if should_register:
                self._registration_sent = True
        self._emit(self.on_countdown_tick, remaining)
        if should_register:
            self.send_raw(
                f"PRIVMSG NickServ :REGISTER {self.password} {self.email}"
            )

    def _on_auth_confirmed(self) -> None:
        with self._state_lock:
            self._identified = True
        self._emit(self.on_status, "NickServ authentication / registration confirmed successfully.")

    def _on_nick_in_use(self, nick: str, err_msg: str) -> None:
        with self._state_lock:
            self._registration_sent = False
        self._emit(self.on_error, err_msg)

    def _on_password_error(self, text: str) -> None:
        with self._state_lock:
            self._identified = False
        self._emit(self.on_error, f"NickServ password error: {text}")

    def _notify_users(self) -> None:
        with self._state_lock:
            users = list(self._users.values())
        users.sort(key=lambda item: (
            min((self._PREFIX_RANK[p] for p in item[0] if p in self._PREFIX_RANK), default=5),
            item[1].casefold(),
        ))
        self._emit(self.on_users_changed, [prefix + nick for prefix, nick in users])

    def handle_server_line(self, raw_line: str) -> None:
        line = (raw_line or "").rstrip("\r\n")
        if not line:
            return
        match = _irc_re.match(r"^(?::(\S+)\s+)?(\S+)(?:\s+(.*))?$", line)
        if not match:
            return
        source, command, rest = match.groups()
        command = command.upper()
        clean_rest = (rest or "").lstrip()
        if clean_rest.startswith(":"):
            params = []
            trailing = clean_rest[1:]
        else:
            before_trailing, sep, trailing = clean_rest.partition(" :")
            params = before_trailing.split() if before_trailing else []
            trailing = trailing if sep else ""
        sender = source.split("!", 1)[0] if source else ""

        if command == "PING":
            token = trailing or (params[0] if params else "")
            if token:
                self.send_raw(f"PONG :{token}")
            return

        if command in {"001", "376", "422"}:
            if self.is_first_time:
                with self._state_lock:
                    join = not self._joined
                    self._joined = True
                    if self.countdown_started_at is None:
                        self.countdown_started_at = _irc_time.time()
                        start_countdown = True
                    else:
                        start_countdown = False
                if join:
                    self.send_raw(f"JOIN {self.channel}")
                    self._emit(self.on_status, f"Joining {self.channel}")
                if start_countdown:
                    self._emit(self.on_countdown_tick, self.wait_seconds)
            else:
                with self._state_lock:
                    should_start = not self._joined and self._pending_join_at is None
                    identify = bool(self.password) and not self._identified
                    if identify:
                        self._identified = True
                    join_now = should_start and self.join_delay_seconds <= 0
                    if join_now:
                        self._joined = True
                    elif should_start:
                        self._pending_join_at = _irc_time.time() + self.join_delay_seconds
                if identify:
                    self.send_raw(f"PRIVMSG NickServ :IDENTIFY {self.password}")
                if join_now:
                    self.send_raw(f"JOIN {self.channel}")
                    self._emit(self.on_status, f"Joining {self.channel}")
                elif should_start:
                    self._emit(self.on_status, "Identifying with NickServ before joining...")
            return

        if command in {"433", "436"}:
            with self._state_lock:
                self.countdown_started_at = None
            self._emit(self.on_countdown_tick, 0)
            err_msg = (
                f"Nickname '{self.nick}' is already in use or has a collision. "
                "Choose another nickname."
            )
            self._emit(self.on_nick_in_use, self.nick, err_msg)
            self._emit(self.on_error, err_msg)
            return

        if command == "NOTICE":
            text = _strip_irc_formatting(trailing or (params[-1] if params else ""))
            self._emit(self.on_notice, sender, text)
            if sender.casefold() == "nickserv":
                lowered = text.casefold()
                completion_phrases = (
                    "registered under your account",
                    "confirmed",
                    "email address has been confirmed",
                    "now identified",
                    "password accepted",
                    "you are now recognized",
                    "has been reset",
                )
                is_confirmed_notice = (
                    "not confirmed" not in lowered
                    and any(phrase in lowered for phrase in completion_phrases)
                )
                if is_confirmed_notice:
                    self._emit(self.on_auth_confirmed)
                    with self._state_lock:
                        should_join = not self._joined and self._pending_join_at is not None
                        if should_join:
                            self._pending_join_at = None
                            self._joined = True
                    if should_join:
                        self.send_raw(f"JOIN {self.channel}")
                        self._emit(self.on_status, f"Joining {self.channel}")

                if any(
                    phrase in lowered
                    for phrase in ("password incorrect", "invalid password", "access denied")
                ):
                    self._emit(self.on_password_error, text)

                needs_confirmation = (
                    "not confirmed" not in lowered
                    and "confirm" in lowered
                    and (
                        self.is_first_time
                        or "passcode" in lowered
                        or "confirmemail" in lowered
                    )
                )
                if needs_confirmation and not is_confirmed_notice:
                    self._emit(self.on_need_confirmation, text)

                if "registered and protected" in lowered or "identify" in lowered:
                    with self._state_lock:
                        self.countdown_started_at = None
                        identify = bool(self.password) and not self._identified
                        if identify:
                            self._identified = True
                    self._emit(self.on_countdown_tick, 0)
                    if identify:
                        self.send_raw(f"PRIVMSG NickServ :IDENTIFY {self.password}")
            return

        if command == "PRIVMSG":
            target = params[0] if params else ""
            text = trailing or (params[-1] if len(params) > 1 else "")
            if text == "\x01VERSION\x01":
                self.send_raw(
                    f"NOTICE {sender} :\x01VERSION Fairybread v{FAIRYBREAD_VERSION} (Windows)\x01"
                )
            elif target.casefold() == self.channel.casefold():
                if text.startswith("\x01ACTION ") and text.endswith("\x01"):
                    action = _strip_irc_formatting(text[len("\x01ACTION "):-1]).strip()
                    self._emit(self.on_channel_message, sender, f"* {action}")
                elif not (text.startswith("\x01") and text.endswith("\x01")):
                    self._emit(self.on_channel_message, sender, _strip_irc_formatting(text))
            elif target.casefold() != self.channel.casefold() and not (
                text.startswith("\x01") and text.endswith("\x01")
            ):
                clean_text = _strip_irc_formatting(text)
                self._emit(self.on_notice, sender, f"[PM from {sender}]: {clean_text}")
            return

        if command in {"311", "312", "313", "317", "318", "319", "332", "401", "404"}:
            detail_parts = params[1:] + ([trailing] if trailing else [])
            detail = _strip_irc_formatting(" ".join(detail_parts))
            self._emit(self.on_notice, sender, detail)
            return

        if command == "353":
            names = trailing or (params[-1] if params else "")
            with self._state_lock:
                for entry in names.split():
                    index = 0
                    while index < len(entry) and entry[index] in self._PREFIX_RANK:
                        index += 1
                    nick = entry[index:]
                    if nick:
                        self._users[nick.casefold()] = (entry[:index], nick)
            self._notify_users()
            return

        if command == "366":
            self._notify_users()
            return

        if command in {"JOIN", "PART"}:
            channel = (params[0] if params else "") or trailing
            if channel.casefold() == self.channel.casefold():
                with self._state_lock:
                    if command == "JOIN":
                        self._users[sender.casefold()] = ("", sender)
                    else:
                        self._users.pop(sender.casefold(), None)
                self._notify_users()
            return

        if command == "QUIT":
            with self._state_lock:
                changed = self._users.pop(sender.casefold(), None) is not None
            if changed:
                self._notify_users()
            return

        if command == "NICK":
            new_nick = trailing or (params[0] if params else "")
            with self._state_lock:
                old = self._users.pop(sender.casefold(), None)
                if old and new_nick:
                    self._users[new_nick.casefold()] = (old[0], new_nick)
                if sender.casefold() == self.nick.casefold() and new_nick:
                    self.nick = new_nick
            if old:
                self._notify_users()
            return

        if command == "MODE" and len(params) >= 2:
            if params[0].casefold() != self.channel.casefold():
                return
            adding = True
            args = iter(params[2:])
            changed = False
            with self._state_lock:
                for mode in params[1]:
                    if mode == "+":
                        adding = True
                    elif mode == "-":
                        adding = False
                    elif mode in self._MODE_TAKES_ARG:
                        arg = next(args, "")
                        prefix = self._MODE_PREFIX.get(mode)
                        user = self._users.get(arg.casefold()) if prefix else None
                        if user:
                            current, nick = user
                            if adding and prefix not in current:
                                current += prefix
                            elif not adding:
                                current = current.replace(prefix, "")
                            self._users[arg.casefold()] = (current, nick)
                            changed = True
            if changed:
                self._notify_users()


def jellyfin_search_items(
    query: str,
    *,
    limit: int = 25,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
) -> str:
    """Search Jellyfin items (or fetch recent additions when query is 'recent'/'latest')."""
    clean_q = (query or "").strip()
    is_recent = clean_q.lower() in {"", "recent", "latest", "new", "all"}
    params: dict[str, Any] = {
        "Recursive": "true",
        "IncludeItemTypes": "Series,Movie,Season,Episode",
        "Fields": "Path,ProductionYear,Overview,ProviderIds",
        "Limit": str(max(1, min(100, int(limit or 25)))),
    }
    if is_recent:
        params["SortBy"] = "DateCreated"
        params["SortOrder"] = "Descending"
    else:
        params["SearchTerm"] = clean_q

    res = call_service_connector(
        "jellyfin",
        method="GET",
        path="/Items",
        query_params=params,
        config_path=config_path,
        credential_store=credential_store,
    )
    if not res["ok"]:
        return f"[JELLYFIN SEARCH ERROR]: {res['error']}"
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    items = data.get("Items") if isinstance(data.get("Items"), list) else []
    total = data.get("TotalRecordCount", len(items))
    header = (
        f"[JELLYFIN RECENT ITEMS (Showing {len(items)} of {total} total)]:"
        if is_recent
        else f"[JELLYFIN SEARCH RESULTS for '{clean_q}' (Showing {len(items)} of {total} matches)]:"
    )
    if not items:
        return f"{header}\nNo matching items found in Jellyfin."
    lines = [header]
    for idx, it in enumerate(items, 1):
        if not isinstance(it, dict):
            continue
        name = str(it.get("Name") or "Untitled")
        itype = str(it.get("Type") or "Item")
        year = it.get("ProductionYear")
        series_name = str(it.get("SeriesName") or "").strip()
        path_s = str(it.get("Path") or "").strip()
        pids = it.get("ProviderIds") if isinstance(it.get("ProviderIds"), dict) else {}
        pid_str = ", ".join(f"{k}={v}" for k, v in pids.items()) if pids else "none"
        label = f"{series_name} — {name}" if series_name else name
        yr_txt = f" ({year})" if year else ""
        lines.append(f"{idx}. [{itype}] {label}{yr_txt} | External IDs: {pid_str}" + (f" | Path: {path_s}" if path_s else ""))
    return "\n".join(lines)


def jellyfin_refresh_library(
    *,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
) -> str:
    """Trigger a full Jellyfin library scan (`POST /Library/Refresh`)."""
    res = call_service_connector(
        "jellyfin",
        method="POST",
        path="/Library/Refresh",
        config_path=config_path,
        credential_store=credential_store,
    )
    if res["ok"]:
        return "[JELLYFIN REFRESH RESULT]: ✓ Successfully triggered Jellyfin library scan/refresh."
    return f"[JELLYFIN REFRESH ERROR]: {res['error']}"


def format_service_connectors_status_for_prompt(
    *,
    config_path: Path = CONFIG_PATH,
    credential_store: CredentialStore | None = None,
) -> str:
    """Return a prompt block informing Council AIs which local/web service APIs are active (never exposes keys)."""
    active = list_active_service_connectors(config_path=config_path, credential_store=credential_store)
    if not active:
        return (
            "=== [FAIRYBREAD APP & SERVICE API CONNECTORS] ===\n"
            "- No App/Service API connectors (such as Jellyfin, TMDB, Plex, or Home Assistant) have an API key saved yet.\n"
            "- If the user asks to connect Jellyfin or another external app API key, tell them to open "
            "`Tools → Options (Alt+F12) → Providers → AI Keys & Models` and scroll to "
            "`Option 3 — App & Service API Keys (Jellyfin, Media & Custom APIs)` to paste their key into the Windows DPAPI vault."
        )
    lines = [
        "=== [FAIRYBREAD APP & SERVICE API CONNECTORS — LIVE LOCAL TOOLS] ===",
        "The following user service APIs are authenticated in Fairybread's local Windows DPAPI vault (raw keys are kept private and injected locally by Fairybread):",
    ]
    for item in active:
        lines.append(f"- {item['display_name']} (`{item['service_id']}` at `{item['base_url']}`): {item['description']}")
    if any(x["service_id"] == "jellyfin" for x in active):
        lines.extend([
            "Jellyfin Silent Action Tags (put tag on its own line; Fairybread runs it locally and hands you the result to summarize in plain English):",
            "  * Check server info, item counts & library folders: `[JELLYFIN_STATUS]`",
            "  * Search shows/movies/episodes (or `query=\"recent\"` for newest additions): `[JELLYFIN_SEARCH query=\"...\"]`",
            "  * Trigger a Jellyfin library scan/refresh: `[JELLYFIN_REFRESH]`",
        ])
    lines.append(
        'Generic Service REST Call Tag (works for any configured service above): '
        '`[SERVICE_API service="<service_id>" method="GET" path="/endpoint"]`'
    )
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# Patch 3A-2: Live Support Window (FAIRYBREAD LIVE SUPPORT — Login Portal)
# ---------------------------------------------------------------------------
from datetime import datetime

from palace_config import (
    IRC_RIZON_CHANNEL,
    IRC_RIZON_HOST,
    IRC_RIZON_PORT,
    clear_irc_credentials,
    load_irc_credentials,
    save_irc_credentials,
)

try:
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtWidgets import (
        QButtonGroup,
        QCheckBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QPushButton,
        QRadioButton,
        QSplitter,
        QStackedWidget,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
    _HAS_PYSIDE6 = True
except ImportError:
    _HAS_PYSIDE6 = False

    class QWidget:
        def __init__(self, parent=None, *args, **kwargs):
            self._parent = parent

        def setWindowFlags(self, flags):
            pass

        def windowFlags(self):
            return 0

        def setWindowTitle(self, title):
            pass

        def setStyleSheet(self, style):
            pass

        def resize(self, w, h):
            pass

        def show(self):
            pass

        def close(self):
            pass

        def closeEvent(self, event):
            pass

    class QObject:
        pass

    def Signal(*args, **kwargs):
        return None

class _DummySignal:
    """Signal stand-in for pure CLI mode when PySide6 is unavailable."""

    def __init__(self):
        self._handlers = []

    def connect(self, fn):
        if callable(fn):
            self._handlers.append(fn)

    def emit(self, *args, **kwargs):
        for fn in list(self._handlers):
            try:
                fn(*args, **kwargs)
            except Exception:
                pass

if _HAS_PYSIDE6:

    class _IrcUiBridge(QObject):
        status_sig = Signal(str)
        notice_sig = Signal(str)
        channel_msg_sig = Signal(str, str)
        users_sig = Signal(list)
        countdown_sig = Signal(int)
        need_confirm_sig = Signal(str)
        error_sig = Signal(str)
        disconnected_sig = Signal(str)
        password_error_sig = Signal(str)
        auth_confirmed_sig = Signal()
        nick_in_use_sig = Signal(str, str)

else:

    class _IrcUiBridge:
        def __init__(self):
            self.status_sig = _DummySignal()
            self.notice_sig = _DummySignal()
            self.channel_msg_sig = _DummySignal()
            self.users_sig = _DummySignal()
            self.countdown_sig = _DummySignal()
            self.need_confirm_sig = _DummySignal()
            self.error_sig = _DummySignal()
            self.disconnected_sig = _DummySignal()
            self.password_error_sig = _DummySignal()
            self.auth_confirmed_sig = _DummySignal()
            self.nick_in_use_sig = _DummySignal()

class LiveSupportWindow(QWidget):
    """Top-level floating Live Support portal for Fairybread on Rizon IRC."""

    def __init__(self, parent=None):
        if _HAS_PYSIDE6:
            super().__init__(None, Qt.WindowType.Window)
        else:
            super().__init__(parent=None)

        self.setWindowTitle("FAIRYBREAD LIVE SUPPORT — Login Portal")
        self.resize(900, 640)

        if _HAS_PYSIDE6:
            self.setStyleSheet(
                """
                QWidget {
                    background-color: #0d1117;
                    color: #e6edf3;
                    font-family: 'Segoe UI', system-ui, sans-serif;
                    font-size: 13px;
                }
                QStackedWidget, QSplitter {
                    background-color: #0d1117;
                }
                QLineEdit, QTextEdit, QListWidget {
                    background-color: #131720;
                    border: 1px solid #262c3a;
                    border-radius: 6px;
                    padding: 6px;
                    color: #e6edf3;
                }
                QPushButton {
                    background-color: #1f2430;
                    border: 1px solid #262c3a;
                    border-radius: 6px;
                    padding: 6px 14px;
                    color: #e6edf3;
                    font-weight: 600;
                }
                QPushButton:hover {
                    background-color: #262c3a;
                    border-color: #3b4252;
                }
                QPushButton:pressed {
                    background-color: #131720;
                }
                QCheckBox {
                    color: #8b949e;
                }
                QScrollBar:vertical {
                    background-color: #0d1117;
                    width: 12px;
                    margin: 0px;
                }
                QScrollBar::handle:vertical {
                    background-color: #30363d;
                    min-height: 24px;
                    border-radius: 4px;
                }
                QScrollBar::handle:vertical:hover {
                    background-color: #484f58;
                }
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                    background: none;
                    height: 0px;
                }
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                    background: none;
                }
                """
            )

        self.client = None
        self._need_confirm = False
        self._pending_creds = None
        self._is_connected = False
        self._override_host = IRC_RIZON_HOST
        self._override_port = IRC_RIZON_PORT
        self.bridge = _IrcUiBridge()

        if _HAS_PYSIDE6:
            queued = Qt.ConnectionType.QueuedConnection
            self.bridge.status_sig.connect(self._on_status, queued)
            self.bridge.notice_sig.connect(self._on_notice, queued)
            self.bridge.channel_msg_sig.connect(self._on_channel_message, queued)
            self.bridge.users_sig.connect(self._on_users_changed, queued)
            self.bridge.countdown_sig.connect(self._on_countdown_tick, queued)
            self.bridge.need_confirm_sig.connect(self._on_need_confirmation, queued)
            self.bridge.error_sig.connect(self._on_error, queued)
            self.bridge.disconnected_sig.connect(self._on_disconnected, queued)
            self.bridge.password_error_sig.connect(self._on_password_error, queued)
            self.bridge.auth_confirmed_sig.connect(self._on_auth_confirmed, queued)
            self.bridge.nick_in_use_sig.connect(self._on_nick_in_use, queued)
        else:
            self.bridge.status_sig.connect(self._on_status)
            self.bridge.notice_sig.connect(self._on_notice)
            self.bridge.channel_msg_sig.connect(self._on_channel_message)
            self.bridge.users_sig.connect(self._on_users_changed)
            self.bridge.countdown_sig.connect(self._on_countdown_tick)
            self.bridge.need_confirm_sig.connect(self._on_need_confirmation)
            self.bridge.error_sig.connect(self._on_error)
            self.bridge.disconnected_sig.connect(self._on_disconnected)
            self.bridge.password_error_sig.connect(self._on_password_error)
            self.bridge.auth_confirmed_sig.connect(self._on_auth_confirmed)
            self.bridge.nick_in_use_sig.connect(self._on_nick_in_use)

        if _HAS_PYSIDE6:
            self._init_ui()

    def _clear_ram_history(self):
        """Clear visible chat and notification history without affecting login or IRC state."""
        if not _HAS_PYSIDE6:
            return
        if hasattr(self, "chat_edit") and self.chat_edit is not None:
            self.chat_edit.clear()
        if hasattr(self, "notif_edit") and self.notif_edit is not None:
            self.notif_edit.clear()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(10)

        self.stack = QStackedWidget(self)
        main_layout.addWidget(self.stack)

        # State A: Login
        self.page_login = QWidget()
        login_layout = QVBoxLayout(self.page_login)
        login_layout.setContentsMargins(20, 20, 20, 20)
        login_layout.setSpacing(14)

        title = QLabel("FAIRYBREAD LIVE SUPPORT", self.page_login)
        title.setStyleSheet("font-size: 20px; font-weight: bold; color: #58a6ff;")
        login_layout.addWidget(title)

        header = QLabel(
            f"Server: {IRC_RIZON_HOST}:{IRC_RIZON_PORT} (TLS)  ·  Channel: {IRC_RIZON_CHANNEL}",
            self.page_login,
        )
        header.setStyleSheet("color: #8b949e; font-size: 13px;")
        login_layout.addWidget(header)

        saved_creds = load_irc_credentials()
        has_saved = bool(saved_creds.get("nick") and saved_creds.get("password"))
        is_registered = bool(saved_creds.get("registered")) or has_saved

        self.mode_group = QButtonGroup(self.page_login)
        self.mode_returning_rb = QRadioButton("Returning User (Sign In)", self.page_login)
        self.mode_first_time_rb = QRadioButton(
            "First-Time User (Register New Nick)", self.page_login
        )
        self.mode_group.addButton(self.mode_returning_rb)
        self.mode_group.addButton(self.mode_first_time_rb)
        self.mode_returning_rb.setChecked(is_registered)
        self.mode_first_time_rb.setChecked(not is_registered)
        login_layout.addWidget(self.mode_returning_rb)
        login_layout.addWidget(self.mode_first_time_rb)

        login_layout.addWidget(QLabel("Nickname:", self.page_login))
        self.nick_edit = QLineEdit(self.page_login)
        self.nick_edit.setPlaceholderText("Enter your desired IRC nickname")
        login_layout.addWidget(self.nick_edit)

        login_layout.addWidget(QLabel("Password:", self.page_login))
        self.pass_edit = QLineEdit(self.page_login)
        self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pass_edit.setPlaceholderText("Enter your Rizon / NickServ password")
        login_layout.addWidget(self.pass_edit)

        login_layout.addWidget(QLabel("Email Address (optional for returning users):", self.page_login))
        self.email_edit = QLineEdit(self.page_login)
        self.email_edit.setPlaceholderText("name@example.com")
        login_layout.addWidget(self.email_edit)

        note = QLabel(
            "Once registered on Rizon, password or email changes must be done via /msg NickServ "
            "while signed in (or click Forget Saved Login to switch accounts).",
            self.page_login,
        )
        note.setStyleSheet("color: #8b949e; font-style: italic; font-size: 12px;")
        login_layout.addWidget(note)

        self.save_cb = QCheckBox(
            "Save login securely on this computer (Windows DPAPI encrypted — credentials only, no chat history)",
            self.page_login,
        )
        self.save_cb.setChecked(True)
        login_layout.addWidget(self.save_cb)

        if saved_creds.get("nick"):
            self.nick_edit.setText(saved_creds.get("nick", ""))
        if saved_creds.get("password"):
            self.pass_edit.setText(saved_creds.get("password", ""))
        if saved_creds.get("email"):
            self.email_edit.setText(saved_creds.get("email", ""))

        self.login_error_lbl = QLabel("", self.page_login)
        self.login_error_lbl.setStyleSheet("color: #f85149;")
        login_layout.addWidget(self.login_error_lbl)
        self.mode_returning_rb.toggled.connect(self._on_login_mode_changed)
        self.mode_first_time_rb.toggled.connect(self._on_login_mode_changed)

        buttons = QHBoxLayout()
        self.connect_btn = QPushButton("Connect && Join #Fairybread", self.page_login)
        self.connect_btn.setStyleSheet(
            "background-color: #238636; border-color: #2ea043; color: #ffffff;"
        )
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        buttons.addWidget(self.connect_btn)

        self.clear_btn = QPushButton("Forget Saved Login", self.page_login)
        self.clear_btn.clicked.connect(self._on_clear_clicked)
        buttons.addWidget(self.clear_btn)
        buttons.addStretch()
        login_layout.addLayout(buttons)

        login_layout.addStretch()
        self.stack.addWidget(self.page_login)

        # State B: Connected
        self.page_connected = QWidget()
        conn_layout = QVBoxLayout(self.page_connected)
        conn_layout.setContentsMargins(10, 10, 10, 10)
        conn_layout.setSpacing(8)

        top_strip = QHBoxLayout()
        self.status_lbl = QLabel(
            f"Connected: {IRC_RIZON_CHANNEL} on Rizon (TLS)", self.page_connected
        )
        self.status_lbl.setStyleSheet("font-weight: bold; color: #3fb950;")
        top_strip.addWidget(self.status_lbl)
        top_strip.addStretch()

        self.back_login_btn = QPushButton("<- Login", self.page_connected)
        self.back_login_btn.clicked.connect(self._on_back_to_login_clicked)
        top_strip.addWidget(self.back_login_btn)

        self.pin_btn = QPushButton("📌 Always on Top", self.page_connected)
        self.pin_btn.setToolTip(
            "Keep this Live Support window floating above all other windows"
        )
        self.pin_btn.setCheckable(True)
        self.pin_btn.setStyleSheet(
            "QPushButton:checked { background-color: #1d4ed8; border-color: #60a5fa; color: #ffffff; }"
        )
        self.pin_btn.toggled.connect(self._on_pin_toggled)
        top_strip.addWidget(self.pin_btn)

        self.disconnect_btn = QPushButton("Disconnect", self.page_connected)
        self.disconnect_btn.setStyleSheet(
            "background-color: #da3633; border-color: #f85149; color: #ffffff;"
        )
        self.disconnect_btn.clicked.connect(self._on_disconnect_clicked)
        top_strip.addWidget(self.disconnect_btn)

        self.clear_history_btn = QPushButton("Clear History", self.page_connected)
        self.clear_history_btn.clicked.connect(self._clear_ram_history)
        top_strip.addWidget(self.clear_history_btn)
        conn_layout.addLayout(top_strip)

        notif_hdr = QLabel("Rizon Server Notifications:", self.page_connected)
        notif_hdr.setStyleSheet("color: #8b949e; font-size: 11px; font-weight: bold;")
        conn_layout.addWidget(notif_hdr)

        self.notif_edit = QTextEdit(self.page_connected)
        self.notif_edit.setReadOnly(True)
        self.notif_edit.setFixedHeight(100)
        conn_layout.addWidget(self.notif_edit)

        self.reg_strip = QWidget(self.page_connected)
        self.reg_strip.setObjectName("regStrip")
        self.reg_strip.setStyleSheet(
            "QWidget#regStrip { background-color: #291f0d; border: 2px solid #f59e0b; border-radius: 8px; padding: 6px; } "
            "QWidget#regStrip QLabel { border: none; background: transparent; }"
        )
        reg_layout = QVBoxLayout(self.reg_strip)
        reg_layout.setContentsMargins(8, 8, 8, 8)

        self.countdown_lbl = QLabel("", self.reg_strip)
        self.countdown_lbl.setStyleSheet("color: #fbbf24; font-weight: bold;")
        reg_layout.addWidget(self.countdown_lbl)

        self.confirm_box = QWidget(self.reg_strip)
        confirm_layout = QVBoxLayout(self.confirm_box)
        confirm_layout.setContentsMargins(0, 4, 0, 0)
        confirm_layout.setSpacing(4)

        self.confirm_prompt_lbl = QLabel(
            "One-Time Email Code (used once to verify email; your own password logs you in):",
            self.confirm_box,
        )
        self.confirm_prompt_lbl.setStyleSheet("color: #fbbf24; font-weight: 700;")
        self.confirm_prompt_lbl.setWordWrap(True)
        confirm_layout.addWidget(self.confirm_prompt_lbl)

        confirm_row = QHBoxLayout()
        confirm_row.setContentsMargins(0, 0, 0, 0)

        self.code_edit = QLineEdit(self.confirm_box)
        self.code_edit.setPlaceholderText(
            "One-time email code (e.g. CETLLVu9U) or /msg NickServ confirm ..."
        )
        self.code_edit.setStyleSheet(
            "background-color: #1f1709; color: #fef3c7; border: none;"
        )
        self.code_edit.setMinimumWidth(240)
        confirm_row.addWidget(self.code_edit, 1)

        self.confirm_btn = QPushButton("Confirm", self.confirm_box)
        self.confirm_btn.setStyleSheet(
            "background-color: #f59e0b; border: none; color: #111827; font-weight: 700;"
        )
        self.confirm_btn.clicked.connect(self._on_confirm_clicked)
        confirm_row.addWidget(self.confirm_btn)

        confirm_layout.addLayout(confirm_row)

        reg_layout.addWidget(self.confirm_box)
        self.reg_strip.setVisible(False)
        conn_layout.addWidget(self.reg_strip)

        self.recovery_strip = QWidget(self.page_connected)
        self.recovery_strip.setObjectName("recoveryStrip")
        self.recovery_strip.setStyleSheet(
            "QWidget#recoveryStrip { background-color: #2b1418; border: 2px solid #f85149; border-radius: 8px; padding: 6px; } "
            "QWidget#recoveryStrip QLabel { border: none; background: transparent; color: #fecaca; font-weight: 700; }"
        )
        recovery_layout = QVBoxLayout(self.recovery_strip)
        recovery_layout.setContentsMargins(8, 8, 8, 8)
        recovery_layout.setSpacing(6)

        self.recovery_lbl = QLabel(
            "NickServ could not confirm your login. Retry your password below, request a Rizon password reset, or recover a nick that is already in use:",
            self.recovery_strip,
        )
        self.recovery_lbl.setWordWrap(True)
        recovery_layout.addWidget(self.recovery_lbl)

        retry_row = QHBoxLayout()
        self.retry_pw_input = QLineEdit(self.recovery_strip)
        self.retry_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.retry_pw_input.setPlaceholderText("Enter NickServ password...")
        retry_row.addWidget(self.retry_pw_input)

        self.retry_identify_btn = QPushButton("Identify", self.recovery_strip)
        self.retry_identify_btn.clicked.connect(self._on_retry_identify_clicked)
        retry_row.addWidget(self.retry_identify_btn)

        self.reset_pass_btn = QPushButton("Send Reset Email", self.recovery_strip)
        self.reset_pass_btn.clicked.connect(self._on_reset_pass_clicked)
        retry_row.addWidget(self.reset_pass_btn)

        self.resend_code_btn = QPushButton("Resend Code", self.recovery_strip)
        self.resend_code_btn.clicked.connect(self._on_resend_code_clicked)
        retry_row.addWidget(self.resend_code_btn)
        recovery_layout.addLayout(retry_row)

        reset_row = QHBoxLayout()
        self.reset_code_edit = QLineEdit(self.recovery_strip)
        self.reset_code_edit.setPlaceholderText("Reset code from email")
        reset_row.addWidget(self.reset_code_edit)

        self.reset_new_pw_edit = QLineEdit(self.recovery_strip)
        self.reset_new_pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.reset_new_pw_edit.setPlaceholderText("New NickServ password")
        reset_row.addWidget(self.reset_new_pw_edit)

        self.enter_code_btn = QPushButton("Confirm Reset", self.recovery_strip)
        self.enter_code_btn.clicked.connect(self._on_enter_code_clicked)
        reset_row.addWidget(self.enter_code_btn)

        self.ghost_btn = QPushButton("Ghost Old Session", self.recovery_strip)
        self.ghost_btn.clicked.connect(self._on_ghost_clicked)
        reset_row.addWidget(self.ghost_btn)

        self.recover_btn = QPushButton("Recover && Release", self.recovery_strip)
        self.recover_btn.clicked.connect(self._on_recover_clicked)
        reset_row.addWidget(self.recover_btn)
        recovery_layout.addLayout(reset_row)

        self.recovery_strip.setVisible(False)
        conn_layout.addWidget(self.recovery_strip)

        splitter = QSplitter(Qt.Orientation.Horizontal, self.page_connected)
        self.chat_edit = QTextEdit(splitter)
        self.chat_edit.setReadOnly(True)
        splitter.addWidget(self.chat_edit)

        self.users_list = QListWidget(splitter)
        self.users_list.setFixedWidth(190)
        splitter.addWidget(self.users_list)
        splitter.setSizes([680, 190])
        conn_layout.addWidget(splitter, stretch=1)

        input_strip = QHBoxLayout()
        self.msg_edit = QLineEdit(self.page_connected)
        self.msg_edit.setPlaceholderText("Type a message to #Fairybread...")
        self.msg_edit.returnPressed.connect(self._on_send_clicked)
        input_strip.addWidget(self.msg_edit)

        self.send_btn = QPushButton("Send", self.page_connected)
        self.send_btn.clicked.connect(self._on_send_clicked)
        input_strip.addWidget(self.send_btn)
        conn_layout.addLayout(input_strip)

        self.stack.addWidget(self.page_connected)
        self.stack.setCurrentIndex(0)

    def _timestamp(self):
        return datetime.now().strftime("%H:%M:%S")

    def _append_notification(self, text):
        if _HAS_PYSIDE6:
            self.notif_edit.append(f"[{self._timestamp()}] {text}")

    def _on_pin_toggled(self, checked):
        if not _HAS_PYSIDE6:
            return
        flags = self.windowFlags()
        if checked:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()

    def _on_login_mode_changed(self, checked=False):
        if _HAS_PYSIDE6 and hasattr(self, "login_error_lbl"):
            self.login_error_lbl.clear()

    def _reload_saved_login_state(self):
        if not _HAS_PYSIDE6 or not hasattr(self, "nick_edit"):
            return
        saved_creds = load_irc_credentials()
        has_saved = bool(saved_creds.get("nick") and saved_creds.get("password"))
        is_registered = bool(saved_creds.get("registered")) or has_saved
        self.nick_edit.setText(saved_creds.get("nick", ""))
        self.pass_edit.setText(saved_creds.get("password", ""))
        self.email_edit.setText(saved_creds.get("email", ""))
        self.mode_returning_rb.setChecked(is_registered)
        self.mode_first_time_rb.setChecked(not is_registered)
        self.login_error_lbl.clear()

    def _on_connect_clicked(self):
        if not _HAS_PYSIDE6:
            return
        nick = self.nick_edit.text().strip()
        password = self.pass_edit.text()
        email = self.email_edit.text().strip()

        if not nick or not password:
            self.login_error_lbl.setText("Enter both a nickname and password.")
            return
        if any(ch.isspace() or ch in ",:*?!@." for ch in nick):
            self.login_error_lbl.setText("That nickname contains characters IRC does not allow.")
            return
        if self.mode_first_time_rb.isChecked() and not email:
            self.login_error_lbl.setText(
                "Email address is required for first-time NickServ registration."
            )
            return

        self.login_error_lbl.clear()
        self._pending_creds = (nick, password, email) if self.save_cb.isChecked() else None

        stale_client = self.client
        self.client = None
        if stale_client:
            try:
                stale_client.disconnect()
            except Exception:
                pass

        self._need_confirm = False
        self._is_connected = False
        if hasattr(self, "reg_strip"):
            self.reg_strip.setVisible(False)
        if hasattr(self, "confirm_box"):
            self.confirm_box.setVisible(False)
        recovery_strip = getattr(self, "recovery_strip", None)
        if recovery_strip is not None:
            recovery_strip.setVisible(False)
        self.stack.setCurrentIndex(1)
        self.status_lbl.setText(f"Connecting as {nick} to {IRC_RIZON_CHANNEL}…")
        self.status_lbl.setStyleSheet("font-weight: bold; color: #3fb950;")
        self.disconnect_btn.setText("Disconnect")
        self.disconnect_btn.setStyleSheet(
            "background-color: #da3633; border-color: #f85149; color: #ffffff; font-weight: bold;"
        )

        host = str(getattr(self, "_override_host", IRC_RIZON_HOST) or IRC_RIZON_HOST).strip()
        try:
            port = int(getattr(self, "_override_port", IRC_RIZON_PORT))
        except (TypeError, ValueError):
            port = IRC_RIZON_PORT
        if not host or any(ch.isspace() for ch in host) or not 1 <= port <= 65535:
            host, port = IRC_RIZON_HOST, IRC_RIZON_PORT
            self._override_host, self._override_port = host, port

        self.client = RizonIrcClient(
            nick=nick,
            password=password,
            email=email,
            host=host,
            port=port,
            is_first_time=self.mode_first_time_rb.isChecked(),
            join_delay_seconds=5.0,
            on_status=lambda text="": self.bridge.status_sig.emit(str(text)),
            on_notice=lambda sender="", text="": self.bridge.notice_sig.emit(
                f"{sender}: {text}" if sender else str(text)
            ),
            on_channel_message=lambda sender="", text="": self.bridge.channel_msg_sig.emit(
                str(sender), str(text)
            ),
            on_users_changed=lambda users=None: self.bridge.users_sig.emit(list(users or [])),
            on_countdown_tick=lambda seconds=0: self.bridge.countdown_sig.emit(
                int(seconds or 0)
            ),
            on_need_confirmation=lambda text="": self.bridge.need_confirm_sig.emit(str(text)),
            on_error=lambda text="": self.bridge.error_sig.emit(str(text)),
            on_disconnected=lambda *args: self.bridge.disconnected_sig.emit(
                str(args[0]) if args else ""
            ),
            on_password_error=lambda text="": self.bridge.password_error_sig.emit(str(text)),
            on_auth_confirmed=lambda: self.bridge.auth_confirmed_sig.emit(),
            on_nick_in_use=lambda n="", t="": self.bridge.nick_in_use_sig.emit(str(n), str(t)),
        )
        self.client.connect()

    def _on_clear_clicked(self):
        clear_irc_credentials()
        if _HAS_PYSIDE6:
            self.nick_edit.clear()
            self.pass_edit.clear()
            self.email_edit.clear()
            self._pending_creds = None
            self.save_cb.setChecked(False)
            self.mode_first_time_rb.setChecked(True)
            self.login_error_lbl.clear()

    def _on_disconnect_clicked(self):
        if not _HAS_PYSIDE6:
            return
        client = self.client
        is_live = False
        if client is not None:
            try:
                is_live = bool(
                    self._is_connected
                    or (callable(getattr(client, "is_alive", None)) and client.is_alive())
                )
            except Exception:
                is_live = bool(self._is_connected)
        if is_live:
            try:
                client.disconnect()
            except Exception:
                pass
            return
        if not self.nick_edit.text().strip() or not self.pass_edit.text():
            self._on_back_to_login_clicked()
            return
        self._on_connect_clicked()

    def _on_send_clicked(self):
        if not _HAS_PYSIDE6:
            return
        text = self.msg_edit.text().strip()
        if not text:
            return

        if text.startswith("/"):
            raw_cmd = text[1:].strip()
            parts = raw_cmd.split(maxsplit=1)
            cmd = parts[0].casefold() if parts else ""
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd == "login":
                self._on_back_to_login_clicked()
                self.msg_edit.clear()
                return
            if cmd == "connect":
                if arg:
                    self.nick_edit.setText(arg)
                self._on_connect_clicked()
                self.msg_edit.clear()
                return
            if cmd == "reconnect":
                self._on_connect_clicked()
                self.msg_edit.clear()
                return
            if cmd == "server":
                if arg:
                    host_port = arg.rsplit(":", 1)
                    host = host_port[0].strip()
                    try:
                        port = int(host_port[1]) if len(host_port) == 2 else IRC_RIZON_PORT
                    except ValueError:
                        self._append_notification("Invalid server port. Use /server host[:port].")
                        self.msg_edit.clear()
                        return
                    if not host or any(ch.isspace() for ch in host) or not 1 <= port <= 65535:
                        self._append_notification("Invalid server address. Use /server host[:port].")
                        self.msg_edit.clear()
                        return
                    self._override_host, self._override_port = host, port
                    self._append_notification(
                        f"Reconnecting to {host}:{port} using TLS."
                    )
                else:
                    self._append_notification(
                        f"Reconnecting to {self._override_host}:{self._override_port} using TLS."
                    )
                self._on_connect_clicked()
                self.msg_edit.clear()
                return

            client = self.client
            client_live = client is not None
            if client_live:
                try:
                    alive = getattr(client, "is_alive", None)
                    if callable(alive):
                        client_live = bool(self._is_connected or alive())
                except Exception:
                    client_live = bool(self._is_connected)
            if not client_live:
                self._append_notification(
                    "Not connected to Rizon. Type /connect or click Reconnect."
                )
                self.msg_edit.clear()
                return

            handled, notice = client.send_slash_command(text)
            clean_notice = _strip_irc_formatting(notice or "")
            if clean_notice.startswith("ACTION:"):
                action = clean_notice[len("ACTION:"):].strip()
                self.chat_edit.append(f"[{self._timestamp()}] * {client.nick} {action}")
            else:
                if clean_notice.startswith("Joining "):
                    self.status_lbl.setText(
                        f"Connected: {getattr(client, 'channel', IRC_RIZON_CHANNEL)} on Rizon (TLS)"
                    )
                if clean_notice:
                    self._append_notification(clean_notice)
            self.msg_edit.clear()
            return

        if not self.client:
            self._append_notification(
                "Not connected to Rizon. Type /connect or click Reconnect."
            )
            self.msg_edit.clear()
            return

        is_nickserv, args = _parse_nickserv_command(text)
        if is_nickserv:
            if args and args.split(maxsplit=1)[0].casefold() == "confirm":
                if _extract_confirm_code(args):
                    self.client.confirm_registration(args)
                    self._append_notification("[Sent confirmation code privately to NickServ]")
                else:
                    self._append_notification("No confirmation code found in that command.")
            elif args:
                self.client.send_raw(f"PRIVMSG NickServ :{args}")
                if args.split(maxsplit=1)[0].casefold() == "identify":
                    self._append_notification(
                        "[Sent private command to NickServ — password masked]"
                    )
                else:
                    self._append_notification("[Sent private command to NickServ]")
            self.msg_edit.clear()
            return

        self.client.send_channel_message(text)
        self.chat_edit.append(
            f"[{self._timestamp()}] <{self.client.nick}> {_strip_irc_formatting(text)}"
        )
        self.msg_edit.clear()

    def _on_confirm_clicked(self):
        if not _HAS_PYSIDE6:
            return
        code = self.code_edit.text().strip()
        if code and self.client:
            self.client.confirm_registration(code)
            self._append_notification("[Sent confirmation code privately to NickServ]")
            self.code_edit.clear()

    def _send_nickserv_recovery(self, command, ok_notice):
        client = self.client
        if client is None:
            self._append_notification(
                "Not connected to Rizon; recovery command was not sent."
            )
            return False
        safe = str(command).replace("\r", "").replace("\n", "").strip()
        if not safe:
            return False
        try:
            client.send_raw(f"PRIVMSG NickServ :{safe}")
        except Exception:
            self._append_notification("Could not send the NickServ recovery command.")
            return False
        self._append_notification(ok_notice)
        return True

    def _recovery_nick(self):
        nick = self.nick_edit.text().strip() if hasattr(self, "nick_edit") else ""
        if not nick and self.client is not None:
            nick = str(getattr(self.client, "nick", "") or "").strip()
        return nick.replace("\r", "").replace("\n", "")

    def _recovery_password(self):
        password = self.retry_pw_input.text() if hasattr(self, "retry_pw_input") else ""
        if not password and hasattr(self, "pass_edit"):
            password = self.pass_edit.text()
        return password.replace("\r", "").replace("\n", "")

    def _on_retry_identify_clicked(self):
        if not _HAS_PYSIDE6:
            return
        password = self.retry_pw_input.text().replace("\r", "").replace("\n", "")
        if not password:
            self._append_notification(
                "Enter your NickServ password to retry identification."
            )
            return
        if self._send_nickserv_recovery(
            f"IDENTIFY {password}",
            "[Sent private IDENTIFY to NickServ — password masked]",
        ):
            if self.save_cb.isChecked() and self._pending_creds:
                nick, _old_pw, email = self._pending_creds
                self._pending_creds = (nick, password, email)
                self.pass_edit.setText(password)
            self.retry_pw_input.clear()

    def _on_reset_pass_clicked(self):
        if not _HAS_PYSIDE6:
            return
        nick = self._recovery_nick()
        if not nick:
            self._append_notification(
                "Enter your nickname before requesting a reset email."
            )
            return
        self._send_nickserv_recovery(
            f"RESETPASS {nick}",
            "[Sent RESETPASS to NickServ — check your email for the reset code]",
        )

    def _on_resend_code_clicked(self):
        if not _HAS_PYSIDE6:
            return
        nick = self._recovery_nick()
        if not nick:
            self._append_notification(
                "Enter your nickname before requesting a new code."
            )
            return
        self._send_nickserv_recovery(
            f"RESENDCODE {nick}",
            "[Sent RESENDCODE to NickServ — check your email]",
        )

    def _on_enter_code_clicked(self):
        if not _HAS_PYSIDE6:
            return
        nick = self._recovery_nick()
        code = self.reset_code_edit.text().strip().replace("\r", "").replace("\n", "")
        new_pw = self.reset_new_pw_edit.text().replace("\r", "").replace("\n", "")
        if not nick or not code or not new_pw:
            self._append_notification(
                "Enter nickname, reset code, and new password."
            )
            return
        if self._send_nickserv_recovery(
            f"ENTERCODE {nick} {code} {new_pw}",
            "[Sent reset code to NickServ — new password masked]",
        ):
            if self.save_cb.isChecked() and self._pending_creds:
                _nick, _old_pw, email = self._pending_creds
                self._pending_creds = (nick, new_pw, email)
                self.pass_edit.setText(new_pw)
            self.reset_code_edit.clear()
            self.reset_new_pw_edit.clear()

    def _on_ghost_clicked(self):
        if not _HAS_PYSIDE6:
            return
        nick = self._recovery_nick()
        password = self._recovery_password()
        if not nick or not password:
            self._append_notification(
                "Enter nickname and password to ghost the old session."
            )
            return
        if self._send_nickserv_recovery(
            f"GHOST {nick} {password}",
            "[Sent GHOST to NickServ — password masked; reclaiming nickname]",
        ):
            client = self.client
            if client is not None:
                try:
                    client.send_raw(f"NICK {nick}")
                except Exception:
                    pass
            self.retry_pw_input.clear()

    def _on_recover_clicked(self):
        if not _HAS_PYSIDE6:
            return
        nick = self._recovery_nick()
        password = self._recovery_password()
        if not nick or not password:
            self._append_notification(
                "Enter nickname and password to recover the nickname."
            )
            return
        if self._send_nickserv_recovery(
            f"RECOVER {nick} {password}",
            "[Sent RECOVER to NickServ — password masked]",
        ):
            self._send_nickserv_recovery(
                f"RELEASE {nick} {password}",
                "[Sent RELEASE to NickServ — password masked; releasing nickname]",
            )
            client = self.client
            if client is not None:
                try:
                    client.send_raw(f"NICK {nick}")
                except Exception:
                    pass
            self.retry_pw_input.clear()

    def _hide_and_clear_recovery(self):
        recovery_strip = getattr(self, "recovery_strip", None)
        if recovery_strip is not None:
            recovery_strip.setVisible(False)
        for name in (
            "retry_pw_input",
            "reset_code_edit",
            "reset_new_pw_edit",
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.clear()

    def _on_status(self, text):
        text = _strip_irc_formatting(str(text))
        self._append_notification(text)
        if _HAS_PYSIDE6 and "joined" in text.casefold():
            self._is_connected = True
            self.status_lbl.setText(f"Connected: {IRC_RIZON_CHANNEL} on Rizon (TLS)")
            self.status_lbl.setStyleSheet("font-weight: bold; color: #3fb950;")
            self.disconnect_btn.setText("Disconnect")
            self.disconnect_btn.setStyleSheet(
                "background-color: #da3633; border-color: #f85149; color: #ffffff; font-weight: bold;"
            )

    def _on_notice(self, text):
        clean_text = _strip_irc_formatting(text)
        self._append_notification(f"NOTICE: {clean_text}")
        if _HAS_PYSIDE6:
            low = clean_text.casefold()
            if "nickserv" in low and any(
                phrase in low
                for phrase in (
                    "registered under your account",
                    "confirmed",
                    "now identified",
                    "password accepted",
                )
            ):
                self._need_confirm = False
                self.reg_strip.setVisible(False)
                self.confirm_box.setVisible(False)
                self.status_lbl.setText(
                    f"Connected: {IRC_RIZON_CHANNEL} on Rizon (TLS)"
                )

    def _on_channel_message(self, nick, text):
        if _HAS_PYSIDE6:
            self.chat_edit.append(
                f"[{self._timestamp()}] <{nick}> {_strip_irc_formatting(text)}"
            )

    def _on_users_changed(self, users):
        if not _HAS_PYSIDE6:
            return
        self.users_list.clear()
        for user in list(users or []):
            self.users_list.addItem(str(user))

    def _on_countdown_tick(self, seconds):
        if not _HAS_PYSIDE6:
            return
        try:
            seconds = int(seconds)
        except Exception:
            seconds = 0
        if seconds > 0:
            minutes, secs = divmod(seconds, 60)
            self.reg_strip.setVisible(True)
            self.countdown_lbl.setVisible(True)
            self.countdown_lbl.setText(
                f"First-time registration: {minutes:02d}:{secs:02d} remaining before REGISTER is sent."
            )
        else:
            self.countdown_lbl.setText("")
            self.countdown_lbl.setVisible(False)
            self.reg_strip.setVisible(self._need_confirm)
        self.confirm_box.setVisible(self._need_confirm)

    def _on_need_confirmation(self, text=""):
        self._need_confirm = True
        if not _HAS_PYSIDE6:
            return
        self.reg_strip.setVisible(True)
        self.confirm_box.setVisible(True)
        if text:
            self.confirm_prompt_lbl.setToolTip(_strip_irc_formatting(str(text)))
        try:
            self.code_edit.setFocus()
        except Exception:
            pass

    def _on_error(self, text):
        self._append_notification(f"ERROR: {_strip_irc_formatting(str(text))}")

    def _on_disconnected(self, reason=""):
        self._is_connected = False
        clean_reason = _strip_irc_formatting(str(reason)).strip()
        disp_reason = (
            f"Disconnected from Rizon ({clean_reason})"
            if clean_reason else "Disconnected from Rizon"
        )
        self._append_notification(disp_reason)
        if _HAS_PYSIDE6:
            self.status_lbl.setText(disp_reason)
            self.status_lbl.setStyleSheet("color: #f85149; font-weight: bold;")
            self.disconnect_btn.setText("Reconnect")
            self.disconnect_btn.setStyleSheet(
                "background-color: #238636; border-color: #2ea043; color: #ffffff; font-weight: bold;"
            )

    def _on_auth_confirmed(self):
        self._need_confirm = False
        self._is_connected = True
        if _HAS_PYSIDE6:
            if hasattr(self, "reg_strip"):
                self.reg_strip.setVisible(False)
            if hasattr(self, "confirm_box"):
                self.confirm_box.setVisible(False)
            self._hide_and_clear_recovery()
            self.status_lbl.setText(f"Connected: {IRC_RIZON_CHANNEL} on Rizon (TLS)")
            self.status_lbl.setStyleSheet("font-weight: bold; color: #3fb950;")
            self.disconnect_btn.setText("Disconnect")
            self.disconnect_btn.setStyleSheet(
                "background-color: #da3633; border-color: #f85149; color: #ffffff; font-weight: bold;"
            )
        if self.save_cb.isChecked() and self._pending_creds:
            nick, password, email = self._pending_creds
            save_irc_credentials(
                nick=nick, password=password, email=email, registered=True
            )

    def _on_password_error(self, text=""):
        clean_msg = _strip_irc_formatting(str(text))
        self._append_notification(f"NickServ Password Error: {clean_msg}")
        if _HAS_PYSIDE6:
            if hasattr(self, "reg_strip"):
                self.reg_strip.setVisible(False)
            self.status_lbl.setText("Authentication Failed (Invalid Password)")
            self.status_lbl.setStyleSheet("font-weight: bold; color: #f85149;")
            recovery_lbl = getattr(self, "recovery_lbl", None)
            if recovery_lbl is not None:
                recovery_lbl.setText(
                    "NickServ rejected your password. Retry below or use Rizon password reset:"
                )
            recovery_strip = getattr(self, "recovery_strip", None)
            if recovery_strip is not None:
                recovery_strip.setVisible(True)

    def _on_nick_in_use(self, nick="", text=""):
        clean_msg = _strip_irc_formatting(
            str(text or f"Nickname '{nick}' is already in use.")
        )
        self._append_notification(f"Nickname '{nick}' in use: {clean_msg}")
        if _HAS_PYSIDE6:
            self.status_lbl.setText(f"Nick '{nick}' is in use")
            self.status_lbl.setStyleSheet("font-weight: bold; color: #f85149;")
            recovery_lbl = getattr(self, "recovery_lbl", None)
            if recovery_lbl is not None:
                recovery_lbl.setText(
                    "Nickname already in use. Disconnect the ghost or recover custody below:"
                )
            recovery_strip = getattr(self, "recovery_strip", None)
            if recovery_strip is not None:
                recovery_strip.setVisible(True)

    def _on_back_to_login_clicked(self):
        client = self.client
        self.client = None
        if client:
            try:
                client.disconnect()
            except Exception:
                pass
        self._is_connected = False
        if _HAS_PYSIDE6:
            if hasattr(self, "reg_strip"):
                self.reg_strip.setVisible(False)
            self._hide_and_clear_recovery()
            self._reload_saved_login_state()
            self.stack.setCurrentIndex(0)

    def showEvent(self, event):
        super().showEvent(event)
        if _HAS_PYSIDE6 and (not self._is_connected or self.client is None):
            self.stack.setCurrentIndex(0)
            self.reg_strip.setVisible(False)
            self._hide_and_clear_recovery()
            self._reload_saved_login_state()

    def closeEvent(self, event):
        client = self.client
        self.client = None
        if client:
            try:
                client.disconnect()
            except Exception:
                pass
        if _HAS_PYSIDE6:
            if not self._is_connected or self.client is None:
                self.stack.setCurrentIndex(0)
                self.reg_strip.setVisible(False)
                self._hide_and_clear_recovery()
                self._reload_saved_login_state()
            self.chat_edit.clear()
            self.notif_edit.clear()
            self.users_list.clear()
            self.msg_edit.clear()
            self.code_edit.clear()
            self.countdown_lbl.setText("")
            self.confirm_prompt_lbl.setText(
                "One-Time Email Code (used once to verify email; your own password logs you in):"
            )
        super().closeEvent(event)
