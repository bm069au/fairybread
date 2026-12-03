"""StreamRunner: worker thread + supervisor loop over a queue.Queue.

The worker pushes `StreamEvent`s; the supervisor polls with a timeout anchor
derived from `LivenessStateMachine.next_deadline_at()`, folds events into the
state machine, and produces an `AttemptOutcome`. Aborts are fenced so the
worker thread terminates promptly and never gets left as a zombie.
"""
from __future__ import annotations

import math
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from .attempt import AttemptAbortHandle, StreamAbortedError, ThreeTierBuffer
from .deadlines import DeadlinePolicy, get_deadline_policy
from .events import StreamEvent, StreamEventKind
from .state import (
    LivenessSnapshot,
    LivenessState,
    LivenessStateMachine,
    TERMINAL_STATES,
)

_WORKER_SENTINEL: object = object()

_DROP_STATES: frozenset[LivenessState] = frozenset(
    {LivenessState.CONFIRMED_DROP, LivenessState.AXED}
)

StreamFactory = Callable[[AttemptAbortHandle], Iterator[StreamEvent]]

@dataclass
class AttemptOutcome:
    attempt_id: str
    attempt_epoch: int
    seat_id: str
    provider: str
    model: str
    state: LivenessState
    text: str = ""
    thinking_text: str = ""
    raw_text: str = ""
    committed_text: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    finish_reason: str = ""
    error: str = ""
    error_code: str = ""
    cost_unknown: bool = False
    elapsed_sec: float = 0.0
    events_seen: int = 0
    response_headers: dict[str, str] = field(default_factory=dict)

