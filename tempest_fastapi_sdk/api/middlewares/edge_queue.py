"""Time a request waited between the proxy and the process.

Behind nginx (or another proxy) a request can sit in a queue before the
process accepts it, and :class:`~tempest_fastapi_sdk.api.LatencyMiddleware`
starts its clock only once the process has it. The proxy can stamp the
moment it received the request — nginx's ``$msec`` in
``proxy_set_header X-Request-Start "t=${msec}";`` — and the difference to
the process clock is the edge wait :class:`EdgeQueueMiddleware` records.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Final

from starlette.types import ASGIApp, Receive, Scope, Send

from tempest_fastapi_sdk.metrics.sink import MetricSink, report_sink_failure

DEFAULT_EDGE_QUEUE_HEADER: Final[str] = "X-Request-Start"
"""Header :class:`EdgeQueueMiddleware` reads by default."""

DEFAULT_EDGE_QUEUE_KEY: Final[str] = "http.edge_queue"
"""Key :class:`EdgeQueueMiddleware` records under by default (family ``http``)."""

DEFAULT_EDGE_QUEUE_MAX_MS: Final[float] = 60_000.0
"""Default ceiling: a larger wait is taken as clock drift and dropped."""

_TIMESTAMP_PREFIX: Final[str] = "t="


def edge_queue_ms(
    header: str | None,
    now: float,
    *,
    max_ms: float = DEFAULT_EDGE_QUEUE_MAX_MS,
) -> float | None:
    """Turn an ``X-Request-Start`` value into the edge wait in milliseconds.

    The value is epoch seconds with a fraction (nginx's ``$msec``:
    ``1735000000.123``), with or without the ``t=`` prefix. Anything that
    is not a measurement gives ``None``: a missing or malformed header, a
    stamp after ``now`` or a wait above ``max_ms`` — the last two mean the
    proxy's clock and the process's disagree.

    Args:
        header (str | None): The raw header value, or ``None`` when absent.
        now (float): The process clock, epoch seconds (``time.time()``).
        max_ms (float): Largest wait accepted, in milliseconds.

    Returns:
        float | None: The wait in milliseconds, or ``None``.

    Examples:
        >>> edge_queue_ms("t=1000.000", 1000.250)
        250.0
        >>> edge_queue_ms("1000.5", 1000.0) is None
        True
        >>> edge_queue_ms("soon", 1000.0) is None
        True
    """
    if header is None:
        return None
    raw = header.strip()
    if raw.startswith(_TIMESTAMP_PREFIX):
        raw = raw[len(_TIMESTAMP_PREFIX) :]
    try:
        stamp = float(raw)
    except ValueError:
        return None
    if not math.isfinite(stamp):
        return None
    waited_ms = (now - stamp) * 1000.0
    if waited_ms < 0 or waited_ms > max_ms:
        return None
    return round(waited_ms, 3)


class EdgeQueueMiddleware:
    """Record the wait between the proxy and the process in a metric sink.

    Pure ASGI. For each HTTP request it reads ``header``, computes the wait
    with :func:`edge_queue_ms` and calls ``sink.record(key, ms)`` before
    handing the request on. A request without a usable header is not
    recorded. The sink call is the only work: with
    :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` it updates an
    in-memory buffer, so no I/O happens inside the request. A sink that
    raises is logged and never fails the request.

    Add it as the outermost middleware (the last ``add_middleware``), so the
    reading is taken before any other middleware runs.

    The header is set by the proxy; a client can send one too. Configure
    the proxy to overwrite it (``proxy_set_header`` does), or the series
    reflects what clients claim.

    Attributes:
        sink (MetricSink): Where each wait is recorded.
        key (str): The metric key.
        header (str): The header read.
        max_ms (float): Largest wait accepted, in milliseconds.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        sink: MetricSink,
        key: str = DEFAULT_EDGE_QUEUE_KEY,
        header: str = DEFAULT_EDGE_QUEUE_HEADER,
        max_ms: float = DEFAULT_EDGE_QUEUE_MAX_MS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Configure the middleware.

        Args:
            app (ASGIApp): The wrapped ASGI application.
            sink (MetricSink): Where each wait is recorded.
            key (str): The metric key.
            header (str): The header carrying the proxy's timestamp.
            max_ms (float): Largest wait accepted, in milliseconds; a larger
                one is taken as clock drift and dropped.
            clock (Callable[[], float]): Epoch seconds; tests inject one.

        Raises:
            ValueError: When ``header`` or ``key`` is empty, or ``max_ms`` is
                not positive.
        """
        if not header or not key:
            raise ValueError("header and key must be non-empty")
        if max_ms <= 0:
            raise ValueError("max_ms must be > 0")
        self.app: ASGIApp = app
        self.sink: MetricSink = sink
        self.key: str = key
        self.header: str = header
        self.max_ms: float = float(max_ms)
        self._header_bytes: bytes = header.lower().encode("latin-1")
        self._clock: Callable[[], float] = clock

    def _header_value(self, scope: Scope) -> str | None:
        """Return the first value of the configured header.

        Args:
            scope (Scope): The HTTP scope.

        Returns:
            str | None: The value, or ``None`` when absent.
        """
        for name, value in scope.get("headers", ()):
            if name == self._header_bytes:
                return bytes(value).decode("latin-1")
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Record the edge wait, then run the app.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] == "http":
            waited_ms = edge_queue_ms(
                self._header_value(scope), self._clock(), max_ms=self.max_ms
            )
            if waited_ms is not None:
                try:
                    self.sink.record(self.key, waited_ms)
                except Exception:
                    report_sink_failure(self.sink)
        await self.app(scope, receive, send)


__all__: list[str] = [
    "DEFAULT_EDGE_QUEUE_HEADER",
    "DEFAULT_EDGE_QUEUE_KEY",
    "DEFAULT_EDGE_QUEUE_MAX_MS",
    "EdgeQueueMiddleware",
    "edge_queue_ms",
]
