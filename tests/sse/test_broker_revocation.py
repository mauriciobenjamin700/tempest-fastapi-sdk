"""``SSEBroker.close_channel`` and ``disconnect_user`` end open streams.

An open stream used to keep delivering the user's private events until the
client disconnected, after a password reset or a logout-everywhere had
revoked every session: the broker had no way to end a channel's streams.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from tempest_fastapi_sdk.sse import SSEBroker

USER_ID: UUID = UUID("11111111-1111-1111-1111-111111111111")
"""The user whose channel is ``str(USER_ID)``."""


class TestCloseChannel:
    async def test_ends_the_stream_and_drops_queued_events(self) -> None:
        broker = SSEBroker(heartbeat_seconds=None)
        stream = broker.register("room")
        await broker.publish("room", "queued-before-revocation")

        assert broker.close_channel("room") == 1

        frames = [frame async for frame in stream.stream()]
        assert frames == []
        assert stream.dropped_events == 1
        assert broker.local_subscribers("room") == 0

    async def test_later_publishes_reach_nobody(self) -> None:
        broker = SSEBroker(heartbeat_seconds=None)
        broker.register("room")
        broker.close_channel("room")

        await broker.publish("room", "after")
        assert broker.local_channels() == []

    async def test_other_channels_keep_streaming(self) -> None:
        broker = SSEBroker(heartbeat_seconds=None)
        broker.register("room")
        other = broker.register("lobby")
        broker.close_channel("room")
        await broker.publish("lobby", "still-here")

        frame = await asyncio.wait_for(other.stream().__anext__(), 1.0)
        assert b"still-here" in frame

    async def test_unknown_channel_is_zero(self) -> None:
        assert SSEBroker(heartbeat_seconds=None).close_channel("nobody") == 0


class TestDisconnectUser:
    async def test_closes_the_users_default_channel(self) -> None:
        broker = SSEBroker(heartbeat_seconds=None)
        broker.register(str(USER_ID))
        broker.register(str(USER_ID))

        assert await broker.disconnect_user(USER_ID) == 2
        assert broker.local_subscribers(str(USER_ID)) == 0
