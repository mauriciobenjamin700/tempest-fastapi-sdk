"""Lifespan dependencies of ``MessageBroker`` and ``AsyncQueueManager``.

``TestRabbitBroker`` patches the broker on entry, so each app declares a
lifespan dependency that enters it **before** the manager's own one:
lifespan dependencies open in declaration order.
"""

from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from faststream.rabbit import RabbitBroker, TestRabbitBroker

from tempest_fastapi_sdk.queue import AsyncQueueManager, MessageBroker


def _patched(broker: RabbitBroker) -> Any:
    """Return a lifespan ``Depends`` that keeps ``broker`` in test mode.

    Args:
        broker (RabbitBroker): The broker ``TestRabbitBroker`` patches.

    Returns:
        Any: ``Depends(..., scope="lifespan")`` entering ``TestRabbitBroker``.
    """

    async def in_test_mode() -> AsyncIterator[None]:
        """Keep the broker patched for the whole application lifespan.

        Yields:
            None: Nothing; the dependency only scopes the patch.
        """
        async with TestRabbitBroker(broker):
            yield None

    return Depends(in_test_mode, scope="lifespan")


class TestMessageBrokerLifespanDependency:
    """``MessageBroker.lifespan_dependency`` connects once per app."""

    def test_connects_at_startup_and_disconnects_at_shutdown(self) -> None:
        """Requests receive the connected facade; shutdown disconnects it."""
        broker = RabbitBroker("amqp://guest:guest@localhost:5672/")
        mq = MessageBroker(broker)
        queue = Annotated[MessageBroker, mq.lifespan_dependency]
        app = FastAPI(dependencies=[_patched(broker), mq.lifespan_dependency])

        @app.get("/state")
        async def state(live: queue) -> bool:
            return live is mq and live.is_connected

        assert mq.is_connected is False
        with TestClient(app) as client:
            assert mq.is_connected is True
            assert client.get("/state").json() is True
        assert mq.is_connected is False


class TestAsyncQueueManagerLifespanDependency:
    """``AsyncQueueManager.lifespan_dependency`` yields the raw broker."""

    def test_yields_the_broker(self) -> None:
        """The dependency value is the wrapped FastStream broker."""
        broker = RabbitBroker("amqp://guest:guest@localhost:5672/")
        manager = AsyncQueueManager(broker)
        app = FastAPI(dependencies=[_patched(broker)])
        seen: list[object] = []

        @app.get("/broker")
        async def get_broker(
            live: Annotated[RabbitBroker, manager.lifespan_dependency],
        ) -> bool:
            seen.append(live)
            return manager.is_connected

        with TestClient(app) as client:
            assert client.get("/broker").json() is True
        assert seen == [broker]
        assert manager.is_connected is False
