"""Opt-in FastAPI router for the user's notification inbox.

Same factory shape as the other SDK routers: the caller supplies how a
request-scoped inbox and the current user resolve; the router owns the HTTP
surface. There is no route that sends: a notification is the consequence of
something else, and who may send one by hand is the application's rule.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.error_docs import error_responses
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.core.url_redaction import register_credential_query_keys
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions.notifications import (
    NotificationAckInvalidException,
    NotificationDeliveryNotFoundException,
)
from tempest_fastapi_sdk.notifications.ack import NotificationAckSigner
from tempest_fastapi_sdk.notifications.delivery_log import NotificationDeliveryLog
from tempest_fastapi_sdk.notifications.inbox import NotificationInbox
from tempest_fastapi_sdk.notifications.schemas import (
    NotificationPageSchema,
    NotificationResponseSchema,
    UnreadCountSchema,
)
from tempest_fastapi_sdk.schemas.pagination import DEFAULT_MAX_PAGE_SIZE


def _delivery_log_provider(
    delivery_log: NotificationDeliveryLog
    | Callable[..., NotificationDeliveryLog | Awaitable[NotificationDeliveryLog]],
) -> Callable[..., Any]:
    """Return a FastAPI dependency resolving the acknowledgement delivery log.

    A concrete instance is wrapped in a zero-argument coroutine so ``Depends``
    can inject it uniformly. A callable provider is returned unchanged so
    FastAPI resolves its sub-dependencies and honours
    ``app.dependency_overrides[provider]``.

    Args:
        delivery_log: Concrete ``NotificationDeliveryLog`` or dependency
            provider returning one.

    Returns:
        Callable[..., Any]: Dependency callable for ``Depends(...)``.

    Raises:
        TypeError: When ``delivery_log`` is neither an instance nor callable.
    """
    if isinstance(delivery_log, NotificationDeliveryLog):
        fixed: NotificationDeliveryLog = delivery_log

        async def _fixed() -> NotificationDeliveryLog:
            return fixed

        return _fixed
    if callable(delivery_log):
        return delivery_log
    raise TypeError(
        "delivery_log must be a NotificationDeliveryLog or a callable provider"
    )


def _install_acknowledge(
    router: APIRouter,
    signer: NotificationAckSigner,
    delivery_log_provider: Callable[..., Any],
    route_docs: RouteDocs,
) -> None:
    """Add the acknowledgement route, which takes no session and no user.

    Every parameter is read as text and the signature covers that text, so
    a value that is not a UUID or a number is a bad signature like any
    other, instead of a validation error.

    Args:
        router (APIRouter): Where the route goes.
        signer (NotificationAckSigner): Checks the URL.
        delivery_log_provider (Callable[..., Any]): Dependency yielding the
            ``NotificationDeliveryLog`` that keeps the receipt.
        route_docs (RouteDocs): The OpenAPI texts.
    """
    register_credential_query_keys("sig")

    @router.post(
        "/{notification_id}/deliveries/{channel:path}/ack",
        status_code=204,
        response_class=Response,
        responses=error_responses(
            NotificationAckInvalidException, NotificationDeliveryNotFoundException
        ),
        summary=route_docs.summary("notifications.acknowledge"),
        description=route_docs.description("notifications.acknowledge"),
    )
    async def acknowledge(
        notification_id: str,
        channel: str,
        exp: str = Query(default="", description="Expiry, in Unix seconds."),
        sig: str = Query(default="", description="Signature of the URL."),
        delivery_log: NotificationDeliveryLog = Depends(delivery_log_provider),
    ) -> None:
        """Confirm that the client received a notification.

        Called by the app or the service worker with the URL that came in
        the notification. No login: the URL's signature is the proof.
        Repeating the call keeps the first time.

        Args:
            notification_id (str): The notification.
            channel (str): The channel it arrived on.
            exp (str): When the URL stops working.
            sig (str): The URL's signature.
            delivery_log (NotificationDeliveryLog): Log resolved through
                FastAPI dependency injection.

        Raises:
            NotificationAckInvalidException: When the URL was altered,
                expired or issued for another channel.
            NotificationDeliveryNotFoundException: When no delivery is
                recorded. The record is written after the channel finishes,
                so a fast client may try again.
            ValueError: When the resolved log's table has no ``received_at``.
        """
        delivery_log.require_receipts()
        if not signer.verify(notification_id, channel, exp, sig):
            raise NotificationAckInvalidException()
        if not await delivery_log.mark_received(UUID(notification_id), channel):
            raise NotificationDeliveryNotFoundException()


def make_notifications_router(
    *,
    inbox_factory: Callable[[AsyncSession], NotificationInbox[Any]],
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    current_user_id: Callable[..., Any],
    prefix: str = "/api/notifications",
    tags: list[str] | None = None,
    docs_locale: str | None = None,
    ack_signer: NotificationAckSigner | None = None,
    delivery_log: (
        NotificationDeliveryLog
        | Callable[..., NotificationDeliveryLog | Awaitable[NotificationDeliveryLog]]
        | None
    ) = None,
) -> APIRouter:
    """Build the inbox router. Every route is scoped to the caller.

    * ``GET {prefix}`` -> one page, newest first, with the unread count;
      ``?unread=true`` or ``?unread=false`` filters.
    * ``GET {prefix}/unread-count`` -> the badge number alone.
    * ``POST {prefix}/{notification_id}/read`` -> mark one as read; ``404``
      for an id that is not the caller's.
    * ``POST {prefix}/read-all`` -> mark every one as read.

    With ``ack_signer`` and ``delivery_log``, one more, which takes no
    login because a service worker has none to give:

    * ``POST {prefix}/{notification_id}/deliveries/{channel}/ack`` -> keep
      the time the client received it, ``204``; ``403`` for a URL that was
      altered, expired or issued for another channel; ``404`` when no
      delivery is recorded. The name ``sig`` is registered with
      :func:`~tempest_fastapi_sdk.core.register_credential_query_keys`, so
      the signature is hidden in every diagnostic the SDK writes.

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
        ack_signer (NotificationAckSigner | None): Checks the
            acknowledgement URLs. The same configuration the channels have.
        delivery_log (NotificationDeliveryLog | Callable[..., ...] | None):
            Where the receipt is kept, over a table with
            :class:`~tempest_fastapi_sdk.notifications.NotificationReceiptMixin`.
            Pass either a ready instance (validated at router build time) or a
            sync/async FastAPI dependency provider so tests can swap it via
            ``app.dependency_overrides[provider]`` (validated on first
            resolution).

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: When only one of ``ack_signer`` and ``delivery_log`` is
            given, or the log's table has no ``received_at``.
    """
    if (ack_signer is None) != (delivery_log is None):
        raise ValueError("pass ack_signer and delivery_log together, or neither")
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

    if ack_signer is not None and delivery_log is not None:
        if isinstance(delivery_log, NotificationDeliveryLog):
            delivery_log.require_receipts()
        _install_acknowledge(
            router, ack_signer, _delivery_log_provider(delivery_log), route_docs
        )

    return router


__all__: list[str] = ["make_notifications_router"]
