from __future__ import annotations

import base64
import queue
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

from mistralai.client import Mistral

from cost_service import extract_sdk_usage_tokens
from providers import AIProvider, ProviderResponse
from streaming.attempt import AttemptAbortHandle, StreamAbortedError
from streaming.deadlines import get_deadline_policy
from streaming.events import StreamEvent, StreamEventKind
from streaming.runner import StreamRunner
from streaming.state import LivenessState
from streaming.transport import create_monitored_httpx_client

_AUTH_OR_BILLING = (
    "402", "billing", "budget", "subscription", "401", "unauthorized", "invalid_api_key",
)
_MODEL_REJECTION = (
    "403", "404", "tier_not_allowed", "model_not_found", "not found", "does not exist",
)

def _field(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, dict) else getattr(obj, name, default)

def _guess_image_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    return "image/png"

def _extract_mistral_content_text(raw_content: Any) -> str:
    """Extract user-facing text without including Magistral's thinking chunks."""
    if isinstance(raw_content, str):
        return raw_content
    if isinstance(raw_content, (list, tuple)):
        parts: list[str] = []
        for chunk in raw_content:
            kind = str(_field(chunk, "type") or "").strip().lower()
            if kind == "thinking":
                continue
            text = _field(chunk, "text")
            if isinstance(text, str) and text:
                parts.append(text)
        return "\n".join(parts).strip()
    return str(raw_content or "")

