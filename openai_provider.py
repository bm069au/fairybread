from __future__ import annotations

import base64
from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from pathlib import Path
from queue import Empty, Queue
from time import monotonic
from typing import Any
from uuid import uuid4

import httpx
from openai import OpenAI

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

_RETIRED_OPENAI_MODEL_MAP: dict[str, str] = {
    "gpt-5": "gpt-6.2-sol",
    "gpt-5-mini": "gpt-6-luna",
    "gpt-5-nano": "gpt-6-luna",
    "gpt-5-pro": "gpt-6.2-sol",
    "o3": "gpt-6.2-astra",
    "o3-pro": "gpt-6.2-astra",
}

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

def _status_code(exc: Exception) -> int | None:
    return _get(exc, "status_code") or _get(_get(exc, "response"), "status_code")

def _is_retired_model_error(exc: Exception) -> bool:
    body = _get(exc, "body")
    error = _get(body, "error") or body
    code = str(_get(exc, "code") or _get(error, "code") or "").lower()
    message = str(exc).lower()
    return (
        _status_code(exc) == 404
        or code in {"model_not_found", "model_retired", "model_deprecated"}
        or (
            "model" in message
            and any(word in message for word in ("retired", "decommissioned", "deprecated"))
        )
    )

class _ResponsesFailure(RuntimeError):
    def __init__(self, kind: str, error: Any):
        super().__init__(str(_get(error, "message") or error or kind))
        self.code = _get(error, "code")

class _AttemptEvents:
    def __init__(self, handle: AttemptAbortHandle):
        self.handle = handle
        self.pending: Queue[StreamEvent] = Queue()

    def check(self) -> None:
        if self.handle.is_fenced():
            raise StreamAbortedError(
                self.handle.abort_reason or "OpenAI stream attempt was fenced",
                attempt_id=self.handle.attempt_id,
            )

    def event(self, kind: StreamEventKind, **fields: Any) -> StreamEvent:
        return StreamEvent(
            kind=kind, at=monotonic(), attempt_id=self.handle.attempt_id, **fields
        )

    def on_headers(
        self, status_code: int, headers: dict[str, str], retry_after_sec: float | None
    ) -> None:
        self.pending.put(self.event(
            StreamEventKind.HEADERS_RECEIVED,
            status_code=status_code,
            headers=dict(headers),
            retry_after_sec=retry_after_sec,
        ))

    def on_wire_bytes(self, byte_count: int) -> None:
        self.pending.put(self.event(StreamEventKind.WIRE_ACTIVITY, byte_count=byte_count))

    def drain(self) -> Iterator[StreamEvent]:
        while True:
            self.check()
            try:
                event = self.pending.get_nowait()
            except Empty:
                return
            yield event

    def discard_rejected_request(self) -> None:
        # A rejected compatibility probe isn't the logical attempt's final HTTP
        # response. Don't let its queued error headers terminate the runner.
        for _ in self.drain():
            pass

