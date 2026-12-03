"""Stage 4 fault replays against the real streaming and routing code.

Run with Python 3.13: python -m unittest -v test_streaming_resilience

Only the provider responses and loopback HTTP peers are faked. The request
does not specify every constructor, event field, registry shape, or watcher
JSON field. The fixture bindings below make those assumptions explicit.
A binding mismatch is a test error, not a skip or a passing replay.
"""

from __future__ import annotations

import ast
import inspect
import json
import queue
import threading
import time
import unittest
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from unittest.mock import patch

import streaming
from dispatcher import ProviderDispatcher
from openai_provider import OpenAIProvider
from providers import AIProvider
from synthesizer import PalaceSynthesizer

def _export(name, *modules):
    for path in modules:
        try:
            module = import_module(path)
        except ModuleNotFoundError as exc:
            if exc.name != path and not path.startswith(f"{exc.name}."):
                raise
            continue
        if hasattr(module, name):
            return getattr(module, name)
    raise ImportError(f"Fixture binding: cannot find {name} in {modules}")

def _bind(fn, fields):
    """Bind known fixture values; never catch errors thrown by production code."""
    args, kwargs = [], {}
    for p in inspect.signature(fn).parameters.values():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        if p.name not in fields and p.default is p.empty:
            raise TypeError(f"Fixture binding: {fn!r} requires {p.name!r}")
        if p.kind == p.POSITIONAL_ONLY:
            args.append(fields[p.name] if p.name in fields else p.default)
        elif p.name in fields:
            kwargs[p.name] = fields[p.name]
    return fn(*args, **kwargs)

def _name(value):
    return str(getattr(value, "name", value)).rsplit(".", 1)[-1].upper()

def _member(enum, *names):
    for name in names:
        if hasattr(enum, name):
            return getattr(enum, name)
    raise AttributeError(f"Fixture binding: {enum!r} has none of {names}")

AttemptAbortHandle = streaming.AttemptAbortHandle
DeadlinePolicy = streaming.DeadlinePolicy
LivenessState = streaming.LivenessState
StreamRunner = streaming.StreamRunner
get_deadline_policy = streaming.get_deadline_policy
LivenessStateMachine = _export(
    "LivenessStateMachine", "streaming", "streaming.state", "streaming.liveness"
)
StreamEvent = _export("StreamEvent", "streaming", "streaming.events")
StreamEventKind = _export(
    "StreamEventKind", "streaming", "streaming.events"
)
make_http_client = _export(
    "create_monitored_httpx_client", "streaming", "streaming.transport"
)
HealthRegistry = _export(
    "HealthRegistry", "streaming", "streaming.health", "health"
)
FailureKind = _export("FailureKind", "streaming", "streaming.health", "health")
RouteRef = _export("RouteRef", "streaming", "streaming.health", "health")
get_step_down_route = _export(
    "get_step_down_route", "palace_config", "streaming", "streaming.routing", "routes"
)
resolve_eligible_routes = _export(
    "resolve_eligible_routes", "palace_config", "streaming", "streaming.routing", "routes"
)
build_checkpoint_plan = _export(
    "build_checkpoint_plan", "continuation", "streaming.continuation"
)
detect_stream_restart = _export(
    "detect_stream_restart", "continuation", "streaming.continuation"
)
scrub_macro_loops = _export(
    "scrub_macro_loops", "continuation", "streaming.continuation"
)
validate_and_merge = _export(
    "validate_and_merge", "continuation", "streaming.continuation"
)
should_invoke_watcher_panel = _export(
    "should_invoke_watcher_panel", "escalation", "streaming.escalation"
)
select_watcher_pair = _export(
    "select_watcher_pair", "escalation", "streaming.escalation"
)
build_evidence_packet = _export(
    "build_evidence_packet", "escalation", "streaming.escalation"
)
evaluate_panel = _export("evaluate_panel", "escalation", "streaming.escalation")

SOL = "gpt-6.2-sol"
TERRA = "gpt-6.1-terra"
DOMAINS = ("coding", "architecture")
PARTIAL = "The stream ended before this draft was ready."
LATE = "This answer arrived after the stop."
REPLAY_POLICY = DeadlinePolicy(
    connect_timeout_sec=1.0,
    write_idle_timeout_sec=1.0,
    header_timeout_sec=1.0,
    wire_silence_suspect_sec=2.0,
    first_semantic_budget_sec=2.0,
    inter_semantic_budget_sec=2.0,
    stall_grace_sec=0.5,
    hard_ceiling_sec=3.0,
)

EVENT_NAMES = {
    "START": ("START", "ATTEMPT_START"),
    "HEADERS": ("HEADERS_RECEIVED", "HEADERS", "RESPONSE_HEADERS"),
    "PING": ("WIRE_ACTIVITY", "PING_OR_COMMENT", "WIRE_PING", "PING"),
    "TEXT": ("OUTPUT_DELTA", "TEXT_DELTA", "CONTENT_DELTA"),
    "THINKING_DELTA": ("THINKING_DELTA", "REASONING_DELTA"),
    "DONE": ("DONE",),
}

def _attempt_fields(handle, policy, *, started_at, model=SOL):
    return {
        "attempt_id": getattr(handle, "attempt_id", "fault-replay"),
        "attempt_epoch": getattr(handle, "attempt_epoch", 1),
        "epoch": getattr(handle, "attempt_epoch", 1),
        "seat_id": "replay",
        "provider": "openai",
        "provider_name": "openai",
        "model": model,
        "model_id": model,
        "abort_handle": handle,
        "handle": handle,
        "policy": policy,
        "deadline_policy": policy,
        "timeout_policy": policy,
        "started_at": started_at,
        "now": started_at,
    }

def _handle(label):
    return _bind(AttemptAbortHandle, {
        "attempt_id": label, "attempt_epoch": 1, "epoch": 1, "seat_id": "replay",
    })

def _event(kind, handle, *, at=None, text="", status=0, finish=""):
    at = time.monotonic() if at is None else at
    return _bind(StreamEvent, {
        **_attempt_fields(handle, REPLAY_POLICY, started_at=at),
        "kind": _member(StreamEventKind, *EVENT_NAMES[kind]),
        "at": at,
        "timestamp": at,
        "ts": at,
        "text": text,
        "delta": text,
        "status_code": status,
        "finish_reason": finish,
    })

