"""Graceful-shutdown helper: drain in-flight requests before exit.

When an orchestrator (Kubernetes, a process manager) wants a replica
gone, it sends ``SIGTERM`` and, after a grace period, ``SIGKILL``. If a
request is still mid-flight when the worker dies, that request is
severed — a 502 the client sees as a flaky API.

``GracefulShutdownMiddleware`` smooths the window:

1. Once **draining**, new requests get ``503 Service Unavailable`` with a
   ``Retry-After`` header, so a load balancer in front quickly stops
   routing here and the client retries elsewhere.
2. In-flight requests are **counted**; :meth:`wait_drained` blocks until
   they finish (or a timeout), so shutdown can wait them out instead of
   severing them.

You hold the instance and wire :meth:`wrap` into the app as a pure ASGI
layer (:meth:`dispatch` still serves the older ``BaseHTTPMiddleware``
wiring, at its per-request cost). Under
uvicorn, **where** you call :meth:`begin_drain` decides whether the 503
ever goes out. On ``SIGTERM`` uvicorn closes its listener at once, waits
for in-flight requests itself (bounded by ``--timeout-graceful-shutdown``)
and only then runs the lifespan shutdown — so a ``begin_drain`` there finds
no request left to refuse. Trigger draining **before** ``SIGTERM`` instead,
from a signal uvicorn does not use, sent by the orchestrator's pre-stop
hook (``kill -USR1 1 && sleep 15``)::

    import signal

    from fastapi import FastAPI

    from tempest_fastapi_sdk.api.middlewares.graceful import (
        GracefulShutdownMiddleware,
    )

    shutdown = GracefulShutdownMiddleware(drain_timeout=25.0)

    app = FastAPI()
    app.add_middleware(shutdown.wrap)
    shutdown.install_signal_handlers((signal.SIGUSR1,))

Set the orchestrator's grace period above the pre-stop ``sleep`` plus
uvicorn's ``--timeout-graceful-shutdown``.

!!! warning "SIGTERM and SIGINT belong to your server"
    uvicorn installs its own ``SIGTERM`` / ``SIGINT`` handlers, so do not
    hook those through :meth:`install_signal_handlers` under uvicorn —
    hook a signal it leaves alone (``SIGUSR1``). The method chains the
    previous handler via :func:`signal.signal` and is a no-op off the
    main thread.
"""

from __future__ import annotations

import asyncio
import logging
import signal
from typing import TYPE_CHECKING, Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares._exempt import PathExemption

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from starlette.requests import Request
    from starlette.responses import Response

logger = logging.getLogger("tempest_fastapi_sdk.api.graceful")


