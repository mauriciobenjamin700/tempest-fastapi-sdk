"""Read the route a request matched, with every ``include_router`` prefix.

FastAPI stopped copying a route when a router is included (the
``fastapi>=0.166.0`` the SDK requires already behaves this way):
``scope["route"]`` is the route object the endpoint was declared on, so
its ``path`` lacks the prefixes of ``APIRouter(prefix=...)`` parents and of
``include_router(prefix=...)``. The same router mounted at ``/api/v1`` and
``/api/v2`` reports ``/events/{i}`` for both. The prefixed view lives in
``scope["fastapi"]["effective_route_context"]``, which also carries the
merged ``tags`` and the ``dependant`` with the include-level dependencies.

That key is a FastAPI internal, so every reader here falls back to
``scope["route"]`` when it is absent. ``tests/api/test_routing.py`` pins
the key against the installed FastAPI: if a release renames it, the
nested-include test fails instead of the labels silently losing their
prefix again.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from starlette.types import Scope

FASTAPI_SCOPE_KEY: Final[str] = "fastapi"
"""Key of FastAPI's private namespace inside the ASGI scope."""

EFFECTIVE_ROUTE_CONTEXT_KEY: Final[str] = "effective_route_context"
"""Key, inside :data:`FASTAPI_SCOPE_KEY`, of the prefixed route view."""


def effective_route(scope: Scope) -> object | None:
    """Return the matched route as the application sees it.

    Prefers FastAPI's effective route context (full path, merged tags,
    include-level dependencies) and falls back to ``scope["route"]``.

    Args:
        scope (Scope): The ASGI scope, after routing filled it in.

    Returns:
        object | None: The effective route context, the raw route, or
        ``None`` when no route matched (404, a middleware short-circuit).
    """
    fastapi_scope: object = scope.get(FASTAPI_SCOPE_KEY)
    if isinstance(fastapi_scope, Mapping):
        context: object = fastapi_scope.get(EFFECTIVE_ROUTE_CONTEXT_KEY)
        if context is not None:
            return context
    route: object = scope.get("route")
    return route


def route_template(scope: Scope, *, path_format: bool = False) -> str | None:
    """Return the full template of the matched route.

    ``/api/v1/users/{user_id}``, prefixes included, never the concrete
    path: the concrete path holds identifiers and would split one route
    into one series per id.

    Args:
        scope (Scope): The ASGI scope, after routing filled it in.
        path_format (bool): Return ``path_format`` (convertors stripped:
            ``/files/{name}`` for ``/files/{name:path}``) instead of
            ``path``.

    Returns:
        str | None: The template, or ``None`` when no route matched.
    """
    route: object | None = effective_route(scope)
    if route is None:
        return None
    attribute: str = "path_format" if path_format else "path"
    template: object = getattr(route, attribute, None)
    if isinstance(template, str) and template:
        return template
    return None


__all__: list[str] = [
    "EFFECTIVE_ROUTE_CONTEXT_KEY",
    "FASTAPI_SCOPE_KEY",
    "effective_route",
    "route_template",
]
