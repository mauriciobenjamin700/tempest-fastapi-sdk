"""Store a notification and deliver it on every channel.

The half that runs after the request: in a background task of the API, or in
a worker when the service has a broker. It is the only writer of the inbox.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import datetime, timedelta
from typing import Final, Protocol
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.api.redaction import redact_rejected_values
from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
from tempest_fastapi_sdk.db.retention import _as_manager
from tempest_fastapi_sdk.db.upsert import dialect_insert
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions import IntegrationDisabledException
from tempest_fastapi_sdk.exceptions.notifications import NotificationContentException
from tempest_fastapi_sdk.notifications.channels import (
    NotificationChannel,
    PushNotificationChannel,
    SSENotificationChannel,
)
from tempest_fastapi_sdk.notifications.delivery_log import NotificationDeliveryLog
from tempest_fastapi_sdk.notifications.models import (
    CHANNEL_MAX_LENGTH,
    BaseNotificationModel,
)
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryOutcomeEnum,
    DeliveryResult,
    DeliverySkipReasonEnum,
    NotificationJobSchema,
    NotificationMessage,
)
from tempest_fastapi_sdk.notifications.texts import NotificationTexts
from tempest_fastapi_sdk.push.dispatcher import PushErrorCodeEnum
from tempest_fastapi_sdk.utils.datetime import utcnow

logger = logging.getLogger("tempest_fastapi_sdk.notifications")

DEFAULT_DELIVERY_TIMEOUT_SECONDS: Final[float] = 60.0
"""How long one channel may take with one notification."""

CLAIM_MARGIN_SECONDS: Final[float] = 5.0
"""What a claim lasts beyond the slowest delivery and its record.

