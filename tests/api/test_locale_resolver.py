"""Tests for ``locale_resolver`` and :func:`make_locale_resolver` (#911)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from tempest_fastapi_sdk import NotFoundException, register_exception_handlers
from tempest_fastapi_sdk.api import LocaleResolver, make_locale_resolver
from tempest_fastapi_sdk.exceptions import MessageCatalog, default_message_catalog
from tempest_fastapi_sdk.utils import CPFField

PT_HEADER: dict[str, str] = {"Accept-Language": "pt-BR"}
EN_HEADER: dict[str, str] = {"Accept-Language": "en-US"}


class PasswordBody(BaseModel):
    """Payload used to trigger a 422 pydantic validation error."""

    password: str = Field(min_length=12)


class CpfBody(BaseModel):
    """Payload used to trigger a 422 ``ValidationValueError``."""

    cpf: CPFField


@dataclass(frozen=True)
class FakeUser:
    """Minimal user object exposing a stored ``locale`` preference."""

    locale: str | None


def _build_app(
    *,
    locale_resolver: LocaleResolver | None = None,
    catalog: MessageCatalog | None = None,
    default_locale: str = "pt-BR",
    envelope_client_errors: bool = True,
    state_locale: object = None,
    state_user: object = None,
) -> FastAPI:
    """Build a test app wired with ``register_exception_handlers``."""
    app = FastAPI()

    @app.middleware("http")
    async def attach_state(request: Request, call_next: Any) -> Any:
        if state_locale is not None:
            request.state.locale = state_locale
        if state_user is not None:
            request.state.user = state_user
        return await call_next(request)

    register_exception_handlers(
        app,
        catalog=catalog if catalog is not None else default_message_catalog(),
        default_locale=default_locale,
        locale_resolver=locale_resolver,
        envelope_client_errors=envelope_client_errors,
    )

    @app.get("/app-not-found")
    async def app_not_found() -> None:
        raise NotFoundException("Item missing")

    @app.get("/http-404")
    async def http_404() -> None:
        raise HTTPException(404)

    @app.post("/validate-password")
    async def validate_password(body: PasswordBody) -> dict[str, str]:
        return {"ok": body.password}

    @app.post("/validate-cpf")
    async def validate_cpf(body: CpfBody) -> dict[str, str]:
        return {"ok": str(body.cpf)}

    return app


class TestCustomLocaleResolver:
    """``locale_resolver`` overrides ``Accept-Language`` across all handlers."""

    def test_app_exception_uses_resolved_locale_over_accept_language(self) -> None:
        def resolver(_request: Request) -> str | None:
            return "en-US"

        app = _build_app(locale_resolver=resolver)
        with TestClient(app) as client:
            response = client.get("/app-not-found", headers=PT_HEADER)

        assert response.status_code == 404
        assert response.json()["detail"] == "Resource not found"

    def test_http_exception_and_unknown_route_use_resolved_locale(self) -> None:
        def resolver(_request: Request) -> str | None:
            return "en-US"

        app = _build_app(locale_resolver=resolver)
        with TestClient(app) as client:
            http_resp = client.get("/http-404", headers=PT_HEADER)
            missing_resp = client.get("/does-not-exist", headers=PT_HEADER)

        assert http_resp.status_code == 404
        assert http_resp.json()["detail"] == "Resource not found"
        assert missing_resp.status_code == 404
        assert missing_resp.json()["detail"] == "Resource not found"

    def test_validation_error_uses_resolved_locale_over_accept_language(self) -> None:
        def resolver(_request: Request) -> str | None:
            return "en-US"

        app = _build_app(locale_resolver=resolver)
        with TestClient(app) as client:
            pwd_resp = client.post(
                "/validate-password",
                json={"password": "short"},
                headers=PT_HEADER,
            )
            cpf_resp = client.post(
                "/validate-cpf",
                json={"cpf": "00000000000"},
                headers=PT_HEADER,
            )

        assert pwd_resp.status_code == 422
        pwd_body = pwd_resp.json()
        assert pwd_body["detail"] == "Validation error"
        assert pwd_body["details"]["errors"][0]["msg"] == (
            "String should have at least 12 characters"
        )

        assert cpf_resp.status_code == 422
        cpf_body = cpf_resp.json()
        assert cpf_body["detail"] == "Validation error"
        assert cpf_body["details"]["errors"][0]["msg"] == "Invalid CPF"

    def test_returning_none_falls_back_to_accept_language_and_default(self) -> None:
        def resolver(_request: Request) -> str | None:
            return None

        app = _build_app(locale_resolver=resolver, default_locale="pt-BR")
        with TestClient(app) as client:
            en_resp = client.get("/app-not-found", headers=EN_HEADER)
            pt_resp = client.get("/app-not-found", headers=PT_HEADER)
            default_resp = client.get("/app-not-found")

        assert en_resp.json()["detail"] == "Resource not found"
        assert pt_resp.json()["detail"] == "Recurso não encontrado"
        assert default_resp.json()["detail"] == "Recurso não encontrado"

    def test_blank_or_unsupported_locale_falls_back_to_accept_language(self) -> None:
        def blank(_request: Request) -> str | None:
            return "   "

        def unsupported(_request: Request) -> str | None:
            return "fr-FR"

        with TestClient(_build_app(locale_resolver=blank)) as client:
            assert (
                client.get("/app-not-found", headers=EN_HEADER).json()["detail"]
                == "Resource not found"
            )

        with TestClient(_build_app(locale_resolver=unsupported)) as client:
            assert (
                client.get("/app-not-found", headers=PT_HEADER).json()["detail"]
                == "Recurso não encontrado"
            )
            assert (
                client.get("/app-not-found", headers=EN_HEADER).json()["detail"]
                == "Resource not found"
            )

    def test_underscore_and_custom_catalog_locale_are_supported(self) -> None:
        catalog = default_message_catalog().merge(
            {"es-ES": {"NOT_FOUND": "Recurso no encontrado"}},
        )

        def resolver_underscore(_request: Request) -> str | None:
            return "en_US"

        def resolver_spanish(_request: Request) -> str | None:
            return "es-ES"

        with TestClient(
            _build_app(locale_resolver=resolver_underscore, catalog=catalog),
        ) as client:
            assert (
                client.get("/app-not-found", headers=PT_HEADER).json()["detail"]
                == "Resource not found"
            )

        with TestClient(
            _build_app(locale_resolver=resolver_spanish, catalog=catalog),
        ) as client:
            assert (
                client.get("/app-not-found", headers=PT_HEADER).json()["detail"]
                == "Recurso no encontrado"
            )

    def test_default_behavior_without_locale_resolver_is_unchanged(self) -> None:
        app = _build_app(locale_resolver=None)
        with TestClient(app) as client:
            pt_resp = client.get("/app-not-found", headers=PT_HEADER)
            en_resp = client.get("/app-not-found", headers=EN_HEADER)

        assert pt_resp.json()["detail"] == "Recurso não encontrado"
        assert en_resp.json()["detail"] == "Resource not found"


class TestMakeLocaleResolver:
    """Bundled resolver reads ``?lang=``, ``request.state.locale`` and user."""

    def test_reads_request_state_locale_over_accept_language(self) -> None:
        app = _build_app(
            locale_resolver=make_locale_resolver(),
            state_locale="en-US",
        )
        with TestClient(app) as client:
            response = client.get("/app-not-found", headers=PT_HEADER)

        assert response.json()["detail"] == "Resource not found"

    def test_reads_request_state_user_locale_when_state_locale_absent(self) -> None:
        app = _build_app(
            locale_resolver=make_locale_resolver(),
            state_user=FakeUser(locale="en-US"),
        )
        with TestClient(app) as client:
            response = client.get("/app-not-found", headers=PT_HEADER)

        assert response.json()["detail"] == "Resource not found"

    def test_precedence_query_over_state_over_user_over_header(self) -> None:
        app = _build_app(
            locale_resolver=make_locale_resolver(),
            state_locale="pt-BR",
            state_user=FakeUser(locale="pt-BR"),
        )
        with TestClient(app) as client:
            from_query = client.get("/app-not-found?lang=en-US", headers=PT_HEADER)
            from_state = client.get("/app-not-found", headers=EN_HEADER)

        assert from_query.json()["detail"] == "Resource not found"
        assert from_state.json()["detail"] == "Recurso não encontrado"

    def test_query_param_none_ignores_lang_query_string(self) -> None:
        app = _build_app(
            locale_resolver=make_locale_resolver(query_param=None),
            state_locale="pt-BR",
        )
        with TestClient(app) as client:
            response = client.get("/app-not-found?lang=en-US", headers=EN_HEADER)

        assert response.json()["detail"] == "Recurso não encontrado"

    def test_falls_back_to_header_when_no_state_or_query_signal_present(self) -> None:
        app = _build_app(locale_resolver=make_locale_resolver())
        with TestClient(app) as client:
            en_resp = client.get("/app-not-found", headers=EN_HEADER)
            pt_resp = client.get("/app-not-found", headers=PT_HEADER)

        assert en_resp.json()["detail"] == "Resource not found"
        assert pt_resp.json()["detail"] == "Recurso não encontrado"

    def test_non_string_and_blank_state_values_are_skipped(self) -> None:
        app = _build_app(
            locale_resolver=make_locale_resolver(),
            state_locale=123,
            state_user=FakeUser(locale="en-US"),
        )
        with TestClient(app) as client:
            response = client.get("/app-not-found?lang=", headers=PT_HEADER)

        assert response.json()["detail"] == "Resource not found"

    def test_catalog_skips_unsupported_higher_signal_to_reach_supported_one(
        self,
    ) -> None:
        catalog = default_message_catalog()
        app = _build_app(
            catalog=catalog,
            locale_resolver=make_locale_resolver(catalog=catalog),
            state_locale="en-US",
        )
        with TestClient(app) as client:
            response = client.get("/app-not-found?lang=fr-FR", headers=PT_HEADER)

        assert response.json()["detail"] == "Resource not found"

    def test_custom_attribute_names_and_disabled_signals(self) -> None:
        app = FastAPI()

        @app.middleware("http")
        async def attach_custom(request: Request, call_next: Any) -> Any:
            request.state.preferred_lang = "en-US"
            return await call_next(request)

        register_exception_handlers(
            app,
            catalog=default_message_catalog(),
            default_locale="pt-BR",
            locale_resolver=make_locale_resolver(
                state_attr="preferred_lang",
                user_attr=None,
                query_param=None,
            ),
        )

        @app.get("/missing")
        async def missing() -> None:
            raise NotFoundException()

        with TestClient(app) as client:
            response = client.get("/missing", headers=PT_HEADER)

        assert response.json()["detail"] == "Resource not found"


class TestMessageCatalogSupports:
    """Unit checks for :meth:`MessageCatalog.supports` and underscore tags."""

    @pytest.mark.parametrize(
        ("tag", "expected"),
        [
            ("pt-BR", True),
            ("pt_BR", True),
            ("pt", True),
            ("en-US", True),
            ("en_US", True),
            ("en-GB", True),
            ("EN", True),
            ("fr-FR", False),
            ("", False),
            ("   ", False),
        ],
    )
    def test_supports(self, tag: str, expected: bool) -> None:
        catalog = default_message_catalog()
        assert catalog.supports(tag) is expected
