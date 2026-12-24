"""Opt-in FastAPI router for the user's notification inbox.

Same factory shape as the other SDK routers: the caller supplies how a
request-scoped inbox and the current user resolve; the router owns the HTTP
surface. There is no route that sends: a notification is the consequence of
something else, and who may send one by hand is the application's rule.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.notifications.inbox import NotificationInbox
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationPageSchema,
    NotificationResponseSchema,
    UnreadCountSchema,
)
from tempest_fastapi_sdk.schemas.pagination import DEFAULT_MAX_PAGE_SIZE


def make_notifications_router(
    *,
    inbox_factory: Callable[[AsyncSession], NotificationInbox[Any]],
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    current_user_id: Callable[..., Any],
    prefix: str = "/api/notifications",
    tags: list[str] | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build the inbox router. Every route is scoped to the caller.

    * ``GET {prefix}`` -> one page, newest first, with the unread count;
      ``?unread=true`` or ``?unread=false`` filters.
    * ``GET {prefix}/unread-count`` -> the badge number alone.
    * ``POST {prefix}/{notification_id}/read`` -> mark one as read; ``404``
      for an id that is not the caller's.
    * ``POST {prefix}/read-all`` -> mark every one as read.

    Args:
        inbox_factory (Callable[[AsyncSession], NotificationInbox]): Builds
            a request-scoped inbox from the session.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): Yields
            a request-scoped DB session.
        current_user_id (Callable[..., Any]): FastAPI dependency resolving
            the authenticated user's primary key, a :class:`~uuid.UUID` or
            an ``int``.
        prefix (str): URL prefix. Defaults to ``"/api/notifications"``.
        tags (list[str] | None): OpenAPI tags. Defaults to
            ``["notifications"]``.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.
    """
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["notifications"]))

    _session = session_provider_for(session_factory)

    def _inbox(session: AsyncSession = Depends(_session)) -> NotificationInbox[Any]:
        return inbox_factory(session)

    @router.get(
        "",
        response_model=NotificationPageSchema,
        summary=route_docs.summary("notifications.list_notifications"),
        description=route_docs.description("notifications.list_notifications"),
    )
    async def list_notifications(
        unread: bool | None = Query(default=None),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=DEFAULT_MAX_PAGE_SIZE),
        user_id: UserId = Depends(current_user_id),
        inbox: NotificationInbox[Any] = Depends(_inbox),
    ) -> NotificationPageSchema:
        """Page the caller's notifications, newest first.

        Args:
            unread (bool | None): ``true`` for unread only, ``false`` for
                read only; both when omitted.
            page (int): 1-indexed page number.
            page_size (int): Items per page.
            user_id (UserId): The authenticated user.
            inbox (NotificationInbox): Request-scoped inbox.

        Returns:
            NotificationPageSchema: The page and the unread count of the
            whole inbox.
        """
        return await inbox.page(user_id, unread=unread, page=page, page_size=page_size)

    @router.get(
        "/unread-count",
        response_model=UnreadCountSchema,
        summary=route_docs.summary("notifications.get_unread_count"),
        description=route_docs.description("notifications.get_unread_count"),
    )
    async def get_unread_count(
        user_id: UserId = Depends(current_user_id),
        inbox: NotificationInbox[Any] = Depends(_inbox),
    ) -> UnreadCountSchema:
        """Count the caller's unread notifications.

        Args:
            user_id (UserId): The authenticated user.
            inbox (NotificationInbox): Request-scoped inbox.

        Returns:
            UnreadCountSchema: The badge number.
        """
        return UnreadCountSchema(unread=await inbox.unread_count(user_id))

    @router.post(
        "/read-all",
        response_model=UnreadCountSchema,
        summary=route_docs.summary("notifications.mark_all_read"),
        description=route_docs.description("notifications.mark_all_read"),
    )
    async def mark_all_read(
        user_id: UserId = Depends(current_user_id),
        inbox: NotificationInbox[Any] = Depends(_inbox),
    ) -> UnreadCountSchema:
        """Mark every notification of the caller as read.

        Args:
            user_id (UserId): The authenticated user.
            inbox (NotificationInbox): Request-scoped inbox.

        Returns:
            UnreadCountSchema: What is left unread, normally zero: a
            notification that arrived meanwhile still counts.
        """
        await inbox.mark_all_read(user_id)
        return UnreadCountSchema(unread=await inbox.unread_count(user_id))

    @router.post(
        "/{notification_id}/read",
        response_model=NotificationResponseSchema,
        summary=route_docs.summary("notifications.mark_read"),
        description=route_docs.description("notifications.mark_read"),
    )
    async def mark_read(
        notification_id: UUID,
        user_id: UserId = Depends(current_user_id),
        inbox: NotificationInbox[Any] = Depends(_inbox),
    ) -> NotificationResponseSchema:
        """Mark one notification of the caller as read.

        Args:
            notification_id (UUID): The notification.
            user_id (UserId): The authenticated user.
            inbox (NotificationInbox): Request-scoped inbox.

        Returns:
            NotificationResponseSchema: The item, read.
        """
        return await inbox.mark_read(user_id, notification_id)

    return router


__all__: list[str] = ["make_notifications_router"]
