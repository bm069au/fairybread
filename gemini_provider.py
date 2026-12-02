from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from pathlib import Path
from queue import Empty, Queue
from time import monotonic
from typing import Any
from uuid import uuid4

from google import genai
from google.genai import types

from cost_service import extract_sdk_usage_tokens
from providers import AIProvider, ProviderResponse
from streaming import (
    AttemptAbortHandle,
    StreamAbortedError,
    StreamEvent,
    StreamEventKind,
    StreamRunner,
    TruncatedStreamError,
    create_monitored_httpx_client,
    get_deadline_policy,
)

def _guess_image_mime(path: Path) -> str:
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(path.suffix.lower(), "image/png")

def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)

def _finish_reason(candidate: Any) -> str:
    raw = _get(candidate, "finish_reason")
    value = _get(raw, "value", raw)
    if not isinstance(value, str):
        return ""
    reason = value.strip().upper().removeprefix("FINISHREASON.")
    if reason in {
        "", "0", "NONE", "UNKNOWN", "UNSPECIFIED", "FINISH_REASON_UNSPECIFIED"
    }:
        return ""
    return reason

def _rejects_thinking(exc: Exception) -> bool:
    status = (
        _get(exc, "status_code")
        or _get(exc, "code")
        or _get(_get(exc, "response"), "status_code")
    )
    if str(status) != "400":
        return False
    message = str(exc).lower()
    return any(
        marker in message
        for marker in (
            "thinking_config", "thinkingconfig", "include_thoughts", "includethoughts",
            "does not support thinking", "thinking is not supported",
            "thinking level is not supported", "thinking budget is not supported",
        )
    )

class _AttemptEvents:
    def __init__(self, handle: AttemptAbortHandle):
        self.handle = handle
        self.pending: Queue[StreamEvent] = Queue()
        self.saw_traffic = False

    def check(self) -> None:
        if self.handle.is_fenced():
            raise StreamAbortedError(
                self.handle.abort_reason or "Gemini stream attempt was fenced",
                attempt_id=self.handle.attempt_id,
            )

    def event(self, kind: StreamEventKind, **fields: Any) -> StreamEvent:
        return StreamEvent(
            kind=kind, at=monotonic(), attempt_id=self.handle.attempt_id, **fields
        )

    def on_headers(
        self, status_code: int, headers: dict[str, str], retry_after_sec: float | None
    ) -> None:
        self.saw_traffic = True
        self.pending.put(self.event(
            StreamEventKind.HEADERS_RECEIVED,
            status_code=status_code,
            headers=dict(headers),
            retry_after_sec=retry_after_sec,
        ))

    def on_wire_bytes(self, byte_count: int) -> None:
        self.saw_traffic = True
        self.pending.put(self.event(StreamEventKind.WIRE_ACTIVITY, byte_count=byte_count))

    def drain(self) -> Iterator[StreamEvent]:
        while True:
            self.check()
            try:
                event = self.pending.get_nowait()
            except Empty:
                return
            yield event

