"""Value and wire types of the notification center."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TypeAlias
from uuid import UUID, uuid4

from pydantic import ConfigDict, Field, JsonValue

from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.notifications.models import KIND_MAX_LENGTH
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.schemas.pagination import BasePaginationSchema
from tempest_fastapi_sdk.utils.datetime import utcnow

NotificationParam: TypeAlias = str | int | float | bool | None
"""A value a text placeholder takes. JSON scalars only, so the same params
survive a broker unchanged."""


class NotificationChannelEnum(StrEnum):
    """Names of the channels the SDK ships.

    A project's own channel uses any other string.

    Attributes:
        EMAIL: :class:`~tempest_fastapi_sdk.notifications.EmailNotificationChannel`.
        PUSH: :class:`~tempest_fastapi_sdk.notifications.PushNotificationChannel`,
            and every push :class:`~tempest_fastapi_sdk.push.DeviceService` logs.
        SSE: :class:`~tempest_fastapi_sdk.notifications.SSENotificationChannel`.
    """

    EMAIL = "email"
    PUSH = "push"
    SSE = "sse"


class DeliveryOutcomeEnum(StrEnum):
    """How one attempt on one channel ended.

    Attributes:
        DELIVERED: The channel accepted the message. On SSE that means it
            was published, whether or not a tab was open. Whether the
            client got it is ``received_at``, on a table that tracks
            receipts.
        FAILED: The channel refused it or broke.
        PRUNED: The provider disowned the device, which was deleted.
        SKIPPED: Nothing was sent; ``error_code`` says why.
    """

    DELIVERED = "delivered"
    FAILED = "failed"
    PRUNED = "pruned"
    SKIPPED = "skipped"


class DeliverySkipReasonEnum(StrEnum):
    """Why nothing was sent on a channel.

    Attributes:
        CHANNEL_NOT_CONFIGURED: The sender asked for a channel this service
            does not have.
        EMAIL_UNVERIFIED: The user never confirmed the e-mail address and
            the service mails only confirmed ones.
        INTEGRATION_DISABLED: The provider is switched off in this
            deployment.
        NO_ADDRESS: The user has no address on the channel.
        NO_DEVICE: No device was left to deliver to: none registered, or
            every one excluded by the call.
        NO_TRANSPORT: The device exists, but no transport reaches its
            platform.
        OPTED_OUT: The user turned this kind off on this channel.
    """

    CHANNEL_NOT_CONFIGURED = "CHANNEL_NOT_CONFIGURED"
    EMAIL_UNVERIFIED = "EMAIL_UNVERIFIED"
    INTEGRATION_DISABLED = "INTEGRATION_DISABLED"
    NO_ADDRESS = "NO_ADDRESS"
    NO_DEVICE = "NO_DEVICE"
    NO_TRANSPORT = "NO_TRANSPORT"
    OPTED_OUT = "OPTED_OUT"


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """What a channel reports about one attempt.

    Attributes:
        outcome (DeliveryOutcomeEnum): How it ended.
        target (str | None): Masked device. Never a token or an address.
        message_id (str | None): The provider's id for the message.
        error_code (str | None): Why it did not arrive.
        status_code (int | None): HTTP status of the refusal.
    """

    outcome: DeliveryOutcomeEnum
    target: str | None = None
    message_id: str | None = None
    error_code: str | None = None
    status_code: int | None = None


@dataclass(frozen=True, slots=True)
class NotificationMessage:
    """A notification as a channel receives it, already in one language.

    Attributes:
        id (UUID): The notification's id, the same as its inbox row.
        user_id (UserId): The recipient.
        kind (str): Category.
        event (str | None): The event that produced it, when there was one.
        title (str | None): Heading. ``None`` on a signal.
        message (str | None): Text. ``None`` on a signal.
        url (str | None): Where a tap leads.
        data (dict[str, str]): Extra payload for the client.
        created_at (datetime): When it was sent.
    """

    id: UUID
    user_id: UserId
    kind: str
    event: str | None = None
    title: str | None = None
    message: str | None = None
    url: str | None = None
    data: dict[str, str] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utcnow)

    @property
    def is_signal(self) -> bool:
        """Return whether this is an event without text.

        A signal tells an open screen to refresh. It is not stored in the
        inbox, and only a channel that ``delivers_signals`` gets it.

        Returns:
            bool: ``True`` when there is nothing to read.
        """
        return self.title is None or self.message is None


class NotificationJobSchema(BaseSchema):
    """What travels from the sender to whoever delivers.

    JSON-safe on purpose: ``model_dump(mode="json")`` on one side of a
    broker and ``model_validate`` on the other give the same job. It carries
    the event and its parameters, not the final text, because the text
    depends on the recipient's language, resolved at delivery.

    A validation error never quotes the rejected value: it ends in the log
    of whoever called ``notify``, and the values are the user's.

    Attributes:
        id (UUID): The notification's id, chosen by the sender. A job
            delivered twice keeps it, which is how the second delivery is
            recognized.
        created_at (datetime): When it was sent.
        user_id (UUID | int): The recipient.
        kind (str): Category.
        title (str | None): Ready-made heading, instead of ``event``.
        message (str | None): Ready-made text, instead of ``event``.
        event (str | None): Catalog event, instead of a ready-made text.
        params (dict[str, NotificationParam]): Values for the event's
            placeholders.
        has_text (bool | None): Whether the sender found text for the
            event. ``True`` makes a delivering side without that text raise
            instead of taking the event for a signal. ``None`` when the
            sender has no texts to look in.
        data (dict[str, str]): Extra payload for the client.
        url (str | None): Where a tap leads.
        channels (list[str] | None): Restrict to these channels. ``None``
            means every configured one.
        source (dict[str, JsonValue] | None): What triggered it, for the
            delivery log.
    """

    model_config = ConfigDict(hide_input_in_errors=True)

    id: UUID = Field(
        default_factory=uuid4,
        title="Notification id",
        description="Chosen by the sender; identifies a redelivery.",
        examples=["7f1c1d1e-6f0a-4a57-9f0e-2f1f5a1c9d10"],
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        title="Sent at",
        description="When the notification was sent.",
        examples=["2026-12-24T12:00:00Z"],
    )
    user_id: UUID | int = Field(
        title="Recipient",
        description="Primary key of the user who receives it.",
        examples=["2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234", 42],
    )
    kind: str = Field(
        default="general",
        min_length=1,
        max_length=KIND_MAX_LENGTH,
        title="Kind",
        description="Category, in the application's vocabulary.",
        examples=["order", "billing"],
    )
    title: str | None = Field(
        default=None,
        title="Title",
        description="Ready-made heading, instead of an event.",
        examples=[None, "Order shipped"],
    )
    message: str | None = Field(
        default=None,
        title="Message",
        description="Ready-made text, instead of an event.",
        examples=[None, "Order 1024 is on its way."],
    )
    event: str | None = Field(
        default=None,
        title="Event",
        description="Catalog event the text comes from.",
        examples=[None, "order.shipped"],
    )
    params: dict[str, NotificationParam] = Field(
        default_factory=dict,
        title="Parameters",
        description="Values for the event's placeholders.",
        examples=[{}, {"number": 1024}],
    )
    has_text: bool | None = Field(
        default=None,
        title="Has text",
        description="Whether the sender found text for the event.",
        examples=[None, True],
    )
    data: dict[str, str] = Field(
        default_factory=dict,
        title="Client payload",
        description="Extra string values handed to the client.",
        examples=[{}, {"order_id": "1024"}],
    )
    url: str | None = Field(
        default=None,
        title="Target",
        description="Where a tap leads.",
        examples=[None, "/orders/1024"],
    )
    channels: list[str] | None = Field(
        default=None,
        title="Channels",
        description="Restrict to these channels; null means every one.",
        examples=[None, ["push", "sse"]],
    )
    source: dict[str, JsonValue] | None = Field(
        default=None,
        title="Source",
        description="What triggered it, kept in the delivery log.",
        examples=[None, {"job": "daily-digest"}],
    )


class NotificationResponseSchema(BaseSchema):
    """One inbox item, as its owner reads it.

    Attributes:
        id (UUID): The notification.
        kind (str): Category.
        title (str): Heading.
        message (str): Text.
        url (str | None): Where a tap leads.
        data (dict[str, JsonValue]): Extra payload.
        read_at (datetime | None): When it was read.
        created_at (datetime): When it was sent.
    """

    id: UUID = Field(title="Id", description="The notification.")
    kind: str = Field(title="Kind", description="Category.", examples=["order"])
    title: str = Field(title="Title", description="Heading.")
    message: str = Field(title="Message", description="Text.")
    url: str | None = Field(
        default=None,
        title="Target",
        description="Where a tap leads.",
        examples=[None, "/orders/1024"],
    )
    data: dict[str, JsonValue] = Field(
        default_factory=dict,
        title="Client payload",
        description="Extra values for the client.",
    )
    read_at: datetime | None = Field(
        default=None,
        title="Read at",
        description="When it was read; null while unread.",
    )
    created_at: datetime = Field(title="Sent at", description="When it was sent.")


class NotificationPageSchema(BasePaginationSchema[NotificationResponseSchema]):
    """One page of the inbox, with the badge number.

    Attributes:
        unread (int): Unread notifications in the whole inbox, whatever the
            page and the filter.
    """

    unread: int = Field(
        ge=0,
        title="Unread",
        description="Unread notifications in the whole inbox.",
        examples=[3],
    )


class UnreadCountSchema(BaseSchema):
    """The badge number alone.

    Attributes:
        unread (int): Unread notifications.
    """

    unread: int = Field(
        ge=0,
        title="Unread",
        description="Unread notifications in the inbox.",
        examples=[3],
    )


class DeliveryResponseSchema(BaseSchema):
    """One line of the delivery log.

    Attributes:
        id (UUID): The attempt.
        notification_id (UUID | None): The notification, when there is one.
        channel (str): Channel used.
        kind (str | None): The flow that sent it.
        outcome (str): How it ended.
        target (str | None): Masked device.
        message_id (str | None): The provider's id.
        error_code (str | None): Why it did not arrive.
        status_code (int | None): HTTP status of the refusal.
        source (dict[str, JsonValue] | None): What triggered it.
        created_at (datetime): When it happened.
    """

    id: UUID = Field(title="Id", description="The attempt.")
    notification_id: UUID | None = Field(
        default=None, title="Notification", description="The notification delivered."
    )
    channel: str = Field(title="Channel", description="Channel used.")
    kind: str | None = Field(
        default=None, title="Kind", description="The flow that sent it."
    )
    outcome: str = Field(title="Outcome", description="How it ended.")
    target: str | None = Field(
        default=None, title="Device", description="Masked device."
    )
    message_id: str | None = Field(
        default=None, title="Provider id", description="The provider's message id."
    )
    error_code: str | None = Field(
        default=None, title="Reason", description="Why it did not arrive."
    )
    status_code: int | None = Field(
        default=None, title="HTTP status", description="Status of the refusal."
    )
    source: dict[str, JsonValue] | None = Field(
        default=None, title="Source", description="What triggered it."
    )
    created_at: datetime = Field(title="At", description="When it happened.")


class DeliveryReceiptResponseSchema(DeliveryResponseSchema):
    """One line of the log of a table that tracks receipts.

    Attributes:
        received_at (datetime | None): When the client confirmed it.
    """

    received_at: datetime | None = Field(
        default=None,
        title="Received at",
        description="When the client confirmed it; null until then.",
    )


class DeliveryTotalSchema(BaseSchema):
    """How many attempts of one flow ended one way on one channel.

    Attributes:
        channel (str): Channel used.
        kind (str | None): The flow.
        outcome (str): How they ended.
        count (int): How many.
    """

    channel: str = Field(title="Channel", description="Channel used.")
    kind: str | None = Field(default=None, title="Kind", description="The flow.")
    outcome: str = Field(title="Outcome", description="How they ended.")
    count: int = Field(ge=0, title="Count", description="How many.")


class DeliveryFailureSchema(BaseSchema):
    """How many attempts one reason stopped.

    Attributes:
        channel (str): Channel used.
        outcome (str): ``failed``, ``pruned`` or ``skipped``.
        error_code (str | None): The reason.
        status_code (int | None): HTTP status of the refusal.
        count (int): How many.
    """

    channel: str = Field(title="Channel", description="Channel used.")
    outcome: str = Field(title="Outcome", description="How they ended.")
    error_code: str | None = Field(
        default=None, title="Reason", description="Why they did not arrive."
    )
    status_code: int | None = Field(
        default=None, title="HTTP status", description="Status of the refusal."
    )
    count: int = Field(ge=0, title="Count", description="How many.")


__all__: list[str] = [
    "DeliveryFailureSchema",
    "DeliveryOutcomeEnum",
    "DeliveryReceiptResponseSchema",
    "DeliveryResponseSchema",
    "DeliveryResult",
    "DeliverySkipReasonEnum",
    "DeliveryTotalSchema",
    "NotificationChannelEnum",
    "NotificationJobSchema",
    "NotificationMessage",
    "NotificationPageSchema",
    "NotificationParam",
    "NotificationResponseSchema",
    "UnreadCountSchema",
]
