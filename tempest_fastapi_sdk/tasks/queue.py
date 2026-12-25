"""``TaskQueue`` — a typed facade over TaskIQ (tasks + scheduler).

A **task queue** offloads slow work out of a request handler onto a
worker process, keeping the HTTP response fast. TaskIQ does this well
but its surface is spread across a broker, a scheduler, a schedule
source and ``.kiq()``-style calls. :class:`TaskQueue` folds all of that
into one object with an obvious vocabulary:

* :meth:`task` — mark an async function as runnable in the background.
* :meth:`Task.enqueue` — send a call to the worker (replaces ``.kiq``).
* :meth:`Task.run` — run it inline right here (no broker), for tests.
* :meth:`cron` / :meth:`interval` — run a task on a schedule.

You never import ``taskiq`` in application code: pick the transport with
:meth:`TaskQueue.rabbitmq` / :meth:`redis` / :meth:`memory`. The raw
broker stays at :attr:`broker` for the worker CLI and escape hatches.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import (
    TYPE_CHECKING,
    Any,
    Generic,
    Literal,
    ParamSpec,
    Protocol,
    TypeVar,
    overload,
    runtime_checkable,
)

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin
from tempest_fastapi_sdk.tasks._queue_constructors import _TaskQueueConstructorsMixin
from tempest_fastapi_sdk.tasks._queue_hooks import _TaskQueueHooksMixin
from tempest_fastapi_sdk.tasks._queue_scheduling import (
    _lease_poll_seconds,
    _TaskQueueSchedulingMixin,
)
from tempest_fastapi_sdk.tasks._queue_support import (
    DEFAULT_RESULT_PREFIX as DEFAULT_RESULT_PREFIX,
)
from tempest_fastapi_sdk.tasks._queue_support import (
    DEFAULT_RESULT_SERIALIZER as DEFAULT_RESULT_SERIALIZER,
)
from tempest_fastapi_sdk.tasks._queue_support import (
    DEFAULT_RESULT_TTL_SECONDS as DEFAULT_RESULT_TTL_SECONDS,
)
from tempest_fastapi_sdk.tasks._queue_support import (
    ResultSerializer as ResultSerializer,
)
from tempest_fastapi_sdk.tasks._queue_support import _require_taskiq
from tempest_fastapi_sdk.tasks.by_name import enqueue_by_name
from tempest_fastapi_sdk.tasks.cron import normalize_schedule
from tempest_fastapi_sdk.tasks.heartbeat import HeartbeatLoop
from tempest_fastapi_sdk.tasks.lock import (
    DEFAULT_LOCK_TTL_SECONDS,
    SchedulerLock,
)
from tempest_fastapi_sdk.tasks.observability import make_registered_labels_middleware
from tempest_fastapi_sdk.tasks.undeliverable import install_undeliverable_guard

if TYPE_CHECKING:
    from taskiq import (
        AsyncBroker,
        AsyncTaskiqTask,
    )

    from tempest_fastapi_sdk.tasks.observability import (
        DeadLetterSink,
        RetryPolicy,
    )
    from tempest_fastapi_sdk.tasks.oop import TaskDef
    from tempest_fastapi_sdk.tasks.scheduler import AsyncTaskScheduler

P = ParamSpec("P")
R = TypeVar("R")

LifecycleScope = Literal["worker", "client", "both"]
"""Which process a lifecycle hook runs in.

