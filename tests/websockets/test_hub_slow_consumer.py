"""A client that stops reading must not stall ``WebSocketHub`` fan-out (#951)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import MutableMapping
from typing import Any
from uuid import UUID, uuid4

import pytest
from starlette.websockets import WebSocket

from tempest_fastapi_sdk.websockets import WebSocketHub, WSEnvelope

SEND_TIMEOUT: float = 0.2
"""Per-socket bound the tests build the hub with."""

CLOSE_BOUND: float = 1.0
"""How long the hub may spend closing a stalled peer (its private constant)."""


class _ReadingPeer:
    """A socket that takes every frame at once."""

    def __init__(self) -> None:
        """Start with no frames."""
        self.frames: list[str] = []
        self.closed_with: int | None = None

    async def send_text(self, text: str) -> None:
        """Record ``text``.

        Args:
            text (str): The frame.
        """
        self.frames.append(text)

    async def send_json(self, payload: dict[str, Any]) -> None:
        """Record ``payload`` the way Starlette encodes it.

        Args:
            payload (dict[str, Any]): The frame.
        """
        self.frames.append(json.dumps(payload, separators=(",", ":")))

    async def close(self, code: int = 1000) -> None:
        """Record the close code.

        Args:
            code (int): The close code.
        """
        self.closed_with = code


class _StalledPeer(_ReadingPeer):
    """A client that stopped reading: every write parks forever.

    Models a full TCP send buffer, where the write awaits a drain that never
    comes. The close frame queues behind the same buffer, so it parks too.
    """

    def __init__(self) -> None:
        """Track the writes that are parked right now."""
        super().__init__()
        self.pending: int = 0
        self.close_attempts: list[int] = []

    async def _park(self) -> None:
        """Wait forever, counting the parked write while it lasts."""
        self.pending += 1
        try:
            await asyncio.Event().wait()
        finally:
            self.pending -= 1

    async def send_text(self, text: str) -> None:
        """Park forever.

        Args:
            text (str): The frame.
        """
        await self._park()

    async def send_json(self, payload: dict[str, Any]) -> None:
        """Park forever.

        Args:
            payload (dict[str, Any]): The frame.
        """
        await self._park()

    async def close(self, code: int = 1000) -> None:
        """Record the attempt, then park forever.

        Args:
            code (int): The close code.
        """
        self.close_attempts.append(code)
        await self._park()


async def _hub_with_stalled_first(
    healthy: int,
) -> tuple[WebSocketHub, _StalledPeer, list[_ReadingPeer], list[UUID]]:
    """Register one stalled peer first, then ``healthy`` reading peers.

    Args:
        healthy (int): How many reading peers to add.

    The bound is set on the public attribute rather than the constructor so
    the test also runs, and fails by hanging, against a hub that predates it.

    Returns:
        tuple[WebSocketHub, _StalledPeer, list[_ReadingPeer], list[UUID]]: The
        hub, the stalled peer, the reading peers and their users (stalled
        user first).
    """
    hub = WebSocketHub()
    hub.send_timeout = SEND_TIMEOUT
    stalled = _StalledPeer()
    users = [uuid4() for _ in range(healthy + 1)]
    await hub.register(users[0], stalled)  # type: ignore[arg-type]
    peers = [_ReadingPeer() for _ in range(healthy)]
    for user, peer in zip(users[1:], peers, strict=True):
        await hub.register(user, peer)  # type: ignore[arg-type]
    return hub, stalled, peers, users


class TestStalledPeerDoesNotStallFanOut:
    """The shape the issue measured: 1 stalled peer registered first + 20."""

    async def test_broadcast_reaches_everyone_else_within_the_bound(self) -> None:
        hub, stalled, peers, _ = await _hub_with_stalled_first(20)
        loop = asyncio.get_running_loop()
        started = loop.time()
        delivered = await asyncio.wait_for(
            hub.broadcast(WSEnvelope(type="news", data={"n": 1})),
            timeout=SEND_TIMEOUT + CLOSE_BOUND + 1.0,
        )
        elapsed = loop.time() - started

        assert delivered == 20
        assert all(len(peer.frames) == 1 for peer in peers)
        assert elapsed < SEND_TIMEOUT + CLOSE_BOUND + 0.5
        assert hub.connection_count() == 20
        assert stalled.close_attempts == [1013]
        assert stalled.pending == 0

    async def test_no_task_outlives_the_broadcast(self) -> None:
        hub, stalled, _, _ = await _hub_with_stalled_first(3)
        before = asyncio.all_tasks()
        await asyncio.wait_for(
            hub.broadcast(WSEnvelope(type="news", data={})),
            timeout=SEND_TIMEOUT + CLOSE_BOUND + 1.0,
        )
        assert asyncio.all_tasks() == before
        assert stalled.pending == 0

    async def test_send_to_is_bounded_for_a_user_with_a_stalled_tab(self) -> None:
        hub = WebSocketHub()
        hub.send_timeout = SEND_TIMEOUT
        user = uuid4()
        stalled = _StalledPeer()
        reading = _ReadingPeer()
        await hub.register(user, stalled)  # type: ignore[arg-type]
        await hub.register(user, reading)  # type: ignore[arg-type]
        delivered = await asyncio.wait_for(
            hub.send_to(user, WSEnvelope(type="ping", data={})),
            timeout=SEND_TIMEOUT + CLOSE_BOUND + 1.0,
        )
        assert delivered == 1
        assert len(reading.frames) == 1
        assert hub.connection_count() == 1

    async def test_send_many_keeps_each_users_own_payload(self) -> None:
        hub, stalled, peers, users = await _hub_with_stalled_first(3)
        envelopes = {
            user: WSEnvelope(type="state", data={"sees": str(user)}) for user in users
        }
        delivered = await asyncio.wait_for(
            hub.send_many(envelopes),
            timeout=SEND_TIMEOUT + CLOSE_BOUND + 1.0,
        )
        assert delivered == 3
        for user, peer in zip(users[1:], peers, strict=True):
            assert [json.loads(f)["data"] for f in peer.frames] == [{"sees": str(user)}]
        assert stalled.close_attempts == [1013]

    async def test_a_dead_peer_is_unregistered_without_a_close(self) -> None:
        hub = WebSocketHub(send_timeout=SEND_TIMEOUT)

        class _Dead(_ReadingPeer):
            async def send_text(self, text: str) -> None:
                raise RuntimeError("peer gone")

        dead = _Dead()
        await hub.register(uuid4(), dead)  # type: ignore[arg-type]
        assert await hub.broadcast(WSEnvelope(type="x", data={})) == 0
        assert hub.connection_count() == 0
        assert dead.closed_with is None


class TestEncoding:
    """One encode per envelope, identical to ``send_json``'s text frame."""

    async def test_frame_matches_starlette_send_json_text_mode(self) -> None:
        captured: list[MutableMapping[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return {"type": "websocket.connect"}

        async def send(message: MutableMapping[str, Any]) -> None:
            captured.append(message)

        scope: dict[str, Any] = {"type": "websocket", "path": "/", "headers": []}
        real = WebSocket(scope, receive, send)
        envelope = WSEnvelope(type="msg", data={"text": "ação ✓", "n": [1, 2.5]})
        await real.accept()
        await real.send_json(envelope.model_dump())
        expected: str = captured[-1]["text"]

        hub = WebSocketHub()
        peer = _ReadingPeer()
        await hub.register(uuid4(), peer)  # type: ignore[arg-type]
        await hub.broadcast(envelope)
        assert peer.frames == [expected]

    async def test_payload_is_encoded_once_per_envelope(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[int] = []
        real_dumps = json.dumps

        def counting_dumps(obj: object, **kwargs: Any) -> str:
            calls.append(1)
            return real_dumps(obj, **kwargs)

        monkeypatch.setattr(
            "tempest_fastapi_sdk.websockets.hub.json.dumps", counting_dumps
        )
        hub = WebSocketHub()
        for _ in range(50):
            await hub.register(uuid4(), _ReadingPeer())  # type: ignore[arg-type]
        assert await hub.broadcast(WSEnvelope(type="x", data={})) == 50
        assert len(calls) == 1

    async def test_unencodable_data_raises_before_any_write(self) -> None:
        hub = WebSocketHub()
        peer = _ReadingPeer()
        user = uuid4()
        await hub.register(user, peer)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            await hub.send_many(
                {
                    user: WSEnvelope(type="ok", data={}),
                    uuid4(): WSEnvelope(type="bad", data={"id": uuid4()}),
                }
            )
        assert peer.frames == []
        assert hub.connection_count() == 1


class TestSendTimeoutParameter:
    """The constructor knob."""

    def test_default_is_five_seconds(self) -> None:
        assert WebSocketHub().send_timeout == 5.0

    @pytest.mark.parametrize("bad", [0, -1.0])
    def test_non_positive_is_rejected(self, bad: float) -> None:
        with pytest.raises(ValueError, match="send_timeout"):
            WebSocketHub(send_timeout=bad)

    async def test_none_waits_for_a_slow_peer(self) -> None:
        hub = WebSocketHub(send_timeout=None)

        class _Slow(_ReadingPeer):
            async def send_text(self, text: str) -> None:
                await asyncio.sleep(0.3)
                self.frames.append(text)

        slow = _Slow()
        await hub.register(uuid4(), slow)  # type: ignore[arg-type]
        assert await hub.broadcast(WSEnvelope(type="x", data={})) == 1
        assert len(slow.frames) == 1
