"""Tests for :class:`tempest_fastapi_sdk.metrics.RedisLatencyStore` over ``fakeredis``.

``fakeredis`` runs the Lua scripts through ``lupa``, so the atomic merge is
exercised for real. The multi-worker case runs twice: two stores in this
process sharing one fake server (fast, every assertion), and two worker
subprocesses talking to a ``fakeredis.TcpFakeServer`` over TCP, which is the
property the store exists for.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import socket
import subprocess
import sys
import textwrap
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import fakeredis
import pytest

from tempest_fastapi_sdk.metrics import (
    SINK_LOGGER_NAME,
    LatencyRedisClient,
    MetricSink,
    RedisLatencyStore,
)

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
    server: fakeredis.FakeServer,
    clock: _Clock,
    *,
    decode: bool = False,
    **options: object,
) -> RedisLatencyStore:
    """Build a store on its own client to a shared fake server.

    Args:
        server (fakeredis.FakeServer): The shared server.
        clock (_Clock): The clock.
        decode (bool): ``decode_responses`` of the client.
        **options (object): Forwarded to :class:`RedisLatencyStore`.

    Returns:
        RedisLatencyStore: The store.
    """
    client = fakeredis.FakeAsyncRedis(server=server, decode_responses=decode)
    return RedisLatencyStore(client, clock=clock, **options)  # type: ignore[arg-type]


@pytest.fixture
def server() -> fakeredis.FakeServer:
    """A fresh fake Redis server.

    Returns:
        fakeredis.FakeServer: The server.
    """
    return fakeredis.FakeServer()


class TestContract:
    """The store is a sink and takes the Redis client the SDK documents."""

    def test_is_a_metric_sink(self, server: fakeredis.FakeServer) -> None:
        """``RedisLatencyStore`` satisfies ``MetricSink``."""
        assert isinstance(_store(server, _Clock()), MetricSink)

    def test_fakeredis_is_a_client(self) -> None:
        """``FakeAsyncRedis`` satisfies the client protocol."""
        assert isinstance(fakeredis.FakeAsyncRedis(), LatencyRedisClient)

    def test_record_does_no_io(self) -> None:
        """``record`` and ``set_gauge`` never touch the client."""

        class _Exploding:
            def eval(self, script: str, numkeys: int, /, *args: object) -> object:
                raise AssertionError("I/O during record")

        store = RedisLatencyStore(_Exploding())  # type: ignore[arg-type]
        store.record("http.request", 1.0)
        store.set_gauge("queue.depth", 3.0)

    @pytest.mark.parametrize(
        "bounds",
        [(), (10.0, 5.0), (0.0, 10.0), (10.0, 10.0), (10.0, math.inf)],
    )
    def test_rejects_bad_bounds(self, bounds: tuple[float, ...]) -> None:
        """Empty, unsorted, non-positive, repeated or infinite bounds raise."""
        with pytest.raises(ValueError, match="latency bucket"):
            RedisLatencyStore(fakeredis.FakeAsyncRedis(), default_buckets_ms=bounds)

    def test_rejects_bad_sizes(self) -> None:
        """Non-positive durations raise."""
        with pytest.raises(ValueError):
            RedisLatencyStore(fakeredis.FakeAsyncRedis(), window_seconds=0)
        with pytest.raises(ValueError):
            RedisLatencyStore(fakeredis.FakeAsyncRedis(), max_buffered_series=0)


class TestBuckets:
    """Band sets per key and per family."""

    def test_family_then_key_then_default(self) -> None:
        """A full key wins over its family; anything else gets the default."""
        store = RedisLatencyStore(
            fakeredis.FakeAsyncRedis(),
            buckets_ms={"http": (10, 100), "http.slow": (1000, 5000)},
            default_buckets_ms=(1, 2),
        )
        assert store.bounds_for("http.request") == (10.0, 100.0)
        assert store.bounds_for("http.slow") == (1000.0, 5000.0)
        assert store.bounds_for("task.run") == (1.0, 2.0)

    async def test_bands_land_in_redis(self, server: fakeredis.FakeServer) -> None:
        """Each family's observations fill that family's bands."""
        clock = _Clock()
        store = _store(server, clock, buckets_ms={"task": (1000, 60000)})
        store.record("task.run", 500.0)
        store.record("task.run", 30000.0)
        store.record("task.run", 90000.0)
        store.record("http.request", 7.0)
        await store.flush()
        end = _BEGIN + timedelta(minutes=1)
        task = await store.summarize("task.run", start=_BEGIN, end=end)
        assert task.buckets == {"1000.0": 1, "60000.0": 1, "+Inf": 1}
        http = await store.summarize("http.request", start=_BEGIN, end=end)
        assert http.buckets == {"10.0": 1}


class TestSummarize:
    """Reading what was flushed."""

    async def test_numbers(self, server: fakeredis.FakeServer) -> None:
        """Count, errors, min, max, exemplar and interpolated percentiles."""
        clock = _Clock()
        store = _store(server, clock, default_buckets_ms=range(10, 101, 10))
        for value in range(1, 101):
            store.record(
                "http.request",
                float(value),
                outcome="error" if value % 10 == 0 else "ok",
                labels={"route": "/a"},
                exemplar={"value": value},
            )
        assert await store.flush() == 1
        summary = await store.summarize(
            "http.request", start=_BEGIN, end=_BEGIN + timedelta(minutes=1)
        )
        assert summary.count == 100
        assert summary.errors == 10
        assert summary.min_ms == 1.0
        assert summary.max_ms == 100.0
        assert summary.max_exemplar == {"value": 100}
        assert summary.sum_ms == 5050.0
        assert (summary.p50_ms, summary.p95_ms, summary.p99_ms) == (50.0, 95.0, 99.0)

    async def test_empty_range(self, server: fakeredis.FakeServer) -> None:
        """Nothing flushed gives an empty summary, not an error."""
        store = _store(server, _Clock())
        summary = await store.summarize("http.request", start=_BEGIN, end=_BEGIN)
        assert summary.count == 0
        assert summary.p50_ms is None

    async def test_label_filter(self, server: fakeredis.FakeServer) -> None:
        """``labels`` keeps only series carrying every given pair."""
        store = _store(server, _Clock())
        store.record("http.request", 1.0, labels={"method": "GET", "route": "/a"})
        store.record("http.request", 2.0, labels={"method": "POST", "route": "/a"})
        store.record("http.request", 3.0, labels={"method": "GET", "route": "/b"})
        await store.flush()
        end = _BEGIN + timedelta(minutes=1)
        assert (await store.summarize("http.request", start=_BEGIN, end=end)).count == 3
        route_a = await store.summarize(
            "http.request", start=_BEGIN, end=end, labels={"route": "/a"}
        )
        assert route_a.count == 2
        exact = await store.summarize(
            "http.request",
            start=_BEGIN,
            end=end,
            labels={"route": "/a", "method": "GET"},
        )
        assert (exact.count, exact.max_ms) == (1, 1.0)

    async def test_time_range(self, server: fakeredis.FakeServer) -> None:
        """Only windows starting in ``[floor(start), end)`` are read."""
        clock = _Clock()
        store = _store(server, clock)
        for minute in range(3):
            clock.now = _T0 + minute * 60 + 1
            store.record("http.request", float(minute + 1))
        await store.flush()
        middle = await store.summarize(
            "http.request",
            start=_BEGIN + timedelta(seconds=90),
            end=_BEGIN + timedelta(minutes=2),
        )
        assert (middle.count, middle.max_ms) == (1, 2.0)

    async def test_naive_datetime_rejected(self, server: fakeredis.FakeServer) -> None:
        """A naive datetime raises instead of being read as local time."""
        store = _store(server, _Clock())
        with pytest.raises(ValueError, match="timezone-aware"):
            await store.summarize("k", start=datetime(2026, 1, 1), end=_BEGIN)

    async def test_series(self, server: fakeredis.FakeServer) -> None:
        """One point per step with data, steps grouping windows."""
        clock = _Clock()
        store = _store(server, clock)
        for minute in (0, 1, 3):
            clock.now = _T0 + minute * 60 + 1
            store.record("http.request", 10.0 * (minute + 1))
        await store.flush()
        end = _BEGIN + timedelta(minutes=5)
        points = await store.series("http.request", start=_BEGIN, end=end)
        assert [point.start for point in points] == [
            _BEGIN,
            _BEGIN + timedelta(minutes=1),
            _BEGIN + timedelta(minutes=3),
        ]
        grouped = await store.series(
            "http.request", start=_BEGIN, end=end, step_seconds=120
        )
        assert [point.summary.count for point in grouped] == [2, 1]
        with pytest.raises(ValueError, match="step_seconds"):
            await store.series("http.request", start=_BEGIN, end=end, step_seconds=0)

    async def test_gauge(self, server: fakeredis.FakeServer) -> None:
        """The last gauge value set before a flush is readable."""
        store = _store(server, _Clock(), decode=True)
        store.set_gauge("queue.depth", 3.0, labels={"queue": "mail"})
        store.set_gauge("queue.depth", 5.0, labels={"queue": "mail"})
        await store.flush()
        assert await store.gauge("queue.depth", labels={"queue": "mail"}) == 5.0
        assert await store.gauge("queue.depth") is None


class TestTwoStoresOneRedis:
    """Two stores, each with its own buffer and client, add up in Redis."""

    async def test_counts_add_and_extremes_merge(
        self, server: fakeredis.FakeServer
    ) -> None:
        """Counts and bands add; min, max and the max exemplar merge."""
        clock = _Clock()
        first = _store(server, clock)
        second = _store(server, clock, decode=True)
        for value in range(1, 51):
            first.record("http.request", float(value), exemplar={"worker": 1})
        for value in range(51, 101):
            second.record(
                "http.request", float(value), outcome="error", exemplar={"worker": 2}
            )
        await asyncio.gather(first.flush(), second.flush())
        first.record("http.request", 0.5, exemplar={"worker": 1})
        await first.flush()
        summary = await first.summarize(
            "http.request", start=_BEGIN, end=_BEGIN + timedelta(minutes=1)
        )
        assert summary.count == 101
        assert summary.errors == 50
        assert summary.min_ms == 0.5
        assert summary.max_ms == 100.0
        assert summary.max_exemplar == {"worker": 2}
        assert sum(summary.buckets.values()) == 101

    async def test_concurrent_flushes_lose_nothing(
        self, server: fakeredis.FakeServer
    ) -> None:
        """Ten stores flushing at once still total every observation."""
        clock = _Clock()
        stores = [_store(server, clock) for _ in range(10)]
        for index, store in enumerate(stores):
            for value in range(100):
                store.record("http.request", float(index * 100 + value + 1))
        await asyncio.gather(*(store.flush() for store in stores))
        summary = await stores[0].summarize(
            "http.request", start=_BEGIN, end=_BEGIN + timedelta(minutes=1)
        )
        assert (summary.count, summary.min_ms, summary.max_ms) == (1000, 1.0, 1000.0)
        assert summary.sum_ms == sum(range(1, 1001))


_WORKER: str = textwrap.dedent(
    """
    import asyncio, sys
    from redis.asyncio import Redis
    from tempest_fastapi_sdk.metrics import RedisLatencyStore

    async def main() -> None:
        port, worker, now = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
        store = RedisLatencyStore(
            Redis(host="127.0.0.1", port=port, protocol=2), clock=lambda: now
        )
        for value in range(1, 201):
            store.record(
                "http.request",
                float(worker * 1000 + value),
                labels={"route": "/a"},
                exemplar={"worker": worker},
            )
        await store.stop()

    asyncio.run(main())
    """
)


@pytest.fixture
def tcp_redis() -> Iterator[int]:
    """Serve a fake Redis over TCP on a free local port.

    Yields:
        int: The port.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    tcp = fakeredis.TcpFakeServer(("127.0.0.1", port))
    thread = threading.Thread(target=tcp.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        tcp.shutdown()
        tcp.server_close()
        thread.join(timeout=5)


def test_two_worker_processes_add_up(tcp_redis: int) -> None:
    """Two worker subprocesses flushing to one Redis sum into one window."""
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _WORKER, str(tcp_redis), str(worker), str(_T0 + 5)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for worker in (1, 2)
    ]
    for proc in procs:
        _, err = proc.communicate(timeout=60)
        assert proc.returncode == 0, err.decode()

    reader = (
        "import asyncio, json, sys\n"
        "from datetime import UTC, datetime\n"
        "from redis.asyncio import Redis\n"
        "from tempest_fastapi_sdk.metrics import RedisLatencyStore\n"
        "async def main() -> None:\n"
        "    store = RedisLatencyStore(Redis(port=int(sys.argv[1]), protocol=2))\n"
        "    t0 = float(sys.argv[2])\n"
        "    s = await store.summarize('http.request',"
        " start=datetime.fromtimestamp(t0, UTC),"
        " end=datetime.fromtimestamp(t0 + 60, UTC))\n"
        "    print(json.dumps([s.count, s.min_ms, s.max_ms, s.max_exemplar]))\n"
        "asyncio.run(main())\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", reader, str(tcp_redis), str(_T0)],
        capture_output=True,
        check=True,
        timeout=60,
    )
    assert json.loads(out.stdout) == [400, 1001.0, 2200.0, {"worker": 2}]


