"""Transport constructors of :class:`~tempest_fastapi_sdk.tasks.TaskQueue`.

Internal mixin: :meth:`rabbitmq`, :meth:`redis`, :meth:`from_settings`
and :meth:`memory` build the TaskIQ broker for one transport, importing
it lazily so each extra stays optional.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

from tempest_fastapi_sdk.settings import TaskIQSettings
from tempest_fastapi_sdk.tasks._queue_support import (
    DEFAULT_RESULT_PREFIX,
    DEFAULT_RESULT_SERIALIZER,
    DEFAULT_RESULT_TTL_SECONDS,
    ResultSerializer,
    _missing_transport_extra,
    _redis_result_backend,
    _require_taskiq,
)
from tempest_fastapi_sdk.tasks.consumer_cleanup import (
    DEFAULT_STALE_CONSUMER_IDLE,
    StaleConsumerCleaner,
)
from tempest_fastapi_sdk.tasks.heartbeat import DEFAULT_HEARTBEAT_EVERY

if TYPE_CHECKING:
    from taskiq import AsyncBroker

    from tempest_fastapi_sdk.tasks.queue import (
        LifecycleResource,
        TaskIQSettingsLike,
        TaskQueue,
    )

logger = logging.getLogger("tempest_fastapi_sdk.tasks")


class _TaskQueueConstructorsMixin:
    """Transport constructors mixed into :class:`TaskQueue`.

    Reads the state :class:`TaskQueue` sets in ``__init__``; the
    annotations below exist for the type checker only.
    """

    if TYPE_CHECKING:
        broker: AsyncBroker
        _lock_url: str | None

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
        return cast("type[TaskQueue]", cls)(
            AioPikaBroker(url, **options), resources=resources
        )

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
        stale_consumer_idle: timedelta | None = DEFAULT_STALE_CONSUMER_IDLE,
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
            stale_consumer_idle (timedelta | None): The worker removes, on
                startup and every
                :data:`~tempest_fastapi_sdk.tasks.DEFAULT_CONSUMER_CLEANUP_INTERVAL`,
                each consumer of the group that has nothing pending and has
                been idle for longer than this. Without it the group keeps
                one consumer per worker process ever started. A consumer
                with pending messages is never removed. ``None`` turns the
                cleanup off.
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
        stream_broker = RedisStreamBroker(url, **options)
        cleaner: StaleConsumerCleaner | None = (
            None
            if stale_consumer_idle is None
            else StaleConsumerCleaner(stream_broker, idle=stale_consumer_idle)
        )
        broker: AsyncBroker = stream_broker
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
        queue = cast("type[TaskQueue]", cls)(broker, resources=resources, lock_url=url)
        if cleaner is not None:
            queue.on_startup(cleaner.start)
            queue.on_shutdown(cleaner.stop)
        return queue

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
        return cast("type[TaskQueue]", cls)(
            taskiq.InMemoryBroker(), resources=resources
        )