def _deliver(machine, event, at):
    for name in ("transition", "on_event", "handle_event", "apply_event", "process_event"):
        fn = getattr(machine, name, None)
        if callable(fn):
            return _bind(fn, {"event": event, "ev": event, "now": at, "at": at})
    raise AttributeError("Fixture binding: no state-machine event receiver")

def _snapshot(machine):
    snapshot = machine.snapshot
    return snapshot() if callable(snapshot) else snapshot

def _machine(policy, label, t0):
    handle = _handle(label)
    machine = _bind(
        LivenessStateMachine, _attempt_fields(handle, policy, started_at=t0)
    )
    if any(hasattr(StreamEventKind, name) for name in EVENT_NAMES["START"]):
        _deliver(machine, _event("START", handle, at=t0), t0)
    return machine, handle

def _runner(handle, policy=REPLAY_POLICY):
    return _bind(
        StreamRunner,
        _attempt_fields(handle, policy, started_at=time.monotonic()),
    )

def _route(provider, model, tick=6, *, domain=None):
    domain = domain or provider
    return RouteRef(
        provider=provider,
        model_id=model,
        base_url=f"https://{domain}.example.invalid/v1",
        credential_scope=f"{domain}-account",
        gateway_cluster=f"{domain}-gateway",
        max_capability_tick=tick,
    )

def _http_client(handle, on_wire_bytes, policy):
    return _bind(make_http_client, {
        **_attempt_fields(handle, policy, started_at=time.monotonic()),
        "on_wire_bytes": on_wire_bytes,
        "on_headers": lambda *args, **kwargs: None,
        "connect_timeout": policy.connect_timeout_sec,
        "connect_timeout_sec": policy.connect_timeout_sec,
        "write_timeout": policy.write_idle_timeout_sec,
        "trust_env": False,
    })

@contextmanager
def _http_peer(respond):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.do_GET()

        def do_GET(self):
            try:
                respond(self)
            except (BrokenPipeError, ConnectionResetError):
                # Expected if the client closes the connection during cancel.
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(0.2)

def _sse_headers(handler):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.close_connection = True

class _Job:
    """Bound a real blocking call and surface its original exception."""

    def __init__(self, fn):
        self._results = queue.Queue(maxsize=1)

        def work():
            try:
                self._results.put((True, fn()))
            except BaseException as exc:
                self._results.put((False, exc))

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def result(self, timeout=0.7):
        try:
            ok, value = self._results.get(timeout=max(0.0, timeout))
        except queue.Empty:
            raise AssertionError("Background call did not finish within its budget") from None
        if not ok:
            raise value
        return value

class _ReplayProvider(AIProvider):
    """Fake I/O only; the caller still owns retries, publication and routing."""

    def __init__(self, route, replay, calls):
        self.route = route
        self.name = self.provider_name = route.provider
        self.provider = route.provider
        self.model = self.model_id = self.default_model = route.model_id
        self.base_url = route.base_url
        self.api_key = "fault-replay-not-a-real-key"
        self.credential_scope = route.credential_scope
        self.gateway_cluster = route.gateway_cluster
        self._replay = replay
        self._calls = calls

    def generate(self, *_args, **_kwargs):
        raise AssertionError("Fault replay unexpectedly used non-streaming generation")

    def generate_stream(
        self, prompt, *, images=None, system_prompt="", history_messages=None,
        model_override=None, abort_handle=None, timeout_policy=None,
    ):
        model = model_override or self.model
        self._calls.append((self.name, model, prompt))
        yield from self._replay(model, prompt, abort_handle)

def _dispatch(dispatcher, provider, **kwargs):
    # The dispatch signature in the request elides the positional arguments
    # and the seat schema. This fixture uses a seat -> provider-name mapping.
    seats = {"replay": provider}
    published = kwargs.pop("published", [])
    publish = lambda *args, **named: published.append((args, named))
    return _bind(dispatcher.dispatch, {
        "prompt": "Write a short design note.",
        "seat_assignments": seats,
        "assignments": seats,
        "seats": seats,
        "provider_names": [provider],
        "providers": [provider],
        "stage": "round1",
        "on_result": publish,
        "on_response": publish,
        **kwargs,
    })

def _seat_result(result):
    if isinstance(result, Mapping):
        return result.get("replay") or result.get("openai") or next(iter(result.values()), None)
    return result

def _error_code(result):
    return getattr(result, "error_code", "") or getattr(result, "error", "")

def _python_source(merged):
    fence = [i for i, line in enumerate(merged.splitlines())
             if line.strip().startswith("```")]
    if len(fence) != 2:
        raise AssertionError(f"Expected one balanced code fence; got {fence!r}")
    lines = merged.splitlines()
    if lines[fence[0]].strip() != "```python" or lines[fence[1]].strip() != "```":
        raise AssertionError("Expected a Python opener and a bare closing fence")
    return "\n".join(lines[fence[0] + 1:fence[1]])

def _draft():
    lines = ["class ReplayLedger:"]
    for i in range(44):
        lines.extend([
            f"    def snapshot_batch_{i:02d}(self, seed):",
            f"        batch_{i:02d} = seed + {i}",
            f"        return batch_{i:02d}",
            "",
        ])
    lines.extend([
        "    def finalize(self, readings):",
        "        normalized_readings = tuple(readings)",
        "        final_replay_total = sum(normalized_readings)",
    ])
    assert len(lines) == 180
    # The completed file has 300 lines. The cut is inside finalize(), at
    # a complete statement, so the test does not assume half-line retention.
    rest = ["        return final_replay_total"]
    rest.extend(f"    revision_marker_{i:03d} = {i}" for i in range(119))
    assert len(lines + rest) == 300
    return "```python\n" + "\n".join(lines), "\n" + "\n".join(rest) + "\n```"

def _resume_from_anchor(draft, plan, suffix):
    anchor = plan.verbatim_anchor
    if not anchor:
        raise AssertionError("Checkpoint did not supply a verbatim anchor")
    end = draft.rindex(anchor) + len(anchor)
    return anchor + draft[end:] + suffix

