"""``BodySizeLimitMiddleware`` — reject oversize request bodies early.

Without an upstream WAF / nginx body-size limit, a malicious
client can POST gigabytes of data before FastAPI's parsers reject
it — wasting bandwidth and RAM and leaving the worker pinned for
seconds. This middleware short-circuits the request at the ASGI
layer the moment ``Content-Length`` exceeds the configured cap,
or if the streamed body grows past it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_BODY_REJECTED_SCOPE_KEY: Final[str] = "tempest.body_size_rejected"
"""Scope key set once :class:`BodySizeLimitMiddleware` answered the ``413``.

The streaming guard answers and then reports ``http.disconnect``, so a
handler reading the body raises ``ClientDisconnect``. That exception is the
middleware's own doing, not a server error:
:class:`~tempest_fastapi_sdk.api.ErrorEnvelopeMiddleware`, which sits inside
this middleware, reads the key to let it through without logging it or
calling ``on_server_error``, and this middleware then drops it (#973).
"""


class BodySizeLimitMiddleware:
    """Pure ASGI middleware enforcing ``max_bytes`` per request.

    Two checks happen:

    1. **Header check** — ``Content-Length`` greater than the cap
       short-circuits immediately with a ``413`` response. This
       catches the common case where the client knows the size.
    2. **Streaming check** — for chunked / unknown-length uploads
       the middleware tracks bytes seen in the ``http.request``
       messages and aborts once the cap is crossed.

    A route that needs another ceiling gets it through ``overrides``: the
    upload endpoint accepts up to its own cap and is still refused above
    it. ``overrides`` match by prefix, so the routes beneath inherit the cap;
    ``exact_overrides`` match one path only. ``exclude_paths`` is the
    stronger tool — an excluded path has **no** ceiling here, so it fits only
    a route that enforces its own limit.

    Attributes:
        app (ASGIApp): The wrapped ASGI app.
        max_bytes (int): The cap of a path no override matches.
        exclude_paths (tuple[str, ...]): Path prefixes without a cap.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int,
        exclude_paths: tuple[str, ...] = (),
        overrides: Mapping[str, int] | None = None,
        exact_overrides: Mapping[str, int] | None = None,
        error_message: str = "Request body too large.",
        error_code: str = "REQUEST_BODY_TOO_LARGE",
    ) -> None:
        """Initialize.

        Args:
            app (ASGIApp): The wrapped ASGI app.
            max_bytes (int): Hard cap on the request body in bytes.
                ``0`` disables the check (do not ship to production).
            exclude_paths (tuple[str, ...]): Path prefixes that
                bypass the limit, an ``overrides`` entry included. Match
                is ``startswith`` so the more specific the better.
            overrides (Mapping[str, int] | None): Path prefix to the cap,
                in bytes, that replaces ``max_bytes`` beneath it. The
                longest matching prefix wins, so ``{"/api": 1_000,
                "/api/uploads": 5_000}`` gives ``/api/uploads/avatar``
                5000. ``0`` lifts the cap for that prefix, as it does in
                ``max_bytes``; with ``max_bytes=0``, only the overrides
                are enforced. Match is ``startswith``, like
                ``exclude_paths``.
            exact_overrides (Mapping[str, int] | None): Path to the cap, in
                bytes, for that path alone. Read before ``overrides``, and
                a trailing slash is ignored on both sides:
                ``{"/api/profiles": N}`` covers ``/api/profiles`` and
                ``/api/profiles/``, not ``/api/profiles/settings``. The
                path is the one of the request, not the route template:
                ``/orders/{id}/photo`` never matches.
            error_message (str): ``detail`` of the ``413`` envelope. Prose
                for humans — clients branch on ``code``.
            error_code (str): ``code`` of the ``413`` envelope, the stable
                identifier a client branches on.
        """
        self.app: ASGIApp = app
        self.max_bytes: int = max_bytes
        self.exclude_paths: tuple[str, ...] = exclude_paths
        self._overrides: tuple[tuple[str, int], ...] = tuple(
            sorted(
                (overrides or {}).items(),
                key=lambda item: len(item[0]),
                reverse=True,
            )
        )
        self._exact_overrides: dict[str, int] = {
            self._without_trailing_slash(path): limit
            for path, limit in (exact_overrides or {}).items()
        }
        self._error_message: str = error_message
        self._error_code: str = error_code

    def _is_excluded(self, path: str) -> bool:
        """Return ``True`` when ``path`` matches one of the exclusions."""
        return any(path.startswith(prefix) for prefix in self.exclude_paths)

    @staticmethod
    def _without_trailing_slash(path: str) -> str:
        """Return the form ``exact_overrides`` compares.

        Args:
            path (str): A request path or a declared one.

        Returns:
            str: ``path`` with no trailing slash; ``/`` stays ``/``.
        """
        return path.rstrip("/") or "/"

    def _limit_for(self, path: str) -> int:
        """Return the cap that applies to a path.

        Args:
            path (str): The request path.

        Returns:
            int: The cap of the exact override, else of the longest
            matching prefix, else ``max_bytes``. Zero or less means no cap.
        """
        if self._exact_overrides:
            exact = self._exact_overrides.get(self._without_trailing_slash(path))
            if exact is not None:
                return exact
        for prefix, limit in self._overrides:
            if path.startswith(prefix):
                return limit
        return self.max_bytes

    async def _reject(self, send: Send, max_bytes: int | None = None) -> None:
        """Emit a 413 ``Payload Too Large`` response.

        The body is ``{"detail": <error_message>, "code": <error_code>,
        "details": {"max_bytes": <the cap that refused the request>}}``.

        Called with ``send`` alone when the cap is ``max_bytes``: services
        replaced this method to translate the message before
        ``error_message`` existed, and their ``_reject(self, send)`` keeps
        working until they turn ``overrides`` on.

        Args:
            send (Send): The ASGI send callable.
            max_bytes (int | None): The override that refused the request;
                ``None`` for the default cap.
        """
        response = JSONResponse(
            status_code=413,
            content={
                "detail": self._error_message,
                "code": self._error_code,
                "details": {
                    "max_bytes": self.max_bytes if max_bytes is None else max_bytes
                },
            },
        )
        await response({"type": "http"}, self._noop_receive, send)

    async def _refuse(self, send: Send, limit: int) -> None:
        """Answer the 413 for the cap that was crossed.

        Args:
            send (Send): The ASGI send callable.
            limit (int): The cap that applied to the request.
        """
        if limit == self.max_bytes:
            await self._reject(send)
        else:
            await self._reject(send, limit)

    @staticmethod
    async def _noop_receive() -> Message:
        """Receive stub for handlers that don't read the body."""
        return {"type": "http.request", "body": b"", "more_body": False}

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        """Enforce the limit on every HTTP request.

        Two passes, because neither alone is sufficient. The first is a fast
        path on ``Content-Length``: an honest client declares the size up
        front and gets rejected without a byte being read. The second wraps
        ``receive`` and counts what actually arrives, which is what catches a
        chunked or lying request whose header cannot be trusted.

        When the streaming guard trips, the 413 is emitted **at that moment**
        — the app is still reading the body, so no response has begun and the
        answer is ours to give. Only then does ``receive`` report
        ``http.disconnect``, which unwinds the handler while telling it the
        body ended.

        Everything the app sends afterwards is dropped. It has to be: the
        request is already answered, and a second ``http.response.start`` is
        not ignored by the server — uvicorn raises ``RuntimeError: Response
        already started``. Emitting the 413 in a ``finally`` instead, as this
        used to, hit exactly that whenever the app answered on its own, and
        FastAPI does answer: it converts the ``ClientDisconnect`` raised while
        parsing a declared body into a ``400``. So the choice is between one
        413 and a 400 followed by a crash.

        A handler that never reads the body is the one case the guard cannot
        pre-empt — it answers before the counting has anything to say, and
        that response stands. Nothing oversized was processed there either
        way, since the bytes were counted and discarded rather than consumed.

        A handler that does read the body gets ``ClientDisconnect`` from that
        ``http.disconnect``. Once the 413 went out, that exception is ours,
        not the application's: it is dropped here instead of reaching the
        ASGI server, which logged it as an unhandled exception with a
        traceback on every oversized upload (#973). The scope is marked
        under ``"tempest.body_size_rejected"`` so
        :class:`~tempest_fastapi_sdk.api.ErrorEnvelopeMiddleware` lets it through
        without logging it either. Any other exception, or a
        ``ClientDisconnect`` before the 413, propagates as before.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        limit: int = self._limit_for(path)
        if limit <= 0 or self._is_excluded(path):
            await self.app(scope, receive, send)
            return

        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value.decode("latin-1"))
                except ValueError:
                    declared = 0
                if declared > limit:
                    await self._refuse(send, limit)
                    return
                break

        seen = 0
        answered = False
        response_started = False

        async def _guarded_receive() -> Message:
            nonlocal seen, answered
            message = await receive()
            if message["type"] != "http.request":
                return message
            body = message.get("body", b"")
            seen += len(body)
            if seen > limit and not answered:
                if not response_started:
                    answered = True
                    scope[_BODY_REJECTED_SCOPE_KEY] = True
                    await self._refuse(send, limit)
                return {"type": "http.disconnect"}
            return message

        async def _guarded_send(message: Message) -> None:
            nonlocal response_started
            if answered:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, _guarded_receive, _guarded_send)
        except ClientDisconnect:
            if not answered:
                raise


__all__: list[str] = [
    "BodySizeLimitMiddleware",
]
