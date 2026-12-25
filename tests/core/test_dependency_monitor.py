"""Tests for :class:`tempest_fastapi_sdk.core.DependencyMonitor`.

Every wait here is on something that happened (a number of sweeps, a change
delivered), never on a fixed sleep: the suite runs in parallel on a loaded
machine, and only the interval and the timeouts under test are short.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import subprocess
import sys
from collections.abc import AsyncIterator, Callable, Sized
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

import pytest
import pytest_asyncio

from tempest_fastapi_sdk.core import (
    DEFAULT_DEPENDENCY_MONITOR_LOGGER,
    DependencyChange,
    DependencyMonitor,
    dependency_monitor,
)
from tempest_fastapi_sdk.metrics import PerformanceMetrics

DSN: str = "postgresql://billing:hunter2@db.internal:5432/billing"
"""What a driver puts in its message, and no log line may repeat."""

INTERVAL_S: float = 0.01
"""Pause between sweeps, short enough for a test to see many of them."""

LONG_S: float = 60.0
"""A wait that only ends by cancellation: no test reaches it."""


class _Dependency:
    """A dependency whose health the test decides.

    Attributes:
        healthy (bool): What the check returns.
        error (Exception | None): Raised by the check instead, when set.
        calls (int): Checks that ran.
    """

    def __init__(self, *, healthy: bool = True) -> None:
        """Start healthy or not.

        Args:
            healthy (bool): What the check returns.
        """
        self.healthy: bool = healthy
        self.error: Exception | None = None
        self.calls: int = 0

    async def check(self) -> bool:
        """Answer as configured.

        Returns:
            bool: ``healthy``.
        """
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.healthy


class _Stubborn:
    """A check that ignores its cancellation until the test lets it go.

    Attributes:
        runs (int): How many times it was started.
        entered (asyncio.Event): Set once it is running.
        released (asyncio.Event): Ends it.
    """

    def __init__(self) -> None:
        """Start held."""
        self.runs: int = 0
        self.entered: asyncio.Event = asyncio.Event()
        self.released: asyncio.Event = asyncio.Event()

    async def check(self) -> bool:
        """Hold on until released.

        Returns:
            bool: ``True``, once released.
        """
        self.runs += 1
        self.entered.set()
        while not self.released.is_set():
            with suppress(asyncio.CancelledError):
                await self.released.wait()
        return True


@pytest_asyncio.fixture
async def stubborn() -> AsyncIterator[_Stubborn]:
    """Lend a check that ignores its cancellation, and let it go at the end.

    A test that fails before releasing it would otherwise hang the suite: the
    loop waits for its tasks when it closes.

    Yields:
        _Stubborn: The check.
    """
    check = _Stubborn()
    yield check
    check.released.set()


async def _until(condition: Callable[[], bool]) -> None:
    """Wait for ``condition``, failing the test when it never holds.

    Args:
        condition (Callable[[], bool]): Checked on every loop turn.
    """
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.002)


async def _until_count(items: Sized, count: int) -> None:
    """Wait for a collection to hold ``count`` items.

    Args:
        items (Sized): What a callback fills.
        count (int): The number expected.
    """
    await _until(lambda: len(items) == count)


async def _more_sweeps(dependency: _Dependency, count: int = 4) -> None:
    """Let the monitor check a dependency ``count`` more times.

    Args:
        dependency (_Dependency): The one whose calls are counted.
        count (int): How many more.
    """
    seen = dependency.calls
    await _until(lambda: dependency.calls >= seen + count)


def _lines(caplog: pytest.LogCaptureFixture) -> list[tuple[int, str]]:
    """Read what the monitor logged.

    Args:
        caplog (pytest.LogCaptureFixture): The captured records.

    Returns:
        list[tuple[int, str]]: Level and message of each of its records.
    """
    return [
        (record.levelno, record.getMessage())
        for record in caplog.records
        if record.name == DEFAULT_DEPENDENCY_MONITOR_LOGGER
    ]


def _everything_logged(caplog: pytest.LogCaptureFixture) -> str:
    """Render every captured record of every logger, tracebacks included.

    Args:
        caplog (pytest.LogCaptureFixture): The captured records.

    Returns:
        str: The rendered lines.
    """
    formatter = logging.Formatter("%(name)s %(levelname)s %(message)s")
    return "\n".join(formatter.format(record) for record in caplog.records)


@pytest.fixture(autouse=True)
def _capture_everything(caplog: pytest.LogCaptureFixture) -> None:
    """Capture every level of every logger.

    Args:
        caplog (pytest.LogCaptureFixture): The fixture being configured.
    """
    caplog.set_level(logging.DEBUG)


class TestTransitions:
    async def test_one_line_when_it_goes_down_and_one_when_it_is_back(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        database = _Dependency()
        downs: list[DependencyChange] = []
        ups: list[DependencyChange] = []
        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
            on_down=downs.append,
            on_up=ups.append,
        ):
            await _more_sweeps(database)
            assert _lines(caplog) == []
            database.healthy = False
            await _more_sweeps(database, 6)
            database.healthy = True
            await _more_sweeps(database, 6)
        lines = _lines(caplog)
        assert [level for level, _ in lines] == [logging.CRITICAL, logging.WARNING]
        assert "'database' is down" in lines[0][1]
        assert "'database' is back" in lines[1][1]
        assert len(downs) == 1
        assert len(ups) == 1

    async def test_down_at_boot_is_reported(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        redis = _Dependency(healthy=False)
        async with DependencyMonitor({"redis": redis.check}, interval_s=INTERVAL_S):
            await _more_sweeps(redis)
        assert [level for level, _ in _lines(caplog)] == [logging.CRITICAL]

    async def test_a_second_outage_is_reported_again(self) -> None:
        redis = _Dependency()
        changes: list[bool] = []

        def record(change: DependencyChange) -> None:
            changes.append(change.is_up)

        async with DependencyMonitor(
            {"redis": redis.check},
            interval_s=INTERVAL_S,
            on_down=record,
            on_up=record,
        ):
            for healthy in (False, True, False, True):
                redis.healthy = healthy
                await _until_count(changes, len(changes) + 1)
        assert changes == [False, True, False, True]

    async def test_each_dependency_has_its_own_state(self) -> None:
        database, redis = _Dependency(), _Dependency()
        downs: list[str] = []
        async with DependencyMonitor(
            {"database": database.check, "redis": redis.check},
            interval_s=INTERVAL_S,
            on_down=lambda change: downs.append(change.name),
        ):
            redis.healthy = False
            await _until(lambda: downs == ["redis"])
            database.healthy = False
            await _until(lambda: downs == ["redis", "database"])

    async def test_a_new_reason_for_the_same_outage_is_not_a_change(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        database = _Dependency(healthy=False)
        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
        ):
            await _more_sweeps(database)
            database.error = ConnectionRefusedError()
            await _more_sweeps(database)
        assert len(_lines(caplog)) == 1


class TestChange:
    async def test_it_says_what_went_down_when_and_for_how_long(self) -> None:
        database = _Dependency(healthy=False)
        changes: asyncio.Queue[DependencyChange] = asyncio.Queue()
        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
            on_down=changes.put,
            on_up=changes.put,
        ):
            down = await asyncio.wait_for(changes.get(), 10)
            await _more_sweeps(database)
            database.healthy = True
            up = await asyncio.wait_for(changes.get(), 10)
        assert (down.name, down.is_up, down.down_for_s) == ("database", False, None)
        assert (up.name, up.is_up, up.reason) == ("database", True, None)
        assert down.occurred_at.tzinfo is UTC
        assert up.occurred_at > down.occurred_at
        assert up.down_for_s is not None
        assert up.down_for_s >= INTERVAL_S * 4

    async def test_the_reason_tells_the_three_failures_apart(self) -> None:
        async def unhealthy() -> bool:
            return False

        async def refused() -> bool:
            raise ConnectionRefusedError(DSN)

        async def hanging() -> bool:
            await asyncio.sleep(LONG_S)
            return True

        reasons: dict[str, str | None] = {}

        def record(change: DependencyChange) -> None:
            reasons[change.name] = change.reason

        async with DependencyMonitor(
            {"unhealthy": unhealthy, "refused": refused, "hanging": hanging},
            interval_s=INTERVAL_S,
            timeout_s=0.05,
            on_down=record,
        ):
            await _until_count(reasons, 3)
        assert reasons == {
            "unhealthy": "the check reported it unhealthy",
            "refused": "the check raised ConnectionRefusedError",
            "hanging": "the check did not finish within 0.05s",
        }


class TestSweep:
    async def test_checks_run_at_the_same_time(self) -> None:
        """Each check waits for the other, so one after the other never ends."""
        together = asyncio.Barrier(2)
        met = asyncio.Event()

        async def meet() -> bool:
            await together.wait()
            met.set()
            return True

        downs: list[DependencyChange] = []
        async with DependencyMonitor(
            {"left": meet, "right": meet},
            interval_s=LONG_S,
            timeout_s=5,
            on_down=downs.append,
        ):
            await asyncio.wait_for(met.wait(), 10)
        assert downs == []

    async def test_a_hanging_check_does_not_hold_the_others(self) -> None:
        async def hanging() -> bool:
            await asyncio.sleep(LONG_S)
            return True

        redis = _Dependency()
        downs: list[str] = []
        async with DependencyMonitor(
            {"hanging": hanging, "redis": redis.check},
            interval_s=INTERVAL_S,
            timeout_s=0.02,
            on_down=lambda change: downs.append(change.name),
        ):
            await _until(lambda: downs == ["hanging"])
            await _more_sweeps(redis)
            redis.healthy = False
            await _until(lambda: downs == ["hanging", "redis"])

    async def test_a_hung_check_is_cut_so_the_next_one_can_answer(self) -> None:
        """A half-open socket holds one call, not the news that it is back."""
        calls = 0

        async def hangs_once() -> bool:
            nonlocal calls
            calls += 1
            if calls == 1:
                await asyncio.sleep(LONG_S)
            return True

        ups: asyncio.Queue[DependencyChange] = asyncio.Queue()
        async with DependencyMonitor(
            {"database": hangs_once},
            interval_s=INTERVAL_S,
            timeout_s=0.02,
            on_up=ups.put,
        ):
            await asyncio.wait_for(ups.get(), 10)
        assert calls >= 2

    async def test_a_check_that_ignores_the_timeout_is_not_started_again(
        self,
        stubborn: _Stubborn,
    ) -> None:
        """Otherwise each sweep of an outage would leave one more running."""
        redis = _Dependency()
        changes: list[tuple[str, bool]] = []

        def record(change: DependencyChange) -> None:
            changes.append((change.name, change.is_up))

        async with DependencyMonitor(
            {"stubborn": stubborn.check, "redis": redis.check},
            interval_s=INTERVAL_S,
            timeout_s=0.02,
            on_down=record,
            on_up=record,
        ):
            await _until(lambda: changes == [("stubborn", False)])
            await _more_sweeps(redis, 5)
            assert stubborn.runs == 1
            stubborn.released.set()
            await _until(lambda: changes[-1] == ("stubborn", True))
        assert stubborn.runs > 1

    async def test_a_check_that_is_not_a_coroutine_counts_as_down(self) -> None:
        def forgot_async() -> bool:
            return True

        downs: asyncio.Queue[DependencyChange] = asyncio.Queue()
        async with DependencyMonitor(
            {"redis": forgot_async},  # type: ignore[dict-item]
            interval_s=INTERVAL_S,
            on_down=downs.put,
        ):
            change = await asyncio.wait_for(downs.get(), 10)
        assert change.reason == "the check raised TypeError"

    async def test_a_check_cancelled_from_inside_counts_as_down(self) -> None:
        """The cancellation is the check's, not a request to stop the monitor."""

        async def cancelled() -> bool:
            raise asyncio.CancelledError

        redis = _Dependency()
        downs: asyncio.Queue[DependencyChange] = asyncio.Queue()
        async with DependencyMonitor(
            {"cancelled": cancelled, "redis": redis.check},
            interval_s=INTERVAL_S,
            on_down=downs.put,
        ) as monitor:
            change = await asyncio.wait_for(downs.get(), 10)
            await _more_sweeps(redis)
            assert monitor.is_running
        assert change.reason == "the check was cancelled"


