"""Monitored httpx transport: byte-level wire activity + abort propagation.

Design notes for httpx 0.28.1 on Windows 11:
- `read=None` on the client timeout (or a generous socket read) because
  `StreamRunner` + `AttemptAbortHandle` enforce policy deadlines themselves.
- Windows keepalive: we only pass *standard* `socket_options` tuples so
  an invalid option can never break a normal HTTPS request. The
  `SIO_KEEPALIVE_VALS` ioctl is exposed as a best-effort helper
  (`_try_apply_windows_keepalive`) because httpx does not surface the
  underlying socket in a stable way.
"""
from __future__ import annotations

import os
import socket
import threading
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterable

import httpx

from .attempt import AttemptAbortHandle, StreamAbortedError

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _parse_retry_after_sec(headers: Any) -> float | None:
    """Parse an HTTP `Retry-After` header (seconds or HTTP-date) into seconds."""
    try:
        raw = headers.get("retry-after") if headers is not None else None
    except Exception:
        return None
    if not raw:
        return None
    try:
        return max(0.0, float(str(raw).strip()))
    except (TypeError, ValueError):
        pass
    try:
        dt = parsedate_to_datetime(str(raw).strip())
        if dt is None:
            return None
        import time as _time
        return max(0.0, dt.timestamp() - _time.time())
    except Exception:
        return None

def _default_socket_options() -> list[tuple[int, int, int]] | None:
    """Safe cross-platform socket options. Never raise."""
    try:
        return [
            (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),
            (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1),
        ]
    except BaseException:
        return None

def _try_apply_windows_keepalive(sock: Any) -> None:
    """Best-effort `SIO_KEEPALIVE_VALS` ioctl. Never raises.

    Exposed for callers that happen to have live socket access; httpx 0.28.1
    does not hand us the per-connection socket, so this is not wired into the
    transport automatically. Passing `socket_options=(SOL_SOCKET, SO_KEEPALIVE, 1)`
    is sufficient to enable kernel keepalives on Windows.
    """
    if os.name != "nt":
        return
    try:
        sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 30_000, 10_000))
    except BaseException:
        pass

# --------------------------------------------------------------------------- #
# MonitoredByteStream
# --------------------------------------------------------------------------- #
class MonitoredByteStream(httpx.SyncByteStream):
    """Wraps an inner `SyncByteStream`, invoking `on_wire_bytes(len(chunk))` on
    every yielded chunk BEFORE SDK SSE parsers strip `: ping` comment lines.
    """

    def __init__(
        self,
        inner: Any,
        abort_handle: AttemptAbortHandle | None = None,
        *,
        on_wire_bytes: Callable[[int], None] | None = None,
        on_close: Callable[["MonitoredByteStream"], None] | None = None,
    ) -> None:
        self._inner = inner
        self._abort = abort_handle
        self._on_wire = on_wire_bytes
        self._on_close = on_close
        self._closed = False
        self._lock = threading.Lock()

    def __iter__(self) -> Iterable[bytes]:
        if self._abort is not None and self._abort.is_fenced():
            raise StreamAbortedError(
                "stream aborted before iteration",
                attempt_id=getattr(self._abort, "attempt_id", ""),
            )
        try:
            for chunk in self._inner:
                if self._abort is not None and self._abort.is_fenced():
                    raise StreamAbortedError(
                        "stream aborted mid-iteration",
                        attempt_id=getattr(self._abort, "attempt_id", ""),
                    )
                if self._on_wire is not None:
                    try:
                        # Emit even for empty chunks; `: ping` SSE comments surface here.
                        self._on_wire(len(chunk) if chunk is not None else 0)
                    except BaseException:
                        pass
                yield chunk
        finally:
            self.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            closer = getattr(self._inner, "close", None)
            if callable(closer):
                closer()
        except BaseException:
            pass
        cb = self._on_close
        if cb is not None:
            try:
                cb(self)
            except BaseException:
                pass

