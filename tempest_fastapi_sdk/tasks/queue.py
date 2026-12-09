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
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Final,
    Generic,
    Literal,
    ParamSpec,
    Protocol,
    TypeVar,
    overload,
    runtime_checkable,
)

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin
from tempest_fastapi_sdk.settings import TaskIQSettings
from tempest_fastapi_sdk.tasks.cron import (
    normalize_schedule,
)
from tempest_fastapi_sdk.tasks.heartbeat import (
    DEFAULT_HEARTBEAT_EVERY,
    HeartbeatLoop,
    HeartbeatWriter,
)
from tempest_fastapi_sdk.tasks.lock import (
    DEFAULT_LOCK_TTL_SECONDS,
    RedisSchedulerLock,
    SchedulerLock,
)
from tempest_fastapi_sdk.tasks.observability import (
    make_dead_letter_middleware,
    make_registered_labels_middleware,
)
from tempest_fastapi_sdk.tasks.undeliverable import install_undeliverable_guard

DEFAULT_RESULT_TTL_SECONDS: Final[int] = 86_400
"""How long a stored task result lives, in seconds.

Ported from Celery's ``result_expires``, whose default is
``timedelta(days=1)`` — read from ``celery.app.defaults.NAMESPACES``
on celery 5.6.3, not from memory.

``taskiq_redis`` itself defaults to **no** expiry
(``result_ex_time=None``, ``result_px_time=None``, ``keep_results=True``),
so every execution used to leave a permanent key. Measured against Redis
8.2.9: a result for a task returning ``None`` occupies 144 bytes with
``TTL -1``, and a once-a-minute cron writes 1440 of them a day. On a
shared Redis running ``allkeys-lru`` that growth evicts the keys of
whoever is using Redis to work — a rate limit, an idempotency marker, the
scheduler lease — while the service paying for it may never read a result
at all.

Pass ``0`` to restore the unbounded behaviour deliberately.
"""

DEFAULT_RESULT_PREFIX: Final[str] = "tempest:results"
"""Key prefix for stored task results.

``RedisAsyncResultBackend._task_name`` writes the bare task id when no
prefix is given, which made results the only keys this SDK writes without
a namespace — ``tasks/lock.py``, ``sessions/store.py``, ``queue/dedup.py``
and the response cache all carry one. Without a prefix a shared Redis
cannot even be swept for these keys, so the manual cleanup is unavailable
too.

Pass ``""`` to restore the bare task id.
"""

ResultSerializer = Literal["json", "pickle"]
"""How stored task results are encoded in Redis.

``"json"`` (the default) stores data only. ``"pickle"`` is what
``taskiq_redis`` uses on its own, and reading a pickled value runs whatever
code the stored bytes name: anyone able to write the result keys (a
co-tenant on a shared Redis, a leaked credential) gets code execution in the
process that reads the result. It stays available as an explicit opt-in for
a Redis nobody else can write.
"""

DEFAULT_RESULT_SERIALIZER: Final[ResultSerializer] = "json"
"""The result encoding used unless ``result_serializer=`` says otherwise."""


