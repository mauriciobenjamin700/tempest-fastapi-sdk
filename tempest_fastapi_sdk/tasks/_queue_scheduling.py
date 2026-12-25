"""Reliability, observability and scheduling half of ``TaskQueue``.

Internal mixin: opt-in retry, metrics, dead-letter and heartbeat
middleware, the periodic scheduler and the lease that guards it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from tempest_common.redaction import safe_exc_info

from tempest_fastapi_sdk.metrics.sink import FanOutSink, MetricSink
from tempest_fastapi_sdk.tasks._queue_hooks import _ResourceHook
from tempest_fastapi_sdk.tasks._queue_support import _require_taskiq
from tempest_fastapi_sdk.tasks.cron import CronEnum
from tempest_fastapi_sdk.tasks.heartbeat import (
    DEFAULT_HEARTBEAT_EVERY,
    HeartbeatLoop,
    HeartbeatWriter,
)
from tempest_fastapi_sdk.tasks.lock import (
    RedisSchedulerLock,
    SchedulerLock,
)
from tempest_fastapi_sdk.tasks.observability import make_dead_letter_middleware

if TYPE_CHECKING:
    from taskiq import AsyncBroker, TaskiqScheduler

    from tempest_fastapi_sdk.tasks.observability import (
        DeadLetterSink,
        TaskMetrics,
    )
    from tempest_fastapi_sdk.tasks.queue import (
        Hook,
        LifecycleResource,
        LifecycleScope,
        Task,
    )
    from tempest_fastapi_sdk.tasks.scheduler import AsyncTaskScheduler


logger = logging.getLogger("tempest_fastapi_sdk.tasks")


@runtime_checkable
class _LifecycleSink(Protocol):
    """A sink that buffers and has to be started and stopped."""

    def start(self) -> object:
        """Start shipping."""
        ...

    def stop(self) -> object:
        """Ship what is left and stop."""
        ...


class RollupLike(Protocol):
    """What :meth:`TaskQueue.schedule_rollup` calls on a rollup.

    :class:`~tempest_fastapi_sdk.metrics.LatencyRollup` satisfies it.
    """

    def flush(self, /) -> Awaitable[int]:
        """Consolidate the closed windows."""
        ...

    def purge(self, /) -> Awaitable[int]:
        """Apply the retention."""
        ...


class _SinkHook:
    """Call a sink's ``start`` or ``stop``, resolved when the hook fires."""

    def __init__(self, sink: _LifecycleSink, name: Literal["start", "stop"]) -> None:
        """Hold the sink and the method name.

        Args:
            sink (_LifecycleSink): The sink.
            name (Literal["start", "stop"]): The method to call.
        """
        self.sink: _LifecycleSink = sink
        self.name: Literal["start", "stop"] = name

    def __call__(self) -> Awaitable[None] | None:
        """Call the method.

        Returns:
            Awaitable[None] | None: Its coroutine, when it is async.
        """
        method: Callable[[], Awaitable[None] | None] = getattr(self.sink, self.name)
        return method()


def _lifecycle_sinks(sink: MetricSink | None) -> list[_LifecycleSink]:
    """Return the sinks behind ``sink`` that need ``start`` / ``stop``.

    Args:
        sink (MetricSink | None): The sink of a ``TaskMetrics``.

    Returns:
        list[_LifecycleSink]: In call order; empty when none does.
    """
    if isinstance(sink, FanOutSink):
        return [found for member in sink.sinks for found in _lifecycle_sinks(member)]
    return [sink] if isinstance(sink, _LifecycleSink) else []


def _is_in_memory(broker: AsyncBroker) -> bool:
    """Return whether ``broker`` runs the worker inside the sender.

    Args:
        broker (AsyncBroker): The broker.

    Returns:
        bool: ``True`` for TaskIQ's ``InMemoryBroker`` itself; a subclass is
        treated as a real transport.
    """
    from taskiq import InMemoryBroker

    return type(broker) is InMemoryBroker


