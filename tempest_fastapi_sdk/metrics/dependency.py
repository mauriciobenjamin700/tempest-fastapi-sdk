"""Latency, status and timeouts per external dependency, in any :class:`MetricSink`.

:class:`DependencyMetrics` measures what a service waits on outside itself
(a payment gateway, a geocoder, object storage) under a **logical name**,
never under the URL, so a path or a query string never becomes a series:

* :meth:`DependencyMetrics.transport` and
  :meth:`DependencyMetrics.sync_transport` wrap an ``httpx`` transport. Being
  a transport and not an event hook is what lets a timeout or a refused
  connection, which never produce a response, still be counted.
* :meth:`DependencyMetrics.track` is a sync and async context manager for
  everything that is not ``httpx``: a blocking SDK run with
  :func:`asyncio.to_thread`, ``smtplib``, ``boto3``.

Every measurement goes to the sink under ``"dep.<name>"`` and is added to the
``"dep"`` entry of the current request's
:data:`~tempest_fastapi_sdk.core.timing.layer_timings_ctx`, so a slow request
sample shows how much of it was spent outside the service. With
``per_name_layer=True`` it is also added to a ``"dep.<name>"`` entry, so the
sample says which dependency held the time.

``httpx`` (a base dependency) is imported only when a transport is built,
and :mod:`tempest_fastapi_sdk.core.timing` only when :meth:`track` runs.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Final, Literal

from tempest_fastapi_sdk.metrics.sink import MetricSink

if TYPE_CHECKING:
    import httpx

    from tempest_fastapi_sdk.core.timing import TimedOperation

DEPENDENCY_KEY_FAMILY: Final[str] = "dep"
"""Family of every :class:`DependencyMetrics` key (``"dep.<name>"``).

