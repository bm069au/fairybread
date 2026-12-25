from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import import_module
import inspect
import re
import threading
import time
from typing import Any, Callable, TYPE_CHECKING
from uuid import uuid4

from provider_registry import ProviderRegistry
from provider_result import ProviderResult

if TYPE_CHECKING:
    from route_health import HealthRegistry

_INLINE_SESSION_HISTORY_RE = re.compile(
    r"(?:={2,}\s*RECENT SESSION HISTORY[^\n]*\n.*?\n={2,}\s*END SESSION HISTORY[^\n]*(?:\n+)?|"
    r"RECENT SESSION HISTORY(?:\s*\([^)]*\))?:\n.*?(?=\n+(?:MEMORY CONTEXT:|SHARED MEMORY CONTEXT:|WORKSPACE / SOURCE CODE TOOL CONTEXT:|ORIGINAL USER QUESTION:|CURRENT USER QUESTION:|USER QUESTION:)))",
    re.DOTALL,
)

_POLL_SEC = 0.05
_HANDSHAKE_SEC = 15.0
_PROBE_CEILING_SEC = 30.0
_PANEL_CEILING_SEC = 20.0
_MAX_ATTEMPTS = 3
_DROP_STATES = {"CONFIRMED_DROP", "AXED", "FAILED_TERMINAL"}
_STOP_STATES = {"ABORTED", "CANCELLED", "CANCELED"}

# Stage 3 symbols are loaded lazily so generate-only adapters do not need
# streaming dependencies. A broken streaming setup is never retried via generate.
_STREAM_MODULES = (
    "streaming.runner", "streaming.events", "streaming.state",
    "streaming.attempt", "streaming.deadlines", "streaming", "providers",
)
_DEADLINE_MODULES = (
    "streaming.deadlines", "streaming", "palace_config", *_STREAM_MODULES,
)
_ROUTE_MODULES = (
    "streaming.capability_matrix", "streaming.continuation",
    "streaming.health", "streaming.escalation", "streaming", "palace_config",
)
_HEALTH_MODULES = (
    "streaming.health", "streaming.escalation", "streaming",
)

def _strip_duplicate_inline_history(prompt: str) -> str:
    """Remove duplicate inline history when structured turns are passed natively."""
    if not prompt or "RECENT SESSION HISTORY" not in prompt:
        return prompt
    return _INLINE_SESSION_HISTORY_RE.sub(
        "CONVERSATION HISTORY: (Provided directly in structured conversation turns above.)\n",
        prompt,
        count=1,
    )

@lru_cache(maxsize=None)
def _symbol(name: str, modules: tuple[str, ...]) -> Any:
    for module_name in modules:
        try:
            module = import_module(module_name)
        except ModuleNotFoundError as exc:
            if exc.name != module_name:
                raise
            continue
        value = getattr(module, name, None)
        if value is not None:
            return value
    raise ImportError(f"Stage 3 dispatcher dependency not found: {name}")

def _state(value: Any) -> str:
    return str(getattr(value, "name", value) or "").rsplit(".", 1)[-1].upper()

def _notify(callback: Callable[..., Any] | None, *args: Any) -> None:
    if callback is not None:
        try:
            callback(*args)
        except Exception as exc:
            try:
                from palace_config import append_runtime_error_log

                cb_name = getattr(callback, "__qualname__", getattr(callback, "__name__", type(callback).__name__))
                err_msg = str(exc).replace("\r", " ").replace("\n", " ")[:500]
                append_runtime_error_log(
                    "dispatcher.notify",
                    f"{cb_name}: {type(exc).__name__}: {err_msg}",
                )
            except Exception:
                pass

def _positive(value: Any) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return seconds if 0.0 < seconds < float("inf") else 0.0

def _cancelled(event: Any) -> bool:
    is_set = getattr(event, "is_set", None)
    return bool(callable(is_set) and is_set())

def _abort(handle: Any, reason: str) -> None:
    if handle is not None:
        try:
            handle.abort(reason)
        except Exception:
            pass

def _resolve_override(name: str, provider: Any, override: str | None) -> str | None:
    if not override:
        return None
    try:
        from palace_config import resolve_profile_model_override

        base_url = str(getattr(provider, "base_url", "") or "").lower()
        return resolve_profile_model_override(
            name, str(override), is_openrouter="openrouter.ai" in base_url
        ) or None
    except Exception:
        return str(override).strip() or None

def _ladder_flagships(provider: str, domains: tuple[str, ...] = ()):
    """Yield valid tick-6 model IDs and their requested-domain scores."""
    try:
        from palace_config import PROVIDER_MODEL_LADDER
    except ImportError:
        return
    key = str(provider or "").strip().lower()
    for entry in PROVIDER_MODEL_LADDER.get(key, ()) or ():
        if not isinstance(entry, dict) or entry.get("tick") != 6:
            continue
        model = entry.get("model")
        if not isinstance(model, str) or not model.strip():
            continue
        scores = entry.get("domains")
        if scores is not None and not isinstance(scores, dict):
            continue
        if scores and domains:
            values = [_positive(scores.get(d)) for d in domains]
            if not all(values):
                continue
            score = min(values)
        else:
            score = 0.0
        yield model.strip(), score

def build_max_tier_model_overrides(
    provider_names, domain: str = "coding"
) -> dict[str, str]:
    """Resolve only valid tick-6 models, respecting available domain scores."""
    if isinstance(provider_names, str):
        provider_names = (provider_names,)
    requested = (str(domain or "coding").strip().lower(),)
    overrides = {}
    for name in provider_names or ():
        if not isinstance(name, str) or not name.strip():
            continue
        best = max(
            _ladder_flagships(name, requested),
            key=lambda item: item[1],
            default=None,
        )
        if best is not None:
            overrides[name] = best[0]
    return overrides

def _override_model_tick(provider: str, model_id: str | None) -> int:
    if not model_id:
        return 0
    m_clean = str(model_id).strip()
    p_clean = str(provider or "").strip().lower()
    if any(model == m_clean for model, _ in _ladder_flagships(p_clean)):
        return 6
    try:
        from streaming.capability_matrix import MODEL_CAPABILITY_MATRIX
        rec = MODEL_CAPABILITY_MATRIX.get((p_clean, m_clean))
        if isinstance(rec, dict) and rec.get("max_capability_tick"):
            return int(rec["max_capability_tick"])
    except Exception:
        pass
    try:
        from palace_config import PROVIDER_MODEL_LADDER
        for entry in PROVIDER_MODEL_LADDER.get(p_clean, ()) or ():
            if str(entry.get("model", "")) == m_clean:
                return int(entry.get("tick", 0) or 0)
    except Exception:
        pass
    return 0

