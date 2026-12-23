"""Listing and keep-mode reads of :class:`RedisLatencyStore` over ``fakeredis``.

Covers the key listing (#1144), the gauge series listing with set times and
stale expiry (#1143), and the marks a rollup leaves on windows it keeps in
Redis (#1169). ``fakeredis`` runs the Lua scripts through ``lupa``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import fakeredis
import pytest

from tempest_fastapi_sdk.metrics import GaugeReading, RedisLatencyStore

_T0: float = 1_767_225_600.0
"""2026-01-01T00:00:00Z, aligned to every window length used here."""

_BEGIN: datetime = datetime.fromtimestamp(_T0, UTC)


class _Clock:
    """A settable clock for the store."""

    def __init__(self, now: float = _T0 + 5) -> None:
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


@pytest.fixture
def server() -> fakeredis.FakeServer:
    """A fresh fake Redis server.

    Returns:
        fakeredis.FakeServer: The server.
    """
    return fakeredis.FakeServer()


class TestKeys:
    """``keys(prefix)`` lists what has windows, without knowing the names."""

    async def test_lists_by_prefix(self, server: fakeredis.FakeServer) -> None:
        """Only keys that start with the prefix, sorted."""
        store = _store(server, _Clock())
        for key in ("tasks.send_email", "dep.redis", "dep.openai", "http.request"):
            store.record(key, 1.0)
        await store.flush()
        assert await store.keys("dep.") == ["dep.openai", "dep.redis"]
        assert await store.keys("tasks.") == ["tasks.send_email"]
        assert await store.keys() == [
            "dep.openai",
            "dep.redis",
            "http.request",
            "tasks.send_email",
        ]
        assert await store.keys("queue.") == []

    async def test_key_leaves_with_its_last_window(
        self, server: fakeredis.FakeServer
    ) -> None:
        """``delete_windows`` of the last window removes the key from the list."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("dep.redis", 1.0)
        store.record("dep.openai", 1.0)
        await store.flush()
        clock.now = _T0 + 3600
        closed = await store.closed_windows()
        await store.delete_windows([w for w in closed if w.key == "dep.redis"])
        assert await store.keys("dep.") == ["dep.openai"]

    async def test_expired_index_is_not_listed(
        self, server: fakeredis.FakeServer
    ) -> None:
        """A key whose windows expired is left out though the set still has it."""
        store = _store(server, _Clock())
        store.record("dep.redis", 1.0)
        store.record("dep.openai", 1.0)
        await store.flush()
        raw = fakeredis.FakeAsyncRedis(server=server)
        await raw.delete("latency:idx:dep.redis")
        assert await raw.sismember("latency:keys", "dep.redis")
        assert await store.keys() == ["dep.openai"]


class TestGauges:
    """``gauges(key)`` reads every series with the moment it was set."""

    async def test_lists_every_series(self, server: fakeredis.FakeServer) -> None:
        """Each label set comes back with its value and set time."""
        clock = _Clock()
        store = _store(server, clock)
        store.set_gauge("process.rss_bytes", 100.0, labels={"pid": "1"})
        clock.now = _T0 + 7
        store.set_gauge("process.rss_bytes", 200.0, labels={"pid": "2"})
        await store.flush()
        assert await store.gauges("process.rss_bytes") == [
            GaugeReading(
                key="process.rss_bytes",
                labels={"pid": "1"},
                value=100.0,
                updated_at=_BEGIN + timedelta(seconds=5),
            ),
            GaugeReading(
                key="process.rss_bytes",
                labels={"pid": "2"},
                value=200.0,
                updated_at=_BEGIN + timedelta(seconds=7),
            ),
        ]
        assert await store.gauges("nothing") == []
        assert await store.gauge_keys("process.") == ["process.rss_bytes"]

    async def test_stale_filter_on_read(self, server: fakeredis.FakeServer) -> None:
        """``stale_after_s`` hides old series on read without deleting them."""
        clock = _Clock()
        store = _store(server, clock)
        store.set_gauge("process.cpu_percent", 1.0, labels={"pid": "1"})
        await store.flush()
        clock.now += 120
        store.set_gauge("process.cpu_percent", 2.0, labels={"pid": "2"})
        await store.flush()
        fresh = await store.gauges("process.cpu_percent", stale_after_s=60)
        assert [r.labels for r in fresh] == [{"pid": "2"}]
        assert len(await store.gauges("process.cpu_percent")) == 2
        with pytest.raises(ValueError, match="stale_after_s"):
            await store.gauges("process.cpu_percent", stale_after_s=0)

    async def test_flush_expires_stale_series(
        self, server: fakeredis.FakeServer
    ) -> None:
        """With ``gauge_stale_after_s`` a flush drops the dead ``pid``."""
        clock = _Clock()
        store = _store(server, clock, gauge_stale_after_s=60)
        store.set_gauge("process.cpu_percent", 1.0, labels={"pid": "1"})
        await store.flush()
        clock.now += 120
        assert await store.gauge("process.cpu_percent", labels={"pid": "1"}) is None
        store.set_gauge("process.cpu_percent", 2.0, labels={"pid": "2"})
        await store.flush()
        raw = fakeredis.FakeAsyncRedis(server=server)
        assert await raw.hkeys("latency:gauge:process.cpu_percent") == [b'{"pid":"2"}']
        assert await raw.hkeys("latency:gauge_at:process.cpu_percent") == [
            b'{"pid":"2"}'
        ]
        assert await store.gauge("process.cpu_percent", labels={"pid": "2"}) == 2.0

    async def test_purge_stale_gauges(self, server: fakeredis.FakeServer) -> None:
        """The sweep removes series no worker writes any more."""
        clock = _Clock()
        store = _store(server, clock)
        store.set_gauge("pool.size", 3.0, labels={"process": "a"})
        store.set_gauge("queue.backlog", 9.0, labels={"queue": "q"})
        await store.flush()
        with pytest.raises(ValueError, match="stale_after_s"):
            await store.purge_stale_gauges()
        clock.now += 30
        assert await store.purge_stale_gauges(stale_after_s=60) == 0
        clock.now += 60
        assert await store.purge_stale_gauges(stale_after_s=60) == 2
        assert await store.gauges("pool.size") == []
        assert await store.gauge_keys() == []

    async def test_series_without_set_time_is_kept(
        self, server: fakeredis.FakeServer
    ) -> None:
        """A value flushed before set times existed reads with ``None``."""
        clock = _Clock()
        store = _store(server, clock, gauge_stale_after_s=60)
        raw = fakeredis.FakeAsyncRedis(server=server)
        await raw.hset("latency:gauge:pool.size", '{"process":"old"}', "4.0")
        clock.now += 3600
        assert await store.gauges("pool.size") == [
            GaugeReading(
                key="pool.size",
                labels={"process": "old"},
                value=4.0,
                updated_at=None,
            )
        ]
        assert await store.gauge("pool.size", labels={"process": "old"}) == 4.0

    def test_rejects_non_positive_stale_age(self) -> None:
        """``gauge_stale_after_s`` must be positive."""
        with pytest.raises(ValueError, match="gauge_stale_after_s"):
            RedisLatencyStore(
                fakeredis.FakeAsyncRedis(),  # type: ignore[arg-type]
                gauge_stale_after_s=0,
            )


