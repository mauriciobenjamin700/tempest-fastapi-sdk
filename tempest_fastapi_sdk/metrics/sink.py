"""The metric sink protocol and the backend-free sinks.

A :class:`MetricSink` is the one destination every SDK measurer writes to:
:func:`~tempest_fastapi_sdk.core.timing.timed` (decorator and context
manager) and :class:`~tempest_fastapi_sdk.tasks.TaskMetrics`. Point them all
at the same sink and an HTTP route, a background task, and a call to an
external provider land side by side in one store.

Both members are **synchronous and do no I/O**: they run inside the measured
code path, so an implementation buffers in memory and ships the buffer from
its own flush loop. A sink that awaited a network round trip there would add
its own latency to the number it records.

This module imports nothing outside the standard library, so it loads
without any extra.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

if TYPE_CHECKING:
    from pydantic import JsonValue

SINK_LOGGER_NAME: Final[str] = "tempest.metrics"
"""Logger that reports a sink raising inside :class:`FanOutSink` or a measurer."""

_TIMEOUT_NAME_MARKER: Final[str] = "Timeout"


class MetricOutcomeEnum(StrEnum):
    """How a measured operation ended, as passed to :meth:`MetricSink.record`.

    Attributes:
        OK: The operation returned normally.
        ERROR: The operation raised an exception that is not a timeout or a
            cancellation.
        TIMEOUT: The operation raised a timeout (see
            :func:`outcome_for_exception`).
        CANCELLED: The operation was cancelled (:class:`asyncio.CancelledError`).
    """

    OK = "ok"
    ERROR = "error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


def outcome_for_exception(exc: BaseException | None) -> MetricOutcomeEnum:
    """Classify how an operation ended from the exception it raised.

    A timeout is any exception whose class, or one of its bases, has
    ``Timeout`` in its name. That covers :class:`TimeoutError` (which
    ``asyncio.timeout`` raises), ``httpx.TimeoutException`` and its
    ``ReadTimeout``/``ConnectTimeout`` subclasses, and the
    ``APITimeoutError`` of OpenAI-style clients, none of which share a base
    class beyond ``Exception``.

    Args:
        exc (BaseException | None): The exception the operation raised, or
            ``None`` when it returned normally.

    Returns:
        MetricOutcomeEnum: ``OK`` for ``None``, ``CANCELLED`` for
        :class:`asyncio.CancelledError`, ``TIMEOUT`` for a timeout, and
        ``ERROR`` for anything else.
    """
    if exc is None:
        return MetricOutcomeEnum.OK
    if isinstance(exc, asyncio.CancelledError):
        return MetricOutcomeEnum.CANCELLED
    if any(_TIMEOUT_NAME_MARKER in cls.__name__ for cls in type(exc).__mro__):
        return MetricOutcomeEnum.TIMEOUT
    return MetricOutcomeEnum.ERROR


@runtime_checkable
class MetricSink(Protocol):
    """Destination for durations and gauges measured anywhere in a service.

    Both members are synchronous and must not do I/O: they are called from
    the measured code path (a request, a task, an external call). Buffer in
    memory and flush from your own loop.

    The required parameters are positional-only, so an implementation may
    name them whatever it likes; the optional ones are keyword-only and part
    of the contract by name.
    """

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
        """Record one measured duration.

        Args:
            key (str): What was measured. The SDK measurers write
                ``"<family>.<name>"`` (``"llm.chat"``, ``"tasks.send_email"``),
                so the part before the first dot groups related keys.
            duration_ms (float): Wall-clock duration in milliseconds.
            outcome (str): How it ended; a :class:`MetricOutcomeEnum` value
                when the SDK records it.
            labels (Mapping[str, str] | None): Extra low-cardinality
                dimensions (model name, provider).
            exemplar (Mapping[str, JsonValue] | None): Free attributes of this
                one observation (a request id, a principal id), for a sink
                that keeps a sample of the slowest call.
        """
        ...

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Set the current value of a gauge.

        Args:
            key (str): The gauge name.
            value (float): Its current value.
            labels (Mapping[str, str] | None): Extra low-cardinality
                dimensions.
        """
        ...


def report_sink_failure(sink: MetricSink, logger_name: str = SINK_LOGGER_NAME) -> None:
    """Log the exception being handled as a failure of ``sink``.

    Call it from an ``except Exception`` block around a sink call: a broken
    sink is logged at ``WARNING`` with the traceback and never propagates
    into the measured code.

    Args:
        sink (MetricSink): The sink that raised.
        logger_name (str): Logger receiving the record. Defaults to
            :data:`SINK_LOGGER_NAME`.
    """
    logging.getLogger(logger_name).warning(
        "Metric sink %s raised; the measurement was dropped.",
        type(sink).__name__,
        exc_info=True,
    )


