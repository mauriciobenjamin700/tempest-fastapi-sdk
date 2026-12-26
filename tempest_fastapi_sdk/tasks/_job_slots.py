"""Owner slots of :class:`~tempest_fastapi_sdk.tasks.jobs.JobStore`.

The column a job model adds to opt in, and what the store does with the
limiter around each transition. :mod:`tempest_fastapi_sdk.tasks.jobs`
re-exports the public name.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, ClassVar, Final

from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk.exceptions import JobOwnerLimitException

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.orm import InstrumentedAttribute

    from tempest_fastapi_sdk.tasks._job_models import BaseJobModel
    from tempest_fastapi_sdk.tasks.slots import SlotLimiter

logger = logging.getLogger("tempest_fastapi_sdk.tasks.jobs")

SLOT_COLUMN: Final[str] = "slot_token"
"""Attribute :class:`JobSlotMixin` declares."""

SLOT_CALL_TIMEOUT_SECONDS: Final[float] = 5.0
"""Longest a renewal or a release may hold a job up.

The row is already committed when either runs, so a Redis that accepts the
connection and never answers must not keep the worker waiting.
"""


class JobSlotMixin:
    """Add ``slot_token``, the slot a job holds, to a job model.

    Needed only by a store built with ``slots=``; a job table without it keeps
    working with no migration.

        >>> class JobModel(JobSlotMixin, BaseJobModel):
        ...     __tablename__ = "jobs"
        >>> store = JobStore(db, model=JobModel, slots=limiter)

    The token carries the owner in clear text, which is why it is in
    ``__secret_columns__``: the admin panel does not show it. It stays on the
    row after the job ends.

    Attributes:
        slot_token (str | None): What the limiter returned on enqueue.
            ``None`` on a job enqueued by a store without a limiter.
    """

    __secret_columns__: ClassVar[frozenset[str]] = frozenset({SLOT_COLUMN})

    slot_token: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
        doc="Token of the owner slot this job holds until it ends.",
    )


class JobSlots:
    """The limiter of a store, or its absence.

    Without a limiter every method does nothing and :attr:`columns` is empty,
    so the statements of the store stay the ones it always sent.

    Attributes:
        columns (tuple[InstrumentedAttribute[str | None], ...]): The token
            column, to read along with a transition, or nothing.
    """

    def __init__(self, limiter: SlotLimiter | None, model: type[BaseJobModel]) -> None:
        """Bind a limiter to the model that keeps its tokens.

        Args:
            limiter (SlotLimiter | None): What counts the jobs of an owner.
            model (type[BaseJobModel]): The concrete job model.

        Raises:
            TypeError: When there is a limiter and ``model`` has nowhere to
                keep the token.
        """
        self._limiter: SlotLimiter | None = limiter
        self.columns: tuple[InstrumentedAttribute[str | None], ...] = ()
        if limiter is None:
            return
        if not issubclass(model, JobSlotMixin):
            raise TypeError(
                f"JobStore(slots=...) keeps the slot of each job on its row, and "
                f"{model.__name__} has no column for it. Declare it as "
                f"class {model.__name__}(JobSlotMixin, BaseJobModel) and create "
                f"the migration that adds {SLOT_COLUMN}.",
            )
        self.columns = (model.slot_token,)

    async def reserve(self, owner: str | None) -> str | None:
        """Take the slot of a job about to be written.

        Args:
            owner (str | None): Who the job belongs to.

        Returns:
            str | None: The token, or ``None`` without a limiter.

        Raises:
            ValueError: When only one of the limiter and ``owner`` is there.
            JobOwnerLimitException: When the owner has no slot left.
            Exception: Whatever the limiter raises when it cannot answer.
        """
        if self._limiter is None:
            if owner is not None:
                raise ValueError("owner needs a limiter: build JobStore with slots=")
            return None
        if owner is None:
            raise ValueError("this JobStore counts jobs per owner: pass owner=")
        token = await self._limiter.acquire(owner)
        if token is None:
            raise JobOwnerLimitException()
        return token

    async def renew(self, *tokens: str | None) -> int:
        """Give slots their whole life again. Never raises for the limiter.

        Args:
            *tokens (str | None): The tokens; ``None`` is skipped.

        Returns:
            int: How many slots the limiter said are gone.
        """
        if self._limiter is None:
            return 0
        return await self._each("renew", self._limiter.renew, tokens)

    async def release(self, *tokens: str | None) -> None:
        """Give slots back. Never raises for the limiter: the TTL covers it.

        Args:
            *tokens (str | None): The tokens; ``None`` is skipped.
        """
        if self._limiter is not None:
            await self._each("release", self._limiter.release, tokens)

    async def _each(
        self,
        verb: str,
        call: Callable[[str], Awaitable[bool]],
        tokens: tuple[str | None, ...],
    ) -> int:
        """Run ``call`` on each token, stopping at the first failure.

        A Redis that failed one call will fail the next, and a sweep over many
        rows would wait for each. The log names no token: it has the owner.

        Args:
            verb (str): What is being done, for the log.
            call (Callable[[str], Awaitable[bool]]): The limiter method.
            tokens (tuple[str | None, ...]): The tokens; ``None`` is skipped.

        Returns:
            int: How many calls answered ``False``.
        """
        held = [token for token in tokens if token is not None]
        gone = 0
        for done, token in enumerate(held):
            try:
                async with asyncio.timeout(SLOT_CALL_TIMEOUT_SECONDS):
                    gone += not await call(token)
            except Exception as exc:
                logger.warning(
                    "could not %s %d job slot(s), left to expire by TTL: %s",
                    verb,
                    len(held) - done,
                    type(exc).__name__,
                )
                break
        return gone


def keep_slot(job: BaseJobModel, token: str | None) -> None:
    """Write the token of a reserved slot on a job row.

    Args:
        job (BaseJobModel): The job about to be inserted.
        token (str | None): What :meth:`JobSlots.reserve` returned. ``None``
            leaves the row as it is.
    """
    if token is not None and isinstance(job, JobSlotMixin):
        job.slot_token = token


def slot_of(job: BaseJobModel) -> str | None:
    """Return the token kept on a job row.

    Args:
        job (BaseJobModel): The job.

    Returns:
        str | None: The token, or ``None`` when the model has no such column
        or the job holds no slot.
    """
    return job.slot_token if isinstance(job, JobSlotMixin) else None


__all__: list[str] = [
    "SLOT_CALL_TIMEOUT_SECONDS",
    "SLOT_COLUMN",
    "JobSlotMixin",
    "JobSlots",
    "keep_slot",
    "slot_of",
]
