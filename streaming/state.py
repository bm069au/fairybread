"""Liveness state machine for a single streaming attempt (thread-safe, monotonic clock)."""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .deadlines import DeadlinePolicy, get_deadline_policy
from .events import StreamEvent, StreamEventKind

class LivenessState(str, Enum):
    CONNECTING = "connecting"
    AWAITING_HEADERS = "awaiting_headers"
    THINKING_SILENT = "thinking_silent"
    THINKING_STREAMING = "thinking_streaming"
    OUTPUT_STREAMING = "output_streaming"
    STALLED_SUSPECT = "stalled_suspect"
    CONFIRMED_DROP = "confirmed_drop"
    AXED = "axed"
    CONTINUING = "continuing"
    VALIDATING = "validating"
    FAILED_OVER = "failed_over"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED_TERMINAL = "failed_terminal"

TERMINAL_STATES: frozenset[LivenessState] = frozenset(
    {
        LivenessState.COMPLETED,
        LivenessState.CANCELLED,
        LivenessState.FAILED_TERMINAL,
        LivenessState.FAILED_OVER,
        LivenessState.AXED,
    }
)

_PRODUCTIVE_STATES: frozenset[LivenessState] = frozenset(
    {
        LivenessState.THINKING_STREAMING,
        LivenessState.OUTPUT_STREAMING,
        LivenessState.CONTINUING,
        LivenessState.VALIDATING,
    }
)

_DROP_STATES: frozenset[LivenessState] = frozenset(
    {LivenessState.CONFIRMED_DROP, LivenessState.AXED}
)

@dataclass(frozen=True)
class LivenessSnapshot:
    """Immutable point-in-time view handed to `on_state_change` callbacks."""

    state: LivenessState
    started_at: float
    headers_at: float
    first_wire_at: float
    first_semantic_at: float
    last_wire_at: float
    last_semantic_at: float
    stalled_since: float
    extra_grace_sec: float
    previous_productive_state: LivenessState
    wire_pings_seen: int
    thinking_tokens_est: int
    output_tokens_est: int
    next_deadline_at: float
    status_code: int
    finish_reason: str
    usage: dict[str, Any]