class _TaskQueueSchedulingMixin:
    """Reliability and scheduling methods mixed into :class:`TaskQueue`.

    Reads the state :class:`TaskQueue` sets in ``__init__``; the
    annotations below exist for the type checker only.
    """

    if TYPE_CHECKING:
        broker: AsyncBroker
        _started: bool
        _scheduler: AsyncTaskScheduler | None
        _lock_url: str | None
        _heartbeat_enabled: bool
        worker_heartbeat: HeartbeatLoop | None
        _dead_letter_sinks: list[DeadLetterSink]

        def _register_hook(
            self,
            moment: Literal["startup", "shutdown"],
            handler: Hook,
            scope: LifecycleScope,
        ) -> None:
            """Attach a lifecycle callback; see :class:`TaskQueue`."""
            ...

        def cron(
            self,
            expr: str,
            *,
            cron_offset: str | timedelta | None = None,
            name: str | None = None,
        ) -> Callable[[Callable[[], Awaitable[int]]], Task[[], int]]:
            """Register a periodic task; see :class:`TaskQueue`."""
            ...

    def enable_retries(self, *, default_max_retries: int = 3) -> None:
        """Install TaskIQ's retry middleware so failing tasks are re-run.

        A task opts in with a :class:`~tempest_fastapi_sdk.tasks.RetryPolicy`
        (``@tq.task(retry=RetryPolicy(...))``); this installs the middleware
        that honours it. Call it **before** :meth:`connect`.

        Args:
            default_max_retries (int): Attempt cap for a retrying task that
                sets no ``max_retries`` of its own.
        """
        _require_taskiq()
        from taskiq.middlewares import SimpleRetryMiddleware

        self.broker.add_middlewares(
            SimpleRetryMiddleware(default_retry_count=default_max_retries)
        )

    def enable_metrics(
        self,
        metrics: TaskMetrics,
        *,
        resources: Sequence[LifecycleResource] = (),
        manage_sink: bool = False,
    ) -> None:
        """Record every task run, and open what the recording needs.

        Call it **before** :meth:`connect`.

        With ``manage_sink=True``, when the sink of ``metrics`` has ``start``
        and ``stop`` methods, as
        :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` does, the
        worker calls ``start`` on startup and ``stop`` on shutdown; members
        of a :class:`~tempest_fastapi_sdk.metrics.FanOutSink` are handled
        one by one. ``stop`` runs before every other worker shutdown hook
        registered so far, so the last flush happens while the resources,
        however they were registered, are still connected.

        With the in-memory broker the worker is the process that enqueues,
        typically the web application, which owns its resources and sink:
        neither ``resources`` nor the sink is touched there.

        Args:
            metrics (TaskMetrics): The metric bundle to record into.
            resources (Sequence[LifecycleResource]): Resources the sink
                depends on, connected on worker startup and disconnected on
                shutdown, after the sink stopped. Do not also pass them to
                ``resources=`` or :meth:`use`, or they are connected twice.
            manage_sink (bool): ``True`` has the worker start and stop the
                sink. The default leaves both to the caller, since a sink
                already wired by hand may not tolerate a second call.
        """
        self.broker.add_middlewares(metrics.middleware())
        if _is_in_memory(self.broker):
            return
        for resource in resources:
            self._register_hook("startup", _ResourceHook(resource, "connect"), "worker")
        for resource in reversed(resources):
            self._register_hook(
                "shutdown", _ResourceHook(resource, "disconnect"), "worker"
            )
        if not manage_sink:
            return
        sinks = _lifecycle_sinks(metrics.sink)
        for sink in sinks:
            self._register_hook("startup", _SinkHook(sink, "start"), "worker")
        for sink in sinks:
            self._register_shutdown_first(_SinkHook(sink, "stop"))

    def _register_shutdown_first(self, handler: Hook) -> None:
        """Run ``handler`` on worker shutdown before the hooks already there.

        TaskIQ runs shutdown handlers in registration order and has no way
        to register at the front, so the handler is appended and then moved.

        Args:
            handler (Hook): The callback.
        """
        from taskiq import TaskiqEvents

        self._register_hook("shutdown", handler, "worker")
        handlers = self.broker.event_handlers[TaskiqEvents.WORKER_SHUTDOWN]
        handlers.insert(0, handlers.pop())

    def schedule_rollup(
        self,
        rollup: RollupLike,
        *,
        flush_cron: str = CronEnum.EVERY_5_MINUTES,
        purge_cron: str | None = CronEnum.DAILY_MIDNIGHT,
        cron_offset: str | timedelta | None = None,
        name: str = "latency_rollup",
    ) -> None:
        """Register the periodic tasks of a latency rollup.

        Registers ``<name>:flush`` and ``<name>:purge``, which call
        ``rollup.flush()`` and ``rollup.purge()`` in the worker. They need
        the scheduler running, like any :meth:`cron` task, and the rollup's
        database connected in the worker (``resources=`` or :meth:`use`).
        Call it in the module that builds the queue, so the worker and the
        scheduler both see the tasks.

        Args:
            rollup (RollupLike): Usually a
                :class:`~tempest_fastapi_sdk.metrics.LatencyRollup`.
            flush_cron (str): When to consolidate.
            purge_cron (str | None): When to apply the retention; ``None``
                registers no purge task.
            cron_offset (str | timedelta | None): Timezone offset applied to
                both expressions, as in :meth:`cron`.
            name (str): Prefix of the two task names; give each rollup of
                the same queue its own.

        Raises:
            ValueError: When a task named after ``name`` is already
                registered, or an expression or offset is invalid.
        """
        flush_name = f"{name}:flush"
        purge_name = f"{name}:purge"
        for task_name in (flush_name, purge_name):
            if self.broker.find_task(task_name) is not None:
                raise ValueError(f"a task named {task_name!r} is already registered")

        async def flush() -> int:
            return await rollup.flush()

        async def purge() -> int:
            return await rollup.purge()

        self.cron(flush_cron, cron_offset=cron_offset, name=flush_name)(flush)
        if purge_cron is not None:
            self.cron(purge_cron, cron_offset=cron_offset, name=purge_name)(purge)

    def dead_letter(
        self,
        sink: DeadLetterSink,
        *,
        default_max_retries: int = 3,
    ) -> None:
        """Route terminally-failed tasks to ``sink``.

        A task that fails with no retry configured, or after its retries are
        exhausted, is handed to ``sink`` exactly once. Call it **before**
        :meth:`connect`.

        A message the worker cannot run at all reaches ``sink`` too, with
        ``retries=0``: a body that does not decode (``exception`` is the
        formatter's error, ``task_name`` is empty) or a task name this
        worker never registered (``exception`` is
        :class:`~tempest_fastapi_sdk.tasks.UnknownTaskError`). Both are
        acknowledged after the sinks run. Without any sink, an undecodable
        body is still acknowledged, while an unknown task is left pending
        for the broker to redeliver (a newer worker may know it) and a
        warning is logged once per task name.

        Args:
            sink (DeadLetterSink): Where dead letters go (a channel publisher,
                a DB write, an alert — the target is yours).
            default_max_retries (int): Must match the value passed to
                :meth:`enable_retries` so the "retries exhausted" point lines
                up for tasks that set no explicit ``max_retries``.
        """
        self._dead_letter_sinks.append(sink)
        self.broker.add_middlewares(
            make_dead_letter_middleware(sink, default_max_retries=default_max_retries)
        )

    # ------------------------------------------------------------------
    # Scheduling (periodic tasks)
    # ------------------------------------------------------------------

    def enable_heartbeat(
        self,
        *,
        worker_file: str | Path | None = None,
        scheduler_file: str | Path | None = None,
        every: timedelta = DEFAULT_HEARTBEAT_EVERY,
    ) -> None:
        """Make the worker and the scheduler prove they are alive.

        * ``worker_file`` — each **worker process** rewrites it with the
          current UTC time every ``every``, from an asyncio task started
          on the worker's startup event and cancelled on its shutdown
          (:class:`~tempest_fastapi_sdk.tasks.heartbeat.HeartbeatLoop`).
          The beat is local: it goes through no broker and no scheduler,
          so every replica keeps its own file fresh however the broker
          spreads tasks between them. A fresh file proves the process is
          alive and its event loop is not blocked; a task that blocks
          the loop with synchronous work stops the beat.
        * ``scheduler_file`` — the **scheduler** rewrites it once per
          ``every`` from inside TaskIQ's scheduler loop, through the
          ``pre_send`` of a schedule source attached to :attr:`scheduler`
          (:class:`~tempest_fastapi_sdk.tasks.heartbeat.source.HeartbeatScheduleSource`).
          The send is then cancelled, so nothing is published. A fresh
          file proves the loop is ticking — not that the scheduler can
          still publish.

        Both are written atomically (temporary file plus
        :func:`os.replace`, mode ``0644``). A failed write — read-only
        filesystem, missing directory — logs one warning and never stops
        the worker or the scheduler; the stale file is the signal.

        Call this in the module the worker and the scheduler import,
        before binding ``scheduler = tq.scheduler``; ``taskiq scheduler
        myapp.tasks:scheduler`` then picks the source up with no extra
        wiring. Each process only writes the file that belongs to it, so
        configuring both paths in both containers is safe. With
        :meth:`memory` the worker events fire on :meth:`connect`, so the
        worker loop runs in that process too.

        Check the file from the container with
        ``python -m tempest_fastapi_sdk.tasks.heartbeat <file> --max-age
        <seconds>``, using a ``max_age`` of about three times ``every``.

        Args:
            worker_file (str | Path | None): Heartbeat file each worker
                process writes; ``None`` writes none.
            scheduler_file (str | Path | None): Heartbeat file the
                scheduler writes; ``None`` writes none.
            every (timedelta): Heartbeat period. Whole seconds, at least
                one — TaskIQ's interval schedules accept nothing else.

        Raises:
            ValueError: When neither file is given, or ``every`` is not a
                whole number of seconds of at least one.
            RuntimeError: When the heartbeat was already enabled on this
                queue.
        """
        if worker_file is None and scheduler_file is None:
            raise ValueError(
                "enable_heartbeat() needs worker_file, scheduler_file or both",
            )
        seconds = every.total_seconds()
        if seconds < 1 or seconds != int(seconds):
            raise ValueError(
                f"enable_heartbeat(every=...) must be a whole number of seconds "
                f"of at least 1, got {seconds:g}s",
            )
        if self._heartbeat_enabled:
            raise RuntimeError("enable_heartbeat() was already called on this queue")
        if worker_file:
            loop = HeartbeatLoop(HeartbeatWriter(worker_file), seconds)
            self._register_hook("startup", loop.start, "worker")
            self._register_hook("shutdown", loop.stop, "worker")
            self.worker_heartbeat = loop
        if scheduler_file:
            from tempest_fastapi_sdk.tasks.heartbeat.source import (
                HeartbeatScheduleSource,
            )

            source = HeartbeatScheduleSource(
                every=timedelta(seconds=int(seconds)),
                writer=HeartbeatWriter(scheduler_file),
            )
            self._ensure_scheduler().sources.append(source)
        self._heartbeat_enabled = True

    @property
    def scheduler(self) -> TaskiqScheduler:
        """Return the underlying TaskIQ scheduler (for the CLI).

        Lazily built on first access. Point the standalone scheduler
        process at it. The CLI resolves ``module:attr`` with a plain
        ``getattr``, so bind it to a module-level name first —
        ``scheduler = tq.scheduler``, then ``taskiq scheduler
        myapp.tasks:scheduler``.

        Returns:
            TaskiqScheduler: The underlying TaskIQ scheduler, so
            ``scheduler = tq.scheduler`` is typed without an annotation.
        """
        return self._ensure_scheduler().scheduler

    def _ensure_scheduler(self) -> AsyncTaskScheduler:
        """Build (once) and return the internal scheduler manager.

        Returns:
            AsyncTaskScheduler: The scheduler manager bound to this broker.
        """
        if self._scheduler is None:
            from tempest_fastapi_sdk.tasks.scheduler import AsyncTaskScheduler

            self._scheduler = AsyncTaskScheduler(self.broker)
        return self._scheduler

    async def start_scheduler(self) -> asyncio.Task[None]:
        """Start the periodic scheduler loop in this process, unguarded.

        This is the raw loop: it fires every schedule it owns, in every
        process that calls it. With more than one replica that means
        every schedule fires once per replica, and nothing says so —
        prefer ``lifespan(scheduler=True)``, which holds a lease so
        exactly one replica runs the loop.

        Returns:
            asyncio.Task[None]: The scheduler loop task (cancelled by
            :meth:`stop_scheduler` / :meth:`disconnect`).

        Raises:
            RuntimeError: When :meth:`connect` has not been called yet.
        """
        if not self._started:
            raise RuntimeError("TaskQueue.connect() must be called first.")
        scheduler = self._ensure_scheduler()
        await scheduler.connect()
        return await scheduler.run_in_background()

    async def stop_scheduler(self) -> None:
        """Stop the in-process scheduler started by :meth:`start_scheduler`."""
        if self._scheduler is not None and self._scheduler.is_connected:
            await self._scheduler.disconnect()

    def _resolve_scheduler_lock(
        self,
        explicit: SchedulerLock | None,
        *,
        lease_name: str | None,
        lease_ttl_seconds: float,
    ) -> SchedulerLock | None:
        """Pick the lease that guarantees a single scheduler.

        Args:
            explicit (SchedulerLock | None): A lease the caller passed.
            lease_name (str | None): Key to lock, when one is derived.
            lease_ttl_seconds (float): Lease duration, when derived.

        Returns:
            SchedulerLock | None: The lease to use, or ``None`` when the
            broker is in-memory — a single process by construction, so
            there is nothing to elect.

        Raises:
            ValueError: When a lease is required, none was given, and
                none can be derived. Guessing here is what ships the
                N-fold firing this parameter exists to prevent.
        """
        if explicit is not None:
            return explicit
        if type(self.broker).__name__ == "InMemoryBroker":
            return None
        if self._lock_url is not None:
            return RedisSchedulerLock.from_url(
                self._lock_url,
                **({"name": lease_name} if lease_name else {}),
                ttl_seconds=lease_ttl_seconds,
            )
        raise ValueError(
            "lifespan(scheduler=True) needs a lease so only one replica runs "
            "the schedule, and none could be derived from this broker. Pass "
            "scheduler_lock=RedisSchedulerLock.from_url(...), build the queue "
            "with TaskQueue.from_settings(...) or TaskQueue.redis(...), or ask "
            'for scheduler="unlocked" if you accept every replica firing every '
            "schedule.",
        )

    async def _run_scheduler_under_lease(
        self,
        lock: SchedulerLock,
        *,
        poll_seconds: float,
    ) -> None:
        """Run the scheduler loop only while this process holds the lease.

        The replica that takes the lease runs the loop and renews on a
        timer; the others poll and take over when the holder dies or
        stands down. Losing the lease stops the loop before the next
        tick, because the point is that two loops never overlap.

        A lease store that fails is an answer, not the end of this task: the
        replica stands down and asks again on the next poll. Letting the
        error out ended every replica's supervisor in one Redis restart, and
        no schedule ran again until the processes did. Only the first
        failure in a row is logged as a warning.

        Every iteration checks whether this task has been asked to stop,
        instead of trusting the ``CancelledError`` to arrive. A dependency
        can swallow it: on CPython 3.11, ``asyncio.wait_for`` returns the
        result when the inner future completes in the same tick as the
        outer cancel (fixed in 3.12), and ``fakeredis`` waits for every
        reply through it. Measured, the swallowed cancel left this loop
        renewing forever and :meth:`lifespan` waiting on it — the CI job
        that hung for two hours on ``test_scheduler_lease.py``.

        Args:
            lock (SchedulerLock): The lease to hold.
            poll_seconds (float): Interval between renew attempts, and
                between take-over attempts while standing by. Must be
                well under the lease TTL.

        Raises:
            asyncio.CancelledError: When cancelled, after the loop is
                stopped and the lease released.
        """
        loop_task: asyncio.Task[None] | None = None
        failing = False
        current = asyncio.current_task()
        try:
            while True:
                if current is not None and current.cancelling():
                    raise asyncio.CancelledError
                try:
                    loop_task = await self._lease_round(lock, loop_task, poll_seconds)
                    failing = False
                except Exception as error:
                    logger.log(
                        logging.DEBUG if failing else logging.WARNING,
                        "the scheduler lease could not be checked; not scheduling "
                        "here, asking again every %.1fs",
                        poll_seconds,
                        exc_info=safe_exc_info(error),
                    )
                    failing = True
                    await _stand_down(lock, loop_task, poll_seconds)
                    loop_task = None
                await asyncio.sleep(poll_seconds)
        except asyncio.CancelledError:
            if loop_task is not None:
                loop_task.cancel()
            await lock.release()
            raise

    async def _lease_round(
        self,
        lock: SchedulerLock,
        loop_task: asyncio.Task[None] | None,
        timeout: float,
    ) -> asyncio.Task[None] | None:
        """Ask the lease once, and start or stop the loop accordingly.

        The call to the lease is bounded. A renewal that hangs, which is what
        a cut network looks like, would otherwise keep this loop running past
        the TTL, while another replica takes the lease and starts its own.

        A loop that died gives the lease up as well. Renewing it would keep
        every replica from scheduling, this one included.

        Args:
            lock (SchedulerLock): The lease to hold.
            loop_task (asyncio.Task[None] | None): The loop running here.
            timeout (float): Seconds one call to the lease may take.

        Returns:
            asyncio.Task[None] | None: The loop running here from now on.

        Raises:
            TimeoutError: When the lease did not answer in time.
            Exception: Whatever the lease, or starting the loop, raised.
        """
        if loop_task is None:
            async with asyncio.timeout(timeout):
                granted = await lock.acquire()
            if not granted:
                return None
            loop_task = await self.start_scheduler()
            logger.info("scheduler lease acquired; running schedules")
            return loop_task
        if loop_task.done():
            logger.warning(
                "the scheduler loop ended by itself; giving the lease up and "
                "asking for it again",
            )
            await _stand_down(lock, loop_task, timeout)
            return None
        async with asyncio.timeout(timeout):
            renewed = await lock.renew()
        if renewed:
            return loop_task
        logger.warning("scheduler lease lost; stopping the schedule")
        await _stop_loop(loop_task, timeout)
        return None