It is also the layer the duration is added to in
:data:`~tempest_fastapi_sdk.core.timing.layer_timings_ctx`.
"""

NO_STATUS_CLASS: Final[str] = "none"
"""``status_class`` label of an HTTP call that ended without a response."""

_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

_DependencyKind = Literal["http", "track"]


def _validate_identifier(value: str, what: str) -> str:
    """Check that ``value`` is a short logical identifier.

    A dependency name ends up in a metric name and ``op`` in a label value,
    so both are restricted to letters, digits, ``_`` and ``-``: a URL, a
    path or a dotted key is refused before it can create one series per
    request.

    Args:
        value (str): The candidate identifier.
        what (str): What it is, for the error message.

    Returns:
        str: ``value`` unchanged.

    Raises:
        ValueError: When ``value`` is empty or has other characters.
    """
    if _NAME_PATTERN.match(value) is None:
        raise ValueError(
            f"{what} {value!r} must be a logical name made of letters, digits, "
            "'_' and '-' (not a URL or a path)",
        )
    return value


class DependencyMetrics:
    """Measure calls to external dependencies into one :class:`MetricSink`.

    Every call is recorded with :meth:`MetricSink.record` under the key
    ``"dep.<name>"``:

    * through :meth:`transport` / :meth:`sync_transport`, with the labels
      ``host``, ``method`` and ``status_class`` (``"2xx"``, ``"5xx"``, or
      :data:`NO_STATUS_CLASS` when no response came back);
    * through :meth:`track`, with the label ``op``.

    The ``outcome`` is a :class:`~tempest_fastapi_sdk.metrics.MetricOutcomeEnum`
    value: ``timeout`` for a timeout (``httpx.TimeoutException`` included),
    ``error`` for any other exception and for an HTTP ``5xx`` response,
    ``cancelled`` for a cancellation, and ``ok`` otherwise (a ``4xx`` is the
    dependency answering, so it is ``ok`` with its ``status_class``).

    A name is either an HTTP dependency or a tracked one: the two label sets
    differ, and a Prometheus histogram keeps the label names of its first
    call, so using one name for both raises ``ValueError`` when the second
    kind is requested.

    Example:

        >>> import httpx
        >>> from tempest_fastapi_sdk.metrics import DependencyMetrics, RecordingSink
        >>> sink = RecordingSink()
        >>> deps = DependencyMetrics(sink)
        >>> transport = deps.transport(
        ...     "payments",
        ...     inner=httpx.MockTransport(lambda request: httpx.Response(200)),
        ... )

    Attributes:
        sink (MetricSink): Where every measurement is recorded.
        per_name_layer (bool): Whether each duration is also added to the
            request's ``"dep.<name>"`` layer.
    """

    def __init__(self, sink: MetricSink, *, per_name_layer: bool = False) -> None:
        """Bind the destination.

        Args:
            sink (MetricSink): Where every measurement is recorded. A sink
                that raises is logged by
                :func:`~tempest_fastapi_sdk.metrics.report_sink_failure` and
                never reaches the measured call.
            per_name_layer (bool): Also add each duration to the request's
                ``"dep.<name>"`` layer, besides ``"dep"``. The slow request
                sample and the access log then carry ``dep_ms`` (the total)
                and one ``dep.<name>_ms`` per dependency the request
                called. Off by default: it adds one key per dependency to
                every sample and access log line.
        """
        self.sink: MetricSink = sink
        self.per_name_layer: bool = per_name_layer
        self._kinds: dict[str, _DependencyKind] = {}

    def _claim(self, name: str, kind: _DependencyKind) -> str:
        """Validate ``name`` and reserve it for ``kind``.

        Args:
            name (str): The dependency's logical name.
            kind (_DependencyKind): ``"http"`` or ``"track"``.

        Returns:
            str: The sink key, ``"dep.<name>"``.

        Raises:
            ValueError: When ``name`` is not a logical name, or was already
                used with the other kind.
        """
        _validate_identifier(name, "dependency name")
        owner = self._kinds.setdefault(name, kind)
        if owner != kind:
            raise ValueError(
                f"dependency {name!r} is already measured as {owner!r}; "
                f"give the {kind!r} measurement another name, since the two "
                "carry different labels",
            )
        return f"{DEPENDENCY_KEY_FAMILY}.{name}"

    def transport(
        self,
        name: str,
        *,
        inner: httpx.AsyncBaseTransport | None = None,
    ) -> httpx.AsyncBaseTransport:
        """Wrap an async ``httpx`` transport so every request is measured.

        Pass the result as ``transport=`` to :class:`httpx.AsyncClient` or to
        :class:`~tempest_fastapi_sdk.utils.HTTPClient`. Each request that
        reaches the transport is one measurement, so every retry of
        ``HTTPClient`` is counted on its own. The duration runs until the
        response headers arrive (or the call raises); reading a streamed
        body afterwards is not included.

        ``httpx`` applies the client's ``verify``, ``limits`` and ``http2``
        only to a transport it builds itself, so with a custom transport
        those settings go on ``inner``
        (``httpx.AsyncHTTPTransport(verify=False)``).

        Args:
            name (str): Logical name of the dependency (``"payments"``);
                letters, digits, ``_`` and ``-``.
            inner (httpx.AsyncBaseTransport | None): The transport that
                does the work. ``None`` builds an
                ``httpx.AsyncHTTPTransport()``.

        Returns:
            httpx.AsyncBaseTransport: The measuring transport. Closing it
            closes ``inner``.

        Raises:
            ValueError: When ``name`` is not a logical name or is already
                used by :meth:`track`.
        """
        key = self._claim(name, "http")
        import httpx

        from tempest_fastapi_sdk.metrics._httpx_transport import MeasuredAsyncTransport

        return MeasuredAsyncTransport(
            inner if inner is not None else httpx.AsyncHTTPTransport(),
            sink=self.sink,
            key=key,
            name_layer=key if self.per_name_layer else None,
        )

    def sync_transport(
        self,
        name: str,
        *,
        inner: httpx.BaseTransport | None = None,
    ) -> httpx.BaseTransport:
        """Wrap a sync ``httpx`` transport so every request is measured.

        The :class:`httpx.Client` counterpart of :meth:`transport`, with the
        same key, labels and outcomes.

        Args:
            name (str): Logical name of the dependency.
            inner (httpx.BaseTransport | None): The transport that does the
                work. ``None`` builds an ``httpx.HTTPTransport()``.

        Returns:
            httpx.BaseTransport: The measuring transport. Closing it closes
            ``inner``.

        Raises:
            ValueError: When ``name`` is not a logical name or is already
                used by :meth:`track`.
        """
        key = self._claim(name, "http")
        import httpx

        from tempest_fastapi_sdk.metrics._httpx_transport import MeasuredSyncTransport

        return MeasuredSyncTransport(
            inner if inner is not None else httpx.HTTPTransport(),
            sink=self.sink,
            key=key,
            name_layer=key if self.per_name_layer else None,
        )

    def track(self, name: str, *, op: str) -> TimedOperation:
        """Measure a block that calls a dependency without ``httpx``.

        Use it as ``with deps.track(...)`` around a blocking client, or as
        ``async with deps.track(...)`` around ``await asyncio.to_thread(...)``
        or an async client of another library. It is
        :func:`~tempest_fastapi_sdk.core.timing.timed` with
        ``layer="dep"`` and ``op=name``: the block also gets the
        ``"dep.<name>"`` span (with ``[otel]``) and a ``tempest.timing`` log
        record at ``DEBUG`` (``WARNING`` when it raises).

        Args:
            name (str): Logical name of the dependency (``"object-storage"``).
            op (str): The operation, recorded as the ``op`` label
                (``"put_object"``); keep it to a fixed set of values.

        Returns:
            TimedOperation: A fresh sync and async context manager; build one
            per block.

        Raises:
            ValueError: When ``name`` or ``op`` is not a logical name, or
                ``name`` is already used by :meth:`transport`.
        """
        key = self._claim(name, "track")
        _validate_identifier(op, "dependency op")
        from tempest_fastapi_sdk.core.timing import timed

        if not self.per_name_layer:
            return timed(
                DEPENDENCY_KEY_FAMILY,
                op=name,
                level=logging.DEBUG,
                error_level=logging.WARNING,
                sink=self.sink,
                labels={"op": op},
            )
        from tempest_fastapi_sdk.metrics._dependency_timing import (
            NamedLayerTimedOperation,
        )

        return NamedLayerTimedOperation(
            DEPENDENCY_KEY_FAMILY,
            name,
            name_layer=key,
            sink=self.sink,
            labels={"op": op},
        )


__all__: list[str] = [
    "DEPENDENCY_KEY_FAMILY",
    "NO_STATUS_CLASS",
    "DependencyMetrics",
]
