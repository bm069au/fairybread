"""Live streaming telemetry, route health rows, and operator controls.

Only event ingestion needs to run on worker threads. With Qt active, create
and start the bridge on the GUI thread. Without Qt or an application instance,
use push_event() and flush_now() to drive it manually.
"""

from __future__ import annotations

import math
import threading
import time
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from importlib import import_module
from inspect import signature
from typing import Any

try:
    from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot
except (ImportError, OSError):
    QCoreApplication = QThread = QTimer = Signal = None
    QObject = object

    def Slot(*_types: Any) -> Callable:
        return lambda method: method

__all__ = [
    "SeatTelemetryView",
    "format_seat_telemetry",
    "TelemetryUIBridge",
    "format_route_health_rows",
    "DispatchControlCoordinator",
]

@dataclass(slots=True)
class SeatTelemetryView:
    seat_id: str
    provider: str
    model: str
    state: str
    glyph: str
    badge_text: str
    color_hex: str
    tooltip: str
    elapsed_sec: float
    thinking_tokens: int
    output_tokens: int
    wire_pings_seen: int
    tok_per_sec: float
    countdown_text: str
    watcher_note: str
    attempt_epoch: int
    updated_at: float

def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()

def _state_name(value: Any) -> str:
    return _text(value.name if isinstance(value, Enum) else value).upper()

def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return result if math.isfinite(result) else default

