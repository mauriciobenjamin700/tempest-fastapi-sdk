"""``envelope_builder`` on ``register_exception_handlers`` (#910).

A service whose clients already parse ``{code, title, detail, meta,
has_error}`` could not adopt the SDK handlers: the body was fixed to
``{detail, code, details}``. The builder takes over the body on every
path the handlers answer, and leaves status code and headers alone.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from tempest_fastapi_sdk import (
    AppException,
    NotFoundException,
    register_exception_handlers,
)
from tempest_fastapi_sdk.api import ErrorEnvelopeContext
from tempest_fastapi_sdk.exceptions import default_message_catalog

PT: dict[str, str] = {"Accept-Language": "pt-BR"}


class Login(BaseModel):
    """Body used to reach the ``422`` path."""

    password: str = Field(min_length=12)


class SituationsInvalidException(AppException):
    """Domain error carrying structured ``details`` and a header."""

    status_code = 400
    code = "SITUATIONS_INVALID"
    message = "Invalid situations"


def relove_envelope(context: ErrorEnvelopeContext) -> dict[str, Any]:
    """Render the envelope the relove_api clients parse.

    Args:
        context (ErrorEnvelopeContext): What the handler resolved.

    Returns:
        dict[str, Any]: ``{code, title, detail, meta, has_error}``.
    """
    return {
        "code": context.code,
        "title": context.code.replace("_", " ").title(),
        "detail": context.detail,
        "meta": context.details,
        "has_error": True,
    }


def _app(
    *,
    builder: Any = relove_envelope,
    envelope_validation_errors: bool = True,
) -> FastAPI:
    """Build an app that fails in every way the handlers answer.

    Args:
        builder (Any): The ``envelope_builder`` to register.
        envelope_validation_errors (bool): Whether the 422 handler is on.

    Returns:
        FastAPI: The application.
    """
    app = FastAPI()
    register_exception_handlers(
        app,
        catalog=default_message_catalog(),
        default_locale="pt-BR",
        envelope_validation_errors=envelope_validation_errors,
        envelope_builder=builder,
    )

    @app.get("/app")
    async def app_error() -> None:
        raise SituationsInvalidException(
            details={"situation_ids": [3, 7], "ref": uuid.UUID(int=1)},
            headers={"X-Extra": "kept"},
            field="situation_ids",
        )

    @app.get("/not-found")
    async def not_found() -> None:
        raise NotFoundException()

    @app.get("/http404")
    async def http404() -> None:
        raise HTTPException(404)

    @app.get("/http503")
    async def http503() -> None:
        raise HTTPException(503, "maintenance", headers={"Retry-After": "30"})

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    @app.post("/login")
    async def login(body: Login) -> dict[str, str]:
        return {"ok": body.password}

    return app


class TestBuilderOnEveryPath:
    """The builder's body on every handler, with status and headers kept."""

    def test_app_exception(self) -> None:
        with TestClient(_app()) as client:
            response = client.get("/app")

        assert response.status_code == 400
        assert response.headers["X-Extra"] == "kept"
        assert response.json() == {
            "code": "SITUATIONS_INVALID",
            "title": "Situations Invalid",
            "detail": "Invalid situations",
            "meta": {
                "situation_ids": [3, 7],
                "ref": "00000000-0000-0000-0000-000000000001",
            },
            "has_error": True,
        }

    def test_app_exception_detail_is_localized(self) -> None:
        with TestClient(_app()) as client:
            body = client.get("/not-found", headers=PT).json()

        assert body["detail"] == "Recurso não encontrado"
        assert body["code"] == "NOT_FOUND"
        assert body["has_error"] is True

    def test_http_exception_404_without_envelope_client_errors(self) -> None:
        with TestClient(_app()) as client:
            body = client.get("/http404", headers=PT).json()

        assert body == {
            "code": "NOT_FOUND",
            "title": "Not Found",
            "detail": "Recurso não encontrado",
            "meta": {},
            "has_error": True,
        }

    def test_unknown_route(self) -> None:
        with TestClient(_app()) as client:
            response = client.get("/nope")

        assert response.status_code == 404
        assert response.json()["has_error"] is True
        assert response.json()["code"] == "NOT_FOUND"

    def test_wrong_method_keeps_allow_header(self) -> None:
        with TestClient(_app()) as client:
            response = client.post("/http404")

        assert response.status_code == 405
        assert response.headers["allow"].split(", ")[0] == "GET"
        assert response.json()["code"] == "HTTP_405"
        assert response.json()["has_error"] is True

    def test_http_exception_5xx_keeps_headers(self) -> None:
        with TestClient(_app()) as client:
            response = client.get("/http503")

        assert response.status_code == 503
        assert response.headers["Retry-After"] == "30"
        assert response.json()["code"] == "INTERNAL_SERVER_ERROR"
        assert response.json()["detail"] == "maintenance"

    def test_unhandled_500(self) -> None:
        with TestClient(_app(), raise_server_exceptions=False) as client:
            response = client.get("/boom", headers={"X-Request-ID": "req-1"})

        assert response.status_code == 500
        assert response.json() == {
            "code": "INTERNAL_SERVER_ERROR",
            "title": "Internal Server Error",
            "detail": "Internal server error",
            "meta": {"request_id": "req-1"},
            "has_error": True,
        }

    def test_validation_422_with_flag(self) -> None:
        with TestClient(_app()) as client:
            response = client.post("/login", json={"password": "x"}, headers=PT)

        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "VALIDATION_ERROR"
        assert body["has_error"] is True
        assert body["meta"]["errors"][0]["loc"] == ["body", "password"]

    def test_validation_422_without_flag_stays_fastapi_default(self) -> None:
        with TestClient(_app(envelope_validation_errors=False)) as client:
            response = client.post("/login", json={"password": "x"})

        assert response.status_code == 422
        assert isinstance(response.json()["detail"], list)


class TestContext:
    """What the builder receives."""

    def test_context_fields(self) -> None:
        seen: list[ErrorEnvelopeContext] = []

        def capture(context: ErrorEnvelopeContext) -> dict[str, Any]:
            seen.append(context)
            return {"ok": False}

        with TestClient(_app(builder=capture)) as client:
            client.get("/app", headers={"X-Request-ID": "req-9"})

        context = seen[0]
        assert context.status_code == 400
        assert context.code == "SITUATIONS_INVALID"
        assert context.field == "situation_ids"
        assert context.request_id == "req-9"
        assert context.request.url.path == "/app"
        assert isinstance(context.exception, SituationsInvalidException)


class TestFallbacks:
    """Without a builder nothing changes; a failing builder degrades."""

    def test_without_builder_body_is_unchanged(self) -> None:
        with TestClient(_app(builder=None)) as client:
            app_body = client.get("/not-found", headers=PT).json()
            http_response = client.get("/http404")

        assert app_body == {
            "detail": "Recurso não encontrado",
            "code": "NOT_FOUND",
            "details": {},
        }
        assert http_response.json() == {"detail": "Not Found"}

    def test_raising_builder_answers_sdk_envelope_with_status(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        def broken(context: ErrorEnvelopeContext) -> dict[str, Any]:
            raise KeyError("title")

        with (
            caplog.at_level(logging.ERROR, logger="tempest_fastapi_sdk"),
            TestClient(_app(builder=broken)) as client,
        ):
            response = client.get("/not-found", headers=PT)

        assert response.status_code == 404
        assert response.json()["code"] == "NOT_FOUND"
        assert response.json()["detail"] == "Recurso não encontrado"
        assert any("envelope_builder failed" in r.message for r in caplog.records)
