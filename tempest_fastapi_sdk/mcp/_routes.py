"""The FastMCP provider behind :func:`~tempest_fastapi_sdk.mcp.add_fastapi_routes`.

Private, and imported only from inside that function: it needs the
``[fastmcp]`` extra at module level.
"""

from __future__ import annotations

import inspect
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import httpx2
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from fastmcp.server.dependencies import get_http_request
from fastmcp.server.providers.openapi import MCPType, OpenAPIProvider
from starlette.convertors import PathConvertor
from starlette.responses import JSONResponse
from starlette.routing import Match

if TYPE_CHECKING:
    from fastapi import FastAPI
    from fastmcp.server.providers.openapi import (
        OpenAPIResource,
        OpenAPIResourceTemplate,
        OpenAPITool,
    )
    from fastmcp.utilities.openapi import HTTPRoute
    from starlette.types import ASGIApp, Receive, Scope, Send

_CREDENTIAL_LOCATIONS: frozenset[str] = frozenset({"header", "cookie"})

_SLASH_OPTION: str = "allow_path_slashes"
"""``OpenAPIProvider`` option, from fastmcp 4.2.10 on, that accepts ``/`` in
path values. It applies to every parameter of the provider."""

_ENCODED_SLASH: re.Pattern[str] = re.compile("%2f", re.IGNORECASE)
"""A slash inside a path value, as fastmcp writes it in the URL."""

_SLASH_MARK: str = "\udc2f"
"""What an encoded slash becomes while the rest of the path is decoded: a
lone surrogate, which decoding percent-escapes as UTF-8 never produces."""

_MAX_DECODINGS: int = 32
"""Encoding layers followed before a value is refused, the limit fastmcp
applies to its own check."""


def _selected_operations(
    spec: dict[str, Any],
    operations: set[str],
    tags: set[str],
) -> list[str]:
    """Resolve the selection against the document and refuse what misses.

    Args:
        spec (dict[str, Any]): The app's OpenAPI document.
        operations (set[str]): Requested ``operation_id`` values.
        tags (set[str]): Requested tags.

    Returns:
        list[str]: Every selected ``operation_id``, sorted.

    Raises:
        ValueError: When an operation id is unknown or a tag matches nothing.
    """
    by_tag: dict[str, set[str]] = {}
    known: set[str] = set()
    for item in spec.get("paths", {}).values():
        for operation in item.values():
            if not isinstance(operation, dict) or "operationId" not in operation:
                continue
            operation_id = operation["operationId"]
            known.add(operation_id)
            for tag in operation.get("tags", []):
                by_tag.setdefault(tag, set()).add(operation_id)
    unknown = sorted(operations - known)
    if unknown:
        raise ValueError(f"no route has operation_id {', '.join(unknown)}")
    empty = sorted(tag for tag in tags if tag not in by_tag)
    if empty:
        raise ValueError(f"no route is tagged {', '.join(empty)}")
    selected = set(operations)
    for tag in tags:
        selected |= by_tag[tag]
    return sorted(selected)


def _forwarding_hook(forward_headers: set[str]) -> Any:
    """Build the request hook that carries the MCP caller's credentials.

    The ``Host`` of the MCP request is copied too, so a
    ``TrustedHostMiddleware`` accepts the call and URLs the route builds
    (``request.url_for``) name the host the caller used, not the internal
    base URL.

    Args:
        forward_headers (set[str]): Lower-case header names to forward.

    Returns:
        Any: An async ``httpx2`` request event hook.
    """

    async def forward(request: httpx2.Request) -> None:
        try:
            incoming = get_http_request().headers
        except RuntimeError:
            incoming = None
        if incoming is not None and "host" in incoming:
            request.headers["host"] = incoming["host"]
        for header in forward_headers:
            value = incoming.get(header) if incoming is not None else None
            if value is None:
                request.headers.pop(header, None)
            else:
                request.headers[header] = value

    return forward