def _legacy_kwargs(generate: Callable[..., Any], values: dict[str, Any]) -> dict[str, Any]:
    try:
        params = inspect.signature(generate).parameters
    except (TypeError, ValueError):
        return {}
    variadic = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    return {
        name: value
        for name, value in values.items()
        if (value or isinstance(value, bool) or (isinstance(value, (int, float)) and value == 0)) and (
            (name in params and params[name].kind in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY
            ))
            or (name not in params and variadic and name != "on_activity")
        )
    }

@dataclass
class _Seat:
    name: str
    lock: Any = field(default_factory=threading.RLock)
    stopped: threading.Event = field(default_factory=threading.Event)
    reason: str = ""
    started_at: float = 0.0
    last_activity_at: float = 0.0
    legacy: bool = False
    epoch: int = 0
    runner: Any = None
    handle: Any = None
    snapshot: Any = None
    policy: Any = None
    watcher_handles: dict[int, Any] = field(default_factory=dict)
    panels_used: int = 0

    def stop(self, reason: str, *, stalled_before: float | None = None) -> bool:
        with self.lock:
            if self.stopped.is_set():
                return False
            if stalled_before is not None:
                snap = self.snapshot
                if (
                    snap is None
                    or _state(snap.state) != "STALLED_SUSPECT"
                    or not snap.stalled_since
                    or snap.stalled_since + _positive(snap.extra_grace_sec) > stalled_before
                ):
                    return False
            self.reason = reason
            self.stopped.set()
            handles = (self.handle, *self.watcher_handles.values())
        for handle in handles:
            _abort(handle, reason)
        return True

@dataclass
class _Round:
    stage: str = "round1"
    health: Any = None
    target: int = 4
    floor: int = 1
    domains: tuple[str, ...] = ()
    telemetry: Callable[[dict[str, Any]], None] | None = None
    cancel_event: Any = None
    lock: Any = field(default_factory=threading.Lock)
    probe_used: bool = False
    probed_providers: set[str] = field(default_factory=set)
    concurrent_panels: int = 0

@dataclass(frozen=True)
class _Route:
    ref: Any
    override: str | None

    @property
    def key(self) -> tuple[str, str]:
        return self.ref.provider, self.ref.model_id

@dataclass
class _Attempt:
    outcome: Any = None
    snapshot: Any = None
    exception: Exception | None = None

    def error(self) -> str:
        if self.exception is not None:
            return str(self.exception) or type(self.exception).__name__
        if self.outcome is None:
            return "Stream ended without an outcome."
        outcome = self.outcome
        state = _state(outcome.state)
        return outcome.error or outcome.error_code or (
            state if state in _DROP_STATES | _STOP_STATES | {"STALLED_SUSPECT"} else ""
        )

def _stop_result(seat: _Seat) -> ProviderResult:
    if seat.reason == "operator_cancelled":
        error = "Cancelled by operator."
    elif seat.reason in {"timeout", "straggler cutoff"}:
        elapsed = max(0.0, time.monotonic() - seat.started_at)
        error = f"Timed out after {elapsed:.1f}s ({seat.reason})"
    else:
        error = f"Cancelled ({seat.reason or 'manual_abort'})."
    return ProviderResult(provider_name=seat.name, error=error)

def _streaming_dead_socket_limits(seat: _Seat, ceiling: float) -> tuple[float, float]:
    """Compute outer dead-socket backstop limits (idle_sec, abs_sec) strictly above StreamRunner's policy.

    Returns (idle_limit_sec, abs_limit_sec) where abs_limit_sec == 0.0 means Unlimited.
    """
    pol = seat.policy
    snap = seat.snapshot
    extra_grace = _positive(getattr(snap, "extra_grace_sec", 0.0)) if snap is not None else 0.0
    has_semantic = bool(snap is not None and _positive(getattr(snap, "first_semantic_at", 0.0)))
    if pol is not None:
        pol_idle = (
            _positive(getattr(pol, "inter_semantic_budget_sec", 0.0))
            if has_semantic
            else _positive(getattr(pol, "first_semantic_budget_sec", 0.0))
        )
        idle_limit = max(pol_idle + extra_grace + 30.0, 120.0)
    else:
        idle_limit = max(float(ceiling) + 30.0, 120.0) if ceiling else 930.0
    if ceiling:
        abs_limit = max(float(ceiling) * 2.5, float(ceiling) + 60.0, 120.0)
        idle_limit = min(idle_limit, abs_limit)
    else:
        abs_limit = 0.0
    return idle_limit, abs_limit

def _make_runner(
    seat_id: str, epoch: int, route: _Route, policy: Any, handle: Any, callback: Any
) -> Any:
    runner_type = _symbol("StreamRunner", _STREAM_MODULES)
    values = {
        "attempt_id": uuid4().hex,
        "attempt_epoch": epoch,
        "seat_id": seat_id,
        "provider": route.ref.provider,
        "model": route.ref.model_id,
        "policy": policy,
        "abort_handle": handle,
        "on_state_change": callback,
    }
    aliases = {
        "provider_name": "provider",
        "model_id": "model",
        "deadline_policy": "policy",
        "timeout_policy": "policy",
        "handle": "abort_handle",
        "state_callback": "on_state_change",
    }
    args = []
    kwargs = {}
    params = inspect.signature(runner_type).parameters
    variadic = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    for name, param in params.items():
        if param.kind not in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            continue
        key = name if name in values else aliases.get(name)
        if key not in values:
            if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                if param.default is inspect.Parameter.empty:
                    raise TypeError(f"Unsupported StreamRunner constructor argument: {name}")
                args.append(param.default)
            continue
        value = values.pop(key)
        if param.kind == inspect.Parameter.POSITIONAL_ONLY:
            args.append(value)
        else:
            kwargs[name] = value
    if variadic:
        kwargs.update(values)
    return runner_type(*args, **kwargs)

def _failure(attempt: _Attempt) -> tuple[Any, float | None, bool, bool, bool]:
    classify = _symbol("classify_http_or_exception", _HEALTH_MODULES)
    status = getattr(attempt.snapshot, "status_code", 0) or 0
    code = _state(getattr(attempt.outcome, "error_code", ""))
    if attempt.exception is not None:
        exc = attempt.exception
        response = getattr(exc, "response", None)
        status = getattr(exc, "status_code", None) or getattr(response, "status_code", None) or status
        kind, retry_after = classify(exc, getattr(response, "headers", None))
    elif isinstance(status, int) and status >= 400:
        kind, retry_after = classify(status)
    else:
        kind, retry_after = classify(RuntimeError(code or attempt.error()))

    label = f"{code} {_state(kind)}"
    kind_name = _state(kind)
    auth = status in (401, 403, 402) or kind_name == "AUTH" or any(
        token in label
        for token in ("AUTH", "UNAUTHORIZED", "FORBIDDEN", "INVALID_API_KEY", "PERMISSION_DENIED")
    )
    local = (
        kind_name in ("RATE_LIMIT_MODEL", "STALL_SILENT", "VALIDATION")
        or (kind_name == "SERVER_5XX" and status == 503)
        or (not auth and status not in (413, 429) and any(
            token in label for token in ("MODEL", "CONTEXT", "SEMANTIC", "STALL", "OVERLOAD")
        ) and "ACCOUNT" not in label and "GATEWAY" not in label and "PAYLOAD" not in label)
    )
    shared = (
        kind_name in ("RATE_LIMIT_ACCOUNT", "RATE_LIMIT_GATEWAY", "TRANSPORT")
        or (status in (502, 504))
        or (status == 429 and not local)
    )
    if shared:
        local = False
    ambiguous = not local and (
        bool(getattr(attempt.outcome, "text", ""))
        or _state(getattr(attempt.outcome, "state", None)) in ("CONFIRMED_DROP", "STALLED_SUSPECT")
    )
    return kind, retry_after, auth, local, ambiguous

