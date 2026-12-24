"""``spawn_background`` and ``run_periodically`` through the SDK's path.

The functions are tested in ``tempest-common``; here is their use in the
lifespan of a FastAPI service.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.core import run_periodically, spawn_background


def test_periodic_task_stops_before_the_resource_it_uses() -> None:
    """Opened inside the resource, the job ends before the resource closes."""
    events: list[str] = []

    async def purge() -> None:
        """Run until the lifespan cancels the round."""
        events.append("purge started")
        try:
            await asyncio.sleep(60)
        finally:
            events.append("purge stopped")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Open the resource, then the job."""
        events.append("open")
        async with run_periodically(purge, every=60, label="purge"):
            yield
        events.append("close")

    app = FastAPI(lifespan=lifespan)

    @app.get("/")
    async def root() -> dict[str, bool]:
        """Give the loop a turn with the job running."""
        await asyncio.sleep(0)
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/").status_code == 200

    assert events == ["open", "purge started", "purge stopped", "close"]


async def test_failure_is_logged_with_the_label(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The documented logger carries the label of the task that failed."""

    async def fail() -> None:
        """Fail the way a webhook does."""
        raise RuntimeError("webhook down")

    with caplog.at_level(logging.ERROR, logger="tempest_common.lifecycle"):
        task = spawn_background(fail(), label="call webhook")
        await asyncio.wait({task})
        await asyncio.sleep(0)

    record = next(r for r in caplog.records if r.name == "tempest_common.lifecycle")
    assert record.getMessage() == "background task call webhook failed"
