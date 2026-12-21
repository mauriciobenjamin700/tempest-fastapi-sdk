"""Measure the SQLAlchemy connection pool: occupancy, wait, timeouts, hold time.

Under load a request can spend seconds waiting for a free pooled connection
(up to ``pool_timeout``) before it runs a single query; a per-route histogram
shows that only as "slow route". :class:`PoolMetrics` splits it out and
writes it to a :class:`~tempest_fastapi_sdk.metrics.MetricSink`.

Series (all keys in the ``pool`` family):

* ``pool.size``, ``pool.in_use``, ``pool.idle``, ``pool.overflow`` — gauges,
  sampled every ``sample_interval_s`` by :meth:`PoolMetrics.start` (or on
  demand by :meth:`PoolMetrics.sample`). Only a ``QueuePool`` (and its
  ``AsyncAdaptedQueuePool`` subclass) exposes them.
* ``pool.wait`` — one ``record`` per connection acquisition, with the
  wall-clock time ``Pool.connect()`` took and the outcome (``ok``,
  ``timeout``, ``error``, ``cancelled``).
* ``pool.timeouts`` — one ``record`` with ``outcome="timeout"`` per
  acquisition that raised :class:`sqlalchemy.exc.TimeoutError` (the pool was
  exhausted for ``pool_timeout`` seconds). A :class:`MetricSink` has no
  counter member, so the count is the number of records; the duration is
  how long the caller waited before giving up.
* ``pool.hold`` — one ``record`` per check-in, with the time the
  connection stayed checked out (``checkout`` to ``checkin`` pool events).

The duration keys carry no unit suffix: ``record`` always takes
milliseconds, and :class:`~tempest_fastapi_sdk.metrics.PrometheusSink`
appends ``_duration_seconds`` itself (``pool.wait`` becomes
``<namespace>_pool_wait_duration_seconds``).

What the wait measures: SQLAlchemy emits no "before wait" event, so the
acquisition is timed by wrapping ``connect`` on the engine's pool instance —
the single call every ``Engine.connect()``, ``Session`` and
``AsyncEngine.connect()`` goes through (``Engine.raw_connection`` returns
``self.pool.connect()``). The time covers the wait for a free slot, opening
a new DBAPI connection when the pool grows (or always, with ``NullPool``),
``pool_pre_ping`` and the ``connect``/``checkout`` listeners. ``dispose()``
replaces the pool; the ``engine_disposed`` event re-wraps the new one.

The wait is also added to the scope bound by :func:`track_pool_wait`, read
with :func:`current_pool_wait_ms` — the same context-variable pattern as
:func:`~tempest_fastapi_sdk.db.query_counter.track_queries`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Any, Final, Self

from sqlalchemy import event
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.pool import QueuePool

from tempest_fastapi_sdk.db.slow_query import _to_sync_engine
from tempest_fastapi_sdk.metrics.sink import (
    MetricOutcomeEnum,
    MetricSink,
    outcome_for_exception,
    report_sink_failure,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine
    from sqlalchemy.ext.asyncio import AsyncEngine
    from sqlalchemy.pool import Pool, PoolProxiedConnection

logger = logging.getLogger("tempest_fastapi_sdk.db.pool_metrics")

POOL_SIZE_KEY: Final[str] = "pool.size"
"""Gauge: the configured ``pool_size`` (permanent connections)."""

POOL_IN_USE_KEY: Final[str] = "pool.in_use"
"""Gauge: connections currently checked out."""

POOL_IDLE_KEY: Final[str] = "pool.idle"
"""Gauge: open connections sitting in the pool, ready to be checked out."""

POOL_OVERFLOW_KEY: Final[str] = "pool.overflow"
"""Gauge: connections open beyond ``pool_size`` (0 until the pool is full)."""

POOL_WAIT_KEY: Final[str] = "pool.wait"
"""Duration: time ``Pool.connect()`` took to hand out a connection."""

POOL_TIMEOUTS_KEY: Final[str] = "pool.timeouts"
"""Duration with ``outcome="timeout"``: an acquisition that hit ``pool_timeout``."""

POOL_HOLD_KEY: Final[str] = "pool.hold"
"""Duration: time a connection stayed checked out."""

_HOLD_START_KEY: Final[str] = "_tempest_pool_metrics_checkout"
"""Key under which the checkout time is stashed on the connection record."""


@dataclass(frozen=True, slots=True)
class PoolSnapshot:
    """Occupancy of a ``QueuePool`` at one instant.

    Attributes:
        size (int): The configured ``pool_size``.
        in_use (int): Connections currently checked out.
        idle (int): Open connections waiting in the pool.
        overflow (int): Connections open beyond ``size``. SQLAlchemy's own
            ``QueuePool.overflow()`` starts at ``-pool_size`` and counts up
            as connections open; this is clamped at ``0``.
    """

    size: int
    in_use: int
    idle: int
    overflow: int


class _WaitAccumulator:
    """Mutable per-scope wait total bound by :func:`track_pool_wait`.

    Attributes:
        total_ms (float): Accumulated acquisition time in milliseconds.
        parent (_WaitAccumulator | None): The enclosing scope, which also
            receives every wait added here.
    """

    __slots__ = ("parent", "total_ms")

    def __init__(self, parent: _WaitAccumulator | None) -> None:
        """Initialize an empty accumulator.

        Args:
            parent (_WaitAccumulator | None): The enclosing scope, or
                ``None`` for the outermost one.
        """
        self.total_ms: float = 0.0
        self.parent: _WaitAccumulator | None = parent


_pool_wait_ctx: ContextVar[_WaitAccumulator | None] = ContextVar(
    "tempest_pool_wait_scope",
    default=None,
)


@contextmanager
def track_pool_wait() -> Iterator[None]:
    """Bind a fresh pool-wait accumulator for the duration of the block.

    Inside the block, :func:`current_pool_wait_ms` returns the time spent
    acquiring connections since it was entered, on every engine that has a
    :class:`PoolMetrics` attached. Nested blocks add upwards; concurrent
    requests and ``asyncio`` tasks each see only their own waits (a child
    task adds to the scope it was created in).

    Example:
        >>> with track_pool_wait():
        ...     await repository.list()
        ...     waited = current_pool_wait_ms()

    Yields:
        None: The block runs with the new scope bound.
    """
    token = _pool_wait_ctx.set(_WaitAccumulator(_pool_wait_ctx.get()))
    try:
        yield
    finally:
        _pool_wait_ctx.reset(token)


def current_pool_wait_ms() -> float:
    """Return the connection-acquisition time of the current scope so far.

    Returns:
        float: Milliseconds spent in ``Pool.connect()`` inside the innermost
        :func:`track_pool_wait` block, timeouts included, or ``0.0`` when no
        scope is bound.
    """
    current = _pool_wait_ctx.get()
    if current is None:
        return 0.0
    return current.total_ms


_attached_pool_metrics: list[int] = [0]
"""How many :class:`PoolMetrics` instances are attached right now, process-wide.

