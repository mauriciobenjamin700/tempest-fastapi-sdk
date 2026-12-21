"""A :class:`~tempest_fastapi_sdk.metrics.MetricSink` backed by ``prometheus-client``.

Each key becomes its own histogram (seconds) or gauge, registered lazily on
the first call for that key, on the registry you pass. ``prometheus-client``
is imported when a :class:`PrometheusSink` is built, so this module loads
without the ``[prometheus]`` extra.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from types import ModuleType

    from prometheus_client import CollectorRegistry, Gauge, Histogram
    from pydantic import JsonValue

OUTCOME_LABEL: Final[str] = "outcome"
"""Label every :class:`PrometheusSink` histogram carries, with the outcome."""

EXEMPLAR_MAX_CHARS: Final[int] = 128
"""OpenMetrics cap on an exemplar's combined label names and values.

Ported from prometheus_client's ``Histogram.observe`` exemplar validation
(``_validate_exemplar``), which raises ``ValueError`` above it.
"""

_INVALID_NAME_CHARS: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9_]+")
_LABEL_NAME: Final[re.Pattern[str]] = re.compile(r"^(?!__)[a-zA-Z_][a-zA-Z0-9_]*$")


def _render_exemplar(exemplar: Mapping[str, JsonValue]) -> dict[str, str] | None:
    """Render an exemplar the way ``prometheus_client`` accepts it, or drop it.

    ``Histogram.observe`` validates the exemplar only after it has counted the
    observation, so an invalid one would raise with the count already taken.
    Entries whose name is not a valid label name (``^[a-zA-Z_][a-zA-Z0-9_]*$``,
    not starting with ``__``) are left out, and the whole exemplar is dropped
    when the rest exceeds :data:`EXEMPLAR_MAX_CHARS`.

    Args:
        exemplar (Mapping[str, JsonValue]): The observation attributes.

    Returns:
        dict[str, str] | None: Names to ``str`` values, or ``None`` when
        nothing usable is left.
    """
    rendered = {
        name: str(value)
        for name, value in exemplar.items()
        if _LABEL_NAME.match(name) is not None
    }
    size = sum(len(name) + len(value) for name, value in rendered.items())
    if not rendered or size > EXEMPLAR_MAX_CHARS:
        return None
    return rendered


def _require_prometheus() -> ModuleType:
    """Import ``prometheus_client`` or raise a helpful error.

    Returns:
        ModuleType: The imported ``prometheus_client`` module.

    Raises:
        ImportError: When the ``[prometheus]`` extra is not installed.
    """
    try:
        import prometheus_client
    except ImportError as exc:
        raise ImportError(
            "PrometheusSink requires the optional [prometheus] extra. "
            "Install with: pip install tempest-fastapi-sdk[prometheus]",
        ) from exc
    return prometheus_client


def metric_name_for(namespace: str, key: str, suffix: str = "") -> str:
    """Turn a sink key into a valid Prometheus metric name.

    Every run of characters outside ``[a-zA-Z0-9_]`` becomes one ``_``, and
    leading/trailing underscores of the key are dropped:
    ``metric_name_for("app", "llm.chat", "_duration_seconds")`` is
    ``"app_llm_chat_duration_seconds"``.

    Args:
        namespace (str): Prefix joined with ``_``; empty for none.
        key (str): The sink key.
        suffix (str): Appended verbatim (``"_duration_seconds"``).

    Returns:
        str: The metric name.

    Raises:
        ValueError: When ``key`` has no character Prometheus accepts.
    """
    cleaned = _INVALID_NAME_CHARS.sub("_", key).strip("_")
    if not cleaned:
        raise ValueError(f"metric key {key!r} has no valid Prometheus name characters")
    prefix = f"{namespace}_" if namespace else ""
    name = f"{prefix}{cleaned}{suffix}"
    if name[0].isdigit():
        name = f"_{name}"
    return name


class PrometheusSink:
    """Write :class:`~tempest_fastapi_sdk.metrics.MetricSink` calls to Prometheus.

    * :meth:`record` observes ``duration_ms / 1000`` on the histogram
      ``<namespace>_<key>_duration_seconds``, labelled ``outcome`` plus the
      call's ``labels``.
    * :meth:`set_gauge` sets the gauge ``<namespace>_<key>``, labelled with
      the call's ``labels``.

    A key's label names are fixed by its first call, as Prometheus requires;
    a later call with a different set raises ``ValueError``. The SDK
    measurers catch that and log it, so a mismatched label never breaks the
    measured code.

    Example:

        >>> from prometheus_client import CollectorRegistry
        >>> from tempest_fastapi_sdk.metrics import PrometheusSink
        >>> registry = CollectorRegistry()
        >>> sink = PrometheusSink(registry, namespace="app")
        >>> sink.record("llm.chat", 250.0, labels={"model": "gpt"})
        >>> registry.get_sample_value(
        ...     "app_llm_chat_duration_seconds_count",
        ...     {"outcome": "ok", "model": "gpt"},
        ... )
        1.0

    Attributes:
        registry (CollectorRegistry): Where the metrics are registered.
        namespace (str): Metric name prefix.
    """

    def __init__(
        self,
        registry: CollectorRegistry,
        *,
        namespace: str = "tempest",
        buckets: Sequence[float] | None = None,
        key_buckets: Mapping[str, Sequence[float]] | None = None,
    ) -> None:
        """Bind the sink to a registry.

        Args:
            registry (CollectorRegistry): The registry to register on. Pass
                the one :func:`~tempest_fastapi_sdk.api.make_prometheus_registry`
                built and :func:`~tempest_fastapi_sdk.api.make_prometheus_router`
                scrapes; it is required so the series never land on a
                registry nobody scrapes.
            namespace (str): Prefix for every metric name. Defaults to
                ``"tempest"``.
            buckets (Sequence[float] | None): Histogram buckets in seconds for
                every key. ``None`` uses ``prometheus_client``'s defaults
                (5 ms to 10 s).
            key_buckets (Mapping[str, Sequence[float]] | None): Buckets in
                seconds for specific keys, overriding ``buckets`` (an LLM call
                needs buckets well past 10 s).

        Raises:
            ImportError: When the ``[prometheus]`` extra is not installed.
        """
        self._prometheus: ModuleType = _require_prometheus()
        self.registry: CollectorRegistry = registry
        self.namespace: str = namespace
        self._buckets: tuple[float, ...] | None = (
            tuple(buckets) if buckets is not None else None
        )
        self._key_buckets: dict[str, tuple[float, ...]] = {
            key: tuple(values) for key, values in (key_buckets or {}).items()
        }
        self._histograms: dict[str, tuple[Histogram, tuple[str, ...]]] = {}
        self._gauges: dict[str, tuple[Gauge, tuple[str, ...]]] = {}
        self._names: dict[str, str] = {}
        self._lock: threading.Lock = threading.Lock()

    def _claim_name(self, name: str, key: str) -> None:
        """Reserve ``name`` for ``key``, refusing a second key that maps to it.

        Args:
            name (str): The Prometheus metric name.
            key (str): The sink key it was derived from.

        Raises:
            ValueError: When another key already produced ``name``.
        """
        owner = self._names.setdefault(name, key)
        if owner != key:
            raise ValueError(
                f"metric keys {owner!r} and {key!r} both map to {name!r}",
            )

    def _histogram(self, key: str, label_names: tuple[str, ...]) -> Histogram:
        """Return the histogram for ``key``, creating it on first use.

        Args:
            key (str): The sink key.
            label_names (tuple[str, ...]): Sorted label names of this call.

        Returns:
            Histogram: The histogram, labelled ``outcome`` + ``label_names``.

        Raises:
            ValueError: When ``key`` was first used with other label names,
                or its name collides with another key's.
        """
        existing = self._histograms.get(key)
        if existing is None:
            with self._lock:
                existing = self._histograms.get(key)
                if existing is None:
                    name = metric_name_for(self.namespace, key, "_duration_seconds")
                    self._claim_name(name, key)
                    buckets = self._key_buckets.get(key, self._buckets)
                    extra: dict[str, tuple[float, ...]] = (
                        {} if buckets is None else {"buckets": buckets}
                    )
                    histogram: Histogram = self._prometheus.Histogram(
                        name,
                        f"Duration of {key} in seconds.",
                        (OUTCOME_LABEL, *label_names),
                        registry=self.registry,
                        **extra,
                    )
                    existing = (histogram, label_names)
                    self._histograms[key] = existing
        histogram, known = existing
        if known != label_names:
            raise ValueError(
                f"metric key {key!r} was first recorded with labels {list(known)}, "
                f"got {list(label_names)}",
            )
        return histogram

    def _gauge(self, key: str, label_names: tuple[str, ...]) -> Gauge:
        """Return the gauge for ``key``, creating it on first use.

        Args:
            key (str): The sink key.
            label_names (tuple[str, ...]): Sorted label names of this call.

        Returns:
            Gauge: The gauge, labelled ``label_names``.

        Raises:
            ValueError: When ``key`` was first used with other label names,
                or its name collides with another key's.
        """
        existing = self._gauges.get(key)
        if existing is None:
            with self._lock:
                existing = self._gauges.get(key)
                if existing is None:
                    name = metric_name_for(self.namespace, key)
                    self._claim_name(name, key)
                    gauge: Gauge = self._prometheus.Gauge(
                        name,
                        f"Current value of {key}.",
                        label_names,
                        registry=self.registry,
                    )
                    existing = (gauge, label_names)
                    self._gauges[key] = existing
        gauge, known = existing
        if known != label_names:
            raise ValueError(
                f"gauge key {key!r} was first set with labels {list(known)}, "
                f"got {list(label_names)}",
            )
        return gauge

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
        """Observe one duration on the key's histogram.

        The exemplar is attached as a Prometheus exemplar, values rendered
        with ``str``. Entries whose name is not a valid label name are left
        out, and an exemplar longer than :data:`EXEMPLAR_MAX_CHARS` is
        dropped whole, since ``prometheus_client`` would raise after counting.
        Exemplars only show in the OpenMetrics exposition format.

        Args:
            key (str): What was measured.
            duration_ms (float): Wall-clock duration in milliseconds.
            outcome (str): Value of the ``outcome`` label.
            labels (Mapping[str, str] | None): Extra labels; their names are
                fixed by the key's first call.
            exemplar (Mapping[str, JsonValue] | None): Attributes of this
                observation.

        Raises:
            ValueError: When ``labels`` has other names than the key's first
                call, uses the reserved ``outcome`` name, or the key's metric
                name collides with another key's.
        """
        values = dict(labels or {})
        if OUTCOME_LABEL in values:
            raise ValueError(f"label name {OUTCOME_LABEL!r} is reserved")
        histogram = self._histogram(key, tuple(sorted(values)))
        rendered = _render_exemplar(exemplar) if exemplar else None
        histogram.labels(**{OUTCOME_LABEL: str(outcome)}, **values).observe(
            duration_ms / 1000.0,
            exemplar=rendered,
        )

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Set the key's gauge.

        Args:
            key (str): The gauge name.
            value (float): Its current value.
            labels (Mapping[str, str] | None): Labels; their names are fixed
                by the key's first call.

        Raises:
            ValueError: When ``labels`` has other names than the key's first
                call, or the key's metric name collides with another key's.
        """
        values = dict(labels or {})
        gauge = self._gauge(key, tuple(sorted(values)))
        if values:
            gauge.labels(**values).set(value)
        else:
            gauge.set(value)


__all__: list[str] = [
    "EXEMPLAR_MAX_CHARS",
    "OUTCOME_LABEL",
    "PrometheusSink",
    "metric_name_for",
]