class TestSecrets:
    async def test_the_exception_message_reaches_neither_the_log_nor_the_callback(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        database = _Dependency()
        database.error = ConnectionError(f"cannot connect to {DSN}")
        downs: list[DependencyChange] = []
        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
            on_down=downs.append,
        ):
            await _more_sweeps(database)
        assert "ConnectionError" in _everything_logged(caplog)
        assert "hunter2" not in _everything_logged(caplog)
        assert "db.internal" not in _everything_logged(caplog)
        assert "hunter2" not in repr(downs)

    async def test_what_a_check_raises_after_its_timeout_is_not_logged_by_asyncio(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Nobody reads that exception, and asyncio logs the unread ones whole."""

        async def fails_while_unwinding() -> bool:
            try:
                await asyncio.sleep(LONG_S)
            except asyncio.CancelledError:
                raise ConnectionError(f"lost {DSN}") from None
            return True

        downs: list[DependencyChange] = []
        async with DependencyMonitor(
            {"database": fails_while_unwinding},
            interval_s=INTERVAL_S,
            timeout_s=0.02,
            on_down=downs.append,
        ):
            await _until_count(downs, 1)
            await asyncio.sleep(0.1)
        gc.collect()
        await asyncio.sleep(0)
        assert "hunter2" not in _everything_logged(caplog)
        assert "never retrieved" not in _everything_logged(caplog)

    async def test_a_callback_failure_is_logged_by_type(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        async def notify(change: DependencyChange) -> None:
            raise RuntimeError(f"smtp://admin:hunter2@mail refused {change.name}")

        database = _Dependency(healthy=False)
        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
            on_down=notify,
        ):
            await _more_sweeps(database)
        failures = [text for level, text in _lines(caplog) if level == logging.ERROR]
        assert failures == ["on_down of dependency 'database' raised RuntimeError"]
        assert "hunter2" not in _everything_logged(caplog)


class TestCallbacks:
    async def test_a_callback_that_raises_does_not_end_the_monitor(self) -> None:
        database = _Dependency(healthy=False)
        ups: list[DependencyChange] = []

        def broken(change: DependencyChange) -> None:
            raise RuntimeError(change.name)

        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
            on_down=broken,
            on_up=ups.append,
        ) as monitor:
            await _more_sweeps(database)
            database.healthy = True
            await _until_count(ups, 1)
            assert monitor.is_running

    async def test_a_callback_that_hangs_does_not_end_the_monitor(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        database = _Dependency(healthy=False)
        ups: list[DependencyChange] = []

        async def hanging(change: DependencyChange) -> None:
            await asyncio.sleep(LONG_S)

        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
            callback_timeout_s=0.05,
            on_down=hanging,
            on_up=ups.append,
        ):
            await _more_sweeps(database)
            database.healthy = True
            await _until_count(ups, 1)
        assert (
            logging.ERROR,
            "on_down of dependency 'database' did not finish within 0.05s",
        ) in _lines(caplog)

    async def test_the_line_is_logged_before_the_callback_runs(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        logged: list[int] = []

        async def record(change: DependencyChange) -> None:
            logged.append(len(_lines(caplog)))

        database = _Dependency(healthy=False)
        async with DependencyMonitor(
            {"database": database.check},
            interval_s=INTERVAL_S,
            on_down=record,
        ):
            await _until_count(logged, 1)
        assert logged == [1]


class TestLifecycle:
    async def test_start_twice_runs_one_monitor(self) -> None:
        redis = _Dependency()
        monitor = DependencyMonitor({"redis": redis.check}, interval_s=LONG_S)
        monitor.start()
        monitor.start()
        await _until(lambda: redis.calls >= 1)
        await asyncio.sleep(0.02)
        assert redis.calls == 1
        assert monitor.is_running
        await monitor.stop()

    async def test_stop_is_safe_before_start_and_twice(self) -> None:
        monitor = DependencyMonitor({"redis": _Dependency().check})
        await monitor.stop()
        assert not monitor.is_running
        monitor.start()
        await monitor.stop()
        await monitor.stop()
        assert not monitor.is_running

    async def test_stop_leaves_no_check_running(self) -> None:
        started, ended = asyncio.Event(), asyncio.Event()

        async def hanging() -> bool:
            started.set()
            try:
                await asyncio.sleep(LONG_S)
            finally:
                ended.set()
            return True

        before = asyncio.all_tasks()
        monitor = DependencyMonitor({"database": hanging}, timeout_s=30)
        monitor.start()
        await asyncio.wait_for(started.wait(), 10)
        await monitor.stop()
        assert ended.is_set()
        assert asyncio.all_tasks() == before

    async def test_stop_does_not_wait_forever_for_a_check(
        self,
        stubborn: _Stubborn,
    ) -> None:
        monitor = DependencyMonitor({"database": stubborn.check}, timeout_s=0.05)
        monitor.start()
        await asyncio.wait_for(stubborn.entered.wait(), 10)
        await asyncio.wait_for(monitor.stop(), 10)
        assert not monitor.is_running

    async def test_a_callback_can_stop_the_monitor(self) -> None:
        """A service that gives up on an outage shuts down from ``on_down``."""
        stopped = asyncio.Event()

        async def give_up(change: DependencyChange) -> None:
            await monitor.stop()
            stopped.set()

        monitor = DependencyMonitor(
            {"database": _Dependency(healthy=False).check},
            interval_s=INTERVAL_S,
            timeout_s=30,
            on_down=give_up,
        )
        monitor.start()
        await asyncio.wait_for(stopped.wait(), 10)
        assert not monitor.is_running

    async def test_a_sweep_that_fails_is_followed_by_another(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """What it did not get to report is reported by the next one."""
        failures = [OSError(DSN)]

        def clock() -> datetime:
            if failures:
                raise failures.pop()
            return datetime.now(UTC)

        monkeypatch.setattr(dependency_monitor, "utcnow", clock)
        downs: asyncio.Queue[DependencyChange] = asyncio.Queue()
        async with DependencyMonitor(
            {"database": _Dependency(healthy=False).check},
            interval_s=INTERVAL_S,
            on_down=downs.put,
        ):
            await asyncio.wait_for(downs.get(), 10)
        assert _lines(caplog)[0] == (logging.ERROR, "sweep raised OSError")
        assert "hunter2" not in _everything_logged(caplog)

    async def test_a_new_start_reports_what_is_still_down(self) -> None:
        redis = _Dependency(healthy=False)
        downs: list[DependencyChange] = []
        monitor = DependencyMonitor(
            {"redis": redis.check},
            interval_s=INTERVAL_S,
            on_down=downs.append,
        )
        for expected in (1, 2):
            async with monitor:
                await _until_count(downs, expected)
                await _more_sweeps(redis)
        assert len(downs) == 2

    def test_start_needs_a_running_loop(self) -> None:
        monitor = DependencyMonitor({"redis": _Dependency().check})
        with pytest.raises(RuntimeError):
            monitor.start()

    async def test_a_logger_that_fails_does_not_end_the_monitor(self) -> None:
        class Broken(logging.Filter):
            """A filter whose own bug reaches the caller of the logger."""

            def filter(self, record: logging.LogRecord) -> bool:
                raise RuntimeError(record.getMessage())

        logger = logging.getLogger("tests.dependency_monitor.broken")
        logger.addFilter(Broken())
        redis = _Dependency(healthy=False)
        async with DependencyMonitor(
            {"redis": redis.check},
            interval_s=INTERVAL_S,
            logger=logger,
        ) as monitor:
            await _more_sweeps(redis)
            assert monitor.is_running

    async def test_it_starts_and_stops_with_the_other_probes(self) -> None:
        redis = _Dependency()
        monitor = DependencyMonitor({"redis": redis.check}, interval_s=INTERVAL_S)
        async with PerformanceMetrics(monitors=[monitor]):
            await _more_sweeps(redis)
            assert monitor.is_running
        assert not monitor.is_running


class TestValidation:
    def test_it_refuses_to_watch_nothing(self) -> None:
        with pytest.raises(ValueError, match="checks"):
            DependencyMonitor({})

    @pytest.mark.parametrize("name", ["interval_s", "timeout_s", "callback_timeout_s"])
    @pytest.mark.parametrize("value", [0.0, -1.0, float("nan")])
    def test_every_duration_is_positive(self, name: str, value: float) -> None:
        durations: dict[str, Any] = {name: value}
        with pytest.raises(ValueError, match=name):
            DependencyMonitor({"redis": _Dependency().check}, **durations)

    def test_the_module_loads_no_web_framework(self) -> None:
        """A worker without FastAPI's import cost, and a move to another package."""
        code = (
            "import sys\n"
            "import tempest_fastapi_sdk.core.dependency_monitor\n"
            "heavy = {'fastapi', 'starlette', 'sqlalchemy', 'redis'}\n"
            "print(sorted(heavy & {name.split('.')[0] for name in sys.modules}))\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
        )
        assert done.stdout.strip() == "[]"