class FanOutSink:
    """Forward every call to several sinks, in order.

    Use it to send the same measurements to Prometheus and to another store
    at once. A sink that raises is logged (see :func:`report_sink_failure`)
    and the remaining sinks still receive the call.

    Example:

        >>> from tempest_fastapi_sdk.metrics import FanOutSink, RecordingSink
        >>> first, second = RecordingSink(), RecordingSink()
        >>> sink = FanOutSink(first, second)
        >>> sink.record("llm.chat", 12.5)
        >>> len(first.records), len(second.records)
        (1, 1)

    Attributes:
        sinks (tuple[MetricSink, ...]): The destinations, in call order.
    """

    def __init__(self, *sinks: MetricSink) -> None:
        """Bind the destinations.

        Args:
            *sinks (MetricSink): The sinks every call is forwarded to.

        Raises:
            ValueError: When no sink is given.
        """
        if not sinks:
            raise ValueError("FanOutSink needs at least one sink")
        self.sinks: tuple[MetricSink, ...] = sinks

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
        """Forward one duration to every sink.

        Args:
            key (str): What was measured.
            duration_ms (float): Wall-clock duration in milliseconds.
            outcome (str): How it ended.
            labels (Mapping[str, str] | None): Extra dimensions.
            exemplar (Mapping[str, JsonValue] | None): Attributes of this
                observation.
        """
        for sink in self.sinks:
            try:
                sink.record(
                    key,
                    duration_ms,
                    outcome=outcome,
                    labels=labels,
                    exemplar=exemplar,
                )
            except Exception:
                report_sink_failure(sink)

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Forward one gauge value to every sink.

        Args:
            key (str): The gauge name.
            value (float): Its current value.
            labels (Mapping[str, str] | None): Extra dimensions.
        """
        for sink in self.sinks:
            try:
                sink.set_gauge(key, value, labels=labels)
            except Exception:
                report_sink_failure(sink)


@dataclass(frozen=True)
class MetricRecord:
    """One call to :meth:`RecordingSink.record`.

    Attributes:
        key (str): What was measured.
        duration_ms (float): Wall-clock duration in milliseconds.
        outcome (str): How it ended.
        labels (dict[str, str]): Extra dimensions (empty when none).
        exemplar (dict[str, JsonValue]): Observation attributes (empty when
            none).
    """

    key: str
    duration_ms: float
    outcome: str = "ok"
    labels: dict[str, str] = field(default_factory=dict)
    exemplar: dict[str, JsonValue] = field(default_factory=dict)


@dataclass(frozen=True)
class GaugeRecord:
    """One call to :meth:`RecordingSink.set_gauge`.

    Attributes:
        key (str): The gauge name.
        value (float): The value set.
        labels (dict[str, str]): Extra dimensions (empty when none).
    """

    key: str
    value: float
    labels: dict[str, str] = field(default_factory=dict)


class RecordingSink:
    """Keep every call in memory, in order.

    Meant for tests: point the code under test at a ``RecordingSink`` and
    assert on :attr:`records` and :attr:`gauges`. It grows without bound, so
    it is not a production store.

    Attributes:
        records (list[MetricRecord]): Every recorded duration, oldest first.
        gauges (list[GaugeRecord]): Every gauge value set, oldest first.
    """

    def __init__(self) -> None:
        """Start with no records."""
        self.records: list[MetricRecord] = []
        self.gauges: list[GaugeRecord] = []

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
        """Append one duration to :attr:`records`.

        Args:
            key (str): What was measured.
            duration_ms (float): Wall-clock duration in milliseconds.
            outcome (str): How it ended.
            labels (Mapping[str, str] | None): Extra dimensions.
            exemplar (Mapping[str, JsonValue] | None): Attributes of this
                observation.
        """
        self.records.append(
            MetricRecord(
                key=key,
                duration_ms=duration_ms,
                outcome=str(outcome),
                labels=dict(labels or {}),
                exemplar=dict(exemplar or {}),
            ),
        )

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Append one gauge value to :attr:`gauges`.

        Args:
            key (str): The gauge name.
            value (float): Its current value.
            labels (Mapping[str, str] | None): Extra dimensions.
        """
        self.gauges.append(GaugeRecord(key=key, value=value, labels=dict(labels or {})))


__all__: list[str] = [
    "SINK_LOGGER_NAME",
    "FanOutSink",
    "GaugeRecord",
    "MetricOutcomeEnum",
    "MetricRecord",
    "MetricSink",
    "RecordingSink",
    "outcome_for_exception",
    "report_sink_failure",
]
