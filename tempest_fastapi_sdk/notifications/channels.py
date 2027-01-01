"""Where a notification goes: the channel contract and the SDK's three.

A channel gets a :class:`~tempest_fastapi_sdk.notifications.NotificationMessage`
already in the reader's language and reports what happened. It does not
store, retry or log: that is the
:class:`~tempest_fastapi_sdk.notifications.NotificationProcessor`'s job, and
it also guards every channel, so an implementation may simply raise.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any, Final, Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
from tempest_fastapi_sdk.db.retention import _as_manager
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.notifications.ack import NotificationAckSigner
from tempest_fastapi_sdk.notifications.delivery_log import push_delivery_results
from tempest_fastapi_sdk.notifications.schemas import (
    DeliveryOutcomeEnum,
    DeliveryResult,
    DeliverySkipReasonEnum,
    NotificationChannelEnum,
    NotificationMessage,
)
from tempest_fastapi_sdk.push.schemas import PushPayloadSchema

if TYPE_CHECKING:
    from tempest_fastapi_sdk.alerts.protocols import AdminMailer
    from tempest_fastapi_sdk.auth.user_mailer import UserMailer
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.push.service import DeviceService
    from tempest_fastapi_sdk.sse.broker import SSEBroker

DEFAULT_CLICK_URL: Final[str] = "/"
"""Where a push opens when the notification names no target."""

SSE_EVENT_NAME: Final[str] = "notification"
"""Event name the browser listens to on the stream."""


class NotificationChannel(Protocol):
    """One way of reaching a user.

    Attributes:
        name (str): Identifies the channel in the log, in
            ``notify(channels=...)`` and in the user's preferences.
        delivers_signals (bool): Whether the channel wants the events that
            carry no text. ``True`` for a stream that refreshes a screen,
            ``False`` for anything a person reads.
    """

    name: str
    delivers_signals: bool

    def deliver(
        self, notification: NotificationMessage, /
    ) -> Awaitable[Sequence[DeliveryResult]]:
        """Deliver one notification.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            Awaitable[Sequence[DeliveryResult]]: One result per attempt. A
            skip is a result too; an empty sequence is recorded as a
            ``NO_ADDRESS`` skip.
        """
        ...


class SSENotificationChannel:
    """Publish on the user's server-sent events stream.

    The event is named ``notification`` and carries every field of the
    message. A signal has ``title`` and ``message`` null and tells the page
    to refetch.

    Attributes:
        name (str): ``"sse"``.
        delivers_signals (bool): ``True``.
        ack_signer (NotificationAckSigner | None): Signs the
            acknowledgement URLs.
    """

    name: str = NotificationChannelEnum.SSE.value
    delivers_signals: bool = True

    def __init__(
        self,
        broker: SSEBroker,
        *,
        channel_for: Callable[[UserId], str] = str,
        ack_signer: NotificationAckSigner | None = None,
    ) -> None:
        """Initialize the channel.

        Args:
            broker (SSEBroker): The service's broker.
            channel_for (Callable[[UserId], str]): Names a user's stream.
                Defaults to the id as text, which is what
                :func:`~tempest_fastapi_sdk.sse.make_sse_router` uses when
                it is given no ``channel_for`` either.
            ack_signer (NotificationAckSigner | None): Puts in ``data`` the
                URL the client calls to say it received the notification.
                Without it, ``data`` goes as it was sent.
        """
        self._broker: SSEBroker = broker
        self._channel_for: Callable[[UserId], str] = channel_for
        self.ack_signer: NotificationAckSigner | None = ack_signer

    async def deliver(
        self, notification: NotificationMessage, /
    ) -> Sequence[DeliveryResult]:
        """Publish the notification.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            Sequence[DeliveryResult]: One ``DELIVERED``: the stream keeps no
            record of who was listening.
        """
        data = notification.data
        if self.ack_signer is not None:
            data = self.ack_signer.data_for(notification, self.name)
        await self._broker.publish(
            self._channel_for(notification.user_id),
            {
                "id": str(notification.id),
                "kind": notification.kind,
                "event": notification.event,
                "title": notification.title,
                "message": notification.message,
                "url": notification.url,
                "data": data,
                "created_at": notification.created_at.isoformat(),
            },
            event=SSE_EVENT_NAME,
            id=str(notification.id),
        )
        return [DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)]


class PushNotificationChannel:
    """Push to every browser and phone the user registered.

    Attributes:
        name (str): ``"push"``.
        delivers_signals (bool): ``False``.
        ack_signer (NotificationAckSigner | None): Signs the
            acknowledgement URLs.
    """

    name: str = NotificationChannelEnum.PUSH.value
    delivers_signals: bool = False

    def __init__(
        self,
        db: AsyncDatabaseManager | async_sessionmaker[AsyncSession],
        service_factory: Callable[[AsyncSession], DeviceService[Any, Any]],
        *,
        ack_signer: NotificationAckSigner | None = None,
    ) -> None:
        """Initialize the channel.

        Args:
            db (AsyncDatabaseManager | async_sessionmaker[AsyncSession]):
                Where each delivery gets its session: it runs after the
                request that caused it is gone.
            service_factory (Callable[[AsyncSession], DeviceService]): Builds
                the device service, the same factory ``make_push_router``
                takes.
            ack_signer (NotificationAckSigner | None): Puts in ``data`` the
                URL the client calls to say it received the notification.
                Without it, ``data`` goes as it was sent.
        """
        self._db: AsyncDatabaseManager = _as_manager(db)
        self._service_factory: Callable[[AsyncSession], DeviceService[Any, Any]] = (
            service_factory
        )
        self.ack_signer: NotificationAckSigner | None = ack_signer

    async def deliver(
        self, notification: NotificationMessage, /
    ) -> Sequence[DeliveryResult]:
        """Fan the notification out to the user's devices.

        The payload's ``data`` always has ``url`` (``/`` when the
        notification names no target, so a click opens the app instead of
        nothing), ``kind`` and ``notification_id``, with which the client
        marks the item read. With an ``ack_signer`` it also has the
        acknowledgement URL, the same one on every device.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            Sequence[DeliveryResult]: One per device, or a ``NO_DEVICE``
            skip.
        """
        data = notification.data
        if self.ack_signer is not None:
            data = self.ack_signer.data_for(notification, self.name)
        payload = PushPayloadSchema(
            title=notification.title,
            body=notification.message,
            data={
                **data,
                "url": notification.url or DEFAULT_CLICK_URL,
                "kind": notification.kind,
                "notification_id": str(notification.id),
            },
        )
        async with self._db.get_session_context() as session:
            service = self._service_factory(session)
            if service.delivery_log is None:
                result = await service.notify_user(notification.user_id, payload)
            else:
                result = await service.notify_user(
                    notification.user_id, payload, log_deliveries=False
                )
        return push_delivery_results(result)


class _EmailTextChannel:
    """What both e-mail channels share: the name and the plain-text message.

    Attributes:
        name (str): ``"email"``.
        delivers_signals (bool): ``False``.
        base_url (str | None): Prefix that turns ``url`` into a link.
    """

    name: str = NotificationChannelEnum.EMAIL.value
    delivers_signals: bool = False

    def __init__(self, *, base_url: str | None) -> None:
        """Keep the public address of the application.

        Args:
            base_url (str | None): As in :class:`EmailNotificationChannel`.
        """
        self.base_url: str | None = base_url

    def _compose(self, notification: NotificationMessage) -> tuple[str, str]:
        """Write the subject and the plain-text body.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            tuple[str, str]: ``(subject, body)``.
        """
        subject = " ".join((notification.title or "").split())
        lines = [notification.message or ""]
        link = self._link(notification.url)
        if link is not None:
            lines.extend(["", link])
        return subject, "\n".join(lines) + "\n"

    def _link(self, url: str | None) -> str | None:
        """Return the target as something clickable from an e-mail.

        Args:
            url (str | None): The notification's target.

        Returns:
            str | None: An absolute URL, or ``None`` when there is none.
        """
        if not url:
            return None
        if url.startswith(("http://", "https://")):
            return url
        if self.base_url is None:
            return None
        return f"{self.base_url.rstrip('/')}/{url.lstrip('/')}"


class EmailNotificationChannel(_EmailTextChannel):
    """Send the notification as a plain-text e-mail.

    Attributes:
        name (str): ``"email"``.
        delivers_signals (bool): ``False``.
        base_url (str | None): Prefix that turns ``url`` into a link.
    """

    def __init__(
        self,
        mailer: AdminMailer,
        address_of: Callable[[UserId], Awaitable[str | None]],
        *,
        base_url: str | None = None,
    ) -> None:
        """Initialize the channel.

        Args:
            mailer (AdminMailer): Sends the message —
                :class:`~tempest_fastapi_sdk.utils.EmailUtils` as is.
            address_of (Callable[[UserId], Awaitable[str | None]]): Reads
                the user's address. ``None`` skips the e-mail.
            base_url (str | None): Public address of the application
                (``https://app.example.com``). With it, a notification that
                has a ``url`` ends with the full link; without it, only an
                already absolute ``url`` is written, because a relative path
                means nothing in an inbox.
        """
        super().__init__(base_url=base_url)
        self._mailer: AdminMailer = mailer
        self._address_of: Callable[[UserId], Awaitable[str | None]] = address_of

    async def deliver(
        self, notification: NotificationMessage, /
    ) -> Sequence[DeliveryResult]:
        """E-mail the notification.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            Sequence[DeliveryResult]: ``DELIVERED``, or a ``NO_ADDRESS``
            skip.
        """
        address = await self._address_of(notification.user_id)
        if not address:
            return [
                DeliveryResult(
                    outcome=DeliveryOutcomeEnum.SKIPPED,
                    error_code=DeliverySkipReasonEnum.NO_ADDRESS.value,
                )
            ]
        subject, body = self._compose(notification)
        await self._mailer.send([address], subject, body)
        return [DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)]


class UserEmailNotificationChannel(_EmailTextChannel):
    """The e-mail channel that applies the verified-address rule.

    It loads the user row instead of an address and sends through
    :class:`~tempest_fastapi_sdk.auth.UserMailer`, so
    ``AUTH_EMAIL_VERIFIED_ONLY`` holds here too.

    Attributes:
        name (str): ``"email"``.
        delivers_signals (bool): ``False``.
        base_url (str | None): Prefix that turns ``url`` into a link.
    """

    def __init__(
        self,
        mailer: UserMailer,
        user_of: Callable[[UserId], Awaitable[BaseUserModel | None]],
        *,
        base_url: str | None = None,
    ) -> None:
        """Initialize the channel.

        Args:
            mailer (UserMailer): Sends the message and holds the rule.
            user_of (Callable[[UserId], Awaitable[BaseUserModel | None]]):
                Loads the user. ``None`` skips the e-mail.
            base_url (str | None): As in :class:`EmailNotificationChannel`.
        """
        super().__init__(base_url=base_url)
        self._user_mailer: UserMailer = mailer
        self._user_of: Callable[[UserId], Awaitable[BaseUserModel | None]] = user_of

    async def deliver(
        self, notification: NotificationMessage, /
    ) -> Sequence[DeliveryResult]:
        """E-mail the notification, if the user's address may be mailed.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            Sequence[DeliveryResult]: ``DELIVERED``, or a skip with
            ``NO_ADDRESS`` or ``EMAIL_UNVERIFIED``.
        """
        from tempest_fastapi_sdk.auth.user_mailer import UserMailOutcomeEnum

        user = await self._user_of(notification.user_id)
        if user is None:
            reason = DeliverySkipReasonEnum.NO_ADDRESS
        else:
            subject, body = self._compose(notification)
            outcome = await self._user_mailer.send_to_user(
                user, subject=subject, body=body
            )
            if outcome is UserMailOutcomeEnum.SENT:
                return [DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)]
            reason = DeliverySkipReasonEnum.EMAIL_UNVERIFIED
        return [
            DeliveryResult(outcome=DeliveryOutcomeEnum.SKIPPED, error_code=reason.value)
        ]


__all__: list[str] = [
    "DEFAULT_CLICK_URL",
    "SSE_EVENT_NAME",
    "EmailNotificationChannel",
    "NotificationChannel",
    "PushNotificationChannel",
    "SSENotificationChannel",
    "UserEmailNotificationChannel",
]