class _CallerASGITransport(httpx2.ASGITransport):
    """An in-process transport that presents the MCP caller's address.

    ``httpx2.ASGITransport`` puts a fixed ``("127.0.0.1", 123)`` in every
    scope, so every route call made for any MCP client would share one
    loopback address: one per-IP rate-limit bucket for all of them, and
    access logs that name nobody. The ``client`` read here is the address
    of the MCP request being served, falling back to the fixed one outside
    an HTTP request (a stdio server).
    """

    _fallback_client: tuple[str, int] = ("127.0.0.1", 123)

    @property
    def client(self) -> tuple[str, int]:
        """The peer address put in the route call's ASGI scope.

        Returns:
            tuple[str, int]: The MCP request's client address, or the
            fallback outside an HTTP request.
        """
        try:
            peer = get_http_request().client
        except RuntimeError:
            peer = None
        if peer is None:
            return self._fallback_client
        return (peer.host, peer.port)

    @client.setter
    def client(self, value: tuple[str, int]) -> None:
        """Keep the address used outside an HTTP request.

        Args:
            value (tuple[str, int]): The fallback address.
        """
        self._fallback_client = value


def _operation_id(route: RouteContext) -> str:
    """Return the ``operationId`` the OpenAPI document gives a route.

    Args:
        route (RouteContext): An API route, as the app serves it.

    Returns:
        str: The ``operation_id``, or the generated ``unique_id``.
    """
    return str(route.operation_id or route.unique_id)


def _matched_route(app: FastAPI, scope: Scope) -> RouteContext | None:
    """Find the route the app would dispatch a request to.

    Walks ``iter_route_contexts``, not ``app.router.routes``: FastAPI keeps
    an included router as a single entry there, and a route declared on it
    only has its full path, and its generated ``unique_id``, in the context.

    Args:
        app (FastAPI): The app whose router is consulted.
        scope (Scope): The ASGI scope of the request.

    Returns:
        RouteContext | None: The first route that fully matches, or ``None``
        when no route does or the match is not an API route.
    """
    for route in iter_route_contexts(app.router.routes):
        match, _ = route.matches(scope)
        if match is Match.FULL:
            return route if isinstance(route.original_route, APIRoute) else None
    return None


def _path_parameters(route: RouteContext) -> set[str]:
    """Name the parameters a route declares with ``:path``.

    Args:
        route (RouteContext): An API route, as the app serves it.

    Returns:
        set[str]: The parameters that receive slashes.
    """
    return {
        name
        for name, convertor in route.param_convertors.items()
        if isinstance(convertor, PathConvertor)
    }


def _declares_path_parameter(app: FastAPI, chosen: set[str]) -> bool:
    """Tell whether an exposed route has a ``:path`` parameter.

    Args:
        app (FastAPI): The app the tools call.
        chosen (set[str]): The exposed ``operation_id`` values.

    Returns:
        bool: ``True`` when at least one of them declares one.
    """
    return any(
        _operation_id(route) in chosen and _path_parameters(route)
        for route in iter_route_contexts(app.router.routes)
        if isinstance(route.original_route, APIRoute)
    )


def _has_separator(value: str) -> bool:
    """Tell whether a path value holds a separator at any encoding layer.

    The rule fastmcp applies to every path value while ``allow_path_slashes``
    is off: ``a/b``, ``a%2Fb``, ``a%252Fb`` and ``a\\b`` all count, because a
    handler may decode the value again.

    Args:
        value (str): The value as the tool received it.

    Returns:
        bool: ``True`` for a ``/`` or a ``\\``, or for a value still encoded
        after :data:`_MAX_DECODINGS` layers.
    """
    for _ in range(_MAX_DECODINGS):
        if "/" in value or "\\" in value:
            return True
        decoded = unquote(value)
        if decoded == value:
            return False
        value = decoded
    return True


