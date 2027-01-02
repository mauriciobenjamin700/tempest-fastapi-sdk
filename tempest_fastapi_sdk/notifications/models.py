"""The two tables of the notification center: the inbox and the deliveries.

:class:`BaseNotificationModel` is what the user reads: one row per
notification, with ``read_at``. :class:`BaseNotificationDeliveryModel` is
what the team reads: one row per attempt on each channel, answering "why did
this user not get it?". Push is one channel of that log, so a service that
only sends push uses the second table alone. A row is appended and never
updated, except for ``received_at`` on a table that has
:class:`NotificationReceiptMixin`.

As with the SDK's other reusable tables, the abstract rows live here and
the project ships the concrete ones, so the user foreign key and
``__tablename__`` belong to the application's metadata.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import JSON, BigInteger, ForeignKey, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from tempest_fastapi_sdk.db.datetime_type import UtcDateTime
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.user_id import UserIdType, user_id_column

CHANNEL_MAX_LENGTH: int = 32
"""Longest channel name the delivery table stores."""

KIND_MAX_LENGTH: int = 64
"""Longest ``kind`` both tables store."""

ERROR_CODE_MAX_LENGTH: int = 64
"""Longest ``error_code`` the delivery table stores."""

MESSAGE_ID_MAX_LENGTH: int = 255
"""Longest provider message id the delivery table stores."""

TARGET_MAX_LENGTH: int = 64
"""Longest masked device the delivery table stores."""


class BaseNotificationModel(BaseModel):
    """Abstract inbox row: one notification of one user.

    ``id`` is the id the notification got when it was sent, not when it was
    stored, so a broker that redelivers the same message finds the row
    already there instead of writing a second one.

    Attributes:
        user_id (UUID | int): FK to the recipient (set by subclass).
        kind (str): Category, in the application's vocabulary
            (``"order"``, ``"billing"``). What an opt-out is keyed by.
        title (str): Heading, in the recipient's language.
        message (str): Text under the heading.
        url (str | None): Where a tap leads. The application's own route.
        data (dict[str, Any]): Extra payload for the client.
        read_at (datetime | None): When the user read it. ``None`` while
            unread.
        claimed_until (datetime | None): Until when one worker has the
            deliveries to itself. Bookkeeping of the
            :class:`~tempest_fastapi_sdk.notifications.NotificationProcessor`,
            ``None`` once it finishes.
    """

    __abstract__ = True
    __readonly_columns__: ClassVar[frozenset[str]] = frozenset({"claimed_until"})

    user_id: Mapped[UUID | int] = mapped_column(
        Uuid,
        nullable=False,
        doc="FK to the recipient (set by subclass).",
    )
    kind: Mapped[str] = mapped_column(
        String(KIND_MAX_LENGTH),
        nullable=False,
        doc="Category, in the application's vocabulary.",
    )
    title: Mapped[str] = mapped_column(Text, nullable=False, doc="Heading.")
    message: Mapped[str] = mapped_column(Text, nullable=False, doc="Text.")
    url: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
        doc="Where a tap leads.",
    )
    data: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        doc="Extra payload for the client.",
    )
    read_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime,
        nullable=True,
        default=None,
        doc="When the user read it; NULL while unread.",
    )
    claimed_until: Mapped[datetime | None] = mapped_column(
        UtcDateTime,
        nullable=True,
        default=None,
        doc="Until when one worker has the deliveries to itself.",
    )

    @declared_attr.directive
    def __table_args__(cls) -> tuple[Index, ...]:  # noqa: N805
        """Index the two reads of the inbox: the page and the unread count.

        Returns:
            tuple[Index, ...]: The composite indexes.
        """
        table = cls.__tablename__
        return (
            Index(f"ix_{table}_user_id_created_at", "user_id", "created_at"),
            Index(f"ix_{table}_user_id_read_at", "user_id", "read_at"),
        )


class BaseUUIDNotificationModel(BaseNotificationModel):
    """:class:`BaseNotificationModel` for a user table keyed by ``UUID``.

    Subclass it to declare ``user_id: Mapped[UUID]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (UUID): FK to the recipient (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        nullable=False,
        doc="FK to the recipient (set by subclass).",
    )