class StreamRunner:
    """Executes one streaming attempt in a daemon thread and supervises it."""

    def __init__(
        self,
        attempt_id: str,
        *,
        seat_id: str = "",
        attempt_epoch: int = 0,
        provider: str = "",
        model: str = "",
        policy: DeadlinePolicy | None = None,
        abort_handle: AttemptAbortHandle | None = None,
        on_state_change: Callable[[LivenessSnapshot], None] | None = None,
    ) -> None:
        self.attempt_id = attempt_id
        self.seat_id = seat_id
        self.attempt_epoch = attempt_epoch
        self.provider = provider
        self.model = model
        self.policy = policy or get_deadline_policy("standard_cloud")
        self.state_machine = LivenessStateMachine(self.policy)
        self.abort_handle = abort_handle or AttemptAbortHandle(
            attempt_id=attempt_id,
            seat_id=seat_id,
            attempt_epoch=attempt_epoch,
        )
        self._on_state_change = on_state_change
        self._last_snapshot: LivenessSnapshot | None = None
        self._worker_thread: threading.Thread | None = None

    # ------------------------------------------------------------------ #
    # External controls
    # ------------------------------------------------------------------ #
    def grant_grace(self, seconds: float) -> None:
        self.state_machine.grant_grace(seconds)

    def abort(self, reason: str = "external") -> None:
        self.abort_handle.abort(reason=reason)

    # ------------------------------------------------------------------ #
    def _fire_state_change(self, *, force: bool = False) -> None:
        cb = self._on_state_change
        if cb is None:
            return
        try:
            snap = self.state_machine.snapshot()
        except BaseException:
            return
        if not force and self._last_snapshot is not None and self._last_snapshot.state == snap.state:
            return
        self._last_snapshot = snap
        try:
            cb(snap)
        except BaseException:
            pass

    # ------------------------------------------------------------------ #
    def _worker(
        self,
        stream_factory: StreamFactory,
        q: "queue.Queue[Any]",
        sb: ThreeTierBuffer,
    ) -> None:
        events: Iterator[StreamEvent] | None = None
        try:
            events = stream_factory(self.abort_handle)
            for event in events:
                if self.abort_handle.is_fenced():
                    raise StreamAbortedError(
                        "worker observed fence",
                        attempt_id=self.attempt_id,
                    )
                if not isinstance(event, StreamEvent):
                    continue
                if not event.attempt_id:
                    event.attempt_id = self.attempt_id
                q.put(event)
        except StreamAbortedError as exc:
            q.put(
                StreamEvent(
                    kind=StreamEventKind.ERROR,
                    error=str(exc) or "aborted",
                    error_code="aborted",
                    attempt_id=self.attempt_id,
                )
            )
        except BaseException as exc:  # noqa: BLE001 — deliberate: never leak worker
            exc_name = type(exc).__name__
            if self.abort_handle.is_fenced():
                q.put(
                    StreamEvent(
                        kind=StreamEventKind.ERROR,
                        error=self.abort_handle.abort_reason or "aborted",
                        error_code="aborted",
                        attempt_id=self.attempt_id,
                    )
                )
            else:
                q.put(
                    StreamEvent(
                        kind=StreamEventKind.ERROR,
                        error=str(exc) or exc_name,
                        error_code=exc_name,
                        attempt_id=self.attempt_id,
                    )
                )
        finally:
            closer = getattr(events, "close", None) if events is not None else None
            if callable(closer):
                try:
                    closer()
                except BaseException:
                    pass
            q.put(_WORKER_SENTINEL)

    # ------------------------------------------------------------------ #
    def execute(
        self,
        stream_factory: StreamFactory,
        *,
        poll_interval: float = 0.5,
        cost_unknown: bool = True,
        join_on_abort_sec: float = 0.5,
        join_on_success_sec: float = 1.0,
    ) -> AttemptOutcome:
        started = time.monotonic()
        q: "queue.Queue[Any]" = queue.Queue()
        sb = ThreeTierBuffer()
        sm = self.state_machine
        abort = self.abort_handle

        thread = threading.Thread(
            target=self._worker,
            args=(stream_factory, q, sb),
            daemon=True,
            name=f"stream-runner-{self.attempt_id}",
        )
        self._worker_thread = thread
        self._fire_state_change(force=True)
        thread.start()

        text_parts: list[str] = []
        thinking_parts: list[str] = []
        usage: dict[str, Any] = {}
        finish_reason = ""
        error = ""
        error_code = ""
        events_seen = 0
        terminal = False
        worker_done = False
        response_headers: dict[str, str] = {}

        def _process_item(item: Any) -> None:
            nonlocal worker_done, events_seen, finish_reason, error, error_code, terminal
            if item is _WORKER_SENTINEL:
                worker_done = True
                return
            if not isinstance(item, StreamEvent):
                return
            events_seen += 1
            if not item.attempt_id:
                item.attempt_id = self.attempt_id
            sm.on_event(item)
            kind = item.kind
            if kind == StreamEventKind.HEADERS_RECEIVED:
                if item.headers:
                    response_headers.update({str(k).lower(): str(v) for k, v in item.headers.items()})
            elif kind == StreamEventKind.THINKING_DELTA:
                if item.text:
                    thinking_parts.append(item.text)
            elif kind == StreamEventKind.OUTPUT_DELTA:
                if item.text:
                    text_parts.append(item.text)
                    sb.append_raw(item.text)
                    sb.update_tentative(sb.raw_text())
            elif kind == StreamEventKind.USAGE:
                if item.usage:
                    usage.update(item.usage)
            elif kind == StreamEventKind.DONE:
                if item.finish_reason:
                    finish_reason = item.finish_reason
                if item.usage:
                    usage.update(item.usage)
                terminal = True
            elif kind == StreamEventKind.EOF:
                if not error:
                    error = "truncated stream (EOF without terminal marker)"
                    error_code = error_code or "eof_truncated"
                terminal = True
            elif kind == StreamEventKind.ERROR:
                error = item.error or "stream error"
                error_code = item.error_code or "error"
                terminal = True
            self._fire_state_change()

        while True:
            # 1. Drain any already-queued events first in exact FIFO order.
            while not terminal:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                _process_item(item)

            if terminal or (worker_done and q.empty()):
                break

            # 2. Check external cancellation / fence before waiting.
            if abort.cancel_event.is_set() or abort.is_fenced():
                abort.abort(reason=abort.abort_reason or "cancelled")
                break

            # 3. Evaluate monotonic deadlines only after queue is drained.
            now = time.monotonic()
            fired = sm.evaluate_timers(now)
            if fired:
                self._fire_state_change()
                if sm.state in _DROP_STATES:
                    error = "deadline:" + "|".join(fired)
                    error_code = fired[0] if fired else "deadline"
                    abort.abort(reason=error)
                    break

            deadline = sm.next_deadline_at()
            timeout = min(poll_interval, 0.2) if math.isinf(deadline) else max(
                0.01, min(poll_interval, 0.2, deadline - now)
            )
            try:
                item = q.get(timeout=timeout)
            except queue.Empty:
                continue
            _process_item(item)
            if terminal:
                break

        # Close/release any remaining registered streams & clients cleanly after attempt ends.
        streams, clients, extras = abort._drain()
        for res in streams:
            abort._safe_close(res)
        for res in clients:
            abort._safe_close(res)
        for res in extras:
            abort._safe_close(res)

        # Ensure the worker thread terminates promptly on abort.
        if abort.is_fenced():
            thread.join(timeout=join_on_abort_sec)
        else:
            thread.join(timeout=join_on_success_sec)

        elapsed = time.monotonic() - started
        raw_text = sb.raw_text()

        # --- Resolve final state (synchronize sm before firing final snapshot) --- #
        final_state = sm.state
        if abort.is_fenced():
            if error.startswith("deadline:") or final_state == LivenessState.AXED:
                final_state = LivenessState.AXED
            else:
                final_state = LivenessState.CANCELLED
        elif not error and not terminal and worker_done and final_state not in TERMINAL_STATES:
            # Strict EOF Rule: bare iterator exhaustion without DONE is a drop, NEVER COMPLETED.
            final_state = LivenessState.CONFIRMED_DROP
            error = "truncated stream (bare EOF without DONE)"
            error_code = error_code or "eof_truncated"
        elif error and final_state == LivenessState.COMPLETED:
            final_state = LivenessState.CONFIRMED_DROP

        sm.set_state(final_state)
        committed = sb.committed_checkpoint
        if not committed and final_state == LivenessState.COMPLETED:
            committed = sb.commit_checkpoint(raw_text) or raw_text

        resolved_cost_unknown = False if usage else bool(cost_unknown)

        self._fire_state_change(force=True)

        return AttemptOutcome(
            attempt_id=self.attempt_id,
            attempt_epoch=self.attempt_epoch,
            seat_id=self.seat_id,
            provider=self.provider,
            model=self.model,
            state=final_state,
            text="".join(text_parts),
            thinking_text="".join(thinking_parts),
            raw_text=raw_text,
            committed_text=committed,
            usage=usage,
            finish_reason=finish_reason,
            error=error,
            error_code=error_code,
            cost_unknown=resolved_cost_unknown,
            elapsed_sec=elapsed,
            events_seen=events_seen,
            response_headers=response_headers,
        )

    run = execute
