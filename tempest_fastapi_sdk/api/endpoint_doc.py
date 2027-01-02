"""``EndpointDoc`` — the OpenAPI text of one route, kept out of the router.

A service keeps the prose Swagger shows in ``src/api/docs/<router>.py``,
one :class:`EndpointDoc` constant per handler, and the router spreads it
into the decorator (``@router.get("/", **service_info.INDEX)``). The
router keeps the wiring; the text a client reads changes without touching
it. ``tempest check`` enforces the pattern through ``RTR006``.

Before it shipped here the type lived only in the ``tempest new``
template, copied into each service as ``src/api/docs/base.py``. A
project that still has that file keeps working — ``RTR006`` reads the
decorator, not where the type comes from — and migrates by deleting the
file and importing ``from tempest_fastapi_sdk.api import EndpointDoc``.

A router built by a factory of the SDK has no decorator of yours to spread
into. :func:`apply_endpoint_docs` gives its routes the same constants, by
handler name.
"""

from collections.abc import Mapping
from enum import Enum
from typing import NotRequired

from fastapi import APIRouter
from fastapi.routing import APIRoute, iter_route_contexts
from typing_extensions import TypedDict


class EndpointDoc(TypedDict, closed=True):
    """Summary, description and documentation metadata of one endpoint.

    Only documentation lives here. What the route does stays in the
    decorator: ``status_code``, ``response_model``, ``dependencies`` and
    ``responses``. ``tempest openapi-errors`` reads the route's errors there,
    from ``responses``, ``dependencies`` and
    :func:`~tempest_fastapi_sdk.api.raises`. A key of this type cannot also
    be written in the decorator: a type checker reports the repeated
    argument even when the constant leaves the key out.

    The type is closed (PEP 728): it has no key beyond these, so strict type
    checkers accept the spread, and a subclass cannot add one.

    It is the dictionary spread into the route decorator. Every key is the
    keyword of the same name of ``APIRouter.get`` / ``post`` / ``put`` /
    ``patch`` / ``delete`` (and of :class:`TempestAPIRouter`, which
    inherits them), with a value type the parameter accepts, so mypy
    checks the spread: an unknown key, or a value of the wrong type, is a
    type error at the decorator (``tests/api/test_endpoint_doc.py`` runs
    mypy over both cases).

    Attributes:
        summary (str): A short imperative phrase, no final period — the
            operation's title in Swagger.
        description (str): One to four sentences on what the endpoint
            does, who may call it, its side effects and its main refusals
            with their status.
        deprecated (bool): Optional. Marks the operation as deprecated in
            the OpenAPI document.
        operation_id (str): Optional. The operation's ``operationId``,
            which client generators turn into a method name; it must be
            unique across the API.
        response_description (str): Optional. The description of the
            success response (FastAPI defaults it to
            ``"Successful Response"``).
        tags (list[str | Enum]): Optional. Groups the operation in Swagger,
            added to the tags of the router.
        include_in_schema (bool): Optional. ``False`` leaves the operation
            out of the OpenAPI document; the route keeps working.
    """

    summary: str
    description: str
    deprecated: NotRequired[bool]
    operation_id: NotRequired[str]
    response_description: NotRequired[str]
    tags: NotRequired[list[str | Enum]]
    include_in_schema: NotRequired[bool]


def apply_endpoint_docs(router: APIRouter, docs: Mapping[str, EndpointDoc]) -> None:
    """Replace the OpenAPI text of routes a factory already built.

    Each key is the name of the handler function (``"login"``); every route
    it serves gets the text, including the ones of a router nested in
    ``router``. A handler left out of ``docs`` keeps the text it has. Every
    name is checked before anything is changed, so a wrong one leaves the
    router untouched.

    Call it right after the factory, before the application builds its
    OpenAPI document or serves a request: FastAPI caches both.

    Args:
        router (APIRouter): The router, as the factory returned it.
        docs (Mapping[str, EndpointDoc]): Handler name to its text. Keys
            absent from an :class:`EndpointDoc` keep the route's value.
            ``tags`` replaces the tags the factory gave the route.

    Raises:
        KeyError: When a name matches no HTTP route of ``router`` — a typo,
            or a handler the SDK renamed. The message lists the names the
            router has.

    Examples:
        >>> router = APIRouter()
        >>> @router.get("/ping", summary="Ping")
        ... async def ping() -> str:
        ...     return "pong"
        >>> apply_endpoint_docs(
        ...     router,
        ...     {"ping": {"summary": "Verifica o serviço", "description": "Público."}},
        ... )
        >>> router.routes[0].summary
        'Verifica o serviço'
    """
    routes: dict[str, list[APIRoute]] = {}
    for context in iter_route_contexts(router.routes):
        route = context.original_route
        if isinstance(route, APIRoute):
            handler: str = getattr(route.endpoint, "__name__", route.name)
            routes.setdefault(handler, []).append(route)
    unknown = sorted(set(docs) - set(routes))
    if unknown:
        raise KeyError(
            f"no route handler named {', '.join(map(repr, unknown))} in this "
            f"router; it has {', '.join(sorted(routes)) or 'none'}"
        )
    for name, doc in docs.items():
        for route in routes[name]:
            route.summary = doc["summary"]
            route.description = doc["description"]
            if "deprecated" in doc:
                route.deprecated = doc["deprecated"]
            if "operation_id" in doc:
                route.operation_id = doc["operation_id"]
            if "response_description" in doc:
                route.response_description = doc["response_description"]
            if "tags" in doc:
                route.tags = list(doc["tags"])
            if "include_in_schema" in doc:
                route.include_in_schema = doc["include_in_schema"]


__all__: list[str] = ["EndpointDoc", "apply_endpoint_docs"]