class LivenessStateMachine:
    """Tracks monotonic timestamps and transitions for one attempt.

    Uses an `RLock` because `snapshot()` reads timestamps and then calls
    `next_deadline_at()` while still holding the lock; a plain `Lock` would
    deadlock there.
    """

    def __init__(self, policy: DeadlinePolicy | None = None) -> None:
        self.policy: DeadlinePolicy = policy or get_deadline_policy("standard_cloud")
        self._lock = threading.RLock()
        now = time.monotonic()
        self.state: LivenessState = LivenessState.CONNECTING
        self.started_at: float = now
        self.headers_at: float = 0.0
        self.first_wire_at: float = 0.0
        self.first_semantic_at: float = 0.0
        self.last_wire_at: float = now
        self.last_semantic_at: float = 0.0
        self.stalled_since: float = 0.0
        self.extra_grace_sec: float = 0.0
        self.previous_productive_state: LivenessState = LivenessState.CONNECTING
        self.wire_pings_seen: int = 0
        self.thinking_tokens_est: int = 0
        self.output_tokens_est: int = 0
        self.status_code: int = 0
        self.finish_reason: str = ""
        self.usage: dict[str, Any] = {}
        self.last_event_kind: str = ""

    # ------------------------------------------------------------------ #
    # Mutators
    # ------------------------------------------------------------------ #
    def grant_grace(self, seconds: float) -> float:
        """Add extra grace (seconds) to stall/semantic budgets. Returns new total."""
        with self._lock:
            self.extra_grace_sec += max(0.0, float(seconds))
            return self.extra_grace_sec

    def set_state(self, state: LivenessState) -> None:
        with self._lock:
            self.state = state

    def _mark_semantic(self, now: float) -> None:
        if self.first_semantic_at == 0.0:
            self.first_semantic_at = now
        self.last_semantic_at = now
        self.stalled_since = 0.0

    def on_event(self, event: StreamEvent) -> LivenessState:
        """Fold one event into the machine. Returns the new state."""
        with self._lock:
            if self.state in TERMINAL_STATES or self.state == LivenessState.CONFIRMED_DROP:
                return self.state
            now = float(event.at) if event.at else time.monotonic()
            kind = event.kind

            if kind == StreamEventKind.HEADERS_RECEIVED:
                if self.headers_at == 0.0:
                    self.headers_at = now
                self.status_code = int(event.status_code)
                if self.state in (LivenessState.CONNECTING, LivenessState.AWAITING_HEADERS):
                    self.state = LivenessState.THINKING_SILENT
                self.last_wire_at = now  # headers are wire activity too

            elif kind == StreamEventKind.WIRE_ACTIVITY:
                if self.first_wire_at == 0.0:
                    self.first_wire_at = now
                self.last_wire_at = now
                self.wire_pings_seen += 1
                self.stalled_since = 0.0
                if self.state == LivenessState.CONNECTING and self.headers_at == 0.0:
                    self.state = LivenessState.AWAITING_HEADERS
                elif self.headers_at != 0.0 and self.state in (
                    LivenessState.AWAITING_HEADERS,
                    LivenessState.THINKING_SILENT,
                    LivenessState.STALLED_SUSPECT,
                    LivenessState.CONFIRMED_DROP,
                ):
                    if self.first_semantic_at == 0.0:
                        self.state = LivenessState.THINKING_SILENT
                    else:
                        self.state = self.previous_productive_state

            elif kind == StreamEventKind.THINKING_DELTA:
                self._mark_semantic(now)
                self.thinking_tokens_est += max(1, len(event.text) // 4)
                self.previous_productive_state = LivenessState.THINKING_STREAMING
                self.state = LivenessState.THINKING_STREAMING

            elif kind == StreamEventKind.OUTPUT_DELTA:
                self._mark_semantic(now)
                self.output_tokens_est += max(1, len(event.text) // 4)
                self.previous_productive_state = LivenessState.OUTPUT_STREAMING
                self.state = LivenessState.OUTPUT_STREAMING

            elif kind == StreamEventKind.USAGE:
                self.usage.update(event.usage or {})

            elif kind == StreamEventKind.DONE:
                if event.finish_reason:
                    self.finish_reason = event.finish_reason
                if event.usage:
                    self.usage.update(event.usage)
                if self.state not in TERMINAL_STATES:
                    self.state = LivenessState.COMPLETED

            elif kind == StreamEventKind.EOF:
                # Strict EOF Rule: stream ended without a validated DONE marker -> truncated drop!
                if self.state not in TERMINAL_STATES:
                    self.state = LivenessState.CONFIRMED_DROP

            elif kind == StreamEventKind.ERROR:
                self.state = LivenessState.FAILED_TERMINAL

            self.last_event_kind = kind.value
            return self.state

    # ------------------------------------------------------------------ #
    # Timer evaluation
    # ------------------------------------------------------------------ #
    def evaluate_timers(self, now: float) -> list[str]:
        """Evaluate all deadlines at `now`; perform transitions; return fired timer names."""
        p = self.policy
        fired: list[str] = []
        with self._lock:
            if self.state in TERMINAL_STATES or self.state == LivenessState.CONFIRMED_DROP:
                return fired
            grace = self.extra_grace_sec

            # wire_silence_suspect is a non-fatal reversible UI warning ONLY; it must NEVER
            # trigger a short stall_grace kill or overwrite CONFIRMED_DROP / TERMINAL_STATES.
            if self.last_wire_at > 0.0 and now - self.last_wire_at > p.wire_silence_suspect_sec:
                if (
                    self.state not in TERMINAL_STATES
                    and self.state != LivenessState.CONFIRMED_DROP
                    and self.state != LivenessState.STALLED_SUSPECT
                ):
                    self.state = LivenessState.STALLED_SUSPECT
                    self.stalled_since = self.last_wire_at + p.wire_silence_suspect_sec
                    fired.append("wire_silence_suspect")

            # Fatal deadlines evaluated cleanly in priority order:
            if self.headers_at == 0.0 and now - self.started_at > p.header_timeout_sec:
                fired.append("header_timeout")
                self.state = LivenessState.CONFIRMED_DROP

            if self.first_semantic_at == 0.0:
                base = self.headers_at or self.started_at
                if now - base > p.first_semantic_budget_sec + grace:
                    fired.append("first_semantic_budget")
                    self.state = LivenessState.CONFIRMED_DROP
            else:
                if now - self.last_semantic_at > p.inter_semantic_budget_sec + grace:
                    fired.append("inter_semantic_budget")
                    self.state = LivenessState.CONFIRMED_DROP

            if p.hard_ceiling_sec > 0.0 and now - self.started_at > p.hard_ceiling_sec:
                fired.append("hard_ceiling")
                self.state = LivenessState.AXED

            return fired

    def next_deadline_at(self) -> float:
        """Earliest applicable monotonic deadline (`math.inf` if none / terminal).

        Safe to call from `snapshot()` because the internal lock is reentrant.
        """
        p = self.policy
        with self._lock:
            if self.state in TERMINAL_STATES or self.state == LivenessState.CONFIRMED_DROP:
                return math.inf
            grace = self.extra_grace_sec
            cands: list[float] = []
            if self.headers_at == 0.0:
                cands.append(self.started_at + p.header_timeout_sec)
            if self.last_wire_at > 0.0 and self.state != LivenessState.STALLED_SUSPECT:
                cands.append(self.last_wire_at + p.wire_silence_suspect_sec)
            if self.first_semantic_at == 0.0:
                base = self.headers_at or self.started_at
                cands.append(base + p.first_semantic_budget_sec + grace)
            else:
                cands.append(self.last_semantic_at + p.inter_semantic_budget_sec + grace)
            if p.hard_ceiling_sec > 0.0:
                cands.append(self.started_at + p.hard_ceiling_sec)
            return min(cands) if cands else math.inf

    # ------------------------------------------------------------------ #
    # Snapshot
    # ------------------------------------------------------------------ #
    def snapshot(self) -> LivenessSnapshot:
        with self._lock:
            return LivenessSnapshot(
                state=self.state,
                started_at=self.started_at,
                headers_at=self.headers_at,
                first_wire_at=self.first_wire_at,
                first_semantic_at=self.first_semantic_at,
                last_wire_at=self.last_wire_at,
                last_semantic_at=self.last_semantic_at,
                stalled_since=self.stalled_since,
                extra_grace_sec=self.extra_grace_sec,
                previous_productive_state=self.previous_productive_state,
                wire_pings_seen=self.wire_pings_seen,
                thinking_tokens_est=self.thinking_tokens_est,
                output_tokens_est=self.output_tokens_est,
                next_deadline_at=self.next_deadline_at(),
                status_code=self.status_code,
                finish_reason=self.finish_reason,
                usage=dict(self.usage),
            )
