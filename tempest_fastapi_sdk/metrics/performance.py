"""Start and stop the performance collectors together, in the right order.

Turning the collection on takes the same steps in every service's lifespan:
attach the :class:`~tempest_fastapi_sdk.db.QueryCounter` (and the
:class:`~tempest_fastapi_sdk.db.PoolMetrics` listeners), start the
:class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` flush loop and the
:class:`~tempest_fastapi_sdk.core.LoopLagMonitor`; on the way down, stop the
monitors, flush the store, and detach the listeners last. A single flag turns
it all off, to measure what the instrumentation itself costs under load.
:class:`PerformanceMetrics` holds those steps.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Protocol, Self


class AttachableCollector(Protocol):
    """A collector registered with :meth:`attach` and removed with :meth:`detach`.

    :class:`~tempest_fastapi_sdk.db.QueryCounter` and
    :class:`~tempest_fastapi_sdk.db.PoolMetrics` match it.
    """

    def attach(self) -> None:
        """Register the collector's listeners."""
        ...

    def detach(self) -> None:
        """Remove the collector's listeners."""
        ...


class BackgroundCollector(Protocol):
    """A collector with a background task: sync :meth:`start`, async :meth:`stop`.

    :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore` (whose ``stop``
    flushes the buffer) and :class:`~tempest_fastapi_sdk.core.LoopLagMonitor`
    match it.
    """

    def start(self) -> None:
        """Start the background task on the running loop."""
        ...

    async def stop(self) -> None:
        """Stop the background task."""
        ...


class PerformanceMetrics:
    """Start and stop the performance collectors of one process.

    :meth:`start` attaches every counter, then starts the store and the
    monitors. :meth:`stop` stops the monitors, then the store (its ``stop``
    flushes what is buffered, so the last requests reach Redis), and detaches
    the counters last, so nothing measured during the flush is lost. Both
    are idempotent, and with ``enabled=False`` both do nothing.

    Use it from the lifespan of the FastAPI app or of a worker, either with
    explicit calls or as ``async with metrics.lifespan():`` (also
    ``async with metrics:``).

    Example:

        >>> from tempest_fastapi_sdk.metrics import PerformanceMetrics
        >>> metrics = PerformanceMetrics(enabled=False)
        >>> metrics.start()
        >>> metrics.started
        False

    Attributes:
        store (BackgroundCollector | None): The latency store.
        counters (tuple[AttachableCollector, ...]): Listener-based
            collectors.
        monitors (tuple[BackgroundCollector, ...]): Other background
            collectors.
        enabled (bool): Whether :meth:`start` and :meth:`stop` act.
    """

    def __init__(
        self,
        *,
        store: BackgroundCollector | None = None,
        counters: Sequence[AttachableCollector] = (),
        monitors: Sequence[BackgroundCollector] = (),
        enabled: bool = True,
    ) -> None:
        """Group the collectors.

        Args:
            store (BackgroundCollector | None): The latency store, usually a
                :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore`.
            counters (Sequence[AttachableCollector]): Collectors with
                ``attach``/``detach`` (``QueryCounter``, ``PoolMetrics``).
                ``PoolMetrics`` is only attached: its gauge sampling loop
                is started by its own ``start``.
            monitors (Sequence[BackgroundCollector]): Other collectors with
                ``start``/``async stop`` (``LoopLagMonitor``).
            enabled (bool): ``False`` makes :meth:`start` and :meth:`stop`
                no-ops, leaving every collector untouched.
        """
        self.store: BackgroundCollector | None = store
        self.counters: tuple[AttachableCollector, ...] = tuple(counters)
        self.monitors: tuple[BackgroundCollector, ...] = tuple(monitors)
        self.enabled: bool = enabled
        self._started: bool = False

    @property
    def started(self) -> bool:
        """Whether the collectors are running.

        Returns:
            bool: ``True`` between :meth:`start` and :meth:`stop`; always
            ``False`` when disabled.
        """
        return self._started

    def start(self) -> None:
        """Attach the counters, then start the store and the monitors.

        Needs a running event loop (the store and the monitors schedule a
        task). Calling it again while started does nothing.
        """
        if not self.enabled or self._started:
            return
        for counter in self.counters:
            counter.attach()
        if self.store is not None:
            self.store.start()
        for monitor in self.monitors:
            monitor.start()
        self._started = True

    async def stop(self) -> None:
        """Stop the monitors, flush the store, then detach the counters.

        Every step runs even when an earlier one raises; the first error is
        raised after all of them ran. Calling it again, or before
        :meth:`start`, does nothing.

        Raises:
            Exception: The first error a collector raised while stopping.
        """
        if not self._started:
            return
        self._started = False
        errors: list[Exception] = []
        for monitor in reversed(self.monitors):
            try:
                await monitor.stop()
            except Exception as exc:
                errors.append(exc)
        if self.store is not None:
            try:
                await self.store.stop()
            except Exception as exc:
                errors.append(exc)
        for counter in reversed(self.counters):
            try:
                counter.detach()
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise errors[0]

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[Self]:
        """Run the collectors for the duration of the block.

        Compose it into a FastAPI lifespan (``async with
        metrics.lifespan(): yield``) or a worker's.

        Yields:
            Self: This object, started.
        """
        self.start()
        try:
            yield self
        finally:
            await self.stop()

    async def __aenter__(self) -> Self:
        """Start the collectors.

        Returns:
            Self: This object.
        """
        self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop the collectors.

        Args:
            exc_type (type[BaseException] | None): Exception type, if any.
            exc (BaseException | None): Exception, if any.
            traceback (TracebackType | None): Traceback, if any.
        """
        await self.stop()


__all__: list[str] = [
    "AttachableCollector",
    "BackgroundCollector",
    "PerformanceMetrics",
]
