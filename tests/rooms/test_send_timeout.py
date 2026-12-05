"""RoomRegistry: a player who stops reading does not hold the sender (#969)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from tempest_fastapi_sdk.rooms import (
    BROADCAST_SLOT,
    DEFAULT_SEND_TIMEOUT_SECONDS,
    SLOW_CONSUMER_CLOSE_CODE,
    NotInRoomError,
    Room,
    RoomMember,
    RoomPolicy,
    RoomRegistry,
)
from tempest_fastapi_sdk.rooms._delivery import CLOSE_TIMEOUT_SECONDS

SEND_TIMEOUT: float = 0.2


class FakePeer:
    """A connection that records what the server sent it."""

    def __init__(self) -> None:
        self.json: list[dict[str, Any]] = []
        self.bytes: list[bytes] = []
        self.closed: tuple[int, str] | None = None
        self.received_at: list[float] = []

    async def send_json(self, message: dict[str, Any], /) -> None:
        self.json.append(message)
        self.received_at.append(time.perf_counter())

    async def send_bytes(self, data: bytes, /) -> None:
        self.bytes.append(data)

    async def close(self, code: int, reason: str, /) -> None:
        self.closed = (code, reason)

    def types(self) -> list[str]:
        return [message["type"] for message in self.json]


class StalledPeer(FakePeer):
    """A connection whose writes never finish once it is armed.

    Stands for a client that stopped reading: its socket buffer is full, so
    every write parks on the TCP window forever. Its close hangs too, as a
    close frame queues behind the same buffer.
    """

    def __init__(self, *, close_hangs: bool = True) -> None:
        super().__init__()
        self.stalled: bool = False
        self.close_hangs: bool = close_hangs
        self.close_calls: list[int] = []

    async def _hang(self) -> None:
        await asyncio.Event().wait()

    async def send_json(self, message: dict[str, Any], /) -> None:
        if self.stalled:
            await self._hang()
        await super().send_json(message)

    async def send_bytes(self, data: bytes, /) -> None:
        if self.stalled:
            await self._hang()
        await super().send_bytes(data)

    async def close(self, code: int, reason: str, /) -> None:
        self.close_calls.append(code)
        if self.close_hangs:
            await self._hang()


class TextPeer(FakePeer):
    """A connection that takes control messages already encoded."""

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []

    async def send_text(self, text: str, /) -> None:
        self.texts.append(text)


async def _room_with_stalled_player(
    registry: RoomRegistry, *, close_hangs: bool = True
) -> tuple[Room, RoomMember, list[FakePeer], StalledPeer, RoomMember]:
    """Seat a host, two healthy guests and one player who will stall."""
    host_peer = FakePeer()
    room, host = await registry.create(host_peer)
    healthy = [host_peer]
    for _ in range(2):
        peer = FakePeer()
        await registry.join(room.code, peer)
        healthy.append(peer)
    stalled_peer = StalledPeer(close_hangs=close_hangs)
    _, stalled = await registry.join(room.code, stalled_peer)
    stalled_peer.stalled = True
    return room, host, healthy, stalled_peer, stalled


class TestSendTimeout:
    """A stalled player costs the sender at most ``send_timeout``."""

    def test_default_matches_the_websocket_hub(self) -> None:
        assert RoomRegistry().send_timeout == DEFAULT_SEND_TIMEOUT_SECONDS == 5.0
        assert SLOW_CONSUMER_CLOSE_CODE == 1013

    @pytest.mark.parametrize("value", [0, -1.0])
    def test_refuses_a_non_positive_timeout(self, value: float) -> None:
        with pytest.raises(ValueError, match="send_timeout"):
            RoomRegistry(send_timeout=value)

    async def test_json_broadcast_returns_and_evicts_the_stalled_player(
        self,
    ) -> None:
        registry = RoomRegistry(send_timeout=SEND_TIMEOUT)
        room, host, healthy, stalled_peer, stalled = await _room_with_stalled_player(
            registry
        )
        start = time.perf_counter()
        await asyncio.wait_for(
            registry.relay_json(room, host, {"type": "move"}), timeout=5
        )
        elapsed = time.perf_counter() - start
        assert elapsed < SEND_TIMEOUT + CLOSE_TIMEOUT_SECONDS + 0.5
        for peer in healthy[1:]:
            message_index = peer.types().index("message")
            assert peer.received_at[message_index] - start < SEND_TIMEOUT
            assert peer.json[-1] == {
                "type": "player_left",
                "player_id": stalled.player_id,
                "slot": stalled.slot,
            }
        assert stalled_peer.close_calls == [SLOW_CONSUMER_CLOSE_CODE]
        assert stalled.player_id not in room.members
        assert room.free_slot() == stalled.slot

    async def test_sender_waits_send_timeout_when_the_close_returns(self) -> None:
        registry = RoomRegistry(send_timeout=SEND_TIMEOUT)
        room, host, _, stalled_peer, stalled = await _room_with_stalled_player(
            registry, close_hangs=False
        )
        start = time.perf_counter()
        await registry.relay_json(room, host, {"type": "move"})
        assert time.perf_counter() - start < SEND_TIMEOUT + 0.15
        assert stalled_peer.close_calls == [SLOW_CONSUMER_CLOSE_CODE]
        assert stalled.player_id not in room.members

    async def test_stalled_players_are_evicted_concurrently(self) -> None:
        registry = RoomRegistry(send_timeout=SEND_TIMEOUT)
        room, host = await registry.create(FakePeer())
        stalled_peers = [StalledPeer() for _ in range(3)]
        for peer in stalled_peers:
            await registry.join(room.code, peer)
            peer.stalled = True
        start = time.perf_counter()
        await registry.relay_json(room, host, {"type": "move"})
        assert time.perf_counter() - start < SEND_TIMEOUT + CLOSE_TIMEOUT_SECONDS + 0.5
        assert list(room.members) == [host.player_id]

    async def test_next_message_is_not_held_by_the_stalled_player(self) -> None:
        registry = RoomRegistry(
            RoomPolicy(messages_per_second=1000, burst=1000),
            send_timeout=SEND_TIMEOUT,
        )
        room, host, healthy, _, _ = await _room_with_stalled_player(registry)
        await registry.relay_bytes(room, host, BROADCAST_SLOT, b"first")
        start = time.perf_counter()
        for index in range(20):
            await registry.relay_bytes(room, host, BROADCAST_SLOT, bytes([index]))
        assert time.perf_counter() - start < SEND_TIMEOUT
        for peer in healthy[1:]:
            assert len(peer.bytes) == 21

    async def test_binary_broadcast_evicts_the_stalled_player(self) -> None:
        registry = RoomRegistry(send_timeout=SEND_TIMEOUT)
        room, host, healthy, stalled_peer, stalled = await _room_with_stalled_player(
            registry
        )
        start = time.perf_counter()
        await asyncio.wait_for(
            registry.relay_bytes(room, host, BROADCAST_SLOT, b"tick"), timeout=5
        )
        assert time.perf_counter() - start < SEND_TIMEOUT + CLOSE_TIMEOUT_SECONDS + 0.5
        for peer in healthy[1:]:
            assert peer.bytes == [bytes([host.slot]) + b"tick"]
        assert stalled_peer.close_calls == [SLOW_CONSUMER_CLOSE_CODE]
        assert stalled.player_id not in room.members

    async def test_direct_message_to_a_stalled_player_evicts_it(self) -> None:
        registry = RoomRegistry(send_timeout=SEND_TIMEOUT)
        room, host, _, stalled_peer, stalled = await _room_with_stalled_player(registry)
        await asyncio.wait_for(
            registry.relay_json(room, host, {"type": "dm"}, to=stalled.player_id),
            timeout=5,
        )
        assert stalled_peer.close_calls == [SLOW_CONSUMER_CLOSE_CODE]
        assert stalled.player_id not in room.members

    async def test_stalled_host_hands_the_room_over(self) -> None:
        registry = RoomRegistry(send_timeout=SEND_TIMEOUT)
        host_peer = StalledPeer()
        room, _ = await registry.create(host_peer)
        guest_peer = FakePeer()
        _, guest = await registry.join(room.code, guest_peer)
        host_peer.stalled = True
        await asyncio.wait_for(
            registry.relay_json(room, guest, {"type": "move"}), timeout=5
        )
        assert room.host_id == guest.player_id
        assert guest_peer.json[-1] == {
            "type": "host_changed",
            "host_id": guest.player_id,
        }

    async def test_evicted_player_cannot_relay_into_the_room(self) -> None:
        registry = RoomRegistry(send_timeout=SEND_TIMEOUT)
        room, host, healthy, _, stalled = await _room_with_stalled_player(registry)
        await registry.relay_json(room, host, {"type": "move"})
        received = len(healthy[0].json)
        with pytest.raises(NotInRoomError):
            await registry.relay_json(room, stalled, {"type": "late"})
        with pytest.raises(NotInRoomError):
            await registry.relay_bytes(room, stalled, BROADCAST_SLOT, b"late")
        assert len(healthy[0].json) == received

    async def test_none_waits_for_the_write(self) -> None:
        registry = RoomRegistry(send_timeout=None)
        room, host, _, _, stalled = await _room_with_stalled_player(registry)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(
                registry.relay_json(room, host, {"type": "move"}), timeout=0.5
            )
        assert stalled.player_id in room.members


class TestEncodedOnce:
    """A broadcast encodes the control message once, not once per player."""

    async def test_text_peers_get_the_same_encoded_string(self) -> None:
        registry = RoomRegistry()
        peers = [TextPeer() for _ in range(3)]
        room, host = await registry.create(peers[0])
        for peer in peers[1:]:
            await registry.join(room.code, peer)
        await registry.relay_json(room, host, {"type": "move", "x": 1})
        texts = [peer.texts[-1] for peer in peers[1:]]
        assert texts[0] is texts[1]
        assert json.loads(texts[0]) == {
            "type": "message",
            "from": host.player_id,
            "data": {"type": "move", "x": 1},
        }

    async def test_peer_without_send_text_still_gets_the_dict(self) -> None:
        registry = RoomRegistry()
        room, host = await registry.create(FakePeer())
        guest_peer = FakePeer()
        await registry.join(room.code, guest_peer)
        await registry.relay_json(room, host, {"type": "move"})
        assert guest_peer.json[-1]["data"] == {"type": "move"}
