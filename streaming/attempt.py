"""Per-attempt abort fencing, three-tier buffer, and error primitives."""
from __future__ import annotations

import hashlib
import threading
from typing import Any

class StreamAbortedError(BaseException):
    """Attempt / socket abort signal.

    Deliberately inherits `BaseException` (not `Exception`) so legacy
    `except Exception:` handlers cannot swallow a real socket abort and leave
    a zombie stream running in the background.
    """

    def __init__(self, message: str = "stream aborted", *, attempt_id: str = "") -> None:
        super().__init__(message)
        self.attempt_id: str = attempt_id

class TruncatedStreamError(RuntimeError):
    """Raised (strict mode) when a stream ends without a `DONE` event."""

class AttemptAbortHandle:
    """Owns one attempt's lifecycle: fencing, cancellation and teardown.

    Thread-safe. `abort()` is idempotent: the FIRST caller fences atomically,
    sets `cancel_event`, then closes every registered stream / client / extra
    closable while swallowing close exceptions.
    """

    __slots__ = (
        "attempt_id", "seat_id", "attempt_epoch",
        "cancel_event", "fenced", "abort_reason",
        "_lock", "_clients", "_streams", "_extra_closables",
    )

    def __init__(
        self,
        attempt_id: str,
        seat_id: str = "",
        attempt_epoch: int = 0,
    ) -> None:
        self.attempt_id: str = attempt_id
        self.seat_id: str = seat_id
        self.attempt_epoch: int = attempt_epoch
        self.cancel_event: threading.Event = threading.Event()
        self.fenced: bool = False
        self.abort_reason: str = ""
        self._lock: threading.Lock = threading.Lock()
        self._clients: list[Any] = []
        self._streams: list[Any] = []
        self._extra_closables: list[Any] = []

    # ------------------------------------------------------------------ #
    def fence(self) -> bool:
        """Atomically mark this attempt as retired. Returns True on first fence."""
        with self._lock:
            if self.fenced:
                return False
            self.fenced = True
            return True

    def is_fenced(self) -> bool:
        # Plain bool read is atomic under CPython; kept lock-free for hot paths.
        return self.fenced

    # ------------------------------------------------------------------ #
    def _drain(self) -> tuple[list[Any], list[Any], list[Any]]:
        with self._lock:
            streams = self._streams
            clients = self._clients
            extras = self._extra_closables
            self._streams = []
            self._clients = []
            self._extra_closables = []
        return streams, clients, extras

    @staticmethod
    def _safe_close(obj: Any) -> None:
        try:
            obj.close()
        except BaseException:
            pass

    def abort(self, reason: str = "") -> None:
        """Fence first (so late attachers see the fence), then close everything."""
        with self._lock:
            first_abort = not self.fenced
            if not self.fenced:
                self.fenced = True
            if reason and (first_abort or not self.abort_reason):
                self.abort_reason = reason
        self.cancel_event.set()
        streams, clients, extras = self._drain()
        # Close streams first so downstream parsers stop touching sockets.
        for resource in streams:
            self._safe_close(resource)
        for resource in clients:
            self._safe_close(resource)
        for resource in extras:
            self._safe_close(resource)

    # ------------------------------------------------------------------ #
    def attach_client(self, c: Any) -> None:
        """Register an httpx.Client. If the handle is already fenced, close it now."""
        with self._lock:
            if self.fenced:
                already_fenced = True
            else:
                self._clients.append(c)
                already_fenced = False
        if already_fenced:
            self._safe_close(c)

    def attach_stream(self, s: Any) -> None:
        """Register a stream. If the handle is already fenced, close it now."""
        with self._lock:
            if self.fenced:
                already_fenced = True
            else:
                self._streams.append(s)
                already_fenced = False
        if already_fenced:
            self._safe_close(s)

    def detach_stream(self, s: Any) -> None:
        """Best-effort removal on normal (non-aborted) close. No-op if fenced."""
        with self._lock:
            if self.fenced:
                return
            try:
                self._streams.remove(s)
            except ValueError:
                pass

    def attach_closable(self, obj: Any) -> None:
        """Register any extra closable resource. Closed on abort."""
        with self._lock:
            if self.fenced:
                already_fenced = True
            else:
                self._extra_closables.append(obj)
                already_fenced = False
        if already_fenced:
            self._safe_close(obj)

class ThreeTierBuffer:
    """Raw wire stream + tentative preview + committed checkpoint.

    Thread-safe. `raw_attempt` accumulates every token as received;
    `tentative_preview` is the current un-committed rendering surface; and
    `committed_checkpoint`/`committed_hash` is what the caller has marked safe.
    """

    __slots__ = (
        "raw_attempt", "tentative_preview",
        "committed_checkpoint", "committed_hash", "_lock",
    )

    def __init__(self) -> None:
        self.raw_attempt: list[str] = []
        self.tentative_preview: str = ""
        self.committed_checkpoint: str = ""
        self.committed_hash: str = ""
        self._lock: threading.Lock = threading.Lock()

    # ------------------------------------------------------------------ #
    def append_raw(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self.raw_attempt.append(text)

    def update_tentative(self, text: str) -> None:
        with self._lock:
            self.tentative_preview = text

    def commit_checkpoint(self, text: str) -> str:
        digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
        with self._lock:
            self.committed_checkpoint = text
            self.committed_hash = digest
            # A committed checkpoint supersedes the preview.
            self.tentative_preview = text
        return text

    # ------------------------------------------------------------------ #
    def raw_text(self) -> str:
        with self._lock:
            return "".join(self.raw_attempt)

    def snapshot(self) -> tuple[str, str, str, str]:
        """Return `(raw_text, tentative_preview, committed_checkpoint, committed_hash)`."""
        with self._lock:
            return (
                "".join(self.raw_attempt),
                self.tentative_preview,
                self.committed_checkpoint,
                self.committed_hash,
            )
