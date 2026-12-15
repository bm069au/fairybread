"""Universal MCP (Model Context Protocol) Server & Bidirectional Agent Bridge for Fairybread.

Supports two mutually interlocked roles per external AI platform:
- Foreman Mode: ChatGPT Desktop / Codex CLI, Google Antigravity, xAI Grok (CLI / Bot),
  Claude Desktop / Code, and Cursor/Windsurf drive Fairybread over JSON-RPC stdio MCP.
- Council Member Mode: Local CLIs (codex, agy, grok, claude) participate inside
  Fairybread's own Council via LocalCLIProvider.
"""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from typing import Any
from uuid import uuid4

from local_cli_provider import (
    EXTERNAL_CLI_SPECS,
    find_cli_binary,
    get_mcp_depth,
)
from palace_config import (
    CONFIG_PATH,
    FAIRYBREAD_VERSION,
    IS_DEVELOPER_EDITION,
    _read_raw_config,
    _write_raw_config,
    get_app_install_dir,
    is_frozen_app,
)


EXTERNAL_PLATFORMS: tuple[str, ...] = ("codex", "antigravity", "grok", "claude")
PLATFORM_MODES: tuple[str, ...] = ("off", "foreman", "council")

DEFAULT_PLATFORM_MODES: dict[str, str] = {pk: "off" for pk in EXTERNAL_PLATFORMS}

DEFAULT_BRIDGE_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "allow_council_query": True,
    "allow_image_generation": True,
    "allow_email_search": True,
    "allow_memory_search": True,
    "platforms": dict(DEFAULT_PLATFORM_MODES),
}

_TOML_HEADER_RE = re.compile(r"^\s*\[{1,2}\s*([^\]]+?)\s*\]{1,2}\s*(?:#.*)?$")


def _normalize_platform_mode(val: Any) -> str:
    clean = str(val or "off").strip().lower()
    return clean if clean in PLATFORM_MODES else "off"