Covers the difference between the clocks of two workers."""

CLAIM_POLL_SECONDS: Final[float] = 1.0
"""How often a worker asks for a claim another one holds."""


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

    With a delivery log, the row also carries a claim: while one worker
    delivers a notification, another one holding the same job waits. The
    claim expires, so a worker that dies does not hold it for ever.

    Attributes:
        channels (tuple[NotificationChannel, ...]): The channels this
            service has.
        texts (NotificationTexts | None): Event texts.
        delivery_log (NotificationDeliveryLog | None): Record of attempts.
        delivery_timeout (float): Seconds one channel may take.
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
        delivery_timeout: float = DEFAULT_DELIVERY_TIMEOUT_SECONDS,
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
                attempts. It is also what lets a second run of the same job
                finish the channels the first one did not reach.
            delivery_timeout (float): Seconds one channel may take with one
                notification. Past it the delivery is cut and recorded as
                failed, which is what bounds the claim.

        Raises:
            ValueError: When two channels have the same name, a name does
                not fit the delivery table, ``delivery_timeout`` is not
                positive, or a channel of the SDK has an ``ack_signer`` and
                there is no delivery log that tracks receipts.
        """
        if delivery_timeout <= 0:
            raise ValueError("delivery_timeout must be > 0")
        self.db: AsyncDatabaseManager = _as_manager(db)
        self.model: type[BaseNotificationModel] = model
        self.channels: tuple[NotificationChannel, ...] = tuple(channels)
        names = [channel.name for channel in self.channels]
        if len(set(names)) != len(names):
            raise ValueError(f"channel names must be unique, got {names}")
        too_long = [name for name in names if len(name) > CHANNEL_MAX_LENGTH]
        if too_long:
            raise ValueError(
                f"channel names take at most {CHANNEL_MAX_LENGTH} characters, "
                f"got {too_long}"
            )
        self.texts: NotificationTexts | None = texts
        self._locale_of: Callable[[UserId], Awaitable[str | None]] | None = locale_of
        self._preferences: NotificationPreferences | None = preferences
        self.delivery_log: NotificationDeliveryLog | None = delivery_log
        self.delivery_timeout: float = delivery_timeout
        if any(
            isinstance(channel, SSENotificationChannel | PushNotificationChannel)
            and channel.ack_signer is not None
            for channel in self.channels
        ):
            if delivery_log is None:
                raise ValueError(
                    "a channel with ack_signer needs a delivery_log: an "
                    "acknowledgement marks the delivery recorded there"
                )
            delivery_log.require_receipts()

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
        except Exception as error:
            logger.error(
                "Recipient language lookup failed; using the default",
                exc_info=redact_rejected_values(error),
            )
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
                rendered with the job's parameters, or the sender had text
                for the event and this side has none.
        """
        title, message = job.title, job.message
        if job.event is not None and self.texts is not None:
            text = self.texts.render(
                job.event, job.params, await self._locale(job.user_id)
            )
            if text is not None:
                title, message = text
        if job.has_text and title is None:
            raise NotificationContentException(
                f"Event {job.event!r} left with text, and there is none here: "
                "this process has another catalog, another default_locale or no texts",
                details={"event": job.event},
            )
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

    async def _store(
        self, notification: NotificationMessage, claim: datetime | None
    ) -> bool:
        """Write the inbox row, once per notification id.

        Args:
            notification (NotificationMessage): What to store.
            claim (datetime | None): Until when this run delivers alone.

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
                    claimed_until=claim,
                )
                .on_conflict_do_nothing(index_elements=["id"])
                .returning(self.model.id)
            )
            return result.scalar_one_or_none() is not None

    def _claim_end(self) -> datetime | None:
        """Return until when a claim taken now holds.

        Returns:
            datetime | None: Longer than any run can take, or ``None``
            without a delivery log: a second run then never delivers.
        """
        if self.delivery_log is None:
            return None
        return utcnow() + timedelta(
            seconds=self.delivery_timeout
            + self.delivery_log.write_timeout
            + CLAIM_MARGIN_SECONDS
        )

    async def _claim(self, notification_id: UUID) -> datetime | None:
        """Take the deliveries of a stored notification for this run.

        Waits while another worker holds them. That one either finishes and
        lets go, or dies, and its claim expires.

        Args:
            notification_id (UUID): The notification.

        Returns:
            datetime | None: This run's claim, or ``None`` when the row was
            deleted meanwhile and there is nothing left to deliver.
        """
        model = self.model
        while True:
            end = self._claim_end()
            async with self.db.get_session_context() as session:
                taken = await session.scalar(
                    update(model)
                    .where(
                        model.id == notification_id,
                        or_(
                            model.claimed_until.is_(None),
                            model.claimed_until < utcnow(),
                        ),
                    )
                    .values(claimed_until=end, updated_at=model.updated_at)
                    .returning(model.id)
                    .execution_options(synchronize_session=False)
                )
                if taken is not None:
                    return end
                if (
                    await session.scalar(
                        select(model.id).where(model.id == notification_id)
                    )
                    is None
                ):
                    return None
            await asyncio.sleep(CLAIM_POLL_SECONDS)

    async def _release(self, notification_id: UUID, claim: datetime) -> None:
        """Let go of a claim, unless another worker already took it over.

        Args:
            notification_id (UUID): The notification.
            claim (datetime): What this run was given.
        """
        model = self.model
        try:
            async with self.db.get_session_context() as session:
                await session.execute(
                    update(model)
                    .where(model.id == notification_id, model.claimed_until == claim)
                    .values(claimed_until=None, updated_at=model.updated_at)
                    .execution_options(synchronize_session=False)
                )
        except Exception as error:
            logger.error(
                "The claim of notification %s was not released and has to expire",
                notification_id,
                exc_info=redact_rejected_values(error),
            )

    async def process(self, job: NotificationJobSchema) -> None:
        """Store and deliver one job.

        Safe to run again with the same job, as a broker that redelivers
        does, one after the other or at the same time. The inbox row is
        written once. With a delivery log, a second run waits for the first
        and then delivers only on the channels that have no record; without
        one, it delivers nothing. A signal is not stored, so it goes out on
        every run.

        What no lock can undo: a worker that dies between the provider's
        answer and the record leaves no trace of having sent, and the next
        run sends on that channel again.

        Args:
            job (NotificationJobSchema): What the sender dispatched.

        Raises:
            NotificationContentException: When the event's text cannot be
                rendered, or the sender had text for the event and this
                side has none. Nothing is stored or delivered.
            Exception: When the inbox row cannot be written. A consumer
                that retries, such as one subscribed to a
                :func:`~tempest_fastapi_sdk.queue.retry_queues` topology,
                then tries again; a plain subscription drops the message. A
                database error comes without the row it refused, whose text
                belongs to the user. A failing channel never raises.
        """
        failure: BaseException
        try:
            return await self._process(job)
        except Exception as error:
            failure = redact_rejected_values(error)
            if failure is error:
                raise
        raise failure

    async def _process(self, job: NotificationJobSchema) -> None:
        """Store and deliver one job, raising the database's own errors.

        Args:
            job (NotificationJobSchema): What the sender dispatched.
        """
        notification = await self._message(job)
        if notification.is_signal:
            await self._deliver_all(notification, job, frozenset())
            return
        claim = self._claim_end()
        done: frozenset[str] = frozenset()
        if not await self._store(notification, claim):
            if self.delivery_log is None:
                logger.info("Notification %s was already processed", job.id)
                return
            claim = await self._claim(job.id)
            if claim is None:
                logger.info("Notification %s was deleted meanwhile", job.id)
                return
            done = await self.delivery_log.channels_of(job.id)
        await self._deliver_all(notification, job, done)
        if claim is not None:
            await self._release(job.id, claim)

    async def _deliver_all(
        self,
        notification: NotificationMessage,
        job: NotificationJobSchema,
        done: frozenset[str],
    ) -> None:
        """Deliver on every channel the job still needs.

        Args:
            notification (NotificationMessage): What to deliver.
            job (NotificationJobSchema): The job.
            done (frozenset[str]): Channels an earlier run recorded.
        """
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
        mistake. So does a channel that outlives ``delivery_timeout``.

        Args:
            channel (NotificationChannel): The channel.
            notification (NotificationMessage): What to deliver.
            job (NotificationJobSchema): The job, for the record.
        """
        results: Sequence[DeliveryResult]
        try:
            async with asyncio.timeout(self.delivery_timeout):
                results = await self._attempt(channel, notification)
        except IntegrationDisabledException:
            results = _skip(DeliverySkipReasonEnum.INTEGRATION_DISABLED)
        except Exception as error:
            logger.error(
                "Notification %s failed on channel %s",
                notification.id,
                channel.name,
                exc_info=redact_rejected_values(error),
            )
            results = [
                DeliveryResult(
                    outcome=DeliveryOutcomeEnum.FAILED,
                    error_code=PushErrorCodeEnum.UNEXPECTED_ERROR.value,
                )
            ]
        await self._record(channel.name, results, notification, job)

    async def _attempt(
        self, channel: NotificationChannel, notification: NotificationMessage
    ) -> Sequence[DeliveryResult]:
        """Ask the preferences, then the channel.

        Args:
            channel (NotificationChannel): The channel.
            notification (NotificationMessage): What to deliver.

        Returns:
            Sequence[DeliveryResult]: At least one result: a channel that
            reports nothing had nobody to reach, and a record is what stops
            the next run from asking it again.
        """
        if self._preferences is not None and not await self._preferences.allows(
            notification.user_id, notification.kind, channel.name
        ):
            return _skip(DeliverySkipReasonEnum.OPTED_OUT)
        results = await channel.deliver(notification)
        return results or _skip(DeliverySkipReasonEnum.NO_ADDRESS)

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
