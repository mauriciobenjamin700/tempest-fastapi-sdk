"""Tests for :func:`tempest_fastapi_sdk.api.make_latency_router` (#1172)."""

from __future__ import annotations

import time

import fakeredis
import httpx
import pytest
from fastapi import Depends, FastAPI, Header, HTTPException

from tempest_fastapi_sdk.api import (
    LatencyMiddleware,
    RequestIDMiddleware,
    make_latency_router,
)
from tempest_fastapi_sdk.metrics import RedisLatencyStore


def _store(**options: int) -> RedisLatencyStore:
    """Build a store over a private fakeredis server.

    Args:
        **options (int): Forwarded to the store.

    Returns:
        RedisLatencyStore: The store.
    """
    client = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer())
    return RedisLatencyStore(client, **options)  # type: ignore[arg-type]


async def _require_admin(x_admin: str = Header(default="")) -> None:
    """Accept only ``X-Admin: yes``.

    Args:
        x_admin (str): The header.

    Raises:
        HTTPException: ``403`` otherwise.
    """
    if x_admin != "yes":
        raise HTTPException(status_code=403)


def _app(store: RedisLatencyStore, **options: object) -> FastAPI:
    """Build an app with two routes measured into ``store`` and the report.

    Args:
        store (RedisLatencyStore): The store.
        **options (object): Forwarded to the router factory.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()

    @app.get("/fast")
    async def fast() -> dict[str, str]:
        return {"ok": "yes"}

    @app.get("/slow/{i}")
    async def slow(i: int) -> dict[str, int]:
        time.sleep(0.02)
        return {"i": i}

    app.include_router(
        make_latency_router(
            store,
            dependencies=[Depends(_require_admin)],
            **options,  # type: ignore[arg-type]
        ),
        prefix="/api/metrics",
    )
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(LatencyMiddleware, sink=store, exempt_prefixes=("/api/metrics",))
    return app


async def _client(app: FastAPI) -> httpx.AsyncClient:
    """Build a client for ``app``.

    Args:
        app (FastAPI): The app.

    Returns:
        httpx.AsyncClient: The client.
    """
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    )


ADMIN: dict[str, str] = {"X-Admin": "yes"}


class TestReport:
    """What the report says."""

    async def test_routes_ranked_by_p95_with_the_worst_request_id(self) -> None:
        store = _store()
        store.record("dep.payments", 40.0)
        app = _app(store, dependency_names=["payments", "llm"])
        async with await _client(app) as client:
            await client.get("/fast")
            slow = await client.get("/slow/1")
            await store.flush()
            response = await client.get("/api/metrics/latency", headers=ADMIN)
        assert response.status_code == 200
        body = response.json()
        assert [entry["route"] for entry in body["routes"]] == ["/slow/{i}", "/fast"]
        assert body["routes"][0]["method"] == "GET"
        assert body["routes"][0]["count"] == 1
        assert body["routes"][0]["worst_request_id"] == slow.headers["x-request-id"]
        assert [entry["name"] for entry in body["dependencies"]] == ["payments", "llm"]
        assert body["dependencies"][0]["count"] == 1
        assert body["dependencies"][1] == {
            "name": "llm",
            "count": 0,
            "errors": 0,
            "mean_ms": None,
            "p50_ms": None,
            "p95_ms": None,
            "p99_ms": None,
            "max_ms": None,
            "worst_request_id": None,
        }
        assert body["pool_wait"] is None
        assert body["pool_hold"] is None
        assert body["loop_lag"] is None
        assert body["minutes"] == 60

    async def test_pool_and_loop_series(self) -> None:
        store = _store()
        store.record("pool.wait", 3.0)
        store.record("pool.hold", 9.0)
        store.record("loop.lag", 1.5)
        await store.flush()
        async with await _client(_app(store)) as client:
            body = (
                await client.get("/api/metrics/latency?minutes=5", headers=ADMIN)
            ).json()
        assert body["minutes"] == 5
        assert body["pool_wait"]["count"] == 1
        assert body["pool_hold"]["max_ms"] == 9.0
        assert body["loop_lag"]["count"] == 1


class TestDiscoveredDependencies:
    """Without ``dependency_names`` the report lists what the store holds (#1184)."""

    async def test_every_flushed_dependency_is_reported_in_key_order(self) -> None:
        store = _store()
        store.record("dep.payments", 40.0)
        store.record("dep.llm", 80.0, outcome="error")
        store.record("depot.other", 1.0)
        await store.flush()
        async with await _client(_app(store)) as client:
            body = (await client.get("/api/metrics/latency", headers=ADMIN)).json()
        assert [entry["name"] for entry in body["dependencies"]] == ["llm", "payments"]
        assert body["dependencies"][0]["errors"] == 1
        assert body["dependencies"][1]["count"] == 1

    async def test_no_dependency_measured_is_an_empty_list(self) -> None:
        async with await _client(_app(_store())) as client:
            body = (await client.get("/api/metrics/latency", headers=ADMIN)).json()
        assert body["dependencies"] == []

    async def test_an_explicit_list_is_a_filter_kept_in_its_order(self) -> None:
        store = _store()
        store.record("dep.payments", 40.0)
        store.record("dep.llm", 80.0)
        await store.flush()
        async with await _client(
            _app(store, dependency_names=["payments", "s3"])
        ) as client:
            body = (await client.get("/api/metrics/latency", headers=ADMIN)).json()
        assert [entry["name"] for entry in body["dependencies"]] == ["payments", "s3"]
        assert body["dependencies"][1]["count"] == 0

    async def test_an_empty_explicit_list_reports_no_dependency(self) -> None:
        store = _store()
        store.record("dep.payments", 40.0)
        await store.flush()
        async with await _client(_app(store, dependency_names=[])) as client:
            body = (await client.get("/api/metrics/latency", headers=ADMIN)).json()
        assert body["dependencies"] == []


class TestLimits:
    """The window is bounded and the route is gated."""

    async def test_minutes_above_the_ceiling_is_refused(self) -> None:
        store = _store(ttl_seconds=1800)
        async with await _client(_app(store)) as client:
            ok = await client.get("/api/metrics/latency?minutes=30", headers=ADMIN)
            refused = await client.get("/api/metrics/latency?minutes=31", headers=ADMIN)
        assert ok.status_code == 200
        assert refused.status_code == 422

    async def test_default_is_capped_at_the_ceiling(self) -> None:
        async with await _client(_app(_store(ttl_seconds=600))) as client:
            body = (await client.get("/api/metrics/latency", headers=ADMIN)).json()
        assert body["minutes"] == 10

    async def test_gate_runs(self) -> None:
        async with await _client(_app(_store())) as client:
            response = await client.get("/api/metrics/latency")
        assert response.status_code == 403

    def test_refuses_to_build_without_a_gate(self) -> None:
        with pytest.raises(ValueError, match="allow_unauthenticated"):
            make_latency_router(_store())
        with pytest.raises(ValueError, match="allow_unauthenticated"):
            make_latency_router(_store(), dependencies=[])
        make_latency_router(_store(), allow_unauthenticated=True)

    def test_max_minutes_beyond_the_ttl_is_refused(self) -> None:
        with pytest.raises(ValueError, match="TTL"):
            make_latency_router(
                _store(ttl_seconds=600),
                allow_unauthenticated=True,
                max_minutes=11,
            )
