"""``AsyncRedisManager.lifespan()`` and its FastAPI lifespan dependency."""

from types import SimpleNamespace
from typing import Annotated

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import tempest_fastapi_sdk.cache.redis_manager as redis_manager
from tempest_fastapi_sdk.cache import AsyncRedisManager

fakeredis = pytest.importorskip("fakeredis")
redis_asyncio = pytest.importorskip("redis.asyncio")


@pytest.fixture
def fake_redis_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``connect()`` build a ``FakeRedis`` instead of a real client.

    Args:
        monkeypatch (pytest.MonkeyPatch): Swaps ``_require_redis``.
    """
    module = SimpleNamespace(Redis=fakeredis.aioredis.FakeRedis)
    monkeypatch.setattr(redis_manager, "_require_redis", lambda: module)


@pytest.mark.usefixtures("fake_redis_module")
class TestRedisLifespan:
    """The context manager and the dependency built on it."""

    async def test_lifespan_yields_client_and_closes(self) -> None:
        """``lifespan()`` connects, yields the live client, then closes it."""
        manager = AsyncRedisManager("redis://fake:6379/0")
        async with manager.lifespan() as client:
            assert client is manager.client
            await client.set("k", "v")
            assert await client.get("k") == "v"
        with pytest.raises(RuntimeError):
            _ = manager.client

    def test_lifespan_dependency_shares_one_client(self) -> None:
        """Every request receives the client opened at startup."""
        manager = AsyncRedisManager("redis://fake:6379/0")
        cache = Annotated[redis_asyncio.Redis, manager.lifespan_dependency]
        app = FastAPI()
        clients: list[int] = []

        @app.get("/hit")
        async def hit(client: cache) -> int:
            clients.append(id(client))
            return int(await client.incr("hits"))

        with TestClient(app) as client:
            assert client.get("/hit").json() == 1
            assert client.get("/hit").json() == 2
        assert len(set(clients)) == 1
        with pytest.raises(RuntimeError):
            _ = manager.client
