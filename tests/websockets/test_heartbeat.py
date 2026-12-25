"""Tests for the public ``heartbeat`` primitive.

Issue #225: the machinery existed but only inside
``make_websocket_router``, which imposes bearer auth at the handshake and
registration in a ``user_id``-keyed hub. An endpoint that fits neither —
an anonymous room addressed by peer id, where the room code is the only
secret — had to reimplement it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketState

from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.websockets import (
    HEARTBEAT_TIMEOUT_CODE,
    Liveness,
    heartbeat,
)
from tempest_fastapi_sdk.websockets.heartbeat import _install_frame_guard


class _RecordingSocket:
    """Feeds a fixed list of ASGI frames through ``receive``."""

    def __init__(self, frames: list[dict[str, Any]]) -> None:
        self._frames = list(frames)
        self.closed_with: int | None = None

    async def receive(self) -> dict[str, Any]:
        """Return the next queued frame.

        Returns:
            dict[str, Any]: The frame.

        Raises:
            AssertionError: When the queue runs dry, which means the
                guard swallowed more than the test expected.
        """
        assert self._frames, "guard consumed more frames than the test queued"
        return self._frames.pop(0)

    async def close(self, code: int = 1000) -> None:
        """Record the close code.

        Args:
            code (int): The close code.
        """
        self.closed_with = code


def _text_frame(payload: str) -> dict[str, Any]:
    """Build an inbound text frame.

    Args:
        payload (str): The frame body.

    Returns:
        dict[str, Any]: The ASGI message.
    """
    return {"type": "websocket.receive", "text": payload}


class TestAnyFrameIsProofOfLife:
    """The rule the issue asks for, tested without waiting on a clock."""

    async def test_application_data_stamps_liveness(self) -> None:
        """A busy peer mid-exchange must not be evicted for not ponging.

        Before v0.261.0 only `{"type": "pong"}` counted, so a client
        deep in an ICE negotiation — demonstrably present — could cross
        the deadline while answering something else.
        """
        live = Liveness(interval_seconds=1, timeout_seconds=2, last_seen=0.0)
        socket = _RecordingSocket([_text_frame('{"type": "offer", "data": {}}')])
        _install_frame_guard(socket, live=live, max_message_bytes=None)  # type: ignore[arg-type]

        message = await socket.receive()

        assert message["text"].startswith('{"type": "offer"')
        assert live.last_seen > 0.0

    async def test_a_pong_stamps_liveness_and_is_swallowed(self) -> None:
        """It answers our ping, so it is protocol and not application data."""
        live = Liveness(interval_seconds=1, timeout_seconds=2, last_seen=0.0)
        socket = _RecordingSocket(
            [
                _text_frame('{"type": "pong", "data": {}}'),
                _text_frame('{"type": "chat.message", "data": {}}'),
            ]
        )
        _install_frame_guard(socket, live=live, max_message_bytes=None)  # type: ignore[arg-type]

        message = await socket.receive()

        assert message["text"].startswith('{"type": "chat.message"')
        assert live.last_seen > 0.0

    async def test_an_unparseable_frame_still_counts(self) -> None:
        """Liveness is about arrival, not about shape."""
        live = Liveness(interval_seconds=1, timeout_seconds=2, last_seen=0.0)
        socket = _RecordingSocket([_text_frame("not json at all")])
        _install_frame_guard(socket, live=live, max_message_bytes=None)  # type: ignore[arg-type]

        await socket.receive()

        assert live.last_seen > 0.0

    async def test_json_nested_past_the_parser_is_application_data(self) -> None:
        """``json.loads`` raises ``RecursionError`` on it, not ``ValueError``."""
        live = Liveness(interval_seconds=1, timeout_seconds=2, last_seen=0.0)
        deep = "[" * 60_000
        socket = _RecordingSocket([_text_frame(deep)])
        _install_frame_guard(socket, live=live, max_message_bytes=None)  # type: ignore[arg-type]

        message = await socket.receive()

        assert message["text"] == deep
        assert live.last_seen > 0.0

    async def test_touch_proves_life_out_of_band(self) -> None:
        """For liveness the socket itself cannot observe."""
        live = Liveness(interval_seconds=1, timeout_seconds=2, last_seen=0.0)

        live.touch()

        assert live.last_seen > 0.0


class TestTheSizeCapIsOptional:
    """A cap is a separate policy from liveness."""

    async def test_no_cap_by_default(self) -> None:
        """The primitive leaves frame size alone unless asked."""
        live = Liveness(interval_seconds=1, timeout_seconds=2)
        socket = _RecordingSocket([_text_frame("x" * 5_000)])
        _install_frame_guard(socket, live=live, max_message_bytes=None)  # type: ignore[arg-type]

        message = await socket.receive()

        assert len(message["text"]) == 5_000
        assert socket.closed_with is None

    async def test_a_cap_closes_with_1009(self) -> None:
        """The router passes its own cap through, and it still bites."""
        live = Liveness(interval_seconds=1, timeout_seconds=2)
        socket = _RecordingSocket([_text_frame("x" * 5_000)])
        _install_frame_guard(socket, live=live, max_message_bytes=100)  # type: ignore[arg-type]

        with pytest.raises(WebSocketDisconnect):
            await socket.receive()

        assert socket.closed_with == 1009


def _anonymous_app(
    settings: WebSocketSettings, ping_message: dict[str, Any] | None = None
) -> FastAPI:
    """Build an endpoint with no auth and no hub, only the heartbeat.

    Args:
        settings (WebSocketSettings): Cadence for the primitive.
        ping_message (dict[str, Any] | None): Forwarded to ``heartbeat``.

    Returns:
        FastAPI: The app, mounting the endpoint at ``/relay``.

    This is the shape issue #225 reported as unreachable: the socket is
    accepted without a bearer, and nothing registers it anywhere.
    """
    app = FastAPI()

    @app.websocket("/relay")
    async def relay(ws: WebSocket) -> None:
        """Echo frames back, announcing the cadence first."""
        await ws.accept()
        async with heartbeat(ws, settings=settings, ping_message=ping_message) as live:
            await ws.send_json(
                {"type": "hello", "heartbeat_seconds": live.interval_seconds}
            )
            try:
                while True:
                    payload = await ws.receive_json()
                    await ws.send_json({"type": "echo", "data": payload})
            except WebSocketDisconnect:
                return

    return app


class TestThePrimitiveWorksWithoutAuthOrHub:
    """The whole point of extracting it."""

    def test_an_anonymous_endpoint_gets_pings(self) -> None:
        """No bearer, no hub, still a heartbeat."""
        app = _anonymous_app(
            WebSocketSettings(
                WS_HEARTBEAT_SECONDS=1,
                WS_HEARTBEAT_TIMEOUT_SECONDS=5,
            )
        )
        with TestClient(app) as client, client.websocket_connect("/relay") as ws:
            hello = ws.receive_json()
            first = ws.receive_json()

        assert hello == {"type": "hello", "heartbeat_seconds": 1}
        assert first["type"] == "ping"

    def test_a_silent_anonymous_peer_is_evicted(self) -> None:
        """The window this closes: a peer gone without a close frame."""
        app = _anonymous_app(
            WebSocketSettings(
                WS_HEARTBEAT_SECONDS=1,
                WS_HEARTBEAT_TIMEOUT_SECONDS=1,
            )
        )
        with (
            TestClient(app) as client,
            client.websocket_connect("/relay") as ws,
            pytest.raises(WebSocketDisconnect) as excinfo,
        ):
            while True:
                ws.receive_json()

        assert excinfo.value.code == HEARTBEAT_TIMEOUT_CODE

    def test_application_traffic_alone_keeps_it_alive(self) -> None:
        """End to end: never pong, only talk, and survive past the deadline."""
        app = _anonymous_app(
            WebSocketSettings(
                WS_HEARTBEAT_SECONDS=1,
                WS_HEARTBEAT_TIMEOUT_SECONDS=2,
            )
        )
        deadline = time.monotonic() + 3.0
        with TestClient(app) as client, client.websocket_connect("/relay") as ws:
            assert ws.receive_json()["type"] == "hello"
            echoes = 0
            while time.monotonic() < deadline:
                ws.send_json({"type": "offer", "data": {}})
                while True:
                    frame = ws.receive_json()
                    if frame["type"] == "echo":
                        echoes += 1
                        break
            ws.send_json({"type": "offer", "data": {}})
            while ws.receive_json()["type"] != "echo":
                continue

        assert echoes > 0


class TestThePingShapeBelongsToTheProtocol:
    def test_the_default_ping_is_the_hub_envelope(self) -> None:
        """Without ``ping_message`` the ping keeps the ``WSEnvelope`` shape."""
        app = _anonymous_app(
            WebSocketSettings(WS_HEARTBEAT_SECONDS=1, WS_HEARTBEAT_TIMEOUT_SECONDS=5)
        )
        with TestClient(app) as client, client.websocket_connect("/relay") as ws:
            ws.receive_json()
            ping = ws.receive_json()
        assert ping == {"type": "ping", "data": {}, "request_id": None}

    def test_a_flat_protocol_sends_its_own_ping(self) -> None:
        """``ping_message`` is sent as is, and the ``pong`` is still swallowed."""
        app = _anonymous_app(
            WebSocketSettings(WS_HEARTBEAT_SECONDS=1, WS_HEARTBEAT_TIMEOUT_SECONDS=5),
            ping_message={"type": "ping"},
        )
        with TestClient(app) as client, client.websocket_connect("/relay") as ws:
            ws.receive_json()
            ping = ws.receive_json()
            ws.send_json({"type": "pong"})
            ws.send_json({"probe": 1})
            echoed = ws.receive_json()
        assert ping == {"type": "ping"}
        assert echoed == {"type": "echo", "data": {"probe": 1}}


class TestTheSocketIsLeftAsItWasFound:
    """Exiting the block undoes what entering it did."""

    async def test_receive_is_restored(self) -> None:
        """So a nested block does not leave a guard behind."""
        settings = WebSocketSettings(
            WS_HEARTBEAT_SECONDS=1,
            WS_HEARTBEAT_TIMEOUT_SECONDS=2,
        )
        socket = _RecordingSocket([])
        original = socket.receive

        async with heartbeat(socket, settings=settings):  # type: ignore[arg-type]
            assert socket.receive != original

        assert socket.receive == original


class _UnreadablePing(Mapping[str, object]):
    """A ping message that fails when the heartbeat reads it."""

    def __getitem__(self, key: str) -> object:
        """Fail the way a lazily built payload does.

        Args:
            key (str): Ignored.

        Returns:
            object: Never returns.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("ping payload is gone")

    def __iter__(self) -> Iterator[str]:
        """Iterate over the single key.

        Returns:
            Iterator[str]: The keys.
        """
        return iter(("type",))

    def __len__(self) -> int:
        """Count the keys.

        Returns:
            int: Always one.
        """
        return 1


