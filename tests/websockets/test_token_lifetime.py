"""An authenticated socket does not outlive its credential.

The handshake was the socket's only authentication step: a socket opened
with a short-lived access token kept receiving ``hub.send_to`` frames after
the token expired, and nothing could close a user's sockets when their
sessions were revoked. The router now closes at the token's ``exp`` with
``4401``, and :meth:`WebSocketHub.disconnect_user` is the revoker a
``UserAuthService`` runs on logout-everywhere.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.utils import ACCESS_TOKEN_TYPE, JWTUtils
from tempest_fastapi_sdk.websockets import (
    WebSocketConnection,
    WebSocketHub,
    make_jwt_bearer_resolver,
    make_websocket_router,
)
from tempest_fastapi_sdk.websockets._token_lifetime import unverified_jwt_expiry
from tempest_fastapi_sdk.websockets.schemas import WSEnvelope

USER_ID: UUID = UUID("11111111-1111-1111-1111-111111111111")
"""Subject of every token in these tests."""

TOKEN_TTL: timedelta = timedelta(seconds=3)
"""Lifetime of the access token the socket opens with.

``exp`` is whole seconds, so three seconds leaves at least two between the
handshake and the expiry, enough for a slow handshake on a loaded runner.
"""


def _tokens() -> JWTUtils:
    """Build the signing helper.

    Returns:
        JWTUtils: The helper.
    """
    return JWTUtils(secret="s" * 32)


def _app(tokens: JWTUtils, hub: WebSocketHub, **router_kwargs: bool) -> FastAPI:
    """Mount a router whose handler pushes a private frame on ``trigger``.

    Args:
        tokens (JWTUtils): The signing helper.
        hub (WebSocketHub): The shared hub.
        **router_kwargs (bool): Passthrough to ``make_websocket_router``.

    Returns:
        FastAPI: The application.
    """

    async def handler(
        ws: WebSocket,
        connection: WebSocketConnection,
        hub: WebSocketHub,
    ) -> None:
        """Answer each ``trigger`` with a private ``send_to`` frame.

        Args:
            ws (WebSocket): The accepted socket.
            connection (WebSocketConnection): The hub handle.
            hub (WebSocketHub): The shared hub.
        """
        while True:
            message = await ws.receive_json()
            if message.get("type") == "trigger":
                await hub.send_to(
                    connection.user_id,
                    WSEnvelope(type="private", data={"secret": "dummy-event"}),
                )

    app = FastAPI()
    app.include_router(
        make_websocket_router(
            handler,
            hub=hub,
            bearer_resolver=make_jwt_bearer_resolver(tokens),
            settings=WebSocketSettings(
                WS_HEARTBEAT_SECONDS=3600,
                WS_HEARTBEAT_TIMEOUT_SECONDS=3600,
            ),
            **router_kwargs,
        )
    )
    return app


def _short_token(tokens: JWTUtils) -> str:
    """Sign an access token that expires in :data:`TOKEN_TTL`.

    Args:
        tokens (JWTUtils): The signing helper.

    Returns:
        str: The token.
    """
    return tokens.encode(
        {"sub": str(USER_ID), "typ": ACCESS_TOKEN_TYPE},
        ttl=TOKEN_TTL,
    )


class TestTokenExpiry:
    def test_socket_closes_with_4401_at_exp(self) -> None:
        tokens = _tokens()
        hub = WebSocketHub()
        token = _short_token(tokens)
        with (
            TestClient(_app(tokens, hub)) as client,
            client.websocket_connect(f"/ws?token={token}") as ws,
        ):
            assert ws.receive_json()["type"] == "hello"
            time.sleep(TOKEN_TTL.total_seconds() + 1)
            ws.send_json({"type": "trigger"})
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
        assert closed.value.code == 4401
        assert hub.online_users() == set()

    def test_opt_out_keeps_the_handshake_only_lifetime(self) -> None:
        tokens = _tokens()
        token = _short_token(tokens)
        with (
            TestClient(_app(tokens, WebSocketHub(), close_on_token_expiry=False)) as c,
            c.websocket_connect(f"/ws?token={token}") as ws,
        ):
            assert ws.receive_json()["type"] == "hello"
            time.sleep(TOKEN_TTL.total_seconds() + 1)
            ws.send_json({"type": "trigger"})
            assert ws.receive_json()["type"] == "private"


class TestUnverifiedExpiry:
    def test_reads_the_exp_claim(self) -> None:
        token = _tokens().encode({"sub": str(USER_ID)}, ttl=timedelta(minutes=5))
        expiry = unverified_jwt_expiry(token)
        assert expiry is not None
        assert 0 < expiry - time.time() <= 300

    @pytest.mark.parametrize(
        "token",
        [
            pytest.param("opaque-session-token", id="opaque"),
            pytest.param("a.!!!.c", id="bad-base64"),
            pytest.param(
                "a." + base64.urlsafe_b64encode(b"[1]").decode() + ".c",
                id="not-an-object",
            ),
            pytest.param(
                "a."
                + base64.urlsafe_b64encode(json.dumps({"exp": True}).encode()).decode()
                + ".c",
                id="bool-exp",
            ),
            pytest.param(
                "a." + base64.urlsafe_b64encode(b'{"sub":"x"}').decode() + ".c",
                id="no-exp",
            ),
        ],
    )
    def test_no_usable_exp_is_none(self, token: str) -> None:
        assert unverified_jwt_expiry(token) is None


class _FakeSocket:
    """Records the close code the hub sends."""

    def __init__(self) -> None:
        """Start open."""
        self.closed_with: int | None = None

    async def send_text(self, text: str) -> None:
        """Accept a frame.

        Args:
            text (str): The frame.
        """

    async def close(self, code: int = 1000) -> None:
        """Record the close.

        Args:
            code (int): The close code.
        """
        self.closed_with = code


class TestDisconnectUser:
    async def test_closes_every_socket_of_the_user_only(self) -> None:
        hub = WebSocketHub()
        other = UUID("22222222-2222-2222-2222-222222222222")
        mine: list[Any] = [_FakeSocket(), _FakeSocket()]
        theirs: Any = _FakeSocket()
        for socket in mine:
            await hub.register(USER_ID, socket)
        await hub.register(other, theirs)
        assert await hub.disconnect_user(USER_ID) == 2
        assert [socket.closed_with for socket in mine] == [4401, 4401]
        assert theirs.closed_with is None
        assert hub.online_users() == {other}
        sent = await hub.send_to(USER_ID, WSEnvelope(type="private", data={}))
        assert sent == 0
