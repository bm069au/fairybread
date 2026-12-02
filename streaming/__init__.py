"""Fairybread Palace — Stage 1 streaming / heartbeat / capability architecture.

Clean public exports (Python 3.13, httpx 0.28.1).
"""
from __future__ import annotations

from .events import StreamEvent, StreamEventKind
from .deadlines import DeadlinePolicy, get_deadline_policy
from .state import LivenessSnapshot, LivenessState, LivenessStateMachine
from .attempt import (
    AttemptAbortHandle,
    StreamAbortedError,
    ThreeTierBuffer,
    TruncatedStreamError,
)
from .transport import (
    MonitoredByteStream,
    MonitoredHTTPTransport,
    create_monitored_httpx_client,
)
from .runner import AttemptOutcome, StreamRunner
from .capability_matrix import (
    DOMAINS,
    MODEL_CAPABILITY_MATRIX,
    RouteCandidate,
    get_step_down_route,
    resolve_eligible_routes,
)
from .health import (
    FailureKind,
    HealthRegistry,
    RevivalProber,
    RouteHealthState,
    RouteRef,
    classify_http_or_exception,
    get_default_health_registry,
)
from .continuation import (
    CheckpointPlan,
    build_checkpoint_plan,
    build_continuation_prompt,
    check_spend_cap,
    detect_stream_restart,
    scrub_macro_loops,
    select_continuation_route,
    validate_and_merge,
)
from .escalation import (
    PanelDecision,
    WatcherVerdictAction,
    WatcherVote,
    build_evidence_packet,
    evaluate_panel,
    parse_watcher_json,
    resolve_panel_votes,
    select_watcher_pair,
    should_invoke_watcher_panel,
)
from .ui_bridge import (
    DispatchControlCoordinator,
    SeatTelemetryView,
    TelemetryUIBridge,
    format_route_health_rows,
    format_seat_telemetry,
)

__all__ = [
    # events
    "StreamEvent",
    "StreamEventKind",
    # deadlines
    "DeadlinePolicy",
    "get_deadline_policy",
    # state
    "LivenessSnapshot",
    "LivenessState",
    "LivenessStateMachine",
    # attempt
    "AttemptAbortHandle",
    "StreamAbortedError",
    "ThreeTierBuffer",
    "TruncatedStreamError",
    # transport
    "MonitoredByteStream",
    "MonitoredHTTPTransport",
    "create_monitored_httpx_client",
    # runner
    "AttemptOutcome",
    "StreamRunner",
    # capability
    "DOMAINS",
    "MODEL_CAPABILITY_MATRIX",
    "RouteCandidate",
    "get_step_down_route",
    "resolve_eligible_routes",
    # health
    "FailureKind",
    "HealthRegistry",
    "RevivalProber",
    "RouteHealthState",
    "RouteRef",
    "classify_http_or_exception",
    "get_default_health_registry",
    # continuation
    "CheckpointPlan",
    "build_checkpoint_plan",
    "build_continuation_prompt",
    "check_spend_cap",
    "detect_stream_restart",
    "scrub_macro_loops",
    "select_continuation_route",
    "validate_and_merge",
    # escalation
    "PanelDecision",
    "WatcherVerdictAction",
    "WatcherVote",
    "build_evidence_packet",
    "evaluate_panel",
    "parse_watcher_json",
    "resolve_panel_votes",
    "select_watcher_pair",
    "should_invoke_watcher_panel",
    # ui_bridge
    "DispatchControlCoordinator",
    "SeatTelemetryView",
    "TelemetryUIBridge",
    "format_route_health_rows",
    "format_seat_telemetry",
]