def _slash_refusal(
    route: RouteContext,
    scope: Scope,
    *,
    check_separators: bool,
) -> str | None:
    """Explain why a slash must keep a call from the route it would run.

    A slash inside a value travels as ``%2F`` and turns into a segment
    boundary when the transport decodes the path, so the route may be another
    one, or the same one with its values split elsewhere:
    ``tenant="acme/blobs/x"`` for ``/tenants/{tenant}/blobs/{key:path}`` is
    routed as ``tenant="acme"``. Here the encoded path is matched too, its
    slashes kept apart, and every parameter must reach the route with the
    value the tool was given.

    Args:
        route (RouteContext): The route the decoded path matches.
        scope (Scope): The ASGI scope of the call.
        check_separators (bool): Whether fastmcp was told to accept slashes.
            Its own check is then off for every parameter, so it is made here
            for the ones not declared with ``:path``.

    Returns:
        str | None: The reason, or ``None`` when the call may proceed.
    """
    encoded: str = scope["raw_path"].decode("ascii")
    marked = unquote(_ENCODED_SLASH.sub(_SLASH_MARK, encoded))
    sent = route.path_regex.match(marked)
    received = route.path_regex.match(scope["path"])
    if sent is None or received is None:
        return "a slash in the path leads to another route"
    values = {
        name: value.replace(_SLASH_MARK, "/")
        for name, value in sent.groupdict().items()
    }
    changed = sorted(name for name in values if values[name] != received[name])
    if changed:
        return f"a slash in the path changes the value of {', '.join(changed)}"
    if check_separators:
        for name in sorted(values.keys() - _path_parameters(route)):
            if _has_separator(values[name]):
                return f"path parameter '{name}' cannot contain a slash"
    return None


def _starts_with_root_path(app: FastAPI, path: str) -> bool:
    """Tell whether the app would shorten a path before routing it.

    An app with ``root_path`` puts it on every request, and routing removes
    it from a path that starts with it, for servers that keep the prefix. A
    tool call never carries the prefix, so what would be removed belongs to
    the route: ``/{tenant}/orders`` with ``tenant="api"`` would run
    ``/orders``.

    Args:
        app (FastAPI): The app the tools call.
        path (str): The decoded path of the call.

    Returns:
        bool: ``True`` when the app would route a shorter path.
    """
    prefix = app.root_path
    return bool(prefix) and (path == prefix or path.startswith(f"{prefix}/"))


def _refusal(
    app: FastAPI,
    chosen: set[str],
    scope: Scope,
    *,
    check_separators: bool,
) -> JSONResponse | None:
    """Build the answer to a call that must not reach the app.

    Args:
        app (FastAPI): The app the tools call.
        chosen (set[str]): The exposed ``operation_id`` values.
        scope (Scope): The ASGI scope of the call.
        check_separators (bool): Passed to :func:`_slash_refusal`.

    Returns:
        JSONResponse | None: ``404`` when the app would run an operation that
        was not selected, ``400`` when a slash or the app's ``root_path``
        would change what the route receives, ``None`` when the call may
        proceed.
    """
    if _starts_with_root_path(app, scope["path"]):
        reason = "the path starts with the app's root_path"
        return JSONResponse({"detail": reason}, status_code=400)
    route = _matched_route(app, scope)
    if route is None or _operation_id(route) not in chosen:
        return JSONResponse({"detail": "operation not exposed"}, status_code=404)
    refused = _slash_refusal(route, scope, check_separators=check_separators)
    if refused is None:
        return None
    return JSONResponse({"detail": refused}, status_code=400)


def _selected_only(
    app: FastAPI,
    chosen: set[str],
    *,
    check_separators: bool,
) -> ASGIApp:
    """Refuse a route call that would run something the tool did not ask for.

    The tool generated for ``GET /files/{name}`` sends ``name="x/secret"``
    as ``/files/x%2Fsecret``; the in-process transport decodes the path
    before routing, so without this check the call ran
    ``GET /files/{name}/secret`` with the caller's forwarded credentials
    even though that operation was never exposed. A parameter declared with
    ``:path`` receives its slashes.

    Args:
        app (FastAPI): The app the tools call.
        chosen (set[str]): The exposed ``operation_id`` values.
        check_separators (bool): Passed to :func:`_slash_refusal`.

    Returns:
        ASGIApp: The app behind :func:`_refusal`.
    """

    async def guarded(scope: Scope, receive: Receive, send: Send) -> None:
        refusal = _refusal(app, chosen, scope, check_separators=check_separators)
        await (app if refusal is None else refusal)(scope, receive, send)

    return guarded


