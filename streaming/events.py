"""Wire-level stream events shared by transport, state machine, and runner."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

class StreamEventKind(str, Enum):
    """Canonical kinds of events emitted while a single attempt streams."""

    HEADERS_RECEIVED = "headers_received"
    WIRE_ACTIVITY = "wire_activity"
    THINKING_DELTA = "thinking_delta"
    OUTPUT_DELTA = "output_delta"
    USAGE = "usage"
    DONE = "done"
    EOF = "eof"
    ERROR = "error"

@dataclass
class StreamEvent:
    """One atomic observation about an in-flight streaming attempt.

    `at` defaults to `time.monotonic()` so every event is anchored on the same
    monotonic clock used by the deadline state machine.
    """

    kind: StreamEventKind
    at: float = field(default_factory=time.monotonic)
    text: str = ""
    byte_count: int = 0
    status_code: int = 0
    retry_after_sec: float | None = None
    headers: dict[str, str] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    finish_reason: str = ""
    error: str = ""
    error_code: str = ""
    attempt_id: str = ""
    raw_kind: str = ""