async def _stop_loop(loop_task: asyncio.Task[None], timeout: float) -> None:
    """Cancel the scheduler loop and wait for it to end.

    Only the loop: the scheduler manager stays connected, because
    disconnecting it shuts down the broker, and the process goes on enqueuing
    on that broker while another replica schedules.

    Args:
        loop_task (asyncio.Task[None]): The loop running here.
        timeout (float): Seconds to wait.
    """
    loop_task.cancel()
    await asyncio.wait({loop_task}, timeout=timeout)


async def _stand_down(
    lock: SchedulerLock,
    loop_task: asyncio.Task[None] | None,
    timeout: float,
) -> None:
    """Stop the loop, then give the lease up, after a failed round.

    In that order: the release goes to the store that has just failed, so it
    can take its whole timeout, and the loop must not run meanwhile.

    Args:
        lock (SchedulerLock): The lease, possibly still held.
        loop_task (asyncio.Task[None] | None): The loop running here.
        timeout (float): Seconds each of the two steps may take.
    """
    if loop_task is not None:
        await _stop_loop(loop_task, timeout)
    try:
        async with asyncio.timeout(timeout):
            await lock.release()
    except Exception as error:
        logger.debug(
            "giving the scheduler lease up failed",
            exc_info=safe_exc_info(error),
        )


def _lease_poll_seconds(lock: SchedulerLock, *, lease_ttl_seconds: float) -> float:
    """Return how often the lease is renewed and asked for.

    A third of the shorter of the two lifetimes: ``lease_ttl_seconds`` and the
    ``ttl_seconds`` of a lease the caller built, which is the one that counts
    in the store. A lease renewed less often than it expires is taken by
    another replica while this one still runs the schedule.

    Args:
        lock (SchedulerLock): The lease. ``ttl_seconds`` is not part of the
            protocol, so one without it, or with one that is not a positive
            number, uses ``lease_ttl_seconds``.
        lease_ttl_seconds (float): What :meth:`TaskQueue.lifespan` received.

    Returns:
        float: Seconds between two rounds.
    """
    own: object = getattr(lock, "ttl_seconds", None)
    if isinstance(own, (int, float)) and own > 0:
        return min(lease_ttl_seconds, own) / 3
    return lease_ttl_seconds / 3
