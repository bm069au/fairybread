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
    """Resolve the journal and lease directory, allowing isolated test storage."""
    override = os.environ.get("FAIRYBREAD_PARKED_WORK_ROOT")
    if override is not None:
        if not override.strip():
            raise ValueError("FAIRYBREAD_PARKED_WORK_ROOT must not be empty")
        root = Path(override).expanduser()
        if not root.is_absolute():
            raise ValueError("FAIRYBREAD_PARKED_WORK_ROOT must be an absolute path")
    else:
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


def _store_verified_delivery(con, event, *, resolve_owned_assignment):
    """Persist a delivery using an independently authenticated owner binding.

    The trusted resolver receives the same database connection and the
    candidate ID, never the assignment ID supplied by the event. It must
    resolve the originating assignment from durable authorization state
    bound to the authenticated caller and pending invocation. It returns
    the authorized job ID or None. It must not commit or roll back.

    An explicit SQLite savepoint protects all writes, including when the
    connection uses autocommit. An existing outer transaction is preserved.

    Regression examples use an isolated, autocommitting SQLite database.

    >>> import sqlite3
    >>> from unittest.mock import patch
    >>> db = sqlite3.connect(":memory:", isolation_level=None)
    >>> _ = db.executescript('''
    ... CREATE TABLE jobs(id TEXT PRIMARY KEY, state TEXT, updated TEXT);
    ... CREATE TABLE events(job_id TEXT, stamp TEXT, kind TEXT,
    ...                     provider TEXT, body TEXT);
    ... CREATE TABLE authorized_calls(candidate TEXT PRIMARY KEY, job TEXT);
    ... INSERT INTO jobs VALUES ('job-a','running','original');
    ... INSERT INTO jobs VALUES ('job-b','running','original');
    ... INSERT INTO authorized_calls VALUES ('candidate-a','job-a');
    ... ''')
    >>> def owner(connection, candidate):
    ...     row = connection.execute(
    ...         'SELECT job FROM authorized_calls WHERE candidate=?',
    ...         (candidate,),
    ...     ).fetchone()
    ...     return row[0] if row else None
    >>> event = dict(delivery_id='a' * 64, assignment_id='job-a',
    ...              candidate_id='candidate-a', scope='test', result=42)
    >>> def deliver(payload):
    ...     return _store_verified_delivery(
    ...         db, payload, resolve_owned_assignment=owner)
    >>> deliver(dict(event, assignment_id='job-b'))
    False
    >>> deliver(dict(event, candidate_id='unknown'))
    False
    >>> db.execute('SELECT count(*) FROM events').fetchone()[0]
    0
    >>> _ = db.executescript('''
    ... CREATE TRIGGER reject_update BEFORE UPDATE ON jobs
    ... BEGIN SELECT RAISE(ABORT, 'forced update failure'); END;
    ... ''')
    >>> try:
    ...     deliver(event)
    ... except sqlite3.IntegrityError:
    ...     print('rolled back')
    rolled back
    >>> db.execute('SELECT count(*) FROM events').fetchone()[0]
    0
    >>> db.execute("SELECT updated FROM jobs WHERE id='job-a'").fetchone()[0]
    'original'
    >>> _ = db.execute('DROP TRIGGER reject_update')
    >>> deliver(event)
    True
    >>> db.execute('SELECT count(*) FROM tool_deliveries').fetchone()[0]
    1
    >>> db.execute('SELECT count(*) FROM events').fetchone()[0]
    1
    >>> _ = db.execute("UPDATE jobs SET state='finished', updated='done'")
    >>> deliver(event)
    True
    >>> db.execute('SELECT count(*) FROM events').fetchone()[0]
    1
    >>> db.execute("SELECT updated FROM jobs WHERE id='job-a'").fetchone()[0]
    'done'
    >>> deliver(dict(event, delivery_id='b' * 64))
    False
    >>> try:
    ...     deliver(dict(event, result=43))
    ... except ValueError:
    ...     print('conflict rejected')
    conflict rejected
    >>> _ = db.execute('DELETE FROM authorized_calls')
    >>> deliver(event)
    False
    >>> db.close()
    """
    import json

    if not callable(resolve_owned_assignment):
        raise ValueError("Trusted assignment ownership resolver required")
    if type(event) is not dict:
        raise ValueError("Expected a verified tool result event")
    event = dict(event)
    if set(event) != {
        "delivery_id", "assignment_id", "candidate_id", "scope", "result"
    }:
        raise ValueError("Invalid verified tool result fields")

    delivery_id = event["delivery_id"]
    if (
        type(delivery_id) is not str
        or len(delivery_id) != 64
        or any(char not in "0123456789abcdef" for char in delivery_id)
    ):
        raise ValueError("Invalid delivery identity")

    for field in ("assignment_id", "candidate_id", "scope"):
        value = event[field]
        if type(value) is not str or not value.strip() or value != value.strip():
            raise ValueError("Invalid verified tool result identity")

    jid = event["assignment_id"]
    candidate_id = event["candidate_id"]
    body = json.dumps(event, sort_keys=True, allow_nan=False)
    con.execute("SAVEPOINT verified_tool_delivery")
    try:
        owned_jid = resolve_owned_assignment(con, candidate_id)
        if type(owned_jid) is not str or owned_jid != jid:
            accepted = False
        else:
            con.execute(
                """CREATE TABLE IF NOT EXISTS tool_deliveries (
                       delivery_id TEXT PRIMARY KEY,
                       job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                       stamp TEXT NOT NULL,
                       body TEXT NOT NULL
                   )"""
            )
            stamp = _now()
            inserted = con.execute(
                """INSERT INTO tool_deliveries
                       (delivery_id, job_id, stamp, body)
                   SELECT ?, id, ?, ? FROM jobs
                   WHERE id=? AND state IN ('running','verifying','parked')
                   ON CONFLICT(delivery_id) DO NOTHING""",
                (delivery_id, stamp, body, jid),
            ).rowcount
            if inserted == 1:
                recorded = con.execute(
                    """INSERT INTO events(job_id,stamp,kind,provider,body)
                       VALUES (?,?,?,?,?)""",
                    (jid, stamp, "verified_tool_result", "", body),
                ).rowcount
                if recorded != 1:
                    raise RuntimeError("Verified result event was not stored")
                changed = con.execute(
                    """UPDATE jobs SET updated=?
                       WHERE id=? AND state IN ('running','verifying','parked')""",
                    (stamp, jid),
                ).rowcount
                if changed != 1:
                    raise RuntimeError("Verified result job update failed")
                accepted = True
            else:
                existing = con.execute(
                    """SELECT d.job_id, d.body
                       FROM tool_deliveries AS d
                       JOIN jobs AS j ON j.id=d.job_id
                       WHERE d.delivery_id=?""",
                    (delivery_id,),
                ).fetchone()
                if existing is None:
                    accepted = False
                elif existing[0] != jid or existing[1] != body:
                    raise ValueError("Conflicting tool result delivery")
                else:
                    accepted = True

        if not accepted:
            con.execute("ROLLBACK TO SAVEPOINT verified_tool_delivery")
        con.execute("RELEASE SAVEPOINT verified_tool_delivery")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK TO SAVEPOINT verified_tool_delivery")
            con.execute("RELEASE SAVEPOINT verified_tool_delivery")
        raise
    return accepted