class BaseIntNotificationModel(BaseNotificationModel):
    """:class:`BaseNotificationModel` for a user table keyed by ``int``.

    Subclass it to declare ``user_id: Mapped[int]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (int): FK to the recipient (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        doc="FK to the recipient (set by subclass).",
    )


class BaseNotificationDeliveryModel(BaseModel):
    """Abstract log row: what happened to one attempt on one channel.

    Append-only, apart from the receipt :class:`NotificationReceiptMixin`
    adds. It never stores a device token or an address: ``target``
    is a masked device (``android/3f2a…``), and a channel without one leaves
    it ``None``.

    Attributes:
        user_id (UUID | int): FK to the recipient (set by subclass).
        notification_id (UUID | None): The notification delivered, or
            ``None`` for a push sent outside the notification center.
        channel (str): ``"push"``, ``"sse"``, ``"email"`` or the name of a
            channel of the project.
        kind (str | None): The flow that sent it.
        outcome (str): A
            :class:`~tempest_fastapi_sdk.notifications.DeliveryOutcomeEnum`
            value.
        target (str | None): Masked device, on push.
        message_id (str | None): The provider's id for the message.
        error_code (str | None): Why it did not arrive: the provider's code,
            a :class:`~tempest_fastapi_sdk.push.PushErrorCodeEnum` value, or
            for a skip a
            :class:`~tempest_fastapi_sdk.notifications.DeliverySkipReasonEnum`
            value.
        status_code (int | None): HTTP status of the refusal.
        source (dict[str, Any] | None): What triggered it, in the
            application's words (``{"order_id": "..."}``).
    """

    __abstract__ = True

    user_id: Mapped[UUID | int] = mapped_column(
        Uuid,
        nullable=False,
        doc="FK to the recipient (set by subclass).",
    )
    notification_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        nullable=True,
        default=None,
        index=True,
        doc="The notification delivered; NULL outside the center.",
    )
    channel: Mapped[str] = mapped_column(
        String(CHANNEL_MAX_LENGTH),
        nullable=False,
        doc="Channel the attempt used.",
    )
    kind: Mapped[str | None] = mapped_column(
        String(KIND_MAX_LENGTH),
        nullable=True,
        default=None,
        doc="The flow that sent it.",
    )
    outcome: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        doc="delivered, failed, pruned or skipped.",
    )
    target: Mapped[str | None] = mapped_column(
        String(TARGET_MAX_LENGTH),
        nullable=True,
        default=None,
        doc="Masked device. Never the token.",
    )
    message_id: Mapped[str | None] = mapped_column(
        String(MESSAGE_ID_MAX_LENGTH),
        nullable=True,
        default=None,
        doc="The provider's id for the message.",
    )
    error_code: Mapped[str | None] = mapped_column(
        String(ERROR_CODE_MAX_LENGTH),
        nullable=True,
        default=None,
        doc="Why it did not arrive.",
    )
    status_code: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        default=None,
        doc="HTTP status of the refusal.",
    )
    source: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True),
        nullable=True,
        default=None,
        doc="What triggered it, in the application's words.",
    )

    @declared_attr.directive
    def __table_args__(cls) -> tuple[Index, ...]:  # noqa: N805
        """Index the two reads of the log: one user's history and the totals.

        ``created_at`` alone also serves the retention purge.

        Returns:
            tuple[Index, ...]: The indexes.
        """
        table = cls.__tablename__
        return (
            Index(f"ix_{table}_user_id_created_at", "user_id", "created_at"),
            Index(f"ix_{table}_created_at", "created_at"),
        )


class BaseUUIDNotificationDeliveryModel(BaseNotificationDeliveryModel):
    """:class:`BaseNotificationDeliveryModel` for a user table keyed by ``UUID``.

    Subclass it to declare ``user_id: Mapped[UUID]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (UUID): FK to the recipient (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        nullable=False,
        doc="FK to the recipient (set by subclass).",
    )


class BaseIntNotificationDeliveryModel(BaseNotificationDeliveryModel):
    """:class:`BaseNotificationDeliveryModel` for a user table keyed by ``int``.

    Subclass it to declare ``user_id: Mapped[int]`` without a type checker
    reporting that the column narrows the base's ``UUID | int``.

    Attributes:
        user_id (int): FK to the recipient (set by subclass).
    """

    __abstract__ = True

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        doc="FK to the recipient (set by subclass).",
    )