def _text_fragment(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "".join(_text_fragment(part) for part in value)
    text = _field(value, "text")
    return text if isinstance(text, str) else ""

def _content_deltas(content: Any) -> Iterator[tuple[StreamEventKind, str]]:
    if isinstance(content, (list, tuple)):
        for part in content:
            yield from _content_deltas(part)
        return

    kind = _field(content, "type")
    kind = str(getattr(kind, "value", kind) or "").strip().lower()
    if kind == "thinking":
        text = _text_fragment(_field(content, "thinking")) or _text_fragment(content)
        if text:
            yield StreamEventKind.THINKING_DELTA, text
    elif kind in {"", "text"}:
        text = _text_fragment(content)
        if text:
            yield StreamEventKind.OUTPUT_DELTA, text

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

def _candidate_models(target_model: str) -> list[str]:
    return list(dict.fromkeys((target_model, "mistral-medium-latest", "mistral-small-latest")))

def _legacy_can_fallback(exc: Exception) -> bool:
    detail = str(exc).lower()
    return not any(token in detail for token in _AUTH_OR_BILLING) and any(
        token in detail for token in _MODEL_REJECTION
    )

def _stream_can_fallback(exc: Exception) -> bool:
    status = (
        _field(exc, "status_code")
        or _field(_field(exc, "response"), "status_code")
        or _field(_field(exc, "raw_response"), "status_code")
    )
    if status:
        return str(status) in {"403", "404"}
    return _legacy_can_fallback(exc)

class MistralProvider(AIProvider):
    def __init__(
        self,
        api_key: str,
        model: str = "mistral-small-latest",
        timeout: float | None = 0.0,
        handshake_timeout: float = 15.0,
    ):
        eff_ms = (
            3_600_000
            if timeout is None or float(timeout) <= 0.0
            else max(5000, int(float(timeout) * 1000))
        )
        self.api_key = api_key
        self.client = Mistral(api_key=api_key, timeout_ms=eff_ms)
        self._sdk_client = self.client
        self.model = model
        self.timeout = timeout
        self.handshake_timeout = max(5.0, float(handshake_timeout or 15.0))

    def _build_messages(
        self,
        prompt: str,
        *,
        images: list[Any] | None = None,
        system_prompt: str | None = None,
        history_messages: list[dict[str, str]] | None = None,
        allow_vision: bool = True,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        if system_prompt and str(system_prompt).strip():
            messages.append({"role": "system", "content": str(system_prompt).strip()})
        for hm in history_messages or []:
            role = str((hm or {}).get("role") or "").strip().lower()
            content = str((hm or {}).get("content") or "").strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})

        valid_imgs: list[Path] = []
        if allow_vision and images:
            for item in images:
                try:
                    path = Path(item)
                    if not str(path).upper().startswith("M:") and path.is_file():
                        valid_imgs.append(path)
                    if len(valid_imgs) >= 4:
                        break
                except OSError:
                    continue

        if valid_imgs:
            parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            for path in valid_imgs:
                try:
                    try:
                        from attachment_service import prepare_image_bytes_for_vision_api
                        img_bytes, img_mime = prepare_image_bytes_for_vision_api(path)
                    except Exception:
                        img_bytes, img_mime = path.read_bytes(), _guess_image_mime(path)
                    encoded = base64.b64encode(img_bytes).decode("ascii")
                    parts.append({
                        "type": "image_url",
                        "image_url": f"data:{img_mime};base64,{encoded}",
                    })
                except OSError:
                    continue
            messages.append({"role": "user", "content": parts if len(parts) > 1 else prompt})
        else:
            messages.append({"role": "user", "content": prompt})
        return messages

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
            abort_handle = AttemptAbortHandle(attempt_id="mistral-stream")

        def check_abort() -> None:
            if abort_handle.is_fenced():
                raise StreamAbortedError()

        check_abort()
        target = str(model_override or self.model or "mistral-medium-latest").strip()
        candidates = _candidate_models(target)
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
            try:
                check_abort()
                sdk = Mistral(api_key=self.api_key, client=httpx_client, retry_config=None)
                for idx, cand in enumerate(candidates):
                    check_abort()
                    messages = self._build_messages(
                        prompt,
                        images=images,
                        system_prompt=system_prompt,
                        history_messages=history_messages,
                        allow_vision=not cand.lower().startswith("codestral"),
                    )
                    check_abort()
                    stream = None
                    emitted_tokens = False
                    finish_reason = ""
                    usage: dict[str, Any] = {}
                    try:
                        try:
                            stream = sdk.chat.stream(model=cand, messages=messages, stream=True)
                        except TypeError as exc:
                            # Some SDK versions imply streaming and omit the keyword.
                            if "unexpected keyword argument 'stream'" not in str(exc):
                                raise
                            check_abort()
                            stream = sdk.chat.stream(model=cand, messages=messages)

                        for event in stream:
                            check_abort()
                            data = _field(event, "data", event)
                            for choice in _field(data, "choices") or ():
                                delta = _field(choice, "delta")
                                for kind, text in _content_deltas(_field(delta, "content")):
                                    check_abort()
                                    emitted_tokens = True
                                    ev_q.put(StreamEvent(kind=kind, text=text))

                                reason = _field(choice, "finish_reason")
                                reason = getattr(reason, "value", reason)
                                if isinstance(reason, str) and reason.strip():
                                    finish_reason = reason.strip()

                            usage.update(_usage_dict(_field(data, "usage")))

                        check_abort()
                    except Exception as exc:
                        check_abort()
                        if (
                            not emitted_tokens
                            and idx + 1 < len(candidates)
                            and _stream_can_fallback(exc)
                        ):
                            continue
                        raise
                    finally:
                        close = getattr(stream, "close", None)
                        if callable(close):
                            with suppress(Exception):
                                close()

                    check_abort()
                    if usage:
                        ev_q.put(StreamEvent(kind=StreamEventKind.USAGE, usage=usage))
                    if finish_reason:
                        return StreamEvent(
                            kind=StreamEventKind.DONE,
                            finish_reason=finish_reason,
                            usage={**usage, "model": cand},
                        )
                    return StreamEvent(kind=StreamEventKind.EOF)

                raise RuntimeError("Mistral could not open a stream.")
            finally:
                ev_q.put(None)

        worker = None
        pending_rejection = None
        try:
            worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mistral-stream")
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
                    # Hold candidate rejections until we know whether fallback succeeds.
                    pending_rejection = event if event.status_code in {403, 404} else None
                    if pending_rejection is not None:
                        continue
                yield event

            try:
                terminal = future.result()
            except Exception:
                check_abort()
                if pending_rejection is not None:
                    yield pending_rejection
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
        images: list[Any] | None = None,
        system_prompt: str | None = None,
        history_messages: list[dict[str, str]] | None = None,
        model_override: str | None = None,
        on_activity=None,
    ) -> ProviderResponse:
        target = str(model_override or self.model or "mistral-medium-latest").strip()
        if self.client is not self._sdk_client or not (isinstance(Mistral, type) and isinstance(self.client, Mistral)):
            candidates = _candidate_models(target)
            for idx, cand in enumerate(candidates):
                messages = self._build_messages(
                    prompt,
                    images=images,
                    system_prompt=system_prompt,
                    history_messages=history_messages,
                    allow_vision=not cand.lower().startswith("codestral"),
                )
                try:
                    response = self.client.chat.complete(model=cand, messages=messages)
                    text = _extract_mistral_content_text(response.choices[0].message.content)
                    input_tokens, output_tokens = extract_sdk_usage_tokens(
                        response, prompt_text=prompt, output_text=text,
                    )
                    return ProviderResponse(
                        text=text,
                        model=cand,
                        provider="mistral",
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                    )
                except Exception as exc:
                    if idx + 1 < len(candidates) and _legacy_can_fallback(exc):
                        continue
                    raise
            raise RuntimeError("Mistral chat completion failed.")

        policy = get_deadline_policy(
            "frontier_reasoning" if target.lower().startswith("magistral") else "standard_cloud",
            hard_ceiling_sec=float(self.timeout or 0.0),
            handshake_sec=self.handshake_timeout,
        )
        attempt_id = f"mistral-{uuid4().hex}"
        abort_handle = AttemptAbortHandle(attempt_id=attempt_id)
        actual_model = target

        def stream_factory(handle: AttemptAbortHandle) -> Iterator[StreamEvent]:
            nonlocal actual_model
            for event in self.generate_stream(
                prompt,
                images=images,
                system_prompt=system_prompt,
                history_messages=history_messages,
                model_override=target,
                abort_handle=handle,
                timeout_policy=policy,
            ):
                if event.kind == StreamEventKind.DONE:
                    actual_model = event.usage.get("model") or target
                yield event

        runner = StreamRunner(
            attempt_id,
            provider="mistral",
            model=target,
            policy=policy,
            abort_handle=abort_handle,
            on_state_change=(lambda _snap: on_activity()) if on_activity is not None else None,
        )
        outcome = runner.execute(stream_factory)
        if outcome.state != LivenessState.COMPLETED:
            raise RuntimeError(outcome.error or f"Mistral stream did not complete: {outcome.state}")

        input_tokens, output_tokens = extract_sdk_usage_tokens(
            {"usage": outcome.usage}, prompt_text=prompt, output_text=outcome.text,
        )
        return ProviderResponse(
            text=outcome.text,
            model=actual_model,
            provider="mistral",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