def _strip_forwarded_parameters(forward_headers: set[str]) -> Any:
    """Build the component hook that hides forwarded headers from the model.

    Args:
        forward_headers (set[str]): Lower-case header names that are forwarded.

    Returns:
        Any: A ``mcp_component_fn`` for :class:`OpenAPIProvider`.
    """

    def strip(
        route: HTTPRoute,
        component: OpenAPITool | OpenAPIResource | OpenAPIResourceTemplate,
    ) -> None:
        hidden: set[str] = set()
        for parameter in route.parameters:
            if parameter.location not in _CREDENTIAL_LOCATIONS:
                continue
            if parameter.name.lower() in forward_headers or (
                parameter.location == "cookie" and "cookie" in forward_headers
            ):
                hidden |= {parameter.name, f"{parameter.name}__{parameter.location}"}
        schema = getattr(component, "parameters", None)
        if not hidden or not isinstance(schema, dict):
            return
        properties = schema.get("properties", {})
        for name in hidden:
            properties.pop(name, None)
        if "required" in schema:
            schema["required"] = [n for n in schema["required"] if n not in hidden]

    return strip


def build_route_provider(
    spec: dict[str, Any],
    app: FastAPI,
    *,
    operations: set[str],
    tags: set[str],
    forward_headers: set[str],
    timeout: float,
) -> tuple[OpenAPIProvider, list[str]]:
    """Build the provider that turns the selected routes into tools.

    The in-process client runs with ``raise_app_exceptions=False``: an
    unhandled exception in a route reaches the tool as the ``500`` the app
    answers over HTTP, never as the exception itself, whose text FastMCP
    would otherwise hand to the MCP client (``Error calling tool 'x':
    <message>``) — a DSN or a token included. Every call is checked before it
    reaches the app (:func:`_selected_only`): neither a path parameter
    carrying ``/`` nor one equal to the app's ``root_path`` can steer it to
    another route or change what the route receives.

    FastMCP refuses ``/`` in path values from 4.2.10 on, with one switch for
    the whole provider. It is turned on only when an exposed route declares a
    ``:path`` parameter, and the parameters that did not declare it are then
    checked here.

    Args:
        spec (dict[str, Any]): The app's OpenAPI document (a private copy).
        app (FastAPI): The app the tools call, in process.
        operations (set[str]): ``operation_id`` values to expose.
        tags (set[str]): Tags whose routes are exposed.
        forward_headers (set[str]): Lower-case credential headers to forward.
        timeout (float): Seconds a route call may take.

    Returns:
        tuple[OpenAPIProvider, list[str]]: The provider, and the sorted
        ``operation_id`` of every exposed route.
    """
    selected = _selected_operations(spec, operations, tags)
    chosen = set(selected)
    options: dict[str, Any] = {}
    if _SLASH_OPTION in inspect.signature(
        OpenAPIProvider
    ).parameters and _declares_path_parameter(app, chosen):
        options[_SLASH_OPTION] = True
    client = httpx2.AsyncClient(
        transport=_CallerASGITransport(
            app=_selected_only(app, chosen, check_separators=bool(options)),
            raise_app_exceptions=False,
        ),
        base_url="http://fastapi",
        timeout=timeout,
        event_hooks={"request": [_forwarding_hook(forward_headers)]},
    )

    def route_type(route: HTTPRoute, _default: MCPType) -> MCPType:
        return MCPType.TOOL if route.operation_id in chosen else MCPType.EXCLUDE

    provider = OpenAPIProvider(
        spec,
        client,
        route_map_fn=route_type,
        mcp_component_fn=_strip_forwarded_parameters(forward_headers),
        **options,
    )
    return provider, selected


__all__: list[str] = ["build_route_provider"]