class NotificationReceiptMixin:
    """Add ``received_at`` to a delivery table: the client got it.

    ``delivered`` says the channel took the message. This column says the
    app or the service worker called the acknowledgement URL. It is a mixin
    because it needs a migration, and a table that does not track receipts
    keeps working without one.

    Compose it before the base::

        class NotificationDeliveryModel(
            NotificationReceiptMixin, BaseNotificationDeliveryModel
        ):
            __tablename__ = "notification_deliveries"

    Attributes:
        received_at (datetime | None): When the first acknowledgement
            arrived. ``None`` until then, and for ever when no client
            answers.
    """

    received_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime,
        nullable=True,
        default=None,
        doc="When the client confirmed it; NULL until then.",
    )


def make_notification_model(
    *,
    user_table: str = "users",
    tablename: str = "notifications",
    class_name: str = "NotificationModel",
    user_id_type: UserIdType = UUID,
) -> type[BaseNotificationModel]:
    """Build a concrete ``NotificationModel`` subclass at runtime.

    Args:
        user_table (str): Table name of the concrete user model.
        tablename (str): ``__tablename__`` for the generated class.
        class_name (str): Python class name.
        user_id_type (UserIdType): The user primary key's type, ``UUID``
            or ``int``.

    Returns:
        type[BaseNotificationModel]: A concrete mapped class.
    """
    attrs: dict[str, object] = {
        "__tablename__": tablename,
        "user_id": user_id_column(user_table, user_id_type=user_id_type, index=False),
        "__module__": __name__,
        "__qualname__": class_name,
    }
    return type(class_name, (BaseNotificationModel,), attrs)


def make_notification_delivery_model(
    *,
    user_table: str = "users",
    notification_table: str | None = None,
    tablename: str = "notification_deliveries",
    class_name: str = "NotificationDeliveryModel",
    user_id_type: UserIdType = UUID,
    track_receipts: bool = False,
) -> type[BaseNotificationDeliveryModel]:
    """Build a concrete ``NotificationDeliveryModel`` subclass at runtime.

    Args:
        user_table (str): Table name of the concrete user model.
        notification_table (str | None): Table name of the inbox. Given, the
            ``notification_id`` becomes a foreign key that turns ``NULL``
            when the notification is deleted, so purging the inbox keeps the
            log. ``None`` leaves it without a constraint, for a service
            that logs push and has no inbox.
        tablename (str): ``__tablename__`` for the generated class.
        class_name (str): Python class name.
        user_id_type (UserIdType): The user primary key's type, ``UUID``
            or ``int``.
        track_receipts (bool): Add :class:`NotificationReceiptMixin`, which
            the acknowledgement URL needs. A table that already exists needs
            a migration for the new column.

    Returns:
        type[BaseNotificationDeliveryModel]: A concrete mapped class.
    """
    attrs: dict[str, object] = {
        "__tablename__": tablename,
        "user_id": user_id_column(user_table, user_id_type=user_id_type, index=False),
        "__module__": __name__,
        "__qualname__": class_name,
    }
    if notification_table is not None:
        attrs["notification_id"] = mapped_column(
            Uuid,
            ForeignKey(f"{notification_table}.id", ondelete="SET NULL"),
            nullable=True,
            default=None,
            index=True,
        )
    bases: tuple[type, ...] = (BaseNotificationDeliveryModel,)
    if track_receipts:
        bases = (NotificationReceiptMixin, *bases)
    return type(class_name, bases, attrs)


__all__: list[str] = [
    "CHANNEL_MAX_LENGTH",
    "ERROR_CODE_MAX_LENGTH",
    "KIND_MAX_LENGTH",
    "MESSAGE_ID_MAX_LENGTH",
    "TARGET_MAX_LENGTH",
    "BaseIntNotificationDeliveryModel",
    "BaseIntNotificationModel",
    "BaseNotificationDeliveryModel",
    "BaseNotificationModel",
    "BaseUUIDNotificationDeliveryModel",
    "BaseUUIDNotificationModel",
    "NotificationReceiptMixin",
    "make_notification_delivery_model",
    "make_notification_model",
]
