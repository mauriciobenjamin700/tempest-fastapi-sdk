"""Store a notification and deliver it on every channel.

The half that runs after the request: in a background task of the API, or in
a worker when the service has a broker. It is the only writer of the inbox.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
from tempest_fastapi_sdk.db.retention import _as_manager
from tempest_fastapi_sdk.db.upsert import dialect_insert
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions import IntegrationDisabledException
from tempest_fastapi_sdk.notifications.channels import NotificationChannel
from tempest_fastapi_sdk.notifications.delivery_log import NotificationDeliveryLog
from tempest_fastapi_sdk.notifications.models import BaseNotificationModel
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryOutcomeEnum,
    DeliveryResult,
    DeliverySkipReasonEnum,
    NotificationJobSchema,
    NotificationMessage,
)
from tempest_fastapi_sdk.notifications.texts import NotificationTexts
from tempest_fastapi_sdk.push.dispatcher import PushErrorCodeEnum

logger = logging.getLogger("tempest_fastapi_sdk.notifications")


class NotificationPreferences(Protocol):
    """Answers whether a user wants a kind of notification on a channel."""

    def allows(self, user_id: UserId, kind: str, channel: str, /) -> Awaitable[bool]:
        """Return whether the delivery may happen.

        Args:
            user_id (UserId): The recipient.
            kind (str): The notification's category.
            channel (str): The channel's name.

        Returns:
            Awaitable[bool]: ``False`` when the user opted out.
        """
        ...


def _skip(reason: DeliverySkipReasonEnum) -> list[DeliveryResult]:
    """Build the result of a delivery that was not attempted.

    Args:
        reason (DeliverySkipReasonEnum): Why.

    Returns:
        list[DeliveryResult]: The single skip.
    """
    return [
        DeliveryResult(outcome=DeliveryOutcomeEnum.SKIPPED, error_code=reason.value)
    ]


class NotificationProcessor:
    """Write the inbox row, then deliver on each channel independently.

    The row is committed before any channel runs, so a delivery that breaks
    never costs the user the notification, and a client that reacts to the
    push finds the item in the inbox.

    Attributes:
        channels (tuple[NotificationChannel, ...]): The channels this
            service has.
        texts (NotificationTexts | None): Event texts.
        delivery_log (NotificationDeliveryLog | None): Record of attempts.
    """

    def __init__(
        self,
        *,
        db: AsyncDatabaseManager | async_sessionmaker[AsyncSession],
        model: type[BaseNotificationModel],
        channels: Iterable[NotificationChannel] = (),
        texts: NotificationTexts | None = None,
        locale_of: Callable[[UserId], Awaitable[str | None]] | None = None,
        preferences: NotificationPreferences | None = None,
        delivery_log: NotificationDeliveryLog | None = None,
    ) -> None:
        """Initialize the processor.

        Args:
            db (AsyncDatabaseManager | async_sessionmaker[AsyncSession]):
                Where the inbox lives.
            model (type[BaseNotificationModel]): The project's inbox table.
            channels (Iterable[NotificationChannel]): The channels to
                deliver on. Empty keeps an inbox only.
            texts (NotificationTexts | None): Event texts. Without it, an
                event is always a signal.
            locale_of (Callable[[UserId], Awaitable[str | None]] | None):
                Reads the recipient's language. Without it, or when it
                answers ``None``, the default language of ``texts``.
            preferences (NotificationPreferences | None): Opt-outs. Without
                it, everything is allowed.
            delivery_log (NotificationDeliveryLog | None): Record of
                attempts.

        Raises:
            ValueError: When two channels have the same name.
        """
        self.db: AsyncDatabaseManager = _as_manager(db)
        self.model: type[BaseNotificationModel] = model
        self.channels: tuple[NotificationChannel, ...] = tuple(channels)
        names = [channel.name for channel in self.channels]
        if len(set(names)) != len(names):
            raise ValueError(f"channel names must be unique, got {names}")
        self.texts: NotificationTexts | None = texts
        self._locale_of: Callable[[UserId], Awaitable[str | None]] | None = locale_of
        self._preferences: NotificationPreferences | None = preferences
        self.delivery_log: NotificationDeliveryLog | None = delivery_log

    async def _locale(self, user_id: UserId) -> str | None:
        """Read the recipient's language, falling back on failure.

        Args:
            user_id (UserId): The recipient.

        Returns:
            str | None: The language, or ``None`` for the default one.
        """
        if self._locale_of is None:
            return None
        try:
            return await self._locale_of(user_id)
        except Exception:
            logger.exception("Recipient language lookup failed; using the default")
            return None

    async def _message(self, job: NotificationJobSchema) -> NotificationMessage:
        """Resolve the job's text for its recipient.

        Args:
            job (NotificationJobSchema): The job.

        Returns:
            NotificationMessage: The message, a signal when the event has no
            text.

        Raises:
            NotificationContentException: When the event's text cannot be
                rendered with the job's parameters.
        """
        title, message = job.title, job.message
        if job.event is not None and self.texts is not None:
            text = self.texts.render(
                job.event, job.params, await self._locale(job.user_id)
            )
            if text is not None:
                title, message = text
        return NotificationMessage(
            id=job.id,
            user_id=job.user_id,
            kind=job.kind,
            event=job.event,
            title=title,
            message=message,
            url=job.url,
            data=job.data,
            created_at=job.created_at,
        )

    async def _store(self, notification: NotificationMessage) -> bool:
        """Write the inbox row, once per notification id.

        Args:
            notification (NotificationMessage): What to store.

        Returns:
            bool: ``False`` when the row was already there.
        """
        async with self.db.get_session_context() as session:
            result = await session.execute(
                dialect_insert(session, self.model)
                .values(
                    id=notification.id,
                    user_id=notification.user_id,
                    kind=notification.kind,
                    title=notification.title,
                    message=notification.message,
                    url=notification.url,
                    data=notification.data,
                    created_at=notification.created_at,
                )
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(self.model.id)
            )
            return result.scalar_one_or_none() is not None

    async def process(self, job: NotificationJobSchema) -> None:
        """Store and deliver one job.

        Safe to run twice with the same job, as a broker that redelivers
        does. The inbox row is written once; the second run then delivers
        only on the channels the delivery log has no record of, or on none
        when there is no log to ask.

        Args:
            job (NotificationJobSchema): What the sender dispatched.

        Raises:
            NotificationContentException: When the event's text cannot be
                rendered. Nothing is stored or delivered.
            Exception: Whatever the database raises while the inbox row is
                written, so that a broker retries. A failing channel never
                raises.
        """
        notification = await self._message(job)
        done: frozenset[str] = frozenset()
        if not notification.is_signal and not await self._store(notification):
            if self.delivery_log is None:
                logger.info("Notification %s was already processed", job.id)
                return
            done = await self.delivery_log.channels_of(job.id)
        wanted = None if job.channels is None else set(job.channels)
        targets = [
            channel
            for channel in self.channels
            if channel.name not in done
            and (wanted is None or channel.name in wanted)
            and (channel.delivers_signals or not notification.is_signal)
        ]
        absent = (wanted or set()) - {channel.name for channel in self.channels} - done
        await asyncio.gather(
            *(self._deliver(channel, notification, job) for channel in targets),
            *(
                self._record(
                    name,
                    _skip(DeliverySkipReasonEnum.CHANNEL_NOT_CONFIGURED),
                    notification,
                    job,
                )
                for name in sorted(absent)
            ),
        )

    async def _deliver(
        self,
        channel: NotificationChannel,
        notification: NotificationMessage,
        job: NotificationJobSchema,
    ) -> None:
        """Deliver on one channel and record it. Never raises.

        A preference lookup that fails counts as a failed delivery, not as a
        permission: sending to someone who may have opted out is the worse
        mistake.

        Args:
            channel (NotificationChannel): The channel.
            notification (NotificationMessage): What to deliver.
            job (NotificationJobSchema): The job, for the record.
        """
        results: Sequence[DeliveryResult]
        try:
            if self._preferences is not None and not await self._preferences.allows(
                notification.user_id, notification.kind, channel.name
            ):
                results = _skip(DeliverySkipReasonEnum.OPTED_OUT)
            else:
                results = await channel.deliver(notification)
        except IntegrationDisabledException:
            results = _skip(DeliverySkipReasonEnum.INTEGRATION_DISABLED)
        except Exception:
            logger.exception(
                "Notification %s failed on channel %s", notification.id, channel.name
            )
            results = [
                DeliveryResult(
                    outcome=DeliveryOutcomeEnum.FAILED,
                    error_code=PushErrorCodeEnum.UNEXPECTED_ERROR.value,
                )
            ]
        await self._record(channel.name, results, notification, job)

    async def _record(
        self,
        channel: str,
        results: Sequence[DeliveryResult],
        notification: NotificationMessage,
        job: NotificationJobSchema,
    ) -> None:
        """Write the attempts to the delivery log, when there is one.

        A signal has no inbox row, so its record carries no
        ``notification_id``: the column may be a foreign key to the inbox.

        Args:
            channel (str): The channel's name.
            results (Sequence[DeliveryResult]): What it reported.
            notification (NotificationMessage): What was delivered.
            job (NotificationJobSchema): The job, for its ``source``.
        """
        if self.delivery_log is None:
            return
        await self.delivery_log.record(
            notification.user_id,
            channel,
            results,
            kind=notification.kind,
            notification_id=None if notification.is_signal else notification.id,
            source=job.source,
        )


__all__: list[str] = ["NotificationPreferences", "NotificationProcessor"]