def _redis_result_backend(
    url: str,
    *,
    result_ttl_seconds: int,
    result_prefix: str,
    missing_extra_hint: str,
    result_serializer: ResultSerializer = DEFAULT_RESULT_SERIALIZER,
) -> AsyncResultBackend[Any]:
    """Build a Redis result backend with a bounded footprint.

    The values are encoded with taskiq's ``JSONSerializer`` unless
    ``result_serializer="pickle"`` asks for ``PickleSerializer``. taskiq
    turns the result into JSON-compatible data (``model_dump(mode="json")``)
    before either serializer sees it, so the value a reader gets back is the
    same under both; what changes is that decoding JSON cannot run code.

    Args:
        url (str): Redis URL the results are written to.
        result_ttl_seconds (int): Seconds a result survives; ``0`` means
            no expiry.
        result_prefix (str): Namespace for the keys; ``""`` means the
            bare task id.
        missing_extra_hint (str): The message to raise when
            ``taskiq_redis`` is absent, phrased for the caller's entry
            point.
        result_serializer (ResultSerializer): ``"json"`` (default) or the
            explicit ``"pickle"`` opt-in.

    Returns:
        AsyncResultBackend[Any]: A ``taskiq_redis.RedisAsyncResultBackend``.
        ``Any`` stays in the result type because the backend stores the
        return value of whichever task wrote it.

    Raises:
        ImportError: When ``taskiq_redis`` is not installed.
        ValueError: When ``result_serializer`` is neither ``"json"`` nor
            ``"pickle"``.
    """
    try:
        from taskiq_redis import RedisAsyncResultBackend
    except ImportError as exc:
        raise ImportError(missing_extra_hint) from exc
    from taskiq.abc.serializer import TaskiqSerializer
    from taskiq.serializers import JSONSerializer, PickleSerializer

    serializer: TaskiqSerializer
    if result_serializer == "json":
        serializer = JSONSerializer()
    elif result_serializer == "pickle":
        serializer = PickleSerializer()
    else:
        raise ValueError(
            f"result_serializer must be 'json' or 'pickle', got {result_serializer!r}"
        )
    backend: AsyncResultBackend[Any] = RedisAsyncResultBackend(
        url,
        result_ex_time=result_ttl_seconds or None,
        prefix_str=result_prefix or None,
        serializer=serializer,
    )
    return backend


if TYPE_CHECKING:
    from taskiq import (
        AsyncBroker,
        AsyncResultBackend,
        AsyncTaskiqTask,
        TaskiqScheduler,
    )

    from tempest_fastapi_sdk.tasks.observability import (
        DeadLetterSink,
        RetryPolicy,
        TaskMetrics,
    )
    from tempest_fastapi_sdk.tasks.oop import TaskDef
    from tempest_fastapi_sdk.tasks.scheduler import AsyncTaskScheduler

