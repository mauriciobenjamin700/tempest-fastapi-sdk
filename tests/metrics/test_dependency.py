"""Tests for :mod:`tempest_fastapi_sdk.metrics.dependency`."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping

import httpx
import pytest
from prometheus_client import CollectorRegistry
from pydantic import JsonValue

from tempest_fastapi_sdk.core import (
    clear_layer_timings,
    get_layer_timings,
    start_layer_timings,
)
from tempest_fastapi_sdk.metrics import (
    DEPENDENCY_KEY_FAMILY,
    NO_STATUS_CLASS,
    SINK_LOGGER_NAME,
    DependencyMetrics,
    MetricRecord,
    PrometheusSink,
    RecordingSink,
)
from tempest_fastapi_sdk.utils import HTTPClient, RetryPolicy

URL: str = "https://api.payments.test/v1/charges/123?secret=abc"


def _respond(status: int) -> Callable[[httpx.Request], httpx.Response]:
    """Build a MockTransport handler answering ``status``.

    Args:
        status (int): The status every request gets.

    Returns:
        Callable[[httpx.Request], httpx.Response]: The handler.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Answer every request with ``status``."""
        return httpx.Response(status, request=request)

    return handler


def _raise(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    """Build a MockTransport handler that raises ``exc``.

    Args:
        exc (Exception): What every request raises.

    Returns:
        Callable[[httpx.Request], httpx.Response]: The handler.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Raise ``exc`` for every request."""
        raise exc

    return handler


class _BrokenSink:
    """A sink whose every call raises."""

    def record(
        self,
        key: str,
        duration_ms: float,
        /,
        *,
        outcome: str = "ok",
        labels: Mapping[str, str] | None = None,
        exemplar: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Raise on every duration."""
        raise RuntimeError("store down")

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Raise on every gauge."""
        raise RuntimeError("store down")


async def _get(
    deps: DependencyMetrics, handler: Callable[[httpx.Request], httpx.Response]
) -> None:
    """Send one GET to :data:`URL` through a measured MockTransport.

    Args:
        deps (DependencyMetrics): The measurer.
        handler (Callable[[httpx.Request], httpx.Response]): The mock handler.
    """
    transport = deps.transport("payments", inner=httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=transport) as client:
        await client.get(URL)


class TestAsyncTransport:
    """The async transport records every exchange, with or without response."""

    async def test_success_records_ok_with_low_cardinality_labels(self) -> None:
        sink = RecordingSink()
        await _get(DependencyMetrics(sink), _respond(200))
        [record] = sink.records
        assert record.key == "dep.payments"
        assert record.outcome == "ok"
        assert record.labels == {
            "host": "api.payments.test",
            "method": "GET",
            "status_class": "2xx",
        }
        assert record.duration_ms >= 0.0
        assert "secret" not in repr(record)
        assert "/v1/charges" not in repr(record)

    async def test_client_error_is_ok_with_its_status_class(self) -> None:
        sink = RecordingSink()
        await _get(DependencyMetrics(sink), _respond(404))
        assert [(r.outcome, r.labels["status_class"]) for r in sink.records] == [
            ("ok", "4xx"),
        ]

    async def test_server_error_is_error(self) -> None:
        sink = RecordingSink()
        await _get(DependencyMetrics(sink), _respond(503))
        assert [(r.outcome, r.labels["status_class"]) for r in sink.records] == [
            ("error", "5xx"),
        ]

    async def test_timeout_is_recorded_without_response(self) -> None:
        sink = RecordingSink()
        with pytest.raises(httpx.ReadTimeout):
            await _get(DependencyMetrics(sink), _raise(httpx.ReadTimeout("slow")))
        [record] = sink.records
        assert record.outcome == "timeout"
        assert record.labels["status_class"] == NO_STATUS_CLASS

    async def test_connect_error_is_error_without_response(self) -> None:
        sink = RecordingSink()
        with pytest.raises(httpx.ConnectError):
            await _get(DependencyMetrics(sink), _raise(httpx.ConnectError("refused")))
        assert [(r.outcome, r.labels["status_class"]) for r in sink.records] == [
            ("error", NO_STATUS_CLASS),
        ]

    async def test_duration_includes_time_until_timeout(self) -> None:
        sink = RecordingSink()

        async def handler(request: httpx.Request) -> httpx.Response:
            """Wait, then time out."""
            await asyncio.sleep(0.05)
            raise httpx.ConnectTimeout("no answer", request=request)

        transport = DependencyMetrics(sink).transport(
            "payments",
            inner=httpx.MockTransport(handler),
        )
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(httpx.ConnectTimeout):
                await client.get(URL)
        assert sink.records[0].duration_ms >= 45.0

    async def test_streamed_body_is_not_part_of_the_duration(self) -> None:
        sink = RecordingSink()

        class _SlowStream(httpx.AsyncByteStream):
            """A body whose only chunk arrives after a delay."""

            async def __aiter__(self) -> AsyncIterator[bytes]:
                """Yield one chunk late."""
                await asyncio.sleep(0.2)
                yield b"done"

        class _Inner(httpx.AsyncBaseTransport):
            """Return headers immediately and a slow body."""

            async def handle_async_request(
                self, request: httpx.Request
            ) -> httpx.Response:
                """Answer 200 with the slow stream."""
                return httpx.Response(200, stream=_SlowStream(), request=request)

        transport = DependencyMetrics(sink).transport("payments", inner=_Inner())
        async with httpx.AsyncClient(transport=transport) as client:
            started = time.perf_counter()
            response = await client.get(URL)
            total_ms = (time.perf_counter() - started) * 1000.0
        assert response.content == b"done"
        assert total_ms >= 190.0
        assert sink.records[0].duration_ms < 100.0

    async def test_adds_to_the_request_layer_timings(self) -> None:
        sink = RecordingSink()
        token = start_layer_timings()
        try:
            await _get(DependencyMetrics(sink), _respond(200))
            timings = get_layer_timings()
        finally:
            clear_layer_timings(token)
        assert timings is not None
        assert timings[DEPENDENCY_KEY_FAMILY] == pytest.approx(
            sink.records[0].duration_ms
        )

    async def test_broken_sink_never_breaks_the_call(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        transport = DependencyMetrics(_BrokenSink()).transport(
            "payments",
            inner=httpx.MockTransport(_respond(200)),
        )
        with caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME):
            async with httpx.AsyncClient(transport=transport) as client:
                response = await client.get(URL)
        assert response.status_code == 200
        assert any("_BrokenSink" in r.getMessage() for r in caplog.records)

    async def test_closing_closes_inner(self) -> None:
        closed: list[bool] = []

        class _Inner(httpx.AsyncBaseTransport):
            """Remember being closed."""

            async def aclose(self) -> None:
                """Record the close."""
                closed.append(True)

        transport = DependencyMetrics(RecordingSink()).transport(
            "payments", inner=_Inner()
        )
        async with httpx.AsyncClient(transport=transport):
            pass
        assert closed == [True]

    async def test_default_inner_is_a_real_http_transport(self) -> None:
        transport = DependencyMetrics(RecordingSink()).transport("payments")
        assert isinstance(transport, httpx.AsyncBaseTransport)
        assert isinstance(getattr(transport, "inner", None), httpx.AsyncHTTPTransport)
        await transport.aclose()


class TestHTTPClient:
    """``HTTPClient(transport=...)`` takes the measuring transport as is."""

    async def test_every_retry_attempt_is_one_measurement(self) -> None:
        sink = RecordingSink()
        statuses = iter([503, 200])

        def handler(request: httpx.Request) -> httpx.Response:
            """Fail once, then succeed."""
            return httpx.Response(next(statuses), request=request)

        transport = DependencyMetrics(sink).transport(
            "payments",
            inner=httpx.MockTransport(handler),
        )
        policy = RetryPolicy(max_attempts=2, backoff_initial_seconds=0.0)
        async with HTTPClient(retry_policy=policy, transport=transport) as client:
            response = await client.get(URL)
        assert response.status_code == 200
        assert [(r.outcome, r.labels["status_class"]) for r in sink.records] == [
            ("error", "5xx"),
            ("ok", "2xx"),
        ]


class TestSyncTransport:
    """The sync transport mirrors the async one."""

    def test_success_and_timeout(self) -> None:
        sink = RecordingSink()
        deps = DependencyMetrics(sink)
        ok = deps.sync_transport("geocoder", inner=httpx.MockTransport(_respond(200)))
        with httpx.Client(transport=ok) as client:
            client.post("https://geo.test/search")
        slow = deps.sync_transport(
            "geocoder",
            inner=httpx.MockTransport(_raise(httpx.ReadTimeout("slow"))),
        )
        with httpx.Client(transport=slow) as client, pytest.raises(httpx.ReadTimeout):
            client.get("https://geo.test/search")
        assert [(r.key, r.outcome, r.labels) for r in sink.records] == [
            (
                "dep.geocoder",
                "ok",
                {"host": "geo.test", "method": "POST", "status_class": "2xx"},
            ),
            (
                "dep.geocoder",
                "timeout",
                {"host": "geo.test", "method": "GET", "status_class": NO_STATUS_CLASS},
            ),
        ]


class TestTrack:
    """``track`` measures blocks for clients that are not httpx."""

    def test_sync_block(self) -> None:
        sink = RecordingSink()
        deps = DependencyMetrics(sink)
        with deps.track("smtp", op="send"):
            time.sleep(0.01)
        [record] = sink.records
        assert (record.key, record.outcome, record.labels) == (
            "dep.smtp",
            "ok",
            {"op": "send"},
        )
        assert record.duration_ms >= 9.0

    async def test_async_block_around_to_thread(self) -> None:
        sink = RecordingSink()
        deps = DependencyMetrics(sink)
        token = start_layer_timings()
        try:
            async with deps.track("object-storage", op="put_object"):
                await asyncio.to_thread(time.sleep, 0.01)
            timings = get_layer_timings()
        finally:
            clear_layer_timings(token)
        [record] = sink.records
        assert (record.key, record.outcome, record.labels) == (
            "dep.object-storage",
            "ok",
            {"op": "put_object"},
        )
        assert timings is not None
        assert timings[DEPENDENCY_KEY_FAMILY] == pytest.approx(record.duration_ms)

    async def test_outcomes_of_a_failing_block(self) -> None:
        sink = RecordingSink()
        deps = DependencyMetrics(sink)
        with pytest.raises(TimeoutError):
            async with deps.track("object-storage", op="get_object"):
                raise TimeoutError
        with pytest.raises(OSError), deps.track("object-storage", op="get_object"):
            raise OSError("reset")
        assert [r.outcome for r in sink.records] == ["timeout", "error"]

    def test_success_logs_at_debug_only(self, caplog: pytest.LogCaptureFixture) -> None:
        deps = DependencyMetrics(RecordingSink())
        with (
            caplog.at_level(logging.INFO, logger="tempest.timing"),
            deps.track(
                "smtp",
                op="send",
            ),
        ):
            pass
        assert caplog.records == []


class TestNames:
    """Names are logical identifiers, one kind each."""

    @pytest.mark.parametrize(
        "name",
        ["", "https://api.test", "api.test", "v1/charges", "-x", "pay ments"],
    )
    def test_rejects_non_logical_names(self, name: str) -> None:
        deps = DependencyMetrics(RecordingSink())
        with pytest.raises(ValueError, match="logical name"):
            deps.transport(name, inner=httpx.MockTransport(_respond(200)))
        with pytest.raises(ValueError, match="logical name"):
            deps.track(name, op="send")

    def test_rejects_non_logical_op(self) -> None:
        with pytest.raises(ValueError, match="dependency op"):
            DependencyMetrics(RecordingSink()).track("smtp", op="send/123")

    def test_one_name_is_one_kind(self) -> None:
        deps = DependencyMetrics(RecordingSink())
        deps.transport("payments", inner=httpx.MockTransport(_respond(200)))
        deps.sync_transport("payments", inner=httpx.MockTransport(_respond(200)))
        with pytest.raises(ValueError, match="already measured as 'http'"):
            deps.track("payments", op="charge")
        deps.track("smtp", op="send")
        with pytest.raises(ValueError, match="already measured as 'track'"):
            deps.transport("smtp")


class TestPrometheus:
    """The series land in a PrometheusSink with fixed label names."""

    async def test_transport_series(self) -> None:
        registry = CollectorRegistry()
        deps = DependencyMetrics(PrometheusSink(registry, namespace="app"))
        await _get(deps, _respond(200))
        with pytest.raises(httpx.ReadTimeout):
            await _get(deps, _raise(httpx.ReadTimeout("slow")))
        base = {"host": "api.payments.test", "method": "GET"}
        assert (
            registry.get_sample_value(
                "app_dep_payments_duration_seconds_count",
                {**base, "outcome": "ok", "status_class": "2xx"},
            )
            == 1.0
        )
        assert (
            registry.get_sample_value(
                "app_dep_payments_duration_seconds_count",
                {**base, "outcome": "timeout", "status_class": NO_STATUS_CLASS},
            )
            == 1.0
        )


def test_records_are_metric_records() -> None:
    sink = RecordingSink()
    with DependencyMetrics(sink).track("smtp", op="send"):
        pass
    assert isinstance(sink.records[0], MetricRecord)