def load_bridge_settings(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    raw = _read_raw_config(config_path)
    saved = raw.get("external_agent_bridge", {})
    merged: dict[str, Any] = {
        "enabled": bool(DEFAULT_BRIDGE_SETTINGS["enabled"]),
        "allow_council_query": bool(DEFAULT_BRIDGE_SETTINGS["allow_council_query"]),
        "allow_image_generation": bool(DEFAULT_BRIDGE_SETTINGS["allow_image_generation"]),
        "allow_email_search": bool(DEFAULT_BRIDGE_SETTINGS["allow_email_search"]),
        "allow_memory_search": bool(DEFAULT_BRIDGE_SETTINGS["allow_memory_search"]),
        "platforms": dict(DEFAULT_PLATFORM_MODES),
    }
    if isinstance(saved, dict):
        for key in (
            "enabled",
            "allow_council_query",
            "allow_image_generation",
            "allow_email_search",
            "allow_memory_search",
        ):
            if key in saved:
                merged[key] = bool(saved[key])
        raw_platforms = saved.get("platforms")
        if isinstance(raw_platforms, dict):
            for pk in EXTERNAL_PLATFORMS:
                if pk in raw_platforms:
                    merged["platforms"][pk] = _normalize_platform_mode(raw_platforms[pk])
    return merged


def save_bridge_settings(
    settings: dict[str, Any],
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    raw = _read_raw_config(config_path)
    merged = load_bridge_settings(config_path)
    for k in (
        "enabled",
        "allow_council_query",
        "allow_image_generation",
        "allow_email_search",
        "allow_memory_search",
    ):
        if k in settings:
            merged[k] = bool(settings[k])
    if isinstance(settings.get("platforms"), dict):
        plat_out = dict(merged.get("platforms") or DEFAULT_PLATFORM_MODES)
        for pk in EXTERNAL_PLATFORMS:
            if pk in settings["platforms"]:
                plat_out[pk] = _normalize_platform_mode(settings["platforms"][pk])
        merged["platforms"] = plat_out
    raw["external_agent_bridge"] = merged
    _write_raw_config(raw, config_path)
    return merged


def get_council_cli_platforms(config_path: Path = CONFIG_PATH) -> list[str]:
    cfg = load_bridge_settings(config_path)
    plats = cfg.get("platforms") or {}
    return [pk for pk in EXTERNAL_PLATFORMS if plats.get(pk) == "council"]


def resolve_console_python_executable(exe: str | None = None) -> str:
    """Resolve pythonw.exe (windowless GUI host) to console python.exe so stdio MCP pipes work."""
    p = Path(exe or sys.executable)
    if p.name.lower() == "pythonw.exe":
        sibling = p.with_name("python.exe")
        if sibling.exists():
            return str(sibling)
        which_py = shutil.which("python")
        if which_py:
            return which_py
    return str(p)


def get_mcp_script_path() -> Path:
    if is_frozen_app():
        mcp_exe = get_app_install_dir() / "FairybreadMCP.exe"
        if mcp_exe.is_file():
            return mcp_exe
    return Path(__file__).resolve()


def get_mcp_server_entry(
    python_exe: str | None = None,
    script_path: Path | None = None,
) -> dict[str, Any]:
    if python_exe is None and script_path is None and is_frozen_app():
        mcp_exe = get_app_install_dir() / "FairybreadMCP.exe"
        if mcp_exe.is_file():
            return {"command": str(mcp_exe), "args": []}
    return {
        "command": resolve_console_python_executable(python_exe),
        "args": [str(script_path or get_mcp_script_path())],
    }


def _norm_dir_match(raw: str | Path) -> str:
    try:
        s = str(Path(raw).resolve())
    except Exception:
        s = str(raw)
    return s.replace("/", "\\").rstrip("\\").lower()


def _entry_points_into_dir(entry: Any, norm_dir: str) -> bool:
    if not norm_dir:
        return False
    if isinstance(entry, str):
        return norm_dir in entry.replace("/", "\\").lower()
    if isinstance(entry, dict):
        return any(_entry_points_into_dir(v, norm_dir) for v in entry.values())
    if isinstance(entry, (list, tuple)):
        return any(_entry_points_into_dir(v, norm_dir) for v in entry)
    return False


def cleanup_external_mcp_for_dir(
    install_dir: str | Path,
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    server_name: str = "fairybread",
) -> list[str]:
    """Remove external MCP bridge entries only when they point inside install_dir."""
    norm_dir = _norm_dir_match(install_dir)
    home, appdata = _resolve_roots(home_dir, appdata_dir)
    cleaned: list[str] = []

    ag_mcp_cfg, ag_skill_md = _antigravity_paths(home)
    for cfg_path, remove_skill in (
        (ag_mcp_cfg, True),
        (_claude_config_path(appdata), False),
    ):
        if not cfg_path.is_file():
            continue
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        servers = loaded.get("mcpServers") if isinstance(loaded, dict) else None
        if not isinstance(servers, dict) or server_name not in servers:
            continue
        if not _entry_points_into_dir(servers[server_name], norm_dir):
            continue
        servers.pop(server_name, None)
        cfg_path.write_text(json.dumps(loaded, indent=2) + "\n", encoding="utf-8")
        cleaned.append(str(cfg_path))
        if remove_skill:
            skill_md = ag_skill_md
            if skill_md.is_file():
                try:
                    skill_md.unlink()
                    cleaned.append(str(skill_md))
                except OSError:
                    pass

    for toml_path in (_codex_config_path(home), _grok_config_path(home)):
        if not toml_path.is_file():
            continue
        try:
            raw = toml_path.read_text(encoding="utf-8")
            parsed = tomllib.loads(raw) if raw.strip() else {}
        except Exception:
            continue
        entry = (parsed.get("mcp_servers") or {}).get(server_name)
        if not entry or not _entry_points_into_dir(entry, norm_dir):
            continue
        ok, _ = remove_toml_mcp_server(toml_path, server_name=server_name)
        if ok:
            cleaned.append(str(toml_path))

    return cleaned


def _backup_config_file(path: Path) -> None:
    if path.is_file():
        bak = path.with_name(path.name + ".fairybread.bak")
        try:
            shutil.copy2(path, bak)
        except OSError:
            pass


def _toml_quote_path(val: str) -> str:
    if "'" not in val and "\n" not in val and "\r" not in val:
        return f"'{val}'"
    return json.dumps(val)


def _strip_toml_server_blocks(text: str, server_name: str = "fairybread") -> tuple[str, bool]:
    """Remove [mcp_servers.<server_name>] and nested sub-tables while preserving all other TOML lines."""
    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    skipping = False
    removed = False
    target = server_name.strip().lower()

    for line in lines:
        m = _TOML_HEADER_RE.match(line.rstrip("\r\n"))
        if m:
            raw_hdr = m.group(1)
            parts = [seg.strip().strip("\"'").lower() for seg in raw_hdr.split(".")]
            if len(parts) >= 2 and parts[0] == "mcp_servers" and parts[1] == target:
                skipping = True
                removed = True
                continue
            skipping = False
        if not skipping:
            kept.append(line)

    result = "".join(kept)
    return result, removed


def _format_toml_server_block(entry: dict[str, Any], server_name: str = "fairybread") -> str:
    cmd = _toml_quote_path(str(entry.get("command") or resolve_console_python_executable()))
    raw_args = entry.get("args") or []
    args_list = ", ".join(_toml_quote_path(str(a)) for a in raw_args)
    lines = [
        f"[mcp_servers.{server_name}]",
        f"command = {cmd}",
        f"args = [{args_list}]",
    ]
    env_map = entry.get("env")
    if isinstance(env_map, dict) and env_map:
        lines.append(f"[mcp_servers.{server_name}.env]")
        for ek, ev in env_map.items():
            lines.append(f"{ek} = {_toml_quote_path(str(ev))}")
    return "\n".join(lines) + "\n"


def merge_toml_mcp_server(
    toml_path: Path,
    entry: dict[str, Any],
    server_name: str = "fairybread",
) -> tuple[bool, str]:
    try:
        existing = toml_path.read_text(encoding="utf-8") if toml_path.is_file() else ""
        if existing.strip():
            try:
                tomllib.loads(existing)
            except tomllib.TOMLDecodeError as exc:
                return False, f"Existing TOML in {toml_path} is invalid ({exc}); left untouched."

        cleaned, _ = _strip_toml_server_blocks(existing, server_name=server_name)
        block = _format_toml_server_block(entry, server_name=server_name)
        if cleaned.strip():
            new_text = cleaned.rstrip() + "\n\n" + block
        else:
            new_text = block

        try:
            tomllib.loads(new_text)
        except tomllib.TOMLDecodeError as exc:
            return False, f"Refused to write invalid TOML ({exc}); left untouched."

        _backup_config_file(toml_path)
        toml_path.parent.mkdir(parents=True, exist_ok=True)
        toml_path.write_text(new_text, encoding="utf-8")
        return True, f"Linked '{server_name}' MCP server in {toml_path}"
    except Exception as exc:
        return False, f"Could not update {toml_path}: {exc}"


def remove_toml_mcp_server(
    toml_path: Path,
    server_name: str = "fairybread",
) -> tuple[bool, str]:
    if not toml_path.is_file():
        return True, f"No {toml_path.name} present; '{server_name}' is already unlinked."
    try:
        existing = toml_path.read_text(encoding="utf-8")
        if existing.strip():
            try:
                tomllib.loads(existing)
            except tomllib.TOMLDecodeError as exc:
                return False, f"Existing TOML in {toml_path} is invalid ({exc}); left untouched."

        cleaned, removed = _strip_toml_server_blocks(existing, server_name=server_name)
        if not removed:
            return True, f"'{server_name}' was not registered in {toml_path}."

        new_text = (cleaned.rstrip() + "\n") if cleaned.strip() else ""
        if new_text:
            try:
                tomllib.loads(new_text)
            except tomllib.TOMLDecodeError as exc:
                return False, f"Refused to write invalid TOML ({exc}); left untouched."

        _backup_config_file(toml_path)
        toml_path.write_text(new_text, encoding="utf-8")
        return True, f"Removed '{server_name}' MCP server from {toml_path}"
    except Exception as exc:
        return False, f"Could not update {toml_path}: {exc}"


def merge_json_mcp_server(
    json_path: Path,
    entry: dict[str, Any],
    server_name: str = "fairybread",
) -> tuple[bool, str]:
    try:
        data: dict[str, Any] = {}
        if json_path.is_file():
            raw_text = json_path.read_text(encoding="utf-8")
            if raw_text.strip():
                try:
                    loaded = json.loads(raw_text)
                except ValueError as exc:
                    return False, f"Existing JSON in {json_path} is malformed ({exc}); left untouched."
                if not isinstance(loaded, dict):
                    return False, f"Existing JSON in {json_path} is not a JSON object; left untouched."
                data = loaded

        servers = data.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            return False, f"Existing 'mcpServers' in {json_path} is not an object; left untouched."
        servers[server_name] = entry

        _backup_config_file(json_path)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return True, f"Linked '{server_name}' MCP server in {json_path}"
    except Exception as exc:
        return False, f"Could not update {json_path}: {exc}"


def remove_json_mcp_server(
    json_path: Path,
    server_name: str = "fairybread",
) -> tuple[bool, str]:
    if not json_path.is_file():
        return True, f"No {json_path.name} present; '{server_name}' is already unlinked."
    try:
        raw_text = json_path.read_text(encoding="utf-8")
        if not raw_text.strip():
            return True, f"'{server_name}' was not registered in {json_path}."
        try:
            loaded = json.loads(raw_text)
        except ValueError as exc:
            return False, f"Existing JSON in {json_path} is malformed ({exc}); left untouched."
        if not isinstance(loaded, dict):
            return False, f"Existing JSON in {json_path} is not a JSON object; left untouched."

        servers = loaded.get("mcpServers")
        if not isinstance(servers, dict) or server_name not in servers:
            return True, f"'{server_name}' was not registered in {json_path}."

        _backup_config_file(json_path)
        servers.pop(server_name, None)
        json_path.write_text(json.dumps(loaded, indent=2) + "\n", encoding="utf-8")
        return True, f"Removed '{server_name}' MCP server from {json_path}"
    except Exception as exc:
        return False, f"Could not update {json_path}: {exc}"


def _resolve_roots(home_dir: Path | None = None, appdata_dir: Path | None = None) -> tuple[Path, Path]:
    home = home_dir or Path.home()
    appdata = appdata_dir or Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    return home, appdata


def _antigravity_paths(home: Path) -> tuple[Path, Path]:
    return (
        home / ".gemini" / "config" / "mcp_config.json",
        home / ".gemini" / "config" / "skills" / "fairybread-council" / "SKILL.md",
    )


def _codex_config_path(home: Path) -> Path:
    return home / ".codex" / "config.toml"


def _grok_config_path(home: Path) -> Path:
    return home / ".grok" / "config.toml"


def _claude_config_path(appdata: Path) -> Path:
    return appdata / "Claude" / "claude_desktop_config.json"


def is_mcp_server_registered(
    platform_key: str,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> bool:
    home, appdata = _resolve_roots(home_dir, appdata_dir)
    key = (platform_key or "").strip().lower()
    if key == "codex":
        cfg_path, fmt = _codex_config_path(home), "toml"
    elif key == "antigravity":
        cfg_path, _ = _antigravity_paths(home)
        fmt = "json"
    elif key == "grok":
        cfg_path, fmt = _grok_config_path(home), "toml"
    elif key == "claude":
        cfg_path, fmt = _claude_config_path(appdata), "json"
    else:
        return False

    if not cfg_path.is_file():
        return False
    try:
        text = cfg_path.read_text(encoding="utf-8")
        if fmt == "toml":
            parsed = tomllib.loads(text)
            servers = parsed.get("mcp_servers")
            return isinstance(servers, dict) and "fairybread" in servers
        parsed = json.loads(text)
        servers = parsed.get("mcpServers")
        return isinstance(servers, dict) and "fairybread" in servers
    except Exception:
        return False


def install_antigravity_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    entry: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Register Fairybread MCP server in Antigravity mcp_config.json and write the companion SKILL.md."""
    try:
        home, _ = _resolve_roots(home_dir, appdata_dir)
        mcp_cfg, skill_file = _antigravity_paths(home)
        server_entry = entry or get_mcp_server_entry()

        ok, msg = merge_json_mcp_server(mcp_cfg, server_entry, server_name="fairybread")
        if not ok:
            return False, msg

        console_py = str(server_entry.get("command") or resolve_console_python_executable())
        mcp_script = str((server_entry.get("args") or [str(get_mcp_script_path())])[0])
        skill_dir = skill_file.parent
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_md = f"""---
name: fairybread-council
description: Connect to the local Fairybread Multi-AI Council, High-Resolution 300-DPI Image Engine, Shared Memory Palace, and Exhaustive Email Search.
---

# Fairybread Multi-AI Council & Graphics Bridge

Use this skill whenever the user asks to consult their Fairybread council, generate high-resolution images/banners/prints via Fairybread, search their email via Fairybread, or inspect their Shared Memory Palace.

## Native MCP Tools (Configured in mcp_config.json)
Prefer the native MCP tools on server `fairybread`:
- `fairybread_ask_council`
- `fairybread_generate_image`
- `fairybread_search_email`
- `fairybread_search_memory`
- `fairybread_status`

## Fallback CLI Invocation
```powershell
"{console_py}" "{mcp_script}" --cli <tool_name> '<json_args>'
```
"""
        skill_file.write_text(skill_md, encoding="utf-8")
        return True, f"Linked Antigravity MCP ({mcp_cfg}) and skill ({skill_file})"
    except Exception as exc:
        return False, f"Could not install Antigravity bridge: {exc}"


def uninstall_antigravity_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> tuple[bool, str]:
    home, _ = _resolve_roots(home_dir, appdata_dir)
    mcp_cfg, skill_file = _antigravity_paths(home)
    ok, msg = remove_json_mcp_server(mcp_cfg, server_name="fairybread")
    if not ok:
        return False, msg
    try:
        if skill_file.is_file():
            skill_file.unlink()
        if skill_file.parent.is_dir() and not any(skill_file.parent.iterdir()):
            skill_file.parent.rmdir()
    except OSError as exc:
        return False, f"Removed MCP config, but could not remove {skill_file}: {exc}"
    return True, f"Unlinked Antigravity MCP ({mcp_cfg}) and removed skill."


def install_codex_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    entry: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Register Fairybread as a stdio MCP server in ChatGPT Desktop / Codex CLI config.toml."""
    home, _ = _resolve_roots(home_dir, appdata_dir)
    cfg = _codex_config_path(home)
    server_entry = entry or get_mcp_server_entry()
    ok, msg = merge_toml_mcp_server(cfg, server_entry, server_name="fairybread")
    if not ok:
        return False, msg
    return True, f"Linked ChatGPT Desktop / Codex MCP in {cfg}. Restart ChatGPT Desktop and use Codex or Work mode."


def uninstall_codex_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> tuple[bool, str]:
    home, _ = _resolve_roots(home_dir, appdata_dir)
    return remove_toml_mcp_server(_codex_config_path(home), server_name="fairybread")


def install_grok_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    entry: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Register Fairybread as a stdio MCP server in ~/.grok/config.toml (Grok Build CLI / Grok Bot)."""
    home, _ = _resolve_roots(home_dir, appdata_dir)
    cfg = _grok_config_path(home)
    server_entry = entry or get_mcp_server_entry()
    ok, msg = merge_toml_mcp_server(cfg, server_entry, server_name="fairybread")
    if not ok:
        return False, msg
    return True, f"Linked Grok MCP in {cfg}."


def uninstall_grok_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> tuple[bool, str]:
    home, _ = _resolve_roots(home_dir, appdata_dir)
    return remove_toml_mcp_server(_grok_config_path(home), server_name="fairybread")


def install_claude_desktop_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    entry: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Register Fairybread as a local MCP server in Anthropic Claude Desktop."""
    _, appdata = _resolve_roots(home_dir, appdata_dir)
    cfg = _claude_config_path(appdata)
    server_entry = entry or get_mcp_server_entry()
    ok, msg = merge_json_mcp_server(cfg, server_entry, server_name="fairybread")
    if not ok:
        return False, msg
    return True, f"Linked Claude Desktop MCP in {cfg}. Restart Claude Desktop to activate."


def uninstall_claude_desktop_bridge(
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> tuple[bool, str]:
    _, appdata = _resolve_roots(home_dir, appdata_dir)
    return remove_json_mcp_server(_claude_config_path(appdata), server_name="fairybread")


def link_platform_foreman(
    platform_key: str,
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
    entry: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    key = (platform_key or "").strip().lower()
    if key == "codex":
        return install_codex_bridge(home_dir=home_dir, appdata_dir=appdata_dir, entry=entry)
    if key == "antigravity":
        return install_antigravity_bridge(home_dir=home_dir, appdata_dir=appdata_dir, entry=entry)
    if key == "grok":
        return install_grok_bridge(home_dir=home_dir, appdata_dir=appdata_dir, entry=entry)
    if key == "claude":
        return install_claude_desktop_bridge(home_dir=home_dir, appdata_dir=appdata_dir, entry=entry)
    return False, f"Unknown platform: {platform_key}"


def unlink_platform_foreman(
    platform_key: str,
    *,
    home_dir: Path | None = None,
    appdata_dir: Path | None = None,
) -> tuple[bool, str]:
    key = (platform_key or "").strip().lower()
    if key == "codex":
        return uninstall_codex_bridge(home_dir=home_dir, appdata_dir=appdata_dir)
    if key == "antigravity":
        return uninstall_antigravity_bridge(home_dir=home_dir, appdata_dir=appdata_dir)
    if key == "grok":
        return uninstall_grok_bridge(home_dir=home_dir, appdata_dir=appdata_dir)
    if key == "claude":
        return uninstall_claude_desktop_bridge(home_dir=home_dir, appdata_dir=appdata_dir)
    return False, f"Unknown platform: {platform_key}"


def get_mcp_json_snippet(
    python_exe: str | None = None,
    script_path: Path | None = None,
) -> str:
    return json.dumps(
        {"mcpServers": {"fairybread": get_mcp_server_entry(python_exe=python_exe, script_path=script_path)}},
        indent=2,
    )


def get_toml_mcp_snippet(
    python_exe: str | None = None,
    script_path: Path | None = None,
    server_name: str = "fairybread",
) -> str:
    entry = get_mcp_server_entry(python_exe=python_exe, script_path=script_path)
    return _format_toml_server_block(entry, server_name=server_name)


def get_platform_copy_snippet(
    platform_key: str,
    python_exe: str | None = None,
    script_path: Path | None = None,
) -> str:
    key = (platform_key or "").strip().lower()
    if key in ("codex", "grok"):
        return get_toml_mcp_snippet(python_exe=python_exe, script_path=script_path)
    return get_mcp_json_snippet(python_exe=python_exe, script_path=script_path)


MCP_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "fairybread_ask_council",
        "description": "Ask the local Fairybread multi-AI council a question and return the synthesized consensus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Question or task for the Fairybread council."},
                "rounds": {"type": "integer", "description": "Number of deliberation rounds (1 or 2).", "default": 2},
            },
            "required": ["question"],
        },
    },
    {
        "name": "fairybread_generate_image",
        "description": "Generate a high-resolution 300-DPI PNG image, social banner, or wallpaper using Fairybread's frontier image pipeline.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Detailed visual prompt."},
                "title": {"type": "string", "description": "Short image title.", "default": "fairybread_image"},
                "size": {"type": "string", "description": "Preset (youtube_banner, facebook_group, print_8x10, 1024x1024, etc.).", "default": "1024x1024"},
                "quality": {"type": "string", "description": "high (default) or low/fast.", "default": "high"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "fairybread_search_email",
        "description": "Run an exhaustive zero-truncation email search across the user's configured mailbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (e.g. 'from:amazon', 'unread', 'invoice')."},
                "max_fetch_limit": {"type": "integer", "description": "Max emails to retrieve (default 500).", "default": 500},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fairybread_search_memory",
        "description": "Search the local Fairybread Shared Memory Palace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query for the Memory Palace."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fairybread_status",
        "description": "Return the status of the local Fairybread installation, enabled council AIs, and bridge permissions.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "fairybread_submit_job",
        "description": "Start a long-running Fairybread council or natural-language self-patch job asynchronously and return a job_id immediately.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Natural-language question or self-patch instruction for Fairybread."},
                "rounds": {"type": "integer", "description": "Number of deliberation rounds (1 or 2).", "default": 2},
                "auto_reboot": {
                    "type": "boolean",
                    "description": "If True and a verified self-patch succeeds, trigger palace_watchdog hot-reboot automatically.",
                    "default": False,
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "fairybread_job_status",
        "description": "Check status/result of an async Fairybread job started via fairybread_submit_job or a >140s fairybread_ask_council handoff.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID returned by fairybread_submit_job or fairybread_ask_council."},
                "wait_seconds": {"type": "integer", "description": "Optional long-poll wait up to 120s for completion.", "default": 25},
            },
            "required": ["job_id"],
        },
    },
]

