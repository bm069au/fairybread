from __future__ import annotations

import queue
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from typing import Any
from uuid import uuid4

import cohere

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

def _label(value: Any) -> str:
    return str(getattr(value, "value", value) or "")

def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "".join(_text(part) for part in value)
    text = _field(value, "text")
    return text if isinstance(text, str) else ""

def _usage_dict(usage: Any) -> dict[str, Any]:
    if isinstance(usage, dict):
        data = dict(usage)
    else:
        dump = _field(usage, "model_dump")
        data = dump(exclude_none=True) if callable(dump) else {}
    sources = (usage, _field(usage, "tokens"), _field(usage, "billed_units"))
    for name in ("input_tokens", "output_tokens"):
        for source in sources:
            value = _field(source, name)
            if value is not None:
                data[name] = value
                break
    return data

def _content_deltas(kind: str, delta: Any) -> Iterator[tuple[StreamEventKind, str]]:
    message = _field(delta, "message")
    content = _field(message, "content")
    if content is None:
        content = _field(delta, "content")
    if content is None:
        content = delta

    parts = content if isinstance(content, (list, tuple)) else (content,)
    for part in parts:
        thinking = _field(part, "thinking")
        part_kind = _label(_field(part, "type")).lower().replace("_", "-")
        if kind in {"thinking-delta", "thinking"} or part_kind == "thinking" or thinking is not None:
            text = _text(thinking) or _text(part) or _text(_field(delta, "thinking"))
            if text:
                yield StreamEventKind.THINKING_DELTA, text
        elif part_kind in {"", "text", "text-delta"}:
            text = _text(part)
            if text:
                yield StreamEventKind.OUTPUT_DELTA, text

class CohereProvider(AIProvider):
    def __init__(
        self,
        api_key: str,
        model: str = "command-a-03-2025",
        timeout: float | None = 0.0,
        handshake_timeout: float = 15.0,
    ):
        eff_timeout = 3600.0 if timeout is None or float(timeout) <= 0.0 else float(timeout)
        self.api_key = api_key
        self.client = cohere.ClientV2(api_key=api_key, timeout=eff_timeout)
        self._sdk_client = self.client
        self.model = model
        self.timeout = timeout
        self.handshake_timeout = max(5.0, float(handshake_timeout or 15.0))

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
            abort_handle = AttemptAbortHandle(attempt_id="cohere-stream")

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
            connect_timeout=float(
                getattr(timeout_policy, "handshake_sec", None) or self.handshake_timeout
            ),
        )

        def read_stream() -> StreamEvent:
            stream = None
            try:
                check_abort()
                sdk = cohere.ClientV2(api_key=self.api_key, httpx_client=httpx_client)
                stream = sdk.chat_stream(model=model, messages=messages)
                for event in stream:
                    check_abort()
                    raw_kind = _label(_field(event, "type"))
                    kind = raw_kind.lower().replace("_", "-")
                    delta = _field(event, "delta")
                    if kind == "message-end":
                        raw_usage = _field(delta, "usage")
                        if raw_usage is not None:
                            ev_q.put(StreamEvent(
                                kind=StreamEventKind.USAGE,
                                usage=_usage_dict(raw_usage),
                                raw_kind=raw_kind,
                            ))
                        reason = _field(delta, "finish_reason") or _field(event, "finish_reason")
                        return StreamEvent(
                            kind=StreamEventKind.DONE,
                            finish_reason=_label(reason),
                            raw_kind=raw_kind,
                        )
                    if kind in {"thinking-delta", "thinking", "content-delta", "text-delta"}:
                        for event_kind, text in _content_deltas(kind, delta):
                            ev_q.put(StreamEvent(kind=event_kind, text=text, raw_kind=raw_kind))

                check_abort()
                return StreamEvent(kind=StreamEventKind.EOF)
            finally:
                try:
                    close = getattr(stream, "close", None)
                    if callable(close):
                        with suppress(Exception):
                            close()
                finally:
                    ev_q.put(None)

        # Deliver headers and bytes without waiting for the next parsed SDK event.
        worker = None
        try:
            worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cohere-stream")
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
                yield event
            terminal = future.result()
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
        if self.client is not self._sdk_client or not (isinstance(cohere.ClientV2, type) and isinstance(self.client, cohere.ClientV2)):
            response = self.client.chat(
                model=model,
                messages=[{"role": "user", "content": prompt}],
            )
            text = response.message.content[0].text
            input_tokens, output_tokens = extract_sdk_usage_tokens(
                response, prompt_text=prompt, output_text=text or "",
            )
        else:
            policy = get_deadline_policy(
                "standard_cloud",
                hard_ceiling_sec=float(self.timeout or 0.0),
                handshake_sec=self.handshake_timeout,
            )
            attempt_id = f"cohere-{uuid4().hex}"
            abort_handle = AttemptAbortHandle(attempt_id=attempt_id)
            runner = StreamRunner(
                attempt_id,
                provider="cohere",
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
                raise RuntimeError(outcome.error or f"Cohere stream did not complete: {outcome.state}")
            text = outcome.text
            input_tokens, output_tokens = extract_sdk_usage_tokens(
                {"usage": outcome.usage}, prompt_text=prompt, output_text=text,
            )

        return ProviderResponse(
            text=text,
            model=model,
            provider="cohere",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
