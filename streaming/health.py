"""Thread-safe route health tracking and synchronous recovery probes.

Circuit deadlines and explicit ``now`` arguments use time.monotonic().
An expired circuit is still ineligible for regular traffic until a probe
succeeds. Only one recovery probe can run at a time per Python process,
even when callers use different registries.
"""

from __future__ import annotations

import asyncio
import inspect
import math
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import CancelledError as FutureCancelledError
from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from enum import Enum
from typing import Any
from urllib.parse import urlparse

__all__ = [
    "RouteHealthState",
    "FailureKind",
    "RouteRef",
    "HealthRegistry",
    "get_default_health_registry",
    "classify_http_or_exception",
    "RevivalProber",
]

class RouteHealthState(str, Enum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    OPEN_CIRCUIT = "OPEN_CIRCUIT"
    HALF_OPEN = "HALF_OPEN"
    AUTH_BLOCKED = "AUTH_BLOCKED"

class FailureKind(str, Enum):
    TRANSPORT = "TRANSPORT"
    SERVER_5XX = "SERVER_5XX"
    RATE_LIMIT_MODEL = "RATE_LIMIT_MODEL"
    RATE_LIMIT_ACCOUNT = "RATE_LIMIT_ACCOUNT"
    RATE_LIMIT_GATEWAY = "RATE_LIMIT_GATEWAY"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    STALL_SILENT = "STALL_SILENT"
    AUTH = "AUTH"
    CANCEL = "CANCEL"
    VALIDATION = "VALIDATION"

@dataclass(frozen=True)
class RouteRef:
    provider: str
    model_id: str
    base_url: str = ""
    credential_scope: str = "default"
    gateway_cluster: str = ""
    max_capability_tick: int = 6

    def gateway_host(self) -> str:
        url = self.base_url.strip()
        if not url:
            return ""
        try:
            if "://" not in url and not url.startswith("//"):
                url = "//" + url
            return urlparse(url).hostname or ""
        except ValueError:
            return ""

    def failure_domain(self) -> tuple[str, str]:
        return (
            self.gateway_cluster or self.gateway_host() or self.provider,
            self.credential_scope,
        )

_WEIGHTS = {
    FailureKind.TRANSPORT: 1.0,
    FailureKind.SERVER_5XX: 1.0,
    FailureKind.RATE_LIMIT_MODEL: 1.0,
    FailureKind.RATE_LIMIT_ACCOUNT: 1.0,
    FailureKind.RATE_LIMIT_GATEWAY: 1.0,
    FailureKind.PAYLOAD_TOO_LARGE: 0.0,
    FailureKind.STALL_SILENT: 0.3,
    FailureKind.AUTH: 1.0,
    FailureKind.CANCEL: 0.0,
    FailureKind.VALIDATION: 0.5,
}
_HARD_FAILURES = frozenset({FailureKind.TRANSPORT, FailureKind.SERVER_5XX})
_PROBE_GATE = threading.Semaphore(1)

@dataclass(frozen=True)
class _Circuit:
    until: float
    open_count: int

@dataclass
class _RouteRecord:
    # None denotes success. Cancellation is retained but adds no evidence.
    outcomes: deque[FailureKind | None] = field(
        default_factory=lambda: deque(maxlen=10)
    )
    circuit: _Circuit | None = None
    auth_blocked: bool = False
    last_error: str = ""

    def evidence(self) -> float:
        return math.fsum(_WEIGHTS.get(kind, 0.0) for kind in list(self.outcomes)[-5:])

@dataclass(frozen=True)
class _Probe:
    route: RouteRef
    local: _Circuit | None
    model: _Circuit | None
    account: _Circuit | None
    token: int = 0

    def circuits(self) -> tuple[_Circuit | None, _Circuit | None, _Circuit | None]:
        return self.local, self.model, self.account

def _model_key(route: RouteRef) -> tuple[str, str]:
    return route.provider, route.model_id

def _now(value: float | None) -> float:
    return time.monotonic() if value is None else value

def _retry_circuit(
    now: float, retry_after_sec: float | None, previous: _Circuit | None
) -> _Circuit:
    delay = (
        max(30.0, retry_after_sec)
        if retry_after_sec is not None and math.isfinite(retry_after_sec)
        else 30.0
    )
    return _Circuit(
        until=max(now + delay, previous.until) if previous else now + delay,
        open_count=previous.open_count if previous else 1,
    )

def _backoff_circuit(now: float, previous: _Circuit | None = None) -> _Circuit:
    open_count = previous.open_count + 1 if previous else 1
    cooldown = min(600.0, 30.0 * (2 ** min(5, open_count - 1)))
    return _Circuit(now + cooldown * random.uniform(0.85, 1.15), open_count)

class HealthRegistry:
    """Records route outcomes and overlays model and failure-domain circuits."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._routes: dict[RouteRef, _RouteRecord] = {}
        self._model_circuits: dict[tuple[str, str], _Circuit] = {}
        self.account_circuits: dict[tuple[str, str], _Circuit] = {}
        self._probe: _Probe | None = None
        self._probe_seq: int = 0
        self._reset_at: dict[str, float] = {}
        self._tier_profiles: dict[tuple[str, str], dict[str, Any]] = {}
        self._provider_tier_profiles: dict[str, dict[str, Any]] = {}

    def reset_provider(self, provider: str) -> int:
        """Clear open circuits, auth blocks, and failure evidence for `provider`."""
        prov_key = str(provider or "").strip().casefold()
        if not prov_key:
            return 0
        with self._lock:
            self._reset_at[prov_key] = time.monotonic()
            cleared = 0
            for route, record in self._routes.items():
                if route.provider.casefold() != prov_key:
                    continue
                if (
                    record.circuit is not None
                    or record.auth_blocked
                    or record.last_error
                    or record.outcomes
                ):
                    cleared += 1
                record.circuit = None
                record.auth_blocked = False
                record.last_error = ""
                record.outcomes.clear()
            for key in [k for k in self._model_circuits if k[0].casefold() == prov_key]:
                del self._model_circuits[key]
                cleared += 1
            matching_domains = {
                route.failure_domain()
                for route in self._routes
                if route.provider.casefold() == prov_key
            }
            for dom in matching_domains:
                if dom in self.account_circuits:
                    del self.account_circuits[dom]
                    cleared += 1
            if self._probe is not None and self._probe.route.provider.casefold() == prov_key:
                self._probe = None
                try:
                    _PROBE_GATE.release()
                except ValueError:
                    pass
            return cleared

    def _profile_entry(self, provider: str, model_id: str = "") -> dict[str, Any]:
        prov_key = str(provider or "").strip().casefold()
        mod_key = str(model_id or "").strip().casefold()
        if mod_key:
            return self._tier_profiles.setdefault(
                (prov_key, mod_key),
                {"tightly_limited": False, "max_input_tokens": None, "account_tier": "auto"},
            )
        return self._provider_tier_profiles.setdefault(
            prov_key,
            {"tightly_limited": False, "max_input_tokens": None, "account_tier": "auto"},
        )

    def set_account_tier_override(self, provider: str, tier: str) -> None:
        """Apply optional user config override ('auto' | 'free_limited' | 'paid')."""
        prov_key = str(provider or "").strip().casefold()
        clean_tier = str(tier or "auto").strip().lower()
        if clean_tier not in {"auto", "free_limited", "paid"}:
            clean_tier = "auto"
        if not prov_key:
            return
        with self._lock:
            prof = self._profile_entry(prov_key, "")
            prof["account_tier"] = clean_tier
            if clean_tier == "paid":
                prof["tightly_limited"] = False
            elif clean_tier == "free_limited":
                prof["tightly_limited"] = True

    def observe_headers(self, route: RouteRef, headers: Mapping[str, Any] | None) -> None:
        """Detect free/limited account tiers and token caps from HTTP response headers."""
        if not headers:
            return
        lower_h = {str(k).lower(): str(v) for k, v in headers.items() if v is not None}

        def _parse_int(val: Any) -> int | None:
            if val is None:
                return None
            m = re.search(r"\d+", str(val).replace(",", ""))
            return int(m.group(0)) if m else None

        tok_limit = (
            _parse_int(lower_h.get("x-ratelimit-limit-tokens"))
            or _parse_int(lower_h.get("anthropic-ratelimit-input-tokens-limit"))
            or _parse_int(lower_h.get("anthropic-ratelimit-tokens-limit"))
        )
        req_limit = (
            _parse_int(lower_h.get("x-ratelimit-limit-requests"))
            or _parse_int(lower_h.get("anthropic-ratelimit-requests-limit"))
        )
        if tok_limit is None and req_limit is None:
            return
        with self._lock:
            p_prof = self._profile_entry(route.provider, "")
            m_prof = self._profile_entry(route.provider, route.model_id)
            if p_prof.get("account_tier") == "paid":
                return
            for prof in (p_prof, m_prof):
                if tok_limit is not None:
                    new_cap = max(1000, int(tok_limit * 0.85))
                    cur_cap = prof.get("max_input_tokens")
                    if tok_limit <= 20000:
                        prof["tightly_limited"] = True
                        prof["max_input_tokens"] = (
                            new_cap if cur_cap is None else min(int(cur_cap), new_cap)
                        )
                    else:
                        if req_limit is None or req_limit > 20:
                            prof["tightly_limited"] = False
                        if cur_cap is None or new_cap > int(cur_cap):
                            prof["max_input_tokens"] = new_cap
                if req_limit is not None and req_limit <= 20:
                    prof["tightly_limited"] = True

    def observe_limit_error(
        self, route: RouteRef, error_text: str, status_code: int = 0
    ) -> None:
        """Learn input-token caps and free-tier constraints from 413/429 error bodies."""
        raw = str(error_text or "")
        low = raw.lower()
        limit_num: int | None = None
        for pat in (
            r"\blimit(?:\s+of)?\s*[:=]?\s*(\d{3,6})\b",
            r"\bmaximum\s+context\s+length\s+is\s+(\d{3,7})\b",
        ):
            m = re.search(pat, low)
            if m:
                limit_num = int(m.group(1))
                break
        is_free_marker = any(
            tok in low
            for tok in (
                "on_demand",
                "upgrade to dev tier",
                "free tier",
                "trial",
                "itpm",
                "input tokens per minute",
            )
        )
        if limit_num is None and not is_free_marker and status_code != 413:
            return
        with self._lock:
            p_prof = self._profile_entry(route.provider, "")
            m_prof = self._profile_entry(route.provider, route.model_id)
            if p_prof.get("account_tier") == "paid" and status_code != 413:
                return
            for prof in (p_prof, m_prof):
                if is_free_marker or status_code == 413 or (limit_num is not None and limit_num <= 20000):
                    prof["tightly_limited"] = True
                if limit_num is not None:
                    cap = max(1000, int(limit_num * 0.90))
                    prev = prof.get("max_input_tokens")
                    prof["max_input_tokens"] = cap if prev is None else min(prev, cap)

    def is_tightly_limited(self, provider: str, model_id: str = "") -> bool:
        prov_key = str(provider or "").strip().casefold()
        mod_key = str(model_id or "").strip().casefold()
        if not prov_key:
            return False
        with self._lock:
            p_prof = self._provider_tier_profiles.get(prov_key)
            if p_prof is not None:
                tier = p_prof.get("account_tier", "auto")
                if tier == "paid":
                    return False
                if tier == "free_limited":
                    return True
            if mod_key:
                m_prof = self._tier_profiles.get((prov_key, mod_key))
                if m_prof is not None and m_prof.get("tightly_limited"):
                    return True
            return bool(p_prof and p_prof.get("tightly_limited"))

    def get_input_token_cap(self, provider: str, model_id: str = "") -> int | None:
        prov_key = str(provider or "").strip().casefold()
        mod_key = str(model_id or "").strip().casefold()
        if not prov_key:
            return None
        with self._lock:
            p_prof = self._provider_tier_profiles.get(prov_key)
            if p_prof is not None and p_prof.get("account_tier") == "paid":
                return None
            if mod_key:
                m_prof = self._tier_profiles.get((prov_key, mod_key))
                if m_prof is not None and m_prof.get("max_input_tokens") is not None:
                    return int(m_prof["max_input_tokens"])
            if p_prof is not None and p_prof.get("max_input_tokens") is not None:
                return int(p_prof["max_input_tokens"])
            return None

    def record_success(self, route: RouteRef) -> None:
        """Record an ordinary success without clearing an existing block."""
        with self._lock:
            record = self._routes.setdefault(route, _RouteRecord())
            record.outcomes.append(None)
            if not record.auth_blocked:
                record.last_error = ""

    def record_failure(
        self,
        route: RouteRef,
        failure_kind: FailureKind,
        *,
        retry_after_sec: float | None = None,
        error: str = "",
        attempt_started_at: float | None = None,
    ) -> None:
        """Record a failure. Pass only display-safe text in ``error``."""
        kind = FailureKind(failure_kind)
        with self._lock:
            if attempt_started_at is not None:
                reset_ts = self._reset_at.get(route.provider.casefold(), 0.0)
                if attempt_started_at < reset_ts:
                    return
            record = self._routes.setdefault(route, _RouteRecord())
            if kind is FailureKind.PAYLOAD_TOO_LARGE:
                if not record.auth_blocked:
                    record.last_error = error
                return
            record.outcomes.append(kind)
            if kind is FailureKind.CANCEL:
                return

            if kind is FailureKind.AUTH:
                record.last_error = error
                record.auth_blocked = True
                return

            if not record.auth_blocked:
                record.last_error = error
            now = time.monotonic()
            if kind in (FailureKind.RATE_LIMIT_ACCOUNT, FailureKind.RATE_LIMIT_GATEWAY):
                domain = route.failure_domain()
                self.account_circuits[domain] = _retry_circuit(
                    now, retry_after_sec, self.account_circuits.get(domain)
                )
                return
            if kind is FailureKind.RATE_LIMIT_MODEL:
                key = _model_key(route)
                self._model_circuits[key] = _retry_circuit(
                    now, retry_after_sec, self._model_circuits.get(key)
                )
                return

            if record.auth_blocked or record.circuit is not None:
                return

            consecutive = (
                len(record.outcomes) >= 2
                and record.outcomes[-1] in _HARD_FAILURES
                and record.outcomes[-2] in _HARD_FAILURES
            )
            if consecutive or record.evidence() >= 3.0:
                record.circuit = _backoff_circuit(now)

    def _circuits(
        self, route: RouteRef, record: _RouteRecord | None
    ) -> tuple[_Circuit | None, _Circuit | None, _Circuit | None]:
        return (
            record.circuit if record else None,
            self._model_circuits.get(_model_key(route)),
            self.account_circuits.get(route.failure_domain()),
        )

    def _state(
        self, route: RouteRef, record: _RouteRecord | None
    ) -> RouteHealthState:
        if record is not None and record.auth_blocked:
            return RouteHealthState.AUTH_BLOCKED
        circuits = self._circuits(route, record)
        if any(circuit is not None for circuit in circuits):
            probe = self._probe
            if (
                probe is not None
                and probe.route == route
                and all(
                    current is claimed
                    for current, claimed in zip(circuits, probe.circuits())
                )
            ):
                return RouteHealthState.HALF_OPEN
            return RouteHealthState.OPEN_CIRCUIT
        if record is not None and record.evidence() >= 2.0:
            return RouteHealthState.DEGRADED
        return RouteHealthState.HEALTHY

    def get_route_state(
        self, route: RouteRef, now: float | None = None
    ) -> RouteHealthState:
        """Report current state; cooldown expiry permits a probe, not traffic."""
        with self._lock:
            return self._state(route, self._routes.get(route))

    def is_route_eligible(self, route: RouteRef, now: float | None = None) -> bool:
        return self.get_route_state(route, now) in (
            RouteHealthState.HEALTHY,
            RouteHealthState.DEGRADED,
        )

    def allow_half_open_probe(
        self, routes: Iterable[RouteRef], now: float | None = None
    ) -> RouteRef | None:
        """Claim the first route in input order whose blockers have all cooled."""
        candidates = tuple(routes)
        with self._lock:
            if self._probe is not None:
                return None
            current_time = _now(now)
            for route in candidates:
                record = self._routes.get(route)
                if record is not None and record.auth_blocked:
                    continue
                circuits = self._circuits(route, record)
                blockers = [circuit for circuit in circuits if circuit is not None]
                if not blockers or any(c.until > current_time for c in blockers):
                    continue
                if not _PROBE_GATE.acquire(blocking=False):
                    return None
                self._probe_seq += 1
                self._probe = _Probe(route, *circuits, token=self._probe_seq)
                return route
        return None

    def active_probe_token(self, route: RouteRef) -> int | None:
        """Return the active probe token if ``route`` currently owns the probe slot."""
        with self._lock:
            if self._probe is not None and self._probe.route == route:
                return self._probe.token
            return None

    def release_half_open_probe(
        self,
        route: RouteRef,
        succeeded: bool,
        failure_kind: FailureKind | None = None,
        *,
        retry_after_sec: float | None = None,
        attempt_started_at: float | None = None,
        probe_token: int | None = None,
    ) -> None:
        """Finish this registry's claimed probe; ignore non-matching or stale releases."""
        with self._lock:
            if attempt_started_at is not None:
                reset_ts = self._reset_at.get(route.provider.casefold(), 0.0)
                if attempt_started_at < reset_ts:
                    return
            probe = self._probe
            if probe is None or probe.route != route:
                return
            if probe_token is not None and probe.token != probe_token:
                return

            try:
                record = self._routes.setdefault(route, _RouteRecord())
                model_key = _model_key(route)
                domain = route.failure_domain()
                if succeeded:
                    # Never clear a circuit opened or refreshed after the claim.
                    if probe.local is not None and record.circuit is probe.local:
                        record.circuit = None
                    if (
                        probe.model is not None
                        and self._model_circuits.get(model_key) is probe.model
                    ):
                        del self._model_circuits[model_key]
                    if (
                        probe.account is not None
                        and self.account_circuits.get(domain) is probe.account
                    ):
                        del self.account_circuits[domain]
                    if not record.auth_blocked and not any(self._circuits(route, record)):
                        record.outcomes.clear()
                    self.record_success(route)
                    return

                kind = (
                    FailureKind.TRANSPORT
                    if failure_kind is None
                    else FailureKind(failure_kind)
                )
                self.record_failure(route, kind, retry_after_sec=retry_after_sec)
                if kind in (FailureKind.AUTH, FailureKind.CANCEL, FailureKind.PAYLOAD_TOO_LARGE):
                    return

                now = time.monotonic()
                if probe.local is not None and record.circuit is probe.local:
                    record.circuit = _backoff_circuit(now, probe.local)
                # A hard failure can renew an already-claimed shared circuit.
                # Model limits and weak route failures do not extend a domain
                # cooldown. New shared limits were applied by record_failure().
                if kind in _HARD_FAILURES:
                    if (
                        probe.model is not None
                        and self._model_circuits.get(model_key) is probe.model
                    ):
                        self._model_circuits[model_key] = _backoff_circuit(now, probe.model)
                    if (
                        probe.account is not None
                        and self.account_circuits.get(domain) is probe.account
                    ):
                        self.account_circuits[domain] = _backoff_circuit(now, probe.account)
            finally:
                self._probe = None
                _PROBE_GATE.release()

    def reset_auth_on_config_change(self) -> None:
        """Remove auth blocks and stale auth evidence, keeping other circuits."""
        with self._lock:
            for record in self._routes.values():
                if record.auth_blocked:
                    record.auth_blocked = False
                    record.last_error = ""
                    record.outcomes = deque(
                        (kind for kind in record.outcomes if kind is not FailureKind.AUTH),
                        maxlen=10,
                    )

    def get_all_statuses(self) -> list[dict[str, Any]]:
        """Return detached status snapshots for routes with recorded outcomes."""
        with self._lock:
            now = time.monotonic()
            statuses = []
            for route, record in self._routes.items():
                local, model, account = self._circuits(route, record)
                state = self._state(route, record)
                open_until = max(
                    (c.until for c in (local, model, account) if c is not None),
                    default=None,
                )
                statuses.append(
                    {
                        "provider": route.provider,
                        "model_id": route.model_id,
                        "base_url": route.base_url,
                        "credential_scope": route.credential_scope,
                        "gateway_cluster": route.gateway_cluster,
                        "max_capability_tick": route.max_capability_tick,
                        "failure_domain": route.failure_domain(),
                        "state": state.value,
                        "eligible": state in (
                            RouteHealthState.HEALTHY,
                            RouteHealthState.DEGRADED,
                        ),
                        "open_until": open_until,
                        "probe_ready": (
                            state is RouteHealthState.OPEN_CIRCUIT
                            and open_until is not None
                            and open_until <= now
                        ),
                        "failure_weight": record.evidence(),
                        "outcomes": [
                            "SUCCESS" if kind is None else kind.value
                            for kind in record.outcomes
                        ],
                        "last_error": record.last_error,
                    }
                )
            return statuses

_DEFAULT_REGISTRY = HealthRegistry()

def get_default_health_registry() -> HealthRegistry:
    return _DEFAULT_REGISTRY

def _http_status(value: object) -> int | None:
    for source in (value, getattr(value, "response", None)):
        candidates = (
            source,
            getattr(source, "status_code", None),
            getattr(source, "status", None),
            getattr(source, "code", None),
        )
        for candidate in candidates:
            if isinstance(candidate, int) or (
                isinstance(candidate, str)
                and re.fullmatch(r"[0-9]{3}", candidate.strip())
            ):
                status = int(candidate)
                if 100 <= status <= 599:
                    return status
    return None

def _header(headers: Any, name: str) -> Any:
    if headers is not None and hasattr(headers, "items"):
        for key, value in headers.items():
            if str(key).lower() == name:
                return value
    return None

def _parse_retry_after(value: Any) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        try:
            date = parsedate_to_datetime(str(value))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = date.timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None

def _failure_text(value: object) -> str:
    response = getattr(value, "response", None)
    # Some streaming HTTP responses do not expose text until read. Never read
    # the body here just to classify an error.
    try:
        response_text = getattr(response, "text", "")
    except Exception:
        response_text = ""
    parts = (
        type(value).__name__,
        str(value),
        getattr(value, "code", ""),
        getattr(value, "type", ""),
        getattr(value, "body", ""),
        response_text,
    )
    return re.sub(r"[^a-z0-9]+", " ", " ".join(map(str, parts)).lower()).strip()

_GATEWAY_LIMIT = re.compile(
    r"\b(?:gateway|proxy|cluster|edge)(?: level| wide| shared)? "
    r"(?:rate limit|quota|throttl\w*|capacity|overload\w*)\b"
    r"|\b(?:rate limit|quota|too many requests) (?:at|from|for) (?:the )?gateway\b"
)
_ACCOUNT_LIMIT = re.compile(
    r"\b(?:account|org|organization|organisation|project|tenant|billing)"
    r"(?: level| wide| shared)? (?:rate limit|quota|limit|throttl\w*)\b"
    r"|\b(?:rate limit|quota|too many requests) (?:for|on) (?:your |the )?"
    r"(?:account|org|organization|organisation|project|tenant)\b"
    r"|\b(?:insufficient quota|quota exceeded|exceeded (?:your )?(?:current )?quota"
    r"|billing hard limit|credit balance|spending limit)\b"
)
_MODEL_LIMIT = re.compile(
    r"\bmodel(?: is| at| level)? (?:overload\w*|capacity|rate limit|quota|throttl\w*)\b"
    r"|\b(?:overload\w*|rate limit|too many requests) (?:for|on) (?:the )?model\b"
)

def classify_http_or_exception(
    exc_or_status: object, headers: Mapping[str, Any] | None = None
) -> tuple[FailureKind, float | None]:
    """Classify an HTTP failure or exception; an unscoped 429 defaults to model."""
    if isinstance(exc_or_status, (asyncio.CancelledError, FutureCancelledError)):
        return FailureKind.CANCEL, None

    response = getattr(exc_or_status, "response", None)
    retry_value = _header(headers, "retry-after")
    if retry_value is None:
        retry_value = _header(getattr(response, "headers", None), "retry-after")
    if retry_value is None:
        retry_value = _header(getattr(exc_or_status, "headers", None), "retry-after")
    retry_after = _parse_retry_after(retry_value)
    status = _http_status(exc_or_status)

    if status in (401, 402, 403):
        return FailureKind.AUTH, retry_after
    if status == 413:
        return FailureKind.PAYLOAD_TOO_LARGE, retry_after
    if status == 429 or status is None:
        scope = _header(headers, "x-ratelimit-scope")
        if scope is None:
            scope = _header(getattr(response, "headers", None), "x-ratelimit-scope")
        if scope is None:
            scope = _header(
                getattr(exc_or_status, "headers", None), "x-ratelimit-scope"
            )
        if str(scope).strip().lower() in {"gateway", "cluster", "proxy", "edge"}:
            return FailureKind.RATE_LIMIT_GATEWAY, retry_after
        if str(scope).strip().lower() in {
            "account", "org", "organization", "organisation", "project", "tenant"
        }:
            return FailureKind.RATE_LIMIT_ACCOUNT, retry_after
        if str(scope).strip().lower() == "model":
            return FailureKind.RATE_LIMIT_MODEL, retry_after

        text = _failure_text(exc_or_status)
        if re.search(
            r"\b(?:request too large|payload too large|itpm|input tokens per minute"
            r"|context length exceeded|maximum context length|prompt is too long"
            r"|error code 413)\b",
            text,
        ):
            return FailureKind.PAYLOAD_TOO_LARGE, retry_after
        if _GATEWAY_LIMIT.search(text):
            return FailureKind.RATE_LIMIT_GATEWAY, retry_after
        if _ACCOUNT_LIMIT.search(text):
            return FailureKind.RATE_LIMIT_ACCOUNT, retry_after
        if status == 429 or _MODEL_LIMIT.search(text) or re.search(
            r"\b(?:rate limit\w*|ratelimiterror|too many requests)\b", text
        ):
            return FailureKind.RATE_LIMIT_MODEL, retry_after
    elif 500 <= status <= 599:
        return FailureKind.SERVER_5XX, retry_after
    else:
        text = _failure_text(exc_or_status)
        if re.search(
            r"\b(?:request too large|payload too large|itpm|input tokens per minute"
            r"|context length exceeded|maximum context length|prompt is too long)\b",
            text,
        ):
            return FailureKind.PAYLOAD_TOO_LARGE, retry_after
        return FailureKind.VALIDATION, retry_after

    if re.search(
        r"\b(?:silent stall|stall silent|stream stall\w*|streamstall\w*"
        r"|no (?:stream (?:data|chunks)|tokens|chunks)(?: received)?)\b",
        text,
    ):
        return FailureKind.STALL_SILENT, retry_after
    if isinstance(exc_or_status, (ValueError, TypeError, NotImplementedError)):
        return FailureKind.VALIDATION, retry_after
    return FailureKind.TRANSPORT, retry_after

class _ProbeHTTPError(Exception):
    def __init__(self, response: Any, status: int) -> None:
        super().__init__(f"Probe returned HTTP {status}")
        self.response = response
        self.status_code = status

class _EmptyProbeStream(Exception):
    pass

def _check_response(response: Any) -> None:
    status = _http_status(response)
    if status is not None and status >= 400:
        raise_for_status = getattr(response, "raise_for_status", None)
        if callable(raise_for_status):
            raise_for_status()
        raise _ProbeHTTPError(response, status)

def _accepts_timeout(fn: Callable[..., Any]) -> bool:
    try:
        parameters = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    timeout = parameters.get("timeout")
    return (
        timeout is not None
        and timeout.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        )
    ) or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values())

