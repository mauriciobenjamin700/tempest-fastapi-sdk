"""The scheduler inside a serving process survives a bad lease store.

``lifespan(scheduler=True)`` elects one replica through a Redis that can go
away, and runs a loop of TaskIQ that can die. Neither may end the schedule for
good, nor take the broker the application enqueues on down with it.
``test_scheduler_lease_live.py`` repeats the outage against a real Redis.
"""

from __future__ import annotations

import asyncio
import logging
import time

import pytest
from pydantic import TypeAdapter, ValidationError
from taskiq import ScheduledTask
from taskiq.schedule_sources import LabelScheduleSource

from tempest_fastapi_sdk.tasks import AsyncTaskScheduler, TaskQueue
from tests.tasks.test_scheduler_lease import wait_until

TTL_SECONDS: float = 0.06
"""Lease duration of these cases; the supervisor polls at a third of it."""


class ScriptedLock:
    """A lease that answers from a script, then keeps its last answer.

    Attributes:
        grants (list[bool | Exception]): What each ``acquire`` does: returns
            the value or raises the exception.
        renewals (list[bool | Exception]): The same for ``renew``.
        releases (int): How many times the lease was given up.
        ttl_seconds (float | None): Not part of the protocol; ``None`` leaves
            the interval to ``lease_ttl_seconds``.
    """

    def __init__(
        self,
        grants: list[bool | Exception],
        renewals: list[bool | Exception] | None = None,
    ) -> None:
        """Keep the script.

        Args:
            grants (list[bool | Exception]): The answers of ``acquire``.
            renewals (list[bool | Exception] | None): The answers of
                ``renew``. Always ``True`` when omitted.
        """
        self.grants: list[bool | Exception] = grants
        self.renewals: list[bool | Exception] = renewals or [True]
        self.releases: int = 0
        self.ttl_seconds: float | None = None

    @staticmethod
    def _next(script: list[bool | Exception]) -> bool:
        """Play the next answer, keeping the last one for good.

        Args:
            script (list[bool | Exception]): The remaining answers.

        Returns:
            bool: The answer.

        Raises:
            Exception: When the script says so.
        """
        answer = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def acquire(self) -> bool:
        """Play the next ``acquire``.

        Returns:
            bool: The scripted answer.
        """
        return self._next(self.grants)

    async def renew(self) -> bool:
        """Play the next ``renew``.

        Returns:
            bool: The scripted answer.
        """
        return self._next(self.renewals)

    async def release(self) -> None:
        """Count the release."""
        self.releases += 1


def _running_loops() -> int:
    """Return how many scheduler loops run in this process.

    Returns:
        int: Pending tasks with the scheduler loop's name.
    """
    return sum(
        task.get_name() == "tempest-fastapi-sdk.tasks.scheduler" and not task.done()
        for task in asyncio.all_tasks()
    )