class StreamingResilienceTests(unittest.TestCase):
    def test_01_12m_silent_thinking_preserved(self):
        t0 = 1000.0
        for stage in ("round1", "synthesis"):
            with self.subTest(stage=stage):
                policy = get_deadline_policy("frontier_reasoning", stage)
                machine, handle = _machine(policy, f"silent-{stage}", t0)
                for kind, offset, fields in (
                    ("HEADERS", 2, {"status": 200}),
                    ("THINKING_DELTA", 721, {"text": "Still working through the design."}),
                    ("DONE", 722, {"finish": "stop"}),
                ):
                    at = t0 + offset
                    _deliver(machine, _event(kind, handle, at=at, **fields), at)
                    if kind == "HEADERS":
                        for tick in (95, 720):
                            machine.evaluate_timers(t0 + tick)
                            self.assertEqual(
                                _snapshot(machine).state, LivenessState.STALLED_SUSPECT
                            )
                            self.assertFalse(handle.is_fenced())
                    elif kind == "THINKING_DELTA":
                        self.assertEqual(
                            _snapshot(machine).state, LivenessState.THINKING_STREAMING
                        )
                self.assertEqual(_snapshot(machine).state, LivenessState.COMPLETED)

    def test_02_endless_proxy_ping_comments(self):
        policy = replace(
            REPLAY_POLICY, wire_silence_suspect_sec=0.3,
            first_semantic_budget_sec=0.6, hard_ceiling_sec=5.0,
        )
        t0 = 2000.0
        machine, handle = _machine(policy, "proxy-pings", t0)
        header_at = t0 + 0.01
        _deliver(machine, _event("HEADERS", handle, at=header_at, status=200), header_at)

        comments = b": keep-alive\n\n" * 6
        observed = []

        def on_wire(*args, **kwargs):
            observed.append((args, kwargs))

        def respond(handler):
            _sse_headers(handler)
            handler.wfile.write(comments)
            handler.wfile.flush()

        def read(url):
            with _http_client(handle, on_wire, policy) as client:
                with client.stream("GET", url) as response:
                    self.assertEqual(response.status_code, 200)
                    payload = b"".join(response.iter_raw())
                    # Check while the response is alive, not via a callback
                    # that might fire only when the client is closed.
                    self.assertTrue(observed, "Transport did not report the SSE body")
                    return payload

        with _http_peer(respond) as url:
            payload = _Job(lambda: read(url)).result()

        self.assertEqual(payload, comments)
        # Replay the actual received comments on a virtual clock. The last
        # ping is recent enough that wire silence cannot explain the stall.
        for index, line in enumerate(payload.split(b"\n\n")[:-1], start=1):
            self.assertTrue(line.startswith(b":"))
            at = t0 + index * 0.1
            _deliver(machine, _event("PING", handle, at=at), at)
            if index < 6:
                machine.evaluate_timers(at)
                self.assertNotEqual(_snapshot(machine).state, LivenessState.STALLED_SUSPECT)

        machine.evaluate_timers(t0 + 0.66)
        snap = _snapshot(machine)
        self.assertGreater(snap.wire_pings_seen, 0)
        self.assertGreater(snap.last_wire_at, t0 + 0.5)
        self.assertEqual(snap.last_semantic_at, 0.0)
        self.assertIn(snap.state, (LivenessState.STALLED_SUSPECT, LivenessState.CONFIRMED_DROP))

    def test_03_blackholed_tcp_and_truncated_eof(self):
        request_seen = threading.Event()

        def respond(handler):
            request_seen.set()
            _sse_headers(handler)
            chunk = {
                "id": "chatcmpl-replay", "object": "chat.completion.chunk",
                "created": 1, "model": SOL,
                "choices": [{"index": 0, "delta": {"content": PARTIAL},
                             "finish_reason": None}],
            }
            handler.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
            handler.wfile.flush()
            # Close-delimited HTTP body: legal HTTP EOF, but an incomplete
            # application stream. No [DONE] and no semantic finish reason.

        with _http_peer(respond) as url:
            handle = _handle("truncated-eof")
            # The OpenAI fixture assumes its base URL is constructor-configurable.
            provider = _bind(OpenAIProvider, {
                "api_key": "fault-replay-not-a-real-key",
                "base_url": url + "/v1",
                "model": SOL, "model_id": SOL, "default_model": SOL,
                "max_retries": 0,
            })
            self.assertIn("base_url", inspect.signature(OpenAIProvider).parameters)
            runner = _runner(handle)

            def factory(*_args, **_kwargs):
                yield from provider.generate_stream(
                    "Return a short sentence.", model_override=SOL,
                    abort_handle=handle, timeout_policy=REPLAY_POLICY,
                )

            outcome = _Job(lambda: runner.execute(
                factory, poll_interval=0.01, join_on_abort_sec=0.05,
            )).result(0.85)

        self.assertTrue(request_seen.is_set(), "Provider never reached the loopback peer")
        self.assertIn(PARTIAL, outcome.raw_text)
        self.assertEqual(outcome.state, LivenessState.CONFIRMED_DROP)
        self.assertEqual(outcome.error_code, "eof_truncated")
        self.assertEqual(outcome.committed_text, "")

    def test_04_account_429_vs_model_429_routing(self):
        sol = _route("openai", SOL)
        terra = _route("openai", TERRA, 5)
        peer = _route("gemini", "gemini-frontier")
        self.assertEqual(sol.failure_domain(), terra.failure_domain())
        self.assertNotEqual(sol.failure_domain(), peer.failure_domain())

        for kind, expected in (
            (FailureKind.RATE_LIMIT_ACCOUNT, peer),
            (FailureKind.RATE_LIMIT_MODEL, terra),
        ):
            with self.subTest(kind=kind):
                health = HealthRegistry()
                health.record_failure(sol, kind, retry_after_sec=60.0)
                self.assertFalse(health.is_route_eligible(sol))
                self.assertTrue(health.is_route_eligible(peer))
                self.assertEqual(health.is_route_eligible(terra), expected == terra)
                ordered = [r for r in (sol, terra, peer) if health.is_route_eligible(r)]
                self.assertEqual(ordered[0], expected)

        step = get_step_down_route("openai", SOL, hard_floor_tick=5)
        self.assertIsNotNone(step)
        self.assertEqual((step.provider, step.model), ("openai", TERRA))

    def test_05_180_of_300_python_fence_continuation_and_ast(self):
        draft, suffix = _draft()
        plan = build_checkpoint_plan(draft)
        self.assertEqual(_name(plan.mode), "IN_FENCE_SPLICE")
        self.assertEqual(plan.open_fence_lang, "python")
        self.assertIn("class ReplayLedger:", plan.clean_prefix)
        self.assertTrue(plan.verbatim_anchor)
        self.assertEqual(draft[-2000:].count(plan.verbatim_anchor), 1)

        continuation = _resume_from_anchor(draft, plan, suffix)
        ok, merged, reason = validate_and_merge(plan, continuation)
        self.assertTrue(ok, reason)
        self.assertEqual(merged.count(plan.verbatim_anchor), 1)
        self.assertEqual(
            ast.dump(ast.parse(_python_source(merged))),
            ast.dump(ast.parse(_python_source(draft + suffix))),
        )

        broken = _resume_from_anchor(draft, plan, "\n        def invalid(:\n```")
        ok, _, _ = validate_and_merge(plan, broken)
        self.assertFalse(ok, "Matching the anchor must not excuse invalid Python")

    def test_06_first_250_char_restart_detector(self):
        draft, suffix = _draft()
        plan = build_checkpoint_plan(draft)
        clean = _resume_from_anchor(draft, plan, suffix)
        self.assertNotEqual(clean[:250], draft[:250])
        self.assertTrue(detect_stream_restart(draft[:250], draft, plan))
        self.assertFalse(detect_stream_restart(clean[:250], draft, plan))

    def test_07_3500_char_macro_loop_scrub(self):
        boilerplate = "def optional_left():\n    return None\n\n"
        boilerplate += "def optional_right():\n    return None\n\n"
        prefix = "# Replay ledger — unique entries\n\n" + boilerplate + "".join(
            f"Record {i:03d}: snapshot {i * 7919 + 17:09d} has been reviewed.\n\n"
            for i in range(68)
        )
        block = (
            "The checkpoint is ready for review.\n"
            "Compare the recorded total with the archived ledger before publishing.\n"
            "Any difference should be explained in the handover notes.\n\n"
        )
        gap = "".join(
            f"Supplement {i:03d}: review item {i * 48611 + 23:09d} is closed.\n\n"
            for i in range(31)
        )
        expected = prefix + block + gap
        draft = expected + block + "This line should not survive the replay.\n"
        self.assertGreater(len(prefix), 3500)
        self.assertNotIn(block, draft[-1500:][:-(len(block) + 42)])
        self.assertGreater(len(gap), 1500)

        clean, cut = scrub_macro_loops(draft, min_block_chars=120)
        self.assertEqual(cut, len(expected.encode("utf-8")))
        self.assertEqual(clean.rstrip(), expected.rstrip())
        self.assertEqual(clean.count("    return None\n"), 2)

        clean, cut = scrub_macro_loops(boilerplate, min_block_chars=120)
        self.assertIsNone(cut)
        self.assertEqual(clean, boilerplate)

    def test_08_watcher_panel_policies_and_anti_storm(self):
        common = dict(
            hard_floor_tick=5, domains=DOMAINS, seat_panels_used=0,
            round_concurrent_panels=0, has_clean_dead_drop_route=False,
        )
        self.assertFalse(should_invoke_watcher_panel(
            "DEAD_DROP", **(common | {"has_clean_dead_drop_route": True}),
        ))
        # Positive control: both cap checks must exercise an otherwise
        # eligible trigger, rather than pass because of a misspelled trigger.
        trigger = "STALLED_SUSPECT"
        self.assertTrue(should_invoke_watcher_panel(trigger, **common))
        for cap in ("seat_panels_used", "round_concurrent_panels"):
            with self.subTest(cap=cap):
                self.assertFalse(should_invoke_watcher_panel(trigger, **(common | {cap: 1})))

        stalled = _route("openai", SOL)
        pair = select_watcher_pair(stalled, [
            _route("groq", "low-tick", 4),
            _route("shared", "same-gateway", domain="openai"),
            _route("gemini", "gemini-frontier"),
            _route("deepseek", "deepseek-frontier"),
        ], HealthRegistry())
        self.assertEqual(len(pair), 2)
        self.assertEqual({r.provider for r in pair}, {"gemini", "deepseek"})
        self.assertEqual(len({r.failure_domain() for r in pair}), 2)

        # Watcher fixture assumes JSON votes keyed by action_id and grace_seconds.
        # The options are deliberately ordered opposite to fallback priority.
        menu = [
            {"id": "restart", "action_id": "restart", "action": "RESTART_CLEAN", "route_id": ""},
            {"id": "peer", "action_id": "peer", "action": "AXE_PEER_CONTINUE", "route_id": "gemini"},
            {"id": "step", "action_id": "step", "action": "AXE_STEP_DOWN_CONTINUE", "route_id": TERRA},
            {"id": "wait", "action_id": "wait", "action": "WAIT_GRACE", "route_id": ""},
        ]

        def packet(options):
            return build_evidence_packet(
                trigger=trigger, menu_options=options, stalled_route=stalled,
                hard_floor_tick=5, domains=DOMAINS,
            )

        def vote(option, grace=0):
            def respond(_prompt, _handle):
                return json.dumps({
                    "action": option["action"], "action_id": option["action_id"],
                    "route_id": option["route_id"], "grace_seconds": grace,
                    "reason_code": "fault_replay_vote",
                })
            return respond

        unanimous = evaluate_panel(
            [(route, vote(menu[2])) for route in pair], packet(menu), menu,
            timeout_sec=0.15,
        )
        self.assertEqual(len(unanimous.votes), 2)
        self.assertEqual(_name(unanimous.chosen_action), "AXE_STEP_DOWN_CONTINUE")
        self.assertEqual(unanimous.action_id, "step")

        split_watchers = [(pair[0], vote(menu[3], 120)), (pair[1], vote(menu[2]))]
        split = evaluate_panel(split_watchers, packet(menu), menu, timeout_sec=0.15)
        self.assertEqual(len(split.votes), 2)
        self.assertEqual(_name(split.chosen_action), "WAIT_GRACE")
        self.assertGreater(split.grace_seconds, 0)
        self.assertLessEqual(split.grace_seconds, 120)

        after_grace = evaluate_panel(
            split_watchers, packet(menu), menu, permit_grace=False, timeout_sec=0.15,
        )
        self.assertNotEqual(_name(after_grace.chosen_action), "WAIT_GRACE")
        self.assertEqual(after_grace.grace_seconds, 0)

        for options, expected in (
            (menu, "AXE_STEP_DOWN_CONTINUE"),
            ([menu[0], menu[1], menu[3]], "AXE_PEER_CONTINUE"),
            ([menu[0], menu[3]], "RESTART_CLEAN"),
        ):
            with self.subTest(fallback=expected):
                release = threading.Event()

                def no_vote(_prompt, _handle):
                    release.wait(0.6)
                    return ""

                evidence = packet(options)
                start = time.monotonic()
                try:
                    decision = _Job(lambda: evaluate_panel(
                        [(route, no_vote) for route in pair], evidence, options,
                        timeout_sec=0.04,
                    )).result(0.49)
                    self.assertLess(time.monotonic() - start, 0.5)
                    self.assertFalse(any(v.valid for v in decision.votes))
                    self.assertEqual(_name(decision.chosen_action), expected)
                finally:
                    release.set()

        started, release = threading.Event(), threading.Event()
        watcher_handles = []

        def waiting_watcher(_prompt, handle):
            watcher_handles.append(handle)
            started.set()
            release.wait(0.6)
            return ""

        try:
            resumed = _Job(lambda: evaluate_panel(
                [(route, waiting_watcher) for route in pair], packet(menu), menu,
                timeout_sec=0.35, primary_resumed_fn=started.is_set,
                live_resume_aborts_used=0, max_live_resume_aborts=2,
            )).result(0.5)
            self.assertTrue(started.is_set())
            self.assertTrue(resumed.aborted_by_live_resume)
            self.assertTrue(all(handle.is_fenced() for handle in watcher_handles))
        finally:
            release.set()

    def test_09_stop_racing_done_epoch_fencing(self):
        handle = _handle("stop-race")
        runner = _runner(handle)
        parked, release, offered_done = (threading.Event() for _ in range(3))

        def stream(*_args, **_kwargs):
            yield _event("HEADERS", handle, status=200)
            yield _event("TEXT", handle, text=PARTIAL)
            parked.set()
            if release.wait(0.7):
                # Do not check the fence here. The runner must reject the
                # terminal event from a stopped attempt even if I/O offers it.
                offered_done.set()
                yield _event("DONE", handle, finish="stop")

        job = _Job(lambda: runner.execute(
            stream, poll_interval=0.01, join_on_abort_sec=0.1,
        ))
        try:
            self.assertTrue(parked.wait(0.4))
            _Job(lambda: handle.abort("stop")).result(0.2)
            self.assertTrue(handle.is_fenced())
            contender = _Job(lambda: handle.abort("second abort"))
            release.set()
            contender.result(0.2)
            self.assertTrue(offered_done.wait(0.2))
            outcome = job.result(0.4)
            self.assertEqual(handle.abort_reason, "stop")
            self.assertEqual(outcome.state, LivenessState.CANCELLED)
            self.assertEqual(outcome.committed_text, "")
        finally:
            release.set()

        cancel, parked, release, offered_done = (threading.Event() for _ in range(4))
        calls, published = [], []

        def late_answer(_model, _prompt, attempt):
            yield _event("HEADERS", attempt, status=200)
            parked.set()
            if release.wait(0.7):
                offered_done.set()
                yield _event("TEXT", attempt, text=LATE)
                yield _event("DONE", attempt, finish="stop")

        fake = _ReplayProvider(_route("openai", SOL), late_answer, calls)
        dispatcher = ProviderDispatcher({"openai": fake})
        job = _Job(lambda: _dispatch(
            dispatcher, "openai", cancel_event=cancel,
            target_tick=6, hard_floor_tick=5, required_domains=DOMAINS,
            published=published,
        ))
        try:
            self.assertTrue(parked.wait(0.4), "Dispatch must reach an in-flight attempt")
            cancel.set()
            release.set()
            result = _seat_result(job.result(0.7))
            self.assertTrue(offered_done.wait(0.2))
            self.assertIsNone(getattr(result, "response", None))
            self.assertNotIn(LATE, repr(result))
            self.assertNotIn(LATE, repr(published))
        finally:
            cancel.set()
            release.set()

    def test_10_pre_header_hang_abort_fast(self):
        request_seen, release, request_exited = (threading.Event() for _ in range(3))
        handle = _handle("pre-header")
        policy = replace(
            REPLAY_POLICY, header_timeout_sec=5.0, hard_ceiling_sec=6.0,
        )
        runner = _runner(handle, policy)

        def respond(handler):
            request_seen.set()
            if release.wait(5.0):
                # Cleanup closes the peer without sending headers.
                return
            _sse_headers(handler)

        with _http_peer(respond) as url:
            def stream(*_args, **_kwargs):
                try:
                    with _http_client(handle, lambda *a, **kw: None, policy) as client:
                        with client.stream("GET", url, timeout=5.0) as response:
                            yield _event("HEADERS", handle, status=response.status_code)
                finally:
                    request_exited.set()

            job = _Job(lambda: runner.execute(
                stream, poll_interval=0.01, join_on_abort_sec=0.15,
            ))
            try:
                self.assertTrue(request_seen.wait(0.5), "No request reached the hanging peer")
                start = time.monotonic()

                def remaining():
                    return max(0.0, 0.8 - (time.monotonic() - start))

                _Job(lambda: handle.abort("stop before headers")).result(remaining())
                outcome = job.result(remaining())
                self.assertEqual(outcome.state, LivenessState.CANCELLED)
                self.assertTrue(
                    request_exited.wait(remaining()),
                    "Runner returned, but the pre-header HTTP read was still blocked",
                )
                self.assertLess(time.monotonic() - start, 0.8)
            finally:
                release.set()

    def test_11_capability_exhausted_no_silent_low_tier_downgrade(self):
        frontier = ["openai", "gemini", "deepseek", "mistral", "qwen"]
        low = ["groq", "cerebras"]
        capable = resolve_eligible_routes(
            frontier + low, target_tick=6, hard_floor_tick=5, required_domains=DOMAINS,
        )
        self.assertTrue(capable, "The fixture needs real frontier ladder entries")
        self.assertFalse({c.provider for c in capable}.intersection(low))
        refs = {
            (c.provider, c.model): _route(c.provider, c.model, c.max_capability_tick)
            for c in capable
        }
        health = HealthRegistry()
        calls = []

        def failed_probe(model, _prompt, handle):
            yield _event("HEADERS", handle, status=200)
            yield _event("TEXT", handle, text="Unfinished probe")
            # No DONE. Even if a bounded probe is allowed, it cannot succeed.

        registry = {}
        for route in refs.values():
            health.record_failure(
                route, FailureKind.RATE_LIMIT_ACCOUNT, retry_after_sec=60.0,
            )
            self.assertFalse(health.is_route_eligible(route))
            registry.setdefault(
                route.provider, _ReplayProvider(route, failed_probe, calls),
            )
        for name in frontier:
            if name not in registry:
                route = _route(name, f"{name}-fixture")
                health.record_failure(
                    route, FailureKind.RATE_LIMIT_ACCOUNT, retry_after_sec=60.0,
                )
                registry[name] = _ReplayProvider(route, failed_probe, calls)

        def forbidden_downgrade(*_args):
            raise AssertionError("A healthy but below-floor provider was called")

        for name in low:
            route = _route(name, f"{name}-below-floor", 4)
            health.record_success(route)
            self.assertTrue(health.is_route_eligible(route))
            registry[name] = _ReplayProvider(route, forbidden_downgrade, calls)

        dispatcher = ProviderDispatcher(registry)
        with patch.object(
            HealthRegistry, "allow_half_open_probe", autospec=True,
            side_effect=HealthRegistry.allow_half_open_probe,
        ) as probe:
            result = _seat_result(_Job(lambda: _dispatch(
                dispatcher, "openai", health_registry=health,
                target_tick=6, hard_floor_tick=5, required_domains=DOMAINS,
            )).result(0.8))
        self.assertIsNotNone(result)
        self.assertIn("CAPABILITY_EXHAUSTED", str(_error_code(result)).upper())
        self.assertIsNone(getattr(result, "response", None))
        self.assertLessEqual(probe.call_count, 1)
        self.assertLessEqual(len(calls), 1)
        self.assertFalse({provider for provider, _, _ in calls}.intersection(low))

    def test_12_synthesis_mid_stream_drop_and_continuation(self):
        draft, suffix = _draft()
        plan = build_checkpoint_plan(draft)
        continuation = _resume_from_anchor(draft, plan, suffix)
        calls = []

        def replay(model, prompt, handle):
            yield _event("HEADERS", handle, status=200)
            if model == SOL:
                yield _event("TEXT", handle, text=draft)
                return  # EOF without DONE
            self.assertEqual(model, TERRA)
            self.assertIn(plan.verbatim_anchor, prompt)
            yield _event("TEXT", handle, text=continuation)
            yield _event("DONE", handle, finish="stop")

        provider = _ReplayProvider(_route("openai", SOL), replay, calls)
        from provider_result import ProviderResult
        from providers import ProviderResponse
        synth = PalaceSynthesizer("openai", provider, fallback_providers={})
        result = _Job(lambda: _bind(synth.synthesize, {
            "question": "Complete the replay ledger as one Python code block.",
            "provider_results": {
                "openai": ProviderResult("openai", ProviderResponse(text="OpenAI contribution.")),
                "gemini": ProviderResult("gemini", ProviderResponse(text="Gemini contribution.")),
            },
            "cancel_event": threading.Event(),
            "health_registry": HealthRegistry(),
            "target_tick": 6,
            "hard_floor_tick": 5,
            "required_domains": DOMAINS,
        })).result(0.9)

        self.assertEqual([(name, model) for name, model, _ in calls],
                         [("openai", SOL), ("openai", TERRA)])
        if hasattr(result, "succeeded"):
            self.assertTrue(result.succeeded)
        self.assertEqual(result.text.count(plan.verbatim_anchor), 1)
        self.assertEqual(
            ast.dump(ast.parse(_python_source(result.text))),
            ast.dump(ast.parse(_python_source(draft + suffix))),
        )
        metadata = result.metadata
        self.assertIsInstance(metadata, Mapping)
        drafts = metadata.get("interrupted_drafts") or []
        self.assertTrue(drafts and drafts[0]["text"] == draft)
        provenance = metadata["provenance"]
        self.assertTrue(len(provenance) == 2)

    def test_13_ui_bridge_and_dispatch_controls(self):
        from streaming import (
            DispatchControlCoordinator,
            TelemetryUIBridge,
            classify_http_or_exception,
            format_route_health_rows,
            format_seat_telemetry,
        )

        # 1. Seat telemetry formatting across THINKING_STREAMING, OUTPUT_STREAMING, STALLED_SUSPECT
        t_view = format_seat_telemetry({
            "seat_id": "openai",
            "provider": "openai",
            "model": SOL,
            "state": "THINKING_STREAMING",
            "thinking_tokens": 310,
            "wire_pings_seen": 5,
            "elapsed_sec": 18.4,
            "attempt_epoch": 2,
        })
        self.assertEqual(t_view.glyph, "◐")
        self.assertIn("Reasoning", t_view.badge_text)
        self.assertIn("310", t_view.badge_text)

        s_view = format_seat_telemetry({
            "seat_id": "gemini",
            "provider": "gemini",
            "model": "gemini-3.1-pro",
            "state": "STALLED_SUSPECT",
            "next_deadline_at": 1000.0 + 75.0,
            "attempt_epoch": 1,
        }, now_monotonic=1000.0)
        self.assertEqual(s_view.glyph, "⚠")
        self.assertIn("auto-switch in 1m 15s", s_view.badge_text)

        # 2. TelemetryUIBridge coalescing & stale-epoch protection
        batches = []
        bridge = TelemetryUIBridge(on_batch=batches.append)
        bridge.push_event({
            "seat_id": "openai",
            "provider": "openai",
            "state": "OUTPUT_STREAMING",
            "output_tokens": 90,
            "tok_per_sec": 24.5,
            "attempt_epoch": 2,
        })
        # Stale epoch 1 must be dropped when epoch 2 is already recorded
        bridge.push_event({
            "seat_id": "openai",
            "provider": "openai",
            "state": "CONNECTING",
            "attempt_epoch": 1,
        })
        flushed = bridge.flush_now()
        self.assertIn("openai", flushed)
        self.assertEqual(flushed["openai"].state, "OUTPUT_STREAMING")
        self.assertEqual(len(batches), 1)

        # 3. Route health table formatter against HealthRegistry
        reg = HealthRegistry()
        kind, retry_s = classify_http_or_exception(429)
        reg.record_failure(_route("openai", SOL), kind, retry_after_sec=retry_s, error="rate limit")
        rows = format_route_health_rows(reg)
        self.assertTrue(any(r["provider"] == "openai" and r["model_id"] == SOL for r in rows))

        # 4. DispatchControlCoordinator forwarding to live handles
        actions = []

        class _FakeDispatcher:
            def abort_seat(self, seat_name, reason=""):
                actions.append(("abort_seat", seat_name, reason))
                return True

            def grant_grace(self, seat_name, seconds=300.0):
                actions.append(("grant_grace", seat_name, seconds))
                return True

            def abort_all(self, reason=""):
                actions.append(("abort_all", reason))
                return 1

        class _FakeSynthHandle:
            def abort(self, reason=""):
                actions.append(("synth_abort", reason))

        cancel_ev = threading.Event()
        fake_disp = _FakeDispatcher()
        fake_synth = _FakeSynthHandle()
        coord = DispatchControlCoordinator(
            dispatcher=fake_disp,
            cancel_event=cancel_ev,
            synth_handle=fake_synth,
        )
        self.assertTrue(coord.switch_ai("openai"))
        self.assertTrue(coord.step_down_model("openai"))
        self.assertTrue(coord.keep_waiting("gemini", 300.0))
        self.assertTrue(coord.skip_seat("mistral"))
        self.assertTrue(coord.stop_all())
        self.assertTrue(cancel_ev.is_set())
        self.assertEqual([a[0] for a in actions], ["abort_seat", "abort_seat", "grant_grace", "abort_seat", "abort_all", "synth_abort"])

    def test_14_v096c_reconnect_stepdown_probe_tier_cap_and_thought_isolation(self):
        # 1. StreamRunner keeps THINKING_DELTA strictly out of committed_text
        h1 = _handle("think-iso")
        r1 = _runner(h1)

        def _think_then_out(*_a, **_kw):
            yield StreamEvent(
                kind=StreamEventKind.HEADERS_RECEIVED,
                status_code=200,
                headers={"x-ratelimit-limit-tokens": "12000"},
                attempt_id=h1.attempt_id,
            )
            yield _event("THINKING_DELTA", h1, text="Internal chain of thought")
            yield _event("TEXT", h1, text="Visible final reply")
            yield _event("DONE", h1, finish="stop")

        out1 = r1.execute(_think_then_out, poll_interval=0.01)
        self.assertEqual(out1.text, "Visible final reply")
        self.assertEqual(out1.committed_text, "Visible final reply")
        self.assertEqual(out1.thinking_text, "Internal chain of thought")
        self.assertEqual(out1.response_headers.get("x-ratelimit-limit-tokens"), "12000")

        # 2. 3-step recovery: transient TRANSPORT disconnect reconnects same model once (preserving checkpoint),
        #    and if reconnect fails, steps down one rung in the same family.
        calls_rec: list[tuple[str, str, str]] = []

        class _StepProvider:
            def __init__(self, prov_name: str, model: str, script_fn):
                self.provider_name = prov_name
                self.model = model
                self._fn = script_fn

            def generate_stream(self, prompt, *, model_override=None, abort_handle=None, **_kw):
                used = model_override or self.model
                calls_rec.append((self.provider_name, used, prompt))
                return self._fn(used, prompt, abort_handle)

        long_partial = (
            "First paragraph explains the initial architecture cleanly and thoroughly with plenty of detail for the checkpoint planner.\n\n"
            "Second paragraph covers the dispatch and streaming layer in full technical depth without repeating earlier phrasing.\n\n"
            "Third paragraph introduces the resilient fallback mechanism across models and endpoints.\n\n"
            "Fourth partial sentence starts here"
        )

        def _reconnect_then_stepdown(model, prompt, attempt):
            idx = len(calls_rec)
            yield _event("HEADERS", attempt, status=200)
            if idx == 1:
                yield _event("TEXT", attempt, text=long_partial)
                raise RuntimeError("Connection reset by peer")
            if idx == 2:
                # Reconnect same model (SOL) failed transiently too
                self.assertEqual(model, SOL)
                raise RuntimeError("Connection dropped again")
            # Attempt 3: stepped down to TERRA in same family with checkpoint prompt
            self.assertEqual(model, TERRA)
            self.assertIn("RETAINED DRAFT", prompt)
            plan = build_checkpoint_plan(long_partial)
            yield _event("TEXT", attempt, text=plan.verbatim_anchor + "\nFourth paragraph completes it.")
            yield _event("DONE", attempt, finish="stop")

        disp = ProviderDispatcher({"openai": _StepProvider("openai", SOL, _reconnect_then_stepdown)})
        res_rec = disp.dispatch(
            "Write answer", provider_names=["openai"],
            target_tick=6, hard_floor_tick=5, required_domains=DOMAINS,
        )
        self.assertTrue(res_rec["openai"].succeeded, res_rec["openai"].error)
        self.assertEqual([c[1] for c in calls_rec], [SOL, SOL, TERRA])

        # 3. Expired OPEN_CIRCUIT on own[0] auto-probes at floor=1 even when backup/foreign is healthy;
        #    reset_provider clears circuit and blocks stale pre-reset failures; CANCEL releases neutrally.
        from streaming.health import RouteHealthState, classify_http_or_exception
        probe_calls: list[str] = []

        def _probe_ok(model, _p, attempt):
            probe_calls.append(model)
            yield _event("HEADERS", attempt, status=200)
            yield _event("TEXT", attempt, text="Recovered flagship")
            yield _event("DONE", attempt, finish="stop")

        disp_probe = ProviderDispatcher({"openai": _StepProvider("openai", SOL, _probe_ok)})
        health = HealthRegistry()
        sol_ref = disp_probe._route("openai", SOL, tick=6).ref
        luna_ref = disp_probe._route("openai", "gpt-6-luna", tick=4).ref
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop1")
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop2")
        self.assertEqual(health.get_route_state(sol_ref), RouteHealthState.OPEN_CIRCUIT)
        # Force cooldown expiry
        health._routes[sol_ref].circuit = health._routes[sol_ref].circuit.__class__(until=0.0, open_count=1)
        health.record_success(luna_ref)

        with patch.object(health, "allow_half_open_probe", wraps=health.allow_half_open_probe) as probe_spy:
            res_probe = disp_probe.dispatch(
                "hi", provider_names=["openai"], health_registry=health, target_tick=6, hard_floor_tick=1,
            )
        self.assertTrue(res_probe["openai"].succeeded)
        self.assertEqual(probe_calls, [SOL])
        self.assertEqual(probe_spy.call_count, 1)
        self.assertEqual(health.get_route_state(sol_ref), RouteHealthState.HEALTHY)

        # Stale pre-reset failure ignored after reset_provider
        started_before = time.monotonic() - 10.0
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop1")
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop2")
        health.reset_provider("openai")
        self.assertTrue(health.is_route_eligible(sol_ref))
        health.record_failure(
            sol_ref, FailureKind.TRANSPORT, error="late stale", attempt_started_at=started_before,
        )
        self.assertTrue(health.is_route_eligible(sol_ref))

        # Stale probe release ignored after reset_provider and must not wedge _PROBE_GATE
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop1")
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop2")
        health._routes[sol_ref].circuit = health._routes[sol_ref].circuit.__class__(until=0.0, open_count=1)
        self.assertEqual(health.allow_half_open_probe([sol_ref]), sol_ref)
        old_token = health.active_probe_token(sol_ref)
        old_ts = time.monotonic() - 1.0
        health.reset_provider("openai")
        # Acquire new probe on re-opened route; old token/timestamp release must NOT clear it
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop1")
        health.record_failure(sol_ref, FailureKind.TRANSPORT, error="drop2")
        health._routes[sol_ref].circuit = health._routes[sol_ref].circuit.__class__(until=0.0, open_count=1)
        self.assertEqual(health.allow_half_open_probe([sol_ref]), sol_ref)
        new_token = health.active_probe_token(sol_ref)
        self.assertNotEqual(old_token, new_token)
        health.release_half_open_probe(sol_ref, False, FailureKind.TRANSPORT, attempt_started_at=old_ts, probe_token=old_token)
        self.assertEqual(health.active_probe_token(sol_ref), new_token)
        health.release_half_open_probe(sol_ref, True, probe_token=new_token)
        self.assertEqual(health.get_route_state(sol_ref), RouteHealthState.HEALTHY)

        # 4. Free/limited account profiler: 413 Limit 7000 learns cap, skips without OPEN_CIRCUIT,
        #    preserves tight 413 cap against looser <=20k header, releases probe on pre-flight skip,
        #    and higher header auto-clears tightly_limited without scaled shrinkage.
        g_health = HealthRegistry()
        disp_groq = ProviderDispatcher({"groq": _StepProvider("groq", "qwen/qwen3.8-27b", lambda m, p, a: iter(()))})
        groq_ref = disp_groq._route("groq", "qwen/qwen3.8-27b", tick=4).ref
        kind_413, _ = classify_http_or_exception(RuntimeError("Error code: 413 - Limit 7000, Requested 8111 ITPM"))
        self.assertEqual(kind_413, FailureKind.PAYLOAD_TOO_LARGE)
        g_health.observe_limit_error(groq_ref, "Limit 7000, Requested 8111 ITPM Upgrade to Dev Tier", status_code=413)
        g_health.record_failure(groq_ref, kind_413, error="413 too big")
        self.assertTrue(g_health.is_route_eligible(groq_ref))
        self.assertTrue(g_health.is_tightly_limited("groq", "qwen/qwen3.8-27b"))
        cap = g_health.get_input_token_cap("groq", "qwen/qwen3.8-27b")
        self.assertIsNotNone(cap)
        self.assertLessEqual(cap, 7000)
        # Looser <=20k header must not clobber tighter 413-learned cap (6300 < 10200)
        g_health.observe_headers(groq_ref, {"x-ratelimit-limit-tokens": "12000"})
        self.assertEqual(g_health.get_input_token_cap("groq", "qwen/qwen3.8-27b"), cap)

        # Even if groq has an expired OPEN_CIRCUIT probe claim, pre-flight skip must release probe neutrally
        g_health.record_failure(groq_ref, FailureKind.TRANSPORT, error="drop1")
        g_health.record_failure(groq_ref, FailureKind.TRANSPORT, error="drop2")
        g_health._routes[groq_ref].circuit = g_health._routes[groq_ref].circuit.__class__(until=0.0, open_count=1)
        groq_calls: list[str] = []

        def _groq_stub(model, _p, attempt):
            groq_calls.append(model)
            yield _event("HEADERS", attempt, status=200)
            yield _event("TEXT", attempt, text="ok")
            yield _event("DONE", attempt, finish="stop")

        disp_groq = ProviderDispatcher({"groq": _StepProvider("groq", "qwen/qwen3.8-27b", _groq_stub)})
        big_prompt = "word " * 8000
        res_big = disp_groq.dispatch(big_prompt, provider_names=["groq"], health_registry=g_health, target_tick=4, hard_floor_tick=1)
        self.assertFalse(res_big["groq"].succeeded)
        self.assertIn("PAYLOAD_TOO_LARGE", res_big["groq"].error or "")
        self.assertEqual(groq_calls, [])
        self.assertIsNone(g_health._probe)

        # Upgraded account header clears tightly_limited and avoids scaled shrinkage (25k -> 21250, 22k -> keeps 21250)
        g_health.observe_headers(groq_ref, {"x-ratelimit-limit-tokens": "25000", "x-ratelimit-limit-requests": "500"})
        self.assertFalse(g_health.is_tightly_limited("groq", "qwen/qwen3.8-27b"))
        self.assertEqual(g_health.get_input_token_cap("groq", "qwen/qwen3.8-27b"), 21250)
        g_health.observe_headers(groq_ref, {"x-ratelimit-limit-tokens": "22000", "x-ratelimit-limit-requests": "500"})
        self.assertEqual(g_health.get_input_token_cap("groq", "qwen/qwen3.8-27b"), 21250)

        # 5. TelemetryUIBridge.clear_primary drops stale primary turn events while preserving job1:: seats
        from streaming.ui_bridge import TelemetryUIBridge
        bridge = TelemetryUIBridge()
        gen1 = bridge.clear_primary(bump_epoch=True)
        bridge.push_event({"seat_id": "gemini", "provider": "gemini", "state": "WORKING", "turn_gen": gen1 - 1})
        bridge.push_event({"seat_id": "job1::openai", "provider": "openai", "state": "OUTPUT_STREAMING", "output_tokens": 12})
        flushed2 = bridge.flush_now()
        self.assertNotIn("gemini", flushed2)
        self.assertIn("job1::openai", flushed2)


if __name__ == "__main__":
    unittest.main()
