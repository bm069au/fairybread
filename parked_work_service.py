"""Durable local recovery journal for Fairybread coding and patch jobs."""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


_LOCK = threading.RLock()
_LEASES = {}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _root():
    from palace_config import get_palace_data_root
    root = Path(get_palace_data_root()) / "parked_work"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _job_id(value):
    return uuid.UUID(str(value)).hex


@contextmanager
def _db():
    con = sqlite3.connect(str(_root() / "parked_work.sqlite3"), timeout=10)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=10000")
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
        con.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                created TEXT NOT NULL,
                updated TEXT NOT NULL,
                state TEXT NOT NULL,
                target TEXT NOT NULL,
                title TEXT NOT NULL,
                original_input TEXT NOT NULL,
                project_folder TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                failure TEXT NOT NULL DEFAULT '',
                critical INTEGER NOT NULL DEFAULT 0,
                retry_of TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                stamp TEXT NOT NULL,
                kind TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS parked_jobs_state
                ON jobs(state, updated);
            CREATE INDEX IF NOT EXISTS parked_events_job
                ON events(job_id, seq);
        """)
        with con:
            yield con
    finally:
        con.close()


def _lease_path(jid):
    return _root() / (_job_id(jid) + ".lock")


def _acquire(jid):
    """Acquire a process-owned lease, released automatically on hard exit."""
    fp = _lease_path(jid).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            fp.seek(0, os.SEEK_END)
            if fp.tell() == 0:
                fp.write(b"0")
                fp.flush()
            fp.seek(0)
            msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fp
    except BaseException:
        fp.close()
        raise


def _release(jid):
    fp = _LEASES.pop(jid, None)
    if fp is not None:
        fp.close()
    try:
        _lease_path(jid).unlink(missing_ok=True)
    except OSError:
        pass


def begin_job(original_input, *, target, title="", project_folder="",
              retry_of=""):
    """Commit the original request before dispatching any coding work."""
    if target not in ("fairybread", "external"):
        raise ValueError("Expected fairybread or external target")
    jid = uuid.uuid4().hex
    original = str(original_input)
    label = " ".join(str(title or original).split())[:120] or "Coding job"
    parent = _job_id(retry_of) if retry_of else ""
    stamp = _now()
    with _LOCK:
        _LEASES[jid] = _acquire(jid)
        try:
            with _db() as con:
                if parent and not con.execute(
                    "SELECT 1 FROM jobs WHERE id=? AND state='parked'",
                    (parent,),
                ).fetchone():
                    raise ValueError("Original parked job no longer exists")
                con.execute(
                    """INSERT INTO jobs
                       (id,created,updated,state,target,title,original_input,
                        project_folder,retry_of)
                       VALUES (?,?,?,'running',?,?,?,?,?)""",
                    (jid, stamp, stamp, target, label, original,
                     str(project_folder or ""), parent),
                )
                con.execute(
                    """INSERT INTO events(job_id,stamp,kind,body)
                       VALUES (?,?,'started','Coding job started.')""",
                    (jid, stamp),
                )
        except BaseException:
            _release(jid)
            raise
    return jid


def record_event(job_id, kind, body="", *, provider=""):
    """Append one process event or verbatim artifact without truncation."""
    jid = _job_id(job_id)
    stamp = _now()
    with _LOCK, _db() as con:
        changed = con.execute(
            """UPDATE jobs SET updated=?
               WHERE id=? AND state IN ('running','verifying')""",
            (stamp, jid),
        ).rowcount
        if not changed:
            return False
        con.execute(
            """INSERT INTO events(job_id,stamp,kind,provider,body)
               VALUES (?,?,?,?,?)""",
            (jid, stamp, str(kind), str(provider or ""), str(body)),
        )
    return True


def preserve_code(job_id, text, *, provider="", patch=False):
    return record_event(
        job_id, "patch" if patch else "code", text, provider=provider
    )


def park_job(job_id, summary, failure="", *, internal=False):
    """Park once; late success callbacks cannot erase a parked failure."""
    jid = _job_id(job_id)
    stamp = _now()
    short = " ".join(str(summary or "The job did not finish.").split())[:300]
    detail = str(failure or "")
    with _LOCK:
        with _db() as con:
            changed = con.execute(
                """UPDATE jobs
                   SET state='parked',updated=?,summary=?,failure=?,
                       critical=CASE WHEN target='fairybread' OR ? THEN 1 ELSE 0 END
                   WHERE id=? AND state IN ('running','verifying')""",
                (stamp, short, detail, int(bool(internal)), jid),
            ).rowcount
            if changed:
                con.execute(
                    """INSERT INTO events(job_id,stamp,kind,body)
                       VALUES (?,?,'failure',?)""",
                    (jid, stamp, detail or short),
                )
                row = con.execute(
                    "SELECT retry_of FROM jobs WHERE id=?", (jid,)
                ).fetchone()
                if row and row["retry_of"]:
                    con.execute(
                        "DELETE FROM jobs WHERE id=? AND state='parked'",
                        (row["retry_of"],),
                    )
        if changed:
            _release(jid)
    return bool(changed)


def awaiting_verification(job_id):
    """Keep staged changes until an authoritative post-reboot verdict."""
    jid = _job_id(job_id)
    stamp = _now()
    with _LOCK:
        with _db() as con:
            changed = con.execute(
                """UPDATE jobs SET state='verifying',updated=?
                   WHERE id=? AND state='running'""",
                (stamp, jid),
            ).rowcount
            if changed:
                con.execute(
                    """INSERT INTO events(job_id,stamp,kind,body)
                       VALUES (?,?,'verification',
                               'Waiting for live application verification.')""",
                    (jid, stamp),
                )
        if changed:
            _release(jid)
    return bool(changed)


def complete_job(job_id, *, verified=False):
    """Delete only after the caller establishes authoritative success."""
    if verified is not True:
        return False
    jid = _job_id(job_id)
    with _LOCK:
        with _db() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                """SELECT retry_of FROM jobs
                   WHERE id=? AND state IN ('running','verifying')""",
                (jid,),
            ).fetchone()
            if row is None:
                return False
            con.execute("DELETE FROM jobs WHERE id=?", (jid,))
            if row["retry_of"]:
                con.execute(
                    "DELETE FROM jobs WHERE id=? AND state='parked'",
                    (row["retry_of"],),
                )
        _release(jid)
    return True


def discard_in_flight(job_id):
    """Remove an active in-flight journal cleanly (e.g. turn paused for user input) without touching retry_of."""
    jid = _job_id(job_id)
    with _LOCK:
        with _db() as con:
            changed = con.execute(
                "DELETE FROM jobs WHERE id=? AND state='running'", (jid,)
            ).rowcount
        if changed:
            _release(jid)
    return bool(changed)


def recover_interrupted_jobs():
    """Park abandoned running jobs without disturbing another live process."""
    recovered = []
    with _LOCK:
        with _db() as con:
            ids = [
                row["id"] for row in con.execute(
                    "SELECT id FROM jobs WHERE state='running'"
                )
            ]
        for jid in ids:
            if jid in _LEASES:
                continue
            try:
                lease = _acquire(jid)
            except OSError:
                continue
            _LEASES[jid] = lease
            try:
                if park_job(
                    jid,
                    "Fairybread stopped before this job finished.",
                    "An interrupted in-flight journal was recovered at startup.",
                    internal=True,
                ):
                    recovered.append(jid)
            finally:
                _release(jid)
    return recovered


def pending_verification_ids():
    """Expose staged jobs for explicit reboot-success or rollback handling."""
    with _LOCK, _db() as con:
        return [
            row["id"] for row in con.execute(
                "SELECT id FROM jobs WHERE state='verifying' ORDER BY updated"
            )
        ]


def counts():
    """Count metadata only; never read prompts, logs or generated code."""
    with _LOCK, _db() as con:
        row = con.execute(
            """SELECT COUNT(*) AS total,COALESCE(SUM(critical),0) AS critical
               FROM jobs WHERE state='parked'"""
        ).fetchone()
        return int(row["total"]), int(row["critical"])


def awareness_flag():
    total, critical = counts()
    if not total:
        return ""
    return (
        f"Parked work: {total} jobs ({critical} critical). "
        "Summarise only if asked; ask before showing full details."
    )


def list_parked():
    """Return summary metadata only, never the large record contents."""
    with _LOCK, _db() as con:
        return [
            dict(row) for row in con.execute(
                """SELECT id,created,updated,target,title,summary,critical,retry_of
                   FROM jobs WHERE state='parked'
                   ORDER BY critical DESC,updated DESC"""
            )
        ]


def full_record(job_id):
    """Explicit, local-only detail retrieval for the full-record screen."""
    jid = _job_id(job_id)
    with _LOCK, _db() as con:
        con.execute("BEGIN")
        row = con.execute(
            "SELECT * FROM jobs WHERE id=? AND state='parked'", (jid,)
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["events"] = [
            dict(event) for event in con.execute(
                """SELECT stamp,kind,provider,body FROM events
                   WHERE job_id=? ORDER BY seq""",
                (jid,),
            )
        ]
        result["providers"] = list(dict.fromkeys(
            event["provider"] for event in result["events"]
            if event["provider"]
        ))
        return result


def clear_parked(job_id, *, confirmed=False):
    """Explicit deletion only; never remove an active journal."""
    if confirmed is not True:
        return False
    jid = _job_id(job_id)
    with _LOCK, _db() as con:
        return bool(con.execute(
            "DELETE FROM jobs WHERE id=? AND state='parked'", (jid,)
        ).rowcount)