class TestALeaseStoreThatFails:
    """An outage costs the ticks it covers, not the schedule."""

    async def test_a_standby_keeps_asking(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """One failed ``acquire`` used to end the supervisor for good."""
        refused = ConnectionError("redis is restarting")
        lock = ScriptedLock([refused, refused, True])
        queue = TaskQueue.memory()

        with caplog.at_level(logging.WARNING, logger="tempest_fastapi_sdk.tasks"):
            async with queue.lifespan(
                scheduler=True, scheduler_lock=lock, lease_ttl_seconds=TTL_SECONDS
            ):
                assert await wait_until(lambda: _running_loops() == 1)
        said = [record for record in caplog.records if "lease" in record.getMessage()]
        assert len(said) == 1
        assert said[0].exc_info is not None

    async def test_a_leader_stands_down_and_comes_back(self) -> None:
        """A ``renew`` that raises is a lease nobody can vouch for."""
        refused = ConnectionError("redis is restarting")
        lock = ScriptedLock([True, refused, True], renewals=[True, refused, True])
        queue = TaskQueue.memory()

        async with queue.lifespan(
            scheduler=True, scheduler_lock=lock, lease_ttl_seconds=TTL_SECONDS
        ):
            assert await wait_until(lambda: _running_loops() == 1)
            assert await wait_until(lambda: _running_loops() == 0)
            assert await wait_until(lambda: _running_loops() == 1)
        assert _running_loops() == 0

    async def test_a_renewal_that_hangs_stops_the_loop(self) -> None:
        """Waiting for it would outlive the TTL, and another replica starts."""

        class Unreachable(ScriptedLock):
            """A lease behind a network that stopped answering."""

            async def renew(self) -> bool:
                """Never answer.

                Returns:
                    bool: Not reached.
                """
                await asyncio.Event().wait()
                return True

        queue = TaskQueue.memory()
        async with queue.lifespan(
            scheduler=True,
            scheduler_lock=Unreachable([True, False]),
            lease_ttl_seconds=TTL_SECONDS,
        ):
            assert await wait_until(lambda: _running_loops() == 1)
            started = time.monotonic()
            assert await wait_until(lambda: _running_loops() == 0, timeout=5)
            assert time.monotonic() - started < 1

    async def test_a_loop_that_does_not_start_gives_the_lease_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Holding it would keep every other replica from scheduling."""
        lock = ScriptedLock([True])
        queue = TaskQueue.memory()
        start = queue.start_scheduler
        attempts: list[int] = []

        async def flaky() -> asyncio.Task[None]:
            attempts.append(lock.releases)
            if len(attempts) == 1:
                raise ConnectionError("a schedule source is down")
            return await start()

        monkeypatch.setattr(queue, "start_scheduler", flaky)
        async with queue.lifespan(
            scheduler=True, scheduler_lock=lock, lease_ttl_seconds=TTL_SECONDS
        ):
            assert await wait_until(lambda: _running_loops() == 1)
        assert attempts == [0, 1]

    async def test_the_log_does_not_carry_the_refused_value(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """What the store raises goes through ``safe_exc_info``."""
        lock = ScriptedLock([_refusal(), True])

        with caplog.at_level(logging.DEBUG, logger="tempest_fastapi_sdk.tasks"):
            async with TaskQueue.memory().lifespan(
                scheduler=True, scheduler_lock=lock, lease_ttl_seconds=TTL_SECONDS
            ):
                assert await wait_until(lambda: _running_loops() == 1)

        assert "lease could not be checked" in caplog.text
        assert SECRET not in caplog.text


SECRET: str = "s3cr3t-value"
"""What must never reach a log."""


def _refusal() -> Exception:
    """Build an error whose text quotes the value it refused.

    Returns:
        Exception: A pydantic ``ValidationError``.
    """
    try:
        TypeAdapter(int).validate_python(SECRET)
    except ValidationError as error:
        return error
    raise AssertionError("pydantic took a word for a number")


def _die(queue: TaskQueue, times: int) -> None:
    """Make TaskIQ's loop raise on its first ``times`` rounds.

    Args:
        queue (TaskQueue): Whose scheduler to break, not started yet.
        times (int): How many loops die before one lives.
    """
    left = [times]

    class Broken(LabelScheduleSource):
        """Hands out a schedule whose time zone is a path, not a key."""

        async def get_schedules(self) -> list[ScheduledTask]:
            """Answer once per loop.

            Returns:
                list[ScheduledTask]: The schedule that kills the loop, or
                none.
            """
            if not left[0]:
                return []
            left[0] -= 1
            return [
                ScheduledTask(
                    task_name="tick",
                    labels={},
                    args=[],
                    kwargs={},
                    cron="* * * * *",
                    cron_offset="/America/Sao_Paulo",
                )
            ]

    queue._ensure_scheduler().scheduler.sources = [Broken(queue.broker)]


class TestALoopThatDies:
    """A time zone that ``zoneinfo`` refuses with ``ValueError`` ends TaskIQ's loop."""

    async def test_it_is_logged_and_disconnect_still_works(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        queue = TaskQueue.memory()
        _die(queue, 1)
        scheduler = queue._ensure_scheduler()

        async with scheduler.lifespan():
            loop = await scheduler.run_in_background()
            assert await wait_until(loop.done)
            await asyncio.sleep(0)
            assert await scheduler.health_check() is False
            said = [row for row in caplog.records if row.levelno >= logging.ERROR]
            assert [row.exc_info is not None for row in said] == [True]
            assert "tempest-fastapi-sdk.tasks.scheduler" in said[0].getMessage()
        assert not scheduler.is_connected

    async def test_stopping_it_logs_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        scheduler = AsyncTaskScheduler(TaskQueue.memory().broker)
        async with scheduler.lifespan():
            await scheduler.run_in_background()
            await asyncio.sleep(0)
        assert [row for row in caplog.records if row.levelno >= logging.ERROR] == []

    async def test_the_leader_gives_the_lease_up_and_starts_another(self) -> None:
        """It used to renew the lease for good, with nothing scheduling."""
        queue = TaskQueue.memory()
        _die(queue, 1)
        lock = ScriptedLock([True])

        async with queue.lifespan(
            scheduler=True, scheduler_lock=lock, lease_ttl_seconds=TTL_SECONDS
        ):
            assert await wait_until(lambda: lock.releases == 1)
            assert await wait_until(lambda: _running_loops() == 1)
            await asyncio.sleep(TTL_SECONDS * 2)
            assert _running_loops() == 1
            assert lock.releases == 1

    async def test_the_application_goes_on_enqueuing(self) -> None:
        """Standing down stops the loop, not the broker of the process."""
        queue = TaskQueue.memory()
        closed: list[str] = []
        queue.on_shutdown(lambda: closed.append("down"))
        lock = ScriptedLock([True, False], renewals=[False])

        async with queue.lifespan(
            scheduler=True, scheduler_lock=lock, lease_ttl_seconds=TTL_SECONDS
        ):
            assert await wait_until(lambda: _running_loops() == 1)
            assert await wait_until(lambda: _running_loops() == 0)
            assert closed == []


async def test_a_shorter_lease_of_the_caller_is_renewed_in_time() -> None:
    """The renewal used to follow ``lease_ttl_seconds``, 30 s by default."""
    lock = ScriptedLock([True])
    lock.ttl_seconds = TTL_SECONDS
    renewed: list[float] = []
    renew = lock.renew

    async def counted() -> bool:
        renewed.append(time.monotonic())
        return await renew()

    lock.renew = counted  # type: ignore[method-assign]
    async with TaskQueue.memory().lifespan(scheduler=True, scheduler_lock=lock):
        assert await wait_until(lambda: len(renewed) >= 2, timeout=2)
