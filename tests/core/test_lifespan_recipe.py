"""Pins the outputs ``docs/recipes/lifespan-dependencies.md`` prints.

The recipe shows two programs: an app whose database and task queue open
through lifespan dependencies, and a route bounded by
``Depends(..., max_concurrency=2)``. Each test runs the same shape and
asserts the output the page quotes.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Annotated

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import TaskQueue


def test_database_and_queue_open_once_for_the_app() -> None:
    """Migrate, then open both resources; requests share them; shutdown closes."""
    events: list[str] = []
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    tq = TaskQueue(InMemoryBroker())
    queue_dep = Annotated[TaskQueue, tq.lifespan_dependency]
    session_dep = Annotated[AsyncSession, Depends(db.session_dependency)]

    async def migrate_on_startup() -> None:
        """Record the migration step and the engine state at that moment."""
        events.append(f"migrate (db connected: {db.is_connected})")

    app = FastAPI(
        dependencies=[
            Depends(migrate_on_startup, scope="lifespan"),
            db.lifespan_dependency,
            tq.lifespan_dependency,
        ],
    )

    @app.get("/status")
    async def status(session: session_dep, queue: queue_dep) -> dict[str, bool | int]:
        one = (await session.execute(text("SELECT 1"))).scalar_one()
        return {"db": int(one), "queue_connected": queue.is_connected}

    assert (db.is_connected, tq.is_connected) == (False, False)
    with TestClient(app) as client:
        assert events == ["migrate (db connected: False)"]
        assert (db.is_connected, tq.is_connected) == (True, True)
        assert client.get("/status").json() == {"db": 1, "queue_connected": True}
        assert client.get("/status").json() == {"db": 1, "queue_connected": True}
    assert (db.is_connected, tq.is_connected) == (False, False)
    assert events == ["migrate (db connected: False)"]


async def _peak_with(slot: Callable[[], object]) -> int:
    """Send ten concurrent requests to a route gated by ``slot``.

    Args:
        slot (Callable[[], object]): The dependency, declared with
            ``max_concurrency=2``.

    Returns:
        int: The most requests seen inside the endpoint body at once.
    """
    in_flight: dict[str, int] = {"now": 0, "peak": 0}
    router = APIRouter(prefix="/api/ai")

    @router.post("/predict")
    async def predict(
        _: Annotated[object, Depends(slot, max_concurrency=2)],
    ) -> dict[str, int]:
        in_flight["now"] += 1
        in_flight["peak"] = max(in_flight["peak"], in_flight["now"])
        await asyncio.sleep(0.05)
        in_flight["now"] -= 1
        return {"peak": in_flight["peak"]}

    app = FastAPI()
    app.include_router(router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = await asyncio.gather(
            *(client.post("/api/ai/predict") for _ in range(10)),
        )
    assert {response.status_code for response in responses} == {200}
    return in_flight["peak"]


async def test_yield_slot_bounds_the_endpoint_body() -> None:
    """A ``yield`` dependency holds its slot until the endpoint returns."""

    async def inference_slot() -> AsyncIterator[None]:
        yield None

    assert await _peak_with(inference_slot) == 2


async def test_plain_slot_does_not_bound_the_endpoint_body() -> None:
    """A dependency without ``yield`` releases the slot before the body runs."""

    async def inference_slot() -> None:
        return None

    assert await _peak_with(inference_slot) == 10


def test_max_concurrency_must_be_positive() -> None:
    """``max_concurrency=0`` is refused when the marker is built."""

    async def slot() -> None:
        return None

    with pytest.raises(ValueError, match="positive integer"):
        Depends(slot, max_concurrency=0)


async def test_include_router_slot_bounds_every_route() -> None:
    """A slot passed to ``include_router(dependencies=...)`` gates the router."""
    in_flight: dict[str, int] = {"now": 0, "peak": 0}

    async def inference_slot() -> AsyncIterator[None]:
        yield None

    router = APIRouter()

    @router.post("/predict")
    async def predict() -> int:
        in_flight["now"] += 1
        in_flight["peak"] = max(in_flight["peak"], in_flight["now"])
        await asyncio.sleep(0.05)
        in_flight["now"] -= 1
        return 1

    app = FastAPI()
    app.include_router(
        router,
        dependencies=[Depends(inference_slot, max_concurrency=2)],
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await asyncio.gather(*(client.post("/predict") for _ in range(10)))
    assert in_flight["peak"] == 2
