"""``DependencyMetrics(per_name_layer=True)`` splits ``dep_ms`` by name (#1145)."""

from __future__ import annotations

import asyncio

import httpx
from fastapi import FastAPI

from tempest_fastapi_sdk.api import SlowRequestMiddleware, SlowRequestSample
from tempest_fastapi_sdk.core import (
    clear_layer_timings,
    get_layer_timings,
    start_layer_timings,
)
from tempest_fastapi_sdk.metrics import DependencyMetrics, RecordingSink


def _ok(request: httpx.Request) -> httpx.Response:
    """Answer every request with ``200``.

    Args:
        request (httpx.Request): The request.

    Returns:
        httpx.Response: An empty ``200``.
    """
    return httpx.Response(200, request=request)


async def _call_both(deps: DependencyMetrics) -> None:
    """Call one HTTP dependency and one tracked dependency.

    Args:
        deps (DependencyMetrics): The metrics under test.
    """
    transport = deps.transport("payments", inner=httpx.MockTransport(_ok))
    async with httpx.AsyncClient(transport=transport) as client:
        await client.get("https://api.payments.test/v1/charges")
    async with deps.track("llm", op="chat"):
        await asyncio.sleep(0.01)


class TestLayers:
    """What lands in the request's layer accumulator."""

    async def test_off_by_default_keeps_one_dep_layer(self) -> None:
        token = start_layer_timings()
        try:
            await _call_both(DependencyMetrics(RecordingSink()))
            timings = get_layer_timings()
        finally:
            clear_layer_timings(token)
        assert timings is not None
        assert set(timings) == {"dep"}

    async def test_on_adds_one_layer_per_name(self) -> None:
        token = start_layer_timings()
        try:
            await _call_both(DependencyMetrics(RecordingSink(), per_name_layer=True))
            timings = get_layer_timings()
        finally:
            clear_layer_timings(token)
        assert timings is not None
        assert set(timings) == {"dep", "dep.payments", "dep.llm"}
        assert timings["dep.llm"] >= 10.0
        assert timings["dep"] == timings["dep.payments"] + timings["dep.llm"]

    def test_sync_transport_and_sync_track(self) -> None:
        deps = DependencyMetrics(RecordingSink(), per_name_layer=True)
        token = start_layer_timings()
        try:
            transport = deps.sync_transport("geo", inner=httpx.MockTransport(_ok))
            with httpx.Client(transport=transport) as client:
                client.get("https://geo.test/")
            with deps.track("smtp", op="send"):
                pass
            timings = get_layer_timings()
        finally:
            clear_layer_timings(token)
        assert timings is not None
        assert set(timings) == {"dep", "dep.geo", "dep.smtp"}

    async def test_sink_series_are_unchanged(self) -> None:
        sink = RecordingSink()
        await _call_both(DependencyMetrics(sink, per_name_layer=True))
        assert [record.key for record in sink.records] == ["dep.payments", "dep.llm"]


async def test_slow_request_sample_carries_each_dependency() -> None:
    """The sample of a slow request says which dependency held the time."""
    deps = DependencyMetrics(RecordingSink(), per_name_layer=True)
    samples: list[SlowRequestSample] = []
    app = FastAPI()

    @app.get("/checkout")
    async def checkout() -> dict[str, str]:
        await _call_both(deps)
        return {"ok": "yes"}

    app.add_middleware(SlowRequestMiddleware, threshold_ms=0.0, on_slow=samples.append)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        await client.get("/checkout")
    layers = samples[0].layers
    assert {"dep_ms", "dep.payments_ms", "dep.llm_ms"} <= set(layers)
