"""Tests for :class:`tempest_fastapi_sdk.core.LoopLagMonitor`."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING

import pytest

from tempest_fastapi_sdk.core import DEFAULT_LOOP_LAG_LOGGER, LoopLagMonitor
from tempest_fastapi_sdk.metrics import RecordingSink

if TYPE_CHECKING:
    from pydantic import JsonValue


class _RaisingSink:
    """Test sink that always raises when recording."""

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
        """Raise unconditionally to verify monitor isolation."""
        raise RuntimeError("sink boom")

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """No-op gauge setter."""


def _blocking_culprit(duration_s: float) -> None:
    """Hold the event loop thread synchronously for testing."""
    time.sleep(duration_s)


class TestValidation:
    """Constructor argument checks."""

    @pytest.mark.parametrize("interval_s", [0.0, -0.1])
    def test_rejects_non_positive_interval(self, interval_s: float) -> None:
        """Non-positive probe intervals raise ``ValueError``."""
        with pytest.raises(ValueError, match="interval_s"):
            LoopLagMonitor(interval_s=interval_s)

    @pytest.mark.parametrize("threshold_ms", [0.0, -5.0])
    def test_rejects_non_positive_block_threshold(self, threshold_ms: float) -> None:
        """Non-positive block thresholds raise ``ValueError``."""
        with pytest.raises(ValueError, match="block_threshold_ms"):
            LoopLagMonitor(block_threshold_ms=threshold_ms)

    @pytest.mark.parametrize("key", ["", "   "])
    def test_rejects_blank_key(self, key: str) -> None:
        """Blank metric keys raise ``ValueError``."""
        with pytest.raises(ValueError, match="key"):
            LoopLagMonitor(key=key)


class TestLifecycle:
    """Start, stop, and async context manager behavior."""

    async def test_start_and_stop_are_idempotent(self) -> None:
        """Repeated ``start()`` and ``stop()`` calls are safe no-ops."""
        sink = RecordingSink()
        monitor = LoopLagMonitor(interval_s=0.05, sink=sink, block_threshold_ms=100)

        await monitor.stop()
        assert not monitor.is_running

        monitor.start()
        first_task = monitor._probe_task
        first_thread = monitor._watchdog_thread
        assert monitor.is_running

        monitor.start()
        assert monitor._probe_task is first_task
        assert monitor._watchdog_thread is first_thread

        await asyncio.sleep(0.08)
        await monitor.stop()
        assert not monitor.is_running
        assert first_thread is not None
        assert not first_thread.is_alive()

        await monitor.stop()
        assert not monitor.is_running

    async def test_async_context_manager_starts_and_stops(self) -> None:
        """``async with`` starts on entry and stops cleanly on exit."""
        sink = RecordingSink()
        monitor = LoopLagMonitor(
            interval_s=0.03,
            sink=sink,
            block_threshold_ms=None,
            key="api.loop_lag",
            labels={"component": "api"},
        )

        async with monitor as active:
            assert active is monitor
            assert monitor.is_running
            assert monitor._watchdog_thread is None
            await asyncio.sleep(0.1)

        assert not monitor.is_running
        assert sink.records
        assert all(record.key == "api.loop_lag" for record in sink.records)
        assert all(record.labels == {"component": "api"} for record in sink.records)


class TestDetection:
    """Lag recording and blocked-stack warning behavior."""

    async def test_records_lag_and_logs_culprit_on_blocking_sleep(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Synchronous ``time.sleep(0.3)`` records lag and logs the culprit."""
        sink = RecordingSink()
        logger = logging.getLogger("tests.loop_lag.blocker")
        monitor = LoopLagMonitor(
            interval_s=0.04,
            sink=sink,
            block_threshold_ms=60,
            logger=logger,
        )

        async def run_blocking_coro() -> None:
            """Yield once so the probe is sleeping, then block the loop."""
            await asyncio.sleep(0.01)
            _blocking_culprit(0.3)

        with caplog.at_level(logging.WARNING, logger=logger.name):
            async with monitor:
                await run_blocking_coro()
                await asyncio.sleep(0.08)

        assert any(record.duration_ms >= 150.0 for record in sink.records)
        warnings = [
            entry for entry in caplog.records if entry.levelno == logging.WARNING
        ]
        assert len(warnings) == 1
        assert "_blocking_culprit" in warnings[0].getMessage()

        exemplar_frames = [
            record.exemplar.get("frame")
            for record in sink.records
            if "frame" in record.exemplar
        ]
        assert exemplar_frames

    async def test_no_warning_without_blocking(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Healthy async ticks record lag without emitting a blocker warning."""
        sink = RecordingSink()
        logger = logging.getLogger("tests.loop_lag.healthy")
        monitor = LoopLagMonitor(
            interval_s=0.03,
            sink=sink,
            block_threshold_ms=500,
            logger=logger,
        )

        with caplog.at_level(logging.WARNING, logger=logger.name):
            async with monitor:
                for _ in range(4):
                    await asyncio.sleep(0.03)

        assert sink.records
        assert all(record.outcome == "ok" for record in sink.records)
        warnings = [
            entry for entry in caplog.records if entry.levelno == logging.WARNING
        ]
        assert warnings == []

    async def test_raising_sink_does_not_stop_probe(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A failing sink is logged and the probe keeps running."""
        monitor = LoopLagMonitor(
            interval_s=0.03,
            sink=_RaisingSink(),
            block_threshold_ms=None,
        )
        with caplog.at_level(logging.WARNING, logger="tempest.metrics"):
            async with monitor:
                await asyncio.sleep(0.1)
                assert monitor.is_running

        assert any(
            "Metric sink _RaisingSink raised" in r.getMessage() for r in caplog.records
        )
        assert DEFAULT_LOOP_LAG_LOGGER == "tempest.loop_lag"
