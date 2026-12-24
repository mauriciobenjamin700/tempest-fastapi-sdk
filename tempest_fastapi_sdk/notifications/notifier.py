"""What the application calls to notify a user."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING
from uuid import UUID

from tempest_fastapi_sdk.api.redaction import redact_database_errors
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions.notifications import NotificationContentException
from tempest_fastapi_sdk.notifications.dispatch import (
    InProcessNotificationDispatcher,
    NotificationDispatcher,
)
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationJobSchema,
    NotificationParam,
)

if TYPE_CHECKING:
    from pydantic import JsonValue

    from tempest_fastapi_sdk.notifications.processor import NotificationProcessor
    from tempest_fastapi_sdk.notifications.texts import NotificationTexts

logger = logging.getLogger("tempest_fastapi_sdk.notifications")


class UserNotifier:
    """Send a notification to a user, from anywhere in the service.

    A notification is the side effect of something that already happened, so
    by default :meth:`notify` never raises: whatever goes wrong is logged and
    the order, the payment or the message that caused it goes on.

    Attributes:
        dispatcher (NotificationDispatcher): Takes the jobs.
        texts (NotificationTexts | None): Event texts, to refuse a bad event
            before it leaves.
    """

    def __init__(
        self,
        processor: NotificationProcessor | None = None,
        *,
        dispatcher: NotificationDispatcher | None = None,
        texts: NotificationTexts | None = None,
    ) -> None:
        """Initialize the notifier.

        Args:
            processor (NotificationProcessor | None): Processes the jobs in
                background tasks of this process. All a service without a
                broker needs.
            dispatcher (NotificationDispatcher | None): Sends the jobs
                elsewhere, such as a
                :class:`~tempest_fastapi_sdk.notifications.BrokerNotificationDispatcher`.
            texts (NotificationTexts | None): Event texts. Defaults to the
                processor's; pass it along with ``dispatcher``.

        Raises:
            ValueError: When both, or neither, of ``processor`` and
                ``dispatcher`` are given.
        """
        self.dispatcher: NotificationDispatcher
        self.texts: NotificationTexts | None = texts
        if processor is not None and dispatcher is None:
            self.dispatcher = InProcessNotificationDispatcher(processor)
            self.texts = texts or processor.texts
        elif dispatcher is not None and processor is None:
            self.dispatcher = dispatcher
        else:
            raise ValueError("pass a processor or a dispatcher, one of the two")

    def _check(self, job: NotificationJobSchema, *, strict: bool) -> bool | None:
        """Refuse a job nobody could read.

        Args:
            job (NotificationJobSchema): The job.
            strict (bool): Also refuse an event without text.

        Returns:
            bool | None: Whether the event has text, or ``None`` when there
            is no event or no texts to look in.

        Raises:
            NotificationContentException: When the job has no readable
                content.
        """
        ready = bool(job.title) and bool(job.message)
        if job.event is None:
            if not ready:
                raise NotificationContentException(
                    "A notification needs a title and a message, or an event"
                )
            return None
        if job.title is not None or job.message is not None:
            raise NotificationContentException(
                "Pass a title and a message, or an event, not both",
                details={"event": job.event},
            )
        if self.texts is not None:
            return self.texts.check(job.event, job.params, required=strict)
        if strict:
            raise NotificationContentException(
                f"Event {job.event!r} has no text: this notifier has no texts",
                details={"event": job.event},
            )
        return None

    async def notify(
        self,
        user_id: UserId,
        title: str | None = None,
        message: str | None = None,
        *,
        event: str | None = None,
        params: Mapping[str, NotificationParam] | None = None,
        kind: str = "general",
        data: Mapping[str, str] | None = None,
        url: str | None = None,
        channels: Sequence[str] | None = None,
        source: Mapping[str, JsonValue] | None = None,
        strict: bool = False,
    ) -> UUID | None:
        """Notify one user, with a ready-made text or with an event.

        Call it **after** the commit of whatever it announces. Delivery
        reads the database on another connection, so what the caller has not
        committed yet does not exist for it.

        Args:
            user_id (UserId): The recipient.
            title (str | None): Ready-made heading. Goes with ``message``.
            message (str | None): Ready-made text. Goes with ``title``.
            event (str | None): Catalog event, instead of a ready-made text:
                each recipient reads it in their own language. An event
                without text only reaches channels that take signals.
            params (Mapping[str, NotificationParam] | None): Values for the
                event's placeholders.
            kind (str): Category, the unit of opt-out.
            data (Mapping[str, str] | None): Extra payload for the client.
            url (str | None): Where a tap leads.
            channels (Sequence[str] | None): Restrict to these channels.
                ``None`` uses every configured one.
            source (Mapping[str, JsonValue] | None): What triggered it, for
                the delivery log.
            strict (bool): Raise instead of logging, and refuse an event
                without text. For a person sending by hand, who can fix it.

        Returns:
            UUID | None: The notification's id once it is accepted, or
            ``None`` when it was refused and logged.

        Raises:
            NotificationContentException: Only when ``strict``: no text, or
                a placeholder without a value.
            Exception: Only when ``strict``: whatever the dispatcher raised.
        """
        try:
            job = NotificationJobSchema(
                user_id=user_id,
                title=title,
                message=message,
                event=event,
                params=dict(params or {}),
                kind=kind,
                data=dict(data or {}),
                url=url,
                channels=None if channels is None else list(channels),
                source=None if source is None else dict(source),
            )
            job.has_text = self._check(job, strict=strict)
            await self.dispatcher.dispatch(job)
        except Exception as error:
            if strict:
                raise
            logger.error(
                "A notification of kind %r was not sent",
                kind,
                exc_info=redact_database_errors(error),
            )
            return None
        return job.id

    async def drain(self) -> None:
        """Wait for the background deliveries of this process.

        Call it on shutdown. A dispatcher that keeps nothing in memory has
        nothing to wait for.
        """
        if isinstance(self.dispatcher, InProcessNotificationDispatcher):
            await self.dispatcher.drain()


__all__: list[str] = ["UserNotifier"]
