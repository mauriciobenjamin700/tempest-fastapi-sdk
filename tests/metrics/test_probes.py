"""Host, process and Redis probes (#1167, #1140, #1139)."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime

import fakeredis
import psutil
import pytest

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.metrics import (
    SINK_LOGGER_NAME,
    HostResourceProbe,
    LatencyRollup,
    LatencySummaryMixin,
    ProcessResourceProbe,
    RecordingSink,
    RedisInfoFieldEnum,
    RedisInfoProbe,
    RedisLatencyStore,
)
from tempest_fastapi_sdk.utils import MetricsUtils

PROBE_LOGGER = "tempest_fastapi_sdk.metrics.probes"


class ProbeRollupModel(BaseModel, LatencySummaryMixin):
    """Rollup table of this module."""

    __tablename__ = "probe_rollup_test"


class FakeInfo:
    """Answer ``INFO <section>`` from a dict, or fail."""

    def __init__(self, error: Exception | None = None) -> None:
        """Start healthy unless ``error`` is given."""
        self.sections: list[str] = []
        self.error: Exception | None = error
        self.data: dict[str, dict[str, object]] = {
            "memory": {"used_memory": 1024, "maxmemory": 0},
            "clients": {"connected_clients": 3, "blocked_clients": 1},
            "stats": {"evicted_keys": 7},
        }

    async def info(self, section: str, /) -> dict[str, object]:
        """Return the section, recording that it was asked for."""
        self.sections.append(section)
        if self.error is not None:
            raise self.error
        return self.data[section]


class BrokenSink(RecordingSink):
    """A sink whose every call raises."""

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Raise."""
        raise RuntimeError("sink down")


def _gauges(sink: RecordingSink) -> dict[str, float]:
    return {g.key: g.value for g in sink.gauges}


@pytest.fixture
def child() -> Iterator[subprocess.Popen[bytes]]:
    """A second Python process that stays alive until the test ends."""
    process = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    yield process
    process.kill()
    process.wait()


class TestMetricsUtilsProcess:
    def test_own_process(self) -> None:
        metrics = MetricsUtils.process()

        assert metrics.pid == os.getpid()
        assert metrics.rss_bytes > 1_000_000
        assert metrics.vms_bytes >= metrics.rss_bytes
        assert metrics.num_threads >= 1
        assert metrics.num_fds is None or metrics.num_fds > 0
        assert metrics.to_dict()["pid"] == os.getpid()

    def test_other_pid_is_not_this_process(
        self, child: subprocess.Popen[bytes]
    ) -> None:
        assert MetricsUtils.process(child.pid).pid == child.pid

    def test_cpu_is_measured_since_the_previous_call(self) -> None:
        MetricsUtils.process()
        deadline = psutil.Process().cpu_times().user + 0.2
        while psutil.Process().cpu_times().user < deadline:
            sum(range(1000))

        assert MetricsUtils.process().cpu_percent > 0.0

    async def test_async_variant(self) -> None:
        assert (await MetricsUtils.process_async()).pid == os.getpid()

    def test_missing_pid_raises(self) -> None:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()

        with pytest.raises(psutil.NoSuchProcess):
            MetricsUtils.process(process.pid)


class TestProcessResourceProbe:
    async def test_publishes_with_pid_label(self) -> None:
        sink = RecordingSink()
        probe = ProcessResourceProbe(sink=sink, labels={"role": "api"})

        samples = await probe.probe()

        assert [s.key for s in samples] == ["process.cpu_percent", "process.rss_bytes"]
        assert sink.gauges == samples
        assert samples[0].labels == {"role": "api", "pid": str(os.getpid())}
        assert samples[1].value > 1_000_000
        assert sink.records == []

    async def test_custom_keys_and_history(self) -> None:
        sink = RecordingSink()
        probe = ProcessResourceProbe(
            sink=sink, cpu_key="w.cpu", rss_key="w.rss", history=True
        )

        await probe.probe()

        assert [g.key for g in sink.gauges] == ["w.cpu", "w.rss"]
        assert [(r.key, r.duration_ms) for r in sink.records] == [
            (g.key, g.value) for g in sink.gauges
        ]
        assert sink.records[0].labels == {"pid": str(os.getpid())}


