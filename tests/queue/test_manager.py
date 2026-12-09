"""Tests for the FastStream-backed AsyncQueueManager."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from faststream.rabbit import RabbitBroker, TestRabbitBroker

from tempest_fastapi_sdk.core.deprecation import TempestDeprecationWarning
from tempest_fastapi_sdk.queue import AsyncQueueManager


def _make_broker() -> RabbitBroker:
    """Return a RabbitBroker pointed at a dummy URL (TestRabbitBroker patches it).

    Returns:
        RabbitBroker: An unstarted broker suitable for ``TestRabbitBroker``.
    """
    return RabbitBroker("amqp://guest:guest@localhost:5672/")


class TestAsyncQueueManager:
    """Validate the FastStream lifecycle wrapper."""

    async def test_connect_is_idempotent(self) -> None:
        """connect() called twice keeps the broker started exactly once."""
        broker = _make_broker()
        manager = AsyncQueueManager(broker)
        async with TestRabbitBroker(broker):
            await manager.connect()
            await manager.connect()
            assert manager.is_connected is True
            await manager.disconnect()

    async def test_disconnect_before_connect_is_noop(self) -> None:
        """disconnect() is safe even before any connect()."""
        manager = AsyncQueueManager(_make_broker())
        await manager.disconnect()
        assert manager.is_connected is False

    async def test_publish_without_connect_raises(self) -> None:
        """publish() before connect() raises RuntimeError."""
        manager = AsyncQueueManager(_make_broker())
        with pytest.raises(RuntimeError):
            await manager.publish("payload", queue="orders")

    async def test_publish_and_subscribe_roundtrip(self) -> None:
        """A published message reaches a subscriber registered on the broker."""
        broker = _make_broker()
        manager = AsyncQueueManager(broker)
        received: list[str] = []
        seen = asyncio.Event()

        @broker.subscriber("orders")
        async def handle(msg: str) -> None:
            received.append(msg)
            seen.set()

        async with TestRabbitBroker(broker):
            await manager.connect()
            await manager.publish("hello", queue="orders")
            await asyncio.wait_for(seen.wait(), timeout=1.0)
            await manager.disconnect()

        assert received == ["hello"]

    async def test_lifespan_starts_and_stops_broker(self) -> None:
        """lifespan() context connects on enter, disconnects on exit."""
        broker = _make_broker()
        manager = AsyncQueueManager(broker)
        async with TestRabbitBroker(broker), manager.lifespan() as live:
            assert live is broker
            assert manager.is_connected is True
        assert manager.is_connected is False

    async def test_health_check_reflects_state(self) -> None:
        """health_check returns False before connect, True after."""
        broker = _make_broker()
        manager = AsyncQueueManager(broker)
        assert await manager.health_check() is False
        async with TestRabbitBroker(broker):
            await manager.connect()
            assert await manager.health_check() is True
            await manager.disconnect()
        assert await manager.health_check() is False

    async def test_health_check_reports_dropped_connection(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A started broker whose ping fails is reported unhealthy (#448)."""
        broker = _make_broker()
        manager = AsyncQueueManager(broker)
        ping = AsyncMock(return_value=False)
        async with TestRabbitBroker(broker):
            await manager.connect()
            monkeypatch.setattr(broker, "ping", ping)
            assert await manager.health_check(timeout=0.5) is False
            await manager.disconnect()
        ping.assert_awaited_once_with(timeout=0.5)

    async def test_health_check_before_connect_never_pings(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Before connect() the probe answers False without touching the network."""
        broker = _make_broker()
        ping = AsyncMock(return_value=True)
        monkeypatch.setattr(broker, "ping", ping)
        manager = AsyncQueueManager(broker)
        assert await manager.health_check() is False
        ping.assert_not_awaited()

    async def test_broker_dependency_yields_started_broker(self) -> None:
        """The FastAPI dependency yields the live broker after connect."""
        broker = _make_broker()
        manager = AsyncQueueManager(broker)
        async with TestRabbitBroker(broker):
            await manager.connect()
            agen = manager.broker_dependency()
            yielded = await agen.__anext__()
            assert yielded is broker
            with pytest.raises(StopAsyncIteration):
                await agen.__anext__()
            await manager.disconnect()

    async def test_broker_dependency_before_connect_raises(self) -> None:
        """The FastAPI dependency raises if connect() never ran."""
        manager = AsyncQueueManager(_make_broker())
        agen = manager.broker_dependency()
        with pytest.raises(RuntimeError):
            await agen.__anext__()


class TestRename:
    """AsyncBrokerManager was renamed to AsyncQueueManager (v0.94.0)."""

    @pytest.mark.parametrize(
        "module_name",
        ["tempest_fastapi_sdk.queue", "tempest_fastapi_sdk.queue.manager"],
    )
    def test_alias_warns_and_points_to_renamed_class(self, module_name: str) -> None:
        import importlib

        module = importlib.import_module(module_name)
        module.__dict__.pop("AsyncBrokerManager", None)
        with pytest.warns(TempestDeprecationWarning, match="removed in 1.0.0"):
            alias = module.AsyncBrokerManager
        assert alias is AsyncQueueManager
        assert AsyncQueueManager.__name__ == "AsyncQueueManager"