_MCP_JOBS_LOCK = threading.RLock()
_MCP_JOBS: dict[str, dict[str, Any]] = {}


def _launch_council_job(
    question: str,
    rounds: int,
    *,
    config_path: Path = CONFIG_PATH,
    depth: int = 0,
    auto_reboot: bool = False,
) -> dict[str, Any]:
    job_id = uuid4().hex[:12]
    done_ev = threading.Event()
    job_rec: dict[str, Any] = {
        "job_id": job_id,
        "question": question,
        "rounds": max(1, min(2, int(rounds))),
        "auto_reboot": bool(auto_reboot),
        "status": "running",
        "phase": "Dispatching to Fairybread Council…",
        "started_at": time.monotonic(),
        "final_answer": "",
        "contributors": [],
        "applied_autopatch_files": [],
        "autopatch_reboot_summary": "",
        "hot_reboot_triggered": False,
        "error": "",
        "done_event": done_ev,
    }
    with _MCP_JOBS_LOCK:
        # Keep bounded history of recent jobs
        if len(_MCP_JOBS) > 64:
            finished_ids = [jid for jid, j in _MCP_JOBS.items() if j.get("status") != "running"]
            for old_id in finished_ids[:32]:
                _MCP_JOBS.pop(old_id, None)
        _MCP_JOBS[job_id] = job_rec

    def _run_inprocess_worker() -> None:
        import importlib
        for _mod_name in ("palace_config", "search_service", "idle_service", "orchestrator", "palace_cli"):
            if _mod_name in sys.modules:
                try:
                    importlib.reload(sys.modules[_mod_name])
                except Exception:
                    pass
        from palace_cli import build_configured_palace

        try:
            palace = build_configured_palace(exclude_local_cli_providers=True, config_path=config_path)

            def _on_phase(ev: Any) -> None:
                if isinstance(ev, dict):
                    txt = str(ev.get("text") or "").strip()
                    if txt:
                        with _MCP_JOBS_LOCK:
                            job_rec["phase"] = txt

            res = palace.run(
                question,
                max_rounds=job_rec["rounds"],
                on_phase_status=_on_phase,
            )
            ans = str(getattr(res, "final_answer", "") or "")
            contribs = list(getattr(res, "contributors", []) or [])
            applied_ap = list(getattr(res, "applied_autopatch_files", None) or [])
            ap_sum = str(getattr(res, "autopatch_reboot_summary", "") or "")
            _finalize_job(ans, contribs, applied_ap, ap_sum)
        except Exception as exc:
            with _MCP_JOBS_LOCK:
                job_rec["error"] = str(exc) or type(exc).__name__
                job_rec["status"] = "error"
                job_rec["phase"] = "Error"
        finally:
            done_ev.set()

    def _finalize_job(ans: str, contribs: list[str], applied_ap: list[str], ap_sum: str) -> None:
        rebooted = False
        if applied_ap:
            if job_rec["auto_reboot"] and IS_DEVELOPER_EDITION and not is_frozen_app():
                wd_script = Path(__file__).with_name("palace_watchdog.py")
                if wd_script.exists():
                    try:
                        subprocess.Popen(
                            [sys.executable, str(wd_script), "--skip-tests", "--summary", ap_sum or "MCP Self-Patch"],
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        rebooted = True
                    except OSError:
                        rebooted = False
            elif not job_rec["auto_reboot"] and "REBOOTING TO CONTINUE NEXT STEP" in ans:
                ans = ans.replace(
                    "REBOOTING TO CONTINUE NEXT STEP",
                    "AUTOPATCH STAGED & SYNCED TO LIVE — REBOOT REQUIRED TO LOAD",
                )
        if ans:
            push_exchange_to_live_palace_window(
                f"🤖 [External Foreman Query]: {question}",
                ans,
                contributors=contribs,
                config_path=config_path,
            )
        with _MCP_JOBS_LOCK:
            job_rec["final_answer"] = ans
            job_rec["contributors"] = contribs
            job_rec["applied_autopatch_files"] = applied_ap
            job_rec["autopatch_reboot_summary"] = ap_sum
            job_rec["hot_reboot_triggered"] = rebooted
            job_rec["status"] = "done"
            job_rec["phase"] = "Completed"

    def _worker() -> None:
        # Spawn a fresh Python child subprocess for every Foreman job so zero stale modules
        # remain stuck in RAM across patches, and all memory is freed cleanly when the job ends.
        if is_frozen_app():
            _run_inprocess_worker()
            return
        import tempfile as _tf
        spec_path: Path | None = None
        out_path: Path | None = None
        try:
            with _tf.NamedTemporaryFile(mode="w", suffix=".spec.json", delete=False, encoding="utf-8") as sf:
                json.dump(
                    {
                        "question": question,
                        "rounds": job_rec["rounds"],
                        "config_path": str(config_path),
                    },
                    sf,
                    ensure_ascii=False,
                )
                spec_path = Path(sf.name)
            out_path = spec_path.with_suffix(".out.json")
            py_exe = resolve_console_python_executable(sys.executable)
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            proc = subprocess.Popen(
                [py_exe, str(Path(__file__).resolve()), "--run-job", str(spec_path), str(out_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(Path(__file__).resolve().parent),
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            _stall_timeout_sec = 150.0
            _last_progress_mono = time.monotonic()
            _stalled_reason = ""
            # Flush any earlier stalled/orphaned child process so nothing stays stuck in RAM
            with _MCP_JOBS_LOCK:
                for _old_jid, _old_rec in list(_MCP_JOBS.items()):
                    if _old_jid != job_id and _old_rec.get("status") == "stalled":
                        _old_p = _old_rec.pop("_proc", None)
                        if _old_p is not None:
                            try:
                                _old_p.kill()
                            except Exception:
                                pass
                job_rec["_proc"] = proc

            def _read_stdout_phases():
                nonlocal _last_progress_mono
                if proc.stdout is None:
                    return
                for raw_ln in proc.stdout:
                    ln = raw_ln.strip()
                    if ln.startswith("FAIRYBREAD_PHASE:"):
                        ph = ln[len("FAIRYBREAD_PHASE:"):].strip()
                        if ph:
                            _last_progress_mono = time.monotonic()
                            with _MCP_JOBS_LOCK:
                                job_rec["phase"] = ph

            _reader_t = threading.Thread(target=_read_stdout_phases, daemon=True)
            _reader_t.start()
            while proc.poll() is None:
                if (time.monotonic() - _last_progress_mono) >= _stall_timeout_sec:
                    with _MCP_JOBS_LOCK:
                        _stuck_ph = str(job_rec.get("phase") or "Dispatching")
                    _stalled_reason = (
                        f"⚠ Job stalled during '{_stuck_ph}' ({int(_stall_timeout_sec)}s with no progress) "
                        f"and was cleanly stopped. Do you want to resubmit the task?"
                    )
                    try:
                        proc.terminate()
                        proc.wait(timeout=3.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    break
                time.sleep(0.5)
            _reader_t.join(timeout=2.0)
            with _MCP_JOBS_LOCK:
                job_rec.pop("_proc", None)
            if _stalled_reason:
                with _MCP_JOBS_LOCK:
                    job_rec["status"] = "stalled"
                    job_rec["phase"] = "Stalled (Stopped Cleanly)"
                    job_rec["error"] = _stalled_reason
                    job_rec["resubmit_prompt"] = _stalled_reason
                    job_rec["resubmit_args"] = {
                        "question": question,
                        "rounds": job_rec["rounds"],
                        "auto_reboot": job_rec["auto_reboot"],
                    }
                return
            rc = proc.wait()
            stderr_txt = proc.stderr.read().strip() if proc.stderr is not None else ""
            if rc != 0 or not out_path.exists():
                raise RuntimeError(stderr_txt or f"Child council job exited with code {rc}")
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            if payload.get("error"):
                raise RuntimeError(str(payload["error"]))
            _finalize_job(
                str(payload.get("final_answer") or ""),
                list(payload.get("contributors") or []),
                list(payload.get("applied_autopatch_files") or []),
                str(payload.get("autopatch_reboot_summary") or ""),
            )
        except Exception as exc:
            with _MCP_JOBS_LOCK:
                job_rec["error"] = str(exc) or type(exc).__name__
                job_rec["status"] = "error"
                job_rec["phase"] = "Error"
        finally:
            for p_tmp in (spec_path, out_path):
                if p_tmp is not None and p_tmp.exists():
                    try:
                        p_tmp.unlink()
                    except OSError:
                        pass
            done_ev.set()

    threading.Thread(target=_worker, daemon=True).start()
    return job_rec


def _snapshot_council_job(job_rec: dict[str, Any]) -> dict[str, Any]:
    with _MCP_JOBS_LOCK:
        elapsed = round(max(0.0, time.monotonic() - float(job_rec.get("started_at") or time.monotonic())), 1)
        out: dict[str, Any] = {
            "job_id": job_rec["job_id"],
            "status": job_rec["status"],
            "elapsed_sec": elapsed,
            "phase": job_rec.get("phase") or "",
        }
        if job_rec["status"] == "done":
            applied_ap = list(job_rec.get("applied_autopatch_files") or [])
            out["final_answer"] = job_rec.get("final_answer") or ""
            out["contributors"] = list(job_rec.get("contributors") or [])
            out["applied_autopatch_files"] = applied_ap
            out["autopatch_reboot_summary"] = job_rec.get("autopatch_reboot_summary") or ""
            out["reboot_required"] = bool(applied_ap)
            out["hot_reboot_triggered"] = bool(job_rec.get("hot_reboot_triggered"))
        elif job_rec["status"] in {"error", "stalled"}:
            out["error"] = job_rec.get("error") or "Unknown error"
            if job_rec.get("resubmit_prompt"):
                out["resubmit_prompt"] = job_rec["resubmit_prompt"]
            if job_rec.get("resubmit_args"):
                out["resubmit_args"] = job_rec["resubmit_args"]
        return out


def push_exchange_to_live_palace_window(
    user_text: str,
    assistant_text: str,
    *,
    contributors: list[str] | None = None,
    config_path: Path = CONFIG_PATH,
) -> bool:
    """Append an external Foreman/MCP exchange to the active SessionStore conversation AND notify the open PalaceWindow over QLocalSocket so it appears immediately on the user's screen."""
    contribs = list(contributors or ["palace"])
    payload = {
        "cmd": "EXTERNAL_EXCHANGE",
        "user_text": user_text,
        "assistant_text": assistant_text,
        "contributors": contribs,
    }
    sent_live = False
    try:
        from PySide6.QtNetwork import QLocalSocket
        sock = QLocalSocket()
        sock.connectToServer("FairybreadPalaceDesktopSingleInstance_v1")
        if sock.waitForConnected(300):
            raw_msg = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            sock.write(raw_msg)
            sock.flush()
            sock.waitForBytesWritten(400)
            sock.disconnectFromServer()
            sent_live = True
    except Exception:
        sent_live = False

    if not sent_live:
        try:
            from palace_config import get_palace_data_root
            from session_store import SessionStore
            store = SessionStore(get_palace_data_root(config_path))
            ctx = store.context(store.selected)
            ctx.append_exchange(user_text, assistant_text, contributors=contribs)
            store.rename_from_question(store.selected, user_text)
            store.save()
        except Exception:
            pass
    return sent_live


def execute_bridge_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    config_path: Path = CONFIG_PATH,
) -> dict[str, Any]:
    cfg = load_bridge_settings(config_path)
    if not cfg.get("enabled", True):
        return {"error": "External Agent Bridge is disabled in Fairybread Settings."}

    depth = get_mcp_depth()
    if depth >= 1 and tool_name not in {"fairybread_status", "fairybread_job_status"}:
        return {"error": "Re-entrant Fairybread MCP call blocked (FAIRYBREAD_MCP_DEPTH >= 1) to prevent feedback loops."}

    if tool_name == "fairybread_status":
        from palace_config import load_enabled_provider_names

        active_cli = [
            f"{pk}_cli" for pk in get_council_cli_platforms(config_path) if find_cli_binary(pk)
        ]
        return {
            "status": "READY",
            "version": FAIRYBREAD_VERSION,
            "enabled_providers": load_enabled_provider_names(config_path=config_path) + active_cli,
            "bridge_settings": cfg,
            "mcp_depth": depth,
        }

    if tool_name == "fairybread_ask_council":
        if not cfg.get("allow_council_query", True):
            return {"error": "Council queries from external agents are disabled in Fairybread Settings."}
        q = str(arguments.get("question", "")).strip()
        if not q:
            return {"error": "Question cannot be empty."}
        rounds = max(1, min(2, int(arguments.get("rounds", 2))))
        try:
            wait_sec = max(5.0, min(145.0, float(arguments.get("handoff_seconds", 140.0))))
        except (TypeError, ValueError):
            wait_sec = 140.0
        job_rec = _launch_council_job(q, rounds, config_path=config_path, depth=depth)
        finished = job_rec["done_event"].wait(timeout=wait_sec)
        snap = _snapshot_council_job(job_rec)
        if not finished:
            snap["status"] = "running_in_background"
            snap["note"] = (
                "Job is still running inside Fairybread. Call fairybread_job_status(job_id=...) "
                "or check the live Fairybread window for completion."
            )
            return snap
        if snap.get("error"):
            return {"error": snap["error"], "job_id": snap["job_id"]}
        return {
            "final_answer": snap.get("final_answer", ""),
            "contributors": snap.get("contributors", []),
            "job_id": snap["job_id"],
        }

    if tool_name == "fairybread_submit_job":
        if not cfg.get("allow_council_query", True):
            return {"error": "Council queries from external agents are disabled in Fairybread Settings."}
        q = str(arguments.get("question", "")).strip()
        if not q:
            return {"error": "Question cannot be empty."}
        rounds = max(1, min(2, int(arguments.get("rounds", 2))))
        auto_reboot = bool(arguments.get("auto_reboot", False))
        job_rec = _launch_council_job(
            q, rounds, config_path=config_path, depth=depth, auto_reboot=auto_reboot
        )
        return _snapshot_council_job(job_rec)

    if tool_name == "fairybread_job_status":
        jid = str(arguments.get("job_id", "")).strip()
        with _MCP_JOBS_LOCK:
            job_rec = _MCP_JOBS.get(jid)
        if job_rec is None:
            return {"error": f"Unknown or expired Fairybread MCP job_id: {jid}"}
        try:
            wait_s = max(0.0, min(120.0, float(arguments.get("wait_seconds", 25.0))))
        except (TypeError, ValueError):
            wait_s = 25.0
        if wait_s > 0:
            job_rec["done_event"].wait(timeout=wait_s)
        return _snapshot_council_job(job_rec)

    if tool_name == "fairybread_generate_image":
        if not cfg.get("allow_image_generation", True):
            return {"error": "Image generation from external agents is disabled in Fairybread Settings."}
        from PySide6.QtGui import QGuiApplication

        QGuiApplication.instance() or QGuiApplication([])
        from palace_theme import generate_ai_image_to_png, get_image_engine_badge

        prm = str(arguments.get("prompt", ""))
        ttl = str(arguments.get("title", "fairybread_image"))
        sz = str(arguments.get("size", "1024x1024"))
        qual = str(arguments.get("quality", "high"))
        p = generate_ai_image_to_png(
            prompt=prm,
            title=ttl,
            size=sz,
            quality=qual,
            allow_network=True,
        )
        if p and p.exists():
            eng = get_image_engine_badge(p)
            push_exchange_to_live_palace_window(
                f"🤖 [External Foreman Drawing Request]: {ttl} ({sz})",
                f'Rendered visual concept ({eng}):\n\n[GENERATE_IMAGE path="{p}" title="{ttl}" size="{sz}" quality="{qual}" prompt="{prm}"]',
                contributors=["gemini", "openai"],
                config_path=config_path,
            )
            return {"image_path": str(p), "engine": eng}
        return {"error": "Image generation failed or no image provider keys configured."}

    if tool_name == "fairybread_search_email":
        if not cfg.get("allow_email_search", True):
            return {"error": "Email search from external agents is disabled in Fairybread Settings."}
        from email_service import exhaustive_search_emails

        res = exhaustive_search_emails(
            str(arguments.get("query", "")),
            max_fetch_limit=int(arguments.get("max_fetch_limit", 500)),
        )
        return {
            "succeeded": res.succeeded,
            "total_matched": res.total_matched,
            "analyzed_count": res.analyzed_count,
            "folder_searched": res.folder_searched,
            "formatted": res.format_for_council_prompt(),
            "error": res.error,
        }

    if tool_name == "fairybread_search_memory":
        if not cfg.get("allow_memory_search", True):
            return {"error": "Memory search from external agents is disabled in Fairybread Settings."}
        from memory_service import MemoryService

        ms = MemoryService()
        mres = ms.search(str(arguments.get("query", "")))
        return {"succeeded": mres.succeeded, "context": mres.context, "error": mres.error}

    return {"error": f"Unknown Fairybread MCP tool: {tool_name}"}


def run_stdio_mcp_server() -> None:
    """Standard JSON-RPC 2.0 stdio MCP server loop with stdout isolation."""
    real_stdout = sys.stdout
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "fairybread-mcp", "version": FAIRYBREAD_VERSION},
                },
            }
        elif method == "tools/list":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": MCP_TOOLS_SCHEMA},
            }
        elif method == "tools/call":
            t_name = str(params.get("name", ""))
            t_args = params.get("arguments") or {}
            with contextlib.redirect_stdout(sys.stderr):
                out = execute_bridge_tool(t_name, t_args)
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(out, indent=2)}],
                    "isError": "error" in out and bool(out["error"]),
                },
            }
        elif req_id is not None:
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}
        else:
            continue

        real_stdout.write(json.dumps(resp) + "\n")
        real_stdout.flush()


