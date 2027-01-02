"""``apply_endpoint_docs`` rewrites the text of a router the SDK built (#1224)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute

from tempest_fastapi_sdk.api import (
    EndpointDoc,
    apply_endpoint_docs,
    make_health_router,
)
from tempest_fastapi_sdk.sse import SSEBroker, make_sse_router
from tempest_fastapi_sdk.utils import JWTUtils

TICKET: EndpointDoc = {
    "summary": "Pedir o ticket do stream",
    "description": "Troca a sessão por um ticket de 60 segundos.",
}


async def _user() -> object:
    """Stand in for the user dependency.

    Returns:
        object: A user.
    """
    return object()


def _sse_router() -> APIRouter:
    """Build a router with a factory of the SDK.

    Returns:
        APIRouter: Two handlers, ``issue_ticket`` and ``stream``.
    """
    return make_sse_router(
        SSEBroker(), tokens=JWTUtils(secret="x" * 40), current_user=_user
    )


def _operation(router: APIRouter, method: str, path: str) -> dict[str, Any]:
    """Return one operation of the OpenAPI document of an app.

    Args:
        router (APIRouter): Included in the app under ``/api``.
        method (str): HTTP method.
        path (str): Path inside the app.

    Returns:
        dict[str, Any]: The operation.
    """
    app = FastAPI()
    app.include_router(router, prefix="/api")
    operation: dict[str, Any] = app.openapi()["paths"][path][method]
    return operation


def test_the_text_reaches_the_openapi_and_the_rest_is_kept() -> None:
    router = _sse_router()
    before = _operation(_sse_router(), "get", "/api/sse/stream")
    apply_endpoint_docs(router, {"issue_ticket": TICKET})
    ticket = _operation(router, "post", "/api/sse/ticket")
    assert ticket["summary"] == TICKET["summary"]
    assert ticket["description"] == TICKET["description"]
    assert "deprecated" not in ticket
    assert _operation(router, "get", "/api/sse/stream") == before


def test_every_key_is_applied() -> None:
    router = _sse_router()
    doc: EndpointDoc = {
        **TICKET,
        "deprecated": True,
        "operation_id": "pedir_ticket",
        "response_description": "O ticket",
        "tags": ["stream"],
    }
    apply_endpoint_docs(router, {"issue_ticket": doc})
    ticket = _operation(router, "post", "/api/sse/ticket")
    assert ticket["deprecated"] is True
    assert ticket["operationId"] == "pedir_ticket"
    assert ticket["responses"]["200"]["description"] == "O ticket"
    assert ticket["tags"] == ["stream"]


def test_a_route_can_leave_the_openapi_document() -> None:
    """Cenário: o serviço não quer publicar uma rota montada pela factory.

    Esperado: a rota sai do documento, e as outras ficam.
    """
    router = _sse_router()
    apply_endpoint_docs(
        router, {"issue_ticket": {**TICKET, "include_in_schema": False}}
    )
    app = FastAPI()
    app.include_router(router)
    assert list(app.openapi()["paths"]) == ["/sse/stream"]


def test_an_unknown_name_fails_and_changes_nothing() -> None:
    router = _sse_router()
    with pytest.raises(KeyError, match=r"'issue_tiket'.*issue_ticket, stream"):
        apply_endpoint_docs(router, {"issue_ticket": TICKET, "issue_tiket": TICKET})
    texts = [route.summary for route in router.routes if isinstance(route, APIRoute)]
    assert TICKET["summary"] not in texts


def test_a_nested_router_is_reached() -> None:
    outer = APIRouter()
    outer.include_router(_sse_router())
    outer.include_router(make_health_router())
    apply_endpoint_docs(outer, {"issue_ticket": TICKET})
    ticket = _operation(outer, "post", "/api/sse/ticket")
    assert ticket["summary"] == TICKET["summary"]


def test_one_handler_on_two_routes_gets_the_text_on_both() -> None:
    router = APIRouter()

    @router.get("/a", name="other")
    @router.get("/b")
    async def shared() -> str:
        return ""

    apply_endpoint_docs(router, {"shared": TICKET})
    for path in ("/api/a", "/api/b"):
        assert _operation(router, "get", path)["summary"] == TICKET["summary"]
