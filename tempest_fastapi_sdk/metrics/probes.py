"""Periodic resource gauges: the machine, one process, and a Redis server.

Three probes that read something on a timer and publish it with
:meth:`~tempest_fastapi_sdk.metrics.MetricSink.set_gauge`, all with the same
``start``/``stop`` contract as
:class:`~tempest_fastapi_sdk.tasks.QueueBacklogProbe`:

* :class:`HostResourceProbe` — ``host.cpu_percent``, ``host.memory_percent``
  and ``host.disk_percent`` of the machine (``[metrics]`` extra).
* :class:`ProcessResourceProbe` — ``process.cpu_percent`` and
  ``process.rss_bytes`` of one process, labelled with its ``pid``
  (``[metrics]`` extra).
* :class:`RedisInfoProbe` — memory, clients and evictions from the Redis
  ``INFO`` command. Needs no extra beyond the client you pass.

A gauge keeps only the current value. With ``history=True`` a probe also
passes every reading to
:meth:`~tempest_fastapi_sdk.metrics.MetricSink.record`, so a sink that
aggregates per window (:class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore`
plus :class:`~tempest_fastapi_sdk.metrics.LatencyRollup`) keeps mean and
maximum over time. ``record`` takes its value as a duration, so the reading
goes in unchanged and ``mean_ms``/``max_ms`` are in the unit of the gauge
(percent, bytes, clients), not milliseconds. The percentiles come from the
store's band bounds: set ``buckets_ms`` for these keys before reading them.
:class:`~tempest_fastapi_sdk.metrics.PrometheusSink` divides what ``record``
receives by 1000 as if it were milliseconds and already keeps the gauge
history on the Prometheus server, so leave ``history`` off there.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Iterable, Mapping
from enum import StrEnum
from typing import Any, Final, Protocol

from tempest_fastapi_sdk.metrics.sink import (
    GaugeRecord,
    MetricSink,
    report_sink_failure,
)
from tempest_fastapi_sdk.utils.metrics import (
    MetricsUtils,
    _open_process,
    _read_process,
    _require_psutil,
)

logger = logging.getLogger("tempest_fastapi_sdk.metrics.probes")

HOST_CPU_KEY: Final[str] = "host.cpu_percent"
"""Gauge key: CPU use of the machine, 0 to 100."""

HOST_MEMORY_KEY: Final[str] = "host.memory_percent"
"""Gauge key: physical memory in use, 0 to 100."""

HOST_DISK_KEY: Final[str] = "host.disk_percent"
"""Gauge key: use of the filesystem holding ``disk_path``, 0 to 100."""

PROCESS_CPU_KEY: Final[str] = "process.cpu_percent"
"""Default gauge key: CPU use of one process, per core (may pass 100)."""

PROCESS_RSS_KEY: Final[str] = "process.rss_bytes"
"""Default gauge key: resident set size of one process."""

DEFAULT_HOST_INTERVAL_SECONDS: Final[float] = 60.0
"""Seconds between two :class:`HostResourceProbe` readings by default."""

DEFAULT_PROCESS_INTERVAL_SECONDS: Final[float] = 30.0
"""Seconds between two :class:`ProcessResourceProbe` readings by default."""

DEFAULT_REDIS_INFO_INTERVAL_SECONDS: Final[float] = 30.0
"""Seconds between two :class:`RedisInfoProbe` readings by default."""


class RedisInfoFieldEnum(StrEnum):
    """``INFO`` fields :class:`RedisInfoProbe` can publish.

    Attributes:
        USED_MEMORY: ``used_memory``, as ``redis.used_memory_bytes``.
        MAXMEMORY: ``maxmemory`` (``0`` means no limit), as
            ``redis.maxmemory_bytes``.
        CONNECTED_CLIENTS: ``connected_clients``, as
            ``redis.connected_clients``.
        BLOCKED_CLIENTS: ``blocked_clients``, as ``redis.blocked_clients``.
        EVICTED_KEYS: ``evicted_keys``, the server's running total since it
            started, as ``redis.evicted_keys``.
    """

    USED_MEMORY = "used_memory"
    MAXMEMORY = "maxmemory"
    CONNECTED_CLIENTS = "connected_clients"
    BLOCKED_CLIENTS = "blocked_clients"
    EVICTED_KEYS = "evicted_keys"


DEFAULT_REDIS_INFO_FIELDS: Final[tuple[RedisInfoFieldEnum, ...]] = (
    RedisInfoFieldEnum.USED_MEMORY,
    RedisInfoFieldEnum.CONNECTED_CLIENTS,
)
"""What :class:`RedisInfoProbe` publishes when ``fields`` is not given."""

_REDIS_SOURCES: Final[dict[RedisInfoFieldEnum, tuple[str, str]]] = {
    RedisInfoFieldEnum.USED_MEMORY: ("memory", "redis.used_memory_bytes"),
    RedisInfoFieldEnum.MAXMEMORY: ("memory", "redis.maxmemory_bytes"),
    RedisInfoFieldEnum.CONNECTED_CLIENTS: ("clients", "redis.connected_clients"),
    RedisInfoFieldEnum.BLOCKED_CLIENTS: ("clients", "redis.blocked_clients"),
    RedisInfoFieldEnum.EVICTED_KEYS: ("stats", "redis.evicted_keys"),
}
"""Field -> (``INFO`` section, gauge key)."""


class RedisInfoClient(Protocol):
    """The part of an async Redis client :class:`RedisInfoProbe` uses.

    Matches ``redis.asyncio.Redis``. A cluster client answers one reply per
    node and is not supported.
    """

    def info(self, section: str, /) -> Awaitable[Mapping[str, object]]:
        """Run ``INFO <section>``.

        Args:
            section (str): The section name.

        Returns:
            Awaitable[Mapping[str, object]]: Field name to value.
        """
        ...


class _PeriodicProbe(ABC):
    """Read, publish, sleep, on a timer.

    Attributes:
        sink (MetricSink): Where the readings go.
        interval_s (float): Seconds between two readings.
        history (bool): Whether each reading also goes to ``sink.record``.
    """

    _wait_first: bool = False

    def __init__(
        self,
        *,
        sink: MetricSink,
        interval_s: float,
        labels: Mapping[str, str] | None,
        history: bool,
    ) -> None:
        """Bind the common settings.

        Args:
            sink (MetricSink): Receives the readings.
            interval_s (float): Seconds between two readings; positive.
            labels (Mapping[str, str] | None): Labels of every reading.
            history (bool): Also pass each reading to ``sink.record``.

        Raises:
            ValueError: When ``interval_s`` is not positive.
        """
        if interval_s <= 0:
            raise ValueError(f"{type(self).__name__}(interval_s=...) must be positive")
        self.sink: MetricSink = sink
        self.interval_s: float = interval_s
        self.history: bool = history
        self._labels: dict[str, str] = dict(labels or {})
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        """Whether the background loop is running.

        Returns:
            bool: ``True`` between :meth:`start` and :meth:`stop`.
        """
        return self._task is not None and not self._task.done()

    @abstractmethod
    async def _read(self) -> list[GaugeRecord]:
        """Take one reading of the source.

        Returns:
            list[GaugeRecord]: The values to publish.
        """

    async def probe(self) -> list[GaugeRecord]:
        """Read once and publish every value to the sink.

        Returns:
            list[GaugeRecord]: What was read and published.
        """
        samples = await self._read()
        for sample in samples:
            try:
                self.sink.set_gauge(sample.key, sample.value, labels=sample.labels)
                if self.history:
                    self.sink.record(sample.key, sample.value, labels=sample.labels)
            except Exception:
                report_sink_failure(self.sink)
        return samples

    def start(self) -> None:
        """Start reading every ``interval_s`` seconds; no-op when running.

        Raises:
            RuntimeError: When called outside a running event loop.
        """
        if self.is_running:
            return
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        """Stop the loop and wait for it to end; no-op when stopped."""
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _loop(self) -> None:
        """Read, sleep, repeat, until cancelled."""
        if self._wait_first:
            await asyncio.sleep(self.interval_s)
        while True:
            try:
                await self.probe()
            except Exception as exc:
                logger.warning(
                    "%s failed to read (%s); retrying next round.",
                    type(self).__name__,
                    type(exc).__name__,
                )
            await asyncio.sleep(self.interval_s)


class HostResourceProbe(_PeriodicProbe):
    """Publish the machine's CPU, memory and disk use, on a timer.

    CPU is the average since the previous reading (``psutil.cpu_percent``
    with ``interval=None``, which never blocks), so the loop waits one
    interval before its first reading. ``psutil`` keeps that previous reading
    per thread: another non-blocking ``psutil.cpu_percent`` call on the event
    loop thread shortens the window of the next sample.

    Inside a container the values are what ``psutil`` reads from ``/proc``,
    which is the whole machine and not the container's limits.

    Every worker process that starts one publishes the same numbers.

    Example:

        >>> from tempest_fastapi_sdk.metrics import HostResourceProbe, RecordingSink
        >>> probe = HostResourceProbe(sink=RecordingSink(), interval_s=60)

    Then ``probe.start()`` inside the lifespan and ``await probe.stop()`` on
    the way out. Both are idempotent.
    """

    _wait_first: bool = True

    def __init__(
        self,
        *,
        sink: MetricSink,
        interval_s: float = DEFAULT_HOST_INTERVAL_SECONDS,
        disk_path: str = "/",
        labels: Mapping[str, str] | None = None,
        history: bool = False,
    ) -> None:
        """Configure the probe.

        Args:
            sink (MetricSink): Receives the gauges.
            interval_s (float): Seconds between two readings; positive.
            disk_path (str): A path on the filesystem to report.
            labels (Mapping[str, str] | None): Labels of every gauge.
            history (bool): Also pass each reading to ``sink.record``.

        Raises:
            ImportError: When the ``[metrics]`` extra is not installed.
            ValueError: When ``interval_s`` is not positive.
        """
        super().__init__(
            sink=sink, interval_s=interval_s, labels=labels, history=history
        )
        self.disk_path: str = disk_path
        _require_psutil().cpu_percent(interval=None)

    async def _read(self) -> list[GaugeRecord]:
        """Read CPU, memory and disk.

        An unreadable ``disk_path`` is logged and left out; CPU and memory
        are still published.

        Returns:
            list[GaugeRecord]: The three gauges, or two without the disk.
        """
        labels = self._labels
        samples = [
            GaugeRecord(
                HOST_CPU_KEY, MetricsUtils.cpu(interval=None).percent, dict(labels)
            ),
            GaugeRecord(HOST_MEMORY_KEY, MetricsUtils.memory().percent, dict(labels)),
        ]
        try:
            disk = await MetricsUtils.disk_async(self.disk_path)
        except OSError as exc:
            logger.warning("Disk usage of %r failed: %s", self.disk_path, exc)
            return samples
        samples.append(GaugeRecord(HOST_DISK_KEY, disk.percent, dict(labels)))
        return samples


class ProcessResourceProbe(_PeriodicProbe):
    """Publish one process's CPU and resident memory, on a timer.

    Start one in every process you want to see (each uvicorn worker, each
    TaskIQ worker): the ``pid`` label keeps their series apart. CPU is per
    core, as in ``top``, so it passes 100 on a multi-core process, and it is
    the average since the previous reading, so the loop waits one interval
    before its first one.

    Example:

        >>> from tempest_fastapi_sdk.metrics import (
        ...     ProcessResourceProbe,
        ...     RecordingSink,
        ... )
        >>> probe = ProcessResourceProbe(sink=RecordingSink(), labels={"role": "api"})

    Then ``probe.start()`` inside the lifespan and ``await probe.stop()`` on
    the way out. Both are idempotent.
    """

    _wait_first: bool = True

    def __init__(
        self,
        *,
        sink: MetricSink,
        interval_s: float = DEFAULT_PROCESS_INTERVAL_SECONDS,
        labels: Mapping[str, str] | None = None,
        history: bool = False,
        pid: int | None = None,
        cpu_key: str = PROCESS_CPU_KEY,
        rss_key: str = PROCESS_RSS_KEY,
    ) -> None:
        """Configure the probe.

        Args:
            sink (MetricSink): Receives the gauges.
            interval_s (float): Seconds between two readings; positive.
            labels (Mapping[str, str] | None): Labels of every gauge; ``pid``
                is added to them.
            history (bool): Also pass each reading to ``sink.record``.
            pid (int | None): Process to read; ``None`` reads the process the
                probe is running in, even when it was built before a fork.
            cpu_key (str): Gauge key of the CPU reading.
            rss_key (str): Gauge key of the memory reading.

        Raises:
            ImportError: When the ``[metrics]`` extra is not installed.
            ValueError: When ``interval_s`` is not positive.
            psutil.NoSuchProcess: When there is no process with ``pid``.
        """
        super().__init__(
            sink=sink, interval_s=interval_s, labels=labels, history=history
        )
        self.pid: int | None = pid
        self.cpu_key: str = cpu_key
        self.rss_key: str = rss_key
        self._process: Any = _open_process(os.getpid() if pid is None else pid)

    async def _read(self) -> list[GaugeRecord]:
        """Read the process.

        Returns:
            list[GaugeRecord]: CPU then RSS.
        """
        if self.pid is None and self._process.pid != os.getpid():
            self._process = _open_process(os.getpid())
        metrics = _read_process(self._process)
        labels = {**self._labels, "pid": str(metrics.pid)}
        return [
            GaugeRecord(self.cpu_key, metrics.cpu_percent, dict(labels)),
            GaugeRecord(self.rss_key, float(metrics.rss_bytes), dict(labels)),
        ]


class RedisInfoProbe(_PeriodicProbe):
    """Publish Redis memory and connection gauges from ``INFO``, on a timer.

    Only the sections that hold the chosen fields are read (``memory``,
    ``clients``, ``stats``), one command each. The values are the server's,
    so every process running the probe writes the same number to the same
    series and the last one wins; nothing is summed, and one probe per
    process is fine. With ``history=True`` each process adds its own
    observations, which raises the count but not what a maximum reports.

    A failed read is logged with the exception's class name only, so a
    connection URL or password in its message stays out of the log.

    Example:

        >>> from redis.asyncio import Redis
        >>> from tempest_fastapi_sdk.metrics import RecordingSink, RedisInfoProbe
        >>> redis = Redis.from_url("redis://localhost:6379/0")
        >>> probe = RedisInfoProbe(redis, sink=RecordingSink())

    Then ``probe.start()`` inside the lifespan and ``await probe.stop()``
    before closing the client. Both are idempotent.
    """

    def __init__(
        self,
        redis: RedisInfoClient,
        *,
        sink: MetricSink,
        interval_s: float = DEFAULT_REDIS_INFO_INTERVAL_SECONDS,
        fields: Iterable[RedisInfoFieldEnum | str] = DEFAULT_REDIS_INFO_FIELDS,
        labels: Mapping[str, str] | None = None,
        history: bool = False,
    ) -> None:
        """Configure the probe.

        Args:
            redis (RedisInfoClient): Async client (``redis.asyncio.Redis``).
            sink (MetricSink): Receives the gauges.
            interval_s (float): Seconds between two readings; positive.
            fields (Iterable[RedisInfoFieldEnum | str]): ``INFO`` fields to
                publish.
            labels (Mapping[str, str] | None): Labels of every gauge.
            history (bool): Also pass each reading to ``sink.record``.

        Raises:
            ValueError: When ``interval_s`` is not positive, ``fields`` is
                empty, or names a field that is not a
                :class:`RedisInfoFieldEnum`.
        """
        super().__init__(
            sink=sink, interval_s=interval_s, labels=labels, history=history
        )
        self.fields: tuple[RedisInfoFieldEnum, ...] = tuple(
            RedisInfoFieldEnum(name) for name in fields
        )
        if not self.fields:
            raise ValueError("RedisInfoProbe(fields=...) must not be empty")
        self._redis: RedisInfoClient = redis

    async def _read(self) -> list[GaugeRecord]:
        """Read each needed ``INFO`` section once.

        A field the server does not report is left out.

        Returns:
            list[GaugeRecord]: One gauge per reported field.
        """
        sections = dict.fromkeys(_REDIS_SOURCES[name][0] for name in self.fields)
        replies = {section: await self._redis.info(section) for section in sections}
        samples: list[GaugeRecord] = []
        for name in self.fields:
            section, key = _REDIS_SOURCES[name]
            value = replies[section].get(name.value)
            if isinstance(value, int | float):
                samples.append(GaugeRecord(key, float(value), dict(self._labels)))
        return samples


__all__: list[str] = [
    "DEFAULT_HOST_INTERVAL_SECONDS",
    "DEFAULT_PROCESS_INTERVAL_SECONDS",
    "DEFAULT_REDIS_INFO_FIELDS",
    "DEFAULT_REDIS_INFO_INTERVAL_SECONDS",
    "HOST_CPU_KEY",
    "HOST_DISK_KEY",
    "HOST_MEMORY_KEY",
    "PROCESS_CPU_KEY",
    "PROCESS_RSS_KEY",
    "HostResourceProbe",
    "ProcessResourceProbe",
    "RedisInfoClient",
    "RedisInfoFieldEnum",
    "RedisInfoProbe",
]
