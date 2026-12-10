"""Carry headers a dependency wrote to the response the route actually sent.

A FastAPI dependency that declares ``response: Response`` receives a
throwaway *sub-response*. FastAPI copies its headers onto the final
response only when the endpoint returns **data**; when the endpoint returns
a ``Response`` of its own (``JSONResponse``, ``StreamingResponse``,
``RedirectResponse``…), the sub-response is dropped with everything the
dependency wrote to it. For three SDK dependencies that is a silent loss:
``make_token_dependency``'s ``Cache-Control: no-store`` (#978),
``make_rate_limit_dependency``'s ``RateLimit-*`` and
``make_csrf_token_dependency``'s ``Set-Cookie``.

The fix has to run where the final headers are: a dependency never sees the
response the endpoint builds, and FastAPI exposes no hook between building
it and sending it. :class:`DependencyHeadersMiddleware` is that place. Each
of those dependencies registers its sub-response in the ASGI scope through
:func:`carry_dependency_headers`; the middleware appends, on
``http.response.start``, every header of a registered sub-response that the
outgoing message does not already carry. When the endpoint returned data,
FastAPI already copied them and nothing is added.
"""

from __future__ import annotations

from typing import Final

from starlette.requests import HTTPConnection
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_SCOPE_KEY: Final[str] = "tempest.dependency_responses"
"""Scope key holding the sub-responses registered during this request."""


def carry_dependency_headers(connection: HTTPConnection, response: Response) -> None:
    """Register a dependency's sub-response for :class:`DependencyHeadersMiddleware`.

    The sub-response is kept by reference, so a header written to it after
    this call is carried too. Without the middleware installed this does
    nothing, and FastAPI's own merge (data-returning endpoints only) is all
    that applies.

    Args:
        connection (HTTPConnection): The request whose scope the middleware
            prepared.
        response (Response): The sub-response FastAPI injected into the
            dependency.
    """
    carriers = connection.scope.get(_SCOPE_KEY)
    if isinstance(carriers, list):
        carriers.append(response)


class DependencyHeadersMiddleware:
    """Put the headers SDK dependencies wrote on the response actually sent.

    Install it once and the headers written by
    :func:`~tempest_fastapi_sdk.api.make_token_dependency`
    (``Cache-Control: no-store``),
    :func:`~tempest_fastapi_sdk.api.make_rate_limit_dependency`
    (``RateLimit-*``) and
    :func:`~tempest_fastapi_sdk.api.make_csrf_token_dependency`
    (``Set-Cookie``) reach the client whatever the endpoint returns,
    including a ``JSONResponse`` or ``StreamingResponse`` it built itself,
    and an error response raised after the dependency ran.

    A header pair (name and value) already in the outgoing message is not
    added twice. A header the endpoint set with a **different** value is
    not replaced: both go out. For ``Cache-Control`` that is what keeps the
    guarantee, since a cache that sees ``no-store`` in any of them does not
    store the response.

    It is a plain ASGI middleware: the body streams through untouched, and
    lifespan and WebSocket connections pass straight through. Its position
    in the stack does not matter.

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
        """Prepare the scope and append carried headers to the response start.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): The ASGI ``receive`` callable.
            send (Send): The ASGI ``send`` callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        carriers: list[Response] = []
        scope[_SCOPE_KEY] = carriers

        async def send_with_carried_headers(message: Message) -> None:
            """Append the carried headers to ``http.response.start``.

            Args:
                message (Message): The ASGI message the app sends.
            """
            if message["type"] == "http.response.start" and carriers:
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                present: set[tuple[bytes, bytes]] = set(headers)
                for carrier in carriers:
                    for pair in carrier.raw_headers:
                        if pair not in present:
                            headers.append(pair)
                            present.add(pair)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_carried_headers)


__all__: list[str] = ["DependencyHeadersMiddleware", "carry_dependency_headers"]
