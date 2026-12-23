"""Event loop lag monitor with watchdog stack capture.

This module exposes :class:`LoopLagMonitor`, a lightweight probe that runs one
periodic ``asyncio.sleep`` task on the event loop and reports the measured lag
in milliseconds to an optional :class:`~tempest_fastapi_sdk.metrics.MetricSink`.

When ``block_threshold_ms`` is set, a daemon watchdog thread waits until the
probe misses its expected deadline by that threshold and captures
``sys._current_frames()[loop_thread_id]`` **while the loop thread is still
blocked**. This approach avoids ``loop.set_debug(True)`` and
``slow_callback_duration``, which instrument every callback and handle on the
event loop and add continuous overhead even when the loop is healthy.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
import traceback
from collections.abc import Mapping
from contextlib import suppress
from types import FrameType, TracebackType
from typing import TYPE_CHECKING, Final, Self

from tempest_fastapi_sdk.metrics.sink import (
    MetricOutcomeEnum,
    MetricSink,
    report_sink_failure,
)

if TYPE_CHECKING:
    from pydantic import JsonValue

DEFAULT_LOOP_LAG_LOGGER: Final[str] = "tempest.loop_lag"
"""Default logger name used by :class:`LoopLagMonitor`."""

DEFAULT_LOOP_LAG_KEY: Final[str] = "loop.lag"
"""Sink key :class:`LoopLagMonitor` records under by default."""

DEFAULT_MAX_STACK_FRAMES: Final[int] = 20
"""Maximum number of frames kept in a watchdog warning message."""

DEFAULT_MAX_STACK_CHARS: Final[int] = 4000
"""Maximum character length of the formatted stack trace in a warning."""

_IDLE_WAIT_SLICE_S: Final[float] = 0.02


def _format_blocked_stack(frame: FrameType) -> tuple[str, str]:
    """Format and truncate the captured stack trace of a blocked loop thread.

    Args:
        frame (FrameType): Active frame obtained from ``sys._current_frames()``.

    Returns:
        tuple[str, str]: A pair ``(formatted_stack, top_frame_summary)``. The
        first element is ready to include in the warning log; the second is a
        short single-line summary suitable for a metric exemplar.
    """
    summary = traceback.extract_stack(frame, limit=DEFAULT_MAX_STACK_FRAMES)
    if summary:
        last = summary[-1]
        top_frame = f"{last.filename}:{last.lineno} in {last.name}"
    else:
        top_frame = (
            f"{frame.f_code.co_filename}:{frame.f_lineno} in {frame.f_code.co_name}"
        )
    rendered = "".join(traceback.format_list(summary)).rstrip()
    if len(rendered) > DEFAULT_MAX_STACK_CHARS:
        rendered = rendered[-DEFAULT_MAX_STACK_CHARS:]
        rendered = "... (truncated)\n" + rendered
    return rendered, top_frame


class LoopLagMonitor:
    """Measure event loop lag and log the stack that blocked the loop.

    The monitor runs a single probe task using ``asyncio.sleep(interval_s)``
    with no busy-waiting and records ``max(0.0, loop.time() - expected) * 1000``
    to ``sink`` on the event loop thread.

    When ``block_threshold_ms`` is not ``None``, a daemon watchdog thread
    monitors the probe deadline. If the loop has not advanced past the deadline
    plus ``block_threshold_ms``, the watchdog captures the loop thread's live
    stack via ``sys._current_frames()`` and logs one warning per blocked cycle.
    The top frame is also attached as ``exemplar={"frame": ...}`` when the
    probe resumes and calls ``sink.record(...)``.

    A daemon watchdog thread is used instead of ``loop.set_debug(True)`` /
    ``slow_callback_duration`` because debug mode adds per-handle overhead to
    the entire event loop continuously, whereas the watchdog stays asleep on a
    ``threading.Event`` until a deadline is actually missed.

    Attributes:
        interval_s (float): Probe sleep interval in seconds.
        sink (MetricSink | None): Optional sink receiving lag measurements.
        block_threshold_ms (float | None): Threshold in milliseconds above
            which the watchdog logs the blocked loop stack, or ``None`` to
            disable watchdog stack capture.
        key (str): Metric key passed to ``sink.record``.
        labels (dict[str, str]): Low-cardinality labels passed to ``sink.record``.
        logger (logging.Logger): Logger receiving blocker warnings.
    """

    def __init__(
        self,
        *,
        interval_s: float = 0.5,
        sink: MetricSink | None = None,
        block_threshold_ms: float | None = 100,
        key: str = DEFAULT_LOOP_LAG_KEY,
        labels: Mapping[str, str] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        """Configure the monitor without starting it.

        Args:
            interval_s (float): Probe sleep interval in seconds. Must be ``> 0``.
            sink (MetricSink | None): Optional destination for lag observations
                in milliseconds.
            block_threshold_ms (float | None): Block duration threshold in
                milliseconds that triggers watchdog stack capture. ``None``
                disables the watchdog thread.
            key (str): Metric key passed to ``sink.record``. Defaults to
                ``"loop.lag"``.
            labels (Mapping[str, str] | None): Extra low-cardinality labels
                passed to ``sink.record`` (for example, ``component`` or
                ``pid``).
            logger (logging.Logger | None): Logger receiving warnings when the
                loop is blocked. Defaults to :data:`DEFAULT_LOOP_LAG_LOGGER`.

        Raises:
            ValueError: When ``interval_s <= 0``, ``block_threshold_ms <= 0``,
                or ``key`` is blank.
        """
        if interval_s <= 0:
            raise ValueError("interval_s must be > 0")
        if block_threshold_ms is not None and block_threshold_ms <= 0:
            raise ValueError("block_threshold_ms must be > 0")
        cleaned_key = key.strip()
        if not cleaned_key:
            raise ValueError("key must be a non-empty string")

        self.interval_s: float = interval_s
        self.sink: MetricSink | None = sink
        self.block_threshold_ms: float | None = block_threshold_ms
        self.key: str = cleaned_key
        self.labels: dict[str, str] = dict(labels or {})
        self.logger: logging.Logger = (
            logger if logger is not None else logging.getLogger(DEFAULT_LOOP_LAG_LOGGER)
        )

        self._probe_task: asyncio.Task[None] | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._loop_thread_id: int | None = None
        self._probe_state: tuple[int, float] = (0, 0.0)
        self._captured_top_frame: str | None = None

    @property
    def is_running(self) -> bool:
        """Return ``True`` while the probe task is active."""
        return self._probe_task is not None and not self._probe_task.done()

    def start(self) -> None:
        """Start the probe task and, when configured, the watchdog thread.

        Safe to call more than once: subsequent calls while the monitor is
        already running are no-ops.

        Raises:
            RuntimeError: When called outside a running event loop.
        """
        if self.is_running:
            return

        loop = asyncio.get_running_loop()
        stop_event = threading.Event()
        self._stop_event = stop_event
        self._loop_thread_id = threading.get_ident()
        self._captured_top_frame = None
        self._probe_state = (0, time.monotonic() + self.interval_s)
        self._probe_task = loop.create_task(
            self._probe_loop(loop, stop_event),
            name="tempest-loop-lag-probe",
        )

        if self.block_threshold_ms is not None:
            thread = threading.Thread(
                target=self._watchdog_loop,
                args=(stop_event, self._loop_thread_id, self.block_threshold_ms),
                name="tempest-loop-lag-watchdog",
                daemon=True,
            )
            self._watchdog_thread = thread
            thread.start()

    async def stop(self) -> None:
        """Stop the probe task and wait for the watchdog thread to exit.

        Safe to call more than once or before :meth:`start`.
        """
        stop_event = self._stop_event
        probe_task = self._probe_task
        watchdog_thread = self._watchdog_thread

        if stop_event is None and probe_task is None and watchdog_thread is None:
            return

        self._stop_event = None
        self._probe_task = None
        self._watchdog_thread = None
        self._loop_thread_id = None

        if stop_event is not None:
            stop_event.set()
        if probe_task is not None and not probe_task.done():
            probe_task.cancel()
            with suppress(asyncio.CancelledError):
                await probe_task
        if watchdog_thread is not None and watchdog_thread.is_alive():
            watchdog_thread.join(timeout=1.0)
        self._captured_top_frame = None

    async def __aenter__(self) -> Self:
        """Start monitoring when entering an ``async with`` block.

        Returns:
            Self: This monitor instance.
        """
        self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Stop monitoring when leaving an ``async with`` block.

        Args:
            exc_type (type[BaseException] | None): Exception type, if any.
            exc (BaseException | None): Exception instance, if any.
            tb (TracebackType | None): Traceback, if any.
        """
        await self.stop()

    def _record_lag(self, lag_ms: float, top_frame: str | None) -> None:
        """Forward one lag observation to ``self.sink`` without raising.

        Args:
            lag_ms (float): Measured lag in milliseconds.
            top_frame (str | None): Short summary of the blocked stack's top
                frame, if the watchdog captured one during this cycle.
        """
        sink = self.sink
        if sink is None:
            return
        exemplar: dict[str, JsonValue] | None = (
            {"frame": top_frame} if top_frame is not None else None
        )
        try:
            sink.record(
                self.key,
                lag_ms,
                outcome=MetricOutcomeEnum.OK.value,
                labels=self.labels or None,
                exemplar=exemplar,
            )
        except Exception:
            report_sink_failure(sink)

    async def _probe_loop(
        self,
        loop: asyncio.AbstractEventLoop,
        stop_event: threading.Event,
    ) -> None:
        """Run the periodic ``asyncio.sleep`` lag measurement loop.

        Args:
            loop (asyncio.AbstractEventLoop): Event loop being monitored.
            stop_event (threading.Event): Signal set by :meth:`stop`.
        """
        cycle = 0
        interval_s = self.interval_s
        while not stop_event.is_set():
            expected_loop_time = loop.time() + interval_s
            self._probe_state = (cycle, time.monotonic() + interval_s)
            await asyncio.sleep(interval_s)
            if stop_event.is_set():
                return
            lag_ms = max(0.0, (loop.time() - expected_loop_time) * 1000.0)
            top_frame = self._captured_top_frame
            self._captured_top_frame = None
            cycle += 1
            self._probe_state = (cycle, time.monotonic() + interval_s)
            self._record_lag(lag_ms, top_frame)

    def _watchdog_loop(
        self,
        stop_event: threading.Event,
        loop_thread_id: int,
        block_threshold_ms: float,
    ) -> None:
        """Watch probe progress from a daemon thread and capture blocked stacks.

        Args:
            stop_event (threading.Event): Signal set by :meth:`stop`.
            loop_thread_id (int): Thread identifier of the monitored event loop.
            block_threshold_ms (float): Threshold in milliseconds past the
                probe deadline before logging a stack capture.
        """
        threshold_s = block_threshold_ms / 1000.0
        warned_cycle = -1
        while not stop_event.is_set():
            cycle, expected_deadline = self._probe_state
            if cycle == warned_cycle:
                stop_event.wait(_IDLE_WAIT_SLICE_S)
                continue

            trigger_at = expected_deadline + threshold_s
            remaining = trigger_at - time.monotonic()
            if remaining > 0:
                stop_event.wait(remaining)
                continue

            current_cycle, current_deadline = self._probe_state
            if current_cycle != cycle or stop_event.is_set():
                continue

            overdue_ms = (time.monotonic() - current_deadline) * 1000.0
            if overdue_ms < block_threshold_ms:
                continue

            warned_cycle = current_cycle
            frame = sys._current_frames().get(loop_thread_id)
            if frame is None:
                continue
            formatted_stack, top_frame = _format_blocked_stack(frame)
            self._captured_top_frame = top_frame
            self.logger.warning(
                "Event loop blocked for %.1fms (threshold %.1fms)\n%s",
                overdue_ms,
                block_threshold_ms,
                formatted_stack,
                extra={
                    "lag_ms": round(overdue_ms, 3),
                    "block_threshold_ms": block_threshold_ms,
                    "top_frame": top_frame,
                },
            )


__all__: list[str] = [
    "DEFAULT_LOOP_LAG_KEY",
    "DEFAULT_LOOP_LAG_LOGGER",
    "LoopLagMonitor",
]
