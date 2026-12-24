"""The user's side of the inbox: list, count and mark as read."""

from __future__ import annotations

from typing import Generic
from uuid import UUID

from sqlalchemy import select
from typing_extensions import TypeVar

from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions.notifications import NotificationNotFoundException
from tempest_fastapi_sdk.notifications.models import BaseNotificationModel
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationPageSchema,
    NotificationResponseSchema,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

NotificationModelT = TypeVar(
    "NotificationModelT",
    bound=BaseNotificationModel,
    default=BaseNotificationModel,
)
"""Concrete :class:`BaseNotificationModel` an inbox reads."""


class NotificationInbox(Generic[NotificationModelT]):
    """Read a user's notifications, always scoped to that user.

    Attributes:
        repository (BaseRepository[NotificationModelT]): Data access for the
            inbox table.
    """

    def __init__(self, repository: BaseRepository[NotificationModelT]) -> None:
        """Initialize the inbox.

        Args:
            repository (BaseRepository[NotificationModelT]): Repository of
                the project's inbox table.
        """
        self.repository: BaseRepository[NotificationModelT] = repository

    async def page(
        self,
        user_id: UserId,
        *,
        unread: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> NotificationPageSchema:
        """Page the inbox, newest first.

        Args:
            user_id (UserId): The owner.
            unread (bool | None): ``True`` for unread only, ``False`` for
                read only, ``None`` for both.
            page (int): 1-indexed page number.
            page_size (int): Items per page.

        Returns:
            NotificationPageSchema: The page, with the unread count of the
            whole inbox.
        """
        model = self.repository.model
        query = select(model).order_by(model.created_at.desc(), model.id)
        if unread is not None:
            query = query.where(
                model.read_at.is_(None) if unread else model.read_at.is_not(None)
            )
        result = await self.repository.paginate(
            filters={"user_id": user_id},
            page=page,
            page_size=page_size,
            query=query,
        )
        return NotificationPageSchema(
            items=[
                NotificationResponseSchema.model_validate(row)
                for row in result["items"]
            ],
            total=result["total"],
            page=result["page"],
            page_size=result["page_size"],
            pages=result["pages"],
            unread=await self.unread_count(user_id),
        )

    async def unread_count(self, user_id: UserId) -> int:
        """Count the unread notifications.

        Args:
            user_id (UserId): The owner.

        Returns:
            int: The badge number.
        """
        return await self.repository.count({"user_id": user_id, "read_at": None})

    async def mark_read(
        self, user_id: UserId, notification_id: UUID
    ) -> NotificationResponseSchema:
        """Mark one notification as read, keeping the first ``read_at``.

        Args:
            user_id (UserId): The owner.
            notification_id (UUID): The notification.

        Returns:
            NotificationResponseSchema: The item, read.

        Raises:
            NotificationNotFoundException: When the user has no such
                notification, someone else's included.
        """
        await self.repository.bulk_update(
            {"id": notification_id, "user_id": user_id, "read_at": None},
            {"read_at": utcnow()},
        )
        row = await self.repository.get_or_none(
            {"id": notification_id, "user_id": user_id}
        )
        if row is None:
            raise NotificationNotFoundException()
        return NotificationResponseSchema.model_validate(row)

    async def mark_all_read(self, user_id: UserId) -> int:
        """Mark every unread notification as read.

        Args:
            user_id (UserId): The owner.

        Returns:
            int: How many were unread.
        """
        return await self.repository.bulk_update(
            {"user_id": user_id, "read_at": None}, {"read_at": utcnow()}
        )


__all__: list[str] = ["NotificationInbox"]
