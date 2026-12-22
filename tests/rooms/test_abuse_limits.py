"""Per-owner room cap and failed-join throttling.

Security audit (run-2):

- One principal (an account, or a guest from one address) could open every
  one of ``max_rooms`` rooms, and every other player's ``create`` answered
  ``server_full``. ``max_rooms_per_owner`` caps one owner's open rooms.
- A guest could send unlimited ``join`` guesses over the 32^4 code space on
  one connection: 30 339 misses in 0.15 s, no throttle, then a hit seated
  them in a stranger's room. ``max_failed_joins`` closes the connection
  after a few misses, and ``max_failed_joins_per_owner`` refuses an owner
  who keeps reconnecting.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tempest_fastapi_sdk.rooms import (
    TOO_MANY_ATTEMPTS_CLOSE_CODE,
    RoomIdentity,
    RoomPolicy,
    RoomRegistry,
    RoomSession,
    TooManyAttemptsError,
    TooManyRoomsError,
)


class FakePeer:
    """A connection that records what the server sent it."""

    def __init__(self) -> None:
        self.json: list[dict[str, Any]] = []
        self.closed: tuple[int, str] | None = None

    async def send_json(self, message: dict[str, Any], /) -> None:
        self.json.append(message)

    async def send_bytes(self, data: bytes, /) -> None:
        return None

    async def close(self, code: int, reason: str, /) -> None:
        self.closed = (code, reason)


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now: float = 100.0

    def __call__(self) -> float:
        return self.now


def _unused_code(registry: RoomRegistry, index: int) -> str:
    code = f"Z{index:03d}".replace("0", "A").replace("1", "B")
    assert registry.get(code) is None
    return code


class TestRoomsPerOwner:
    async def test_identity_beyond_the_cap_is_refused(self) -> None:
        registry = RoomRegistry(RoomPolicy(max_rooms=10, max_rooms_per_owner=2))
        mallory = RoomIdentity(player_id="mallory", name="m")
        for _ in range(2):
            await registry.create(FakePeer(), identity=mallory)
        with pytest.raises(TooManyRoomsError):
            await registry.create(FakePeer(), identity=mallory)
        alice = RoomIdentity(player_id="alice", name="a")
        room, _ = await registry.create(FakePeer(), identity=alice)
        assert registry.room_count == 3
        assert room.owner == "alice"

    async def test_guest_is_counted_by_owner_key(self) -> None:
        registry = RoomRegistry(RoomPolicy(max_rooms=10, max_rooms_per_owner=2))
        for _ in range(2):
            await registry.create(FakePeer(), owner="203.0.113.7")
        with pytest.raises(TooManyRoomsError):
            await registry.create(FakePeer(), owner="203.0.113.7")
        await registry.create(FakePeer(), owner="198.51.100.9")

    async def test_dropped_rooms_in_grace_still_count(self) -> None:
        registry = RoomRegistry(
            RoomPolicy(max_rooms=10, max_rooms_per_owner=1, reconnect_grace_seconds=60)
        )
        peer = FakePeer()
        room, member = await registry.create(peer, owner="203.0.113.7")
        await registry.disconnect(room, member, peer)
        with pytest.raises(TooManyRoomsError):
            await registry.create(FakePeer(), owner="203.0.113.7")

    async def test_none_disables_the_cap(self) -> None:
        registry = RoomRegistry(RoomPolicy(max_rooms=10, max_rooms_per_owner=None))
        for _ in range(10):
            await registry.create(FakePeer(), owner="203.0.113.7")
        assert registry.room_count == 10

    async def test_session_passes_its_client_key(self) -> None:
        registry = RoomRegistry(RoomPolicy(max_rooms=10, max_rooms_per_owner=1))
        first = RoomSession(registry, FakePeer(), client_key="203.0.113.7")
        await first.handle_text(json.dumps({"type": "create"}))
        peer = FakePeer()
        second = RoomSession(registry, peer, client_key="203.0.113.7")
        await second.handle_text(json.dumps({"type": "create"}))
        assert peer.json[-1]["code"] == "too_many_rooms"

    def test_default_is_bounded(self) -> None:
        assert RoomPolicy().max_rooms_per_owner is not None

    def test_bound_is_validated(self) -> None:
        with pytest.raises(ValueError, match="max_rooms_per_owner"):
            RoomPolicy(max_rooms_per_owner=0)


class TestFailedJoins:
    async def test_sixth_failed_join_closes_the_connection(self) -> None:
        registry = RoomRegistry()
        victim, _ = await registry.create(FakePeer(), name="victim")
        peer = FakePeer()
        session = RoomSession(registry, peer)
        for index in range(5):
            code = _unused_code(registry, index)
            await session.handle_text(json.dumps({"type": "join", "code": code}))
            assert peer.json[-1]["code"] == "room_not_found"
            assert peer.closed is None
        await session.handle_text(json.dumps({"type": "join", "code": victim.code}))
        assert peer.json[-1]["code"] == "too_many_attempts"
        assert peer.closed is not None
        assert peer.closed[0] == TOO_MANY_ATTEMPTS_CLOSE_CODE
        assert session.room is None
        assert len(victim.members) == 1

    async def test_successful_join_after_misses_below_the_limit(self) -> None:
        registry = RoomRegistry()
        room, _ = await registry.create(FakePeer())
        peer = FakePeer()
        session = RoomSession(registry, peer)
        await session.handle_text(
            json.dumps({"type": "join", "code": _unused_code(registry, 1)})
        )
        await session.handle_text(json.dumps({"type": "join", "code": room.code}))
        assert peer.json[-1]["type"] == "welcome"

    async def test_owner_is_throttled_across_connections(self) -> None:
        clock = Clock()
        registry = RoomRegistry(
            RoomPolicy(
                max_failed_joins=None,
                max_failed_joins_per_owner=3,
                failed_join_window_seconds=60,
            ),
            clock=clock,
        )
        room, _ = await registry.create(FakePeer(), owner="host")
        for index in range(3):
            with pytest.raises(Exception, match="no room"):
                await registry.join(
                    _unused_code(registry, index), FakePeer(), owner="203.0.113.7"
                )
        with pytest.raises(TooManyAttemptsError):
            await registry.join(room.code, FakePeer(), owner="203.0.113.7")
        _, member = await registry.join(room.code, FakePeer(), owner="198.51.100.9")
        assert member.slot == 1
        clock.now += 61
        _, again = await registry.join(room.code, FakePeer(), owner="203.0.113.7")
        assert again.slot == 2

    async def test_identity_is_throttled_by_player_id(self) -> None:
        registry = RoomRegistry(
            RoomPolicy(max_failed_joins=None, max_failed_joins_per_owner=1)
        )
        eve = RoomIdentity(player_id="eve", name="e")
        with pytest.raises(Exception, match="no room"):
            await registry.join(_unused_code(registry, 1), FakePeer(), identity=eve)
        with pytest.raises(TooManyAttemptsError):
            await registry.join(
                _unused_code(registry, 2), FakePeer(), identity=eve, owner="x"
            )

    async def test_limits_can_be_disabled(self) -> None:
        registry = RoomRegistry(
            RoomPolicy(max_failed_joins=None, max_failed_joins_per_owner=None)
        )
        peer = FakePeer()
        session = RoomSession(registry, peer, client_key="203.0.113.7")
        for index in range(20):
            await session.handle_text(
                json.dumps({"type": "join", "code": _unused_code(registry, index)})
            )
        assert {message["code"] for message in peer.json} == {"room_not_found"}
        assert peer.closed is None

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"max_failed_joins": 0},
            {"max_failed_joins_per_owner": 0},
            {"failed_join_window_seconds": 0},
        ],
    )
    def test_bounds_are_validated(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            RoomPolicy(**kwargs)


class TestWebSocketTransport:
    @staticmethod
    def _client(
        registry: RoomRegistry,
        **kwargs: Any,
    ) -> Any:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from tempest_fastapi_sdk.rooms import make_game_room_router
        from tempest_fastapi_sdk.settings import WebSocketSettings

        settings = WebSocketSettings(  # type: ignore[call-arg]
            _env_file=None,
            WS_HEARTBEAT_SECONDS=30,
            WS_HEARTBEAT_TIMEOUT_SECONDS=60,
            WS_MAX_MESSAGE_BYTES=1024,
        )
        app = FastAPI()
        app.include_router(make_game_room_router(registry, settings=settings, **kwargs))
        return TestClient(app)

    def test_guest_rooms_are_charged_to_the_peer_address(self) -> None:
        registry = RoomRegistry(RoomPolicy(max_rooms_per_owner=1))
        with (
            self._client(registry) as client,
            client.websocket_connect("/rooms/ws") as first,
            client.websocket_connect("/rooms/ws") as second,
        ):
            first.receive_json()
            second.receive_json()
            first.send_json({"type": "create"})
            welcome = first.receive_json()
            assert welcome["type"] == "welcome"
            second.send_json({"type": "create"})
            assert second.receive_json()["code"] == "too_many_rooms"
            room = registry.get(welcome["room"]["code"])
            assert room is not None
            assert room.owner == "testclient"

    def test_custom_client_key(self) -> None:
        registry = RoomRegistry(RoomPolicy(max_rooms_per_owner=1))
        keys = iter(["a", "b"])
        with (
            self._client(registry, client_key=lambda ws: next(keys)) as client,
            client.websocket_connect("/rooms/ws") as first,
            client.websocket_connect("/rooms/ws") as second,
        ):
            first.receive_json()
            second.receive_json()
            first.send_json({"type": "create"})
            first_code = first.receive_json()["room"]["code"]
            second.send_json({"type": "create"})
            second_code = second.receive_json()["room"]["code"]
            owners = {
                room.owner
                for room in (registry.get(first_code), registry.get(second_code))
                if room is not None
            }
            assert owners == {"a", "b"}

    def test_connection_is_closed_after_failed_joins(self) -> None:
        from starlette.websockets import WebSocketDisconnect

        registry = RoomRegistry(RoomPolicy(max_failed_joins=2))
        with (
            self._client(registry) as client,
            client.websocket_connect("/rooms/ws") as ws,
        ):
            ws.receive_json()
            for index in range(2):
                ws.send_json({"type": "join", "code": _unused_code(registry, index)})
                assert ws.receive_json()["code"] == "room_not_found"
            ws.send_json({"type": "join", "code": "ABCD"})
            assert ws.receive_json()["code"] == "too_many_attempts"
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_json()
            assert exc.value.code == TOO_MANY_ATTEMPTS_CLOSE_CODE


class TestTcpTransport:
    async def test_failed_joins_close_with_a_frame_and_rooms_charge_the_peer(
        self,
    ) -> None:
        import asyncio

        from tempest_fastapi_sdk.rooms import (
            FRAME_JSON,
            encode_frame,
            read_frame,
            serve_game_rooms_tcp,
        )

        registry = RoomRegistry(RoomPolicy(max_failed_joins=1, max_rooms_per_owner=1))
        server = await serve_game_rooms_tcp(registry, port=0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)

        async def send(message: dict[str, Any]) -> None:
            writer.write(encode_frame(FRAME_JSON, json.dumps(message).encode()))
            await writer.drain()

        async def receive() -> dict[str, Any]:
            _, payload = await asyncio.wait_for(read_frame(reader), timeout=5)
            decoded: dict[str, Any] = json.loads(payload)
            return decoded

        try:
            assert (await receive())["type"] == "hello"
            await send({"type": "create"})
            welcome = await receive()
            room = registry.get(welcome["room"]["code"])
            assert room is not None
            assert room.owner == "127.0.0.1"
            await send({"type": "leave"})
            assert (await receive())["type"] == "left"
            await send({"type": "join", "code": _unused_code(registry, 1)})
            assert (await receive())["code"] == "room_not_found"
            await send({"type": "join", "code": _unused_code(registry, 2)})
            assert (await receive())["code"] == "too_many_attempts"
            assert await receive() == {
                "type": "close",
                "code": TOO_MANY_ATTEMPTS_CLOSE_CODE,
                "reason": "too many attempts",
            }
            with pytest.raises(asyncio.IncompleteReadError):
                await asyncio.wait_for(read_frame(reader), timeout=5)
        finally:
            writer.close()
            server.close()
            await server.wait_closed()
