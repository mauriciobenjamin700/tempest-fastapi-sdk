"""The delivery log: what was sent, what was refused, what never left.

One table for every channel, push included, that only grows. It exists to answer
"why did this user not get the notification?", so it also records the
attempts that never reached a provider.

Writing is best effort by contract. Every write opens its own session, so it
neither joins the caller's transaction nor rolls it back, and a failure ends
in the application log instead of in the caller.

A connection of its own is also one the caller can block. The foreign key to
the user needs a lock on the user's row, and a caller that holds that row and
waits for the log would wait for itself, where no database sees a deadlock.
So a write keeps its caller for a limited time, and the log is meant to be
called after the commit.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from enum import Enum
from typing import Any, Final, cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from tempest_fastapi_sdk.api.redaction import redact_rejected_values
from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
from tempest_fastapi_sdk.db.pages import OffsetPageDict
from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.db.retention import _as_manager
from tempest_fastapi_sdk.db.transaction import transaction
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.notifications.models import (
    CHANNEL_MAX_LENGTH,
    ERROR_CODE_MAX_LENGTH,
    KIND_MAX_LENGTH,
    MESSAGE_ID_MAX_LENGTH,
    TARGET_MAX_LENGTH,
    BaseNotificationDeliveryModel,
)
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryFailureSchema,
    DeliveryOutcomeEnum,
    DeliveryReceiptResponseSchema,
    DeliveryResponseSchema,
    DeliveryResult,
    DeliverySkipReasonEnum,
    DeliveryTotalSchema,
    NotificationChannelEnum,
)
from tempest_fastapi_sdk.push.schemas import PushFanoutResult
from tempest_fastapi_sdk.utils.datetime import utcnow

logger = logging.getLogger("tempest_fastapi_sdk.notifications")

INSERT_BATCH_SIZE: Final[int] = 1000
"""Rows per ``INSERT``. PostgreSQL takes at most 32 767 bind parameters in a
statement, and a row of this table uses fewer than twenty."""

DEFAULT_WRITE_TIMEOUT_SECONDS: Final[float] = 5.0
"""How long a write may keep its caller waiting."""


def _cut(text: str | None, limit: int) -> str | None:
    """Fit a text in its column.

    PostgreSQL refuses a longer one, and a shortened record answers more
    than a missing one.

    Args:
        text (str | None): The text.
        limit (int): The column's length.

    Returns:
        str | None: The text, shortened, or ``None`` when there is none.
    """
    return text[:limit] if text else None


def push_delivery_results(result: PushFanoutResult) -> list[DeliveryResult]:
    """Translate a push fan-out into delivery results.

    Args:
        result (PushFanoutResult): What
            :meth:`~tempest_fastapi_sdk.push.DeviceService.notify_user`
            returned.

    Returns:
        list[DeliveryResult]: One per device, masked. A fan-out that reached
        no device at all becomes a single ``NO_DEVICE`` skip.
    """
    entries = [
        DeliveryResult(
            outcome=(
                DeliveryOutcomeEnum.DELIVERED
                if device.delivered
                else DeliveryOutcomeEnum.PRUNED
                if device.pruned
                else DeliveryOutcomeEnum.FAILED
            ),
            target=device.masked_token,
            message_id=device.message_id,
            error_code=device.error_code,
            status_code=device.status_code,
        )
        for device in result.results
    ]
    entries.extend(
        DeliveryResult(
            outcome=DeliveryOutcomeEnum.SKIPPED,
            target=target,
            error_code=DeliverySkipReasonEnum.NO_TRANSPORT.value,
        )
        for target in result.skipped
    )
    return entries or [
        DeliveryResult(
            outcome=DeliveryOutcomeEnum.SKIPPED,
            error_code=DeliverySkipReasonEnum.NO_DEVICE.value,
        )
    ]


class NotificationDeliveryLog:
    """Append to, and read, the delivery table.

    The ``record*`` methods never raise. The reads and
    :meth:`mark_received` do, like any query.

    Call the ``record*`` methods **after** committing. A transaction that
    still holds the recipient's row, or any write on SQLite, keeps the log
    waiting. The caller goes on after ``write_timeout`` and the record is
    written once the lock is gone, but each such call costs that wait and a
    connection.

    Attributes:
        db (AsyncDatabaseManager): Where every session comes from.
        model (type[BaseNotificationDeliveryModel]): The project's table.
        write_timeout (float): Seconds a write may keep its caller waiting.
    """

    def __init__(
        self,
        db: AsyncDatabaseManager | async_sessionmaker[AsyncSession],
        model: type[BaseNotificationDeliveryModel],
        *,
        write_timeout: float = DEFAULT_WRITE_TIMEOUT_SECONDS,
    ) -> None:
        """Initialize the log.

        Args:
            db (AsyncDatabaseManager | async_sessionmaker[AsyncSession]):
                The database, never a request's session: a log written on
                the caller's transaction disappears with its rollback.
            model (type[BaseNotificationDeliveryModel]): The concrete table.
            write_timeout (float): Seconds a write may keep its caller
                waiting. One that takes longer goes on in the background,
                with a warning.

        Raises:
            ValueError: When ``write_timeout`` is not positive.
        """
        if write_timeout <= 0:
            raise ValueError("write_timeout must be > 0")
        self.db: AsyncDatabaseManager = _as_manager(db)
        self.model: type[BaseNotificationDeliveryModel] = model
        self.write_timeout: float = write_timeout
        self._writes: set[asyncio.Task[None]] = set()

    @property
    def tracks_receipts(self) -> bool:
        """Return whether the table has a ``received_at`` column.

        Returns:
            bool: ``True`` with
            :class:`~tempest_fastapi_sdk.notifications.NotificationReceiptMixin`.
        """
        return isinstance(
            getattr(self.model, "received_at", None), InstrumentedAttribute
        )

    def require_receipts(self) -> None:
        """Refuse a table that has nowhere to keep a receipt.

        What the router and the processor call when they are given an
        acknowledgement signer, so the mistake shows at start-up.

        Raises:
            ValueError: When the table has no ``received_at``.
        """
        if not self.tracks_receipts:
            raise ValueError(
                f"{self.model.__name__} has no received_at column, which "
                "acknowledgement URLs need: add NotificationReceiptMixin to the "
                "model, or build it with "
                "make_notification_delivery_model(track_receipts=True), and "
                "create the column with a migration"
            )

    async def _insert(self, rows: Sequence[dict[str, Any]]) -> None:
        """Insert every row in one transaction, or none. Never raises.

        Args:
            rows (Sequence[dict[str, Any]]): The rows.
        """
        try:
            async with self.db.get_session_context() as session, transaction(session):
                repository = BaseRepository(session, model=self.model)
                for start in range(0, len(rows), INSERT_BATCH_SIZE):
                    await repository.bulk_create_values(
                        list(rows[start : start + INSERT_BATCH_SIZE])
                    )
        except Exception as error:
            logger.error(
                "%d delivery record(s) on channel %s were not written",
                len(rows),
                rows[0]["channel"],
                exc_info=redact_rejected_values(error),
            )

    async def _append(self, rows: Sequence[dict[str, Any]]) -> None:
        """Insert rows, keeping the caller no longer than ``write_timeout``.

        The insert is a task of its own. Past the limit the caller leaves
        and the task stays: what it waits for is usually the caller's own
        transaction, which can only end once the caller goes on.

        Args:
            rows (Sequence[dict[str, Any]]): The rows.
        """
        if not rows:
            return
        write = asyncio.get_running_loop().create_task(self._insert(rows))
        self._writes.add(write)
        write.add_done_callback(self._writes.discard)
        await asyncio.wait({write}, timeout=self.write_timeout)
        if not write.done():
            logger.warning(
                "%d delivery record(s) on channel %s still wait for the database "
                "after %s s; call the log after the commit",
                len(rows),
                rows[0]["channel"],
                self.write_timeout,
            )

    async def drain(self) -> None:
        """Wait for the records that outlived their caller.

        Call it on shutdown, before the database disconnects.
        :meth:`~tempest_fastapi_sdk.notifications.UserNotifier.drain` does it
        for the log of its processor.
        """
        while self._writes:
            await asyncio.gather(*self._writes)

    async def record(
        self,
        user_id: UserId,
        channel: str,
        results: Iterable[DeliveryResult],
        *,
        kind: str | None = None,
        notification_id: UUID | None = None,
        source: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Append one row per result.

        Args:
            user_id (UserId): The recipient.
            channel (str): The channel's name.
            results (Iterable[DeliveryResult]): What the channel reported.
            kind (str | None): The flow that sent it.
            notification_id (UUID | None): The notification delivered.
            source (Mapping[str, JsonValue] | None): What triggered it.
        """
        await self._append(
            [
                {
                    "user_id": user_id,
                    "notification_id": notification_id,
                    "channel": channel[:CHANNEL_MAX_LENGTH],
                    "kind": _cut(kind, KIND_MAX_LENGTH),
                    "outcome": DeliveryOutcomeEnum(result.outcome).value,
                    "target": _cut(result.target, TARGET_MAX_LENGTH),
                    "message_id": _cut(result.message_id, MESSAGE_ID_MAX_LENGTH),
                    "error_code": _cut(result.error_code, ERROR_CODE_MAX_LENGTH),
                    "status_code": result.status_code,
                    "source": dict(source) if source is not None else None,
                }
                for result in results
            ]
        )

    async def record_push(
        self,
        user_id: UserId,
        result: PushFanoutResult,
        /,
        *,
        kind: str | None = None,
        source: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Record a push fan-out, one row per device.

        What :class:`~tempest_fastapi_sdk.push.DeviceService` calls when it
        is built with ``delivery_log=``.

        Args:
            user_id (UserId): The recipient.
            result (PushFanoutResult): What happened to each device.
            kind (str | None): The flow that sent it.
            source (Mapping[str, JsonValue] | None): What triggered it.
        """
        await self.record(
            user_id,
            NotificationChannelEnum.PUSH.value,
            push_delivery_results(result),
            kind=kind,
            source=source,
        )

    async def record_skipped(
        self,
        user_ids: Iterable[UserId],
        *,
        channel: str,
        reason: DeliverySkipReasonEnum | str,
        kind: str | None = None,
        source: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Record many recipients a campaign left out, in one insert.

        One statement up to :data:`INSERT_BATCH_SIZE` recipients, one per
        batch above it, all in the same transaction: either every recipient
        is recorded or none is.

        Args:
            user_ids (Iterable[UserId]): Who was left out.
            channel (str): The channel that was not used.
            reason (DeliverySkipReasonEnum | str): Why. A project's own
                reason may be any short string.
            kind (str | None): The flow.
            source (Mapping[str, JsonValue] | None): What triggered it.
        """
        shared = dict(source) if source is not None else None
        code = str(reason.value) if isinstance(reason, Enum) else reason
        await self._append(
            [
                {
                    "user_id": user_id,
                    "channel": channel[:CHANNEL_MAX_LENGTH],
                    "kind": _cut(kind, KIND_MAX_LENGTH),
                    "outcome": DeliveryOutcomeEnum.SKIPPED.value,
                    "error_code": _cut(code, ERROR_CODE_MAX_LENGTH),
                    "source": shared,
                }
                for user_id in user_ids
            ]
        )

    async def mark_received(self, notification_id: UUID, channel: str) -> bool:
        """Keep the time a client confirmed a notification on a channel.

        Marks every ``delivered`` row of the pair, one per device on push:
        all of them got the same URL, so what is known is that at least one
        received it. A failed or skipped attempt is never marked.

        The first call wins. The rows are taken in one statement, in ``id``
        order, so simultaneous calls neither overwrite the time nor lock
        each other out.

        Args:
            notification_id (UUID): The notification.
            channel (str): The channel's name.

        Returns:
            bool: ``False`` when nothing was delivered there, or the record
            is not written yet.

        Raises:
            ValueError: When the table has no ``received_at``.
        """
        self.require_receipts()
        model: Any = self.model
        delivered = (
            model.notification_id == notification_id,
            model.channel == channel[:CHANNEL_MAX_LENGTH],
            model.outcome == DeliveryOutcomeEnum.DELIVERED.value,
        )
        pending = (
            select(model.id)
            .where(*delivered, model.received_at.is_(None))
            .order_by(model.id)
            .with_for_update()
        )
        async with self.db.get_session_context() as session, transaction(session):
            marked = await session.scalars(
                update(model)
                .where(model.id.in_(pending), model.received_at.is_(None))
                .values(received_at=utcnow())
                .returning(model.id)
                .execution_options(synchronize_session=False)
            )
            if marked.first() is not None:
                return True
            known = await session.scalar(select(model.id).where(*delivered).limit(1))
            return known is not None

    async def channels_of(self, notification_id: UUID) -> frozenset[str]:
        """Return the channels that already have a row for a notification.

        Args:
            notification_id (UUID): The notification.

        Returns:
            frozenset[str]: Channel names, empty when nothing was recorded.
        """
        async with self.db.get_session_context() as session:
            rows = await session.scalars(
                select(self.model.channel)
                .where(self.model.notification_id == notification_id)
                .distinct()
            )
            return frozenset(rows)

    async def page(
        self,
        user_id: UserId,
        *,
        page: int = 1,
        page_size: int = 20,
        channel: str | None = None,
    ) -> OffsetPageDict[DeliveryResponseSchema]:
        """Read one user's history, newest first.

        Args:
            user_id (UserId): The recipient.
            page (int): 1-indexed page number.
            page_size (int): Lines per page.
            channel (str | None): Only this channel.

        Returns:
            OffsetPageDict[DeliveryResponseSchema]: The page. Its lines are
            :class:`~tempest_fastapi_sdk.notifications.DeliveryReceiptResponseSchema`
            when the table tracks receipts.
        """
        line: type[DeliveryResponseSchema] = (
            DeliveryReceiptResponseSchema
            if self.tracks_receipts
            else DeliveryResponseSchema
        )
        filters: dict[str, Any] = {"user_id": user_id}
        if channel is not None:
            filters["channel"] = channel
        async with self.db.get_session_context() as session:
            result = await BaseRepository(session, model=self.model).paginate(
                filters=filters,
                page=page,
                page_size=page_size,
                query=select(self.model).order_by(
                    self.model.created_at.desc(), self.model.id
                ),
            )
            return {
                "items": [line.model_validate(row) for row in result["items"]],
                "total": result["total"],
                "page": result["page"],
                "page_size": result["page_size"],
                "pages": result["pages"],
            }

    def _between(
        self,
        query: Select[Any],
        since: datetime | None,
        until: datetime | None,
        channel: str | None,
    ) -> Select[Any]:
        """Apply the period and channel of a report.

        Args:
            query (Select[Any]): The aggregate.
            since (datetime | None): First instant, inclusive.
            until (datetime | None): Last instant, exclusive.
            channel (str | None): Only this channel.

        Returns:
            Select[Any]: The filtered query.
        """
        if since is not None:
            query = query.where(self.model.created_at >= since)
        if until is not None:
            query = query.where(self.model.created_at < until)
        if channel is not None:
            query = query.where(self.model.channel == channel)
        return query

    async def totals(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        channel: str | None = None,
    ) -> list[DeliveryTotalSchema]:
        """Count attempts by channel, flow and outcome.

        Args:
            since (datetime | None): First instant, inclusive.
            until (datetime | None): Last instant, exclusive.
            channel (str | None): Only this channel.

        Returns:
            list[DeliveryTotalSchema]: Largest count first; ``[]`` when the
            period is empty.
        """
        count = func.count().label("count")
        keys = (self.model.channel, self.model.kind, self.model.outcome)
        query = self._between(
            cast("Select[Any]", select(*keys, count)), since, until, channel
        )
        async with self.db.get_session_context() as session:
            rows = await session.execute(
                query.group_by(*keys).order_by(count.desc(), *keys)
            )
            return [
                DeliveryTotalSchema.model_validate(dict(row)) for row in rows.mappings()
            ]

    async def failure_reasons(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        channel: str | None = None,
    ) -> list[DeliveryFailureSchema]:
        """Count what stopped the attempts that did not arrive.

        Args:
            since (datetime | None): First instant, inclusive.
            until (datetime | None): Last instant, exclusive.
            channel (str | None): Only this channel.

        Returns:
            list[DeliveryFailureSchema]: Most frequent reason first; ``[]``
            when everything arrived.
        """
        count = func.count().label("count")
        keys = (
            self.model.channel,
            self.model.outcome,
            self.model.error_code,
            self.model.status_code,
        )
        query = self._between(
            cast(
                "Select[Any]",
                select(*keys, count).where(
                    self.model.outcome != DeliveryOutcomeEnum.DELIVERED.value
                ),
            ),
            since,
            until,
            channel,
        )
        async with self.db.get_session_context() as session:
            rows = await session.execute(
                query.group_by(*keys).order_by(count.desc(), *keys)
            )
            return [
                DeliveryFailureSchema.model_validate(dict(row))
                for row in rows.mappings()
            ]


__all__: list[str] = [
    "DEFAULT_WRITE_TIMEOUT_SECONDS",
    "INSERT_BATCH_SIZE",
    "NotificationDeliveryLog",
    "push_delivery_results",
]
