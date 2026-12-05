"""Under ``overflow="block"`` a stalled stream must not stall ``SSEBroker``."""

from __future__ import annotations

import asyncio

import pytest

from tempest_fastapi_sdk import SSEBroker
from tempest_fastapi_sdk.sse import EventStream

TIMEOUT: float = 0.2
"""Per-stream bound the tests build the broker with."""


async def _drain(stream: EventStream, into: list[bytes]) -> None:
    """Read every frame of ``stream`` into ``into`` until it ends.

    Args:
        stream (EventStream): The stream to consume.
        into (list[bytes]): Where the frames go.
    """
    async for frame in stream.stream():
        into.append(frame if isinstance(frame, bytes) else frame.encode())


def _block_broker() -> SSEBroker:
    """Build a ``"block"`` broker with a tiny queue and a short bound.

    The bound is set on the public attribute rather than the constructor so
    the test also runs, and fails by hanging, against a broker that predates
    it.

    Returns:
        SSEBroker: The broker.
    """
    broker = SSEBroker(heartbeat_seconds=None, max_queue=2, overflow="block")
    broker.publish_timeout = TIMEOUT
    return broker


class TestStalledStreamUnderBlock:
    """1 stream nobody reads + 20 that drain, the hub's #951 shape."""

    async def test_publish_keeps_reaching_the_draining_streams(self) -> None:
        broker = _block_broker()
        stalled = broker.register("room")
        frames: list[list[bytes]] = [[] for _ in range(20)]
        readers = [
            asyncio.create_task(_drain(broker.register("room"), out)) for out in frames
        ]
        loop = asyncio.get_running_loop()
        started = loop.time()
        for n in range(6):
            await asyncio.wait_for(
                broker.publish("room", {"n": n}), timeout=TIMEOUT + 1.0
            )
        elapsed = loop.time() - started
        await asyncio.sleep(0.05)

        assert all(len(out) == 6 for out in frames)
        assert elapsed < TIMEOUT + 0.5
        assert broker.local_subscribers("room") == 20
        assert stalled.dropped_events == 2
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)

    async def test_dropped_stream_ends_once_its_client_reads(self) -> None:
        broker = _block_broker()
        stalled = broker.register("room")
        for n in range(3):
            await asyncio.wait_for(
                broker.publish("room", {"n": n}), timeout=TIMEOUT + 1.0
            )
        got: list[bytes] = []
        await asyncio.wait_for(_drain(stalled, got), timeout=1.0)
        assert got == []
        assert broker.local_subscribers("room") == 0

    async def test_broadcast_is_bounded_too(self) -> None:
        broker = _block_broker()
        broker.register("a")
        frames: list[bytes] = []
        reader = asyncio.create_task(_drain(broker.register("b"), frames))
        for n in range(4):
            await asyncio.wait_for(broker.broadcast({"n": n}), timeout=TIMEOUT + 1.0)
        await asyncio.sleep(0.05)
        assert len(frames) == 4
        assert broker.local_channels() == ["b"]
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)

    async def test_no_task_outlives_the_publish(self) -> None:
        broker = _block_broker()
        broker.register("room")
        await broker.publish("room", 1)
        await broker.publish("room", 2)
        before = asyncio.all_tasks()
        await asyncio.wait_for(broker.publish("room", 3), timeout=TIMEOUT + 1.0)
        assert asyncio.all_tasks() == before


class TestPublishTimeoutParameter:
    """The constructor knob."""

    def test_default_is_five_seconds(self) -> None:
        assert SSEBroker().publish_timeout == 5.0

    @pytest.mark.parametrize("bad", [0, -0.5])
    def test_non_positive_is_rejected(self, bad: float) -> None:
        with pytest.raises(ValueError, match="publish_timeout"):
            SSEBroker(publish_timeout=bad)

    async def test_drop_policies_never_drop_the_stream(self) -> None:
        broker = SSEBroker(heartbeat_seconds=None, max_queue=1, publish_timeout=TIMEOUT)
        stream = broker.register("room")
        for n in range(5):
            await broker.publish("room", n)
        assert broker.local_subscribers("room") == 1
        assert stream.dropped_events == 4
