"""Short gauge history of :class:`RedisLatencyStore` over ``fakeredis`` (#1183).

A gauge keeps only its last value; with ``gauge_history_s`` every flush also
keeps the flushed value with its set time, trimmed by age and by count, so a
page can draw the task queue growing over the last half hour.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import fakeredis
import pytest

from tempest_fastapi_sdk.metrics import GaugeSample, RedisLatencyStore
from tempest_fastapi_sdk.tasks import BACKLOG_KEY

_T0: float = 1_767_225_600.0
"""2026-01-01T00:00:00Z."""

_BEGIN: datetime = datetime.fromtimestamp(_T0, UTC)

_QUEUE: dict[str, str] = {"queue": "taskiq"}


class _Clock:
    """A settable clock for the store."""

    def __init__(self, now: float = _T0) -> None:
        """Start at ``now``.

        Args:
            now (float): Epoch seconds.
        """
        self.now: float = now

    def __call__(self) -> float:
        """Return the current time.

        Returns:
            float: Epoch seconds.
        """
        return self.now


def _store(
    server: fakeredis.FakeServer, clock: _Clock, **options: object
) -> RedisLatencyStore:
    """Build a store on its own client to a shared fake server.

    Args:
        server (fakeredis.FakeServer): The shared server.
        clock (_Clock): The clock.
        **options (object): Forwarded to :class:`RedisLatencyStore`.

    Returns:
        RedisLatencyStore: The store.
    """
    client = fakeredis.FakeAsyncRedis(server=server)
    return RedisLatencyStore(client, clock=clock, **options)  # type: ignore[arg-type]


async def _flush_every(
    store: RedisLatencyStore, clock: _Clock, values: list[float], step: float
) -> None:
    """Set and flush one backlog value per step.

    Args:
        store (RedisLatencyStore): The store.
        clock (_Clock): Its clock, moved ``step`` seconds after each flush.
        values (list[float]): The values, in order.
        step (float): Seconds between two values.
    """
    for value in values:
        store.set_gauge(BACKLOG_KEY, value, labels=_QUEUE)
        await store.flush()
        clock.now += step


@pytest.fixture
def server() -> fakeredis.FakeServer:
    """A fresh fake Redis server.

    Returns:
        fakeredis.FakeServer: The server.
    """
    return fakeredis.FakeServer()


class TestGaugeHistory:
    """``gauge_history`` returns the flushed values with their set time."""

    async def test_off_by_default(self, server: fakeredis.FakeServer) -> None:
        """Without ``gauge_history_s`` nothing but the last value is kept."""
        clock = _Clock()
        store = _store(server, clock)
        await _flush_every(store, clock, [1.0, 2.0, 3.0], 15)
        assert await store.gauge_history(BACKLOG_KEY, labels=_QUEUE) == []
        assert await store.gauge(BACKLOG_KEY, labels=_QUEUE) == 3.0
        client = fakeredis.FakeAsyncRedis(server=server)
        assert await client.keys("latency:gauge_hist:*") == []

    async def test_samples_oldest_first(self, server: fakeredis.FakeServer) -> None:
        """Every flush adds one sample: the value and when it was set."""
        clock = _Clock()
        store = _store(server, clock, gauge_history_s=1800)
        await _flush_every(store, clock, [4.0, 9.0, 9.0, 2.0], 15)
        assert await store.gauge_history(BACKLOG_KEY, labels=_QUEUE) == [
            GaugeSample(at=_BEGIN, value=4.0),
            GaugeSample(at=_BEGIN + timedelta(seconds=15), value=9.0),
            GaugeSample(at=_BEGIN + timedelta(seconds=30), value=9.0),
            GaugeSample(at=_BEGIN + timedelta(seconds=45), value=2.0),
        ]
        assert await store.gauge_history(BACKLOG_KEY) == []

    async def test_last_value_before_a_flush_wins(
        self, server: fakeredis.FakeServer
    ) -> None:
        """Two sets between flushes give one sample, like the gauge."""
        clock = _Clock()
        store = _store(server, clock, gauge_history_s=1800)
        store.set_gauge(BACKLOG_KEY, 1.0, labels=_QUEUE)
        clock.now += 1
        store.set_gauge(BACKLOG_KEY, 5.0, labels=_QUEUE)
        await store.flush()
        assert await store.gauge_history(BACKLOG_KEY, labels=_QUEUE) == [
            GaugeSample(at=_BEGIN + timedelta(seconds=1), value=5.0)
        ]

    async def test_trimmed_by_age(self, server: fakeredis.FakeServer) -> None:
        """A flush drops samples older than ``gauge_history_s``."""
        clock = _Clock()
        store = _store(server, clock, gauge_history_s=60)
        await _flush_every(store, clock, [float(i) for i in range(10)], 15)
        clock.now -= 15
        history = await store.gauge_history(BACKLOG_KEY, labels=_QUEUE)
        assert [s.value for s in history] == [5.0, 6.0, 7.0, 8.0, 9.0]
        client = fakeredis.FakeAsyncRedis(server=server)
        (key,) = await client.keys("latency:gauge_hist:*")
        assert await client.zcard(key) == 5
        assert 0 < await client.ttl(key) <= 3600

    async def test_trimmed_by_count(self, server: fakeredis.FakeServer) -> None:
        """A flush keeps at most ``gauge_history_max_samples`` per series."""
        clock = _Clock()
        store = _store(server, clock, gauge_history_s=3600, gauge_history_max_samples=3)
        await _flush_every(store, clock, [1.0, 2.0, 3.0, 4.0, 5.0], 15)
        history = await store.gauge_history(BACKLOG_KEY, labels=_QUEUE)
        assert [s.value for s in history] == [3.0, 4.0, 5.0]

    async def test_read_hides_what_aged_out(self, server: fakeredis.FakeServer) -> None:
        """Samples past the window are hidden even before the next flush."""
        clock = _Clock()
        store = _store(server, clock, gauge_history_s=60)
        await _flush_every(store, clock, [1.0, 2.0], 15)
        clock.now += 40
        history = await store.gauge_history(BACKLOG_KEY, labels=_QUEUE)
        assert [s.value for s in history] == [2.0]

    async def test_since_filters(self, server: fakeredis.FakeServer) -> None:
        """``since`` keeps samples set at or after it."""
        clock = _Clock()
        store = _store(server, clock, gauge_history_s=1800)
        await _flush_every(store, clock, [1.0, 2.0, 3.0], 15)
        history = await store.gauge_history(
            BACKLOG_KEY, labels=_QUEUE, since=_BEGIN + timedelta(seconds=15)
        )
        assert [s.value for s in history] == [2.0, 3.0]
        with pytest.raises(ValueError, match="timezone"):
            await store.gauge_history(
                BACKLOG_KEY, labels=_QUEUE, since=datetime(2026, 1, 1)
            )

    async def test_other_reader_sees_the_writer(
        self, server: fakeredis.FakeServer
    ) -> None:
        """A store built without history reads what a writer kept."""
        clock = _Clock()
        writer = _store(server, clock, gauge_history_s=1800)
        await _flush_every(writer, clock, [7.0, 8.0], 15)
        reader = _store(server, clock)
        history = await reader.gauge_history(BACKLOG_KEY, labels=_QUEUE)
        assert [s.value for s in history] == [7.0, 8.0]

    @pytest.mark.parametrize(
        "options",
        [
            {"gauge_history_s": 0},
            {"gauge_history_s": -1},
            {"gauge_history_s": 60, "gauge_history_max_samples": 0},
        ],
    )
    def test_rejects_non_positive(self, options: dict[str, float]) -> None:
        """Window and cap must be positive."""
        with pytest.raises(ValueError, match="gauge_history"):
            RedisLatencyStore(fakeredis.FakeAsyncRedis(), **options)  # type: ignore[arg-type]