logger = logging.getLogger("tempest_fastapi_sdk.tasks")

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
    :class:`~tempest_fastapi_sdk.storage.AsyncMinIOClient` all satisfy
    it, which is what makes ``resources=[db, broker]`` work without the
    SDK naming any of them.
    """

    async def connect(self) -> None:
        """Open the resource."""
        ...

    async def disconnect(self) -> None:
        """Close the resource."""
        ...


class _ResourceHook:
    """A lifecycle hook that looks the resource's method up when it fires.

    :meth:`TaskQueue.use` runs at import time, typically in the module
    that builds the queue. Registering ``resource.connect`` there would
    capture the bound method of that moment, so a test that later patches
    ``MessageBroker.connect`` on the class (or ``broker.connect`` on the
    instance) would be ignored and the real method would still open
    RabbitMQ. Resolving ``getattr(resource, name)`` on every call makes
    such a patch apply, as it does for any other call site.

    Attributes:
        resource (LifecycleResource): The resource the hook opens or
            closes.
        name (Literal["connect", "disconnect"]): The method to call.
    """

    def __init__(
        self,
        resource: LifecycleResource,
        name: Literal["connect", "disconnect"],
    ) -> None:
        """Hold the resource and the method name.

        Args:
            resource (LifecycleResource): The resource.
            name (Literal["connect", "disconnect"]): The method to call.
        """
        self.resource: LifecycleResource = resource
        self.name: Literal["connect", "disconnect"] = name

    def __call__(self) -> Awaitable[None] | None:
        """Call the resource's method as it is defined right now.

        Returns:
            Awaitable[None] | None: Whatever the method returns, for the
            caller to await.
        """
        method: Callable[[], Awaitable[None] | None] = getattr(
            self.resource,
            self.name,
        )
        return method()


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


def _require_taskiq() -> Any:
    """Import ``taskiq`` or raise a helpful error.

    Returns:
        Any: The ``taskiq`` module.

    Raises:
        ImportError: When the ``[tasks]`` extra is not installed.
    """
    try:
        import taskiq
    except ImportError as exc:
        raise ImportError(
            "Background tasks require the optional [tasks] extra. "
            "Install with: pip install tempest-fastapi-sdk[tasks]",
        ) from exc
    return taskiq


_TRANSPORT_EXTRAS: dict[str, tuple[str, str, str, str]] = {
    "amqp": ("RabbitMQ", "[tasks]", "Redis Streams", "redis://localhost:6379/0"),
    "redis": (
        "Redis Streams",
        "[tasks-redis]",
        "RabbitMQ",
        "amqp://guest:guest@localhost:5672/",
    ),
}
"""Per scheme family: transport, its extra, the other transport and its URL shape."""


def _missing_transport_extra(url: str, exc: ImportError, *, transport: str) -> str:
    """Explain a missing transport extra in terms of the URL that selected it.

    Args:
        url (str): The ``TASKIQ_BROKER_URL`` value that was read.
        exc (ImportError): The error the transport constructor raised.
        transport (str): ``"amqp"`` or ``"redis"`` — the scheme family.

    Returns:
        str: A message naming the setting, its masked value, the extra
        that transport needs and the URL shape of the other transport.
    """
    from tempest_fastapi_sdk.utils._url import mask_url_password

    name, extra, other, other_url = _TRANSPORT_EXTRAS[transport]
    return (
        f"TASKIQ_BROKER_URL is {mask_url_password(url)!r}, which selects "
        f"{name}, and {name} needs the {extra} extra "
        f"(pip install tempest-fastapi-sdk{extra}). For {other}, set "
        f"TASKIQ_BROKER_URL={other_url} instead; leave it empty for the "
        f"in-memory broker. Underlying error: {exc}"
    )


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


class TaskQueue(LifespanDependencyMixin["TaskQueue"]):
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
    # Transport constructors
    # ------------------------------------------------------------------

    @classmethod
    def rabbitmq(
        cls,
        url: str,
        *,
        resources: Sequence[LifecycleResource] = (),
        **options: Any,
    ) -> TaskQueue:
        """Build a RabbitMQ-backed task queue (``[tasks]`` extra).

        Args:
            url (str): AMQP URL.
            resources (Sequence[LifecycleResource]): Resources the
                worker opens on startup and closes on shutdown — see
                :meth:`use`.
            **options (Any): Extra keyword arguments forwarded to
                ``taskiq_aio_pika.AioPikaBroker``.

        Returns:
            TaskQueue: A facade around an ``AioPikaBroker``.

        Raises:
            ImportError: When the ``[tasks]`` extra is not installed, so
                ``taskiq_aio_pika`` is unavailable.
        """
        _require_taskiq()
        try:
            from taskiq_aio_pika import AioPikaBroker
        except ImportError as exc:
            raise ImportError(
                "RabbitMQ tasks require the optional [tasks] extra. "
                "Install with: pip install tempest-fastapi-sdk[tasks]",
            ) from exc
        return cls(AioPikaBroker(url, **options), resources=resources)

    @classmethod
    def redis(
        cls,
        url: str,
        *,
        results: bool | str = True,
        result_ttl_seconds: int = DEFAULT_RESULT_TTL_SECONDS,
        result_prefix: str = DEFAULT_RESULT_PREFIX,
        result_serializer: ResultSerializer = DEFAULT_RESULT_SERIALIZER,
        resources: Sequence[LifecycleResource] = (),
        **options: Any,
    ) -> TaskQueue:
        """Build a Redis-backed task queue (``[tasks-redis]`` extra).

        Args:
            url (str): Redis URL.
            results (bool | str): Where task results are stored.
                ``True`` (default) uses ``url``; a string uses that URL
                instead; ``False`` stores nothing, which leaves TaskIQ's
                ``DummyResultBackend`` in place and makes reading a
                result impossible. Until v0.282.0 there was no result
                backend at all and no way to ask for one, so every
                service rebuilt the broker by hand to get ``.kiq`` +
                result to work.
            result_ttl_seconds (int): Seconds a stored result survives.
                Defaults to :data:`DEFAULT_RESULT_TTL_SECONDS`; ``0``
                keeps results forever, which is what ``taskiq_redis``
                does on its own.
            result_prefix (str): Namespace for the result keys. Defaults
                to :data:`DEFAULT_RESULT_PREFIX`; ``""`` writes the bare
                task id.
            result_serializer (ResultSerializer): How results are encoded.
                ``"json"`` (default) stores data only; ``"pickle"`` is the
                explicit opt-in to ``taskiq_redis``'s own default, which
                runs code named by the stored bytes when a result is read —
                only for a Redis nobody else can write. Until 0.334.1 results
                were always pickled.
            resources (Sequence[LifecycleResource]): Resources the
                worker opens on startup and closes on shutdown — see
                :meth:`use`.
            **options (Any): Extra keyword arguments forwarded to
                ``taskiq_redis.RedisStreamBroker``. Result-backend
                arguments do **not** belong here: ``RedisStreamBroker``
                absorbs unknown keys into its connection kwargs, so
                ``result_ex_time=3600`` is accepted at construction, the
                backend keeps its default, and the connection raises
                ``TypeError`` later inside ``connect()``. That is why the
                two knobs above are named parameters.

        Returns:
            TaskQueue: A facade around a Redis stream broker, carrying
            the URL its scheduler lease can be derived from — see
            :meth:`lifespan`.

        Raises:
            ImportError: When ``taskiq_redis`` is not installed.
        """
        _require_taskiq()
        hint: str = (
            "Redis tasks require the optional [tasks-redis] extra. "
            "Install with: pip install tempest-fastapi-sdk[tasks-redis]"
        )
        try:
            from taskiq_redis import RedisStreamBroker
        except ImportError as exc:
            raise ImportError(hint) from exc
        broker: AsyncBroker = RedisStreamBroker(url, **options)
        result_url: str | None = (
            url if results is True else (results if isinstance(results, str) else None)
        )
        if result_url is not None:
            broker = broker.with_result_backend(
                _redis_result_backend(
                    result_url,
                    result_ttl_seconds=result_ttl_seconds,
                    result_prefix=result_prefix,
                    missing_extra_hint=hint,
                    result_serializer=result_serializer,
                ),
            )
        return cls(broker, resources=resources, lock_url=url)

    @staticmethod
    def _result_ttl(
        settings: TaskIQSettingsLike,
        override: int | None,
    ) -> int:
        """Return the result TTL, preferring the explicit override.

        Read inside the transport branches rather than before them, so a
        broker URL with an unsupported scheme still raises the
        ``ValueError`` that names it — reading a settings field first
        would answer a typo in a deployed variable with an
        ``AttributeError`` about a field the caller never mentioned.

        Args:
            settings (TaskIQSettingsLike): The settings to derive from.
            override (int | None): The caller's value, or ``None`` to
                derive.

        Returns:
            int: Seconds a stored result survives; ``0`` means no expiry.
        """
        if override is not None:
            return override
        return settings.TASKIQ_RESULT_TTL_SECONDS

    @classmethod
    def from_settings(
        cls,
        settings: TaskIQSettingsLike,
        *,
        results: bool | str | None = None,
        result_ttl_seconds: int | None = None,
        result_prefix: str | None = None,
        result_serializer: ResultSerializer = DEFAULT_RESULT_SERIALIZER,
        resources: Sequence[LifecycleResource] = (),
        **options: Any,
    ) -> TaskQueue:
        """Build the queue the settings describe, transport included.

        The branch this replaces was written once per service, and each
        copy decided the same three things again: which transport the
        URL means, whether results are stored, and what an empty URL
        does. The last one is the load-bearing case — a test suite and a
        dev box without Redis run with ``TASKIQ_BROKER_URL`` empty, and
        the answer has to be a broker that still registers
        ``@tq.task``, not a parse error on an empty string.

        Heartbeat files are read from the settings too:
        ``TASKIQ_WORKER_HEARTBEAT_FILE`` / ``TASKIQ_SCHEDULER_HEARTBEAT_FILE``
        (empty, the default, leaves that heartbeat off) and
        ``TASKIQ_HEARTBEAT_SECONDS``. When either file is set,
        :meth:`enable_heartbeat` is called. They are read with
        ``getattr`` and a default, because :class:`TaskIQSettingsLike`
        keeps its four members — adding three to the protocol would
        reject the plain objects that satisfy it today.

        Example:

            >>> from tempest_fastapi_sdk.settings import TaskIQSettings
            >>> from tempest_fastapi_sdk.tasks import TaskQueue
            >>>
            >>> class Settings(TaskIQSettings):
            ...     '''Service settings.'''
            >>>
            >>> tq: TaskQueue = TaskQueue.from_settings(Settings())

        Args:
            settings (TaskIQSettingsLike): Anything carrying the four
                fields of that protocol — the
                :class:`~tempest_fastapi_sdk.settings.TaskIQSettings`
                mixin, or a service ``Settings`` composing it.
            results (bool | str | None): Overrides where results go.
                ``None`` (default) derives it from the settings, so the
                environment stays in charge; a value wins over the
                derived one instead of colliding with it, which is what
                passing ``results=`` through ``**options`` used to do.
            result_ttl_seconds (int | None): Overrides the result TTL.
                ``None`` derives it from
                ``TASKIQ_RESULT_TTL_SECONDS``; ``0`` keeps results
                forever.
            result_prefix (str | None): Overrides the result key
                namespace. ``None`` uses
                :data:`DEFAULT_RESULT_PREFIX`; ``""`` writes the bare
                task id.
            result_serializer (ResultSerializer): How results are encoded,
                on both transports. ``"json"`` (default) stores data only;
                ``"pickle"`` is the explicit, unsafe-on-shared-Redis opt-in
                described on :meth:`redis`.
            resources (Sequence[LifecycleResource]): Resources the
                worker opens on startup and closes on shutdown.
            **options (Any): Extra keyword arguments forwarded to the
                selected broker.

        Returns:
            TaskQueue: A facade over the transport the URL scheme names —
            ``redis``/``rediss`` for Redis Streams, ``amqp``/``amqps``
            for RabbitMQ, and the in-memory broker for an empty URL.

        Raises:
            ValueError: When the URL carries a scheme none of the
                transports handles. Falling back to memory here would
                turn a typo in a deployed environment variable into a
                queue that silently runs every task in the web process.
            ImportError: When the transport the URL selects needs an
                extra that is not installed. The message names
                ``TASKIQ_BROKER_URL`` and its value (password masked),
                because the setting is what chose the transport: a
                project pinned to ``[tasks-redis]`` still reading the
                ``amqp://`` default needs a different URL, not the
                ``[tasks]`` extra.
        """
        url: str = (settings.TASKIQ_BROKER_URL or "").strip()
        if not url:
            logger.warning(
                "TASKIQ_BROKER_URL is empty; using the in-memory broker, which"
                " runs enqueued tasks in this process instead of handing them"
                " to a worker.",
            )
            return cls._with_settings_heartbeat(
                cls.memory(resources=resources), settings
            )
        prefix: str = DEFAULT_RESULT_PREFIX if result_prefix is None else result_prefix
        scheme: str = url.split("://", 1)[0].lower()
        if scheme in {"redis", "rediss", "unix"}:
            derived: bool | str = (
                (settings.TASKIQ_RESULT_BACKEND_URL or True)
                if settings.TASKIQ_STORE_RESULTS
                else False
            )
            try:
                redis_queue = cls.redis(
                    url,
                    results=derived if results is None else results,
                    result_ttl_seconds=cls._result_ttl(settings, result_ttl_seconds),
                    result_prefix=prefix,
                    result_serializer=result_serializer,
                    resources=resources,
                    **options,
                )
            except ImportError as exc:
                raise ImportError(
                    _missing_transport_extra(url, exc, transport="redis")
                ) from exc
            return cls._with_settings_heartbeat(redis_queue, settings)
        if scheme in {"amqp", "amqps"}:
            try:
                queue = cls.rabbitmq(url, resources=resources, **options)
            except ImportError as exc:
                raise ImportError(
                    _missing_transport_extra(url, exc, transport="amqp")
                ) from exc
            result_url: bool | str | None = (
                (
                    settings.TASKIQ_RESULT_BACKEND_URL
                    if settings.TASKIQ_STORE_RESULTS
                    else None
                )
                if results is None
                else results
            )
            if isinstance(result_url, str) and result_url:
                queue._attach_redis_results(
                    result_url,
                    result_ttl_seconds=cls._result_ttl(settings, result_ttl_seconds),
                    result_prefix=prefix,
                    result_serializer=result_serializer,
                )
            return cls._with_settings_heartbeat(queue, settings)
        raise ValueError(
            f"TASKIQ_BROKER_URL has an unsupported scheme {scheme!r}. "
            f"Use redis:// or rediss:// for Redis Streams, amqp:// or "
            f"amqps:// for RabbitMQ, or leave it empty for the in-memory "
            f"broker.",
        )

    @staticmethod
    def _with_settings_heartbeat(queue: TaskQueue, settings: object) -> TaskQueue:
        """Enable the heartbeat the settings ask for, if any.

        Reads the three heartbeat fields directly when ``settings`` is a
        :class:`~tempest_fastapi_sdk.settings.TaskIQSettings` instance, and
        falls back to ``getattr`` for plain objects that only satisfy
        :class:`TaskIQSettingsLike`.

        Args:
            queue (TaskQueue): The queue :meth:`from_settings` built.
            settings (object): The settings object; the three heartbeat
                fields are optional on objects outside
                :class:`~tempest_fastapi_sdk.settings.TaskIQSettings`.

        Returns:
            TaskQueue: ``queue``, with the heartbeat enabled when either
            file setting is non-empty.
        """
        if isinstance(settings, TaskIQSettings):
            worker_file: str = settings.TASKIQ_WORKER_HEARTBEAT_FILE.strip()
            scheduler_file: str = settings.TASKIQ_SCHEDULER_HEARTBEAT_FILE.strip()
            if not worker_file and not scheduler_file:
                return queue
            seconds: int = settings.TASKIQ_HEARTBEAT_SECONDS
        else:
            worker_file = str(
                getattr(settings, "TASKIQ_WORKER_HEARTBEAT_FILE", "") or ""
            ).strip()
            scheduler_file = str(
                getattr(settings, "TASKIQ_SCHEDULER_HEARTBEAT_FILE", "") or ""
            ).strip()
            if not worker_file and not scheduler_file:
                return queue
            seconds = int(
                getattr(
                    settings,
                    "TASKIQ_HEARTBEAT_SECONDS",
                    int(DEFAULT_HEARTBEAT_EVERY.total_seconds()),
                )
            )
        queue.enable_heartbeat(
            worker_file=worker_file or None,
            scheduler_file=scheduler_file or None,
            every=timedelta(seconds=seconds),
        )
        return queue

    def _attach_redis_results(
        self,
        url: str,
        *,
        result_ttl_seconds: int = DEFAULT_RESULT_TTL_SECONDS,
        result_prefix: str = DEFAULT_RESULT_PREFIX,
        result_serializer: ResultSerializer = DEFAULT_RESULT_SERIALIZER,
    ) -> None:
        """Route results to Redis on a broker that cannot store them.

        ``taskiq-aio-pika`` ships no result backend, so a RabbitMQ
        deployment that wants to read results keeps them somewhere else.
        The lease URL is set from the same place, since a service with a
        Redis result backend already has the one thing leader election
        needs.

        Args:
            url (str): Redis URL for the result backend.
            result_ttl_seconds (int): Seconds a stored result survives;
                ``0`` keeps results forever.
            result_prefix (str): Namespace for the result keys; ``""``
                writes the bare task id.
            result_serializer (ResultSerializer): ``"json"`` (default) or
                the explicit ``"pickle"`` opt-in.

        Raises:
            ImportError: When ``taskiq_redis`` is not installed.
        """
        self.broker = self.broker.with_result_backend(
            _redis_result_backend(
                url,
                result_ttl_seconds=result_ttl_seconds,
                result_prefix=result_prefix,
                missing_extra_hint=(
                    "TASKIQ_RESULT_BACKEND_URL points at Redis, which requires "
                    "the optional [tasks-redis] extra. Install with: "
                    "pip install tempest-fastapi-sdk[tasks-redis]"
                ),
                result_serializer=result_serializer,
            ),
        )
        self._lock_url = url

    @classmethod
    def memory(
        cls,
        *,
        resources: Sequence[LifecycleResource] = (),
    ) -> TaskQueue:
        """Build an in-memory task queue for tests.

        The task runs in this process, so tests need no worker and no
        broker connection — but **not inside** ``enqueue``: the broker
        schedules it on the running event loop, and ``enqueue`` returns
        before the task body ran. Await ``wait_result()`` on the returned
        handle (or call :meth:`Task.run`, which awaits the function inline)
        before asserting on its side effects. The in-memory broker
        runs the client **and** worker lifecycle events on
        :meth:`connect`, so worker-scoped hooks fire here too — which is
        what makes them testable without a worker process.

        Args:
            resources (Sequence[LifecycleResource]): Resources opened on
                startup and closed on shutdown — see :meth:`use`.

        Returns:
            TaskQueue: A facade around ``taskiq.InMemoryBroker``.
        """
        taskiq = _require_taskiq()
        return cls(taskiq.InMemoryBroker(), resources=resources)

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
        from taskiq.kicker import AsyncKicker

        kicker: AsyncKicker[Any, Any] = AsyncKicker(
            task_name=name, broker=self.broker, labels={}
        )
        handle: AsyncTaskiqTask[Any] = await kicker.kiq(*args, **kwargs)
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

    # ------------------------------------------------------------------
    # Reliability + observability (opt-in middleware)
    # ------------------------------------------------------------------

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

    def enable_metrics(self, metrics: TaskMetrics) -> None:
        """Record Prometheus run count + duration for every task.

        Call it **before** :meth:`connect`.

        Args:
            metrics (TaskMetrics): The metric bundle to record into.
        """
        self.broker.add_middlewares(metrics.middleware())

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
    # Lifecycle hooks
    # ------------------------------------------------------------------

    def _register_hook(
        self,
        moment: Literal["startup", "shutdown"],
        handler: Hook,
        scope: LifecycleScope,
    ) -> None:
        """Attach a zero-argument callback to the broker's own events.

        TaskIQ hands its event handlers the broker's ``TaskiqState``;
        the SDK's hooks take nothing, because a hook that needs the
        state can read ``queue.broker.state`` and one that does not
        should not have to name a parameter it ignores.

        Args:
            moment (Literal["startup", "shutdown"]): Which end of the
                process lifetime to attach to.
            handler (Hook): The callback, sync or async.
            scope (LifecycleScope): Which process runs it.
        """
        taskiq = _require_taskiq()
        events = taskiq.TaskiqEvents
        chosen: list[Any] = []
        if scope in ("worker", "both"):
            chosen.append(
                events.WORKER_STARTUP if moment == "startup" else events.WORKER_SHUTDOWN
            )
        if scope in ("client", "both"):
            chosen.append(
                events.CLIENT_STARTUP if moment == "startup" else events.CLIENT_SHUTDOWN
            )

        def _ignore_state(_state: Any) -> Awaitable[None] | None:
            """Drop TaskIQ's state argument and call the SDK hook."""
            return handler()

        for event in chosen:
            self.broker.add_event_handler(event, _ignore_state)

    @overload
    def on_startup(
        self,
        handler: HookT,
        *,
        scope: LifecycleScope = "worker",
    ) -> HookT: ...

    @overload
    def on_startup(
        self,
        handler: None = None,
        *,
        scope: LifecycleScope = "worker",
    ) -> Callable[[HookT], HookT]: ...

    def on_startup(
        self,
        handler: HookT | None = None,
        *,
        scope: LifecycleScope = "worker",
    ) -> HookT | Callable[[HookT], HookT]:
        """Run a callback when the process this queue lives in starts.

        The worker has no FastAPI ``lifespan``, so without this there is
        nowhere to open the database, the message broker or an HTTP
        client — and nowhere to close them either. This is that place::

            queue = TaskQueue.rabbitmq(settings.TASKIQ_BROKER_URL)

            @queue.on_startup
            async def _open() -> None:
                await db.connect()

            @queue.on_shutdown
            async def _close() -> None:
                await db.disconnect()

        For the common case of resources that already speak
        ``connect`` / ``disconnect``, :meth:`use` does both in one line.

        Args:
            handler (HookT | None): The callback, when used as a bare
                ``@queue.on_startup``. ``None`` when called with
                arguments.
            scope (LifecycleScope): Which process runs it. The default
                ``"worker"`` deliberately leaves the web process alone —
                it has its own lifespan — so a module imported by both
                does not open the same resource twice.

        Returns:
            HookT | Callable[[HookT], HookT]: The handler, unchanged (bare
            form), or a decorator returning it.
        """

        def wrap(fn: HookT) -> HookT:
            self._register_hook("startup", fn, scope)
            return fn

        if handler is not None:
            return wrap(handler)
        return wrap

    @overload
    def on_shutdown(
        self,
        handler: HookT,
        *,
        scope: LifecycleScope = "worker",
    ) -> HookT: ...

    @overload
    def on_shutdown(
        self,
        handler: None = None,
        *,
        scope: LifecycleScope = "worker",
    ) -> Callable[[HookT], HookT]: ...

    def on_shutdown(
        self,
        handler: HookT | None = None,
        *,
        scope: LifecycleScope = "worker",
    ) -> HookT | Callable[[HookT], HookT]:
        """Run a callback when the process this queue lives in stops.

        The mirror of :meth:`on_startup`; see it for the example.

        Args:
            handler (HookT | None): The callback, when used as a bare
                ``@queue.on_shutdown``. ``None`` when called with
                arguments.
            scope (LifecycleScope): Which process runs it.

        Returns:
            HookT | Callable[[HookT], HookT]: The handler, unchanged (bare
            form), or a decorator returning it.
        """

        def wrap(fn: HookT) -> HookT:
            self._register_hook("shutdown", fn, scope)
            return fn

        if handler is not None:
            return wrap(handler)
        return wrap

    def use(
        self,
        *resources: LifecycleResource,
        scope: LifecycleScope = "worker",
    ) -> None:
        """Open resources when the process starts, close them when it stops.

        The shortcut behind ``TaskQueue.rabbitmq(url, resources=[db,
        broker])``. Anything with ``connect`` / ``disconnect`` fits —
        :class:`~tempest_fastapi_sdk.db.AsyncDatabaseManager`,
        :class:`~tempest_fastapi_sdk.queue.MessageBroker`,
        :class:`~tempest_fastapi_sdk.storage.AsyncMinIOClient`::

            queue = TaskQueue.rabbitmq(url, resources=[db, broker])

        They are opened left to right and closed right to left, so a
        resource that depends on an earlier one still has it while
        closing. ``connect`` / ``disconnect`` are looked up when the
        hook fires, not when ``use`` runs, so patching them later — on
        the class or on the instance, as a test does to keep the
        in-memory queue off a real broker — takes effect.

        Args:
            *resources (LifecycleResource): The resources to manage.
            scope (LifecycleScope): Which process manages them; see
                :meth:`on_startup`.
        """
        for resource in resources:
            self._register_hook("startup", _ResourceHook(resource, "connect"), scope)
        for resource in reversed(resources):
            self._register_hook(
                "shutdown",
                _ResourceHook(resource, "disconnect"),
                scope,
            )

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
        current = asyncio.current_task()
        try:
            while True:
                if current is not None and current.cancelling():
                    raise asyncio.CancelledError
                if loop_task is None:
                    if await lock.acquire():
                        loop_task = await self.start_scheduler()
                        logger.info("scheduler lease acquired; running schedules")
                elif not await lock.renew():
                    logger.warning("scheduler lease lost; stopping the schedule")
                    loop_task.cancel()
                    await self.stop_scheduler()
                    loop_task = None
                await asyncio.sleep(poll_seconds)
        except asyncio.CancelledError:
            if loop_task is not None:
                loop_task.cancel()
            await lock.release()
            raise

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
                survives unrenewed. Renewals run at a third of it.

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
                            poll_seconds=lease_ttl_seconds / 3,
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