def _count(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0

_SEAT_STYLES = {
    "OUTPUT_STREAMING": ("●", "Streaming", "#22c55e"),
    "THINKING_STREAMING": ("◐", "Reasoning", "#38bdf8"),
    "THINKING_SILENT": ("◐", "Waiting", "#95b9ff"),
    "AWAITING_HEADERS": ("◐", "Waiting", "#95b9ff"),
    "CONNECTING": ("↻", "Connecting", "#94a3b8"),
    "STALLED_SUSPECT": ("⚠", "Silent", "#eab308"),
    "FAILED_OVER": ("⇄", "Recovering", "#06b6d4"),
    "CONTINUING": ("⇄", "Recovering", "#06b6d4"),
    "VALIDATING": ("⇄", "Recovering", "#06b6d4"),
    "COMPLETED": ("✓", "Done", "#22c55e"),
    "CANCELLED": ("⏹", "Stopped", "#94a3b8"),
    "AXED": ("✕", "Unavailable", "#ef4444"),
    "CONFIRMED_DROP": ("✕", "Unavailable", "#ef4444"),
    "FAILED_TERMINAL": ("✕", "Unavailable", "#ef4444"),
}
_WAITING_STATES = {"THINKING_SILENT", "AWAITING_HEADERS"}
_RECOVERY_STATES = {"FAILED_OVER", "CONTINUING", "VALIDATING"}

def format_seat_telemetry(
    ev: dict[str, Any], *, now_monotonic: float | None = None
) -> SeatTelemetryView:
    """Render the reported state without inferring model activity from keepalives."""
    now = time.monotonic() if now_monotonic is None else now_monotonic
    state = _state_name(ev.get("state"))
    provider = _text(ev.get("provider"))
    model = _text(ev.get("model"))
    elapsed = max(0.0, _number(ev.get("elapsed_sec")))
    thinking = _count(ev.get("thinking_tokens"))
    output = _count(ev.get("output_tokens"))
    pings = _count(ev.get("wire_pings_seen"))
    reason = _text(ev.get("reason"))
    note = _text(ev.get("watcher_note")) or reason
    countdown = ""
    elapsed_text = f"{elapsed:.1f}s elapsed"

    # This is average output throughput over the reported elapsed time, not
    # an instantaneous generation rate. Reasoning tokens aren't output tokens.
    try:
        rate = _number(output / elapsed) if elapsed > 0 else 0.0
    except OverflowError:
        rate = 0.0

    glyph, label, color = _SEAT_STYLES.get(state, ("○", "Unknown", "#94a3b8"))
    details: list[str] = []
    tooltip_notes: list[str] = []

    match state:
        case "OUTPUT_STREAMING":
            if elapsed > 0:
                rate_text = f"{rate:.1f}".removesuffix(".0") if rate < 10 else f"{rate:.0f}"
                details.append(f"~{rate_text} tok/s · {output} tok")
                tooltip_notes.append("Average output rate over the reported elapsed time.")
            else:
                details.append(f"{output} tok")
                tooltip_notes.append("Not enough timing data to estimate output rate.")
        case "THINKING_STREAMING":
            details.extend((f"{thinking} thought tok", elapsed_text))
        case waiting if waiting in _WAITING_STATES:
            details.append(elapsed_text)
            if pings:
                details.append("network path active")
                tooltip_notes.append(
                    f"Wire pings seen: {pings}. They show network activity, not model progress."
                )
        case "STALLED_SUSPECT":
            note = "may still be thinking"
            details.append(note)
            deadline = _number(ev.get("next_deadline_at"), math.nan)
            if math.isfinite(deadline) and math.isfinite(now):
                remaining = _number(deadline - now, math.nan)
                if math.isfinite(remaining):
                    minutes, seconds = divmod(math.ceil(max(0.0, remaining)), 60)
                    countdown = f"auto-switch in {minutes}m {seconds}s"
                    details.append(countdown)
        case recovering if recovering in _RECOVERY_STATES:
            note = reason or note or ("continuation" if state == "CONTINUING" else "")
            if note:
                details.append(note)
        case _:
            if state not in _SEAT_STYLES:
                tooltip_notes.append(f"Reported state: {state}" if state else "No state reported.")

    if reason and reason not in details:
        tooltip_notes.append(f"Reason: {reason}")
    if note and note != reason and note not in details:
        tooltip_notes.append(note)

    badge = " · ".join((f"{glyph} {label}", *details))
    identity = " · ".join(part for part in (provider, model) if part)
    tooltip = "\n".join(part for part in (identity, badge, *tooltip_notes) if part)

    return SeatTelemetryView(
        seat_id=_text(ev.get("seat_id")),
        provider=provider,
        model=model,
        state=state,
        glyph=glyph,
        badge_text=badge,
        color_hex=color,
        tooltip=tooltip,
        elapsed_sec=elapsed,
        thinking_tokens=thinking,
        output_tokens=output,
        wire_pings_seen=pings,
        tok_per_sec=rate,
        countdown_text=countdown,
        watcher_note=note,
        attempt_epoch=_count(ev.get("attempt_epoch")),
        updated_at=now,
    )

_BatchCallback = Callable[[dict[str, SeatTelemetryView]], None]

class TelemetryUIBridge(QObject):
    """Coalesce events by seat and publish only changed views, normally at 10 Hz.

    A stalled seat's countdown is refreshed when its displayed second changes,
    even if the worker sends no new events. reset() clears the current run
    without stopping the timer. stop() discards pending updates and pauses
    ingestion until start() is called again.
    """

    if Signal is not None:
        _stop_requested = Signal()

    def __init__(
        self,
        parent: Any = None,
        *,
        on_batch: _BatchCallback | None = None,
        interval_ms: int = 100,
    ) -> None:
        if QTimer is None:
            super().__init__()
        else:
            super().__init__(parent)

        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._epochs: dict[str, int] = {}
        self._countdowns: dict[str, tuple[dict[str, Any], str]] = {}
        self._primary_gen: int = 0
        self._on_batch = on_batch
        self._stopped = False
        self._timer: Any = None

        if Signal is not None:
            self._stop_requested.connect(self._stop_timer_if_paused)
        if parent is not None:
            self.start(interval_ms)

    def set_on_batch(self, callback: _BatchCallback | None) -> None:
        """Replace the callback, or pass None to disconnect it."""
        with self._lock:
            self._on_batch = callback

    @staticmethod
    def _is_parallel_job_seat(seat_id: str) -> bool:
        return seat_id.startswith("job") and "::" in seat_id

    def clear_primary(self, *, bump_epoch: bool = True) -> int:
        """Clear pending/countdown telemetry for primary seats while keeping parallel jobs intact."""
        with self._lock:
            if bump_epoch:
                self._primary_gen += 1
            for store in (self._pending, self._epochs, self._countdowns):
                for key in [k for k in store if not self._is_parallel_job_seat(k)]:
                    del store[key]
            return self._primary_gen

    def push_event(self, ev: dict[str, Any]) -> None:
        """Copy and queue one event. This method never calls Qt."""
        event = dict(ev)
        seat_id = _text(event.get("seat_id"))
        if not seat_id:
            return
        event["seat_id"] = seat_id
        epoch = _count(event.get("attempt_epoch"))
        turn_gen_raw = event.get("turn_gen")
        with self._lock:
            if self._stopped or epoch < self._epochs.get(seat_id, 0):
                return
            if not self._is_parallel_job_seat(seat_id) and turn_gen_raw is not None:
                try:
                    if int(turn_gen_raw) < self._primary_gen:
                        return
                except (TypeError, ValueError):
                    pass
            self._epochs[seat_id] = epoch
            self._pending[seat_id] = event

    def start(self, interval_ms: int = 100) -> bool:
        """Resume ingestion and start the Qt timer if an application is active.

        Returns False in headless mode, where flushing is still manual.
        With an application present, call this from the bridge's GUI thread.
        """
        interval = int(interval_ms)
        if not 1 <= interval <= 2_147_483_647:
            raise ValueError("interval_ms must be a positive Qt timer interval")

        app = QCoreApplication.instance() if QCoreApplication is not None else None
        if app is not None:
            current = QThread.currentThread()
            if current != app.thread() or current != self.thread():
                raise RuntimeError("Start the telemetry bridge on its GUI thread.")

        with self._lock:
            self._stopped = False

        if app is None:
            return False
        if self._timer is None:
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._on_timeout)
        self._timer.start(interval)
        return True

    def flush_now(self) -> dict[str, SeatTelemetryView]:
        """Drain a batch and deliver it if nonempty; return only changed seats.

        In a Qt application this must run on the GUI thread. In headless mode
        the callback, if set, runs synchronously on the calling thread.
        """
        app = QCoreApplication.instance() if QCoreApplication is not None else None
        if app is not None and QThread.currentThread() != app.thread():
            raise RuntimeError("Flush telemetry on the GUI thread.")

        batch: dict[str, SeatTelemetryView] = {}
        with self._lock:
            if self._stopped:
                return batch
            now = time.monotonic()

            # A new wire state always replaces a local countdown tick.
            for seat_id, event in self._pending.items():
                view = format_seat_telemetry(event, now_monotonic=now)
                batch[seat_id] = view
                deadline = _number(event.get("next_deadline_at"), math.nan)
                if view.countdown_text and deadline > now:
                    self._countdowns[seat_id] = (event, view.countdown_text)
                else:
                    self._countdowns.pop(seat_id, None)

            for seat_id, (event, previous) in list(self._countdowns.items()):
                if seat_id in batch:
                    continue
                view = format_seat_telemetry(event, now_monotonic=now)
                if view.countdown_text != previous:
                    batch[seat_id] = view
                if _number(event.get("next_deadline_at")) <= now:
                    del self._countdowns[seat_id]
                else:
                    self._countdowns[seat_id] = (event, view.countdown_text)

            self._pending.clear()
            callback = self._on_batch

        if batch and callback is not None:
            callback(dict(batch))
        return batch

    @Slot()
    def _on_timeout(self) -> None:
        self.flush_now()

    def _clear_locked(self) -> None:
        self._pending.clear()
        self._epochs.clear()
        self._countdowns.clear()

    def reset(self) -> None:
        with self._lock:
            self._clear_locked()

    def stop(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._clear_locked()

        if QThread is None:
            return
        if QThread.currentThread() == self.thread():
            self._stop_timer_if_paused()
        elif QCoreApplication.instance() is not None:
            self._stop_requested.emit()

    @Slot()
    def _stop_timer_if_paused(self) -> None:
        with self._lock:
            # A queued stop must not pause a bridge that has since restarted.
            if self._stopped and self._timer is not None:
                self._timer.stop()

def get_default_health_registry() -> Any:
    """Resolve the runtime registry only when the route table needs it."""
    for name in ("streaming.health", "streaming.route_health", "route_health"):
        try:
            module = import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name == name or (exc.name and name.startswith(exc.name + ".")):
                continue
            raise
        getter = getattr(module, "get_default_health_registry", None)
        if callable(getter):
            return getter()
    return None

def _status_value(status: Any, *names: str) -> Any:
    for name in names:
        value = status.get(name) if isinstance(status, Mapping) else getattr(status, name, None)
        if value is not None:
            return value
    return None

_ROUTE_BADGES = {
    "HEALTHY": "✓ Healthy",
    "READY": "✓ Ready",
    "AVAILABLE": "✓ Available",
    "DEGRADED": "⚠ Degraded",
    "COOLDOWN": "◷ Cooling down",
    "COOLING_DOWN": "◷ Cooling down",
    "HALF_OPEN": "◐ Probing",
    "OPEN": "✕ Unavailable",
    "FAILED": "✕ Unavailable",
    "UNAVAILABLE": "✕ Unavailable",
    "SUSPENDED": "✕ Suspended",
}

def format_route_health_rows(health_registry: Any = None) -> list[dict[str, Any]]:
    """Normalize route statuses without treating missing data as healthy."""
    registry = health_registry if health_registry is not None else get_default_health_registry()
    if registry is None:
        return []
    statuses = registry.get_all_statuses()
    if statuses is None:
        return []
    if isinstance(statuses, Mapping):
        if "state" in statuses or "provider" in statuses or "model_id" in statuses:
            entries = ((None, statuses),)
        else:
            entries = statuses.items()
    else:
        entries = ((None, status) for status in statuses)

    now = time.monotonic()
    rows: list[dict[str, Any]] = []
    for key, status in entries:
        if status is None:
            continue
        provider = _text(_status_value(status, "provider", "provider_name"))
        model = _text(_status_value(status, "model_id", "model", "model_name"))
        if isinstance(key, tuple) and len(key) == 2:
            provider = provider or _text(key[0])
            model = model or _text(key[1])

        state = _state_name(_status_value(status, "state", "status")) or "UNKNOWN"
        remaining = _status_value(status, "cooldown_remaining_sec", "cooldown_remaining")
        if remaining is None:
            until = _status_value(status, "cooldown_until", "cooldown_until_monotonic")
            remaining = _number(until, now) - now
        score = _number(_status_value(status, "weighted_score", "score"), math.nan)
        rows.append(
            {
                "provider": provider,
                "model_id": model,
                "state": state,
                "state_badge": _ROUTE_BADGES.get(state, state.replace("_", " ").title()),
                "cooldown_remaining_sec": max(0.0, _number(remaining)),
                "last_error": _text(_status_value(status, "last_error", "error")),
                "weighted_score": score if math.isfinite(score) else None,
            }
        )
    return rows

def _abort_synthesis(handle: Any, reason: str) -> None:
    """Accept abort handles with either abort(reason) or abort()."""
    abort = handle.abort
    try:
        parameters = signature(abort)
    except (TypeError, ValueError):
        abort()
        return
    try:
        parameters.bind(reason=reason)
    except TypeError:
        try:
            parameters.bind(reason)
        except TypeError:
            abort()
        else:
            abort(reason)
    else:
        abort(reason=reason)

class DispatchControlCoordinator:
    """Forward operator actions to the active run without owning its dispatcher."""

    def __init__(
        self,
        dispatcher: Any = None,
        cancel_event: threading.Event | None = None,
        synth_handle: Any = None,
    ) -> None:
        self._lock = threading.Lock()
        self._dispatcher_ref: Callable[[], Any] = lambda: None
        self._cancel_event = cancel_event
        self._synth_handle = synth_handle
        self.set_dispatcher(dispatcher)

    def set_dispatcher(self, d: Any) -> None:
        try:
            reference: Callable[[], Any] = weakref.ref(d)
        except TypeError:
            # Some extension objects and slotted test doubles don't support weakrefs.
            reference = lambda dispatcher=d: dispatcher
        with self._lock:
            self._dispatcher_ref = reference

    def set_cancel_event(self, event: threading.Event | None) -> None:
        with self._lock:
            self._cancel_event = event

    def set_synth_handle(self, h: Any) -> None:
        with self._lock:
            self._synth_handle = h

    def clear(self) -> None:
        """Forget the finished run without cancelling it."""
        with self._lock:
            self._dispatcher_ref = lambda: None
            self._cancel_event = None
            self._synth_handle = None

    def _dispatcher(self) -> Any:
        with self._lock:
            return self._dispatcher_ref()

    def _abort_seat(self, seat_name: str, reason: str) -> Any:
        dispatcher = self._dispatcher()
        if dispatcher is None:
            return False
        return dispatcher.abort_seat(seat_name, reason=reason)

    def switch_ai(self, seat_name: str) -> Any:
        return self._abort_seat(seat_name, "manual_switch")

    def step_down_model(self, seat_name: str) -> Any:
        return self._abort_seat(seat_name, "manual_step_down")

    def keep_waiting(self, seat_name: str, extra_sec: float = 300.0) -> Any:
        dispatcher = self._dispatcher()
        if dispatcher is None:
            return False
        return dispatcher.grant_grace(seat_name, extra_sec)

    def skip_seat(self, seat_name: str) -> Any:
        return self._abort_seat(seat_name, "manual_skip")

    def stop_all(self) -> bool:
        """Attempt every cancellation step, then surface any failures."""
        with self._lock:
            event = self._cancel_event
            dispatcher = self._dispatcher_ref()
            synthesis = self._synth_handle

        reason = "operator_cancelled"
        actions: list[Callable[[], Any]] = []
        if event is not None:
            actions.append(lambda: event.set())
        if dispatcher is not None:
            actions.append(lambda: dispatcher.abort_all(reason))
        if synthesis is not None:
            actions.append(lambda: _abort_synthesis(synthesis, reason))

        errors: list[Exception] = []
        for action in actions:
            try:
                action()
            except Exception as exc:
                errors.append(exc)

        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup("Could not complete all cancellation steps", errors)
        return bool(actions)
