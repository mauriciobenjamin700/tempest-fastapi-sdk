"""Tables, channels and wiring shared by the notification-center tests."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.notifications import (
    DeliveryOutcomeEnum,
    DeliveryResult,
    NotificationMessage,
    make_notification_delivery_model,
    make_notification_model,
)


class NoticeUser(BaseUserModel):
    """UUID-keyed user with a language."""

    __tablename__ = "notice_users"

    locale: Mapped[str | None] = mapped_column(String(16), default=None)


class NoticeIntUser(BaseModel):
    """Integer-keyed user."""

    __tablename__ = "notice_int_users"

    id: Mapped[int] = mapped_column(  # type: ignore[assignment]
        Integer, primary_key=True, autoincrement=True
    )


Notice = make_notification_model(
    user_table="notice_users", tablename="notices", class_name="Notice"
)
Delivery = make_notification_delivery_model(
    user_table="notice_users",
    notification_table="notices",
    tablename="notice_deliveries",
    class_name="Delivery",
)
IntNotice = make_notification_model(
    user_table="notice_int_users",
    tablename="int_notices",
    class_name="IntNotice",
    user_id_type=int,
)
IntDelivery = make_notification_delivery_model(
    user_table="notice_int_users",
    tablename="int_notice_deliveries",
    class_name="IntDelivery",
    user_id_type=int,
)

TABLES: list[Any] = [
    model.__table__
    for model in (NoticeUser, NoticeIntUser, Notice, Delivery, IntNotice, IntDelivery)
]
"""Every table above, parents first."""

TEXTS: dict[str, dict[str, str]] = {
    "pt-BR": {
        "order.shipped.title": "Pedido enviado",
        "order.shipped.body": "O pedido {number} saiu para entrega.",
        "order.half.title": "Só título",
    },
    "en-US": {
        "order.shipped.title": "Order shipped",
        "order.shipped.body": "Order {number} is on its way.",
    },
}
"""Texts of one readable event and one broken one."""


@dataclass
class RecordingChannel:
    """A channel that keeps what it was given, or fails on demand.

    Attributes:
        name (str): The channel's name.
        delivers_signals (bool): Whether it takes signals.
        error (Exception | None): Raised instead of delivering.
        seen (list[NotificationMessage]): What it received.
    """

    name: str
    delivers_signals: bool = False
    error: Exception | None = None
    seen: list[NotificationMessage] = field(default_factory=list)

    async def deliver(
        self, notification: NotificationMessage, /
    ) -> Sequence[DeliveryResult]:
        """Record the notification, or raise the configured error.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            Sequence[DeliveryResult]: One ``DELIVERED``.

        Raises:
            Exception: The configured error.
        """
        if self.error is not None:
            raise self.error
        self.seen.append(notification)
        return [DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)]


def create_tables(connection: Any) -> None:
    """Recreate every table empty.

    Args:
        connection (Any): A sync connection.
    """
    drop_tables(connection)
    BaseModel.metadata.create_all(connection, tables=TABLES)


def drop_tables(connection: Any) -> None:
    """Drop every table.

    Args:
        connection (Any): A sync connection.
    """
    BaseModel.metadata.drop_all(connection, tables=TABLES)


async def add_users(db: AsyncDatabaseManager, *locales: str | None) -> list[Any]:
    """Create one UUID-keyed user per language.

    Args:
        db (AsyncDatabaseManager): The test database.
        *locales (str | None): The users' languages.

    Returns:
        list[Any]: Their ids, in order.
    """
    async with db.get_session_context() as session:
        users = [
            NoticeUser(
                email=f"notice{index}-{id(db)}@example.com",
                hashed_password="x",
                locale=locale,
            )
            for index, locale in enumerate(locales)
        ]
        session.add_all(users)
        await session.flush()
        return [user.id for user in users]


async def add_int_users(db: AsyncDatabaseManager, how_many: int) -> list[int]:
    """Create integer-keyed users.

    Args:
        db (AsyncDatabaseManager): The test database.
        how_many (int): How many.

    Returns:
        list[int]: Their ids.
    """
    async with db.get_session_context() as session:
        users = [NoticeIntUser() for _ in range(how_many)]
        session.add_all(users)
        await session.flush()
        return [user.id for user in users]
