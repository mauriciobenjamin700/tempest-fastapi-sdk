"""Long-running work with a status the interface can show.

A queue hands a call to a worker. It does not answer any of the
questions the **user** in front of a screen is asking: has anything
picked this up yet, is it running, did it finish, why did it stop, and
what did it produce. TaskIQ's result backend is close but keyed by task
id, holds the function's return value, and is not a table an application
paginates or shows in an admin. What the interface wants is a **row**.

This module is the symmetric half of
:mod:`tempest_fastapi_sdk.db.outbox`: the outbox is *a message to
publish*, this is *work to execute*.

* :class:`JobStatusEnum` — the lifecycle (queued → running → done / failed).
* :class:`BaseJobModel` — the abstract table; the project subclasses it
  and picks a ``__tablename__``, exactly like
  :class:`~tempest_fastapi_sdk.db.outbox.BaseOutboxModel`.
* :class:`JobStore` — enqueue / claim / succeed / fail / list, each in
  its own short transaction, plus :meth:`JobStore.watch` for the "is it
  done yet?" poll and :meth:`JobStore.reclaim_stale` for the worker that
  died holding a job.

Three details in here each cost somebody a discovery:

* **``succeed`` and ``fail`` drop the payload.** Without that, the table
  of finished jobs becomes a pile of documents.
* **``claim`` is what separates "queued" from "running".** Without it the
  interface cannot tell "the worker is busy" from "nobody picked it up",
  which is the exact question when something takes a while.
* **A job whose worker died stays ``RUNNING`` forever** unless something
  readmits it — that is :meth:`JobStore.reclaim_stale`, bounded by
  ``max_attempts`` so a job that kills its worker cannot loop.

A status answers "is it done yet"; it does not answer "how much longer".
That is :attr:`BaseJobModel.progress` and :attr:`BaseJobModel.stage`,
written by :meth:`JobStore.report_progress` — and the way to write them
without inventing a number is
:class:`~tempest_fastapi_sdk.tasks.ProgressTracker`.

How many unfinished jobs one owner may have is opt-in: a store built with
``slots=`` reserves a slot on :meth:`JobStore.enqueue`, keeps it on the row
(:class:`JobSlotMixin`) and gives it back when the job ends.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    inspect,
    select,
    update,
)

from tempest_fastapi_sdk.tasks._job_models import (
    CANCELLABLE_JOB_STATUSES as CANCELLABLE_JOB_STATUSES,
)
from tempest_fastapi_sdk.tasks._job_models import (
    STALE_JOB_ERROR as STALE_JOB_ERROR,
)
from tempest_fastapi_sdk.tasks._job_models import (
    STORE_OWNED_JOB_COLUMNS as STORE_OWNED_JOB_COLUMNS,
)
from tempest_fastapi_sdk.tasks._job_models import (
    TERMINAL_JOB_STATUSES as TERMINAL_JOB_STATUSES,
)
from tempest_fastapi_sdk.tasks._job_models import (
    BaseJobModel as BaseJobModel,
)
from tempest_fastapi_sdk.tasks._job_models import (
    JobAlreadyFinishedError as JobAlreadyFinishedError,
)
from tempest_fastapi_sdk.tasks._job_models import (
    JobCancelledError as JobCancelledError,
)
from tempest_fastapi_sdk.tasks._job_models import (
    JobNotFoundError as JobNotFoundError,
)
from tempest_fastapi_sdk.tasks._job_models import (
    JobStatusEnum as JobStatusEnum,
)
from tempest_fastapi_sdk.tasks._job_models import (
    JobT as JobT,
)
from tempest_fastapi_sdk.tasks._job_models import (
    ReclaimedJobs as ReclaimedJobs,
)
from tempest_fastapi_sdk.tasks._job_recovery import _JobRecoveryMixin
from tempest_fastapi_sdk.tasks._job_slots import (
    SLOT_COLUMN,
    JobSlots,
    keep_slot,
    slot_of,
)
from tempest_fastapi_sdk.tasks._job_slots import (
    JobSlotMixin as JobSlotMixin,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from collections.abc import (
        Awaitable,
        Callable,
        Mapping,
        Sequence,
    )

    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.admin import AdminModel
    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
    from tempest_fastapi_sdk.tasks.slots import SlotLimiter

logger = logging.getLogger("tempest_fastapi_sdk.tasks.jobs")


def make_job_model(
    *,
    tablename: str = "jobs",
    class_name: str = "JobModel",
) -> type[BaseJobModel]:
    """Build a concrete job model bound to ``tablename``.

    For tests and lightweight scripts; production code should subclass
    :class:`BaseJobModel` by hand so Alembic picks it up statically.

    Args:
        tablename (str): The table name.
        class_name (str): The generated class name.

    Returns:
        type[BaseJobModel]: The concrete model class.
    """
    return type(
        class_name,
        (BaseJobModel,),
        {
            "__tablename__": tablename,
            "__module__": __name__,
            "__qualname__": class_name,
        },
    )


class JobStore(_JobRecoveryMixin[JobT]):
    """Enqueue, claim and close jobs — one short transaction per call.

    The store takes the :class:`~tempest_fastapi_sdk.db.AsyncDatabaseManager`
    rather than a session on purpose. Its callers are a request handler
    that enqueues, a worker that claims and closes, and a UI poll that
    asks every couple of seconds; none of them should hold a session
    across the long work in between — on SQLite that is exactly the
    read-then-write transaction no busy timeout can rescue.

    With ``slots``, each job holds one slot of its owner from
    :meth:`enqueue` until it ends, by whatever path: :meth:`succeed`,
    :meth:`fail`, :meth:`cancel` or :meth:`reclaim_stale` giving up. The
    slot goes back after the new status is committed. It is renewed by
    :meth:`claim`, :meth:`report_progress`, :meth:`is_cancelled`,
    :meth:`redispatch_queued` and the requeue of :meth:`reclaim_stale`. A
    limiter that cannot answer makes :meth:`enqueue` raise, and is only
    logged everywhere else: the TTL of the slot frees it. Every store that
    closes jobs of the table needs the same limiter, the admin's included.

    Example:
        >>> store = JobStore(db, model=JobModel, stale_after=300.0)
        >>> job = await store.enqueue("extract", payload=pdf_bytes)
        >>> await extract_task.enqueue(str(job.id))
        >>> # in the worker
        >>> claimed = await store.claim(job_id)
        >>> if claimed is not None:
        ...     await store.succeed(job_id, result_id=draft.id)

    Attributes:
        stale_after (timedelta | None): How long a job may stay
            ``RUNNING`` before :meth:`reclaim_stale` considers its
            worker dead. ``None`` disables reclaiming.
    """

    def __init__(
        self,
        db: AsyncDatabaseManager,
        *,
        model: type[JobT],
        stale_after: float | timedelta | None = None,
        slots: SlotLimiter | None = None,
    ) -> None:
        """Initialize the store.

        Args:
            db (AsyncDatabaseManager): The database manager; the store
                opens its own session per call.
            model (type[JobT]): The concrete job model.
            stale_after (float | timedelta | None): Seconds (or a
                ``timedelta``) a job may stay ``RUNNING`` before
                :meth:`reclaim_stale` readmits it. ``None`` — the
                default — means :meth:`reclaim_stale` refuses to run.
            slots (SlotLimiter | None): Limits the unfinished jobs of each
                owner, usually an
                :class:`~tempest_fastapi_sdk.tasks.OwnerSlotLimiter`. Needs
                :class:`JobSlotMixin` on ``model`` and makes ``owner``
                required on :meth:`enqueue`. ``None``, the default, counts
                nothing.

        Raises:
            ValueError: If ``stale_after`` is not positive.
            TypeError: If ``slots`` is given and ``model`` does not inherit
                :class:`JobSlotMixin`.
        """
        if isinstance(stale_after, int | float):
            stale_after = timedelta(seconds=stale_after)
        if stale_after is not None and stale_after <= timedelta(0):
            raise ValueError("stale_after must be positive")
        self._db: AsyncDatabaseManager = db
        self._model: type[JobT] = model
        self.stale_after: timedelta | None = stale_after
        self._slots: JobSlots = JobSlots(slots, model)

    async def _require(self, session: AsyncSession, job_id: UUID) -> JobT:
        """Load a job or raise.

        Args:
            session (AsyncSession): The open session.
            job_id (UUID): The job to load.

        Returns:
            JobT: The job row.

        Raises:
            JobNotFoundError: When no row has that id.
        """
        job = (
            await session.execute(
                select(self._model).where(self._model.id == job_id),
            )
        ).scalar_one_or_none()
        if job is None:
            raise JobNotFoundError(f"no job with id {job_id}")
        return job

    async def enqueue(
        self,
        kind: str,
        *,
        params: dict[str, Any] | None = None,
        payload: bytes | None = None,
        max_attempts: int = 3,
        owner: str | None = None,
    ) -> JobT:
        """Record a unit of work as ``QUEUED``.

        Enqueueing the row and enqueueing the task are two steps on
        purpose: the row is what the interface reads, and it must exist
        before the worker can claim it. Write the row first, then send
        the task its id.

        With a limiter, the slot is taken before the row is written and
        given back if writing it fails.

        Args:
            kind (str): Which work this is.
            params (dict[str, Any] | None): Small JSON input.
            payload (bytes | None): Large binary input — the file a
                broker should not be carrying.
            max_attempts (int): Claim budget. Defaults to ``3``.
            owner (str | None): Who the job counts against: a user id, an
                IP. Required by a store with ``slots``, refused by one
                without.

        Returns:
            JobT: The persisted, queued job.

        Raises:
            JobOwnerLimitException: When the owner has no slot left. A
                ``429`` in a route.
            ValueError: When ``owner`` is missing on a store with ``slots``,
                or given to one without.
            Exception: Whatever the limiter raises when it cannot answer,
                such as the connection error of the Redis client. No row is
                written.
        """
        token = await self._slots.reserve(owner)
        try:
            async with self._db.get_session_context() as session:
                job = self._model.new_job(
                    kind,
                    params=params,
                    payload=payload,
                    max_attempts=max_attempts,
                )
                keep_slot(job, token)
                session.add(job)
                await session.flush()
        except BaseException:
            await self._slots.release(token)
            raise
        return job

    async def get(self, job_id: UUID) -> JobT:
        """Return one job.

        Args:
            job_id (UUID): The job to read.

        Returns:
            JobT: The job row, payload included.

        Raises:
            JobNotFoundError: When no row has that id.
        """
        async with self._db.get_session_context() as session:
            return await self._require(session, job_id)

    async def claim(self, job_id: UUID) -> JobT | None:
        """Move a queued job to ``RUNNING`` and return it.

        The transition is a single conditional ``UPDATE``, so two
        workers racing for the same id cannot both win: exactly one sees
        a row change, the other gets ``None``.

        ``None`` means "not yours to run" and covers both a job someone
        else already claimed and an id that does not exist — which is
        what a competing worker should do either way. Call :meth:`get`
        when the difference matters.

        Args:
            job_id (UUID): The job to claim.

        Returns:
            JobT | None: The claimed job, payload included, or ``None``
            when it was not claimable.
        """
        async with self._db.get_session_context() as session:
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    update(self._model)
                    .where(
                        self._model.id == job_id,
                        self._model.status == JobStatusEnum.QUEUED.value,
                    )
                    .values(
                        status=JobStatusEnum.RUNNING.value,
                        started_at=utcnow(),
                        attempts=self._model.attempts + 1,
                    ),
                ),
            )
            if result.rowcount == 0:
                return None
            job = await self._require(session, job_id)
        if await self._slots.renew(slot_of(job)):
            logger.warning(
                "job %s started after its slot ran out; raise ttl_seconds",
                job_id,
            )
        return job

    async def report_progress(
        self,
        job_id: UUID,
        *,
        progress: float,
        stage: str | None = None,
    ) -> bool:
        """Move a running job's progress bar forward.

        One conditional ``UPDATE``, no read first — the same shape as
        :meth:`claim`, and for the same reason: a tick that reads the row
        and writes it back is a lock promotion, which on SQLite fails
        outright against the interface writing at the same moment.

        **The bar cannot go backwards.** The ``progress <`` clause is in
        the statement rather than in the caller, because the caller is
        exactly who cannot enforce it: two ticks can be in flight at once,
        and the one that arrives second is not the one that measured
        second. A refused write is not an error — it is the row already
        being further along than this tick believed.

        A job that is not ``RUNNING`` is not written either. Progress on a
        cancelled job would repaint a bar the user already stopped.

        With a limiter, any call on a running job renews its slot, including
        one that does not move the bar.

        Args:
            job_id (UUID): The job to advance.
            progress (float): Completed fraction, clamped to ``[0, 1]``.
            stage (str | None): Which part of the work is running.
                ``None`` leaves the stage as it is.

        Returns:
            bool: Whether the row moved — ``False`` when the job is no
            longer running, or was already further along.
        """
        value = min(max(progress, 0.0), 1.0)
        values: dict[str, Any] = {"progress": value}
        if stage is not None:
            values["stage"] = stage
        async with self._db.get_session_context() as session:
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    update(self._model)
                    .where(
                        self._model.id == job_id,
                        self._model.status == JobStatusEnum.RUNNING.value,
                        self._model.progress < value,
                    )
                    .values(**values),
                ),
            )
            tokens = await self._running_slots(session, job_id)
        await self._slots.renew(*tokens)
        return bool(result.rowcount)

    async def _running_slots(
        self,
        session: AsyncSession,
        job_id: UUID,
    ) -> list[str | None]:
        """Read the slot of a running job, or nothing without a limiter.

        Args:
            session (AsyncSession): The open session.
            job_id (UUID): The job.

        Returns:
            list[str | None]: Its token, or an empty list.
        """
        if not self._slots.columns:
            return []
        result = await session.execute(
            select(*self._slots.columns).where(
                self._model.id == job_id,
                self._model.status == JobStatusEnum.RUNNING.value,
            ),
        )
        return list(result.scalars().all())

    async def _finish(
        self,
        job_id: UUID,
        *,
        status: JobStatusEnum,
        result_id: UUID | None,
        error: str | None,
        values: Mapping[str, Any] | None = None,
    ) -> JobT:
        """Move a job to a terminal status, dropping its payload.

        Args:
            job_id (UUID): The job to close.
            status (JobStatusEnum): ``DONE`` or ``FAILED``.
            result_id (UUID | None): What the work produced.
            error (str | None): Why it stopped.
            values (Mapping[str, Any] | None): Extra project columns
                written by the same conditional ``UPDATE``, already
                validated by :meth:`_project_values`.

        Returns:
            JobT: The closed job.

        Raises:
            JobNotFoundError: When no row has that id.
            JobAlreadyFinishedError: When the job is already terminal.
        """
        async with self._db.get_session_context() as session:
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    update(self._model)
                    .where(
                        self._model.id == job_id,
                        self._model.status.notin_(sorted(TERMINAL_JOB_STATUSES)),
                    )
                    .values(
                        status=status.value,
                        result_id=result_id,
                        error=error,
                        payload=None,
                        finished_at=utcnow(),
                        **({"progress": 1.0} if status is JobStatusEnum.DONE else {}),
                        **(values or {}),
                    ),
                ),
            )
            if result.rowcount == 0:
                job = await self._require(session, job_id)
                if job.status == JobStatusEnum.CANCELLED.value:
                    raise JobCancelledError(
                        f"job {job_id} was cancelled while it was running",
                    )
                raise JobAlreadyFinishedError(
                    f"job {job_id} is already {job.status}",
                )
            job = await self._require(session, job_id)
        await self._slots.release(slot_of(job))
        return job

    def _project_values(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Check ``values`` names only columns the project added.

        Args:
            values (Mapping[str, Any]): Column name to value.

        Returns:
            dict[str, Any]: A copy, safe to splat into ``.values()``.

        Raises:
            ValueError: When a name is not a column of the model, or is
                one of :data:`STORE_OWNED_JOB_COLUMNS`, or the slot of a
                store with a limiter.
        """
        columns = set(inspect(self._model).column_attrs.keys())
        unknown = sorted(name for name in values if name not in columns)
        if unknown:
            raise ValueError(
                f"values names no column of {self._model.__name__}: "
                f"{', '.join(unknown)}",
            )
        reserved = STORE_OWNED_JOB_COLUMNS | (
            {SLOT_COLUMN} if self._slots.columns else frozenset()
        )
        owned = sorted(name for name in values if name in reserved)
        if owned:
            raise ValueError(
                f"values may not write columns JobStore controls: {', '.join(owned)}",
            )
        return dict(values)

    async def succeed(
        self,
        job_id: UUID,
        *,
        result_id: UUID | None = None,
        values: Mapping[str, Any] | None = None,
    ) -> JobT:
        """Close a job as ``DONE``.

        The payload is dropped here: a table of finished jobs that still
        carries every uploaded document is a table that outgrows the
        data it was serving.

        ``values`` writes the columns a project added to its job model —
        the ``object_key`` of the file the work generated, say — in the
        **same** conditional ``UPDATE`` that sets ``DONE``. Writing them
        from a session of your own before calling ``succeed`` is two
        transactions, and between them the row is ``RUNNING`` with the
        key already set: a cancel landing there makes ``succeed`` raise
        :class:`JobCancelledError` and leaves a cancelled row pointing at
        a file the worker is about to delete. Here a cancelled job gets
        nothing, because the statement that would write the values is the
        one the cancellation refuses.

        Example:
            >>> await store.succeed(job_id, values={"object_key": key})

        Args:
            job_id (UUID): The job to close.
            result_id (UUID | None): The row the work produced, so the
                interface can link straight to it.
            values (Mapping[str, Any] | None): Project columns to write
                with the transition, keyed by attribute name. Validated
                before any SQL runs.

        Returns:
            JobT: The finished job.

        Raises:
            JobNotFoundError: When no row has that id.
            JobAlreadyFinishedError: When the job is already terminal.
            JobCancelledError: When the job was cancelled; ``values`` is
                not written.
            ValueError: When ``values`` names a column the model does not
                have, or one in :data:`STORE_OWNED_JOB_COLUMNS`.
        """
        extra = None if values is None else self._project_values(values)
        return await self._finish(
            job_id,
            status=JobStatusEnum.DONE,
            result_id=result_id,
            error=None,
            values=extra,
        )

    async def fail(self, job_id: UUID, reason: str) -> JobT:
        """Close a job as ``FAILED``.

        Args:
            job_id (UUID): The job to close.
            reason (str): Why it stopped, written for the person who
                will read it on a screen — not a traceback.

        Returns:
            JobT: The failed job.

        Raises:
            JobNotFoundError: When no row has that id.
            JobAlreadyFinishedError: When the job is already terminal.
        """
        return await self._finish(
            job_id,
            status=JobStatusEnum.FAILED,
            result_id=None,
            error=reason,
        )

    async def cancel(self, job_id: UUID, *, reason: str | None = None) -> JobT | None:
        """Ask a queued or running job to stop.

        This writes ``CANCELLED`` and returns; it does **not** reach into
        the worker. There is no portable way to kill a coroutine running in
        another process, so cancellation is cooperative: the worker reads
        this status at checkpoints and gives up
        (:func:`~tempest_fastapi_sdk.tasks.run_cancellable`). The screen can
        therefore reflect the cancellation immediately, while the work
        behind it takes a few seconds more to actually stop.

        **Idempotent.** Cancelling something that is not running answers
        ``None`` rather than raising — a user double-clicking, or clicking
        just as the job finished on its own, is not an error. That makes
        ``None`` mean "there was nothing to stop", covering an unknown id,
        a job already done, already failed, or already cancelled.

        With a limiter, the slot goes back here, not when the worker stops:
        for those few seconds the owner may have one more job running than
        the limit.

        Args:
            job_id (UUID): The job to cancel.
            reason (str | None): Stored in ``error`` for the screen. Not a
                failure message — say who asked, not what broke.

        Returns:
            JobT | None: The cancelled job, or ``None`` when it was not
            cancellable.
        """
        async with self._db.get_session_context() as session:
            result = cast(
                "CursorResult[Any]",
                await session.execute(
                    update(self._model)
                    .where(
                        self._model.id == job_id,
                        self._model.status.in_(sorted(CANCELLABLE_JOB_STATUSES)),
                    )
                    .values(
                        status=JobStatusEnum.CANCELLED.value,
                        error=reason,
                        payload=None,
                        finished_at=utcnow(),
                    ),
                ),
            )
            if result.rowcount == 0:
                return None
            job = await self._require(session, job_id)
        await self._slots.release(slot_of(job))
        return job

    async def is_cancelled(self, job_id: UUID) -> bool:
        """Has this job been cancelled?

        Reads in a **fresh session** on purpose. The worker's own session
        is inside a transaction that started before the cancel was
        committed, so asking it would serve the pre-cancel snapshot — the
        exact opposite of what a checkpoint needs.

        With a limiter, asking about a running job also renews its slot. The
        worker asks at every checkpoint, so a job longer than the TTL keeps
        its place. Call it from the worker, not from a screen.

        Args:
            job_id (UUID): The job to check.

        Returns:
            bool: ``True`` when the row says ``CANCELLED``. A job that no
            longer exists answers ``True``: there is nothing left to
            produce a result for, so stopping is the right move.
        """
        async with self._db.get_session_context() as session:
            row = (
                await session.execute(
                    select(self._model.status, *self._slots.columns).where(
                        self._model.id == job_id,
                    ),
                )
            ).one_or_none()
        if row is None:
            return True
        if row[0] == JobStatusEnum.RUNNING.value:
            await self._slots.renew(*row[1:])
        return bool(row[0] == JobStatusEnum.CANCELLED.value)

    def cancellation_watch(self, job_id: UUID) -> Callable[[], Awaitable[bool]]:
        """Build the predicate :func:`run_cancellable` polls.

        Args:
            job_id (UUID): The job to watch.

        Returns:
            Callable[[], Awaitable[bool]]: A no-argument coroutine
            answering :meth:`is_cancelled`.

        Example:

            >>> await run_cancellable(
            ...     transcribe(audio),
            ...     interrupted=store.cancellation_watch(job.id),
            ... )
        """

        async def _cancelled() -> bool:
            """Answer whether the watched job was cancelled.

            Returns:
                bool: ``True`` when the job is cancelled or gone.
            """
            return await self.is_cancelled(job_id)

        return _cancelled

    async def list_recent(
        self,
        *,
        kind: str | None = None,
        status: JobStatusEnum | str | None = None,
        statuses: Sequence[JobStatusEnum | str] | None = None,
        limit: int = 20,
    ) -> list[JobT]:
        """Return the most recently requested jobs, newest first.

        Returns an empty list when nothing matches — "no jobs yet" is a
        successful answer, not a 404.

        ``statuses`` is what a screen showing work in flight actually
        needs: "queued or running" is one question, and asking it as two
        queries makes the two halves disagree the moment a worker claims a
        job between them.

        Args:
            kind (str | None): Restrict to one kind of work.
            status (JobStatusEnum | str | None): Restrict to one status.
            statuses (Sequence[JobStatusEnum | str] | None): Restrict to any
                of several statuses.
            limit (int): Maximum rows. Defaults to ``20``.

        Returns:
            list[JobT]: The matching jobs, newest first.

        Raises:
            ValueError: If ``limit`` is not positive, or if both
                ``status`` and ``statuses`` are given — one of them would
                silently win.
        """
        if limit <= 0:
            raise ValueError("limit must be positive")
        if status is not None and statuses is not None:
            raise ValueError("pass status or statuses, not both")
        async with self._db.get_session_context() as session:
            stmt = select(self._model)
            if kind is not None:
                stmt = stmt.where(self._model.kind == kind)
            if status is not None:
                stmt = stmt.where(self._model.status == str(status))
            if statuses is not None:
                stmt = stmt.where(
                    self._model.status.in_([str(value) for value in statuses]),
                )
            stmt = stmt.order_by(self._model.created_at.desc()).limit(limit)
            return list((await session.execute(stmt)).scalars().all())


