"""The ``httpx`` transports behind :meth:`DependencyMetrics.transport`.

Kept apart from :mod:`tempest_fastapi_sdk.metrics.dependency` so ``httpx``
and :mod:`tempest_fastapi_sdk.core.timing` load only when a transport is
built: :mod:`tempest_fastapi_sdk.core.timing` imports the metrics package,
so importing it back at module level would be circular.
"""

from __future__ import annotations

import time

import httpx

from tempest_fastapi_sdk.core.timing import record_layer_timing
from tempest_fastapi_sdk.metrics.dependency import (
    DEPENDENCY_KEY_FAMILY,
    NO_STATUS_CLASS,
)
from tempest_fastapi_sdk.metrics.sink import (
    MetricOutcomeEnum,
    MetricSink,
    outcome_for_exception,
    report_sink_failure,
)

_SERVER_ERROR_MIN_STATUS: int = 500


def _record_exchange(
    sink: MetricSink,
    key: str,
    request: httpx.Request,
    elapsed_ms: float,
    response: httpx.Response | None,
    error: BaseException | None,
) -> None:
    """Record one request/response exchange.

    Adds the duration to the request's ``"dep"`` layer timing and writes it
    to ``sink``. A sink that raises is logged and swallowed, so a broken sink
    never turns into a failed HTTP call.

    Args:
        sink (MetricSink): The destination.
        key (str): The sink key, ``"dep.<name>"``.
        request (httpx.Request): The request sent.
        elapsed_ms (float): Wall-clock milliseconds until the response
            headers arrived or the transport raised.
        response (httpx.Response | None): The response, ``None`` when the
            transport raised.
        error (BaseException | None): What the transport raised, if anything.
    """
    record_layer_timing(DEPENDENCY_KEY_FAMILY, elapsed_ms)
    if response is None:
        outcome = outcome_for_exception(error)
        status_class = NO_STATUS_CLASS
    else:
        outcome = (
            MetricOutcomeEnum.ERROR
            if response.status_code >= _SERVER_ERROR_MIN_STATUS
            else MetricOutcomeEnum.OK
        )
        status_class = f"{response.status_code // 100}xx"
    try:
        sink.record(
            key,
            elapsed_ms,
            outcome=outcome.value,
            labels={
                "host": request.url.host,
                "method": request.method,
                "status_class": status_class,
            },
        )
    except Exception:
        report_sink_failure(sink)


class MeasuredAsyncTransport(httpx.AsyncBaseTransport):
    """Async transport that measures each request sent through ``inner``.

    Attributes:
        inner (httpx.AsyncBaseTransport): The transport doing the work.
        sink (MetricSink): Where each exchange is recorded.
        key (str): The sink key, ``"dep.<name>"``.
    """

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        *,
        sink: MetricSink,
        key: str,
    ) -> None:
        """Bind the wrapped transport and the destination.

        Args:
            inner (httpx.AsyncBaseTransport): The transport doing the work.
            sink (MetricSink): Where each exchange is recorded.
            key (str): The sink key.
        """
        self.inner: httpx.AsyncBaseTransport = inner
        self.sink: MetricSink = sink
        self.key: str = key

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Send ``request`` through ``inner`` and record how it went.

        Args:
            request (httpx.Request): The outgoing request.

        Returns:
            httpx.Response: What ``inner`` returned, untouched.

        Raises:
            BaseException: Whatever ``inner`` raised, after it is recorded.
        """
        started = time.perf_counter()
        response: httpx.Response | None = None
        error: BaseException | None = None
        try:
            response = await self.inner.handle_async_request(request)
        except BaseException as exc:
            error = exc
            raise
        finally:
            _record_exchange(
                self.sink,
                self.key,
                request,
                (time.perf_counter() - started) * 1000.0,
                response,
                error,
            )
        return response

    async def aclose(self) -> None:
        """Close ``inner``."""
        await self.inner.aclose()


class MeasuredSyncTransport(httpx.BaseTransport):
    """Sync transport that measures each request sent through ``inner``.

    Attributes:
        inner (httpx.BaseTransport): The transport doing the work.
        sink (MetricSink): Where each exchange is recorded.
        key (str): The sink key, ``"dep.<name>"``.
    """

    def __init__(
        self,
        inner: httpx.BaseTransport,
        *,
        sink: MetricSink,
        key: str,
    ) -> None:
        """Bind the wrapped transport and the destination.

        Args:
            inner (httpx.BaseTransport): The transport doing the work.
            sink (MetricSink): Where each exchange is recorded.
            key (str): The sink key.
        """
        self.inner: httpx.BaseTransport = inner
        self.sink: MetricSink = sink
        self.key: str = key

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Send ``request`` through ``inner`` and record how it went.

        Args:
            request (httpx.Request): The outgoing request.

        Returns:
            httpx.Response: What ``inner`` returned, untouched.

        Raises:
            BaseException: Whatever ``inner`` raised, after it is recorded.
        """
        started = time.perf_counter()
        response: httpx.Response | None = None
        error: BaseException | None = None
        try:
            response = self.inner.handle_request(request)
        except BaseException as exc:
            error = exc
            raise
        finally:
            _record_exchange(
                self.sink,
                self.key,
                request,
                (time.perf_counter() - started) * 1000.0,
                response,
                error,
            )
        return response

    def close(self) -> None:
        """Close ``inner``."""
        self.inner.close()