class GracefulShutdownMiddleware:
    """Track in-flight requests and reject new ones with 503 while draining.

    Wire :meth:`wrap` via ``app.add_middleware(shutdown.wrap)`` and call
    :meth:`begin_drain` while the server still accepts connections —
    under uvicorn that means before ``SIGTERM``, since the lifespan
    shutdown runs after the listener closed and in-flight requests
    finished (see the module docstring).

    Attributes:
        drain_timeout (float): Seconds :meth:`wait_drained` waits for
            in-flight requests before giving up.
        retry_after (int): ``Retry-After`` header value on the 503s
            served while draining.
    """

    def __init__(
        self,
        *,
        drain_timeout: float = 30.0,
        retry_after: int = 5,
        exempt_paths: Sequence[str] = (),
        exempt_prefixes: Sequence[str] = (),
    ) -> None:
        """Initialize the helper.

        Args:
            drain_timeout (float): Max seconds to wait for in-flight
                requests in :meth:`wait_drained`. Defaults to ``30.0``.
            retry_after (int): ``Retry-After`` seconds advertised on the
                503 served while draining. Defaults to ``5``.
            exempt_paths (Sequence[str]): Exact paths that keep being
                served during drain. Usually unnecessary — letting health
                endpoints return 503 is what makes a load balancer
                deregister the instance. Defaults to none.
            exempt_prefixes (Sequence[str]): Path **prefixes** that keep
                being served during drain. ``("/api/sse",)`` covers
                ``/api/sse/stream``. Matching is textual, so it also covers
                ``/api/sse-legacy``.
        """
        self.drain_timeout: float = drain_timeout
        self.retry_after: int = retry_after
        self._exempt: PathExemption = PathExemption(
            paths=exempt_paths, prefixes=exempt_prefixes
        )
        self._in_flight: int = 0
        self._draining: bool = False
        self._idle: asyncio.Event = asyncio.Event()
        self._idle.set()

    @property
    def in_flight(self) -> int:
        """Return the number of requests currently being served.

        Returns:
            int: The in-flight request count.
        """
        return self._in_flight

    @property
    def is_draining(self) -> bool:
        """Return whether draining has begun.

        Returns:
            bool: ``True`` once :meth:`begin_drain` (or a signal) fired.
        """
        return self._draining

    def _refusal(self) -> JSONResponse:
        """Build the ``503`` served to a new request while draining.

        Returns:
            JSONResponse: The refusal, with ``Retry-After`` and
            ``Connection: close``.
        """
        return JSONResponse(
            {"detail": "Server is shutting down."},
            status_code=503,
            headers={
                "Retry-After": str(self.retry_after),
                "Connection": "close",
            },
        )

    def _enter(self) -> None:
        """Count one more request as in flight."""
        self._in_flight += 1
        self._idle.clear()

    def _leave(self) -> None:
        """Count one request as finished, waking :meth:`wait_drained` at zero."""
        self._in_flight -= 1
        if self._in_flight == 0:
            self._idle.set()

    def wrap(self, app: ASGIApp, /) -> ASGIApp:
        """Wrap ``app`` in a pure ASGI layer driven by this instance.

        Pass the bound method straight to Starlette:
        ``app.add_middleware(shutdown.wrap)``. Starlette calls it with the
        downstream app when it builds the stack, so the instance you hold
        stays the one that counts requests and flips into draining.

        A request counts as in flight until its last body chunk is sent,
        streamed responses included. Lifespan and websocket scopes pass
        through uncounted and are never refused.

        Args:
            app (ASGIApp): The downstream ASGI application.

        Returns:
            ASGIApp: The wrapped application.
        """

        async def _graceful(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await app(scope, receive, send)
                return
            if self._draining and not self._exempt.matches(scope.get("path", "")):
                await self._refusal()(scope, receive, send)
                return
            self._enter()
            try:
                await app(scope, receive, send)
            finally:
                self._leave()

        return _graceful

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Starlette ``BaseHTTPMiddleware`` dispatch hook.

        Kept for apps wired with
        ``app.add_middleware(BaseHTTPMiddleware, dispatch=shutdown.dispatch)``;
        :meth:`wrap` does the same job as pure ASGI without the per-request
        cost of ``BaseHTTPMiddleware``. Serves ``503`` for new non-exempt
        requests once draining; otherwise counts the request as in-flight
        until the response headers are ready.

        Args:
            request (Request): The incoming request.
            call_next (Callable[[Request], Awaitable[Response]]): The
                downstream handler.

        Returns:
            Response: The downstream response, or a ``503`` while
            draining.
        """
        if self._draining and not self._exempt.matches(request.url.path):
            return self._refusal()
        self._enter()
        try:
            return await call_next(request)
        finally:
            self._leave()

    def begin_drain(self) -> None:
        """Flip into draining mode (idempotent).

        New non-exempt requests get ``503`` from now on. Call it while the
        server still accepts connections (under uvicorn: before
        ``SIGTERM``, e.g. from a ``SIGUSR1`` handler that a pre-stop hook
        fires); from the lifespan shutdown it refuses nothing.
        """
        if not self._draining:
            self._draining = True
            logger.info("graceful shutdown: draining (in-flight=%d)", self._in_flight)

    async def wait_drained(self) -> bool:
        """Wait until in-flight requests finish or the timeout elapses.

        Returns:
            bool: ``True`` if everything drained in time, ``False`` if
            :attr:`drain_timeout` elapsed with requests still running.
        """
        if self._in_flight == 0:
            return True
        try:
            await asyncio.wait_for(self._idle.wait(), timeout=self.drain_timeout)
            return True
        except TimeoutError:
            logger.warning(
                "graceful shutdown: drain timed out with %d request(s) in flight",
                self._in_flight,
            )
            return False

    def install_signal_handlers(
        self, signals: Sequence[int] = (signal.SIGTERM, signal.SIGINT)
    ) -> None:
        """Chain a drain trigger onto the given signals via ``signal.signal``.

        Under uvicorn, hook a signal uvicorn leaves alone (``SIGUSR1``),
        not the default ``SIGTERM`` / ``SIGINT`` it handles itself. The
        defaults are for servers that do **not** manage signals. Best-effort:
        a no-op when called off the main thread.

        Args:
            signals (Sequence[int]): Signals to hook. Defaults to
                ``SIGTERM`` and ``SIGINT``.
        """
        for sig in signals:
            previous = signal.getsignal(sig)

            def _handler(signum: int, frame: Any, _previous: Any = previous) -> None:
                self.begin_drain()
                if callable(_previous):
                    _previous(signum, frame)

            try:
                signal.signal(sig, _handler)
            except (ValueError, OSError):  # pragma: no cover - non-main thread
                logger.debug("could not install handler for signal %s", sig)


__all__: list[str] = [
    "GracefulShutdownMiddleware",
]
