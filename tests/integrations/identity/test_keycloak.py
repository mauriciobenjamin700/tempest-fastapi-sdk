"""The Keycloak admin client through the SDK's paths, up to the HTTP answer.

The client and the fake are ``tempest-integrations``'; its suite covers their
behaviour. What is held here is the SDK's part: the same objects on both paths,
and each error answered by a route with the status, the ``code`` and the text
the SDK promises.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
import tempest_integrations.identity
import tempest_integrations.identity.keycloak as package
import tempest_integrations.testing as package_fakes
from fastapi import FastAPI
from pydantic import SecretStr

import tempest_fastapi_sdk.testing.fakes as fakes
from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.exceptions import (
    KeycloakAttributesIgnoredException,
    KeycloakAuthException,
    KeycloakConflictException,
    KeycloakException,
    KeycloakNotFoundException,
    KeycloakRefusedException,
    KeycloakUnavailableException,
    default_message_catalog,
)
from tempest_fastapi_sdk.integrations import identity
from tempest_fastapi_sdk.integrations.identity import keycloak
from tempest_fastapi_sdk.integrations.identity.keycloak import (
    KeycloakAdminClient,
    KeycloakNewUser,
)
from tempest_fastapi_sdk.testing.fakes import FakeKeycloakServer

Call = Callable[[KeycloakAdminClient], Awaitable[object]]
"""What a route does with the admin client."""

ANA: KeycloakNewUser = KeycloakNewUser(username="ana", password=SecretStr("s3cret-pw"))
"""The account the cases create."""


async def create(admin: KeycloakAdminClient) -> object:
    """Create one account."""
    return await admin.create_user(ANA)


async def create_twice(admin: KeycloakAdminClient) -> object:
    """Create the same account again."""
    await admin.create_user(ANA)
    return await admin.create_user(ANA)


async def read_missing(admin: KeycloakAdminClient) -> object:
    """Read an account that does not exist."""
    return await admin.get_user("nobody")


async def write_undeclared(admin: KeycloakAdminClient) -> object:
    """Write an attribute the realm does not declare."""
    user_id = await admin.create_user(ANA)
    return await admin.merge_attributes(user_id, {"phone": "1"})


def failing(path: str, failure: httpx.HTTPError | int) -> FakeKeycloakServer:
    """Build a realm whose next ``POST`` to ``path`` fails."""
    server = FakeKeycloakServer()
    server.fail_next("POST", path, failure)
    return server


async def answer(
    server: FakeKeycloakServer,
    call: Call,
    *,
    handlers: bool = True,
    language: str | None = None,
) -> httpx.Response:
    """Run ``call`` inside a route and return what the client receives.

    Args:
        server (FakeKeycloakServer): The realm.
        call (Call): What the route does.
        handlers (bool): Whether the app registers the SDK's handlers.
        language (str | None): ``Accept-Language``; also turns the built-in
            catalog on.

    Returns:
        httpx.Response: The answer.
    """
    app = FastAPI()
    if handlers:
        register_exception_handlers(
            app, catalog=default_message_catalog() if language else None
        )
    async with server.client() as admin:

        @app.post("/accounts")
        async def accounts() -> None:
            await call(admin)

        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as http:
            headers = {"Accept-Language": language} if language else {}
            return await http.post("/accounts", headers=headers)


CASES: list[Any] = [
    pytest.param(
        lambda: failing("/users", 500),
        create,
        KeycloakException,
        (502, "KEYCLOAK_ERROR", 500, True),
        id="error",
    ),
    pytest.param(
        lambda: failing("/users", httpx.ReadTimeout("slow")),
        create,
        KeycloakUnavailableException,
        (503, "KEYCLOAK_UNAVAILABLE", None, True),
        id="unavailable-after-sending",
    ),
    pytest.param(
        lambda: failing("/token", 401),
        create,
        KeycloakAuthException,
        (502, "KEYCLOAK_AUTH_ERROR", 401, False),
        id="auth",
    ),
    pytest.param(
        lambda: failing("/users", 400),
        create,
        KeycloakRefusedException,
        (400, "KEYCLOAK_REQUEST_REFUSED", 400, False),
        id="refused-400",
    ),
    pytest.param(
        lambda: failing("/users", 403),
        create,
        KeycloakRefusedException,
        (403, "KEYCLOAK_REQUEST_REFUSED", 403, False),
        id="refused-403-stays-403",
    ),
    pytest.param(
        FakeKeycloakServer,
        read_missing,
        KeycloakNotFoundException,
        (404, "KEYCLOAK_NOT_FOUND", 404, False),
        id="not-found",
    ),
    pytest.param(
        FakeKeycloakServer,
        create_twice,
        KeycloakConflictException,
        (409, "KEYCLOAK_CONFLICT", 409, False),
        id="conflict",
    ),
    pytest.param(
        FakeKeycloakServer,
        write_undeclared,
        KeycloakAttributesIgnoredException,
        (502, "KEYCLOAK_ATTRIBUTES_IGNORED", None, True),
        id="attributes-ignored",
    ),
]
"""Realm, call, SDK class, and ``(status, code, upstream, maybe_applied)``."""


class TestReexport:
    """Both paths serve the same objects."""

    def test_every_name_of_the_package_is_the_same_object(self) -> None:
        assert keycloak.__all__ == package.__all__
        for name in package.__all__:
            assert getattr(keycloak, name) is getattr(package, name), name

    def test_identity_mirrors_the_package(self) -> None:
        assert identity.__all__ == tempest_integrations.identity.__all__

    @pytest.mark.parametrize("name", ["FakeKeycloakServer", "KeycloakActionsEmail"])
    def test_the_fakes_are_the_same_objects(self, name: str) -> None:
        assert name in fakes.__all__
        assert getattr(fakes, name) is getattr(package_fakes, name)

    def test_integrations_does_not_load_keycloak(self) -> None:
        """The subpackage is resolved on first access."""
        code = (
            "import sys, tempest_fastapi_sdk.integrations as i;"
            "assert 'tempest_integrations.identity' not in sys.modules;"
            "i.identity.keycloak.KeycloakAdminClient;"
            "assert 'fastapi' not in sys.modules"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True)
        assert result.returncode == 0, result.stderr.decode()


@pytest.mark.parametrize(("server", "call", "expected", "answered"), CASES)
class TestErrors:
    """Each error, raised by the client itself."""

    async def test_the_client_raises_the_sdk_class(
        self,
        server: Callable[[], FakeKeycloakServer],
        call: Call,
        expected: type[KeycloakException],
        answered: tuple[int, str, int | None, bool],
    ) -> None:
        async with server().client() as admin:
            with pytest.raises(package.KeycloakError) as caught:
                await call(admin)
        error = caught.value
        assert type(error) is expected
        assert (
            error.status_code,
            error.code,
            error.upstream_status,
            error.maybe_applied,
        ) == answered
        assert "s3cret-pw" not in f"{error!r} {error.details}"

    @pytest.mark.parametrize("handlers", [True, False])
    async def test_a_route_answers_the_status_and_the_code(
        self,
        server: Callable[[], FakeKeycloakServer],
        call: Call,
        expected: type[KeycloakException],
        answered: tuple[int, str, int | None, bool],
        handlers: bool,
    ) -> None:
        """Without the handlers, FastAPI still answers the status."""
        response = await answer(server(), call, handlers=handlers)
        status, code, upstream, maybe_applied = answered
        assert response.status_code == status
        if handlers:
            body = response.json()
            assert body["code"] == code
            assert body["details"]["status"] == upstream
            assert body["details"]["maybe_applied"] is maybe_applied


def test_the_cases_cover_every_error_of_the_package() -> None:
    covered = {case.values[2] for case in CASES}
    errors = {name for name in package.__all__ if name.endswith("Error")}
    assert {f"{cls.__name__.removesuffix('Exception')}Error" for cls in covered} == (
        errors
    )


def test_the_ignored_attributes_are_named() -> None:
    error = package.KeycloakAttributesIgnoredError.for_attributes(
        ["cpf", "phone"], maybe_applied=False
    )
    assert isinstance(error, KeycloakAttributesIgnoredException)
    assert error.attributes == ("cpf", "phone")
    assert (error.reason, error.details["attributes"]) == (
        "attributes_ignored",
        ["cpf", "phone"],
    )


@pytest.mark.parametrize(
    ("language", "text"),
    [
        ("pt-BR", "O Keycloak recusou a requisição: password: too short {x}"),
        ("en-US", "Keycloak refused the request: password: too short {x}"),
    ],
)
async def test_the_translated_refusal_keeps_keycloaks_message(
    language: str, text: str
) -> None:
    async def refuse(admin: KeycloakAdminClient) -> object:
        raise package.KeycloakRefusedError.build(
            upstream_status=400, message="password: too short {x}"
        )

    response = await answer(FakeKeycloakServer(), refuse, language=language)
    assert response.json()["detail"] == text


async def test_a_failure_inside_the_block_deletes_the_account() -> None:
    server = FakeKeycloakServer(roles=["producer"])
    async with server.client() as admin:
        with pytest.raises(RuntimeError, match="insert failed"):
            async with admin.provisioned_user(ANA, roles=["producer"]):
                raise RuntimeError("insert failed")
    assert dict(server.users) == {}