class TestHostResourceProbe:
    async def test_publishes_the_three_gauges(self, tmp_path: object) -> None:
        sink = RecordingSink()
        probe = HostResourceProbe(sink=sink, disk_path=str(tmp_path))

        await probe.probe()

        values = _gauges(sink)
        assert set(values) == {
            "host.cpu_percent",
            "host.memory_percent",
            "host.disk_percent",
        }
        assert 0.0 <= values["host.cpu_percent"] <= 100.0
        assert values["host.memory_percent"] == pytest.approx(
            psutil.virtual_memory().percent, abs=10
        )
        assert values["host.disk_percent"] == pytest.approx(
            psutil.disk_usage(str(tmp_path)).percent, abs=1
        )

    async def test_bad_disk_path_keeps_cpu_and_memory(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        sink = RecordingSink()
        probe = HostResourceProbe(sink=sink, disk_path="/does/not/exist")

        with caplog.at_level(logging.WARNING, logger=PROBE_LOGGER):
            await probe.probe()

        assert set(_gauges(sink)) == {"host.cpu_percent", "host.memory_percent"}
        assert "/does/not/exist" in caplog.text

    async def test_broken_sink_is_reported(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME):
            await HostResourceProbe(sink=BrokenSink()).probe()

        assert "BrokenSink" in caplog.text

    async def test_loop_waits_one_interval_before_the_first_sample(self) -> None:
        sink = RecordingSink()
        probe = HostResourceProbe(sink=sink, interval_s=0.05)
        probe.start()
        probe.start()
        await asyncio.sleep(0)
        assert sink.gauges == []
        assert probe.is_running

        await asyncio.sleep(0.2)
        await probe.stop()
        await probe.stop()

        assert sink.gauges
        assert not probe.is_running

    def test_rejects_non_positive_interval(self) -> None:
        with pytest.raises(ValueError, match="interval_s"):
            HostResourceProbe(sink=RecordingSink(), interval_s=0)


class TestRedisInfoProbe:
    async def test_default_fields_read_only_their_sections(self) -> None:
        redis, sink = FakeInfo(), RecordingSink()

        await RedisInfoProbe(redis, sink=sink, labels={"db": "cache"}).probe()

        assert redis.sections == ["memory", "clients"]
        assert _gauges(sink) == {
            "redis.used_memory_bytes": 1024.0,
            "redis.connected_clients": 3.0,
        }
        assert sink.gauges[0].labels == {"db": "cache"}

    async def test_every_field(self) -> None:
        sink = RecordingSink()

        await RedisInfoProbe(
            FakeInfo(), sink=sink, fields=tuple(RedisInfoFieldEnum)
        ).probe()

        assert _gauges(sink) == {
            "redis.used_memory_bytes": 1024.0,
            "redis.maxmemory_bytes": 0.0,
            "redis.connected_clients": 3.0,
            "redis.blocked_clients": 1.0,
            "redis.evicted_keys": 7.0,
        }

    async def test_accepts_the_field_name_as_text(self) -> None:
        sink = RecordingSink()

        await RedisInfoProbe(FakeInfo(), sink=sink, fields=["evicted_keys"]).probe()

        assert _gauges(sink) == {"redis.evicted_keys": 7.0}

    def test_rejects_unknown_and_empty_fields(self) -> None:
        with pytest.raises(ValueError):
            RedisInfoProbe(FakeInfo(), sink=RecordingSink(), fields=["nope"])
        with pytest.raises(ValueError, match="fields"):
            RedisInfoProbe(FakeInfo(), sink=RecordingSink(), fields=[])

    async def test_failed_read_logs_no_message_and_keeps_looping(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        redis = FakeInfo(error=ConnectionError("redis://:hunter2@host:6379"))
        probe = RedisInfoProbe(redis, sink=RecordingSink(), interval_s=0.01)

        with caplog.at_level(logging.WARNING, logger=PROBE_LOGGER):
            probe.start()
            await asyncio.sleep(0.08)
            await probe.stop()

        assert len(redis.sections) >= 2
        assert "ConnectionError" in caplog.text
        assert "hunter2" not in caplog.text


class TestHistoryReachesTheRollup:
    async def test_mean_and_max_per_hour(self) -> None:
        now = [3600.0 * 500_000 + 10]
        store = RedisLatencyStore(fakeredis.FakeAsyncRedis(), clock=lambda: now[0])
        redis = FakeInfo()
        probe = RedisInfoProbe(redis, sink=store, history=True)
        for used in (1_000_000_000, 3_000_000_001):
            redis.data["memory"]["used_memory"] = used
            await probe.probe()
        await store.flush()
        now[0] += 3600
        db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
        await db.connect()
        await db.create_tables()
        rollup = LatencyRollup(store=store, model=ProbeRollupModel, db=db)

        await rollup.flush()
        summary = await rollup.summarize(
            "redis.used_memory_bytes",
            start=datetime.fromtimestamp(3600.0 * 500_000, UTC),
            end=datetime.fromtimestamp(3600.0 * 500_001, UTC),
        )
        await db.disconnect()

        assert summary.count == 2
        assert summary.mean_ms == 2_000_000_000.5
        assert summary.max_ms == 3_000_000_001.0
