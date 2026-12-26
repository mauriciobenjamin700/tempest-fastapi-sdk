"""Recovery half of :class:`~tempest_fastapi_sdk.tasks.jobs.JobStore`.

Reclaiming jobs whose worker died, redispatching queued rows the broker
lost, and watching a job until it finishes. :class:`JobStore` inherits
these methods from :class:`_JobRecoveryMixin`; the class itself stays in
:mod:`tempest_fastapi_sdk.tasks.jobs`.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any, Generic, cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    select,
    update,
)

from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from collections.abc import (
        AsyncIterator,
        Awaitable,
        Callable,
        Sequence,
    )

    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager


from tempest_fastapi_sdk.tasks._job_models import (
    STALE_JOB_ERROR,
    JobStatusEnum,
    JobT,
    ReclaimedJobs,
)
from tempest_fastapi_sdk.tasks._job_slots import JobSlots, slot_of

logger = logging.getLogger("tempest_fastapi_sdk.tasks.jobs")


class _JobRecoveryMixin(Generic[JobT]):
    """Reclaim, redispatch and watch methods of :class:`JobStore`.

    Reads the attributes :meth:`JobStore.__init__` sets and calls
    :meth:`JobStore.get`; only :class:`JobStore` inherits it.

    Attributes:
        stale_after (timedelta | None): How long a job may stay
            ``RUNNING`` before :meth:`reclaim_stale` considers its
            worker dead. ``None`` disables reclaiming.
    """

    _db: AsyncDatabaseManager
    _model: type[JobT]
    stale_after: timedelta | None
    _slots: JobSlots

    if TYPE_CHECKING:

        async def get(self, job_id: UUID) -> JobT:
            """Return one job, as :meth:`JobStore.get` does.

            Args:
                job_id (UUID): The job to read.

            Returns:
                JobT: The job row, payload included.

            Raises:
                JobNotFoundError: When no row has that id.
            """
            ...

    async def reclaim_stale(self) -> ReclaimedJobs:
        """Readmit jobs whose worker died holding them.

        A ``RUNNING`` row nobody will ever finish is the failure mode a
        queue cannot see: the task is gone, the row is not. Rows whose
        ``started_at`` is older than :attr:`stale_after` go back to
        ``QUEUED`` — unless they already spent their ``max_attempts``,
        in which case they are closed as ``FAILED``, because a job that
        kills its worker would otherwise be readmitted forever.

        Two conditional ``UPDATE ... RETURNING id`` statements over
        disjoint conditions, deliberately with **no ``SELECT`` first**: a
        sweep that reads the rows and then writes them is a lock
        promotion, which on SQLite fails outright against a concurrent
        writer — measured, and the reason ``busy_timeout`` cannot help
        there (see :func:`~tempest_fastapi_sdk.db.enable_sqlite_wal`). The
        cost is that the give-up message names the budget rather than the
        row's own attempt count. ``RETURNING`` needs SQLite 3.35+ or
        PostgreSQL.

        A requeued row is **not** sent to a worker by this method: its
        message died with the worker. Dispatch the returned ids::

            reclaimed = await store.reclaim_stale()
            for job_id in reclaimed.requeued:
                await extract_task.enqueue(str(job_id))

        or let :meth:`redispatch_queued` find them on a later sweep.

        With a limiter, a job given up on returns its slot and a requeued one
        keeps it, renewed.

        Returns:
            ReclaimedJobs: The ids requeued and the ids given up on. Its
            ``len()`` is the old ``int`` count; comparing it with a number
            needs :attr:`ReclaimedJobs.total`.

        Raises:
            RuntimeError: When the store was built without
                ``stale_after``, since there is no threshold to apply.
        """
        if self.stale_after is None:
            raise RuntimeError(
                "JobStore.reclaim_stale needs stale_after; "
                "build the store with JobStore(db, model=..., stale_after=300.0)",
            )
        cutoff = utcnow() - self.stale_after
        async with self._db.get_session_context() as session:
            given_up = (
                await session.execute(
                    update(self._model)
                    .where(
                        self._model.status == JobStatusEnum.RUNNING.value,
                        self._model.started_at < cutoff,
                        self._model.attempts >= self._model.max_attempts,
                    )
                    .values(
                        status=JobStatusEnum.FAILED.value,
                        error=STALE_JOB_ERROR,
                        payload=None,
                        finished_at=utcnow(),
                    )
                    .returning(self._model.id, *self._slots.columns),
                )
            ).all()
            requeued = (
                await session.execute(
                    update(self._model)
                    .where(
                        self._model.status == JobStatusEnum.RUNNING.value,
                        self._model.started_at < cutoff,
                        self._model.attempts < self._model.max_attempts,
                    )
                    .values(
                        status=JobStatusEnum.QUEUED.value,
                        started_at=None,
                    )
                    .returning(self._model.id, *self._slots.columns),
                )
            ).all()
        await self._slots.release(*(token for row in given_up for token in row[1:]))
        await self._slots.renew(*(token for row in requeued for token in row[1:]))
        reclaimed = ReclaimedJobs(
            requeued=[row[0] for row in requeued],
            failed=[row[0] for row in given_up],
        )
        if reclaimed:
            logger.warning(
                "reclaimed %d stale job(s): %d requeued, %d failed",
                reclaimed.total,
                len(requeued),
                len(given_up),
            )
        return reclaimed

    async def redispatch_queued(
        self,
        dispatch: Callable[[JobT], Awaitable[None]],
        *,
        older_than: float | timedelta,
        limit: int = 100,
    ) -> list[UUID]:
        """Send ``QUEUED`` rows nobody touched for a while back to a worker.

        The documented flow writes the row and then sends its id to the
        queue — two steps, and the second can be lost: the broker was
        down, the process died between them, or :meth:`reclaim_stale`
        requeued a row whose message died with its worker. Either way the
        row is ``QUEUED`` and nothing will ever claim it. This sweep is
        meant to run as a scheduled task::

            async def _send(job: JobModel) -> None:
                await extract_task.enqueue(str(job.id))

            @tq.interval(timedelta(minutes=5))
            async def redispatch() -> None:
                await store.redispatch_queued(_send, older_than=600.0)

        **Sending twice is harmless.** A row whose message is merely
        waiting in a long backlog is sent again, and both messages reach
        :meth:`claim`; its conditional ``UPDATE`` lets exactly one of them
        run the job and answers ``None`` to the other. Pick ``older_than``
        above the backlog you expect so that stays rare, not to keep it
        correct.

        Age is ``updated_at``, not ``created_at``: every write to the row
        refreshes it, and this method refreshes it after each dispatch, so
        a row is resent at most once per ``older_than`` rather than on
        every sweep. No session is held while ``dispatch`` runs — the
        candidate read is its own short transaction, and the refresh is a
        conditional ``UPDATE`` that skips a row a worker claimed in the
        meantime. With a limiter, a row still queued also gets its slot
        renewed, so a long backlog does not cost the owner the place.

        Args:
            dispatch (Callable[[JobT], Awaitable[None]]): Sends one job to a
                worker — typically ``task.enqueue(str(job.id))``.
            older_than (float | timedelta): Seconds (or a ``timedelta``) a
                ``QUEUED`` row must sit untouched before it is resent.
            limit (int): Most rows resent per call, oldest first. Defaults
                to ``100``.

        Returns:
            list[UUID]: The ids handed to ``dispatch``, oldest first.
            Empty when nothing was waiting.

        Raises:
            ValueError: When ``older_than`` or ``limit`` is not positive.
            Exception: Whatever ``dispatch`` raises propagates. The rows
                not yet sent keep their age, so the next sweep retries
                them.
        """
        if isinstance(older_than, int | float):
            older_than = timedelta(seconds=older_than)
        if older_than <= timedelta(0):
            raise ValueError("older_than must be positive")
        if limit <= 0:
            raise ValueError("limit must be positive")
        cutoff = utcnow() - older_than
        async with self._db.get_session_context() as session:
            candidates: list[JobT] = list(
                (
                    await session.execute(
                        select(self._model)
                        .where(
                            self._model.status == JobStatusEnum.QUEUED.value,
                            self._model.updated_at < cutoff,
                        )
                        .order_by(self._model.updated_at)
                        .limit(limit),
                    )
                )
                .scalars()
                .all(),
            )
        sent: list[UUID] = []
        for job in candidates:
            await dispatch(job)
            sent.append(job.id)
            async with self._db.get_session_context() as session:
                result = cast(
                    "CursorResult[Any]",
                    await session.execute(
                        update(self._model)
                        .where(
                            self._model.id == job.id,
                            self._model.status == JobStatusEnum.QUEUED.value,
                        )
                        .values(updated_at=utcnow()),
                    ),
                )
            if result.rowcount:
                await self._slots.renew(slot_of(job))
        if sent:
            logger.info("redispatched %d queued job(s)", len(sent))
        return sent

    async def watch(
        self,
        job_id: UUID,
        *,
        interval: float = 2.0,
        timeout: float | None = None,
        emit_on: Sequence[str] = ("status",),
    ) -> AsyncIterator[JobT]:
        """Yield the job whenever a watched field changes, until it is terminal.

        This replaces the ``while True: sleep; get`` every application
        writes by hand — including the part that is easy to get wrong:
        **no session is held between ticks**. Each poll opens and closes
        its own, so a worker writing to the same database is never
        blocked by the screen watching it.

        The current state is yielded immediately, so a caller that
        subscribes after the job already finished still gets exactly one
        value and the loop ends.

        ``emit_on`` is what makes this usable for a progress bar. Watching
        only the status yields three times for a whole reading — claimed,
        finished, and nothing in between — so a screen driven by it shows a
        bar that never moves. Add ``"progress"`` and every tick the worker
        wrote comes through.

        Example:
            >>> async for job in store.watch(
            ...     job_id,
            ...     interval=2.0,
            ...     emit_on=("status", "progress", "stage"),
            ... ):
            ...     await session.render(job.status, job.progress)

        Args:
            job_id (UUID): The job to follow.
            interval (float): Seconds between polls. Defaults to ``2.0``.
            timeout (float | None): Give up after this many seconds.
                ``None`` — the default — waits for a terminal status.
            emit_on (Sequence[str]): Column names whose change triggers a
                yield. Defaults to ``("status",)``.

        Yields:
            JobT: The job, each time one of the watched fields differs
            from the last value yielded.

        Raises:
            JobNotFoundError: When no row has that id.
            TimeoutError: When ``timeout`` elapses with the job still
                running or queued.
            ValueError: If ``interval`` is not positive, or if ``emit_on``
                is empty or names a column the model does not have.
        """
        if interval <= 0:
            raise ValueError("interval must be positive")
        watched = tuple(emit_on)
        if not watched:
            raise ValueError("emit_on must name at least one column")
        unknown = [name for name in watched if not hasattr(self._model, name)]
        if unknown:
            raise ValueError(
                f"emit_on names no column of {self._model.__name__}: "
                f"{', '.join(sorted(unknown))}",
            )
        deadline = None if timeout is None else monotonic() + timeout
        last: tuple[Any, ...] | None = None
        while True:
            job = await self.get(job_id)
            current = tuple(getattr(job, name) for name in watched)
            if current != last:
                last = current
                yield job
            if job.is_terminal:
                return
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError(
                    f"job {job_id} still {job.status} after {timeout}s",
                )
            await asyncio.sleep(interval)
