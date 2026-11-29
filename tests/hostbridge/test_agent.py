"""The agent app: token mandatory, health open, envelope on every failure."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.hostbridge import (
    MIN_AGENT_TOKEN_LENGTH,
    HostBridge,
    HostBridgeConfig,
    make_hostbridge_agent_app,
    validate_agent_token,
)

TOKEN: str = "k" * MIN_AGENT_TOKEN_LENGTH
"""The shortest token the agent accepts."""


def serves(app: FastAPI, method: str, path: str) -> bool:
    """Whether an app has a route at ``path``, probed without a token.

    A mounted route runs its auth dependency and answers ``401``; a path
    the app does not serve answers ``404`` before any dependency runs.

    Args:
        app (FastAPI): The app.
        method (str): HTTP method.
        path (str): Route path.

    Returns:
        bool: ``True`` when the route exists.
    """
    with TestClient(app) as client:
        return client.request(method, path).status_code != 404


def client_for(app: FastAPI) -> httpx.AsyncClient:
    """Build a client that reaches the app in-process.

    Args:
        app (FastAPI): The app.

    Returns:
        httpx.AsyncClient: The client.
    """
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://agent"
    )


class TestToken:
    """A shell behind a weak secret is refused before it is built."""

    @pytest.mark.parametrize("token", ["", "   "])
    def test_a_missing_token_is_refused(self, token: str) -> None:
        """No token is no app."""
        with pytest.raises(ValueError, match="requires a token"):
            make_hostbridge_agent_app(HostBridge(), token=token)

    def test_a_short_token_is_refused(self) -> None:
        """One character under the floor is refused, naming the floor."""
        with pytest.raises(ValueError, match=f"at least {MIN_AGENT_TOKEN_LENGTH}"):
            validate_agent_token(TOKEN[:-1])

    def test_surrounding_whitespace_is_not_part_of_the_secret(self) -> None:
        """A trailing newline from ``$(cat token)`` does not count as length."""
        assert validate_agent_token(f"  {TOKEN}\n") == TOKEN

    def test_the_floor_is_configurable(self) -> None:
        """A caller may demand more."""
        with pytest.raises(ValueError, match="at least 64"):
            make_hostbridge_agent_app(HostBridge(), token=TOKEN, min_token_length=64)


class TestServed:
    """What the agent answers over HTTP."""

    async def test_health_needs_no_token(self) -> None:
        """A container healthcheck carries no secret."""
        async with client_for(
            make_hostbridge_agent_app(HostBridge(), token=TOKEN)
        ) as client:
            response = await client.get("/health/liveness")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    async def test_the_router_needs_the_token(self) -> None:
        """Without the right ``X-Token`` the envelope says ``UNAUTHORIZED``."""
        async with client_for(
            make_hostbridge_agent_app(HostBridge(), token=TOKEN)
        ) as client:
            missing = await client.get("/system/files/list", params={"path": "/"})
            wrong = await client.get(
                "/system/files/list",
                params={"path": "/"},
                headers={"X-Token": "x" * MIN_AGENT_TOKEN_LENGTH},
            )
        assert missing.status_code == 401
        assert missing.json()["code"] == "UNAUTHORIZED"
        assert wrong.status_code == 401

    async def test_failures_answer_in_the_configured_locale(self) -> None:
        """The envelope carries the code and the agent's sentence."""
        app = make_hostbridge_agent_app(
            HostBridge(HostBridgeConfig()), token=TOKEN, locale="en-US"
        )
        async with client_for(app) as client:
            response = await client.get(
                "/system/files/list",
                params={"path": "/etc"},
                headers={"X-Token": TOKEN},
            )
        assert response.status_code == 400
        assert response.json()["code"] == "HOST_INVALID_PATH"
        assert response.json()["detail"].startswith("Path '/etc'")

    async def test_no_openapi_document_is_published(self) -> None:
        """The agent describes nothing to whoever reaches its port."""
        async with client_for(
            make_hostbridge_agent_app(HostBridge(), token=TOKEN)
        ) as client:
            assert (await client.get("/openapi.json")).status_code == 404
            assert (await client.get("/docs")).status_code == 404

    def test_the_write_side_is_opt_in(self) -> None:
        """Read-only unless ``destructive=True``."""
        read_only = make_hostbridge_agent_app(HostBridge(), token=TOKEN)
        destructive = make_hostbridge_agent_app(
            HostBridge(), token=TOKEN, destructive=True
        )
        assert not serves(read_only, "POST", "/system/exec")
        assert serves(destructive, "POST", "/system/exec")