class TestFlushFailure:
    """A Redis outage is logged and the buffer survives it, bounded."""

    async def test_failed_flush_requeues(
        self, server: fakeredis.FakeServer, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Unsent windows go back and are written by the next flush."""
        clock = _Clock()
        store = _store(server, clock)
        real = store._redis
        calls = {"n": 0}

        class _Flaky:
            def eval(self, script: str, numkeys: int, /, *args: object) -> object:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise ConnectionError("redis down")
                return real.eval(script, numkeys, *args)

        store._redis = _Flaky()  # type: ignore[assignment]
        store.record("http.request", 1.0)
        with caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME):
            assert await store.flush() == 0
        assert "flush failed" in caplog.text
        store.record("http.request", 2.0)
        assert await store.flush() == 1
        summary = await store.summarize(
            "http.request", start=_BEGIN, end=_BEGIN + timedelta(minutes=1)
        )
        assert (summary.count, summary.max_ms) == (2, 2.0)

    async def test_failed_gauge_flush_requeues(
        self, server: fakeredis.FakeServer
    ) -> None:
        """A gauge whose write failed is written by the next flush."""
        store = _store(server, _Clock())
        real = store._redis
        calls = {"n": 0}

        class _Flaky:
            def eval(self, script: str, numkeys: int, /, *args: object) -> object:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise ConnectionError("redis down")
                return real.eval(script, numkeys, *args)

        store._redis = _Flaky()  # type: ignore[assignment]
        store.set_gauge("queue.depth", 4.0)
        await store.flush()
        assert await store.gauge("queue.depth") is None
        await store.flush()
        assert await store.gauge("queue.depth") == 4.0

    def test_buffer_is_bounded(self) -> None:
        """Past ``max_buffered_series`` the oldest window is dropped."""
        clock = _Clock()
        store = RedisLatencyStore(
            fakeredis.FakeAsyncRedis(), clock=clock, max_buffered_series=2
        )
        for route in ("/a", "/b", "/c"):
            store.record("http.request", 1.0, labels={"route": route})
        assert store.dropped_series == 1
        assert [labels for _, labels, _ in store._buffer] == [
            '{"route":"/b"}',
            '{"route":"/c"}',
        ]


class TestLifecycle:
    """``start``/``stop`` run the loop and flush on the way out."""

    async def test_start_stop_idempotent(self, server: fakeredis.FakeServer) -> None:
        """Starting twice keeps one task; stopping flushes and is repeatable."""
        clock = _Clock()
        store = _store(server, clock, flush_interval_s=0.01)
        store.start()
        task = store._task
        store.start()
        assert store._task is task
        store.record("http.request", 1.0)
        for _ in range(200):
            if (
                await store.summarize(
                    "http.request", start=_BEGIN, end=_BEGIN + timedelta(minutes=1)
                )
            ).count:
                break
            await asyncio.sleep(0.01)
        store.record("http.request", 2.0)
        await store.stop()
        await store.stop()
        summary = await store.summarize(
            "http.request", start=_BEGIN, end=_BEGIN + timedelta(minutes=1)
        )
        assert summary.count == 2


class TestClosedWindows:
    """The consolidation API (#1119): read closed windows, then delete them."""

    async def test_only_closed_windows(self, server: fakeredis.FakeServer) -> None:
        """The window still open (or within the settle time) is not listed."""
        clock = _Clock()
        store = _store(server, clock, flush_interval_s=5)
        store.record("http.request", 1.0, labels={"route": "/a"})
        store.record("task.run", 2.0)
        clock.now = _T0 + 61
        store.record("http.request", 3.0, labels={"route": "/a"})
        await store.flush()
        assert await store.closed_windows() == []
        clock.now = _T0 + 71
        closed = await store.closed_windows()
        assert sorted((w.key, w.count, w.start) for w in closed) == [
            ("http.request", 1, _BEGIN),
            ("task.run", 1, _BEGIN),
        ]
        assert closed[0].window_seconds == 60
        explicit = await store.closed_windows(before=_BEGIN + timedelta(minutes=2))
        assert len(explicit) == 3

    async def test_limit_and_drain(self, server: fakeredis.FakeServer) -> None:
        """``limit`` caps a call; delete then read again drains the rest."""
        clock = _Clock()
        store = _store(server, clock)
        for minute in range(5):
            clock.now = _T0 + minute * 60 + 1
            store.record("http.request", 1.0)
        await store.flush()
        clock.now = _T0 + 3600
        drained = 0
        while batch := await store.closed_windows(limit=2):
            assert len(batch) <= 2
            assert await store.delete_windows(batch) == len(batch)
            drained += len(batch)
        assert drained == 5
        assert await store.closed_windows() == []

    async def test_delete_keeps_a_late_flush(
        self, server: fakeredis.FakeServer
    ) -> None:
        """Data flushed after the read survives the delete, exactly once."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("http.request", 1.0)
        store.record("http.request", 20.0)
        await store.flush()
        clock.now = _T0 + 3600
        read = await store.closed_windows()
        assert [w.count for w in read] == [2]
        late = _store(server, _Clock())
        late.record("http.request", 7.0)
        await late.flush()
        assert await store.delete_windows(read) == 0
        remainder = await store.closed_windows()
        assert [(w.count, w.sum_ms, sum(w.buckets.values())) for w in remainder] == [
            (1, 7.0, 1)
        ]
        assert await store.delete_windows(remainder) == 1
        assert await store.closed_windows() == []

    async def test_delete_removes_redis_keys(
        self, server: fakeredis.FakeServer
    ) -> None:
        """A fully deleted key leaves nothing behind in Redis."""
        clock = _Clock()
        store = _store(server, clock)
        store.record("http.request", 1.0, labels={"route": "/a"})
        await store.flush()
        clock.now = _T0 + 3600
        await store.delete_windows(await store.closed_windows())
        raw = fakeredis.FakeAsyncRedis(server=server)
        assert await raw.keys("latency:*") == []

    async def test_ttl_is_set(self, server: fakeredis.FakeServer) -> None:
        """Every key written by a flush carries the TTL."""
        store = _store(server, _Clock(), ttl_seconds=120)
        store.record("http.request", 1.0)
        await store.flush()
        raw = fakeredis.FakeAsyncRedis(server=server)
        keys = await raw.keys("latency:*")
        assert len(keys) == 3
        for key in keys:
            assert 0 < await raw.ttl(key) <= 120