class _ConnectedSocket(_RecordingSocket):
    """A socket the beat sees as open."""

    application_state: WebSocketState = WebSocketState.CONNECTED

    def __init__(self) -> None:
        super().__init__([])
        self.sent: list[object] = []

    async def send_json(self, payload: object) -> None:
        """Record an outbound frame.

        Args:
            payload (object): The frame body.
        """
        self.sent.append(payload)


class TestAFailingBeatIsSeen:
    """A beat that dies in silence leaves the dead peer in its slot (#1227)."""

    SETTINGS: WebSocketSettings = WebSocketSettings(
        WS_HEARTBEAT_SECONDS=1, WS_HEARTBEAT_TIMEOUT_SECONDS=5
    )

    async def test_the_failure_is_logged_with_its_label(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Until 1.10.0 nothing was logged.

        Leaving the block cancels the task, and cancelling a task that already
        finished also drops asyncio's ``Task exception was never retrieved``.
        """
        socket = _ConnectedSocket()
        with caplog.at_level(logging.ERROR, logger="tempest_common.lifecycle"):
            async with heartbeat(
                socket,  # type: ignore[arg-type]
                settings=self.SETTINGS,
                ping_message=_UnreadablePing(),
            ) as live:
                live.interval_seconds = 0
                await asyncio.sleep(0.01)

        failures = [
            record
            for record in caplog.records
            if record.name == "tempest_common.lifecycle"
        ]
        assert [vars(record)["background_task"] for record in failures] == [
            "websocket heartbeat"
        ]
        assert "ping payload is gone" in caplog.text

    async def test_leaving_the_block_cancels_the_beat_and_logs_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The cancellation is the normal end, not a failure."""
        socket = _ConnectedSocket()
        with caplog.at_level(logging.ERROR):
            async with heartbeat(socket, settings=self.SETTINGS) as live:  # type: ignore[arg-type]
                live.interval_seconds = 0
                await asyncio.sleep(0.01)
            sent = len(socket.sent)
            await asyncio.sleep(0.01)

        assert sent > 0
        assert len(socket.sent) == sent
        assert caplog.records == []
