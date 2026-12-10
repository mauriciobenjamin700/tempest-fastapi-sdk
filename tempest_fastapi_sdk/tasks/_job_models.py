"""Job rows, statuses and errors of :mod:`tempest_fastapi_sdk.tasks.jobs`.

Split out of :mod:`tempest_fastapi_sdk.tasks.jobs`, which re-exports every
public name from its own path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Self, TypeVar
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    Float,
    Integer,
    LargeBinary,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk.db.datetime_type import UtcDateTime
from tempest_fastapi_sdk.db.model import BaseModel

if TYPE_CHECKING:
    pass


class JobStatusEnum(StrEnum):
    """Lifecycle of a unit of long-running work.

    * ``QUEUED`` — the row exists, nobody has picked it up.
    * ``RUNNING`` — a worker claimed it (see :meth:`JobStore.claim`).
    * ``DONE`` — finished; ``result_id`` points at what it produced.
    * ``FAILED`` — stopped; ``error`` says why, in the user's language.
    * ``CANCELLED`` — the user asked it to stop (see
      :meth:`JobStore.cancel`). Terminal like the two above, but **not** a
      failure: nothing went wrong, so an interface that highlights
      ``FAILED`` should leave this one alone, and an alert that pages on
      failures should not fire.
    """

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_JOB_STATUSES: frozenset[str] = frozenset(
    {
        JobStatusEnum.DONE.value,
        JobStatusEnum.FAILED.value,
        JobStatusEnum.CANCELLED.value,
    },
)
"""Statuses a job never leaves: the poll stops, the payload is gone."""

CANCELLABLE_JOB_STATUSES: frozenset[str] = frozenset(
    {JobStatusEnum.QUEUED.value, JobStatusEnum.RUNNING.value},
)
"""Statuses with work left to stop — what :meth:`JobStore.cancel` accepts."""

STALE_JOB_ERROR: str = (
    "The worker stopped responding while this job was running, "
    "and the claim budget is spent."
)
"""``error`` written by :meth:`JobStore.reclaim_stale` when it gives up.

A constant rather than a per-row message because the sweep is a single
``UPDATE`` and interpolating each row's attempt count into it would mean
reading the rows first — the read-then-write shape this module avoids.
"""

STORE_OWNED_JOB_COLUMNS: frozenset[str] = frozenset(
    {
        "id",
        "is_active",
        "created_at",
        "updated_at",
        "kind",
        "status",
        "stage",
        "progress",
        "params",
        "payload",
        "result_id",
        "error",
        "attempts",
        "max_attempts",
        "started_at",
        "finished_at",
    },
)
"""Columns of :class:`BaseJobModel` that :meth:`JobStore.succeed` refuses in ``values``.

