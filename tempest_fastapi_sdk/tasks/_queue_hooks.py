"""Lifecycle hooks of :class:`~tempest_fastapi_sdk.tasks.TaskQueue`.

Internal mixin: :meth:`on_startup`, :meth:`on_shutdown` and :meth:`use`
register worker and client lifecycle callbacks on the TaskIQ broker.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    overload,
)

from tempest_fastapi_sdk.tasks._queue_support import _require_taskiq

if TYPE_CHECKING:
    from taskiq import AsyncBroker

    from tempest_fastapi_sdk.tasks.queue import (
        Hook,
        HookT,
        LifecycleResource,
        LifecycleScope,
    )


logger = logging.getLogger("tempest_fastapi_sdk.tasks")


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


class _TaskQueueHooksMixin:
    """Lifecycle hook methods mixed into :class:`TaskQueue`.

    Reads the state :class:`TaskQueue` sets in ``__init__``; the
    annotations below exist for the type checker only.
    """

    if TYPE_CHECKING:
        broker: AsyncBroker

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
