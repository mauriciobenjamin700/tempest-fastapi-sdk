"""The scheduler that stamps each scheduled send with the time it was due.

Imported only from :class:`~tempest_fastapi_sdk.tasks.scheduler.AsyncTaskScheduler`,
after the ``[tasks]`` extra was checked, because it subclasses TaskIQ's
scheduler at import time.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, timedelta
from typing import TYPE_CHECKING

from taskiq.scheduler.scheduler import TaskiqScheduler

from tempest_fastapi_sdk.tasks.observability import SCHEDULED_FOR_LABEL

if TYPE_CHECKING:
    from taskiq import AsyncBroker
    from taskiq.abc.schedule_source import ScheduleSource
    from taskiq.scheduler.scheduled_task import ScheduledTask


class StampingTaskiqScheduler(TaskiqScheduler):
    """TaskIQ scheduler that writes :data:`SCHEDULED_FOR_LABEL` on each send.

    TaskIQ's loop decides a schedule is due and calls :meth:`on_ready`; the
    time it was due is not on the message. This subclass computes it and
    adds it as a label, so
    :class:`~tempest_fastapi_sdk.tasks.TaskMetrics` can record how late the
    send reached the broker:

    * ``cron`` — the start of the minute the cron matched (the loop only
      fires a cron inside its matching minute; a minute the loop missed
      entirely is skipped by TaskIQ, not sent late), shifted by a
      ``timedelta`` ``cron_offset``;
    * ``time`` — the configured datetime (naive read as UTC, as TaskIQ does);
    * ``interval`` — the previous firing seen by this scheduler plus the
      interval, so the first firing after start carries no stamp.

    A label the schedule already carries under that name is kept.
    """

    def __init__(
        self,
        broker: AsyncBroker,
        sources: list[ScheduleSource],
        *,
        clock: Callable[[], float],
    ) -> None:
        """Build the scheduler.

        Args:
            broker (AsyncBroker): The broker scheduled tasks are sent to.
            sources (list[ScheduleSource]): Where the schedules come from.
            clock (Callable[[], float]): Wall clock in epoch seconds.
        """
        super().__init__(broker=broker, sources=sources)
        self.clock: Callable[[], float] = clock
        self._last_interval_fire: dict[str, float] = {}

    def due_time(self, task: ScheduledTask, now: float) -> float | None:
        """Return the epoch second ``task`` was due, as of a firing at ``now``.

        Args:
            task (ScheduledTask): The schedule that fired.
            now (float): The clock reading at the firing.

        Returns:
            float | None: The due time, or ``None`` when it cannot be known
            (an interval's first firing).
        """
        if task.cron is not None:
            offset = (
                task.cron_offset.total_seconds()
                if isinstance(task.cron_offset, timedelta)
                else 0.0
            )
            return math.floor((now + offset) / 60.0) * 60.0 - offset
        if task.time is not None:
            moment = task.time
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=UTC)
            return moment.timestamp()
        if task.interval is not None:
            previous = self._last_interval_fire.get(task.schedule_id)
            self._last_interval_fire[task.schedule_id] = now
            if previous is None:
                return None
            step = (
                task.interval.total_seconds()
                if isinstance(task.interval, timedelta)
                else float(task.interval)
            )
            return previous + step
        return None

    async def on_ready(self, source: ScheduleSource, task: ScheduledTask) -> None:
        """Stamp the due time on ``task`` and send it.

        Args:
            source (ScheduleSource): The source that triggered the send.
            task (ScheduledTask): The schedule to send.
        """
        due = self.due_time(task, self.clock())
        if due is not None and SCHEDULED_FOR_LABEL not in task.labels:
            task = task.model_copy(
                update={"labels": {**task.labels, SCHEDULED_FOR_LABEL: due}},
            )
        await super().on_ready(source, task)


__all__: list[str] = ["StampingTaskiqScheduler"]
