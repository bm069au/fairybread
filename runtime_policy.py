"""Soft-coded live runtime policy store for Fairybread.

Stores per-provider and per-file runtime limits, cooldowns, and bounded error
fingerprints in atomically-written JSON so policies update live with zero
recompile. Immutable safety kernel clamps and locked flags are enforced on both
write and read paths so hand-edited JSON files cannot weaken them.
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from typing import Any

IMMUTABLE_SAFETY_BOUNDS: dict[str, tuple[int, int]] = {
    "max_output_tokens": (512, 32768),
    "max_hunks_per_call": (1, 12),
    "max_payload_chars": (4000, 120000),
}

IMMUTABLE_SAFETY_FLAGS: tuple[str, ...] = (
    "require_compile",
    "require_diff_review",
    "fail_closed_access",
)

_DEFAULT_LIMITS: dict[str, int] = {
    "max_output_tokens": 8192,
    "max_hunks_per_call": 6,
    "max_payload_chars": 40000,
}

_DEFAULT_FILE_POLICY: dict[str, Any] = {
    "preferred_max_hunk_lines": 80,
    "prefer_symbol_anchors": True,
}

_LOCK = threading.RLock()
_ERROR_LOCK = threading.Lock()
_ERROR_JOBS: OrderedDict[str, OrderedDict[tuple[str, str], int]] = OrderedDict()


def _sandbox_root() -> Path:
    try:
        import palace_ouroboros  # type: ignore
        root = getattr(palace_ouroboros, "SANDBOX_ROOT", None)
        if root:
            return Path(root).expanduser().resolve()
    except Exception:
        pass
    fallback = os.environ.get("IDLE_SANDBOX_ROOT", "").strip()
    if fallback:
        return Path(fallback).expanduser().resolve()
    for cand in (
        Path(r"C:\Palace_Idle_Sandbox"),
        Path.cwd() / "exp_mempalace",
        Path.cwd(),
    ):
        try:
            if cand.exists():
                return cand.resolve()
        except OSError:
            continue
    return (Path(__file__).resolve().parent / "exp_mempalace").resolve()


def _policy_path() -> Path:
    return _sandbox_root() / "runtime_policies.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_store() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": _utc_now(),
        "global": {},
        "providers": {},
        "files": {},
    }


def _clamp_int(value: Any, bounds: tuple[int, int], default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(bounds[0], min(bounds[1], number))


def _enforce_entry(entry: Any) -> dict[str, Any]:
    result = dict(entry) if isinstance(entry, dict) else {}
    for name, bounds in IMMUTABLE_SAFETY_BOUNDS.items():
        if name in result:
            result[name] = _clamp_int(result[name], bounds, _DEFAULT_LIMITS[name])
    for flag in IMMUTABLE_SAFETY_FLAGS:
        result[flag] = True
    return result


def _normalize_store(raw: Any) -> dict[str, Any]:
    store = _new_store()
    if not isinstance(raw, dict):
        return store
    store["version"] = 1
    store["updated_at"] = str(raw.get("updated_at") or _utc_now())
    for scope in ("global", "providers", "files"):
        value = raw.get(scope)
        if scope == "global":
            store[scope] = _enforce_entry(value)
        elif isinstance(value, dict):
            normalized: dict[str, Any] = {}
            for key, entry in value.items():
                if isinstance(key, str) and key.strip() and isinstance(entry, dict):
                    normalized[key] = _enforce_entry(entry)
            store[scope] = normalized
    return store


def _read_store_unlocked() -> dict[str, Any]:
    path = _policy_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return _new_store()
    return _normalize_store(raw)


def _write_store_unlocked(store: dict[str, Any]) -> None:
    path = _policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = _normalize_store(store)
    normalized["updated_at"] = _utc_now()
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(normalized, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _prune_expired(store: dict[str, Any], now: float | None = None) -> int:
    current = time.time() if now is None else now
    removed = 0
    for scope in ("providers", "files"):
        entries = store.get(scope, {})
        if not isinstance(entries, dict):
            continue
        for key in list(entries):
            expiry = entries[key].get("_expires_at")
            try:
                expired = expiry is not None and float(expiry) <= current
            except (TypeError, ValueError, OverflowError):
                expired = True
            if expired:
                del entries[key]
                removed += 1
    global_entry = store.get("global", {})
    if isinstance(global_entry, dict) and "_expires_at" in global_entry:
        try:
            expired = float(global_entry["_expires_at"]) <= current
        except (TypeError, ValueError, OverflowError):
            expired = True
        if expired:
            store["global"] = {}
            removed += 1
    return removed


def load_runtime_policies() -> dict[str, Any]:
    """Load policies, auto-prune expired TTL entries, and enforce safety clamps on load."""
    with _LOCK:
        store = _read_store_unlocked()
        pruned = _prune_expired(store)
        if pruned:
            try:
                _write_store_unlocked(store)
            except OSError:
                pass
        return deepcopy(_normalize_store(store))


def clear_expired_policies() -> int:
    with _LOCK:
        store = _read_store_unlocked()
        removed = _prune_expired(store)
        if removed:
            _write_store_unlocked(store)
        return removed


def _effective_limits(global_policy: dict[str, Any], local_policy: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = dict(_DEFAULT_LIMITS)
    for source in (global_policy, local_policy):
        for name in IMMUTABLE_SAFETY_BOUNDS:
            if name in source:
                result[name] = source[name]
    return _enforce_entry(result)


def get_provider_policy(provider: str) -> dict[str, Any]:
    store = load_runtime_policies()
    name = str(provider or "").strip().lower()
    local = store.get("providers", {}).get(name, {})
    global_policy = store.get("global", {})
    result = dict(local) if isinstance(local, dict) else {}
    result.update(_effective_limits(global_policy, result))
    result["wallet_state"] = str(result.get("wallet_state", "ok"))
    result["cooldown_until"] = result.get("cooldown_until", 0.0)
    for flag in IMMUTABLE_SAFETY_FLAGS:
        result[flag] = True
    return result


def get_file_policy(relpath: str) -> dict[str, Any]:
    store = load_runtime_policies()
    key = str(relpath or "").replace("\\", "/").strip().lstrip("/").lower()
    entry = store.get("files", {}).get(key, {})
    result = dict(_DEFAULT_FILE_POLICY)
    if isinstance(entry, dict):
        result.update(entry)
    try:
        result["preferred_max_hunk_lines"] = max(
            1, min(500, int(result["preferred_max_hunk_lines"]))
        )
    except (TypeError, ValueError, OverflowError):
        result["preferred_max_hunk_lines"] = _DEFAULT_FILE_POLICY["preferred_max_hunk_lines"]
    result["prefer_symbol_anchors"] = bool(result.get("prefer_symbol_anchors", True))
    return result


def update_policy(
    scope: str,
    key: str,
    updates: dict[str, Any],
    *,
    ttl_seconds: float | None = 3600.0,
    reason: str = "",
) -> dict[str, Any]:
    """Merge one policy entry; safety bounds are clamped and flags stay locked True."""
    scope_name = str(scope or "").strip().lower()
    if scope_name not in {"providers", "files", "global"}:
        raise ValueError("scope must be 'providers', 'files', or 'global'")
    if not isinstance(updates, dict):
        raise TypeError("updates must be a dictionary")
    entry_key = str(key or "").strip()
    if scope_name != "global" and not entry_key:
        raise ValueError("key must not be empty for provider or file policies")
    if scope_name == "files":
        entry_key = entry_key.replace("\\", "/").lstrip("/").lower()
    elif scope_name == "providers":
        entry_key = entry_key.lower()

    incoming = deepcopy(updates)
    for flag in IMMUTABLE_SAFETY_FLAGS:
        incoming.pop(flag, None)
    for name, bounds in IMMUTABLE_SAFETY_BOUNDS.items():
        if name in incoming:
            incoming[name] = _clamp_int(incoming[name], bounds, _DEFAULT_LIMITS[name])

    with _LOCK:
        store = _read_store_unlocked()
        _prune_expired(store)
        if scope_name == "global":
            old = store.get("global", {})
            entry = dict(old) if isinstance(old, dict) else {}
        else:
            group = store.setdefault(scope_name, {})
            old = group.get(entry_key, {})
            entry = dict(old) if isinstance(old, dict) else {}
        entry.update(incoming)
        if ttl_seconds is None:
            entry.pop("_expires_at", None)
        else:
            try:
                ttl = max(0.0, float(ttl_seconds))
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("ttl_seconds must be a non-negative number or None") from exc
            entry["_expires_at"] = time.time() + ttl
        if reason:
            entry["_reason"] = str(reason)[:1000]
        entry = _enforce_entry(entry)
        if scope_name == "global":
            store["global"] = entry
        else:
            store[scope_name][entry_key] = entry
        _write_store_unlocked(store)
        return deepcopy(entry)


def record_error_fingerprint(
    job_id: str,
    error_sig: str,
    action: str,
    *,
    max_repeats: int = 2,
    max_jobs: int = 200,
    max_entries_per_job: int = 50,
) -> bool:
    """Record a bounded error/action fingerprint; return False once repeats >= max_repeats."""
    job = str(job_id or "")[:256] or "unknown"
    fingerprint = (str(error_sig or "")[:1000], str(action or "")[:300])
    jobs_cap = max(1, int(max_jobs))
    entries_cap = max(1, int(max_entries_per_job))
    repeat_cap = max(1, int(max_repeats))
    with _ERROR_LOCK:
        entries = _ERROR_JOBS.pop(job, OrderedDict())
        count = entries.get(fingerprint, 0)
        entries[fingerprint] = count + 1
        while len(entries) > entries_cap:
            entries.popitem(last=False)
        _ERROR_JOBS[job] = entries
        while len(_ERROR_JOBS) > jobs_cap:
            _ERROR_JOBS.popitem(last=False)
        return count < repeat_cap


def format_policy_constraints_for_provider(provider: str, target_file: str = "") -> str:
    policy = get_provider_policy(provider)
    lines = [
        f"Runtime safety constraints for provider '{provider}':",
        f"- max_output_tokens: {policy['max_output_tokens']}",
        f"- max_hunks_per_call: {policy['max_hunks_per_call']}",
        f"- max_payload_chars: {policy['max_payload_chars']}",
        "- require_compile: true",
        "- require_diff_review: true",
        "- fail_closed_access: true",
        f"- wallet_state: {policy['wallet_state']}",
        f"- cooldown_until: {policy['cooldown_until']}",
    ]
    if target_file:
        file_policy = get_file_policy(target_file)
        lines.extend([
            f"- target_file: {target_file}",
            f"- preferred_max_hunk_lines: {file_policy['preferred_max_hunk_lines']}",
            f"- prefer_symbol_anchors: {str(file_policy['prefer_symbol_anchors']).lower()}",
        ])
    return "\n".join(lines)