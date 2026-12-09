"""Lifespan dependencies of the TaskIQ managers and of ``TaskQueue``."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from taskiq import AsyncBroker, InMemoryBroker
from taskiq.scheduler.scheduler import TaskiqScheduler

from tempest_fastapi_sdk.tasks import (
    AsyncTaskBrokerManager,
    AsyncTaskScheduler,
    TaskQueue,
)


class TestTaskBrokerManagerLifespanDependency:
    """``AsyncTaskBrokerManager.lifespan_dependency`` yields the broker."""

    def test_connects_once_and_yields_the_broker(self) -> None:
        """Startup connects, requests see the broker, shutdown disconnects."""
        broker = InMemoryBroker()
        manager = AsyncTaskBrokerManager(broker)
        app = FastAPI()

        @app.get("/broker")
        async def get_broker(
            live: Annotated[AsyncBroker, manager.lifespan_dependency],
        ) -> bool:
            return live is broker and manager.is_connected

        with TestClient(app) as client:
            assert client.get("/broker").json() is True
        assert manager.is_connected is False


class TestTaskSchedulerLifespanDependency:
    """``AsyncTaskScheduler.lifespan_dependency`` yields the scheduler."""

    def test_connects_once_and_yields_the_scheduler(self) -> None:
        """Startup connects the scheduler; shutdown disconnects it."""
        scheduler = AsyncTaskScheduler(InMemoryBroker())
        app = FastAPI()

        @app.get("/scheduler")
        async def get_scheduler(
            live: Annotated[TaskiqScheduler, scheduler.lifespan_dependency],
        ) -> bool:
            return live is scheduler.scheduler and scheduler.is_connected

        with TestClient(app) as client:
            assert client.get("/scheduler").json() is True
        assert scheduler.is_connected is False


class TestTaskQueueLifespanDependency:
    """``TaskQueue.lifespan_dependency`` and the scheduler wrapper."""

    def test_connects_broker_only(self) -> None:
        """The property runs ``lifespan()`` with its defaults: no scheduler."""
        tq = TaskQueue(InMemoryBroker())
        app = FastAPI(dependencies=[tq.lifespan_dependency])

        @app.get("/queue")
        async def get_queue(
            live: Annotated[TaskQueue, tq.lifespan_dependency],
        ) -> bool:
            return live is tq and tq.is_connected

        with TestClient(app) as client:
            assert client.get("/queue").json() is True
            assert tq._scheduler is None
        assert tq.is_connected is False

    def test_own_dependency_runs_the_scheduler(self) -> None:
        """``tq.lifespan(scheduler=True)`` wrapped in a lifespan dependency.

        The docstring of ``TaskQueue.lifespan`` shows this shape; the
        in-memory broker needs no lease, so the scheduler starts in
        process and stops at shutdown.
        """
        tq = TaskQueue(InMemoryBroker())

        async def task_queue() -> AsyncIterator[TaskQueue]:
            """Open the queue and run periodic tasks in-process.

            Yields:
                TaskQueue: The connected queue.
            """
            async with tq.lifespan(scheduler=True) as queue:
                yield queue

        app = FastAPI(dependencies=[Depends(task_queue, scope="lifespan")])
        with TestClient(app):
            assert tq.is_connected is True
            assert tq._scheduler is not None
            assert tq._scheduler.is_connected is True
        assert tq.is_connected is False
        assert tq._scheduler.is_connected is False