def _response(route: _Route, attempts: list[_Attempt], text: str) -> Any:
    from providers import ProviderResponse

    outcome = attempts[-1].outcome
    usages = [attempt.outcome.usage or {} for attempt in attempts if attempt.outcome is not None]

    def count(*keys: str) -> int:
        total = 0
        for usage in usages:
            value = next((usage[key] for key in keys if usage.get(key) is not None), 0)
            try:
                total += max(0, int(value))
            except (TypeError, ValueError, OverflowError):
                pass
        return total

    cost = None
    if len(usages) == len(attempts):
        try:
            cost = sum(float(usage.get("cost_usd")) for usage in usages)
        except (TypeError, ValueError, OverflowError):
            pass
    return ProviderResponse(
        text=text,
        model=outcome.model or route.ref.model_id or None,
        provider=outcome.provider or route.ref.provider,
        input_tokens=count("input_tokens", "prompt_tokens"),
        output_tokens=count("output_tokens", "completion_tokens"),
        cost_usd=cost,
    )

class ProviderDispatcher:
    def __init__(self, registry: ProviderRegistry | dict[str, Any], max_workers: int = 16):
        if isinstance(registry, dict):
            wrapped = ProviderRegistry()
            for p_name, p_obj in registry.items():
                wrapped.register(p_name, p_obj)
            registry = wrapped
        self.registry = registry
        self.max_workers = max_workers
        self._active_lock = threading.RLock()
        self._active: dict[str, _Seat] = {}

    def _forget(self, seat: _Seat) -> None:
        with self._active_lock:
            if self._active.get(seat.name) is seat:
                del self._active[seat.name]

    def _get_seat(self, name: str) -> _Seat | None:
        with self._active_lock:
            return self._active.get(name)

    def abort_seat(self, name, reason="manual_abort"):
        seat = self._get_seat(name)
        return seat.stop(reason) if seat is not None else False

    def grant_grace(self, name, seconds=300.0):
        seat = self._get_seat(name)
        seconds = _positive(seconds)
        if seat is None or not seconds:
            return False
        with seat.lock:
            runner = None if seat.stopped.is_set() else seat.runner
        if runner is None:
            return False
        runner.grant_grace(seconds)
        return True

    def abort_all(self, reason="operator_cancelled"):
        with self._active_lock:
            seats = tuple(self._active.values())
        for seat in seats:
            seat.stop(reason)

    def get_active_snapshot(self, name):
        seat = self._get_seat(name)
        if seat is None:
            return None
        with seat.lock:
            return seat.snapshot

    def _route(
        self, name: str, model: str | None, tick: int = 0, *, force: bool = True
    ) -> _Route:
        route_type = _symbol("RouteRef", _HEALTH_MODULES)
        provider = self.registry.get(name)
        default_model = (
            getattr(provider, "model", None)
            or getattr(provider, "model_id", None)
            or getattr(provider, "default_model", None)
        )
        model_id = model or (default_model if isinstance(default_model, str) else "")
        ref = route_type(
            provider=name,
            model_id=model_id,
            base_url=str(getattr(provider, "base_url", "") or ""),
            credential_scope=str(getattr(provider, "credential_scope", "") or ""),
            gateway_cluster=str(getattr(provider, "gateway_cluster", "") or ""),
            max_capability_tick=tick,
        )
        return _Route(ref, (model_id or None) if force else model)

    def _catalog(self, ctx: _Round, names: list[str]) -> list[_Route]:
        resolve = _symbol("resolve_eligible_routes", _ROUTE_MODULES)
        routes = {}
        for candidate in resolve(
            names,
            target_tick=ctx.target,
            hard_floor_tick=ctx.floor,
            required_domains=ctx.domains,
            unknown_fails_closed=True,
        ):
            if candidate.provider in names:
                route = self._route(
                    candidate.provider, candidate.model, candidate.max_capability_tick
                )
                routes.setdefault(route.key, route)
        return list(routes.values())

    @staticmethod
    def _healthy(route: _Route, ctx: _Round) -> bool:
        return ctx.health is None or ctx.health.is_route_eligible(route.ref)

    def _primary(
        self, preferred: _Route, catalog: list[_Route], ctx: _Round
    ) -> tuple[_Route | None, bool]:
        own = [r for r in catalog if r.ref.provider == preferred.ref.provider]
        own.sort(key=lambda route: route.key != preferred.key)
        if not own and ctx.floor <= 2 and (not ctx.domains or ctx.floor <= 1):
            # Keep unrated adapters usable in unconstrained/low-floor profiles,
            # including local/unrated providers when HealthRegistry is active.
            own = [preferred]
        foreign = [r for r in catalog if r.ref.provider != preferred.ref.provider]
        ordered = own + foreign

        def _claim_probe(candidates: list[_Route]) -> _Route | None:
            if not candidates or ctx.health is None or _cancelled(ctx.cancel_event):
                return None
            with ctx.lock:
                if ctx.probe_used:
                    return None
                eligible_cands = [
                    r for r in candidates
                    if r.ref.provider not in ctx.probed_providers
                ]
                if not eligible_cands:
                    return None
                probe = ctx.health.allow_half_open_probe([r.ref for r in eligible_cands])
                if probe is None:
                    return None
                ctx.probe_used = True
                ctx.probed_providers.add(probe.provider)
                for route in eligible_cands:
                    if route.ref == probe:
                        return route
                ctx.health.release_half_open_probe(probe, False)
                return None

        first_healthy_own_idx = next(
            (i for i, r in enumerate(own) if self._healthy(r, ctx)),
            None,
        )
        if first_healthy_own_idx is not None:
            if first_healthy_own_idx > 0:
                probed = _claim_probe(own[:first_healthy_own_idx])
                if probed is not None:
                    return probed, True
            return own[first_healthy_own_idx], False

        first_healthy_foreign = next(
            (r for r in foreign if self._healthy(r, ctx)),
            None,
        )
        if first_healthy_foreign is not None:
            probed = _claim_probe(own)
            if probed is not None:
                return probed, True
            return first_healthy_foreign, False

        probe_pool = ordered if ctx.floor >= 5 else own
        probed = _claim_probe(probe_pool)
        if probed is not None:
            return probed, True
        return None, False

    @staticmethod
    def _policy(route: _Route, provider: Any, ctx: _Round, ceiling: float) -> Any:
        deadline = _symbol("get_deadline_policy", _DEADLINE_MODULES)
        group = getattr(provider, "provider_group", None) or (
            "openrouter" if "openrouter.ai" in route.ref.base_url.lower() else route.ref.provider
        )
        return deadline(
            group, ctx.stage,
            hard_ceiling_sec=ceiling,
            handshake_sec=_HANDSHAKE_SEC,
        )

    def _attempt(
        self, seat: _Seat, ctx: _Round, route: _Route, epoch: int,
        prompt: str, options: dict[str, Any], ceiling: float,
        on_activity: Callable[[], None] | None,
        on_heartbeat: Callable[[], None] | None,
    ) -> _Attempt:
        result = _Attempt()
        handle = None
        wire_at = semantic_at = 0.0
        started = time.monotonic()

        def state_changed(snapshot: Any) -> None:
            nonlocal wire_at, semantic_at
            with seat.lock:
                if seat.stopped.is_set() or seat.epoch != epoch or seat.handle is not handle:
                    return
                result.snapshot = seat.snapshot = snapshot
                wire = snapshot.last_wire_at > wire_at
                semantic = snapshot.last_semantic_at > semantic_at
                if wire or semantic:
                    seat.last_activity_at = time.monotonic()
                wire_at = max(wire_at, snapshot.last_wire_at)
                semantic_at = max(semantic_at, snapshot.last_semantic_at)
            state = _state(snapshot.state)
            _notify(ctx.telemetry, {
                "seat_id": seat.name,
                "provider": route.ref.provider,
                "model": route.ref.model_id,
                "state": state,
                "elapsed_sec": max(0.0, time.monotonic() - (snapshot.started_at or started)),
                "thinking_tokens": snapshot.thinking_tokens_est,
                "output_tokens": snapshot.output_tokens_est,
                "wire_pings_seen": snapshot.wire_pings_seen,
                "next_deadline_at": snapshot.next_deadline_at,
                "attempt_epoch": epoch,
                "reason": getattr(snapshot, "reason", None) or snapshot.finish_reason or state.lower(),
            })
            if wire:
                _notify(on_heartbeat)
            if semantic:
                _notify(on_activity)

        try:
            provider = self.registry.get(route.ref.provider)
            policy = self._policy(route, provider, ctx, ceiling)
            handle = _symbol("AttemptAbortHandle", _STREAM_MODULES)(
                attempt_id=f"{seat.name}:{epoch}:{uuid4().hex[:6]}",
                seat_id=seat.name,
                attempt_epoch=epoch,
            )
            with seat.lock:
                if seat.stopped.is_set() or _cancelled(ctx.cancel_event):
                    return result
                seat.epoch = epoch
                seat.handle = handle
                seat.snapshot = None
                seat.policy = policy
                seat.last_activity_at = time.monotonic()
            runner = _make_runner(seat.name, epoch, route, policy, handle, state_changed)
            with seat.lock:
                if seat.stopped.is_set():
                    return result
                seat.runner = runner

            def stream_factory(*args: Any, **kwargs: Any) -> Any:
                if _cancelled(ctx.cancel_event):
                    seat.stop("operator_cancelled")
                if seat.stopped.is_set() or handle.is_fenced():
                    return iter(())
                call_opts = dict(options)
                if "disable_cache_writes" in call_opts:
                    try:
                        _gs_params = inspect.signature(provider.generate_stream).parameters
                        _gs_vk = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in _gs_params.values())
                        if not (_gs_vk or "disable_cache_writes" in _gs_params):
                            call_opts.pop("disable_cache_writes", None)
                    except (TypeError, ValueError):
                        call_opts.pop("disable_cache_writes", None)
                return provider.generate_stream(
                    prompt, **call_opts, model_override=route.override,
                    abort_handle=handle, timeout_policy=policy,
                )

            # The runner owns semantic deadlines, including the transition
            # from STALLED_SUSPECT to a recoverable terminal outcome.
            result.outcome = runner.execute(stream_factory)
        except Exception as exc:
            result.exception = exc
            _abort(handle, "attempt_exception")
        finally:
            with seat.lock:
                if handle is not None and seat.handle is handle:
                    seat.handle = seat.runner = seat.snapshot = seat.policy = None
        return result

    def _watcher_call(
        self, seat: _Seat, ctx: _Round, route: _Route, prompt: str, handle: Any
    ) -> str:
        with seat.lock:
            if seat.stopped.is_set() or _cancelled(ctx.cancel_event):
                _abort(handle, "operator_cancelled")
                return ""
            seat.watcher_handles[id(handle)] = handle
        try:
            provider = self.registry.get(route.ref.provider)
            policy = self._policy(route, provider, ctx, _PANEL_CEILING_SEC)
            runner = _make_runner(f"{seat.name}:watcher", 1, route, policy, handle, lambda _: None)

            def factory(*args: Any, **kwargs: Any) -> Any:
                if seat.stopped.is_set() or _cancelled(ctx.cancel_event) or handle.is_fenced():
                    return iter(())
                return provider.generate_stream(
                    prompt, model_override=route.override,
                    abort_handle=handle, timeout_policy=policy,
                )

            outcome = runner.execute(factory)
            return "" if _Attempt(outcome=outcome).error() else outcome.text
        except Exception:
            _abort(handle, "watcher_exception")
            raise
        finally:
            with seat.lock:
                seat.watcher_handles.pop(id(handle), None)

    def _panel(
        self, seat: _Seat, ctx: _Round, stalled: _Route, catalog: list[_Route],
        trigger: str, replacement: _Route | None, *, has_draft: bool,
        evidence: dict[str, Any],
    ) -> bool:
        """Return whether to proceed with an already-vetted replacement."""
        if seat.stopped.is_set() or _cancelled(ctx.cancel_event):
            return False
        try:
            from streaming import escalation

            with ctx.lock:
                if not escalation.should_invoke_watcher_panel(
                    trigger,
                    hard_floor_tick=ctx.floor,
                    domains=ctx.domains,
                    has_clean_dead_drop_route=replacement is not None and not has_draft,
                    seat_panels_used=seat.panels_used,
                    round_concurrent_panels=ctx.concurrent_panels,
                ):
                    return replacement is not None
                ctx.concurrent_panels += 1

            try:
                eligible = {
                    route.key: route for route in catalog
                    if route.key != stalled.key and self._healthy(route, ctx)
                }
                pair = escalation.select_watcher_pair(
                    stalled.ref, [route.ref for route in eligible.values()], ctx.health
                )
                if len(pair) != 2 or pair[0].failure_domain() == pair[1].failure_domain():
                    return replacement is not None

                def bind(route: _Route) -> Callable[[str, Any], str]:
                    def call(prompt: str, handle: Any) -> str:
                        return self._watcher_call(seat, ctx, route, prompt, handle)
                    return call

                watchers = [(ref, bind(eligible[(ref.provider, ref.model_id)])) for ref in pair]
                stop = {
                    "action_id": "stop", "action": "RESTART_CLEAN", "route_id": "",
                    "checkpoint_id": "none",
                }
                menu = [stop]
                if replacement is not None:
                    same_fam = replacement.ref.provider.casefold() == stalled.ref.provider.casefold()
                    act_val = "AXE_STEP_DOWN_CONTINUE" if same_fam else "AXE_PEER_CONTINUE"
                    menu.insert(0, {
                        "action_id": "replacement",
                        "action": act_val,
                        "route_id": f"{replacement.ref.provider}:{replacement.ref.model_id}",
                        "checkpoint_id": "cp1" if has_draft else "none",
                    })
                packet = escalation.build_evidence_packet(
                    trigger=trigger, menu_options=menu, stalled_route=stalled.ref,
                    hard_floor_tick=ctx.floor, domains=ctx.domains, evidence=evidence,
                )
                seat.panels_used += 1
                decision = escalation.evaluate_panel(
                    watchers, packet, menu, permit_grace=False,
                    timeout_sec=_PANEL_CEILING_SEC,
                )
                return replacement is not None and decision.action_id != "stop"
            finally:
                with ctx.lock:
                    ctx.concurrent_panels -= 1
        except Exception:
            # A panel is advisory. It cannot override route eligibility,
            # authorize a third attempt, or make an invalid seam publishable.
            return replacement is not None

    def _stream_seat(
        self, seat: _Seat, ctx: _Round, provider: Any, override: str | None,
        prompt: str, options: dict[str, Any], ceiling: float,
        on_activity: Callable[[], None] | None,
        on_heartbeat: Callable[[], None] | None,
    ) -> ProviderResult:
        name = seat.name
        names = [
            candidate for candidate in dict.fromkeys([name, *self.registry.names()])
            if callable(getattr(self.registry.get(candidate), "generate_stream", None))
        ]
        ov_tick = _override_model_tick(name, override) if override else 0
        pinned_max = ov_tick == 6
        target = max(ctx.target, ov_tick)
        floor = max(ctx.floor, 6) if pinned_max else ctx.floor
        if target != ctx.target or floor != ctx.floor:
            from dataclasses import replace
            ctx = replace(ctx, target=target, floor=floor)
        # Regular streaming seats stay within their own provider's catalog.
        # Only a pinned max-tier seat may escalate across providers.
        if not pinned_max:
            names = [name]
        catalog = self._catalog(ctx, names)
        preferred = self._route(name, override, tick=ov_tick, force=False)
        if pinned_max:
            catalog = [
                r for r in catalog
                if r.ref.max_capability_tick >= ctx.floor
            ]
            if any(
                model == override
                for model, _ in _ladder_flagships(name, ctx.domains)
            ):
                catalog = [preferred] + [
                    r for r in catalog if r.key != preferred.key
                ]
        route, probe = self._primary(preferred, catalog, ctx)
        if route is None:
            return ProviderResult(
                provider_name=name,
                error=f"CAPABILITY_EXHAUSTED: no eligible route at floor {ctx.floor} for {name}.",
            )
        probe_claimed_at = time.monotonic()
        probe_token = (
            ctx.health.active_probe_token(route.ref)
            if probe and ctx.health is not None and hasattr(ctx.health, "active_probe_token")
            else None
        )
        if probe and ctx.health is not None and hasattr(ctx.health, "active_probe_token") and probe_token is None:
            probe = False

        if ctx.health is not None and hasattr(ctx.health, "get_input_token_cap"):
            cap = ctx.health.get_input_token_cap(route.ref.provider, route.ref.model_id)
            if cap:
                hist_chars = sum(
                    len(str(m.get("content", "")))
                    for m in (options.get("history_messages") or ())
                    if isinstance(m, dict)
                )
                sys_chars = len(str(options.get("system_prompt") or ""))
                est_tokens = (len(prompt or "") + hist_chars + sys_chars) // 4
                if est_tokens > cap:
                    if probe:
                        cancel_kind = _symbol("FailureKind", _HEALTH_MODULES).CANCEL
                        try:
                            ctx.health.release_half_open_probe(
                                route.ref,
                                False,
                                cancel_kind,
                                attempt_started_at=probe_claimed_at,
                                probe_token=probe_token,
                            )
                        except TypeError:
                            ctx.health.release_half_open_probe(route.ref, False, cancel_kind)
                        probe = False
                    return ProviderResult(
                        provider_name=name,
                        error=(
                            f"PAYLOAD_TOO_LARGE: Prompt (~{est_tokens:,} tok) exceeds "
                            f"{route.ref.provider} input cap ({cap:,} tok) — skipped for this turn."
                        ),
                    )

        original_prompt = attempt_prompt = prompt
        draft = ""
        plan = None
        attempts = []
        initial_error = ""
        reconnected_same = False
        for epoch in range(1, _MAX_ATTEMPTS + 1):
            attempt_ceiling = min(ceiling or _PROBE_CEILING_SEC, _PROBE_CEILING_SEC) if probe else ceiling
            attempt_started_at = time.monotonic()
            kind = retry_after = None
            auth = local = ambiguous = False
            kind_name = ""
            status = 0
            success = False
            try:
                if _cancelled(ctx.cancel_event):
                    seat.stop("operator_cancelled")
                if seat.stopped.is_set():
                    if probe:
                        kind = _symbol("FailureKind", _HEALTH_MODULES).CANCEL
                    return _stop_result(seat)
                attempt = self._attempt(
                    seat, ctx, route, epoch, attempt_prompt, options,
                    attempt_ceiling, on_activity, on_heartbeat,
                )
                attempts.append(attempt)
                if ctx.health is not None and attempt.outcome is not None:
                    hdrs = getattr(attempt.outcome, "response_headers", None)
                    if hdrs and hasattr(ctx.health, "observe_headers"):
                        ctx.health.observe_headers(route.ref, hdrs)
                if _cancelled(ctx.cancel_event):
                    seat.stop("operator_cancelled")
                if seat.stopped.is_set():
                    if probe:
                        kind = _symbol("FailureKind", _HEALTH_MODULES).CANCEL
                    return _stop_result(seat)
                error = attempt.error()
                if not error and attempt.outcome is not None:
                    vis_txt = (attempt.outcome.committed_text or attempt.outcome.text or "").strip()
                    if not vis_txt:
                        error = "Empty output (model produced thoughts or no visible text)"
                success = not error
                if error:
                    kind, retry_after, auth, local, ambiguous = _failure(attempt)
                    kind_name = _state(kind)
                    status = int(getattr(attempt.snapshot, "status_code", 0) or 0)
                    if not status and attempt.exception is not None:
                        resp = getattr(attempt.exception, "response", None)
                        status = int(
                            getattr(attempt.exception, "status_code", None)
                            or getattr(resp, "status_code", None)
                            or 0
                        )
                    if ctx.health is not None:
                        if (
                            kind_name == "PAYLOAD_TOO_LARGE"
                            or kind_name.startswith("RATE_LIMIT")
                            or status in (413, 429)
                        ) and hasattr(ctx.health, "observe_limit_error"):
                            ctx.health.observe_limit_error(route.ref, error, status_code=status)
                        if not probe:
                            try:
                                ctx.health.record_failure(
                                    route.ref,
                                    kind,
                                    retry_after_sec=retry_after,
                                    error=error,
                                    attempt_started_at=attempt_started_at,
                                )
                            except TypeError:
                                ctx.health.record_failure(
                                    route.ref, kind, retry_after_sec=retry_after, error=error
                                )
                elif not probe and ctx.health is not None:
                    ctx.health.record_success(route.ref)
            finally:
                if probe:
                    try:
                        ctx.health.release_half_open_probe(
                            route.ref,
                            success,
                            kind,
                            retry_after_sec=retry_after,
                            attempt_started_at=attempt_started_at,
                            probe_token=probe_token,
                        )
                    except TypeError:
                        ctx.health.release_half_open_probe(
                            route.ref, success, kind, retry_after_sec=retry_after
                        )
                    probe = False

            if success:
                outcome = attempt.outcome
                text = outcome.committed_text or outcome.text
                if plan is not None:
                    from streaming.continuation import detect_stream_restart, validate_and_merge

                    if detect_stream_restart(text[:250], draft, plan):
                        valid, merged, reason = False, "", "replacement restarted the answer"
                    else:
                        valid, merged, reason = validate_and_merge(plan, text)
                    if not valid:
                        self._panel(
                            seat, ctx, route, catalog, "SEAM_FAILURE", None,
                            has_draft=True, evidence={"reason": reason, "attempt_epoch": epoch},
                        )
                        return ProviderResult(provider_name=name, error=f"SEAM_FAILURE: {reason}")
                    text = merged
                return ProviderResult(provider_name=name, response=_response(route, attempts, text))

            if auth or _state(getattr(attempt.outcome, "state", None)) in _STOP_STATES:
                return ProviderResult(provider_name=name, error=error)
            if kind_name == "PAYLOAD_TOO_LARGE":
                return ProviderResult(provider_name=name, error=error)
            if (
                kind_name.startswith("RATE_LIMIT")
                and ctx.health is not None
                and hasattr(ctx.health, "is_tightly_limited")
                and ctx.health.is_tightly_limited(route.ref.provider, route.ref.model_id)
            ):
                return ProviderResult(provider_name=name, error=error)
            if epoch == _MAX_ATTEMPTS:
                prefix = initial_error or error
                return ProviderResult(
                    provider_name=name, error=f"{prefix}; replacement failed: {error}"
                )

            from streaming.continuation import (
                build_checkpoint_plan,
                build_continuation_prompt,
                select_continuation_route,
            )

            initial_error = initial_error or error
            new_draft = getattr(attempt.outcome, "text", "") or ""
            if new_draft.strip():
                draft = new_draft

            # Step 1 of live recovery: 1 bounded reconnect to the SAME model on transient disconnect/stall
            can_reconnect_same = (
                not reconnected_same
                and kind_name in ("TRANSPORT", "STALL_SILENT", "SERVER_5XX")
                and status not in (400, 404, 413, 429)
                and self._healthy(route, ctx)
            )
            if can_reconnect_same:
                reconnected_same = True
                if draft.strip():
                    checkpoint = build_checkpoint_plan(draft)
                    if checkpoint.clean_prefix:
                        plan = checkpoint
                        attempt_prompt = build_continuation_prompt(original_prompt, plan)
                continue

            # Step 2/3: step down one model version in same family (if local/transient), else healthy peer
            step_down_local = local or (
                kind_name in ("TRANSPORT", "STALL_SILENT", "SERVER_5XX") and status != 429
            )
            available = [r for r in catalog if r.key != route.key and self._healthy(r, ctx)]
            candidate = select_continuation_route(
                route.ref.provider, route.ref.model_id, step_down_local,
                list(dict.fromkeys(r.ref.provider for r in available)),
                target_tick=ctx.target, hard_floor_tick=ctx.floor,
                required_domains=ctx.domains, health_registry=ctx.health,
            ) if available else None
            candidate_key = (candidate.provider, candidate.model) if candidate is not None else None
            replacement = next((r for r in available if r.key == candidate_key), None)

            if ambiguous:
                if not self._panel(
                    seat, ctx, route, catalog, "AMBIGUOUS_DROP", replacement,
                    has_draft=bool(draft),
                    evidence={"error": error, "draft_chars": len(draft), "attempt_epoch": epoch},
                ):
                    replacement = None

            if replacement is None or not self._healthy(replacement, ctx):
                return ProviderResult(provider_name=name, error=error)

            if draft.strip():
                checkpoint = build_checkpoint_plan(draft)
                if checkpoint.clean_prefix:
                    plan = checkpoint
                    attempt_prompt = build_continuation_prompt(original_prompt, plan)
            route = replacement

        return ProviderResult(provider_name=name, error=initial_error)

    def _dispatch_one(
        self,
        name: str,
        prompt: str,
        images: list[Any] | None = None,
        *,
        system_prompt: str | None = None,
        history_messages: list[dict[str, str]] | None = None,
        model_override: str | None = None,
        on_activity: Callable[[], None] | None = None,
        on_heartbeat: Callable[[], None] | None = None,
        heartbeat_enabled: bool = True,
        heartbeat_interval_sec: float = 15.0,
        disable_cache_writes: bool = False,
        _seat: _Seat | None = None,
        _round: _Round | None = None,
        _ceiling: float = 0.0,
    ) -> ProviderResult:
        # heartbeat_interval_sec is retained for callers; only real wire
        # activity can produce a heartbeat now.
        seat = _seat if _seat is not None else _Seat(name)
        ctx = _round if _round is not None else _Round()
        if _seat is None:
            with self._active_lock:
                if name in self._active:
                    return ProviderResult(provider_name=name, error="Seat already active.")
                self._active[name] = seat
        try:
            if _cancelled(ctx.cancel_event):
                seat.stop("operator_cancelled")
            if seat.stopped.is_set():
                return _stop_result(seat)
            provider = self.registry.get(name)
            streaming = callable(getattr(provider, "generate_stream", None))
            with seat.lock:
                seat.started_at = time.monotonic()
                seat.last_activity_at = seat.started_at
                seat.legacy = not streaming
            override = _resolve_override(name, provider, model_override)
            options: dict[str, Any] = {
                "images": images,
                "system_prompt": system_prompt or "",
                "history_messages": history_messages,
            }
            if disable_cache_writes:
                options["disable_cache_writes"] = True
            if streaming:
                effective = _strip_duplicate_inline_history(prompt) if history_messages else prompt
                result = self._stream_seat(
                    seat, ctx, provider, override, effective, options, _ceiling,
                    on_activity, on_heartbeat if heartbeat_enabled else None,
                )
            else:
                generate = provider.generate
                kwargs = _legacy_kwargs(generate, {
                    **options, "model_override": override, "on_activity": on_activity,
                })
                effective = _strip_duplicate_inline_history(prompt) if "history_messages" in kwargs else prompt
                if seat.stopped.is_set():
                    return _stop_result(seat)
                response = generate(effective, **kwargs)
                if not seat.stopped.is_set():
                    _notify(on_activity)
                result = ProviderResult(provider_name=name, response=response)
            return _stop_result(seat) if seat.stopped.is_set() else result
        except Exception as exc:
            if seat.stopped.is_set():
                return _stop_result(seat)
            return ProviderResult(provider_name=name, error=str(exc) or type(exc).__name__)
        finally:
            if _seat is None:
                self._forget(seat)

    def dispatch_resilient_single(
        self,
        prompt: str | dict[str, str],
        preferred_providers,
        *,
        domain: str = "coding",
        exclude_providers: list[str] | None = None,
        max_tier: bool = True,
        **kwargs,
    ) -> ProviderResult:
        """Run one background code turn without downgrading tick-6 flagships."""
        from copy import copy
        import waiting_jobs

        if isinstance(preferred_providers, str):
            preferred_sequence = [preferred_providers]
        else:
            preferred_sequence = list(preferred_providers or ())

        configured = list(self.registry.names())
        excluded = {
            str(name or "").strip().casefold()
            for name in (exclude_providers or ())
        }
        excluded.discard("")
        configured = [
            name for name in configured
            if str(name or "").strip().casefold() not in excluded
        ]
        preferred_sequence = [
            name for name in preferred_sequence
            if name in configured
            and str(name).strip().casefold() not in excluded
        ]
        attempt_order = list(dict.fromkeys([*preferred_sequence, *configured]))

        allowed_kwargs = {
            "images", "system_prompt", "history_messages", "per_provider_timeout",
            "provider_ceilings", "straggler_grace_seconds", "heartbeat_enabled",
            "heartbeat_interval_sec", "cancel_event", "stage", "health_registry",
            "on_telemetry", "disable_cache_writes", "on_result",
        }
        unknown = sorted(set(kwargs) - allowed_kwargs)
        if unknown:
            raise TypeError(
                "dispatch_resilient_single() got unexpected keyword arguments: "
                + ", ".join(unknown)
            )
        dispatch_kwargs = {
            key: value for key, value in kwargs.items() if key in allowed_kwargs
        }

        tried: set[str] = set()
        last_failed_name = ""
        last_error = "No eligible providers were available for this request."
        while attempt_order:
            name = attempt_order.pop(0)
            if name in tried:
                continue
            tried.add(name)

            provider_obj = self.registry.get(name)
            is_openrouter = "openrouter.ai" in str(
                getattr(provider_obj, "base_url", "") or ""
            ).lower()

            if max_tier:
                model_overrides = build_max_tier_model_overrides(
                    [name], domain=domain
                )
                model = model_overrides.get(name)
                if not model:
                    continue
            else:
                incoming = kwargs.get("model_overrides")
                model_overrides = dict(incoming) if isinstance(incoming, dict) else {}
                model = model_overrides.get(name)

            standby = waiting_jobs.get_provider_failsafe(name)
            probe_outage_id = None
            if standby is not None:
                if not waiting_jobs.is_recovery_probe_due(name):
                    continue
                probe_outage_id = waiting_jobs.claim_recovery_probe(name)
                if probe_outage_id is None:
                    continue

            single_registry = ProviderRegistry()
            single_registry.register(name, provider_obj)
            local_dispatcher = copy(self)
            local_dispatcher.registry = single_registry

            result = None
            try:
                raw = local_dispatcher.dispatch(
                    prompt=prompt,
                    provider_names=[name],
                    model_overrides={name: model} if model else None,
                    **dispatch_kwargs,
                    target_tick=6 if max_tier else 4,
                    hard_floor_tick=6 if max_tier else 1,
                    required_domains=(domain,) if domain else (),
                )
                result = raw.get(name) if isinstance(raw, dict) else None
            except (NameError, TypeError):
                raise
            except Exception as exc:
                result = ProviderResult(
                    provider_name=name,
                    error=str(exc) or type(exc).__name__,
                )
            finally:
                if probe_outage_id is not None:
                    try:
                        waiting_jobs.release_recovery_probe(
                            name, outage_id=probe_outage_id
                        )
                    except Exception:
                        pass

            if result is None:
                error_text = f"Dispatcher did not return a result for {name}."
            else:
                error_text = result.error or ""
                if result.succeeded:
                    response_text = str(
                        getattr(result.response, "text", "") or ""
                    ).strip()
                    if response_text:
                        if probe_outage_id is not None:
                            try:
                                waiting_jobs.clear_provider_failsafe(
                                    name,
                                    expected_outage_id=probe_outage_id,
                                )
                            except Exception:
                                pass
                        return result
                    error_text = "Empty output (model produced no visible text)."

            if "Cancelled" in error_text or "Seat already active" in error_text:
                if "Cancelled" in error_text:
                    return ProviderResult(
                        provider_name=name,
                        error=error_text or "Cancelled.",
                    )
                continue

            try:
                classification = waiting_jobs.classify_provider_error(
                    name,
                    error_text,
                    status_code=None,
                    is_openrouter=is_openrouter,
                )
            except Exception:
                classification = {
                    "kind": "CODE_ERROR",
                    "reason": error_text or "Provider failed.",
                }

            remaining = [
                p for p in configured if p not in tried and p != name
            ]
            replacement_info = waiting_jobs.select_temp_worker(
                name,
                remaining,
                domain=domain,
                exclude_providers=list(exclude_providers or ()),
                max_tier_only=max_tier,
                is_openrouter=is_openrouter,
                error_kind=classification.get("kind", "CODE_ERROR"),
            )
            replacement = str(
                replacement_info.get("replacement", "") or ""
            ).strip()
            replacement_model = str(
                replacement_info.get("replacement_model", "") or ""
            ).strip()
            billing_url = waiting_jobs.get_provider_billing_url(
                name, is_openrouter=is_openrouter
            )
            try:
                waiting_jobs.mark_provider_failsafe(
                    name,
                    reason=classification.get("reason") or error_text,
                    error_kind=classification.get("kind") or "CODE_ERROR",
                    replacement=replacement,
                    replacement_model=replacement_model,
                    billing_url=billing_url,
                )
            except Exception:
                pass

            last_failed_name = name
            last_error = error_text
            if not replacement:
                break
            attempt_order.insert(0, replacement)

        return ProviderResult(
            provider_name=last_failed_name,
            error=last_error or "All eligible providers failed.",
        )

    def dispatch(
        self,
        prompt: str | dict[str, str],
        provider_names: list[str] | None = None,
        on_result: Callable[[ProviderResult], None] | None = None,
        *,
        images: list[Any] | None = None,
        system_prompt: str | None = None,
        history_messages: list[dict[str, str]] | None = None,
        model_overrides: dict[str, str] | None = None,
        per_provider_timeout: float | None = None,
        provider_ceilings: dict[str, float] | None = None,
        straggler_grace_seconds: float | None = None,
        heartbeat_enabled: bool = True,
        heartbeat_interval_sec: float = 15.0,
        cancel_event: Any = None,
        stage: str = "round1",
        health_registry: HealthRegistry | None = None,
        target_tick: int = 4,
        hard_floor_tick: int = 1,
        required_domains: tuple[str, ...] = (),
        on_telemetry: Callable[[dict[str, Any]], None] | None = None,
        disable_cache_writes: bool = False,
    ) -> dict[str, ProviderResult]:
        names = list(dict.fromkeys(self.registry.names() if provider_names is None else provider_names))
        if not names or _cancelled(cancel_event):
            return {}

        eff_target_tick = int(target_tick)
        if isinstance(model_overrides, dict) and model_overrides:
            for _ov_p, _ov_m in model_overrides.items():
                if _ov_p in names and _ov_m:
                    try:
                        _prov_obj = self.registry.get(_ov_p)
                    except Exception:
                        _prov_obj = None
                    _resolved_m = _resolve_override(_ov_p, _prov_obj, _ov_m) or str(_ov_m)
                    eff_target_tick = max(eff_target_tick, _override_model_tick(_ov_p, _resolved_m))
        ctx = _Round(
            stage, health_registry, eff_target_tick, hard_floor_tick,
            tuple(required_domains), on_telemetry, cancel_event,
        )
        seats: dict[str, _Seat] = {}
        completed: dict[str, ProviderResult] = {}
        busy = []
        watcher_stop = threading.Event()
        watcher = executor = None
        drained = abandoned = False
        grace = _positive(straggler_grace_seconds)
        quorum_target = max(2, (len(names) + 1) // 2)
        quorum_at = None

        def publish(result: ProviderResult) -> None:
            completed[result.provider_name] = result
            if on_result is not None:
                on_result(result)

        def watch_cancel() -> None:
            wait_for_cancel = getattr(cancel_event, "wait", None)
            while not watcher_stop.is_set():
                if _cancelled(cancel_event):
                    for s in tuple(seats.values()):
                        s.stop("operator_cancelled")
                    return
                if callable(wait_for_cancel):
                    wait_for_cancel(_POLL_SEC)
                else:
                    watcher_stop.wait(_POLL_SEC)

        try:
            with self._active_lock:
                for name in names:
                    if name in self._active:
                        busy.append(name)
                    else:
                        self._active[name] = seats[name] = _Seat(name)
            if seats and callable(getattr(cancel_event, "is_set", None)):
                watcher = threading.Thread(
                    target=watch_cancel, name="FairybreadDispatchCancellation", daemon=True
                )
                watcher.start()
            for name in busy:
                publish(ProviderResult(provider_name=name, error="Seat already active."))
            if not seats:
                drained = True
                return completed

            executor = ThreadPoolExecutor(max_workers=min(self.max_workers, len(seats)))
            default_ceiling = _positive(per_provider_timeout)
            ceilings = {
                name: _positive((provider_ceilings or {}).get(name)) or default_ceiling
                for name in seats
            }
            fallback_prompt = next(iter(prompt.values()), "") if isinstance(prompt, dict) else prompt
            futures = {}
            for name, seat in seats.items():
                seat_prompt = prompt.get(name, fallback_prompt) if isinstance(prompt, dict) else prompt
                future = executor.submit(
                    self._dispatch_one,
                    name, seat_prompt,
                    images, system_prompt=system_prompt, history_messages=history_messages,
                    model_override=(model_overrides or {}).get(name),
                    heartbeat_enabled=heartbeat_enabled, heartbeat_interval_sec=heartbeat_interval_sec,
                    disable_cache_writes=disable_cache_writes,
                    _seat=seat, _round=ctx, _ceiling=ceilings[name],
                )
                futures[future] = seat

            pending = set(futures)
            while pending:
                if _cancelled(cancel_event):
                    for s in tuple(seats.values()):
                        s.stop("operator_cancelled")
                done, pending = wait(pending, timeout=_POLL_SEC, return_when=FIRST_COMPLETED)
                if _cancelled(cancel_event):
                    for s in tuple(seats.values()):
                        s.stop("operator_cancelled")

                for future in done:
                    seat = futures[future]
                    self._forget(seat)
                    publish(_stop_result(seat) if seat.stopped.is_set() else future.result())

                now = time.monotonic()
                if (
                    grace and quorum_at is None and len(names) >= 3
                    and len(completed) >= quorum_target
                    and sum(result.succeeded for result in completed.values()) >= 2
                ):
                    quorum_at = now

                for future in tuple(pending):
                    seat = futures[future]
                    with seat.lock:
                        ceiling = ceilings[seat.name]
                        last_act = seat.last_activity_at or seat.started_at
                        legacy_expired = (
                            seat.legacy and seat.started_at and ceiling
                            and now - seat.started_at >= ceiling
                        )
                        streaming_idle_limit, streaming_abs_limit = _streaming_dead_socket_limits(seat, ceiling)
                        streaming_expired = (
                            (not seat.legacy)
                            and seat.started_at
                            and (
                                (last_act and now - last_act >= streaming_idle_limit)
                                or (streaming_abs_limit > 0.0 and now - seat.started_at >= streaming_abs_limit)
                            )
                        )
                    if legacy_expired:
                        seat.stop("timeout")
                    elif streaming_expired:
                        seat.stop("streaming_dead_socket_timeout")
                    elif quorum_at is not None and now - quorum_at >= grace:
                        # Atomically recheck the stall: a resumed, connecting,
                        # or silently thinking seat is never a grace cutoff.
                        seat.stop("straggler cutoff", stalled_before=now - grace)
                    if seat.stopped.is_set():
                        pending.remove(future)
                        future.cancel()
                        abandoned = abandoned or not future.done()
                        self._forget(seat)
                        publish(_stop_result(seat))

            drained = True
            return completed
        finally:
            watcher_stop.set()
            if not drained:
                for seat in seats.values():
                    seat.stop("dispatch_closed")
            if executor is not None:
                executor.shutdown(wait=drained and not abandoned, cancel_futures=True)
            for seat in seats.values():
                self._forget(seat)
            if watcher is not None and watcher.ident is not None:
                watcher.join(timeout=2 * _POLL_SEC)
