"""Tell when a dependency of this process goes down, and when it is back.

The readiness route runs its checks only when somebody calls it.
:class:`DependencyMonitor` runs the same checks on its own and reports the
**change** only: one ``CRITICAL`` line when a dependency goes down, one
``WARNING`` when it is back, and nothing for the sweeps in between.

It is a task of the process that needs the dependencies, on purpose. A monitor
scheduled through a queue cannot tell that the queue is down.

No line it logs, and nothing it hands to a callback, carries the message of an
exception: a database or broker driver often puts the connection DSN there,
password included. What failed is named by its type.

This module imports no web framework.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Collection, Coroutine, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Any, Final, Self

from tempest_common.redaction import dotted_type_name

from tempest_fastapi_sdk.utils.datetime import utcnow

DEFAULT_DEPENDENCY_MONITOR_LOGGER: Final[str] = "tempest.dependency_monitor"
"""Logger a :class:`DependencyMonitor` writes to unless it is given another."""

DependencyCheck = Callable[[], Awaitable[bool]]
"""An async check that answers ``True`` when the dependency is healthy.

The shape of the ``checks`` of
:func:`~tempest_fastapi_sdk.api.make_health_router`, so the same dict serves
both. ``False``, an exception and a timeout all count as down.
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class DependencyChange:
    """A dependency that went down, or came back.

    Safe to log, e-mail or post to a chat: it holds no exception and no
    exception message.

    Attributes:
        name (str): The key of the dependency in ``checks``.
        is_up (bool): ``False`` when it went down, ``True`` when it is back.
        reason (str | None): How the check failed, such as ``"the check raised
            ConnectionRefusedError"``. ``None`` when it is back.
        occurred_at (datetime): When the monitor noticed, in UTC.
        down_for_s (float | None): Seconds from the sweep that noticed the
            outage to the one that noticed its end. ``None`` when it went
            down.
    """

    name: str
    is_up: bool
    reason: str | None
    occurred_at: datetime
    down_for_s: float | None


DependencyCallback = Callable[[DependencyChange], object]
"""What runs on a change, sync or async. What it returns is ignored."""


async def _answer(check: DependencyCheck) -> bool:
    """Run a check inside its own task, so all it raises stays there.

    Args:
        check (DependencyCheck): The check.

    Returns:
        bool: What it answered.
    """
    return bool(await check())


async def _call(callback: DependencyCallback, change: DependencyChange) -> None:
    """Run a callback inside its own task, awaiting it when it is async.

    Args:
        callback (DependencyCallback): The callback.
        change (DependencyChange): What it is told.
    """
    result = callback(change)
    if inspect.isawaitable(result):
        await result


def _read_exception(task: asyncio.Task[Any]) -> None:
    """Mark the exception of a finished task as seen.

    asyncio logs the ones nobody read when the task is collected, message and
    traceback included. A check that raises while its timeout cancels it would
    put the DSN in the log that way.

    Args:
        task (asyncio.Task[Any]): The finished task.
    """
    if not task.cancelled():
        task.exception()


def _failure_of(task: asyncio.Task[Any] | None, timeout_s: float) -> str | None:
    """Say how a task failed, naming the exception by its type.

    Args:
        task (asyncio.Task[Any] | None): The task, or ``None`` when it was not
            started because the previous one is still running.
        timeout_s (float): The time it had.

    Returns:
        str | None: The end of a sentence about it, or ``None`` when it
        succeeded.
    """
    if task is None or not task.done():
        return f"did not finish within {timeout_s:g}s"
    if task.cancelled():
        return "was cancelled"
    error = task.exception()
    return None if error is None else f"raised {dotted_type_name(error)}"