class GeminiProvider(AIProvider):
    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        timeout: float | None = 0.0,
        handshake_timeout: float = 15.0,
    ):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.handshake_timeout = max(5.0, float(handshake_timeout or 15.0))
        try:
            eff_ms = (
                3_600_000
                if timeout is None or float(timeout) <= 0.0
                else max(5000, int(float(timeout) * 1000))
            )
            self.client = genai.Client(
                api_key=self.api_key, http_options=types.HttpOptions(timeout=eff_ms)
            )
        except Exception:
            self.client = genai.Client(api_key=self.api_key)
        self._sdk_client = self.client

    @staticmethod
    def _context(
        prompt: str, system_prompt: str, history_messages: Any
    ) -> tuple[str, str, str, str]:
        system = (system_prompt or "").strip()
        lines: list[str] = []
        if isinstance(history_messages, list):
            for item in history_messages[-64:]:
                if not isinstance(item, dict):
                    continue
                role = str(item.get("role") or "user").strip().capitalize()
                content = str(item.get("content") or "").strip()
                if content:
                    lines.append(f"{role}: {content}")
        prefix = "\n\n".join(lines) + "\n\nUser: " if lines else ""
        effective_prompt = f"{prefix}{prompt}"
        estimate = f"{system}\n\n{effective_prompt}".strip() if system else effective_prompt
        return system, prefix, effective_prompt, estimate

    @staticmethod
    def _image_parts(images: Any, events: _AttemptEvents | None = None) -> list[Any]:
        parts: list[Any] = []
        for raw_path in images or ():
            if events is not None:
                events.check()
            try:
                path = Path(raw_path)
                if path.is_file() and 0 < path.stat().st_size <= 6 * 1024 * 1024:
                    parts.append(types.Part.from_bytes(
                        data=path.read_bytes(), mime_type=_guess_image_mime(path)
                    ))
            except OSError:
                pass
        return parts

    @staticmethod
    def _stream_config(system: str, *, thoughts: bool) -> tuple[Any, bool]:
        config_type = getattr(types, "GenerateContentConfig", None)
        if config_type is None:
            return None, False
        kwargs = {"system_instruction": system} if system else {}
        thinking_type = getattr(types, "ThinkingConfig", None)
        if thoughts and thinking_type is not None:
            try:
                return config_type(
                    **kwargs, thinking_config=thinking_type(include_thoughts=True)
                ), True
            except TypeError:
                pass
        if kwargs:
            try:
                return config_type(**kwargs), False
            except TypeError:
                pass
        return None, False

    @staticmethod
    def _stream_request(
        model: str, system: str, prompt: str, parts: list[Any], config: Any
    ) -> dict[str, Any]:
        contents: Any
        if parts:
            contents = [*parts, prompt]
            if system and config is None:
                contents.insert(0, f"SYSTEM INSTRUCTIONS:\n{system}\n")
        else:
            contents = f"SYSTEM INSTRUCTIONS:\n{system}\n\n{prompt}" if system and config is None else prompt

        request = {"model": model, "contents": contents}
        if config is not None:
            request["config"] = config
        return request

    @staticmethod
    def _usage_event(chunk: Any, events: _AttemptEvents) -> Iterator[StreamEvent]:
        events.check()
        metadata = _get(chunk, "usage_metadata")
        if metadata is None:
            return
        usage: dict[str, Any] = {}
        for key, field in (
            ("input_tokens", "prompt_token_count"),
            ("output_tokens", "candidates_token_count"),
            ("thinking_tokens", "thoughts_token_count"),
            ("total_tokens", "total_token_count"),
            ("cached_input_tokens", "cached_content_token_count"),
        ):
            value = _get(metadata, field)
            if value is not None:
                usage[key] = value
        yield events.event(StreamEventKind.USAGE, usage=usage)

    def _stream_content(
        self, client: genai.Client, model: str, system: str, prompt: str,
        parts: list[Any], events: _AttemptEvents,
    ) -> Iterator[StreamEvent]:
        config, thoughts_enabled = self._stream_config(system, thoughts=True)
        for request_no in range(2):
            saw_chunk = False
            finish_reason = ""
            request = self._stream_request(model, system, prompt, parts, config)
            try:
                with ExitStack() as stack:
                    events.check()
                    stream = client.models.generate_content_stream(**request)
                    close = getattr(stream, "close", None)
                    if callable(close):
                        stack.callback(close)
                    yield from events.drain()

                    chunks = iter(stream)
                    while True:
                        events.check()
                        try:
                            chunk = next(chunks)
                        except StopIteration:
                            break
                        saw_chunk = True
                        yield from events.drain()
                        events.check()

                        candidates = _get(chunk, "candidates") or ()
                        if candidates:
                            candidate = candidates[0]
                            content = _get(candidate, "content")
                            for part in _get(content, "parts") or ():
                                events.check()
                                text = _get(part, "text")
                                if isinstance(text, str) and text:
                                    kind = (
                                        StreamEventKind.THINKING_DELTA
                                        if _get(part, "thought", False)
                                        else StreamEventKind.OUTPUT_DELTA
                                    )
                                    yield events.event(kind, text=text)
                            events.check()
                            finish_reason = _finish_reason(candidate) or finish_reason

                        yield from self._usage_event(chunk, events)
            except Exception as exc:
                events.check()
                if request_no or saw_chunk:
                    raise
                if thoughts_enabled and _rejects_thinking(exc):
                    # These headers belong to the rejected config, not the retry.
                    for _ in events.drain():
                        pass
                    config, thoughts_enabled = self._stream_config(system, thoughts=False)
                    continue
                if isinstance(exc, TypeError) and config is not None and not events.saw_traffic:
                    # Older SDKs may reject the config argument itself. Preserve
                    # the system prompt in contents when we have to omit config.
                    message = str(exc).lower()
                    if thoughts_enabled and not (
                        "unexpected keyword" in message and "'config'" in message
                    ):
                        config, thoughts_enabled = self._stream_config(system, thoughts=False)
                    else:
                        config, thoughts_enabled = None, False
                    continue
                raise

            yield from events.drain()
            events.check()
            if finish_reason:
                yield events.event(StreamEventKind.DONE, finish_reason=finish_reason)
            else:
                yield events.event(StreamEventKind.EOF)
            return

    def generate_stream(
        self,
        prompt: str,
        *,
        images=None,
        system_prompt="",
        history_messages=None,
        model_override=None,
        abort_handle=None,
        timeout_policy=None,
    ) -> Iterator[StreamEvent]:
        # StreamRunner enforces timeout_policy, not a per-read SDK timer.
        handle = abort_handle if abort_handle is not None else AttemptAbortHandle(
            attempt_id=uuid4().hex
        )
        events = _AttemptEvents(handle)
        events.check()
        model = (model_override or "").strip() or self.model
        system, _, effective_prompt, _ = self._context(prompt, system_prompt, history_messages)
        parts = self._image_parts(images, events)

        try:
            events.check()
            with ExitStack() as stack:
                http = stack.enter_context(create_monitored_httpx_client(
                    abort_handle=handle,
                    on_headers=events.on_headers,
                    on_wire_bytes=events.on_wire_bytes,
                    connect_timeout=self.handshake_timeout,
                ))
                # Gemini counts the original request as attempt 1.
                options = types.HttpOptions(
                    httpx_client=http, retry_options=types.HttpRetryOptions(attempts=1)
                )
                client = genai.Client(api_key=self.api_key, http_options=options)
                close = getattr(client, "close", None)
                if callable(close):
                    stack.callback(close)
                yield from self._stream_content(
                    client, model, system, effective_prompt, parts, events
                )
        except Exception:
            events.check()
            yield from events.drain()
            events.check()
            raise

    def generate(
        self,
        prompt: str,
        *,
        images: list[Path | str] | None = None,
        system_prompt: str = "",
        history_messages: list[dict[str, str]] | None = None,
        model_override: str | None = None,
        on_activity=None,
    ) -> ProviderResponse:
        model = (model_override or "").strip() or self.model
        system, prefix, effective_prompt, estimate = self._context(
            prompt, system_prompt, history_messages
        )
        if self.client is not self._sdk_client or not (isinstance(genai.Client, type) and isinstance(self.client, genai.Client)):
            return self._generate_blocking_mock(
                model, prompt, images, system, prefix, effective_prompt, estimate
            )

        policy = get_deadline_policy("frontier_reasoning", hard_ceiling_sec=float(self.timeout or 0.0), handshake_sec=self.handshake_timeout)
        terminal: StreamEvent | None = None

        def stream_factory(handle: AttemptAbortHandle) -> Iterator[StreamEvent]:
            nonlocal terminal
            source = self.generate_stream(
                prompt, images=images, system_prompt=system_prompt,
                history_messages=history_messages, model_override=model,
                abort_handle=handle, timeout_policy=policy,
            )
            with ExitStack() as stack:
                stack.callback(source.close)
                for event in source:
                    if event.kind in (StreamEventKind.DONE, StreamEventKind.EOF):
                        terminal = event
                    if on_activity is not None:
                        try:
                            on_activity(event)
                        except StreamAbortedError:
                            raise
                        except Exception:
                            pass
                    yield event

        outcome = StreamRunner(
            uuid4().hex, provider="gemini", model=model, policy=policy
        ).execute(stream_factory)
        label = f"gemini ({model})"
        if terminal is not None and terminal.kind == StreamEventKind.EOF:
            raise TruncatedStreamError(outcome.error or f"{label} ended without a finish reason")
        if outcome.error or outcome.error_code:
            raise RuntimeError(outcome.error or f"{label}: {outcome.error_code}")
        if terminal is None or not outcome.finish_reason:
            raise TruncatedStreamError(f"{label} ended without a finish reason")

        text = outcome.text
        if not text.strip():
            raise RuntimeError(f"{label} returned empty output")
        in_tok = outcome.usage.get("input_tokens")
        out_tok = outcome.usage.get("output_tokens")
        if in_tok is None or out_tok is None:
            estimated_in, estimated_out = extract_sdk_usage_tokens(
                None, prompt_text=estimate, output_text=text
            )
            in_tok = estimated_in if in_tok is None else in_tok
            out_tok = estimated_out if out_tok is None else out_tok
        return ProviderResponse(
            text=text, model=model, provider="gemini", input_tokens=in_tok, output_tokens=out_tok
        )

    def _generate_blocking_mock(
        self, model: str, prompt: str, images: Any, system: str, prefix: str,
        effective_prompt: str, estimate: str,
    ) -> ProviderResponse:
        parts = self._image_parts(images)
        cfg_kw: dict[str, Any] = {}
        if system and hasattr(types, "GenerateContentConfig"):
            try:
                cfg_kw["config"] = types.GenerateContentConfig(system_instruction=system)
            except Exception:
                pass

        if parts:
            contents = (
                [f"SYSTEM INSTRUCTIONS:\n{system}\n", *parts, effective_prompt]
                if system and "config" not in cfg_kw
                else [*parts, effective_prompt]
            )
            try:
                response = self.client.models.generate_content(
                    model=model, contents=contents, **cfg_kw
                )
            except TypeError:
                response = self.client.models.generate_content(model=model, contents=[*parts, prompt])
            text = getattr(response, "text", None) or ""
            if not text.strip():
                raise RuntimeError(f"gemini ({model}) returned empty multimodal response")
        elif not system and not prefix:
            try:
                response = self.client.interactions.create(model=model, input=prompt)
                text = getattr(response, "output_text", None) or ""
            except AttributeError:
                if not hasattr(self.client, "models"):
                    raise
                response = self.client.models.generate_content(model=model, contents=prompt)
                text = getattr(response, "text", None) or ""
        elif hasattr(self.client, "models"):
            try:
                response = self.client.models.generate_content(
                    model=model,
                    contents=(
                        effective_prompt if "config" in cfg_kw
                        else f"SYSTEM INSTRUCTIONS:\n{system}\n\n{effective_prompt}"
                    ),
                    **cfg_kw,
                )
            except TypeError:
                response = self.client.models.generate_content(model=model, contents=estimate)
            text = getattr(response, "text", None) or ""
        else:
            response = self.client.interactions.create(model=model, input=estimate)
            text = getattr(response, "output_text", None) or ""

        if not text.strip():
            raise RuntimeError(f"gemini ({model}) returned empty output")
        in_tok, out_tok = extract_sdk_usage_tokens(
            response, prompt_text=estimate, output_text=text
        )
        return ProviderResponse(
            text=text, model=model, provider="gemini", input_tokens=in_tok, output_tokens=out_tok
        )
