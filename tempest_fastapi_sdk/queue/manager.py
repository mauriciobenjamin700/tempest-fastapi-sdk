"""Async FastStream broker manager mirroring AsyncRedisManager."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.core.deprecation import deprecated_module_getattr
from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin

if TYPE_CHECKING:
    from faststream.broker.core.usecase import BrokerUsecase

    from tempest_fastapi_sdk.queue.broker import PublishResult

logger = logging.getLogger(__name__)


def _require_faststream() -> Any:
    """Import the ``faststream`` package or raise a helpful error.

    Returns:
        Any: The ``faststream`` module.

    Raises:
        ImportError: When the optional ``[queue]`` extra was not
            installed (``pip install tempest-fastapi-sdk[queue]``).
    """
    try:
        import faststream
    except ImportError as exc:
        raise ImportError(
            "FastStream support requires the optional [queue] extra. "
            "Install with: pip install tempest-fastapi-sdk[queue]",
        ) from exc
    return faststream


class AsyncQueueManager(LifespanDependencyMixin["BrokerUsecase[Any, Any]"]):
    """Manage the lifecycle of an injected FastStream broker.

    A minimal wrapper: it wraps any FastStream broker (RabbitBroker,
    KafkaBroker, NatsBroker, RedisBroker, etc.) with a uniform connect /
    disconnect / health-check surface matching the SDK's other backends,
    and forwards ``publish``. Reach for it when you already build your own
    broker and only want lifecycle management.

    For the batteries-included experience — transport constructors, a
    typed ``@on(channel)`` consumer decorator, class-based consumers and
    channel-first ``publish`` — use
    :class:`~tempest_fastapi_sdk.queue.MessageBroker` instead.

    The broker is injected so consumers stay free to choose the
    transport without forcing FastStream to import every backend.

    Typical usage::

        from faststream.rabbit import RabbitBroker
        from tempest_fastapi_sdk import AsyncQueueManager

        broker = RabbitBroker("amqp://guest:guest@localhost:5672/")
        queue = AsyncQueueManager(broker)

        @queue.broker.subscriber("orders")
        async def handle(msg: OrderMessage) -> None:
            ...

        # FastAPI lifespan
        await queue.connect()
        ...
        await queue.disconnect()

    Attributes:
        broker (BrokerUsecase[Any, Any]): The wrapped broker instance.
    """

    def __init__(self, broker: BrokerUsecase[Any, Any]) -> None:
        """Initialize the manager.

        Args:
            broker (BrokerUsecase[Any, Any]): A FastStream broker
                instance. Construct it with whatever transport-specific
                configuration the application needs.
        """
        _require_faststream()
        self.broker: BrokerUsecase[Any, Any] = broker
        self._started: bool = False

    async def connect(self) -> None:
        """Start the broker so subscribers and publishers are live.

        Safe to call multiple times — subsequent calls are no-ops while
        the same broker is alive.
        """
        if self._started:
            return
        await self.broker.start()
        self._started = True

    async def disconnect(self) -> None:
        """Stop the broker and release its connections."""
        if not self._started:
            return
        await self.broker.stop()
        self._started = False

    async def publish(
        self,
        message: object,
        *args: Any,
        **kwargs: Any,
    ) -> PublishResult:
        """Publish ``message`` through the underlying broker.

        Args:
            message (object): The payload to publish. Forwarded as-is.
            *args (Any): Positional broker-specific arguments (queue,
                exchange, topic, etc.).
            **kwargs (Any): Keyword broker-specific arguments.

        Returns:
            PublishResult: Whatever the broker's ``publish`` returns
            (often ``None``; AMQP returns a confirmation when enabled).

        Raises:
            RuntimeError: When :meth:`connect` was not called yet.
        """
        if not self._started:
            raise RuntimeError(
                "AsyncQueueManager.connect() must be called before publishing.",
            )
        result: PublishResult = await self.broker.publish(message, *args, **kwargs)
        return result

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[BrokerUsecase[Any, Any], None]:
        """Yield the broker inside an ``async with`` block.

        Connects on entry, disconnects on exit. In a FastAPI app, prefer
        :attr:`lifespan_dependency`, which runs this context manager once
        per application lifespan.

        Yields:
            BrokerUsecase[Any, Any]: The connected broker.
        """
        await self.connect()
        try:
            yield self.broker
        finally:
            await self.disconnect()

    async def broker_dependency(self) -> AsyncIterator[BrokerUsecase[Any, Any]]:
        """Async generator dependency suitable for FastAPI ``Depends``.

        Yields:
            BrokerUsecase[Any, Any]: The connected broker.

        Raises:
            RuntimeError: When :meth:`connect` was not called yet.
        """
        if not self._started:
            raise RuntimeError(
                "AsyncQueueManager.connect() must be called before use.",
            )
        yield self.broker

    @property
    def is_connected(self) -> bool:
        """Return ``True`` once :meth:`connect` succeeded.

        Returns:
            bool: ``True`` while the broker is started.
        """
        return self._started

    async def health_check(self, timeout: float = 2.0) -> bool:
        """Report whether the broker connection is alive right now.

        Delegates to the FastStream broker's own ``ping(timeout)``, so a
        connection that dropped after :meth:`connect` reports ``False``.
        Before :meth:`connect` (or after :meth:`disconnect`) it returns
        ``False`` without touching the network.

        Args:
            timeout (float): Seconds the ping may take before it gives up
                and reports ``False``.

        Returns:
            bool: ``True`` when the broker is started and its ping
            answered within ``timeout``.
        """
        if not self._started:
            return False
        return bool(await self.broker.ping(timeout=timeout))


if TYPE_CHECKING:
    AsyncBrokerManager = AsyncQueueManager
else:
    __getattr__ = deprecated_module_getattr(__name__, globals())


__all__: list[str] = [
    "AsyncQueueManager",
]