def make_job_admin_model(
    model: type[BaseJobModel],
    *,
    can_delete: bool = False,
) -> AdminModel[Any]:
    """Build a read-mostly :class:`AdminModel` over a job table.

    Register the result on your
    :class:`~tempest_fastapi_sdk.admin.AdminSite` and the admin gets the
    list half of the task panel for free — pagination, filtering, sorting
    and CSV/JSON export over the same rows the workers write. Symmetric to
    :func:`~tempest_fastapi_sdk.tasks.make_dead_letter_admin_model`, which
    does the same for terminal failures.

    Create and edit are off: a job row is a record of what a worker did,
    and an operator typing a new one describes work nobody will run.
    Deleting is off by default for the same reason, and available for the
    retention sweep an operator does want.

    Args:
        model (type[BaseJobModel]): The concrete job table.
        can_delete (bool): Whether the admin may delete rows. Defaults to
            ``False``.

    Returns:
        AdminModel[Any]: A preconfigured admin registration (no
        create/edit). The admin package is imported under
        ``TYPE_CHECKING`` and inside the function, so ``tasks`` still
        imports without it.
    """
    from sqlalchemy import desc

    from tempest_fastapi_sdk.admin import AdminModel

    return AdminModel(
        model=model,
        list_display=[
            model.kind,
            model.status,
            model.progress,
            model.stage,
            model.attempts,
            model.created_at,
        ],
        list_filter=[model.kind, model.status],
        search_fields=[model.kind, model.stage, model.error],
        ordering=desc(model.created_at),
        can_create=False,
        can_edit=False,
        can_delete=can_delete,
    )


__all__: list[str] = [
    "STALE_JOB_ERROR",
    "STORE_OWNED_JOB_COLUMNS",
    "TERMINAL_JOB_STATUSES",
    "BaseJobModel",
    "JobAlreadyFinishedError",
    "JobNotFoundError",
    "JobSlotMixin",
    "JobStatusEnum",
    "JobStore",
    "ReclaimedJobs",
    "make_job_admin_model",
    "make_job_model",
]