# --------------------------------------------------------------------------- #
# MonitoredHTTPTransport
# --------------------------------------------------------------------------- #
class MonitoredHTTPTransport(httpx.HTTPTransport):
    """Wraps each response stream with `MonitoredByteStream` and emits
    HEADERS_RECEIVED-equivalent callbacks as soon as headers land.
    """

    def __init__(
        self,
        *,
        abort_handle: AttemptAbortHandle | None = None,
        on_headers: Callable[[int, dict[str, str], float | None], None] | None = None,
        on_wire_bytes: Callable[[int], None] | None = None,
        verify: Any = True,
        cert: Any = None,
        trust_env: bool = True,
        http1: bool = True,
        http2: bool = False,
        limits: Any = None,
        proxy: Any = None,
        uds: str | None = None,
        local_address: str | None = None,
        retries: int = 0,
        socket_options: Any = None,
    ) -> None:
        self._abort_handle = abort_handle
        self._on_headers_cb = on_headers
        self._on_wire_cb = on_wire_bytes

        safe_opts = socket_options if socket_options is not None else _default_socket_options()

        kwargs: dict[str, Any] = {
            "verify": verify,
            "cert": cert,
            "trust_env": trust_env,
            "http1": http1,
            "http2": http2,
            "retries": retries,
        }
        if limits is not None:
            kwargs["limits"] = limits
        if proxy is not None:
            kwargs["proxy"] = proxy
        if uds is not None:
            kwargs["uds"] = uds
        if local_address is not None:
            kwargs["local_address"] = local_address
        if safe_opts is not None:
            try:
                super().__init__(socket_options=safe_opts, **kwargs)
                return
            except TypeError:
                # Older httpx/httpcore signature; retry without socket_options.
                pass
            except BaseException:
                # socket_options were rejected; degrade to default transport.
                pass
        super().__init__(**kwargs)

    # ------------------------------------------------------------------ #
    def _unregister(self, stream: MonitoredByteStream) -> None:
        if self._abort_handle is not None:
            try:
                self._abort_handle.detach_stream(stream)
            except BaseException:
                pass

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)

        # Headers are already in memory when super() returns.
        if self._on_headers_cb is not None:
            try:
                self._on_headers_cb(
                    int(response.status_code),
                    {str(k).lower(): str(v) for k, v in response.headers.items()},
                    _parse_retry_after_sec(response.headers),
                )
            except BaseException:
                pass

        inner = getattr(response, "stream", None)
        if inner is not None and not isinstance(inner, MonitoredByteStream):
            wrapped = MonitoredByteStream(
                inner,
                self._abort_handle,
                on_wire_bytes=self._on_wire_cb,
                on_close=self._unregister,
            )
            try:
                response.stream = wrapped
            except BaseException:
                # Some httpx builds expose `stream` via a read-only property.
                pass
            else:
                if self._abort_handle is not None:
                    try:
                        self._abort_handle.attach_stream(wrapped)
                    except BaseException:
                        pass

        return response

# --------------------------------------------------------------------------- #
# Client factory
# --------------------------------------------------------------------------- #
def create_monitored_httpx_client(
    *,
    abort_handle: AttemptAbortHandle | None = None,
    on_headers: Callable[[int, dict[str, str], float | None], None] | None = None,
    on_wire_bytes: Callable[[int], None] | None = None,
    connect_timeout: float = 20.0,
    write_idle_timeout: float = 60.0,
    socket_read: float | None = None,   # None = disabled; StreamRunner enforces policy
    pool_timeout: float = 5.0,
    **transport_kwargs: Any,
) -> httpx.Client:
    """Build a monitored `httpx.Client` whose deadlines come from the runner.

    `read=None` is intentional: `StreamRunner` + `AttemptAbortHandle` enforce
    the whole deadline policy themselves, and httpx should never time a long
    silent-thinking stream out from underneath us.
    """
    transport = MonitoredHTTPTransport(
        abort_handle=abort_handle,
        on_headers=on_headers,
        on_wire_bytes=on_wire_bytes,
        **transport_kwargs,
    )
    timeout = httpx.Timeout(
        connect=float(connect_timeout),
        read=socket_read,            # None disables socket read timeout
        write=float(write_idle_timeout),
        pool=float(pool_timeout),
    )
    client = httpx.Client(transport=transport, timeout=timeout)
    if abort_handle is not None:
        try:
            abort_handle.attach_client(client)
        except BaseException:
            pass
    return client