``"worker"`` is the ``taskiq worker`` process, ``"client"`` is whoever
calls :meth:`TaskQueue.connect` (typically the web application's
lifespan), ``"both"`` is either. ``TaskQueue.memory()`` runs both sides
in one process, so a worker-scoped hook fires there as well.
"""

Hook = Callable[[], Awaitable[None] | None]
"""A lifecycle callback taking no arguments. Sync or async."""

HookT = TypeVar("HookT", bound=Hook)
"""The concrete callback type, so a hook decorator hands it back unchanged."""


@runtime_checkable
class LifecycleResource(Protocol):
    """Anything the queue can open on startup and close on shutdown.

    :class:`~tempest_fastapi_sdk.db.AsyncDatabaseManager`,
    :class:`~tempest_fastapi_sdk.queue.MessageBroker` and
    :class:`~tempest_fastapi_sdk.storage.AsyncS3Client` all satisfy
    it, which is what makes ``resources=[db, broker]`` work without the
    SDK naming any of them.
    """

    async def connect(self) -> None:
        """Open the resource."""
        ...

    async def disconnect(self) -> None:
        """Close the resource."""
        ...


class TaskIQSettingsLike(Protocol):
    """The two settings fields :meth:`TaskQueue.from_settings` reads.

    Typed as a protocol rather than as
    :class:`~tempest_fastapi_sdk.settings.TaskIQSettings` so a service
    composing its own ``Settings`` from the mixins passes without an
    import cycle, and so a test can hand over a plain object.

    Every member is a read-only ``@property``. A bare annotation in a
    ``Protocol`` declares a *settable* attribute, and
    :class:`~tempest_fastapi_sdk.settings.BaseAppSettings` is
    ``frozen=True`` — so mypy rejected the very ``Settings`` the mixins
    build (``expected settable variable, got read-only attribute``) and
    the documented ``TaskQueue.from_settings(Settings())`` needed a
    ``type: ignore``. A property accepts both the frozen settings and a
    plain object with ordinary attributes.

    Attributes:
        TASKIQ_BROKER_URL (str): Broker URL. Empty selects the
            in-memory broker, which is the shape a test suite and a dev
            box without Redis actually run in.
        TASKIQ_RESULT_BACKEND_URL (str | None): Where task results go.
            ``None`` means "same place as the broker" when the broker
            can store results, and "nowhere" when it cannot.
        TASKIQ_STORE_RESULTS (bool): Whether results are stored at all.
            ``False`` leaves TaskIQ's ``DummyResultBackend`` in place on
            both transports, which is the shape of a cron-only service:
            no caller is waiting on a return value, so every stored
            result is pure cost.
        TASKIQ_RESULT_TTL_SECONDS (int): Seconds a stored result
            survives; ``0`` keeps results forever.
    """

    @property
    def TASKIQ_BROKER_URL(self) -> str:  # noqa: N802
        """Return the broker URL."""
        ...

    @property
    def TASKIQ_RESULT_BACKEND_URL(self) -> str | None:  # noqa: N802
        """Return where task results go."""
        ...

    @property
    def TASKIQ_STORE_RESULTS(self) -> bool:  # noqa: N802
        """Return whether results are stored at all."""
        ...

    @property
    def TASKIQ_RESULT_TTL_SECONDS(self) -> int:  # noqa: N802
        """Return the seconds a stored result survives."""
        ...


class Task(Generic[P, R]):
    """A background-runnable function — the result of :meth:`TaskQueue.task`.

    Wraps a TaskIQ task so the two things you actually do read clearly
    and stay typed against the original signature:

    * ``await my_task.enqueue(...)`` — hand the call to a worker and
      return immediately (the worker runs it out-of-process).
    * ``await my_task.run(...)`` — run the body right here, in-process,
      returning its real value. Handy in tests and for reuse from other
      tasks.

    Attributes:
        taskiq_task (Any): The underlying TaskIQ decorated task — the
            escape hatch for ``.schedule_by_cron`` and friends.
    """

    def __init__(
        self,
        taskiq_task: Any,
        func: Callable[P, Awaitable[R]],
    ) -> None:
        """Wrap a TaskIQ decorated task.

        Args:
            taskiq_task (Any): The object returned by ``broker.task(...)``.
            func (Callable[P, Awaitable[R]]): The original async function,
                kept for :meth:`run` and to preserve the typed signature.
        """
        self.taskiq_task: Any = taskiq_task
        self._func: Callable[P, Awaitable[R]] = func

    async def enqueue(self, *args: P.args, **kwargs: P.kwargs) -> AsyncTaskiqTask[R]:
        """Send this call to a worker and return without waiting for it.

        Args:
            *args (P.args): Positional arguments for the task.
            **kwargs (P.kwargs): Keyword arguments for the task.

        Returns:
            AsyncTaskiqTask[R]: The TaskIQ task handle, typed by the wrapped
            function's return value. ``await handle.wait_result()`` blocks
            for a ``TaskiqResult[R]`` when a result backend is wired.
        """
        handle: AsyncTaskiqTask[R] = await self.taskiq_task.kiq(*args, **kwargs)
        return handle

    async def run(self, *args: P.args, **kwargs: P.kwargs) -> R:
        """Run the task body inline (no broker) and return its value.

        Args:
            *args (P.args): Positional arguments for the task.
            **kwargs (P.kwargs): Keyword arguments for the task.

        Returns:
            R: Whatever the wrapped function returns.
        """
        return await self._func(*args, **kwargs)

    @property
    def task_name(self) -> str:
        """Return the registered task name.

        Returns:
            str: TaskIQ's ``module:function`` name (or the override).
        """
        return str(self.taskiq_task.task_name)


class TaskQueue(
    _TaskQueueConstructorsMixin,
    _TaskQueueSchedulingMixin,
    _TaskQueueHooksMixin,
    LifespanDependencyMixin["TaskQueue"],
):
    """Typed facade over a TaskIQ broker plus its periodic scheduler.

    Declare tasks with :meth:`task`, enqueue them with
    :meth:`Task.enqueue`, and schedule periodic ones with :meth:`cron` /
    :meth:`interval` — all on one object::

        from tempest_fastapi_sdk.tasks import TaskQueue

        tq = TaskQueue.rabbitmq("amqp://guest:guest@localhost:5672/")

        @tq.task
        async def send_welcome(to: str, name: str) -> None:
            await email.send(to, "Welcome", f"Hi {name}")

        @tq.cron("0 9 * * MON-FRI", cron_offset="-03:00")
        async def daily_digest() -> None:
            ...

        # FastAPI lifespan
        await tq.connect()
        await tq.start_scheduler()          # dev / single-process only
        ...
        await tq.stop_scheduler()
        await tq.disconnect()

        # from a request handler
        await send_welcome.enqueue(to=user.email, name=user.name)

    In production run the worker (and one scheduler) as separate
    processes. The TaskIQ CLI resolves ``module:attr`` with a plain
    ``getattr``, so bind :attr:`broker` / :attr:`scheduler` to names of
    their own — ``myapp.tasks:tq.broker`` raises ``AttributeError:
    module 'myapp.tasks' has no attribute 'tq.broker'``::

        # myapp/tasks.py
        broker = tq.broker
        scheduler = tq.scheduler

        # shell
        taskiq worker    myapp.tasks:broker
        taskiq scheduler myapp.tasks:scheduler

    Attributes:
        broker (AsyncBroker): The underlying TaskIQ broker (for the
            worker CLI and escape hatches).
    """

    def __init__(
        self,
        broker: AsyncBroker,
        *,
        resources: Sequence[LifecycleResource] = (),
        lock_url: str | None = None,
    ) -> None:
        """Wrap an already-constructed TaskIQ broker.

        Prefer :meth:`from_settings`, or :meth:`rabbitmq` / :meth:`redis`
        / :meth:`memory`; use this to inject a custom or pre-configured
        broker.

        Args:
            broker (AsyncBroker): A TaskIQ broker instance.
            resources (Sequence[LifecycleResource]): Resources the
                worker opens on startup and closes on shutdown, in
                order — see :meth:`use`.
            lock_url (str | None): Redis URL the scheduler lease is
                derived from when :meth:`lifespan` is asked for a
                scheduler. The transport constructors set this for you;
                pass it when you build the broker yourself, or pass
                ``scheduler_lock=`` to ``lifespan`` instead.
        """
        _require_taskiq()
        self.broker: AsyncBroker = broker
        self._started: bool = False
        self._scheduler: AsyncTaskScheduler | None = None
        self._lock_url: str | None = lock_url
        self._heartbeat_enabled: bool = False
        self.worker_heartbeat: HeartbeatLoop | None = None
        labels_middleware = make_registered_labels_middleware()
        labels_middleware.set_broker(broker)
        broker.middlewares.insert(0, labels_middleware)
        self._dead_letter_sinks: list[DeadLetterSink] = []
        install_undeliverable_guard(broker, self._dead_letter_sinks)
        if resources:
            self.use(*resources)

    # ------------------------------------------------------------------
    # Task registration
    # ------------------------------------------------------------------

    @overload
    def task(
        self,
        func: Callable[P, Awaitable[R]],
        *,
        name: str | None = None,
        retry: RetryPolicy | None = None,
        schedule: list[dict[str, Any]] | None = None,
        **options: Any,
    ) -> Task[P, R]: ...

    @overload
    def task(
        self,
        func: None = None,
        *,
        name: str | None = None,
        retry: RetryPolicy | None = None,
        schedule: list[dict[str, Any]] | None = None,
        **options: Any,
    ) -> Callable[[Callable[P, Awaitable[R]]], Task[P, R]]: ...

    def task(
        self,
        func: Callable[P, Awaitable[R]] | None = None,
        *,
        name: str | None = None,
        retry: RetryPolicy | None = None,
        schedule: list[dict[str, Any]] | None = None,
        **options: Any,
    ) -> Task[P, R] | Callable[[Callable[P, Awaitable[R]]], Task[P, R]]:
        """Register an async function as a background task.

        Usable bare or with options::

            @tq.task
            async def a() -> None: ...

            @tq.task(name="reports:nightly", retry=RetryPolicy(max_retries=5))
            async def b() -> None: ...

        Args:
            func (Callable[P, Awaitable[R]] | None): The function, when
                used as a bare ``@tq.task``. ``None`` when called with
                arguments (``@tq.task(...)``).
            name (str | None): Override the auto-generated
                ``module:function`` task name.
            retry (RetryPolicy | None): Per-task retry configuration; its
                labels are merged into ``options``. Needs
                :meth:`enable_retries` to have installed the retry middleware.
            schedule (list[dict[str, Any]] | None): A raw TaskIQ schedule
                spec, for the triggers :meth:`cron` and :meth:`interval`
                do not cover (``time``, or several triggers on one task).
                Any ``cron_offset`` it carries is normalized, which is
                why this is a named parameter rather than a key read out
                of ``options``.
            **options (Any): Extra TaskIQ labels / options forwarded to
                ``broker.task``.

        Returns:
            Task[P, R] | Callable[[Callable[P, Awaitable[R]]], Task[P, R]]:
            A :class:`Task` (bare form) or a decorator returning one. Both
            forms are overloaded so the decorated name keeps the wrapped
            function's parameters and return type — ``Any`` here made
            ``mypy --strict`` reject ``@tq.task(...)`` as an untyped
            decorator (``disallow_untyped_decorators``).

        Raises:
            ValueError: When an entry's ``cron`` is not an expression
                :func:`~tempest_fastapi_sdk.tasks.validate_cron` accepts, or
                its ``cron_offset`` is a string that is neither a
                ``"±HH:MM"`` offset nor a resolvable time zone key.
        """
        if retry is not None:
            options = {**retry.as_labels(), **options}
        if schedule is not None:
            options = {**options, "schedule": normalize_schedule(schedule)}

        def wrap(fn: Callable[P, Awaitable[R]]) -> Task[P, R]:
            decorator = self.broker.task(task_name=name, **options)
            return Task(decorator(fn), fn)

        if func is not None:
            return wrap(func)
        return wrap

    async def enqueue_by_name(
        self, name: str, *args: Any, **kwargs: Any
    ) -> AsyncTaskiqTask[Any]:
        """Send a call to the task registered under ``name``, without importing it.

        The API process enqueues work the worker owns: importing the task
        module there would pull the task's whole dependency graph (and its
        import-time side effects) into every request process, and couple
        the two. Sending by name keeps the API to a string — a
        ``*_TASK_NAME`` constant next to the task — and the worker
        resolves it.

        Every :class:`TaskQueue` installs, first in its broker, the
        middleware from
        :func:`~tempest_fastapi_sdk.tasks.observability.make_registered_labels_middleware`,
        so the labels the task was registered with (retry policy,
        ``timeout``, ``ack_type``) still apply to a call sent this way.
        Nothing checks ``name`` on the sending side, because that process
        does not know the tasks: over Redis or RabbitMQ an unknown name is
        logged by the worker as ``task "..." is not found`` and dropped.
        The in-memory broker is its own worker, so there it raises
        ``taskiq.exceptions.SendTaskError`` right away.

        Args:
            name (str): The registered task name — the ``name=`` given to
                :meth:`task` / :meth:`cron` / :meth:`interval`, or TaskIQ's
                ``module:function`` default.
            *args (Any): Positional arguments for the task.
            **kwargs (Any): Keyword arguments for the task.

        Returns:
            AsyncTaskiqTask[Any]: The TaskIQ task handle; untyped, since the
            sender never sees the task's signature.

        Raises:
            taskiq.exceptions.SendTaskError: When the broker refuses the
                message — with the in-memory broker, for a name no task is
                registered under.
        """
        handle: AsyncTaskiqTask[Any] = await enqueue_by_name(
            self.broker, name, *args, **kwargs
        )
        return handle

    def register[TaskReturnT](
        self, definition: TaskDef[TaskReturnT]
    ) -> Task[Any, TaskReturnT] | dict[str, Task[Any, Any]]:
        """Register a class-based :class:`~tempest_fastapi_sdk.tasks.TaskDef`.

        Reads the definition's task bindings (constructor form or grouped
        ``@task_method`` methods) and registers each with the broker.

        A binding's ``retry`` is rendered into labels here, exactly as
        :meth:`task` does — TaskIQ's middleware reads
        ``retry_on_error`` / ``max_retries``, so a ``RetryPolicy``
        forwarded as a label would be ignored and the task would never
        retry, silently.

        Args:
            definition (TaskDef[TaskReturnT]): The task-definition instance.

        Returns:
            Task[Any, TaskReturnT] | dict[str, Task[Any, Any]]: A single
            :class:`Task` for the constructor form, or a ``dict`` keyed by
            method name for the grouped form.

        Notes:
            TaskIQ needs a plain function with a settable ``__name__``,
            and a bound method has neither, so the method is wrapped.
            Deliberately without ``functools.wraps``: that would make
            ``inspect.signature`` follow ``__wrapped__`` back to a
            signature including ``self``.
        """
        grouped = definition.is_grouped
        wrapped: dict[str, Task[Any, Any]] = {}
        for binding in definition.task_bindings():
            bound = binding.func

            async def _entry(*args: Any, _call: Any = bound, **kwargs: Any) -> Any:
                return await _call(*args, **kwargs)

            _entry.__name__ = binding.key
            _entry.__qualname__ = f"{type(definition).__name__}.{binding.key}"
            options: dict[str, Any] = binding.options
            if binding.retry is not None:
                options = {**binding.retry.as_labels(), **options}
            decorator = self.broker.task(task_name=binding.name, **options)
            wrapped[binding.key] = Task(decorator(_entry), bound)
        if grouped:
            return wrapped
        return wrapped["run"]

    def cron(
        self,
        expr: str,
        *,
        cron_offset: str | timedelta | None = None,
        name: str | None = None,
        **options: Any,
    ) -> Callable[[Callable[P, Awaitable[R]]], Task[P, R]]:
        """Register a task to run on a cron schedule.

        For readable schedules without hand-writing cron syntax, pass a
        :class:`tempest_fastapi_sdk.tasks.CronEnum` member or a builder result
        (:func:`~tempest_fastapi_sdk.tasks.daily`,
        :func:`~tempest_fastapi_sdk.tasks.weekdays`, …) as ``expr``, and a
        :class:`~tempest_fastapi_sdk.tasks.CronOffsetEnum` member as
        ``cron_offset``.

        Args:
            expr (str): A cron expression (``"*/5 * * * *"`` = every five
                minutes), a :class:`CronEnum` member, or a builder result.
            cron_offset (str | timedelta | None): Timezone offset applied
                to ``expr`` — ``"-03:00"``, a :class:`CronOffsetEnum` member,
                or a :class:`~datetime.timedelta`.
            name (str | None): Override the task name.
            **options (Any): Extra TaskIQ labels forwarded to the task.

        Returns:
            Callable[[Callable[P, Awaitable[R]]], Task[P, R]]: A decorator
            returning the wrapped :class:`Task`.

        Raises:
            ValueError: When ``expr`` is not an expression
                :func:`~tempest_fastapi_sdk.tasks.validate_cron` accepts, or
                ``cron_offset`` is a string that is neither a ``"±HH:MM"``
                offset nor a resolvable time zone key.
        """
        from tempest_fastapi_sdk.core import BaseStrEnum

        expr_str: str = expr.value if isinstance(expr, BaseStrEnum) else expr
        entry: dict[str, Any] = {"cron": expr_str}
        if cron_offset is not None:
            entry["cron_offset"] = cron_offset
        schedule: list[dict[str, Any]] = normalize_schedule([entry])

        def wrap(fn: Callable[P, Awaitable[R]]) -> Task[P, R]:
            decorator = self.broker.task(task_name=name, schedule=schedule, **options)
            return Task(decorator(fn), fn)

        return wrap

    def interval(
        self,
        seconds: float | timedelta,
        *,
        name: str | None = None,
        **options: Any,
    ) -> Callable[[Callable[P, Awaitable[R]]], Task[P, R]]:
        """Register a task to run every ``seconds``.

        Args:
            seconds (float | timedelta): Interval between runs. A number
                is coerced to seconds.
            name (str | None): Override the task name.
            **options (Any): Extra TaskIQ labels forwarded to the task.

        Returns:
            Callable[[Callable[P, Awaitable[R]]], Task[P, R]]: A decorator
            returning the wrapped :class:`Task`.
        """
        delta: timedelta = (
            seconds if isinstance(seconds, timedelta) else timedelta(seconds=seconds)
        )
        schedule: list[dict[str, Any]] = [{"interval": delta}]

        def wrap(fn: Callable[P, Awaitable[R]]) -> Task[P, R]:
            decorator = self.broker.task(task_name=name, schedule=schedule, **options)
            return Task(decorator(fn), fn)

        return wrap

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Start the broker so tasks can be enqueued and processed.

        Idempotent — extra calls are no-ops while the broker is alive.
        """
        if self._started:
            return
        await self.broker.startup()
        self._started = True

    async def disconnect(self) -> None:
        """Stop the scheduler (if running) and shut the broker down."""
        if not self._started:
            return
        if self._scheduler is not None and self._scheduler.is_connected:
            await self._scheduler.disconnect()
        await self.broker.shutdown()
        self._started = False

    @asynccontextmanager
    async def lifespan(
        self,
        *,
        scheduler: bool | Literal["unlocked"] = False,
        scheduler_lock: SchedulerLock | None = None,
        lease_name: str | None = None,
        lease_ttl_seconds: float = DEFAULT_LOCK_TTL_SECONDS,
    ) -> AsyncGenerator[TaskQueue, None]:
        """Connect on entry, disconnect on exit — and optionally schedule.

        Plugs into FastAPI, removing the second process from a small
        deployment. :attr:`lifespan_dependency` opens the broker only; to
        also schedule, wrap this in a lifespan dependency of your own::

            from collections.abc import AsyncIterator

            from fastapi import Depends, FastAPI

            tq = TaskQueue.from_settings(settings)

            async def task_queue() -> AsyncIterator[TaskQueue]:
                '''Open the queue and run periodic tasks in-process.'''
                async with tq.lifespan(scheduler=True) as queue:
                    yield queue

            app = FastAPI(dependencies=[Depends(task_queue, scope="lifespan")])

        Args:
            scheduler (bool | Literal["unlocked"]): Whether to run the
                periodic scheduler here. ``False`` (default) keeps the
                pre-v0.282.0 behavior — broker only. ``True`` runs it
                behind a lease, so scaling the API to N replicas still
                fires each schedule once. ``"unlocked"`` runs it in
                every replica, which is a choice and not a default: a
                sweep that expires charges would expire them N times,
                and nothing raises.
            scheduler_lock (SchedulerLock | None): The lease to use.
                ``None`` derives a
                :class:`~tempest_fastapi_sdk.tasks.RedisSchedulerLock`
                from the broker's Redis URL, and needs none at all for
                the in-memory broker, which is one process by
                construction.
            lease_name (str | None): Redis key for the derived lease.
                Two services sharing one Redis instance need different
                names, or only one of them ever schedules.
            lease_ttl_seconds (float): How long the derived lease
                survives unrenewed. Renewals run at a third of it, or of
                the ``ttl_seconds`` of your ``scheduler_lock`` when that
                is shorter.

        Yields:
            TaskQueue: This connected facade.

        Raises:
            ValueError: When ``scheduler=True`` and no lease could be
                found or derived — see :meth:`_resolve_scheduler_lock`.
        """
        lock: SchedulerLock | None = None
        if scheduler is True:
            lock = self._resolve_scheduler_lock(
                scheduler_lock,
                lease_name=lease_name,
                lease_ttl_seconds=lease_ttl_seconds,
            )
        await self.connect()
        supervisor: asyncio.Task[None] | None = None
        try:
            if scheduler is not False:
                if lock is None:
                    await self.start_scheduler()
                else:
                    supervisor = asyncio.create_task(
                        self._run_scheduler_under_lease(
                            lock,
                            poll_seconds=_lease_poll_seconds(
                                lock, lease_ttl_seconds=lease_ttl_seconds
                            ),
                        ),
                    )
            yield self
        finally:
            try:
                if supervisor is not None:
                    await _stop_supervisor(supervisor)
            finally:
                await self.disconnect()

    @property
    def is_connected(self) -> bool:
        """Return ``True`` once :meth:`connect` has succeeded.

        Returns:
            bool: ``True`` while the broker is started.
        """
        return self._started

    async def health_check(self) -> bool:
        """Return ``True`` while the broker is started.

        Returns:
            bool: ``True`` while the broker is started.
        """
        return self._started


async def _stop_supervisor(supervisor: asyncio.Task[None]) -> None:
    """Cancel the lease supervisor and wait for it to stand down.

    The supervisor's own ``CancelledError`` is expected and absorbed. A
    cancel aimed at the task running this — a shutdown with a deadline,
    an ``asyncio.wait_for`` around the lifespan exit — is not: absorbing
    it with a blanket ``suppress(CancelledError)`` made the exit report
    success after the caller had given up on it.

    Args:
        supervisor (asyncio.Task[None]): The task running
            ``_run_scheduler_under_lease``.

    Raises:
        asyncio.CancelledError: When the caller itself was cancelled.
    """
    supervisor.cancel()
    try:
        await supervisor
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and current.cancelling():
            raise


__all__: list[str] = [
    "Hook",
    "LifecycleResource",
    "LifecycleScope",
    "ResultSerializer",
    "Task",
    "TaskQueue",
]