class OpenAIProvider(AIProvider):
    def __init__(
        self,
        api_key: str,
        model: str = "gpt-5-mini",
        base_url: str | None = None,
        provider_name: str = "openai",
        max_tokens: int | None = None,
        timeout: float | None = 0.0,
        handshake_timeout: float = 15.0,
        max_retries: int = 0,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url
        self.provider_name = provider_name
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.handshake_timeout = hs = max(5.0, float(handshake_timeout or 15.0))
        self.max_retries = max_retries

        if timeout is None or timeout <= 0.0:
            eff_timeout = httpx.Timeout(connect=hs, read=None, write=60.0, pool=hs)
        elif timeout > hs:
            eff_timeout = httpx.Timeout(float(timeout), connect=hs)
        else:
            eff_timeout = timeout

        self.client = OpenAI(
            **self._client_kwargs(), timeout=eff_timeout, max_retries=max_retries
        )
        self._sdk_client = self.client

    def _client_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"api_key": self.api_key}
        if self.base_url:
            kwargs["base_url"] = self.base_url
            if "openrouter.ai" in self.base_url.lower():
                kwargs["default_headers"] = {
                    "HTTP-Referer": "https://fairybread.me",
                    "X-Title": "Fairybread",
                }
        return kwargs

    def _effective_model(self, model_override: str | None) -> str:
        model = (model_override or "").strip() or self.model
        if (
            self.base_url
            and "api.deepseek.com" in self.base_url.lower()
            and model.lower() == "deepseek-reasoner"
        ):
            return "deepseek-v4-pro"
        return model

    @staticmethod
    def _context(
        prompt: str, system_prompt: str, history_messages: Any
    ) -> tuple[str, list[dict[str, str]], str]:
        system = (system_prompt or "").strip()
        history: list[dict[str, str]] = []
        if isinstance(history_messages, list):
            for item in history_messages[-64:]:
                if not isinstance(item, dict):
                    continue
                role = str(item.get("role") or "user").strip().lower()
                if role not in {"user", "assistant"}:
                    role = "user"
                content = str(item.get("content") or "").strip()
                if content:
                    history.append({"role": role, "content": content})
        history_text = "\n\n".join(f"{m['role']}: {m['content']}" for m in history)
        estimate = "\n\n".join(p for p in (system, history_text, prompt) if p)
        return system, history, estimate

    @staticmethod
    def _extract_explicit_cost(completion: Any) -> float | None:
        usage = _get(completion, "usage")
        cost = _get(usage, "cost")
        if cost is None:
            cost = _get(_get(usage, "model_extra"), "cost")
        try:
            value = float(cost)
        except (TypeError, ValueError):
            return None
        return value if value >= 0 else None

    @staticmethod
    def _reasoning(delta: Any) -> Any:
        extra = _get(delta, "model_extra")
        return (
            _get(delta, "reasoning_content")
            or _get(delta, "reasoning")
            or _get(extra, "reasoning_content")
            or _get(extra, "reasoning")
        )

    def _request_kwargs(
        self, model: str, prompt: str, images: Any, system: str,
        history: list[dict[str, str]], events: _AttemptEvents | None = None,
    ) -> tuple[dict[str, Any], bool]:
        urls: list[str] = []
        for raw_path in images or ():
            if events is not None:
                events.check()
            try:
                path = Path(raw_path)
                if path.is_file() and path.stat().st_size > 0:
                    try:
                        from attachment_service import prepare_image_bytes_for_vision_api
                        img_bytes, img_mime = prepare_image_bytes_for_vision_api(path)
                    except Exception:
                        img_bytes, img_mime = path.read_bytes(), _guess_image_mime(path)
                    b64 = base64.b64encode(img_bytes).decode("ascii")
                    urls.append(f"data:{img_mime};base64,{b64}")
            except OSError:
                pass

        # [VOICE_SPEEDUP_v0.96j] Inject per-attempt effective model ID into system prompt/instructions
        # (never into user prompt) so OpenAI & OpenAI-compatible AIs always know their exact serving model
        # even after fallbacks, with zero leakage into Round 2 transcripts.
        # Revert note: remove this `if model and "[ACTIVE RUNTIME:" not in system:` block.
        if model and "[ACTIVE RUNTIME:" not in (system or ""):
            try:
                from palace_config import FAIRYBREAD_VERSION as _fb_ver
            except Exception:
                _fb_ver = ""
            _ver_part = f" | Fairybread v{_fb_ver}" if _fb_ver else ""
            _rt_line = f"[ACTIVE RUNTIME: provider={self.provider_name} | model={model}{_ver_part}]"
            system = f"{_rt_line}\n{system}" if system else _rt_line

        kwargs: dict[str, Any] = {"model": model}
        if self.base_url:
            messages: list[dict[str, Any]] = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.extend(history)
            content: Any = prompt
            if urls:
                content = [
                    {"type": "text", "text": prompt},
                    *({"type": "image_url", "image_url": {"url": url}} for url in urls),
                ]
            messages.append({"role": "user", "content": content})
            kwargs["messages"] = messages
            if self.max_tokens is not None:
                kwargs["max_tokens"] = self.max_tokens
            _base_low = str(self.base_url or "").lower()
            if ":11434" in _base_low or "ollama" in str(self.provider_name or "").lower():
                kwargs["extra_body"] = {"options": {"num_ctx": 16384}}
        else:
            if system:
                kwargs["instructions"] = system
            if urls or history:
                content = prompt
                if urls:
                    image_items = [{"type": "input_image", "image_url": url} for url in urls]
                    if events is not None:
                        for item in image_items:
                            item["detail"] = "auto"
                    content = [{"type": "input_text", "text": prompt}, *image_items]
                kwargs["input"] = [*history, {"role": "user", "content": content}]
            else:
                kwargs["input"] = prompt
        return kwargs, bool(urls)

    def _usage_event(
        self, events: _AttemptEvents, completion: Any
    ) -> Iterator[StreamEvent]:
        events.check()
        raw = _get(completion, "usage")
        if raw is None:
            return
        usage: dict[str, Any] = {}
        for name, alternate in (
            ("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")
        ):
            value = _get(raw, name)
            if value is None:
                value = _get(raw, alternate)
            if value is not None:
                usage[name] = value
        total = _get(raw, "total_tokens")
        if total is not None:
            usage["total_tokens"] = total
        cost = self._extract_explicit_cost(completion)
        if cost is not None:
            usage["cost_usd"] = cost
        yield events.event(StreamEventKind.USAGE, usage=usage)

    def _stream_chat(
        self, client: OpenAI, kwargs: dict[str, Any], events: _AttemptEvents
    ) -> Iterator[StreamEvent]:
        events.check()
        try:
            stream = client.chat.completions.create(
                **kwargs, stream=True, stream_options={"include_usage": True}
            )
        except Exception as exc:
            events.check()
            if _status_code(exc) != 400 or "stream_options" not in str(exc).lower():
                raise
            events.discard_rejected_request()
            events.check()
            stream = client.chat.completions.create(**kwargs, stream=True)

        finish_reason = ""
        saw_done_marker = False
        with ExitStack() as stack:
            close = getattr(stream, "close", None)
            if callable(close):
                stack.callback(close)

            # OpenAI's SDK consumes [DONE] without yielding a chunk for it.
            # If the SDK exposes its SSE iterator, observe the marker there.
            iter_sse = getattr(stream, "_iter_events", None)
            if callable(iter_sse):
                def observe_sse():
                    nonlocal saw_done_marker
                    for frame in iter_sse():
                        events.check()
                        data = _get(frame, "data")
                        if isinstance(data, str) and data.strip() == "[DONE]":
                            saw_done_marker = True
                        yield frame

                stream._iter_events = observe_sse

            yield from events.drain()
            chunks = iter(stream)
            while True:
                events.check()
                try:
                    chunk = next(chunks)
                except StopIteration:
                    break
                yield from events.drain()
                events.check()

                if isinstance(chunk, str) and chunk.strip() == "[DONE]":
                    saw_done_marker = True
                    break

                choices = _get(chunk, "choices") or ()
                if choices:
                    choice = choices[0]
                    delta = _get(choice, "delta")
                    reasoning = self._reasoning(delta)
                    if isinstance(reasoning, str) and reasoning:
                        yield events.event(StreamEventKind.THINKING_DELTA, text=reasoning)
                    events.check()
                    text = _get(delta, "content")
                    if isinstance(text, str) and text:
                        yield events.event(StreamEventKind.OUTPUT_DELTA, text=text)
                    events.check()
                    reason = _get(choice, "finish_reason")
                    if isinstance(reason, str) and reason.strip():
                        finish_reason = reason.strip()

                # include_usage normally adds a separate chunk with no choices.
                yield from self._usage_event(events, chunk)

        yield from events.drain()
        events.check()
        if finish_reason or saw_done_marker:
            yield events.event(
                StreamEventKind.DONE,
                finish_reason=finish_reason or "done",
                usage={"model": kwargs["model"]},
            )
        else:
            yield events.event(StreamEventKind.EOF)

    def _stream_responses(
        self, client: OpenAI, kwargs: dict[str, Any], events: _AttemptEvents
    ) -> Iterator[StreamEvent]:
        original_model = kwargs["model"]
        model = original_model
        for request_no in range(2):
            saw_delta = False
            saw_completion = False
            eof_reason = ""
            try:
                events.check()
                stream = client.responses.create(**{**kwargs, "model": model}, stream=True)
                if request_no and self.model == original_model:
                    self.model = model
                with ExitStack() as stack:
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
                        yield from events.drain()
                        events.check()
                        kind = _get(chunk, "type", "")
                        response = _get(chunk, "response")
                        status = _get(response, "status") or _get(chunk, "status")

                        if kind in {"response.failed", "error", "response.error"} or status == "failed":
                            raise _ResponsesFailure(
                                kind, _get(response, "error") or _get(chunk, "error") or chunk
                            )

                        delta_kind = {
                            "response.reasoning_summary_text.delta": StreamEventKind.THINKING_DELTA,
                            "response.reasoning_text.delta": StreamEventKind.THINKING_DELTA,
                            "response.output_text.delta": StreamEventKind.OUTPUT_DELTA,
                        }.get(kind)
                        delta = _get(chunk, "delta")
                        if delta_kind is not None and isinstance(delta, str) and delta:
                            saw_delta = True
                            yield events.event(delta_kind, text=delta, raw_kind=kind)
                        events.check()

                        if kind == "response.completed" or status == "completed":
                            saw_completion = True
                            source = response if _get(response, "usage") is not None else chunk
                            yield from self._usage_event(events, source)
                            break
                        if kind == "response.incomplete" or status == "incomplete":
                            details = _get(response, "incomplete_details") or _get(
                                chunk, "incomplete_details"
                            )
                            eof_reason = str(_get(details, "reason") or "incomplete")
                            source = response if _get(response, "usage") is not None else chunk
                            yield from self._usage_event(events, source)
                            break
            except Exception as exc:
                events.check()
                fallback = _RETIRED_OPENAI_MODEL_MAP.get(model.lower())
                if request_no or saw_delta or saw_completion or not fallback or not _is_retired_model_error(exc):
                    raise
                events.discard_rejected_request()
                model = fallback
                continue

            yield from events.drain()
            events.check()
            if saw_completion:
                yield events.event(
                    StreamEventKind.DONE, finish_reason="completed", usage={"model": model}
                )
            else:
                yield events.event(StreamEventKind.EOF, finish_reason=eof_reason)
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
        # StreamRunner enforces timeout_policy. Socket reads have no separate
        # timer, so they don't cut off a stream the runner still considers live.
        handle = abort_handle if abort_handle is not None else AttemptAbortHandle(
            attempt_id=uuid4().hex
        )
        events = _AttemptEvents(handle)
        events.check()
        system, history, _ = self._context(prompt, system_prompt, history_messages)
        kwargs, _ = self._request_kwargs(
            self._effective_model(model_override), prompt, images, system, history, events
        )
        chat = bool(self.base_url)

        try:
            events.check()
            with create_monitored_httpx_client(
                abort_handle=handle,
                on_headers=events.on_headers,
                on_wire_bytes=events.on_wire_bytes,
                connect_timeout=self.handshake_timeout,
            ) as http:
                client = OpenAI(
                    **self._client_kwargs(), http_client=http, timeout=http.timeout, max_retries=0
                )
                # The attempt owns the injected HTTP client; the outer context closes it.
                if chat:
                    yield from self._stream_chat(client, kwargs, events)
                else:
                    yield from self._stream_responses(client, kwargs, events)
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
        model = self._effective_model(model_override)
        system, history, estimate = self._context(prompt, system_prompt, history_messages)
        if self.client is not self._sdk_client or not (isinstance(OpenAI, type) and isinstance(self.client, OpenAI)):
            return self._generate_blocking_mock(model, prompt, images, system, history, estimate)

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
            uuid4().hex, provider=self.provider_name, model=model, policy=policy
        ).execute(stream_factory)
        label = f"{self.provider_name} ({model})"
        if terminal is not None and terminal.kind == StreamEventKind.EOF:
            raise TruncatedStreamError(outcome.error or f"{label} ended without completion")
        if outcome.error or outcome.error_code:
            raise RuntimeError(outcome.error or f"{label}: {outcome.error_code}")
        if terminal is None or not outcome.finish_reason:
            raise TruncatedStreamError(f"{label} ended without completion")

        model = terminal.usage.get("model") or model
        text = outcome.text.strip() if self.base_url else outcome.text
        if not text.strip():
            raise RuntimeError(f"{self.provider_name} ({model}) returned empty output")
        usage = outcome.usage
        in_tok = usage.get("input_tokens")
        out_tok = usage.get("output_tokens")
        if in_tok is None or out_tok is None:
            estimated_in, estimated_out = extract_sdk_usage_tokens(
                None, prompt_text=estimate, output_text=text
            )
            in_tok = estimated_in if in_tok is None else in_tok
            out_tok = estimated_out if out_tok is None else out_tok
        return ProviderResponse(
            text=text, model=model, provider=self.provider_name,
            input_tokens=in_tok, output_tokens=out_tok, cost_usd=usage.get("cost_usd"),
        )

    def _generate_blocking_mock(
        self, model: str, prompt: str, images: Any, system: str,
        history: list[dict[str, str]], estimate: str,
    ) -> ProviderResponse:
        kwargs, has_images = self._request_kwargs(model, prompt, images, system, history)
        if self.base_url:
            try:
                completion = self.client.chat.completions.create(**kwargs)
            except Exception:
                if not has_images:
                    raise
                kwargs["messages"] = [
                    *kwargs["messages"][:-1], {"role": "user", "content": prompt}
                ]
                completion = self.client.chat.completions.create(**kwargs)

            choices = _get(completion, "choices") or ()
            choice = choices[0] if choices else None
            message = _get(choice, "message")
            text = (_get(message, "content") or "").strip()
            finish_reason = _get(choice, "finish_reason")
            reasoning = self._reasoning(message)
            if not text and (
                "qwen" in model.lower() or "deepinfra" in self.base_url.lower() or reasoning
            ):
                retry = {**kwargs, "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
                if finish_reason == "length":
                    retry["max_tokens"] = max(int(self.max_tokens or 0), 4096)
                try:
                    second = self.client.chat.completions.create(**retry)
                    choices = _get(second, "choices") or ()
                    message = _get(choices[0], "message") if choices else None
                    candidate = (_get(message, "content") or "").strip()
                    if candidate:
                        completion, text = second, candidate
                    elif not reasoning:
                        reasoning = _get(message, "reasoning_content")
                except Exception:
                    pass
            if not text:
                raise RuntimeError(
                    f"{self.provider_name} ({model}) returned empty output "
                    f"(finish_reason={finish_reason}, reasoning_chars={len(str(reasoning or ''))}, "
                    f"max_tokens={self.max_tokens})"
                )
        else:
            try:
                completion = self.client.responses.create(**kwargs)
            except Exception as exc:
                fallback = _RETIRED_OPENAI_MODEL_MAP.get(model.lower())
                if isinstance(exc, AssertionError) or not fallback:
                    raise
                model = self.model = fallback
                completion = self.client.responses.create(**{**kwargs, "model": model})
            text = _get(completion, "output_text") or ""
            if not text.strip():
                raise RuntimeError(f"{self.provider_name} ({model}) returned empty output")

        in_tok, out_tok = extract_sdk_usage_tokens(
            completion, prompt_text=estimate, output_text=text
        )
        return ProviderResponse(
            text=text, model=model, provider=self.provider_name,
            input_tokens=in_tok, output_tokens=out_tok,
            cost_usd=self._extract_explicit_cost(completion),
        )