class RevivalProber:
    """Probe a synchronous, route-configured client without holding registry locks.

    ``provider_obj`` can be a client or expose one as ``.client``. The optional
    adapter is called as ``stream_fn(provider_obj, route, max_tokens=1)`` and
    must return a synchronous iterable of stream events or raise on failure.
    Without an adapter, the client must expose ``chat.completions.create``.
    A legacy SDK model-list method with no timeout option uses its own client
    timeout; raw GET requests always receive a 10-second timeout.
    """

    def __init__(self, health_registry: HealthRegistry | None = None) -> None:
        self.health_registry = (
            health_registry if health_registry is not None else get_default_health_registry()
        )

    @staticmethod
    def _check_models(client: Any, route: RouteRef) -> None:
        try:
            list_models = getattr(getattr(client, "models", None), "list", None)
            if callable(list_models):
                if _accepts_timeout(list_models):
                    result = list_models(timeout=10.0)
                else:
                    with_options = getattr(client, "with_options", None)
                    if callable(with_options):
                        result = with_options(timeout=10.0).models.list()
                    else:
                        result = list_models()
            else:
                get = getattr(client, "get", None)
                if not callable(get):
                    return
                base = route.base_url.strip().rstrip("/")
                result = get(f"{base}/models" if base else "/models", timeout=10.0)
            _check_response(result)
        except NotImplementedError:
            return
        except Exception as exc:
            # These statuses can indicate that this otherwise compatible API
            # does not expose a model-list endpoint. Let completion decide.
            if _http_status(exc) not in (404, 405, 501):
                raise

    @staticmethod
    def _check_stream(
        provider_obj: Any,
        client: Any,
        route: RouteRef,
        stream_fn: Callable[..., Any] | None,
    ) -> None:
        if stream_fn is not None:
            stream = stream_fn(provider_obj, route, max_tokens=1)
        else:
            completions = getattr(getattr(client, "chat", None), "completions", None)
            create = getattr(completions, "create", None)
            if not callable(create):
                raise NotImplementedError("A streaming completion adapter is required")
            kwargs: dict[str, Any] = {
                "model": route.model_id,
                "messages": [{"role": "user", "content": "Reply OK."}],
                "max_tokens": 1,
                "stream": True,
            }
            if _accepts_timeout(create):
                kwargs["timeout"] = 10.0
            stream = create(**kwargs)

        try:
            _check_response(stream)
            if isinstance(stream, (str, bytes, bytearray, Mapping)):
                raise TypeError("Expected a synchronous stream of completion events")
            received_event = False
            for event in stream:
                _check_response(event)
                received_event = True
            if not received_event:
                raise _EmptyProbeStream("No stream chunks received")
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()

    def probe_route(
        self,
        provider_obj: Any,
        route: RouteRef,
        stream_fn: Callable[..., Any] | None = None,
    ) -> bool:
        registry = self.health_registry
        if registry.allow_half_open_probe([route]) is None:
            return False

        succeeded = False
        kind = FailureKind.CANCEL
        retry_after = None
        try:
            client = getattr(provider_obj, "client", None)
            if client is None:
                client = provider_obj
            self._check_models(client, route)
            self._check_stream(provider_obj, client, route, stream_fn)
            succeeded = True
            return True
        except FutureCancelledError:
            raise
        except Exception as exc:
            kind, retry_after = classify_http_or_exception(exc)
            return False
        finally:
            if retry_after is None:
                registry.release_half_open_probe(route, succeeded, kind)
            else:
                registry.release_half_open_probe(
                    route, succeeded, kind, retry_after_sec=retry_after
                )
