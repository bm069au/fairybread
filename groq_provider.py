from __future__ import annotations

import queue
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from typing import Any
from uuid import uuid4

from groq import Groq

from cost_service import extract_sdk_usage_tokens
from providers import AIProvider, ProviderResponse
from streaming.attempt import AttemptAbortHandle, StreamAbortedError
from streaming.deadlines import get_deadline_policy
from streaming.events import StreamEvent, StreamEventKind
from streaming.runner import StreamRunner
from streaming.state import LivenessState
from streaming.transport import create_monitored_httpx_client

def _field(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)

def _usage_dict(usage: Any) -> dict[str, Any]:
    if isinstance(usage, dict):
        return dict(usage)
    dump = _field(usage, "model_dump")
    if callable(dump):
        return dump(exclude_none=True)
    return {
        name: value
        for name in (
            "prompt_tokens", "completion_tokens", "total_tokens",
            "input_tokens", "output_tokens",
        )
        if (value := _field(usage, name)) is not None
    }

def _can_retry_without_stream_options(exc: Exception) -> bool:
    if isinstance(exc, TypeError):
        return True
    status = _field(exc, "status_code") or _field(_field(exc, "response"), "status_code")
    if str(status) != "400":
        return False
    body = _field(exc, "body")
    detail = _field(body, "error") or body
    param = str(_field(detail, "param") or "").lower()
    if param:
        return "stream_options" in param or "include_usage" in param

    # Some SDK/server versions reject the option with a bare HTTP 400.
    return True

