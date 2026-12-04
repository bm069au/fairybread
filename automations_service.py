"""Crash-safe recurring background automations store and scheduler for Fairybread."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import threading
from typing import Any
from uuid import uuid4

_AUTOMATIONS_LOCK = threading.RLock()


def default_automations_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(local_app_data) / "Palace" / "automations.json"


def _is_pid_alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes

            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
                False,
                int(pid),
            )
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    STILL_ACTIVE = 259
                    return exit_code.value == STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _parse_hhmm(raw: str | None) -> tuple[int, int]:
    txt = str(raw or "09:00").strip()
    parts = txt.split(":", 1)
    try:
        hh = max(0, min(23, int(parts[0])))
        mm = max(0, min(59, int(parts[1]))) if len(parts) > 1 else 0
        return hh, mm
    except (TypeError, ValueError):
        return 9, 0


def compute_next_run_at(job: dict[str, Any], *, now: datetime | None = None) -> str:
    """Return the next ISO timestamp strictly after `now`."""
    cur = now or datetime.now()
    kind = str(job.get("schedule_kind") or "daily").strip().lower()
    if kind == "interval_hours":
        try:
            hours = max(1, min(168, int(job.get("interval_hours") or 6)))
        except (TypeError, ValueError):
            hours = 6
        return (cur + timedelta(hours=hours)).replace(microsecond=0).isoformat()

    hh, mm = _parse_hhmm(job.get("time_hhmm"))
    if kind == "weekly":
        try:
            target_wd = max(0, min(6, int(job.get("weekday") or 0)))
        except (TypeError, ValueError):
            target_wd = 0
        days_ahead = (target_wd - cur.weekday()) % 7
        candidate = cur.replace(hour=hh, minute=mm, second=0, microsecond=0) + timedelta(days=days_ahead)
        if candidate <= cur:
            candidate += timedelta(days=7)
        return candidate.isoformat()

    # Default: "daily"
    candidate = cur.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if candidate <= cur:
        candidate += timedelta(days=1)
    return candidate.isoformat()


def _normalize_job(raw: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    cur = now or datetime.now()
    kind = str(raw.get("schedule_kind") or "daily").strip().lower()
    if kind not in {"interval_hours", "daily", "weekly"}:
        kind = "daily"
    try:
        hours = max(1, min(168, int(raw.get("interval_hours") or 6)))
    except (TypeError, ValueError):
        hours = 6
    try:
        wd = max(0, min(6, int(raw.get("weekday") or 0)))
    except (TypeError, ValueError):
        wd = 0
    hh, mm = _parse_hhmm(raw.get("time_hhmm"))
    sess_mode = str(raw.get("session_mode") or "new").strip().lower()
    if sess_mode not in {"new", "reuse"}:
        sess_mode = "new"
    job: dict[str, Any] = {
        "id": str(raw.get("id") or uuid4().hex),
        "name": str(raw.get("name") or "Untitled Automation").strip() or "Untitled Automation",
        "prompt": str(raw.get("prompt") or "").strip(),
        "enabled": bool(raw.get("enabled", True)),
        "schedule_kind": kind,
        "interval_hours": hours,
        "time_hhmm": f"{hh:02d}:{mm:02d}",
        "weekday": wd,
        "session_mode": sess_mode,
        "reuse_session_id": str(raw.get("reuse_session_id") or "").strip(),
        "next_run_at": str(raw.get("next_run_at") or "").strip(),
        "last_run_at": str(raw.get("last_run_at") or "").strip(),
        "last_status": str(raw.get("last_status") or "never").strip() or "never",
        "last_session_id": str(raw.get("last_session_id") or "").strip(),
        "last_error": str(raw.get("last_error") or "").strip(),
        "running_pid": raw.get("running_pid") if isinstance(raw.get("running_pid"), int) else None,
        "running_started_at": str(raw.get("running_started_at") or "").strip(),
    }
    if not job["next_run_at"]:
        job["next_run_at"] = compute_next_run_at(job, now=cur)
    return job


def load_automations(path: Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else default_automations_path()
    with _AUTOMATIONS_LOCK:
        if not target.exists():
            return []
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            return []
        items = raw.get("jobs", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        return [_normalize_job(item) for item in items if isinstance(item, dict)]


def save_automations(jobs: list[dict[str, Any]], path: Path | None = None) -> list[dict[str, Any]]:
    target = Path(path) if path is not None else default_automations_path()
    normalized = [_normalize_job(j) for j in jobs if isinstance(j, dict)]
    with _AUTOMATIONS_LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + f".tmp_{os.getpid()}_{threading.get_ident()}")
        payload = {"version": 1, "jobs": normalized}
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    return normalized


def upsert_automation(job_data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    with _AUTOMATIONS_LOCK:
        jobs = load_automations(path)
        now = datetime.now()
        jid = str(job_data.get("id") or "").strip()
        existing = next((j for j in jobs if j["id"] == jid), None) if jid else None
        merged = dict(existing or {})
        merged.update(job_data)
        if not jid:
            merged["id"] = uuid4().hex
        # Recompute next_run_at when creating without explicit next_run_at or when schedule parameters changed
        has_explicit_next = bool(str(job_data.get("next_run_at") or "").strip())
        if not has_explicit_next and (
            existing is None
            or not str(merged.get("next_run_at") or "").strip()
            or any(
                merged.get(k) != existing.get(k)
                for k in ("schedule_kind", "interval_hours", "time_hhmm", "weekday")
            )
        ):
            merged["next_run_at"] = compute_next_run_at(merged, now=now)
        norm = _normalize_job(merged, now=now)
        if existing is not None:
            jobs = [norm if j["id"] == norm["id"] else j for j in jobs]
        else:
            jobs.append(norm)
        save_automations(jobs, path)
        return norm


def set_automation_enabled(job_id: str, enabled: bool, path: Path | None = None) -> dict[str, Any] | None:
    with _AUTOMATIONS_LOCK:
        jobs = load_automations(path)
        updated: dict[str, Any] | None = None
        now = datetime.now()
        for j in jobs:
            if j["id"] == job_id:
                j["enabled"] = bool(enabled)
                if enabled:
                    j["next_run_at"] = compute_next_run_at(j, now=now)
                updated = dict(j)
                break
        if updated is not None:
            save_automations(jobs, path)
        return updated


def delete_automation(job_id: str, path: Path | None = None) -> bool:
    with _AUTOMATIONS_LOCK:
        jobs = load_automations(path)
        new_jobs = [j for j in jobs if j["id"] != job_id]
        if len(new_jobs) == len(jobs):
            return False
        save_automations(new_jobs, path)
        return True


def recover_stale_running_locks(path: Path | None = None, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Clear orphaned running locks left behind by crashes or hot-reboots."""
    cur = now or datetime.now()
    with _AUTOMATIONS_LOCK:
        jobs = load_automations(path)
        changed = False
        cur_pid = os.getpid()
        for j in jobs:
            rpid = j.get("running_pid")
            if rpid is not None and (rpid != cur_pid or not _is_pid_alive(rpid)):
                if rpid == cur_pid:
                    continue
                j["running_pid"] = None
                j["running_started_at"] = ""
                if j.get("last_status") == "running":
                    j["last_status"] = "interrupted"
                if not j.get("next_run_at"):
                    j["next_run_at"] = compute_next_run_at(j, now=cur)
                changed = True
            elif j.get("last_status") == "running" and rpid is None:
                j["last_status"] = "interrupted"
                changed = True
        if changed:
            save_automations(jobs, path)
        return jobs