def test_mcp_bridge_live(
    script_path: Path | None = None,
    timeout_sec: float = 12.0,
) -> tuple[bool, str]:
    """Spawn Fairybread MCP server (python.exe fairybread_mcp.py or frozen FairybreadMCP.exe) over stdio pipes."""
    use_frozen_exe = False
    frozen_exe = get_app_install_dir() / "FairybreadMCP.exe"
    if script_path is None and is_frozen_app() and frozen_exe.is_file():
        use_frozen_exe = True
        cmd = [str(frozen_exe)]
        py_exe = str(frozen_exe)
    else:
        py_exe = resolve_console_python_executable()
        mcp_script = Path(script_path or get_mcp_script_path())
        if not mcp_script.is_file():
            return False, f"MCP script not found: {mcp_script}"
        cmd = [py_exe, str(mcp_script)]

    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "self-test", "version": "1.0"}},
        },
        {"jsonrpc": "2.0", "id": 2, "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "fairybread_status", "arguments": {}},
        },
    ]
    # Note: notifications/initialized has no id so it produces no reply; avoid duplicate id by omitting id on notification
    requests[1] = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    payload = "\n".join(json.dumps(r) for r in requests) + "\n"

    env = dict(os.environ)
    env["FAIRYBREAD_MCP_DEPTH"] = "0"
    env.setdefault("PYTHONUNBUFFERED", "1")

    kwargs: dict[str, Any] = {
        "input": payload,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_sec,
        "env": env,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired:
        return False, f"MCP self-test timed out after {timeout_sec:.0f}s."
    except Exception as exc:
        return False, f"Could not launch MCP server '{cmd[0]}': {exc}"

    if proc.returncode != 0:
        err = (proc.stderr or f"exit code {proc.returncode}").strip()[:280]
        return False, f"MCP server exited with code {proc.returncode}: {err}"

    responses: dict[int, dict[str, Any]] = {}
    for raw_line in (proc.stdout or "").splitlines():
        clean = raw_line.strip()
        if not clean:
            continue
        try:
            obj = json.loads(clean)
        except ValueError as exc:
            return False, f"Corrupt non-JSON stdout from MCP server ({exc}): {clean[:120]}"
        if isinstance(obj, dict) and obj.get("id") is not None:
            responses[int(obj["id"])] = obj

    init_res = responses.get(1, {}).get("result") or {}
    if not init_res.get("protocolVersion"):
        return False, "MCP handshake failed: initialize returned no protocolVersion."

    tools = (responses.get(2, {}).get("result") or {}).get("tools") or []
    if len(tools) < 5:
        return False, f"MCP tools/list expected >= 5 tools, got {len(tools)}."

    status_call = responses.get(3, {}).get("result") or {}
    content_items = status_call.get("content") or []
    if not content_items:
        return False, "MCP fairybread_status returned empty content."
    try:
        status_json = json.loads(content_items[0].get("text", "{}"))
    except ValueError as exc:
        return False, f"MCP fairybread_status payload was not valid JSON: {exc}"

    if status_call.get("isError"):
        return False, f"MCP bridge disabled or errored: {status_json.get('error', 'unknown error')}"
    if status_json.get("status") != "READY":
        return False, f"MCP bridge status was '{status_json.get('status')}', expected READY."

    provs = status_json.get("enabled_providers") or []
    return True, f"MCP stdio verified ({Path(py_exe).name}): {len(tools)} tools ready, {len(provs)} AI(s) active."


def _execute_child_job_cli(spec_path_str: str, out_path_str: str) -> int:
    """Entry point for fresh child-subprocess Foreman jobs (guarantees zero stale modules in RAM)."""
    spec = json.loads(Path(spec_path_str).read_text(encoding="utf-8"))
    question = str(spec.get("question") or "")
    rounds = max(1, min(2, int(spec.get("rounds", 2))))
    cfg_p = Path(str(spec.get("config_path") or CONFIG_PATH))
    out_p = Path(out_path_str)
    try:
        from palace_cli import build_configured_palace
        palace = build_configured_palace(exclude_local_cli_providers=True, config_path=cfg_p)

        def _on_phase(ev: Any) -> None:
            if isinstance(ev, dict):
                txt = str(ev.get("text") or "").strip().replace("\n", " ")
                if txt:
                    print(f"FAIRYBREAD_PHASE:{txt}", flush=True)

        res = palace.run(question, max_rounds=rounds, on_phase_status=_on_phase)
        payload = {
            "final_answer": str(getattr(res, "final_answer", "") or ""),
            "contributors": list(getattr(res, "contributors", []) or []),
            "applied_autopatch_files": list(getattr(res, "applied_autopatch_files", None) or []),
            "autopatch_reboot_summary": str(getattr(res, "autopatch_reboot_summary", "") or ""),
            "error": "",
        }
        out_p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return 0
    except Exception as exc:
        out_p.write_text(json.dumps({"error": str(exc) or type(exc).__name__}, ensure_ascii=False), encoding="utf-8")
        return 1


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--run-job":
        sys.exit(_execute_child_job_cli(sys.argv[2], sys.argv[3]))
    elif len(sys.argv) >= 3 and sys.argv[1] == "--cleanup-install-dir":
        removed = cleanup_external_mcp_for_dir(sys.argv[2])
        print(json.dumps({"removed": removed}, indent=2))
    elif len(sys.argv) >= 3 and sys.argv[1] == "--cli":
        t_name = sys.argv[2]
        t_args = json.loads(sys.argv[3]) if len(sys.argv) >= 4 else {}
        print(json.dumps(execute_bridge_tool(t_name, t_args), indent=2))
    else:
        run_stdio_mcp_server()