def deliver_tool_result(event, *, resolve_owned_assignment):
    """Acknowledge a verified service delivery only for its trusted owner.

    The orchestrator must supply a trusted resolver bound independently
    to the authenticated originating invocation. Never derive that binding
    from the event, model output, or tool arguments. Authorization is
    checked again on identical retries, including after job completion.

    Bind the resolver when constructing the verified service's resume
    callback. A parked job may receive a result without changing its state.
    Only return acknowledgement after the database context exits.
    """
    if not callable(resolve_owned_assignment):
        raise ValueError("Trusted assignment ownership resolver required")
    if type(event) is not dict:
        raise ValueError("Expected a verified tool result event")
    event = dict(event)
    assignment_id = event.get("assignment_id")
    if type(assignment_id) is not str or _job_id(assignment_id) != assignment_id:
        raise ValueError("Invalid assignment identity")

    with _LOCK, _db() as con:
        accepted = _store_verified_delivery(
            con,
            event,
            resolve_owned_assignment=resolve_owned_assignment,
        )
    return accepted


def preserve_code(job_id, text, *, provider="", patch=False):
    return record_event(
        job_id, "patch" if patch else "code", text, provider=provider
    )


def park_job(job_id, summary, failure="", *, internal=False,
             _running_only=False):
    """Park once; late success callbacks cannot erase a parked failure.

    Startup recovery must only park running jobs. Explicit failure
    callbacks may also park jobs awaiting verification.
    """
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
                   WHERE id=? AND (
                       state='running' OR
                       (state='verifying' AND ?=0)
                   )""",
                (stamp, short, detail, int(bool(internal)), jid,
                 int(bool(_running_only))),
            ).rowcount
            if changed:
                con.execute(
                    """INSERT INTO events(job_id,stamp,kind,body)
                       VALUES (?,?,'failure',?)""",
                    (jid, stamp, detail or short),
                )
                # Preserve the original parked job and its artifacts.
                # Failed or interrupted retries are independent records.
                # Only verified completion or explicitly confirmed deletion
                # may remove the original parked job.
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
            parent_id = row["retry_of"]
            visited = {jid}
            while parent_id and parent_id not in visited:
                visited.add(parent_id)
                prow = con.execute(
                    "SELECT retry_of FROM jobs WHERE id=? AND state='parked'",
                    (parent_id,),
                ).fetchone()
                if prow is None:
                    break
                con.execute(
                    "DELETE FROM jobs WHERE id=? AND state='parked'",
                    (parent_id,),
                )
                parent_id = prow["retry_of"]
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
                    _running_only=True,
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
    """Retrieve a parked record by full UUID or unique short hexadecimal ID.

    Abbreviated identifiers are accepted only for read-only inspection.
    All mutation operations continue to require a complete UUID.
    """
    supplied = str(job_id).strip()
    prefix = supplied.lower()
    abbreviated = (
        8 <= len(prefix) < 32
        and all(char in "0123456789abcdef" for char in prefix)
    )
    jid = None if abbreviated else _job_id(supplied)
    with _LOCK, _db() as con:
        con.execute("BEGIN")
        if abbreviated:
            matches = con.execute(
                """SELECT id FROM jobs
                   WHERE state='parked' AND id GLOB ?
                   ORDER BY id LIMIT 2""",
                (prefix + "*",),
            ).fetchall()
            if not matches:
                return None
            if len(matches) != 1:
                raise ValueError(
                    "Ambiguous parked job ID; provide a longer identifier."
                )
            jid = matches[0]["id"]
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