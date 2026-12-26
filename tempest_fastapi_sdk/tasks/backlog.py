"""Queue depth gauges for a task queue or a raw TaskIQ broker.

:class:`~tempest_fastapi_sdk.tasks.TaskMetrics` says how long a call waited
once a worker picked it up. That number only exists after the fact: while
the workers are stuck, nothing is picked up and nothing is recorded.
:class:`QueueBacklogProbe` reads the broker itself on a timer and publishes
how much is waiting right now, as gauges into a
:class:`~tempest_fastapi_sdk.metrics.MetricSink`:

* ``queue.backlog{queue}`` — messages not yet handed to any worker;
* ``queue.pending{queue,group}`` — handed to a worker, not yet acknowledged;
* ``queue.oldest_age_s{queue}`` — age of the oldest message in either state.

What each broker can answer differs, and the probe publishes only what the
broker really reports:

* **Redis Streams** (``TaskQueue.redis``, ``taskiq_redis.RedisStreamBroker``):
  all three. ``backlog`` is the consumer group's ``lag`` from
  ``XINFO GROUPS`` (Redis 7.0+; when Redis cannot compute it, for instance
  after entries were deleted from the middle of the stream, the gauge is
  skipped for that round), ``pending`` its ``pending`` count, and
  ``oldest_age_s`` comes from the id of the oldest pending entry
  (``XPENDING``) or the first undelivered one (``XRANGE``), whichever is
  older. ``XLEN`` is **not** the backlog: TaskIQ acknowledges without
  deleting, so the stream length keeps every processed task until it is
  trimmed.
* **RabbitMQ** (``TaskQueue.rabbitmq``, ``taskiq_aio_pika.AioPikaBroker``):
  ``backlog`` only, the ``message_count`` of a passive ``queue.declare``
  per task queue — the messages ready for delivery. AMQP does not report
  the unacknowledged count or the age of a message through the client
  protocol, so ``pending`` and ``oldest_age_s`` are not published.
* **In-memory** and any other broker: refused at construction. The
  in-memory broker runs a task as soon as it is sent, so it has no queue to
  measure.

The age is computed from the broker's clock (the Redis stream id holds the
Redis server's time in milliseconds) against this process's wall clock, so
clock skew between the two goes into ``oldest_age_s``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from tempest_fastapi_sdk.metrics.sink import MetricSink, report_sink_failure

if TYPE_CHECKING:
    from taskiq import AsyncBroker

    from tempest_fastapi_sdk.tasks.queue import TaskQueue

logger = logging.getLogger("tempest_fastapi_sdk.tasks.backlog")

BACKLOG_KEY: Final[str] = "queue.backlog"
"""Gauge key: messages not yet handed to a worker."""

PENDING_KEY: Final[str] = "queue.pending"
"""Gauge key: messages handed to a worker and not yet acknowledged."""

OLDEST_AGE_KEY: Final[str] = "queue.oldest_age_s"
"""Gauge key: age in seconds of the oldest message waiting or in flight."""

DEFAULT_BACKLOG_INTERVAL_SECONDS: Final[float] = 15.0
"""Seconds between two probes when ``interval_s`` is not given."""


@dataclass(frozen=True)
class QueueBacklogSample:
    """One gauge reading taken by :class:`QueueBacklogProbe`.

    Attributes:
        key (str): The gauge key (:data:`BACKLOG_KEY`, :data:`PENDING_KEY`
            or :data:`OLDEST_AGE_KEY`).
        value (float): The reading.
        labels (Mapping[str, str]): ``queue`` and, for pending, ``group``.
    """

    key: str
    value: float
    labels: Mapping[str, str] = field(default_factory=dict)


_Reader = Callable[[float], Awaitable[list[QueueBacklogSample]]]


def _text(value: object) -> str:
    """Decode a Redis reply field that may come back as bytes.

    Args:
        value (object): The raw field.

    Returns:
        str: Its text.
    """
    if isinstance(value, bytes):
        return value.decode()
    return str(value)


def _stream_id_seconds(entry_id: object) -> float:
    """Return the epoch seconds encoded in a Redis stream entry id.

    Args:
        entry_id (object): An id such as ``b"1734800000000-0"``.

    Returns:
        float: The millisecond part, in seconds.
    """
    return int(_text(entry_id).split("-", 1)[0]) / 1000.0


def _redis_stream_reader(broker: Any) -> _Reader:
    """Build the reader for a ``taskiq_redis.RedisStreamBroker``.

    Args:
        broker (Any): The stream broker.

    Returns:
        _Reader: Reads backlog, pending and oldest age at a given time.
    """
    stream: str = broker.queue_name
    group: str = broker.consumer_group_name

    async def read(now: float) -> list[QueueBacklogSample]:
        from redis.asyncio import Redis
        from redis.exceptions import ResponseError

        queue_labels = {"queue": stream}
        group_labels = {"queue": stream, "group": group}
        async with Redis(connection_pool=broker.connection_pool) as conn:
            try:
                groups = await conn.xinfo_groups(stream)
            except ResponseError:
                return [
                    QueueBacklogSample(BACKLOG_KEY, 0.0, queue_labels),
                    QueueBacklogSample(PENDING_KEY, 0.0, group_labels),
                    QueueBacklogSample(OLDEST_AGE_KEY, 0.0, queue_labels),
                ]
            info = next((g for g in groups if _text(g.get("name")) == group), None)
            oldest_ids: list[object] = []
            backlog: float | None
            pending = 0.0
            if info is None:
                backlog = float(await conn.xlen(stream))
                first = await conn.xrange(stream, count=1)
                oldest_ids.extend(entry[0] for entry in first or [])
            else:
                lag = info.get("lag")
                backlog = None if lag is None else float(lag)
                pending = float(info.get("pending") or 0)
                last = _text(info.get("last-delivered-id") or "0-0")
                undelivered = await conn.xrange(
                    stream, min=f"({last}", max="+", count=1
                )
                oldest_ids.extend(entry[0] for entry in undelivered or [])
                if pending:
                    summary = await conn.xpending(stream, group)
                    if summary.get("min") is not None:
                        oldest_ids.append(summary["min"])
        oldest = min((_stream_id_seconds(i) for i in oldest_ids), default=None)
        samples: list[QueueBacklogSample] = []
        if backlog is not None:
            samples.append(QueueBacklogSample(BACKLOG_KEY, backlog, queue_labels))
        samples.append(QueueBacklogSample(PENDING_KEY, pending, group_labels))
        age = 0.0 if oldest is None else max(0.0, now - oldest)
        samples.append(QueueBacklogSample(OLDEST_AGE_KEY, age, queue_labels))
        return samples

    return read


def _aio_pika_reader(broker: Any) -> _Reader:
    """Build the reader for a ``taskiq_aio_pika.AioPikaBroker``.

    Args:
        broker (Any): The AMQP broker.

    Returns:
        _Reader: Reads the ready-message count of each task queue.
    """

    async def read(now: float) -> list[QueueBacklogSample]:
        channel = getattr(broker, "write_channel", None)
        if channel is None:
            raise RuntimeError(
                "QueueBacklogProbe needs a connected broker: call "
                "TaskQueue.connect() first.",
            )
        configured = list(getattr(broker, "_task_queues", None) or [])
        names = [q.name for q in configured] or ["taskiq"]
        samples: list[QueueBacklogSample] = []
        for name in names:
            declared = await channel.declare_queue(name, passive=True)
            count = declared.declaration_result.message_count or 0
            samples.append(
                QueueBacklogSample(BACKLOG_KEY, float(count), {"queue": name}),
            )
        return samples

    return read


def _reader_for(broker: object) -> _Reader:
    """Pick the reader that matches ``broker``.

    Args:
        broker (object): The TaskIQ broker under the queue, unwrapped from
            any result backend.

    Returns:
        _Reader: The reader.

    Raises:
        TypeError: When the broker has no queue the probe can read.
    """
    with contextlib.suppress(ImportError):
        from taskiq_redis import RedisStreamBroker

        if isinstance(broker, RedisStreamBroker):
            return _redis_stream_reader(broker)
    with contextlib.suppress(ImportError):
        from taskiq_aio_pika import AioPikaBroker

        if isinstance(broker, AioPikaBroker):
            return _aio_pika_reader(broker)
    raise TypeError(
        f"QueueBacklogProbe cannot read the queue of {type(broker).__name__}: "
        "it supports Redis Streams (TaskQueue.redis) and RabbitMQ "
        "(TaskQueue.rabbitmq). The in-memory broker runs each task as it is "
        "sent and has no queue.",
    )


class QueueBacklogProbe:
    """Publish a task queue's depth as gauges, on a timer.

    Example:

        >>> from tempest_fastapi_sdk.metrics import RecordingSink
        >>> from tempest_fastapi_sdk.tasks import QueueBacklogProbe, TaskQueue
        >>> tq = TaskQueue.redis("redis://localhost:6379/0")
        >>> probe = QueueBacklogProbe(tq, sink=RecordingSink(), interval_s=15)

    Then ``probe.start()`` once the queue is connected (inside the
    lifespan) and ``await probe.stop()`` before disconnecting. Both are
    idempotent. A failing read is logged and the next round runs as
    planned; a failing sink is reported by
    :func:`~tempest_fastapi_sdk.metrics.report_sink_failure`.

    A gauge keeps only the current depth. To see the queue grow over the
    last minutes, give it a
    :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` built with
    ``gauge_history_s`` and read
    :meth:`~tempest_fastapi_sdk.metrics.RedisLatencyStore.gauge_history`. For
    the mean and the maximum per window over months, pass ``history=True`` and
    let :class:`~tempest_fastapi_sdk.metrics.LatencyRollup` keep them.

    Attributes:
        sink (MetricSink): Where the gauges go.
        interval_s (float): Seconds between two probes.
        history (bool): Whether each reading also goes to ``sink.record``.
    """

    def __init__(
        self,
        queue: TaskQueue | AsyncBroker,
        *,
        sink: MetricSink,
        interval_s: float = DEFAULT_BACKLOG_INTERVAL_SECONDS,
        history: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind the probe to ``queue``.

        Args:
            queue (TaskQueue | AsyncBroker): The queue whose broker is read,
                or a TaskIQ broker itself. A broker is only read: nothing is
                added to it.
            sink (MetricSink): Receives one ``set_gauge`` per reading.
            interval_s (float): Seconds between two probes; must be
                positive.
            history (bool): Also pass each reading to ``sink.record``, as
                the resource probes do.
            clock (Callable[[], float]): Wall clock in epoch seconds, for
                the age of the oldest message.

        Raises:
            ValueError: When ``interval_s`` is not positive.
            TypeError: When the queue's broker has no queue the probe can
                read (see the module docs).
        """
        if interval_s <= 0:
            raise ValueError("QueueBacklogProbe(interval_s=...) must be positive")
        self.sink: MetricSink = sink
        self.interval_s: float = interval_s
        self.history: bool = history
        self._clock: Callable[[], float] = clock
        self._read: _Reader = _reader_for(getattr(queue, "broker", queue))
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        """Whether the background loop is running.

        Returns:
            bool: ``True`` between :meth:`start` and :meth:`stop`.
        """
        return self._task is not None and not self._task.done()

    async def probe(self) -> list[QueueBacklogSample]:
        """Read the broker once and publish every reading to the sink.

        Returns:
            list[QueueBacklogSample]: What was read and published.
        """
        samples = await self._read(self._clock())
        for sample in samples:
            try:
                self.sink.set_gauge(sample.key, sample.value, labels=sample.labels)
                if self.history:
                    self.sink.record(sample.key, sample.value, labels=sample.labels)
            except Exception:
                report_sink_failure(self.sink)
        return samples

    def start(self) -> None:
        """Start probing every ``interval_s`` seconds; no-op when running.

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
        """Probe, sleep, repeat, until cancelled."""
        while True:
            try:
                await self.probe()
            except Exception:
                logger.exception("Queue backlog probe failed; retrying next round.")
            await asyncio.sleep(self.interval_s)


__all__: list[str] = [
    "BACKLOG_KEY",
    "DEFAULT_BACKLOG_INTERVAL_SECONDS",
    "OLDEST_AGE_KEY",
    "PENDING_KEY",
    "QueueBacklogProbe",
    "QueueBacklogSample",
]