A one-element list so :meth:`PoolMetrics.attach` / :meth:`PoolMetrics.detach`
mutate it without a ``global`` statement. Read through
:func:`_any_pool_metrics_attached`.
"""


def _any_pool_metrics_attached() -> bool:
    """Return whether at least one :class:`PoolMetrics` is attached.

    ``SlowRequestMiddleware`` uses it to tell "this request waited 0 ms for a
    connection" apart from "nothing measures pool waits in this process",
    which :func:`current_pool_wait_ms` cannot: both answer ``0.0``.

    Returns:
        bool: ``True`` while any instance sits between
        :meth:`PoolMetrics.attach` and :meth:`PoolMetrics.detach`.
    """
    return _attached_pool_metrics[0] > 0


def _add_wait(elapsed_ms: float) -> None:
    """Add one acquisition time to every enclosing scope.

    Args:
        elapsed_ms (float): The acquisition time in milliseconds.
    """
    node = _pool_wait_ctx.get()
    while node is not None:
        node.total_ms += elapsed_ms
        node = node.parent


class PoolMetrics:
    """Write pool occupancy, acquisition wait, timeouts and hold time to a sink.

    Attach once per engine at application boot. Works with a sync
    ``Engine`` and an ``AsyncEngine`` (unwrapped to its ``.sync_engine``).
    With ``QueuePool``/``AsyncAdaptedQueuePool`` every series is produced.
    With a pool that has no occupancy counters (``NullPool``, ``StaticPool``,
    ``SingletonThreadPool`` — SQLite's defaults) the gauges are skipped,
    :meth:`sample` returns ``None``, and ``pool.wait``/``pool.hold``
    are still recorded; ``pool.timeouts`` never fires there, because those
    pools do not wait.

    A sink that raises is logged through
    :func:`~tempest_fastapi_sdk.metrics.report_sink_failure` and never
    reaches the code that asked for the connection.

    Example:
        >>> from prometheus_client import CollectorRegistry
        >>> from tempest_fastapi_sdk.metrics import PrometheusSink
        >>> sink = PrometheusSink(CollectorRegistry())
        >>> async with PoolMetrics(db.engine, sink=sink, sample_interval_s=5):
        ...     ...

    Attributes:
        sink (MetricSink): Where every series is written.
        sample_interval_s (float): Seconds between two gauge samples.
        warn_hold_above_ms (float | None): Hold time above which a check-in
            is logged.
        level (int): Logging level of that line.
        labels (dict[str, str]): Labels added to every series.
    """

    def __init__(
        self,
        engine: Engine | AsyncEngine,
        *,
        sink: MetricSink,
        sample_interval_s: float = 5.0,
        warn_hold_above_ms: float | None = None,
        level: int = logging.WARNING,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Initialize the meter (does not attach anything yet).

        Args:
            engine (Engine | AsyncEngine): The engine whose pool is measured.
            sink (MetricSink): Where every series is written.
            sample_interval_s (float): Seconds between two gauge samples
                taken by the loop :meth:`start` runs. Defaults to ``5.0``.
            warn_hold_above_ms (float | None): When set, a check-in whose
                hold time exceeds it is logged on the
                ``tempest_fastapi_sdk.db.pool_metrics`` logger — a session
                kept open across external I/O. ``None`` (default) never
                warns.
            level (int): Logging level for that line. Defaults to
                :data:`logging.WARNING`.
            labels (Mapping[str, str] | None): Labels added to every series,
                to tell engines apart (``{"db": "replica"}``).

        Raises:
            ValueError: If ``sample_interval_s`` is not above zero or
                ``warn_hold_above_ms`` is negative.
        """
        if sample_interval_s <= 0:
            raise ValueError("sample_interval_s must be > 0")
        if warn_hold_above_ms is not None and warn_hold_above_ms < 0:
            raise ValueError("warn_hold_above_ms must be >= 0")
        self.sink: MetricSink = sink
        self.sample_interval_s: float = sample_interval_s
        self.warn_hold_above_ms: float | None = warn_hold_above_ms
        self.level: int = level
        self.labels: dict[str, str] = dict(labels or {})
        self._sync_engine: Engine = _to_sync_engine(engine)
        self._attached: bool = False
        self._wrapped: tuple[Pool, Callable[[], PoolProxiedConnection]] | None = None
        self._task: asyncio.Task[None] | None = None

    @property
    def attached(self) -> bool:
        """Whether the pool is instrumented.

        Returns:
            bool: ``True`` between :meth:`attach` and :meth:`detach`.
        """
        return self._attached

    @property
    def sampling(self) -> bool:
        """Whether the gauge loop is running.

        Returns:
            bool: ``True`` between :meth:`start` and :meth:`stop`.
        """
        return self._task is not None and not self._task.done()

    def attach(self) -> None:
        """Instrument the engine's pool.

        Wraps ``connect`` on the current pool instance (the acquisition
        timer), and registers the ``checkout``/``checkin`` pool listeners
        and the ``engine_disposed`` listener that re-wraps the pool
        ``dispose()`` creates. Idempotent — calling twice is a no-op.
        """
        if self._attached:
            return
        event.listen(self._sync_engine, "checkout", self._on_checkout)
        event.listen(self._sync_engine, "checkin", self._on_checkin)
        event.listen(self._sync_engine, "engine_disposed", self._on_disposed)
        self._wrap(self._sync_engine.pool)
        self._attached = True
        _attached_pool_metrics[0] += 1

    def detach(self) -> None:
        """Remove every hook :meth:`attach` installed.

        Idempotent — calling twice (or before :meth:`attach`) is a no-op.
        Does not stop the gauge loop; :meth:`stop` does.
        """
        if not self._attached:
            return
        event.remove(self._sync_engine, "checkout", self._on_checkout)
        event.remove(self._sync_engine, "checkin", self._on_checkin)
        event.remove(self._sync_engine, "engine_disposed", self._on_disposed)
        if self._wrapped is not None:
            pool, wrapper = self._wrapped
            if pool.__dict__.get("connect") is wrapper:
                del pool.__dict__["connect"]
            self._wrapped = None
        self._attached = False
        _attached_pool_metrics[0] -= 1

    def snapshot(self) -> PoolSnapshot | None:
        """Read the pool's occupancy without writing it anywhere.

        Returns:
            PoolSnapshot | None: The current counters, or ``None`` when the
            engine's pool is not a ``QueuePool`` (``NullPool``,
            ``StaticPool``, ``SingletonThreadPool``).
        """
        pool = self._sync_engine.pool
        if not isinstance(pool, QueuePool):
            return None
        return PoolSnapshot(
            size=pool.size(),
            in_use=pool.checkedout(),
            idle=pool.checkedin(),
            overflow=max(0, pool.overflow()),
        )

    def sample(self) -> PoolSnapshot | None:
        """Write the four occupancy gauges to the sink once.

        Returns:
            PoolSnapshot | None: What was written, or ``None`` (nothing
            written) when the pool has no occupancy counters.
        """
        snapshot = self.snapshot()
        if snapshot is None:
            return None
        labels = self.labels or None
        try:
            self.sink.set_gauge(POOL_SIZE_KEY, float(snapshot.size), labels=labels)
            self.sink.set_gauge(POOL_IN_USE_KEY, float(snapshot.in_use), labels=labels)
            self.sink.set_gauge(POOL_IDLE_KEY, float(snapshot.idle), labels=labels)
            self.sink.set_gauge(
                POOL_OVERFLOW_KEY, float(snapshot.overflow), labels=labels
            )
        except Exception:
            report_sink_failure(self.sink)
        return snapshot

    async def start(self) -> None:
        """Attach (if needed) and start sampling the gauges on the running loop.

        Samples once right away, then every :attr:`sample_interval_s`.
        Idempotent — a running loop is left alone.
        """
        self.attach()
        if self.sampling:
            return
        self._task = asyncio.get_running_loop().create_task(
            self._run(), name="tempest-pool-metrics"
        )

    async def stop(self) -> None:
        """Cancel the gauge loop and wait for it to stand down.

        Leaves the pool instrumented; call :meth:`detach` to remove the
        hooks too. Idempotent.
        """
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def __aenter__(self) -> Self:
        """Attach and start sampling.

        Returns:
            Self: This meter.
        """
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Stop sampling and detach.

        Args:
            exc_type (type[BaseException] | None): The exception type, if any.
            exc (BaseException | None): The exception, if any.
            tb (TracebackType | None): The traceback, if any.
        """
        await self.stop()
        self.detach()

    async def _run(self) -> None:
        """Sample, sleep one interval, forever."""
        while True:
            self.sample()
            await asyncio.sleep(self.sample_interval_s)

    def _wrap(self, pool: Pool) -> None:
        """Time every ``connect()`` of ``pool``.

        The wrapper is set as an instance attribute, shadowing the class
        method for this pool only; :meth:`detach` deletes it again. Only the
        engine's current pool is tracked: after ``dispose()`` the old pool
        is dropped by the engine, and so is its reference here.

        Args:
            pool (Pool): The pool to instrument.
        """
        if self._wrapped is not None and self._wrapped[0] is pool:
            return
        original: Callable[[], PoolProxiedConnection] = pool.connect

        def connect() -> PoolProxiedConnection:
            """Hand out a connection, recording how long it took.

            Returns:
                PoolProxiedConnection: What the wrapped ``connect`` returned.
            """
            started = time.perf_counter()
            try:
                connection = original()
            except BaseException as exc:
                self._observe_wait(started, exc)
                raise
            self._observe_wait(started, None)
            return connection

        pool.__dict__["connect"] = connect
        self._wrapped = (pool, connect)

    def _observe_wait(self, started: float, exc: BaseException | None) -> None:
        """Record one acquisition in the scope and in the sink.

        Args:
            started (float): ``time.perf_counter()`` before ``connect()``.
            exc (BaseException | None): What ``connect()`` raised, if
                anything.
        """
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        _add_wait(elapsed_ms)
        labels = self.labels or None
        try:
            self.sink.record(
                POOL_WAIT_KEY,
                elapsed_ms,
                outcome=outcome_for_exception(exc),
                labels=labels,
            )
            if isinstance(exc, PoolTimeoutError):
                self.sink.record(
                    POOL_TIMEOUTS_KEY,
                    elapsed_ms,
                    outcome=MetricOutcomeEnum.TIMEOUT,
                    labels=labels,
                )
        except Exception:
            report_sink_failure(self.sink)

    def _on_checkout(
        self,
        dbapi_connection: Any,
        connection_record: Any,
        connection_proxy: Any,
    ) -> None:
        """Stamp the checkout time on the connection record.

        Args:
            dbapi_connection (Any): The DBAPI connection (unused).
            connection_record (Any): The pool's record for it.
            connection_proxy (Any): The proxy handed to the caller (unused).
        """
        connection_record.info[_HOLD_START_KEY] = time.perf_counter()

    def _on_checkin(self, dbapi_connection: Any, connection_record: Any) -> None:
        """Record how long the connection was held, and warn when too long.

        Args:
            dbapi_connection (Any): The DBAPI connection (unused).
            connection_record (Any): The pool's record for it.
        """
        if connection_record is None:
            return
        started = connection_record.info.pop(_HOLD_START_KEY, None)
        if started is None:
            return
        held_ms = (time.perf_counter() - started) * 1000.0
        try:
            self.sink.record(POOL_HOLD_KEY, held_ms, labels=self.labels or None)
        except Exception:
            report_sink_failure(self.sink)
        if self.warn_hold_above_ms is not None and held_ms > self.warn_hold_above_ms:
            logger.log(
                self.level,
                "pool connection held for %.1f ms (limit %.1f ms)",
                held_ms,
                self.warn_hold_above_ms,
                extra={
                    "pool_hold_ms": held_ms,
                    "pool_hold_limit_ms": self.warn_hold_above_ms,
                },
            )

    def _on_disposed(self, engine: Any) -> None:
        """Instrument the pool ``Engine.dispose()`` just created.

        Args:
            engine (Any): The disposed engine.
        """
        self._wrap(engine.pool)


__all__: list[str] = [
    "POOL_HOLD_KEY",
    "POOL_IDLE_KEY",
    "POOL_IN_USE_KEY",
    "POOL_OVERFLOW_KEY",
    "POOL_SIZE_KEY",
    "POOL_TIMEOUTS_KEY",
    "POOL_WAIT_KEY",
    "PoolMetrics",
    "PoolSnapshot",
    "current_pool_wait_ms",
    "track_pool_wait",
]
