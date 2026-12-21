"""Tests for ``timed`` as a context manager and its metric sink."""

from __future__ import annotations

import asyncio
import logging

import pytest
from opentelemetry import trace as otel_trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from tempest_fastapi_sdk.core import (
    TimedOperation,
    clear_layer_timings,
    get_layer_timings,
    instrument_layer,
    start_layer_timings,
    timed,
)
from tempest_fastapi_sdk.metrics import (
    SINK_LOGGER_NAME,
    MetricOutcomeEnum,
    MetricRecord,
    RecordingSink,
)

TEST_LOGGER = "tempest.timing.context.test"


class _BrokenSink(RecordingSink):
    """A sink whose ``record`` raises, to prove the measured code is shielded."""

    def record(self, *args: object, **kwargs: object) -> None:
        """Raise on every duration."""
        raise RuntimeError("store down")


class TestContextManager:
    def test_sync_block_records_into_the_sink(self) -> None:
        sink = RecordingSink()
        with timed(
            "llm",
            op="chat",
            sink=sink,
            labels={"model": "m1"},
            exemplar={"request_id": "r1"},
            logger_name=TEST_LOGGER,
        ) as timer:
            assert isinstance(timer, TimedOperation)

        assert len(sink.records) == 1
        record = sink.records[0]
        assert record.key == "llm.chat"
        assert record.outcome == "ok"
        assert record.labels == {"model": "m1"}
        assert record.exemplar == {"request_id": "r1"}
        assert timer.elapsed_ms == record.duration_ms
        assert timer.outcome is MetricOutcomeEnum.OK

    async def test_async_block_measures_the_await(self) -> None:
        sink = RecordingSink()
        async with timed("llm", op="chat", sink=sink, logger_name=TEST_LOGGER):
            await asyncio.sleep(0.02)

        assert sink.records[0].key == "llm.chat"
        assert sink.records[0].duration_ms >= 20.0

    async def test_error_propagates_and_is_recorded(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        sink = RecordingSink()
        with (
            caplog.at_level(logging.INFO, logger=TEST_LOGGER),
            pytest.raises(ValueError, match="bad"),
        ):
            async with timed("llm", op="chat", sink=sink, logger_name=TEST_LOGGER):
                raise ValueError("bad")

        assert sink.records[0].outcome == "error"
        logged = [r for r in caplog.records if r.name == TEST_LOGGER]
        assert len(logged) == 1
        assert logged[0].levelno == logging.ERROR
        assert logged[0].__dict__["outcome"] == "error"
        assert logged[0].__dict__["error"] == "ValueError"

    async def test_timeout_is_its_own_outcome(self) -> None:
        sink = RecordingSink()
        timer = timed("llm", op="chat", sink=sink, logger_name=TEST_LOGGER)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.01):
                async with timer:
                    await asyncio.sleep(1)

        assert sink.records[0].outcome == "cancelled"
        assert timer.outcome is MetricOutcomeEnum.CANCELLED

        with pytest.raises(TimeoutError):
            async with timed("llm", op="chat", sink=sink, logger_name=TEST_LOGGER):
                async with asyncio.timeout(0.01):
                    await asyncio.sleep(1)
        assert sink.records[1].outcome == "timeout"

    def test_block_feeds_the_layer_accumulator(self) -> None:
        token = start_layer_timings()
        try:
            with timed("external", op="geocode", logger_name=TEST_LOGGER):
                pass
            with timed("external", op="geocode", logger_name=TEST_LOGGER):
                pass
            timings = get_layer_timings()
        finally:
            clear_layer_timings(token)

        assert timings is not None
        assert set(timings) == {"external"}

    def test_block_form_needs_op(self) -> None:
        with pytest.raises(ValueError, match="needs op="), timed("llm"):
            pass

    def test_one_instance_times_one_block_at_a_time(self) -> None:
        timer = timed("llm", op="chat", logger_name=TEST_LOGGER)
        with timer, pytest.raises(RuntimeError, match="already timing"), timer:
            pass
        with timer:
            pass
        assert timer.outcome is MetricOutcomeEnum.OK

    def test_exemplar_can_be_filled_inside_the_block(self) -> None:
        sink = RecordingSink()
        with timed("llm", op="chat", sink=sink, logger_name=TEST_LOGGER) as timer:
            timer.exemplar["response_id"] = "resp-1"
        assert sink.records[0].exemplar == {"response_id": "resp-1"}

    def test_broken_sink_is_logged_not_raised(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME),
            timed("llm", op="chat", sink=_BrokenSink(), logger_name=TEST_LOGGER),
        ):
            result = 1 + 1

        assert result == 2
        failures = [r for r in caplog.records if r.name == SINK_LOGGER_NAME]
        assert len(failures) == 1
        assert failures[0].exc_info is not None

    def test_block_opens_a_span(self, monkeypatch: pytest.MonkeyPatch) -> None:
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        monkeypatch.setattr(otel_trace, "get_tracer", provider.get_tracer)

        try:
            with timed("llm", op="chat", logger_name=TEST_LOGGER):
                pass
            with (
                pytest.raises(KeyError),
                timed("llm", op="fail", logger_name=TEST_LOGGER),
            ):
                raise KeyError("x")
        finally:
            provider.shutdown()

        spans = exporter.get_finished_spans()
        assert [span.name for span in spans] == ["llm.chat", "llm.fail"]
        assert dict(spans[0].attributes or {}) == {
            "tempest.layer": "llm",
            "tempest.op": "chat",
        }
        assert spans[1].status.status_code == otel_trace.StatusCode.ERROR
        assert [event.name for event in spans[1].events] == ["exception"]


class TestDecoratorSink:
    async def test_decorator_records_every_call_regardless_of_threshold(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        sink = RecordingSink()

        @timed("service", sink=sink, threshold_ms=10_000.0, logger_name=TEST_LOGGER)
        async def fetch(item_id: int) -> int:
            return item_id

        with caplog.at_level(logging.INFO, logger=TEST_LOGGER):
            assert await fetch(1) == 1
            assert await fetch(2) == 2

        assert [r.key for r in sink.records] == [
            "service.TestDecoratorSink.test_decorator_records_every_call_regardless_of_threshold.<locals>.fetch",
        ] * 2
        assert [r for r in caplog.records if r.name == TEST_LOGGER] == []

    def test_sync_decorator_timeout_outcome(self) -> None:
        sink = RecordingSink()

        @timed("external", "call", sink=sink, logger_name=TEST_LOGGER)
        def call() -> None:
            raise TimeoutError

        with pytest.raises(TimeoutError):
            call()
        assert sink.records == [
            MetricRecord(
                key="external.call",
                duration_ms=sink.records[0].duration_ms,
                outcome="timeout",
            )
        ]

    async def test_instrument_layer_passes_the_sink(self) -> None:
        sink = RecordingSink()

        @instrument_layer(
            "service", sink=sink, labels={"svc": "orders"}, logger_name=TEST_LOGGER
        )
        class OrderService:
            async def place(self) -> str:
                return "ok"

        assert await OrderService().place() == "ok"
        assert sink.records[0].key == "service.OrderService.place"
        assert sink.records[0].labels == {"svc": "orders"}
