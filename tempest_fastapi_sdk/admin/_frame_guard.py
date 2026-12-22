"""Anti-framing headers on every response of the admin router.

The admin pages carry forms whose one click writes (create, edit, delete,
impersonate), and the create form is pre-filled from the query string. A
page that a foreign origin can frame is a clickjacking target, so every
response the admin router builds says who may frame it, through both
``Content-Security-Policy: frame-ancestors`` and the older
``X-Frame-Options``.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any, Final

from fastapi import Request, Response
from fastapi.routing import APIRoute

ADMIN_DEFAULT_FRAME_ANCESTORS: Final[str] = "'none'"
"""Default ``frame-ancestors`` source list of the admin: no origin frames it."""

_X_FRAME_OPTIONS: Final[dict[str, str]] = {
    "'none'": "DENY",
    "'self'": "SAMEORIGIN",
}
"""``X-Frame-Options`` equivalent of the two source lists it can express."""

RouteHandler = Callable[[Request], Coroutine[Any, Any, Response]]
"""What ``APIRoute.get_route_handler`` returns."""


def frame_guard_headers(frame_ancestors: str | None) -> dict[str, str]:
    """Return the headers that enforce ``frame_ancestors``.

    Args:
        frame_ancestors (str | None): The CSP ``frame-ancestors`` source
            list (``"'none'"``, ``"'self'"``, ``"'self' https://ops.example"``).
            ``None`` sends nothing, leaving framing to the browser default.

    Returns:
        dict[str, str]: ``Content-Security-Policy`` with the directive, and
        ``X-Frame-Options`` when the list is ``'none'`` or ``'self'`` — the
        only two that header can say. Empty when ``frame_ancestors`` is
        ``None``.
    """
    if frame_ancestors is None:
        return {}
    value = frame_ancestors.strip()
    headers = {"Content-Security-Policy": f"frame-ancestors {value}"}
    legacy = _X_FRAME_OPTIONS.get(value)
    if legacy is not None:
        headers["X-Frame-Options"] = legacy
    return headers


def apply_frame_guard(response: Response, headers: dict[str, str]) -> None:
    """Add the anti-framing headers to ``response`` without clobbering.

    A ``Content-Security-Policy`` the route already set keeps its
    directives and gains ``frame-ancestors`` only when it has none; an
    ``X-Frame-Options`` already set is kept.

    Args:
        response (Response): The response about to be sent.
        headers (dict[str, str]): The output of :func:`frame_guard_headers`.
    """
    for name, value in headers.items():
        current = response.headers.get(name)
        if current is None:
            response.headers[name] = value
        elif name == "Content-Security-Policy" and "frame-ancestors" not in current:
            response.headers[name] = f"{current.rstrip('; ')}; {value}"


def make_frame_guard_route(frame_ancestors: str | None) -> type[APIRoute]:
    """Build the ``APIRoute`` class that stamps the anti-framing headers.

    The class is set as the admin ``APIRouter``'s ``route_class``, so every
    route the admin installs uses it, and ``app.include_router`` keeps it
    when it copies the routes onto the application.

    Args:
        frame_ancestors (str | None): See :func:`frame_guard_headers`.

    Returns:
        type[APIRoute]: The route class.
    """
    headers = frame_guard_headers(frame_ancestors)

    class _FrameGuardRoute(APIRoute):
        """``APIRoute`` whose responses carry the admin's framing policy."""

        def get_route_handler(self) -> RouteHandler:
            """Wrap the default handler to stamp the headers.

            Returns:
                RouteHandler: The handler.
            """
            handler = super().get_route_handler()

            async def guarded(request: Request) -> Response:
                """Run the route, then add the anti-framing headers.

                Args:
                    request (Request): The inbound request.

                Returns:
                    Response: The route's response, with the headers.
                """
                response = await handler(request)
                apply_frame_guard(response, headers)
                return response

            return guarded

    return _FrameGuardRoute


__all__: list[str] = [
    "ADMIN_DEFAULT_FRAME_ANCESTORS",
    "apply_frame_guard",
    "frame_guard_headers",
    "make_frame_guard_route",
]
