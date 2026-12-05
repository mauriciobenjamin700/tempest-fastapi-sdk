"""Realtime scenarios: response cache over HTTP, plus the WS and SSE apps.

The HTTP scenarios share one deliberately expensive route, ``GET /catalog``,
which builds and serializes a list of validated items on every call. The
difference between the baseline and each cached variant is what the
:class:`ResponseCacheMiddleware` saves (or costs):

* ``etag`` — no store: the handler still runs, then the middleware drains
  the body, hashes it and rebuilds the response. This is the miss path
  without the ``store.set``;
* ``memory`` / ``redis`` hit — the handler never runs after the first call;
* ``304`` — a client that already holds the ETag; the handler still runs.

The WebSocket and SSE apps (:func:`websocket_app`, :func:`sse_app`) are
served by :mod:`scripts.bench.suites.realtime`, because ``oha`` speaks
neither protocol. They expose ``/broadcast`` / ``/publish`` to trigger a
fan-out and ``/stats`` so the client can see what the server still holds.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import random
import time
from uuid import UUID

from fastapi import FastAPI, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter
from redis.asyncio import Redis

from scripts.bench.scenario import Probe, Scenario
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.api.middlewares import (
    MemoryResponseCacheStore,
    RedisResponseCacheStore,
    ResponseCacheMiddleware,
)
from tempest_fastapi_sdk.settings import WebSocketSettings
from tempest_fastapi_sdk.sse import SSEBroker
from tempest_fastapi_sdk.websockets import (
    WebSocketConnection,
    WebSocketHub,
    WSEnvelope,
    make_websocket_router,
)

CATALOG_SIZE: int = 500
"""Items the ``/catalog`` route serializes per call (about 40 KB of JSON)."""

CACHE_TTL_SECONDS: int = 3600
"""Long enough that every request after the first one is a hit."""

PAD_SOURCE: str = base64.b64encode(random.Random(0).randbytes(98_304)).decode()
"""128 KiB of seeded random base64 that broadcast padding is sliced from.

