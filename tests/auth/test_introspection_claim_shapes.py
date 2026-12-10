"""``IntrospectionAuth`` against upstream answers of the wrong shape.

The application gate used to run Python's ``in`` on whatever the provider
sent: a string claim granted by substring (``"superadmin"`` granted
``required_app="admin"``), a mapping granted by key (``{"admin": false}``),
and a number or boolean raised ``TypeError`` (``500``). A ``200`` whose
body was not a JSON object also escaped as a ``500``. Each case goes
through FastAPI with the SDK's exception handlers, so the status the
client sees is what is asserted.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.auth import IntrospectionAuth

_SUBJECT: str = str(uuid4())


def _app(response: httpx.Response) -> FastAPI:
    """Build an app whose ``/admin`` route requires the ``admin`` app.

    Args:
        response (httpx.Response): What the upstream answers for every
            token.

    Returns:
        FastAPI: The app under test, with the SDK's exception handlers.
    """

    def upstream(request: httpx.Request) -> httpx.Response:
        """Answer the userinfo call with the configured response.

        Args:
            request (httpx.Request): The userinfo request.

        Returns:
            httpx.Response: The configured response.
        """
        return response

    auth = IntrospectionAuth(
        userinfo_url="http://idp.test/userinfo",
        required_app="admin",
        audiences=["svc"],
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)),
    )
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/admin")
    async def admin(
        claims: dict[str, Any] = Depends(auth.get_claims),
    ) -> dict[str, bool]:
        """Answer when the gate let the caller through.

        Args:
            claims (dict[str, Any]): The validated claims.

        Returns:
            dict[str, bool]: A fixed grant marker.
        """
        return {"granted": True}

    return app


async def _status(response: httpx.Response) -> int:
    """Call ``/admin`` with a bearer while the upstream answers ``response``.

    Args:
        response (httpx.Response): The upstream's answer.

    Returns:
        int: The status code the client received.
    """
    transport = httpx.ASGITransport(app=_app(response), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        reply = await client.get("/admin", headers={"Authorization": "Bearer t"})
    return reply.status_code


def _claims(apps: object) -> httpx.Response:
    """Build a ``200`` userinfo answer carrying ``access_apps=apps``.

    Args:
        apps (object): The ``access_apps`` claim value.

    Returns:
        httpx.Response: The upstream answer.
    """
    return httpx.Response(
        200, json={"sub": _SUBJECT, "aud": "svc", "access_apps": apps}
    )


@pytest.mark.parametrize(
    "apps",
    [["admin"], ["other", "admin"], "admin"],
    ids=["list", "list-of-two", "single-string"],
)
async def test_claim_naming_the_app_is_granted(apps: object) -> None:
    """A list of names, or one name as a string, grants by equality."""
    assert await _status(_claims(apps)) == 200


@pytest.mark.parametrize(
    "apps",
    [
        "superadmin",
        "administrator",
        ["superadmin"],
        {"admin": False},
        3,
        1.5,
        True,
        ["admin", 1],
        [["admin"]],
        None,
        [],
        "",
    ],
    ids=[
        "substring",
        "prefix",
        "list-without-it",
        "mapping-key",
        "int",
        "float",
        "bool",
        "list-with-non-string",
        "nested-list",
        "null",
        "empty-list",
        "empty-string",
    ],
)
async def test_claim_not_naming_the_app_is_forbidden(apps: object) -> None:
    """Substring, mapping key, number and mixed list all answer ``403``."""
    assert await _status(_claims(apps)) == 403


async def test_missing_claim_is_forbidden() -> None:
    """No ``access_apps`` at all is a ``403``, not a ``500``."""
    response = httpx.Response(200, json={"sub": _SUBJECT, "aud": "svc"})

    assert await _status(response) == 403


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>maintenance</html>"),
        httpx.Response(200, json=[1, 2]),
        httpx.Response(200, json=None),
        httpx.Response(200, json="admin"),
    ],
    ids=["html", "json-list", "json-null", "json-string"],
)
async def test_body_that_is_not_a_json_object_is_unauthorized(
    response: httpx.Response,
) -> None:
    """A ``200`` the SDK cannot read as claims answers ``401``, not ``500``."""
    assert await _status(response) == 401
