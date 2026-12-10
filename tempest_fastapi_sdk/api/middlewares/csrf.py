"""``CSRFMiddleware`` — double-submit cookie pattern for state changes.

CSRF (cross-site request forgery) lets a third-party site trigger
authenticated POST/PUT/PATCH/DELETE requests through a victim's
browser, because cookies (the auth token) are sent automatically.
The classic defense is the **double-submit cookie**:

1. On any GET, the server issues a cookie ``csrf_token`` with a
   random opaque value.
2. The frontend reads that cookie and echoes the value as a header
   (``X-CSRF-Token``) on every mutating request.
3. The middleware rejects mutating requests where the header is
   missing or does not match the cookie — third-party sites can't
   read the cookie (same-origin policy), so they can't forge the
   header.

This works **without server-side storage**: the cookie + header
are the entire ceremony.

JWT bearer auth (``Authorization: Bearer …``) is **not** subject to
CSRF because browsers don't auto-attach it. The middleware can
therefore be opted out per route, or scoped to cookie-auth admin
endpoints only.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from typing import Literal

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from tempest_fastapi_sdk.api.middlewares.dependency_headers import (
    carry_dependency_headers,
)
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal

CSRF_COOKIE_NAME: str = "csrf_token"
"""Default cookie holding the CSRF token."""

CSRF_HEADER_NAME: str = "X-CSRF-Token"
"""Default header the client echoes the cookie value into."""

_UNSAFE_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
"""HTTP verbs the middleware guards. GET/HEAD/OPTIONS pass through."""


def generate_csrf_token(n_bytes: int = 32) -> str:
    """Mint a fresh CSRF token.

    Args:
        n_bytes (int): Entropy bytes. 32 yields a 43-char URL-safe
            string; bring this above 16 to stay above the
            birthday-bound on the cookie set.

    Returns:
        str: URL-safe base64 token without padding.
    """
    return secrets.token_urlsafe(n_bytes)


def make_csrf_token_dependency(
    *,
    cookie_name: str = CSRF_COOKIE_NAME,
    secure: bool = True,
    samesite: Literal["lax", "strict", "none"] = "lax",
    max_age: int | None = None,
) -> Callable[[Request, Response], str]:
    """Build a FastAPI dependency that issues + returns the CSRF token.

    Use this on the route that renders the login page (or the HTML shell
    that triggers form submissions). It returns the token so the template
    can embed it as a hidden input, and when the cookie is absent it
    **sets** it on the outgoing response — the double-submit check needs
    both halves, and a dependency that only returned the value left the
    cookie missing, so every later ``POST`` answered ``403``.

    An empty cookie (``csrf_token=``) counts as absent, as it does in
    :class:`CSRFMiddleware`: a fresh token is minted and set. Reusing it
    returned ``""`` without a ``Set-Cookie``, and the client stayed locked
    out with ``403`` until the cookie was deleted by hand (#983).

    The cookie is deliberately **not** ``HttpOnly``: a browser client has
    to read it to echo the value in the ``X-CSRF-Token`` header, which is
    the whole double-submit mechanism. That is safe as long as the value
    is only a CSRF token — never put anything else in this cookie.

    Args:
        cookie_name (str): Cookie key — must match
            ``CSRFMiddleware(cookie_name=…)``.
        secure (bool): Emit the ``Secure`` flag. Keep ``True`` in
            production; set ``False`` only for a plain-HTTP dev server.
        samesite (Literal["lax", "strict", "none"]): ``SameSite``
            policy. ``"none"`` requires ``secure=True``.
        max_age (int | None): Cookie lifetime in seconds. ``None``
            (default) makes it a session cookie.

    Returns:
        Callable[[Request, Response], str]: FastAPI dependency.
    """

    def _ensure_token(request: Request, response: Response) -> str:
        """Return the cookie's CSRF token, minting one when absent or empty.

        Notes:
            FastAPI copies the ``Set-Cookie`` onto the final response only
            when the handler returns data. A handler that returns its own
            ``Response`` gets it through
            :class:`~tempest_fastapi_sdk.api.DependencyHeadersMiddleware`; without
            that middleware it reads the token from
            ``request.state.csrf_token`` and sets the cookie itself.
        """
        token = request.cookies.get(cookie_name)
        if not token:
            token = generate_csrf_token()
            response.set_cookie(
                cookie_name,
                token,
                max_age=max_age,
                httponly=False,
                secure=secure,
                samesite=samesite,
            )
            carry_dependency_headers(request, response)
        request.state.csrf_token = token
        return token

    return _ensure_token


class CSRFMiddleware:
    """Double-submit cookie CSRF guard.

    On unsafe methods (``POST`` / ``PUT`` / ``PATCH`` / ``DELETE``)
    the request **MUST** carry:

    1. The CSRF cookie (``csrf_token`` by default).
    2. The CSRF header (``X-CSRF-Token`` by default) with the same
       value.

    Missing or mismatched values return ``403`` with the SDK
    envelope. Excluded paths bypass the check — typical use:
    ``/api/`` routes that use ``Authorization: Bearer`` (not
    susceptible to CSRF), or webhook callbacks whose
    authentication is signature-based.

    Safe methods (``GET`` / ``HEAD`` / ``OPTIONS``) always pass.

    It is a plain ASGI middleware: a passing request goes to the wrapped
    app with the original ``receive`` and ``send``, so the response
    streams through untouched. Lifespan and WebSocket connections pass
    straight through.

    Attributes:
        app (ASGIApp): The wrapped ASGI app.
        cookie_name (str): Name of the CSRF cookie.
        header_name (str): Name of the CSRF header.
        exclude_paths (tuple[str, ...]): Path prefixes that bypass the
            check.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        cookie_name: str = CSRF_COOKIE_NAME,
        header_name: str = CSRF_HEADER_NAME,
        exclude_paths: tuple[str, ...] = (),
    ) -> None:
        """Initialize.

        Args:
            app (ASGIApp): Wrapped app.
            cookie_name (str): Name of the CSRF cookie.
            header_name (str): Name of the CSRF header.
            exclude_paths (tuple[str, ...]): Path prefixes that
                bypass the check (e.g. ``("/api/", "/webhooks/")``).
        """
        self.app: ASGIApp = app
        self.cookie_name: str = cookie_name
        self.header_name: str = header_name
        self.exclude_paths: tuple[str, ...] = exclude_paths

    def _is_excluded(self, path: str) -> bool:
        """Return ``True`` when ``path`` matches an exclusion prefix."""
        return any(path.startswith(prefix) for prefix in self.exclude_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Enforce the double-submit check on unsafe methods.

        Args:
            scope (Scope): The ASGI connection scope.
            receive (Receive): The ASGI ``receive`` callable.
            send (Send): The ASGI ``send`` callable.
        """
        if scope["type"] != "http" or scope["method"] not in _UNSAFE_METHODS:
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        if self._is_excluded(request.url.path):
            await self.app(scope, receive, send)
            return

        cookie_token = request.cookies.get(self.cookie_name)
        header_token = request.headers.get(self.header_name)
        if not cookie_token or not header_token:
            await self._reject("CSRF token missing.")(scope, receive, send)
            return
        if not constant_time_equal(cookie_token, header_token):
            await self._reject("CSRF token mismatch.")(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _reject(self, message: str) -> JSONResponse:
        """Emit a 403 with the SDK envelope."""
        return JSONResponse(
            status_code=403,
            content={
                "detail": message,
                "code": "CSRF_VALIDATION_FAILED",
                "details": {},
            },
        )


__all__: list[str] = [
    "CSRF_COOKIE_NAME",
    "CSRF_HEADER_NAME",
    "CSRFMiddleware",
    "generate_csrf_token",
    "make_csrf_token_dependency",
]
