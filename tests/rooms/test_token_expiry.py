"""A game-room socket closes when the token that opened it expires.

The identity was resolved once at the handshake, so a player whose access
token expired, or whose sessions were revoked, kept playing as that user
for as long as the heartbeat was answered.
"""

from __future__ import annotations

import time
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tempest_fastapi_sdk.rooms import (
    UNAUTHORIZED_CLOSE_CODE,
    RoomRegistry,
    make_game_room_router,
    make_jwt_room_identity_resolver,
)
from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.utils import ACCESS_TOKEN_TYPE, JWTUtils

SETTINGS: WebSocketSettings = WebSocketSettings(  # type: ignore[call-arg]
    _env_file=None,
    WS_HEARTBEAT_SECONDS=3600,
    WS_HEARTBEAT_TIMEOUT_SECONDS=3600,
)
"""A heartbeat slow enough to stay out of the way."""

TOKEN_TTL: timedelta = timedelta(seconds=3)
"""Lifetime of the token; ``exp`` is whole seconds."""


def _client(tokens: JWTUtils, *, close_on_token_expiry: bool = True) -> TestClient:
    """Mount a room router that requires a JWT identity.

    Args:
        tokens (JWTUtils): The signing helper.
        close_on_token_expiry (bool): Passthrough to the router.

    Returns:
        TestClient: The client.
    """
    registry = RoomRegistry(identity_resolver=make_jwt_room_identity_resolver(tokens))
    app = FastAPI()
    app.include_router(
        make_game_room_router(
            registry,
            settings=SETTINGS,
            close_on_token_expiry=close_on_token_expiry,
        )
    )
    return TestClient(app)


def _token(tokens: JWTUtils) -> str:
    """Sign a short-lived access token.

    Args:
        tokens (JWTUtils): The signing helper.

    Returns:
        str: The token.
    """
    return tokens.encode(
        {"sub": "11111111-1111-1111-1111-111111111111", "typ": ACCESS_TOKEN_TYPE},
        ttl=TOKEN_TTL,
    )


class TestRoomTokenExpiry:
    def test_socket_closes_with_4401_at_exp(self) -> None:
        tokens = JWTUtils(secret="s" * 32)
        with (
            _client(tokens) as client,
            client.websocket_connect(f"/rooms/ws?token={_token(tokens)}") as ws,
        ):
            assert ws.receive_json()["type"] == "hello"
            time.sleep(TOKEN_TTL.total_seconds() + 1)
            ws.send_json({"type": "create", "name": "late"})
            with pytest.raises(WebSocketDisconnect) as closed:
                while True:
                    ws.receive_json()
        assert closed.value.code == UNAUTHORIZED_CLOSE_CODE

    def test_opt_out_keeps_the_socket(self) -> None:
        tokens = JWTUtils(secret="s" * 32)
        with (
            _client(tokens, close_on_token_expiry=False) as client,
            client.websocket_connect(f"/rooms/ws?token={_token(tokens)}") as ws,
        ):
            assert ws.receive_json()["type"] == "hello"
            time.sleep(TOKEN_TTL.total_seconds() + 1)
            ws.send_json({"type": "create", "name": "late"})
            assert ws.receive_json()["type"] == "welcome"
