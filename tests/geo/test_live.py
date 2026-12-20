"""The SDK's real ``SSEBroker`` delivering a :class:`LivePositionStore` frame.

The store itself is tested in the ``tempest-geo`` suite (``tests/geo/
test_live.py`` there), against a recording publisher. What stays here is the
one path that needs the SDK: since 1.3.5 (#1104) the store's ``broker`` is
an ``EventPublisher`` protocol, and the frame has to reach a subscriber
through the real single-process ``SSEBroker``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tempest_fastapi_sdk.geo import Coordinate, LivePositionSchema, LivePositionStore
from tempest_fastapi_sdk.sse import SSEBroker

fakeredis = pytest.importorskip("fakeredis")

ORIGIN = Coordinate(latitude=-5.0892, longitude=-42.8019)


async def _alice(channel_id: str) -> Sequence[str]:
    """Answer ``alice`` as the audience of any channel.

    Args:
        channel_id (str): Ignored.

    Returns:
        Sequence[str]: ``["alice"]``.
    """
    return ["alice"]


@pytest.fixture
def redis() -> Any:
    """Return a fresh fakeredis client.

    Returns:
        Any: The client.
    """
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


class TestAudience:
    """Delivery to the recipients the audience callback names."""

    async def test_real_broker_stream_receives_frame(self, redis: Any) -> None:
        """Through a real single-process broker, the subscriber gets the frame."""
        broker = SSEBroker(heartbeat_seconds=None)
        alice = broker.register("alice")
        carol = broker.register("carol")
        store = LivePositionStore(redis, broker=broker, audience=_alice)
        recorded = datetime.now(UTC) - timedelta(seconds=60)
        await store.publish(
            "trip-1",
            LivePositionSchema(
                lat=ORIGIN.latitude, lng=ORIGIN.longitude, recorded_at=recorded
            ),
        )

        frame = await asyncio.wait_for(anext(alice.stream()), timeout=2.0)
        assert b"event: live_position" in frame
        assert b'"channel_id": "trip-1"' in frame or b'"channel_id":"trip-1"' in frame
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(anext(carol.stream()), timeout=0.2)