class GroqProvider(AIProvider):
    def __init__(
        self,
        api_key: str,
        model: str = "openai/gpt-oss-120b",
        timeout: float = 120.0,
    ):
        self.api_key = api_key
        self.client = Groq(api_key=api_key, timeout=timeout, max_retries=0)
        self._sdk_client = self.client
        self.model = model
        self.timeout = timeout

    def generate_stream(
        self,
        prompt: str,
        *,
        images=None,
        system_prompt=None,
        history_messages=None,
        model_override=None,
        abort_handle: AttemptAbortHandle | None = None,
        timeout_policy=None,
    ) -> Iterator[StreamEvent]:
        if abort_handle is None:
            abort_handle = AttemptAbortHandle(attempt_id="groq-stream")

        def check_abort() -> None:
            if abort_handle.is_fenced():
                raise StreamAbortedError()

        check_abort()
        messages = []
        if system_prompt and str(system_prompt).strip():
            messages.append({"role": "system", "content": str(system_prompt).strip()})
        for message in history_messages or ():
            role = str(_field(message, "role") or "").strip().lower()
            content = _field(message, "content")
            if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": prompt})

        model = model_override or self.model
        ev_q: queue.Queue[StreamEvent | None] = queue.Queue()
        httpx_client = create_monitored_httpx_client(
            abort_handle=abort_handle,
            on_headers=lambda st, hdr, ra: ev_q.put(StreamEvent(
                kind=StreamEventKind.HEADERS_RECEIVED,
                status_code=st,
                headers=hdr,
                retry_after_sec=ra,
            )),
            on_wire_bytes=lambda n: ev_q.put(StreamEvent(
                kind=StreamEventKind.WIRE_ACTIVITY, byte_count=n,
            )),
            connect_timeout=float(getattr(timeout_policy, "handshake_sec", None) or 15.0),
        )

        def read_stream() -> StreamEvent:
            try:
                check_abort()
                sdk = Groq(api_key=self.api_key, http_client=httpx_client, max_retries=0)
                create = sdk.chat.completions.create
                for include_usage in (True, False):
                    check_abort()
                    stream = None
                    saw_chunk = False
                    finish_reason = ""
                    try:
                        options = {"stream_options": {"include_usage": True}} if include_usage else {}
                        stream = create(model=model, messages=messages, stream=True, **options)
                        for chunk in stream:
                            check_abort()
                            saw_chunk = True
                            for choice in _field(chunk, "choices") or ():
                                delta = _field(choice, "delta")
                                for name, kind in (
                                    ("reasoning", StreamEventKind.THINKING_DELTA),
                                    ("content", StreamEventKind.OUTPUT_DELTA),
                                ):
                                    text = _field(delta, name)
                                    if isinstance(text, str) and text:
                                        ev_q.put(StreamEvent(kind=kind, text=text))
                                reason = _field(choice, "finish_reason")
                                reason = getattr(reason, "value", reason)
                                if isinstance(reason, str) and reason.strip():
                                    finish_reason = reason.strip()

                            usage = (
                                _usage_dict(_field(chunk, "usage"))
                                or _usage_dict(_field(_field(chunk, "x_groq"), "usage"))
                            )
                            if usage:
                                ev_q.put(StreamEvent(kind=StreamEventKind.USAGE, usage=usage))

                        check_abort()
                        # The usage-only frame can arrive after the finish reason.
                        if finish_reason:
                            return StreamEvent(kind=StreamEventKind.DONE, finish_reason=finish_reason)
                        return StreamEvent(kind=StreamEventKind.EOF)
                    except Exception as exc:
                        check_abort()
                        if not (include_usage and not saw_chunk and _can_retry_without_stream_options(exc)):
                            raise
                    finally:
                        close = getattr(stream, "close", None)
                        if callable(close):
                            with suppress(Exception):
                                close()

                raise RuntimeError("Groq could not open a stream.")
            finally:
                ev_q.put(None)

        # Drain transport callbacks even while the SDK is waiting for a parsed chunk.
        worker = None
        pending_400 = None
        try:
            worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="groq-stream")
            future = worker.submit(read_stream)
            while True:
                check_abort()
                try:
                    event = ev_q.get(timeout=0.05)
                except queue.Empty:
                    continue
                check_abort()
                if event is None:
                    break
                if event.kind == StreamEventKind.HEADERS_RECEIVED:
                    # Don't let the runner terminate a request we can retry without the option.
                    pending_400 = event if event.status_code == 400 else None
                    if pending_400 is not None:
                        continue
                yield event

            try:
                terminal = future.result()
            except Exception:
                check_abort()
                if pending_400 is not None:
                    yield pending_400
                    check_abort()
                raise
        finally:
            with suppress(Exception):
                httpx_client.close()
            if worker is not None:
                worker.shutdown(wait=False, cancel_futures=True)

        check_abort()
        yield terminal

    def generate(
        self,
        prompt: str,
        *,
        images=None,
        system_prompt=None,
        history_messages=None,
        on_activity=None,
        model_override=None,
    ) -> ProviderResponse:
        model = model_override or self.model
        if self.client is not self._sdk_client or not (isinstance(Groq, type) and isinstance(self.client, Groq)):
            completion = self.client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
            )
            text = completion.choices[0].message.content or ""
            input_tokens, output_tokens = extract_sdk_usage_tokens(
                completion, prompt_text=prompt, output_text=text,
            )
        else:
            policy = get_deadline_policy(
                "fast_inference", hard_ceiling_sec=float(self.timeout or 0.0),
            )
            attempt_id = f"groq-{uuid4().hex}"
            abort_handle = AttemptAbortHandle(attempt_id=attempt_id)
            runner = StreamRunner(
                attempt_id,
                provider="groq",
                model=model,
                policy=policy,
                abort_handle=abort_handle,
                on_state_change=(lambda _snap: on_activity()) if on_activity is not None else None,
            )
            outcome = runner.execute(lambda handle: self.generate_stream(
                prompt,
                images=images,
                system_prompt=system_prompt,
                history_messages=history_messages,
                model_override=model,
                abort_handle=handle,
                timeout_policy=policy,
            ))
            if outcome.state != LivenessState.COMPLETED:
                raise RuntimeError(outcome.error or f"Groq stream did not complete: {outcome.state}")
            text = outcome.text
            input_tokens, output_tokens = extract_sdk_usage_tokens(
                {"usage": outcome.usage}, prompt_text=prompt, output_text=text,
            )

        return ProviderResponse(
            text=text,
            model=model,
            provider="groq",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