class DependencyMonitor:
    """Check the dependencies of this process and report what changes.

    Every ``interval_s`` seconds all checks run at the same time, each with
    ``timeout_s`` to answer. A dependency that stops answering is logged once,
    as ``CRITICAL``, and once more as ``WARNING`` when it answers again. The
    first sweep is immediate and presumes every dependency up, so one that is
    already down at boot is reported.

    ``on_down`` and ``on_up`` run after the line is logged, with
    ``callback_timeout_s`` to finish. A check, a callback or a logger that
    fails never ends the monitor.

    :meth:`start` and :meth:`stop` follow the contract of the other background
    probes, so a monitor also fits in the ``monitors`` of
    :class:`~tempest_fastapi_sdk.metrics.PerformanceMetrics`. Start it after
    the connections are open and stop it before they are closed, or it reports
    the boot and the shutdown as outages.

    Each process runs its own: four workers log four lines for one outage.

    Example:

        >>> from tempest_fastapi_sdk.core import DependencyMonitor
        >>> async def ping() -> bool:
        ...     return True
        >>> monitor = DependencyMonitor({"redis": ping}, interval_s=30)
        >>> monitor.is_running
        False

    Attributes:
        checks (dict[str, DependencyCheck]): The checks, by dependency name.
        interval_s (float): Seconds between the end of a sweep and the next.
        timeout_s (float): Seconds each check has to answer.
        on_down (DependencyCallback | None): Runs when one goes down.
        on_up (DependencyCallback | None): Runs when one is back.
        callback_timeout_s (float): Seconds each callback has to finish.
        logger (logging.Logger): Receives the lines.
    """

    def __init__(
        self,
        checks: Mapping[str, DependencyCheck],
        *,
        interval_s: float = 60.0,
        timeout_s: float = 3.0,
        on_down: DependencyCallback | None = None,
        on_up: DependencyCallback | None = None,
        callback_timeout_s: float = 30.0,
        logger: logging.Logger | None = None,
    ) -> None:
        """Configure the monitor without starting it.

        Args:
            checks (Mapping[str, DependencyCheck]): The checks, by dependency
                name. The name goes to the log and to the callbacks.
            interval_s (float): Seconds between the end of a sweep and the
                start of the next.
            timeout_s (float): Seconds each check has to answer. A check over
                it is cancelled and counts as down. Cancellation acts at an
                ``await``: a check that blocks the event loop with
                synchronous I/O cannot be cut.
            on_down (DependencyCallback | None): Runs when a dependency goes
                down, sync or async.
            on_up (DependencyCallback | None): Runs when it is back, sync or
                async.
            callback_timeout_s (float): Seconds each callback has to finish
                before it is cancelled. The next sweep waits for it.
            logger (logging.Logger | None): Receives the lines. Defaults to
                :data:`DEFAULT_DEPENDENCY_MONITOR_LOGGER`.

        Raises:
            ValueError: When ``checks`` is empty, or ``interval_s``,
                ``timeout_s`` or ``callback_timeout_s`` is not positive.
        """
        if not checks:
            raise ValueError("checks must name at least one dependency")
        for label, seconds in (
            ("interval_s", interval_s),
            ("timeout_s", timeout_s),
            ("callback_timeout_s", callback_timeout_s),
        ):
            if not seconds > 0:
                raise ValueError(f"{label} must be > 0, got {seconds!r}")

        self.checks: dict[str, DependencyCheck] = dict(checks)
        self.interval_s: float = interval_s
        self.timeout_s: float = timeout_s
        self.on_down: DependencyCallback | None = on_down
        self.on_up: DependencyCallback | None = on_up
        self.callback_timeout_s: float = callback_timeout_s
        self.logger: logging.Logger = (
            logger
            if logger is not None
            else logging.getLogger(DEFAULT_DEPENDENCY_MONITOR_LOGGER)
        )

        self._task: asyncio.Task[None] | None = None
        self._last_check: dict[str, asyncio.Task[bool]] = {}
        self._down_since: dict[str, float] = {}
        self._pending: set[asyncio.Task[Any]] = set()

    @property
    def is_running(self) -> bool:
        """Return ``True`` between :meth:`start` and :meth:`stop`."""
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        """Start the sweeps on the running loop.

        Does nothing when the monitor is already running. After a
        :meth:`stop`, a dependency that is still down is reported again.

        Raises:
            RuntimeError: When called outside a running event loop.
        """
        if self.is_running:
            return
        loop = asyncio.get_running_loop()
        self._down_since.clear()
        self._task = loop.create_task(self._run(), name="tempest-dependency-monitor")

    async def stop(self) -> None:
        """Stop the sweeps, cancelling the checks and callbacks in progress.

        Safe to call more than once, before :meth:`start` and from inside a
        callback. It waits ``timeout_s`` at most for what was cancelled.
        """
        task, self._task = self._task, None
        if task is None:
            return
        cancelled = {task, *self._pending}
        current = asyncio.current_task()
        if current is not None:
            cancelled.discard(current)
        for pending in cancelled:
            pending.cancel()
        await asyncio.wait(cancelled, timeout=self.timeout_s)

    async def __aenter__(self) -> Self:
        """Start the monitor when entering an ``async with`` block.

        Returns:
            Self: This monitor.
        """
        self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Stop the monitor when leaving an ``async with`` block.

        Args:
            exc_type (type[BaseException] | None): Exception type, if any.
            exc (BaseException | None): Exception instance, if any.
            tb (TracebackType | None): Traceback, if any.
        """
        await self.stop()

    async def _run(self) -> None:
        """Sweep until cancelled."""
        while True:
            try:
                await self._sweep()
            except Exception as error:
                self._log(logging.ERROR, "sweep raised %s", dotted_type_name(error))
            await asyncio.sleep(self.interval_s)

    async def _sweep(self) -> None:
        """Run every check once and report what changed.

        A check still running from an earlier sweep, because it ignored its
        cancellation, is not started again: it counts as down until it ends.
        """
        started: dict[str, asyncio.Task[bool]] = {}
        for name, check in self.checks.items():
            last = self._last_check.get(name)
            if last is None or last.done():
                started[name] = self._last_check[name] = self._spawn(_answer(check))
        await self._wait(started.values(), self.timeout_s)

        changes: list[DependencyChange] = []
        for name in self.checks:
            change = self._change_of(name, started.get(name))
            if change is not None:
                self._report(change)
                changes.append(change)
        await self._notify(changes)

    def _spawn[ResultT](
        self,
        coro: Coroutine[Any, Any, ResultT],
    ) -> asyncio.Task[ResultT]:
        """Start a check or a callback, held until it ends.

        Args:
            coro (Coroutine[Any, Any, ResultT]): What to run.

        Returns:
            asyncio.Task[ResultT]: Its task.
        """
        task = asyncio.get_running_loop().create_task(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        task.add_done_callback(_read_exception)
        return task

    async def _wait(
        self,
        tasks: Collection[asyncio.Task[Any]],
        timeout_s: float,
    ) -> None:
        """Wait for tasks up to a limit, and cancel the ones over it.

        Args:
            tasks (Collection[asyncio.Task[Any]]): What to wait for.
            timeout_s (float): The limit, in seconds.
        """
        if not tasks:
            return
        _, late = await asyncio.wait(tasks, timeout=timeout_s)
        for task in late:
            task.cancel()

    def _change_of(
        self,
        name: str,
        task: asyncio.Task[bool] | None,
    ) -> DependencyChange | None:
        """Compare a check with what is known of its dependency.

        Args:
            name (str): The dependency.
            task (asyncio.Task[bool] | None): Its check in this sweep.

        Returns:
            DependencyChange | None: The change, or ``None`` when the
            dependency is as it was.
        """
        failure = _failure_of(task, self.timeout_s)
        if failure is None and task is not None and not task.result():
            failure = "reported it unhealthy"
        since = self._down_since.get(name)
        if (failure is None) == (since is None):
            return None
        now = time.monotonic()
        change = DependencyChange(
            name=name,
            is_up=failure is None,
            reason=None if failure is None else f"the check {failure}",
            occurred_at=utcnow(),
            down_for_s=None if since is None else now - since,
        )
        if since is None:
            self._down_since[name] = now
        else:
            del self._down_since[name]
        return change

    def _report(self, change: DependencyChange) -> None:
        """Log a change.

        Args:
            change (DependencyChange): The change.
        """
        if change.is_up:
            self._log(
                logging.WARNING,
                "dependency %r is back after %.1fs",
                change.name,
                change.down_for_s,
            )
        else:
            self._log(
                logging.CRITICAL,
                "dependency %r is down: %s",
                change.name,
                change.reason,
            )

    async def _notify(self, changes: Collection[DependencyChange]) -> None:
        """Run the callbacks of a sweep's changes, all at the same time.

        Args:
            changes (Collection[DependencyChange]): What changed.
        """
        running: dict[asyncio.Task[None], tuple[str, str]] = {}
        for change in changes:
            callback = self.on_up if change.is_up else self.on_down
            if callback is not None:
                hook = "on_up" if change.is_up else "on_down"
                running[self._spawn(_call(callback, change))] = (hook, change.name)
        await self._wait(running, self.callback_timeout_s)
        for task, (hook, name) in running.items():
            failure = _failure_of(task, self.callback_timeout_s)
            if failure is not None:
                self._log(logging.ERROR, "%s of dependency %r %s", hook, name, failure)

    def _log(self, level: int, message: str, *args: object) -> None:
        """Log a line, surviving a filter or a handler that raises.

        Args:
            level (int): The level.
            message (str): ``%``-style template.
            *args (object): Its values.
        """
        with suppress(Exception):
            self.logger.log(level, message, *args)


__all__: list[str] = [
    "DEFAULT_DEPENDENCY_MONITOR_LOGGER",
    "DependencyCallback",
    "DependencyChange",
    "DependencyCheck",
    "DependencyMonitor",
]