``"x" * size`` would measure nothing: uvicorn's ``websockets`` negotiates
``permessage-deflate``, and a run of one character compresses to a few
bytes per frame.
"""

SSE_CHANNEL: str = "bench"
"""The one channel every SSE client of :func:`sse_app` subscribes to."""


class CatalogItemSchema(BaseSchema):
    """One row of the catalog the expensive route returns.

    Attributes:
        id (int): Row id.
        name (str): Display name.
        price (float): Price.
        tags (list[str]): Tags.
    """

    id: int
    name: str
    price: float
    tags: list[str]


def _catalog(size: int) -> list[CatalogItemSchema]:
    """Build ``size`` validated rows, as a handler reading a table would.

    Args:
        size (int): How many rows.

    Returns:
        list[CatalogItemSchema]: The rows.
    """
    return [
        CatalogItemSchema(id=i, name=f"item-{i}", price=i * 1.5, tags=["a", "b"])
        for i in range(size)
    ]


def catalog_etag(size: int = CATALOG_SIZE) -> str:
    """Return the ETag the middleware computes for ``/catalog?size=<size>``.

    FastAPI serializes the declared ``list[CatalogItemSchema]`` return with
    the same pydantic JSON encoder as ``TypeAdapter.dump_json``; if that
    ever diverges, the ``304`` scenario answers ``200`` and the run flags it.

    Args:
        size (int): Catalog size.

    Returns:
        str: The quoted strong ETag.
    """
    body = TypeAdapter(list[CatalogItemSchema]).dump_json(_catalog(size))
    return f'"{hashlib.sha256(body).hexdigest()}"'


def _catalog_routes(app: FastAPI) -> FastAPI:
    """Add the expensive ``GET /catalog`` route.

    Args:
        app (FastAPI): The app.

    Returns:
        FastAPI: The same app.
    """

    @app.get("/catalog")
    async def catalog(size: int = CATALOG_SIZE, k: str = "") -> list[CatalogItemSchema]:
        """Build and serialize ``size`` rows; ``k`` only varies the cache key."""
        return _catalog(size)

    return app


def cache_baseline() -> FastAPI:
    """FastAPI alone serving the expensive route.

    Returns:
        FastAPI: The app.
    """
    return _catalog_routes(FastAPI())


def cache_etag() -> FastAPI:
    """``ResponseCacheMiddleware`` without a store (ETag only, handler runs).

    Returns:
        FastAPI: The app.
    """
    app = _catalog_routes(FastAPI())
    app.add_middleware(ResponseCacheMiddleware, ttl_seconds=CACHE_TTL_SECONDS)
    return app


def cache_memory() -> FastAPI:
    """``ResponseCacheMiddleware`` with the in-process store.

    Returns:
        FastAPI: The app.
    """
    app = _catalog_routes(FastAPI())
    app.add_middleware(
        ResponseCacheMiddleware,
        store=MemoryResponseCacheStore(),
        ttl_seconds=CACHE_TTL_SECONDS,
    )
    return app


def cache_redis() -> FastAPI:
    """``ResponseCacheMiddleware`` with the Redis store (``BENCH_REDIS_URL``).

    Returns:
        FastAPI: The app.
    """
    client: Redis = Redis.from_url(os.environ["BENCH_REDIS_URL"])
    app = _catalog_routes(FastAPI())
    app.add_middleware(
        ResponseCacheMiddleware,
        store=RedisResponseCacheStore(client, prefix=f"bench:{os.getpid()}:"),
        ttl_seconds=CACHE_TTL_SECONDS,
    )
    return app


async def _resolve_bearer(token: str) -> UUID | None:
    """Treat the token as the user id, so each client is its own user.

    Args:
        token (str): The ``?token=`` value.

    Returns:
        UUID | None: The parsed id, ``None`` when it is not a UUID.
    """
    try:
        return UUID(token)
    except ValueError:
        return None


async def _drain_socket(
    ws: WebSocket, connection: WebSocketConnection, hub: WebSocketHub
) -> None:
    """Read until the peer goes away; the bench only sends server to client.

    Args:
        ws (WebSocket): The socket.
        connection (WebSocketConnection): Ignored.
        hub (WebSocketHub): Ignored.
    """
    while True:
        await ws.receive_text()


def _task_count() -> int:
    """Count the asyncio tasks alive in the server loop.

    Returns:
        int: Tasks, including the one serving ``/stats``.
    """
    return len(asyncio.all_tasks())


def websocket_app() -> FastAPI:
    """``make_websocket_router`` + ``WebSocketHub``, with bench controls.

    ``GET /broadcast?seq=&size=`` broadcasts one envelope stamped with
    ``time.monotonic_ns()`` (system-wide on Linux, so the client can diff
    it) and answers how many sockets got it and how long the fan-out took.

    Returns:
        FastAPI: The app.
    """
    hub = WebSocketHub(max_per_user=5)
    app = FastAPI()
    app.include_router(
        make_websocket_router(
            _drain_socket,
            hub=hub,
            bearer_resolver=_resolve_bearer,
            settings=WebSocketSettings(),
        )
    )

    @app.get("/broadcast")
    async def broadcast(seq: int, size: int = 0) -> dict[str, int]:
        """Fan one envelope out to every connection."""
        started = time.perf_counter_ns()
        envelope = WSEnvelope(
            type="bench",
            data={"seq": seq, "t": time.monotonic_ns(), "pad": PAD_SOURCE[:size]},
        )
        delivered = await hub.broadcast(envelope)
        return {
            "delivered": delivered,
            "fanout_us": (time.perf_counter_ns() - started) // 1000,
        }

    @app.get("/stats")
    async def stats() -> dict[str, int]:
        """Report what the hub and the loop still hold."""
        return {"connections": hub.connection_count(), "tasks": _task_count()}

    return app


def sse_app() -> FastAPI:
    """``SSEBroker`` in single-process mode, with bench controls.

    ``GET /sse`` subscribes to :data:`SSE_CHANNEL` through
    ``broker.response`` (which unregisters on disconnect);
    ``GET /publish?seq=`` publishes one stamped event to it.

    Returns:
        FastAPI: The app.
    """
    broker = SSEBroker(heartbeat_seconds=15.0)
    app = FastAPI()

    @app.get("/sse")
    async def sse() -> StreamingResponse:
        """Open one event stream."""
        return broker.response(SSE_CHANNEL)

    @app.get("/publish")
    async def publish(seq: int) -> dict[str, int]:
        """Publish one stamped event to every subscriber."""
        started = time.perf_counter_ns()
        await broker.publish(SSE_CHANNEL, {"seq": seq, "t": time.monotonic_ns()})
        return {"publish_us": (time.perf_counter_ns() - started) // 1000}

    @app.get("/stats")
    async def stats() -> dict[str, int]:
        """Report open streams and live tasks."""
        return {
            "connections": broker.local_subscribers(SSE_CHANNEL),
            "tasks": _task_count(),
        }

    return app


_HERE = "scripts.bench.scenarios.realtime"

_CATALOG: str = f"/catalog?size={CATALOG_SIZE}"

SCENARIOS: list[Scenario] = [
    Scenario(
        name="realtime_cache_baseline",
        area="realtime",
        description=f"FastAPI alone, GET serializing {CATALOG_SIZE} rows",
        factory=f"{_HERE}:cache_baseline",
        probe=Probe(_CATALOG),
    ),
    Scenario(
        name="realtime_cache_etag",
        area="realtime",
        description="+ ResponseCacheMiddleware, no store (handler + drain + sha256)",
        factory=f"{_HERE}:cache_etag",
        probe=Probe(_CATALOG),
        baseline="realtime_cache_baseline",
    ),
    Scenario(
        name="realtime_cache_304",
        area="realtime",
        description="ETag only, client sends a matching If-None-Match (304)",
        factory=f"{_HERE}:cache_etag",
        probe=Probe(
            _CATALOG,
            headers={"if-none-match": catalog_etag()},
            expect_status=304,
        ),
        baseline="realtime_cache_baseline",
    ),
    Scenario(
        name="realtime_cache_memory_hit",
        area="realtime",
        description="+ ResponseCacheMiddleware, MemoryResponseCacheStore hit",
        factory=f"{_HERE}:cache_memory",
        probe=Probe(_CATALOG),
        baseline="realtime_cache_baseline",
    ),
    Scenario(
        name="realtime_cache_redis_hit",
        area="realtime",
        description="+ ResponseCacheMiddleware, RedisResponseCacheStore hit",
        factory=f"{_HERE}:cache_redis",
        probe=Probe(_CATALOG),
        services=("redis",),
        baseline="realtime_cache_baseline",
    ),
]

__all__: list[str] = [
    "CACHE_TTL_SECONDS",
    "CATALOG_SIZE",
    "PAD_SOURCE",
    "SCENARIOS",
    "SSE_CHANNEL",
    "CatalogItemSchema",
    "cache_baseline",
    "cache_etag",
    "cache_memory",
    "cache_redis",
    "catalog_etag",
    "sse_app",
    "websocket_app",
]