def claim_due_jobs(
    path: Path | None = None,
    *,
    now: datetime | None = None,
    running_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Claim all due enabled jobs, coalescing missed sleep windows to at most ONE run."""
    cur = now or datetime.now()
    in_mem_running = set(running_ids or set())
    claimed: list[dict[str, Any]] = []
    with _AUTOMATIONS_LOCK:
        jobs = load_automations(path)
        changed = False
        for j in jobs:
            if not j.get("enabled") or not str(j.get("prompt") or "").strip():
                continue
            if j["id"] in in_mem_running:
                continue
            rpid = j.get("running_pid")
            if rpid is not None and _is_pid_alive(rpid):
                continue
            try:
                due_at = datetime.fromisoformat(str(j.get("next_run_at") or ""))
            except ValueError:
                due_at = cur
            if cur >= due_at:
                # Coalesce any missed sleep windows into ONE run and push next_run_at strictly into the future
                j["next_run_at"] = compute_next_run_at(j, now=cur)
                j["running_pid"] = os.getpid()
                j["running_started_at"] = cur.replace(microsecond=0).isoformat()
                j["last_status"] = "running"
                j["last_error"] = ""
                changed = True
                claimed.append(dict(j))
        if changed:
            save_automations(jobs, path)
    return claimed


def mark_job_started(job_id: str, path: Path | None = None, *, now: datetime | None = None) -> dict[str, Any] | None:
    cur = now or datetime.now()
    with _AUTOMATIONS_LOCK:
        jobs = load_automations(path)
        found: dict[str, Any] | None = None
        for j in jobs:
            if j["id"] == job_id:
                j["running_pid"] = os.getpid()
                j["running_started_at"] = cur.replace(microsecond=0).isoformat()
                j["last_status"] = "running"
                j["last_error"] = ""
                j["next_run_at"] = compute_next_run_at(j, now=cur)
                found = dict(j)
                break
        if found is not None:
            save_automations(jobs, path)
        return found


def mark_job_finished(
    job_id: str,
    *,
    ok: bool,
    session_id: str = "",
    error: str = "",
    path: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    cur = now or datetime.now()
    with _AUTOMATIONS_LOCK:
        jobs = load_automations(path)
        found: dict[str, Any] | None = None
        for j in jobs:
            if j["id"] == job_id:
                j["running_pid"] = None
                j["running_started_at"] = ""
                j["last_run_at"] = cur.replace(microsecond=0).isoformat()
                j["last_status"] = "ok" if ok else "error"
                j["last_error"] = "" if ok else str(error or "Failed")[:400]
                if session_id:
                    j["last_session_id"] = session_id
                    if j.get("session_mode") == "reuse":
                        j["reuse_session_id"] = session_id
                found = dict(j)
                break
        if found is not None:
            save_automations(jobs, path)
        return found


_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def format_schedule_human(job: dict[str, Any]) -> str:
    kind = str(job.get("schedule_kind") or "daily").strip().lower()
    if kind == "interval_hours":
        h = int(job.get("interval_hours") or 6)
        return f"Every {h}h"
    hhmm = str(job.get("time_hhmm") or "09:00")
    if kind == "weekly":
        wd = max(0, min(6, int(job.get("weekday") or 0)))
        return f"Weekly { _WEEKDAY_NAMES[wd] } {hhmm}"
    return f"Daily {hhmm}"
