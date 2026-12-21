"""Tests for :mod:`tempest_fastapi_sdk.metrics.sink`."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping

import httpx
import pytest
from pydantic import JsonValue

from tempest_fastapi_sdk.metrics import (
    SINK_LOGGER_NAME,
    FanOutSink,
    GaugeRecord,
    MetricOutcomeEnum,
    MetricRecord,
    MetricSink,
    RecordingSink,
    outcome_for_exception,
)


class _BrokenSink:
    """A sink whose every call raises, to prove failures are contained."""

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


class _APITimeoutError(Exception):
    """Mirror of an OpenAI-style client's timeout class, by name only."""


class TestOutcomeForException:
    @pytest.mark.parametrize(
        ("exc", "expected"),
        [
            (None, MetricOutcomeEnum.OK),
            (ValueError("x"), MetricOutcomeEnum.ERROR),
            (TimeoutError(), MetricOutcomeEnum.TIMEOUT),
            (httpx.ReadTimeout("slow"), MetricOutcomeEnum.TIMEOUT),
            (httpx.ConnectTimeout("slow"), MetricOutcomeEnum.TIMEOUT),
            (_APITimeoutError(), MetricOutcomeEnum.TIMEOUT),
            (httpx.ConnectError("refused"), MetricOutcomeEnum.ERROR),
            (asyncio.CancelledError(), MetricOutcomeEnum.CANCELLED),
            (KeyboardInterrupt(), MetricOutcomeEnum.ERROR),
        ],
    )
    def test_classifies(
        self, exc: BaseException | None, expected: MetricOutcomeEnum
    ) -> None:
        assert outcome_for_exception(exc) is expected

    def test_values_are_the_wire_strings(self) -> None:
        assert [member.value for member in MetricOutcomeEnum] == [
            "ok",
            "error",
            "timeout",
            "cancelled",
        ]


class TestRecordingSink:
    def test_is_a_metric_sink(self) -> None:
        assert isinstance(RecordingSink(), MetricSink)

    def test_keeps_calls_in_order(self) -> None:
        sink = RecordingSink()
        sink.record("llm.chat", 12.5)
        sink.record(
            "llm.chat",
            30.0,
            outcome="timeout",
            labels={"model": "m"},
            exemplar={"request_id": "r1", "tokens": 3},
        )
        sink.set_gauge("queue.depth", 4.0, labels={"queue": "q"})

        assert sink.records == [
            MetricRecord(key="llm.chat", duration_ms=12.5),
            MetricRecord(
                key="llm.chat",
                duration_ms=30.0,
                outcome="timeout",
                labels={"model": "m"},
                exemplar={"request_id": "r1", "tokens": 3},
            ),
        ]
        assert sink.gauges == [
            GaugeRecord(key="queue.depth", value=4.0, labels={"queue": "q"}),
        ]

    def test_copies_the_mappings(self) -> None:
        sink = RecordingSink()
        labels = {"model": "m"}
        sink.record("k", 1.0, labels=labels)
        labels["model"] = "changed"
        assert sink.records[0].labels == {"model": "m"}


class TestFanOutSink:
    def test_needs_a_sink(self) -> None:
        with pytest.raises(ValueError, match="at least one sink"):
            FanOutSink()

    def test_forwards_to_every_sink(self) -> None:
        first, second = RecordingSink(), RecordingSink()
        sink = FanOutSink(first, second)
        assert isinstance(sink, MetricSink)

        sink.record("k", 5.0, outcome="error", labels={"a": "b"}, exemplar={"x": 1})
        sink.set_gauge("g", 2.0)

        for target in (first, second):
            assert target.records == [
                MetricRecord(
                    key="k",
                    duration_ms=5.0,
                    outcome="error",
                    labels={"a": "b"},
                    exemplar={"x": 1},
                )
            ]
            assert target.gauges == [GaugeRecord(key="g", value=2.0)]

    def test_a_broken_sink_does_not_starve_the_rest(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        healthy = RecordingSink()
        sink = FanOutSink(_BrokenSink(), healthy)

        with caplog.at_level(logging.WARNING, logger=SINK_LOGGER_NAME):
            sink.record("k", 1.0)
            sink.set_gauge("g", 1.0)

        assert len(healthy.records) == 1
        assert len(healthy.gauges) == 1
        failures = [r for r in caplog.records if r.name == SINK_LOGGER_NAME]
        assert len(failures) == 2
        assert "_BrokenSink" in failures[0].getMessage()
        assert failures[0].exc_info is not None
