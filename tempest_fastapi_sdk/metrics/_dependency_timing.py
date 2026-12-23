"""The :meth:`DependencyMetrics.track` timer that also fills a per-name layer.

Kept apart from :mod:`tempest_fastapi_sdk.metrics.dependency` so that module
imports :mod:`tempest_fastapi_sdk.core.timing` only when a block is tracked.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from tempest_fastapi_sdk.core.timing import (
    DEFAULT_TIMING_LOGGER,
    TimedOperation,
    record_layer_timing,
)
from tempest_fastapi_sdk.metrics.sink import MetricSink


class NamedLayerTimedOperation(TimedOperation):
    """A dependency timer that adds each duration to a second layer.

    It is ``timed("dep", op=name, ...)`` as :meth:`DependencyMetrics.track`
    builds it, and it also adds the duration to ``name_layer``
    (``"dep.<name>"``), so a slow request sample tells one dependency from
    another.

    Attributes:
        name_layer (str): The extra layer, ``"dep.<name>"``.
    """

    def __init__(
        self,
        layer: str,
        name: str,
        *,
        name_layer: str,
        sink: MetricSink,
        labels: Mapping[str, str],
    ) -> None:
        """Configure the timer.

        Args:
            layer (str): The shared layer, ``"dep"``.
            name (str): The dependency's logical name, used as ``op``.
            name_layer (str): The extra layer, ``"dep.<name>"``.
            sink (MetricSink): Where each measurement is recorded.
            labels (Mapping[str, str]): Labels passed to the sink.
        """
        super().__init__(
            layer,
            name,
            threshold_ms=0.0,
            level=logging.DEBUG,
            error_level=logging.WARNING,
            logger_name=DEFAULT_TIMING_LOGGER,
            sink=sink,
            labels=labels,
            exemplar=None,
        )
        self.name_layer: str = name_layer

    def _finish(self, op: str, elapsed_ms: float, error: BaseException | None) -> None:
        """Record the measurement, then add it to :attr:`name_layer`.

        Args:
            op (str): The resolved operation name.
            elapsed_ms (float): Wall-clock duration in milliseconds.
            error (BaseException | None): What the block raised, if anything.
        """
        super()._finish(op, elapsed_ms, error)
        record_layer_timing(self.name_layer, elapsed_ms)


__all__: list[str] = ["NamedLayerTimedOperation"]