class TestRolledMarks:
    """``unrolled_windows`` / ``mark_rolled`` keep consolidated windows readable."""

    async def test_marked_window_stays_readable(
        self, server: fakeredis.FakeServer
    ) -> None:
        """After the mark nothing is left to roll up, and reads are unchanged."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("http.request", 10.0)
        store.record("http.request", 30.0, outcome="error")
        await store.flush()
        clock.now = _T0 + 3600
        items = await store.unrolled_windows()
        assert [(i.window.count, i.rolled_count) for i in items] == [(2, 0)]
        assert await store.mark_rolled(items) == 1
        assert await store.unrolled_windows() == []
        assert await store.closed_windows() == []
        kept = await store.windows(
            "http.request", start=_BEGIN, end=_BEGIN + timedelta(hours=1)
        )
        assert [(w.count, w.errors, w.sum_ms) for w in kept] == [(2, 1, 40.0)]
        assert await store.keys() == ["http.request"]

    async def test_mark_replay_is_a_no_op(self, server: fakeredis.FakeServer) -> None:
        """Marking the same read twice counts it once."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("http.request", 10.0)
        await store.flush()
        clock.now = _T0 + 3600
        items = await store.unrolled_windows()
        assert await store.mark_rolled(items) == 1
        assert await store.mark_rolled(items) == 0
        late = _store(server, _Clock())
        late.record("http.request", 5.0)
        await late.flush()
        remainder = await store.unrolled_windows()
        assert [
            (i.window.count, i.window.sum_ms, i.rolled_count) for i in remainder
        ] == [(1, 5.0, 1)]

    async def test_late_observation_comes_back_net(
        self, server: fakeredis.FakeServer
    ) -> None:
        """What reaches a marked window later is returned without the rest."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("http.request", 10.0)
        store.record("http.request", 20.0)
        await store.flush()
        clock.now = _T0 + 3600
        await store.mark_rolled(await store.unrolled_windows())
        late = _store(server, _Clock())
        late.record("http.request", 400.0, outcome="error")
        await late.flush()
        (item,) = await store.unrolled_windows()
        assert (item.window.count, item.window.errors, item.window.sum_ms) == (
            1,
            1,
            400.0,
        )
        assert sum(item.window.buckets.values()) == 1
        assert item.window.max_ms == 400.0
        assert await store.mark_rolled([item]) == 1
        assert await store.unrolled_windows() == []

    async def test_paging_skips_rolled_windows(
        self, server: fakeredis.FakeServer
    ) -> None:
        """A page of fully rolled windows does not hide the ones behind it."""
        clock = _Clock()
        store = _store(server, clock)
        for minute in range(5):
            clock.now = _T0 + minute * 60 + 1
            store.record("http.request", 1.0)
        await store.flush()
        clock.now = _T0 + 3600
        first = await store.unrolled_windows(limit=3)
        await store.mark_rolled(first)
        rest = await store.unrolled_windows(limit=1)
        assert [i.window.start for i in rest] == [_BEGIN + timedelta(minutes=3)]

    async def test_delete_after_mark_removes_the_window(
        self, server: fakeredis.FakeServer
    ) -> None:
        """``delete_windows`` of the unmarked part removes the whole window."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("http.request", 1.0)
        await store.flush()
        clock.now = _T0 + 3600
        await store.mark_rolled(await store.unrolled_windows())
        late = _store(server, _Clock())
        late.record("http.request", 2.0)
        await late.flush()
        remainder = await store.closed_windows()
        assert [w.count for w in remainder] == [1]
        assert await store.delete_windows(remainder) == 1
        assert await store.keys() == []