Every column the abstract model declares — its own and the four it
inherits from :class:`~tempest_fastapi_sdk.db.model.BaseModel`. Each one
either is a transition the store owns (``status``, ``finished_at``,
``progress``, ``payload``, ``attempts``), has a parameter of its own
(``result_id``), or is identity (``id``, ``kind``, ``created_at``).
``values`` exists for the columns a project adds on its subclass, so
letting it reach these would make ``succeed`` able to write a ``DONE`` row
that says ``RUNNING``. A test pins this set against a concrete model, so a
column added to :class:`BaseJobModel` fails there instead of becoming
writable by accident.
"""


@dataclass(frozen=True, slots=True)
class ReclaimedJobs:
    """What :meth:`JobStore.reclaim_stale` did, row by row.

    The ids are what make the sweep useful. A requeued row is ``QUEUED``
    again, but its message is gone with the worker that died — nothing
    sends it to a worker until somebody calls ``task.enqueue(str(id))``
    for it, and the old ``int`` return gave the caller nothing to call
    it with.

    ``len()`` and truthiness count both lists, so ``if await
    store.reclaim_stale():`` reads as it did when the method returned an
    ``int``. Comparing with a number (``== 1``) or adding to one does not:
    use :attr:`total`.

    Attributes:
        requeued (list[UUID]): Rows moved back to ``QUEUED``, in the order
            the database returned them. Dispatch these.
        failed (list[UUID]): Rows closed as ``FAILED`` because their claim
            budget was spent.
    """

    requeued: list[UUID] = field(default_factory=list)
    failed: list[UUID] = field(default_factory=list)

    @property
    def total(self) -> int:
        """Return how many rows left ``RUNNING``.

        Returns:
            int: ``len(requeued) + len(failed)``.
        """
        return len(self.requeued) + len(self.failed)

    def __len__(self) -> int:
        """Return :attr:`total`, so an empty sweep is falsy.

        Returns:
            int: How many rows left ``RUNNING``.
        """
        return self.total


class JobNotFoundError(LookupError):
    """Raised when a job id matches no row.

    A ``LookupError`` rather than an
    :class:`~tempest_fastapi_sdk.exceptions.AppException` because the
    store runs in the worker as often as in a request, and a worker has
    no HTTP status to answer with. Map it at the boundary — a route that
    exposes job status can raise its own 404 from
    :func:`~tempest_fastapi_sdk.exceptions.not_found_exception`.
    """


class JobAlreadyFinishedError(RuntimeError):
    """Raised when finishing a job that already reached a terminal state.

    Surfaced rather than swallowed: a second ``succeed`` or ``fail`` on
    the same row means two workers believe they own the job, or one
    worker ran the same job twice. Silently overwriting the first
    outcome would erase the evidence.
    """


class JobCancelledError(JobAlreadyFinishedError):
    """Raised when finishing a job the user cancelled meanwhile.

    A subclass so existing ``except JobAlreadyFinishedError`` keeps
    working, and a separate type because the two mean opposite things: a
    plain ``JobAlreadyFinishedError`` says something is wrong with your
    concurrency, while this one says the system did exactly what it was
    told. A worker that races past its last cancellation checkpoint and
    calls ``succeed`` should log this and move on, not alert.

    The write is refused either way — a cancelled job never gets a result
    written over it.
    """


class BaseJobModel(BaseModel):
    """Abstract job table — one row per unit of long-running work.

    The consuming project subclasses this and picks a ``__tablename__``,
    mirroring :class:`~tempest_fastapi_sdk.db.outbox.BaseOutboxModel`.
    Inherits the canonical four columns from
    :class:`~tempest_fastapi_sdk.db.model.BaseModel` (``id``,
    ``is_active``, ``created_at``, ``updated_at``), so ``created_at`` is
    when the work was requested.

    Attributes:
        kind (str): Which work this is — the discriminator a worker
            branches on and a filter the interface offers. Indexed.
        status (str): One of :class:`JobStatusEnum`. Indexed, because every
            listing and every poll filters on it.
        params (dict[str, Any]): Small input, as JSON. What fits in a
            message.
        payload (bytes | None): Large input — the uploaded document a
            broker has no business carrying. Dropped when the job
            reaches a terminal state.
        result_id (UUID | None): The row the work produced, so the
            interface can navigate to it without a second lookup table.
        error (str | None): Why it stopped, written for the user rather
            than as a traceback.
        attempts (int): How many times the job was claimed. Incremented
            by :meth:`JobStore.claim`.
        max_attempts (int): Claim budget. :meth:`JobStore.reclaim_stale`
            gives up on a job that reached it instead of readmitting it
            forever.
        started_at (datetime | None): When the current attempt was
            claimed; ``None`` while queued.
        finished_at (datetime | None): When it reached ``DONE`` or
            ``FAILED``.
        stage (str): Which part of the work is running, as the work names
            it. Free text, because only the work knows its own parts.
        progress (float): How much of the work is done, ``0.0`` to
            ``1.0``. Advanced by :meth:`JobStore.report_progress`, which
            refuses to move it backwards, and set to ``1.0`` by
            :meth:`JobStore.succeed`. A job that stopped keeps the value
            it had reached — the bar freezes where the work did, which is
            the honest picture of a reading that died at 40%.
    """

    __abstract__ = True

    kind: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
        doc="Which work this row represents.",
    )
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=JobStatusEnum.QUEUED.value,
        index=True,
        doc="Lifecycle status (JobStatusEnum value).",
    )
    stage: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        doc="Which part of the work is running, named by the work itself.",
    )
    progress: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
        doc="Completed fraction, 0.0 to 1.0.",
    )
    params: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        doc="Small input for the work, serialized as JSON.",
    )
    payload: Mapped[bytes | None] = mapped_column(
        LargeBinary,
        nullable=True,
        default=None,
        doc="Large input; dropped once the job finishes.",
    )
    result_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        nullable=True,
        default=None,
        doc="Identifier of whatever the work produced.",
    )
    error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
        doc="Why the job stopped, in text meant for the user.",
    )
    attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        doc="How many times this job has been claimed.",
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3,
        doc="Claim budget before reclaim_stale gives up on the job.",
    )
    started_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime,
        nullable=True,
        default=None,
        doc="When the current attempt was claimed.",
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime,
        nullable=True,
        default=None,
        doc="When the job reached a terminal status.",
    )

    @property
    def is_terminal(self) -> bool:
        """Whether the job will never change status again.

        Returns:
            bool: ``True`` for ``DONE`` and ``FAILED``.
        """
        return self.status in TERMINAL_JOB_STATUSES

    @classmethod
    def new_job(
        cls,
        kind: str,
        *,
        params: dict[str, Any] | None = None,
        payload: bytes | None = None,
        max_attempts: int = 3,
    ) -> Self:
        """Build a fresh queued job row.

        Args:
            kind (str): Which work this is.
            params (dict[str, Any] | None): Small JSON input.
            payload (bytes | None): Large binary input.
            max_attempts (int): Claim budget. Defaults to ``3``.

        Returns:
            Self: A new ``QUEUED`` instance ready to add to the session.
        """
        return cls(
            id=uuid4(),
            kind=kind,
            status=JobStatusEnum.QUEUED.value,
            params=params or {},
            payload=payload,
            attempts=0,
            max_attempts=max_attempts,
        )


JobT = TypeVar("JobT", bound=BaseJobModel)
"""The concrete job model a :class:`~tempest_fastapi_sdk.tasks.jobs.JobStore` serves."""


__all__: list[str] = [
    "CANCELLABLE_JOB_STATUSES",
    "STALE_JOB_ERROR",
    "STORE_OWNED_JOB_COLUMNS",
    "TERMINAL_JOB_STATUSES",
    "BaseJobModel",
    "JobAlreadyFinishedError",
    "JobCancelledError",
    "JobNotFoundError",
    "JobStatusEnum",
    "ReclaimedJobs",
]
