"""Keep a response that depends on who reads it out of shared caches.

A route whose body changes with the reader (an ``is_favorite`` flag, a price
for that customer) has to say so: ``Cache-Control: private`` keeps a CDN or a
proxy from storing it, and ``Vary`` tells the browser cache which request
header selects the variant. Writing both on an injected ``Response`` covers
the ``2xx`` only — an exception handler builds a new response, so the ``404``
of the same route leaves without them and a shared cache may store it.

:func:`mark_private_response` marks the **request**, usually from the
dependency that resolves the reader, and :class:`PrivateResponseMiddleware`
writes the headers on whatever response goes out for it.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Final

from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_SCOPE_KEY: Final[str] = "tempest.private_response_vary"
"""Scope key of the ``Vary`` names collected during this request.

A mutable list the middleware creates, so a mark made through a copy of the
scope (a mounted app, another middleware) still reaches it."""

_SHARED_DIRECTIVES: Final[frozenset[str]] = frozenset({"public", "s-maxage"})
"""``Cache-Control`` directives that let a shared cache store the response."""


def mark_private_response(
    connection: HTTPConnection,
    *,
    vary: Collection[str] | None = None,
) -> None:
    """Declare that the response to this request depends on who reads it.

    Call it from the dependency that resolves the reader, **before** anything
    in it that can refuse the request, so the refusal is marked too. Without
    :class:`PrivateResponseMiddleware` installed this does nothing.

    Marking twice adds up: ``Vary`` lists the names of every call.

    Args:
        connection (HTTPConnection): The request being served.
        vary (Collection[str] | None): Request headers that select the
            variant. ``None`` (default) uses ``Authorization``, plus
            ``Cookie`` when this request has no ``Authorization`` and does
            send cookies, which is when the SDK's auth dependencies read the
            token from a cookie. A service that delivers the token by cookie
            should pass ``("Authorization", "Cookie")``, so the response to
            a visitor with no cookie yet varies on it as well.

    Examples:
        >>> from starlette.requests import Request
        >>> scope = {"type": "http", "headers": [(b"cookie", b"access_token=x")]}
        >>> scope["tempest.private_response_vary"] = []
        >>> mark_private_response(Request(scope))
        >>> scope["tempest.private_response_vary"]
        ['Authorization', 'Cookie']
    """
    names: list[str] | None = connection.scope.get(_SCOPE_KEY)
    if names is None:
        return
    if vary is None:
        by_cookie = (
            "authorization" not in connection.headers and "cookie" in connection.headers
        )
        vary = ("Authorization", "Cookie") if by_cookie else ("Authorization",)
    names.extend(vary)


def _private_cache_control(value: str | None) -> str:
    """Return ``value`` as a ``Cache-Control`` that no shared cache may store.

    Args:
        value (str | None): The header the response already carries.

    Returns:
        str: ``value`` untouched when it already says ``no-store`` or
        ``private``; otherwise ``private`` followed by its directives, minus
        the ones that address shared caches.
    """
    directives = [part.strip() for part in (value or "").split(",") if part.strip()]
    names = {part.split("=", 1)[0].strip().lower() for part in directives}
    if value is not None and names & {"no-store", "private"}:
        return value
    kept = [
        part
        for part in directives
        if part.split("=", 1)[0].strip().lower() not in _SHARED_DIRECTIVES
    ]
    return ", ".join(["private", *kept])


def _merged_vary(value: str | None, names: Collection[str]) -> str:
    """Add header names to a ``Vary`` value.

    Args:
        value (str | None): The header the response already carries.
        names (Collection[str]): The names to add.

    Returns:
        str: The names of both, each once ignoring case, in order.
        ``*`` already covers every header and is returned alone.
    """
    present = [part.strip() for part in (value or "").split(",") if part.strip()]
    if "*" in present:
        return "*"
    merged: dict[str, str] = {}
    for name in (*present, *names):
        merged.setdefault(name.lower(), name)
    return ", ".join(merged.values())


class PrivateResponseMiddleware:
    """Write ``Cache-Control: private`` and ``Vary`` on marked requests.

    A request marked with :func:`mark_private_response` gets both headers on
    the response that actually goes out: the ``2xx``, a ``4xx`` built by an
    exception handler, a ``304``, and the ``500`` of an unhandled exception
    when :func:`~tempest_fastapi_sdk.api.register_exception_handlers` is
    installed (without it Starlette renders that one outside every
    middleware). A request nobody marked is left alone.

    What the route already set is merged, not duplicated: ``no-store`` and
    ``private`` stay as they are, ``public`` and ``s-maxage`` are dropped in
    favor of ``private``, and other directives (``max-age``) are kept.
    Names already in ``Vary`` are not repeated.

    It is a plain ASGI middleware: the body streams through untouched, and
    lifespan and WebSocket connections pass straight through. Its position
    among the user middlewares matters only next to
    :class:`~tempest_fastapi_sdk.api.ResponseCacheMiddleware`: added **before**
    it, the cache sees ``private`` and never stores the marked response, but
    sends no ``ETag`` for it either; added after, the marked response keeps
    its ``ETag`` / ``304`` and the store decides by credential headers alone.

    Attributes:
        app (ASGIApp): The wrapped ASGI app.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``.

        Args:
            app (ASGIApp): The wrapped ASGI app.
        """
        self.app: ASGIApp = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Collect the marks and write the headers on the response start.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): The ASGI ``receive`` callable.
            send (Send): The ASGI ``send`` callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        names: list[str] = []
        scope[_SCOPE_KEY] = names

        async def send_private(message: Message) -> None:
            """Merge the headers into ``http.response.start``.

            Args:
                message (Message): The ASGI message the app sends.
            """
            if message["type"] == "http.response.start" and names:
                headers = MutableHeaders(raw=list(message.get("headers", [])))
                control = ", ".join(headers.getlist("cache-control")) or None
                varying = ", ".join(headers.getlist("vary")) or None
                del headers["cache-control"]
                del headers["vary"]
                headers["Cache-Control"] = _private_cache_control(control)
                headers["Vary"] = _merged_vary(varying, names)
                message = {**message, "headers": headers.raw}
            await send(message)

        await self.app(scope, receive, send_private)


__all__: list[str] = ["PrivateResponseMiddleware", "mark_private_response"]
