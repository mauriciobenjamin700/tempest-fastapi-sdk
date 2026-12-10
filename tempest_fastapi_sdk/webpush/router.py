"""Opt-in FastAPI router exposing Web Push subscribe / unsubscribe.

Mirrors :func:`tempest_fastapi_sdk.auth.make_auth_router`: a factory that
wires the two endpoints ``tempest-react-sdk``'s ``WebPushClient`` calls
(``onSubscribe`` / ``onUnsubscribe``) straight onto a
:class:`WebPushSubscriptionService`, so a project gets a working push
loop without hand-writing the routes. The caller supplies the
dependencies (how a request-scoped service and the current user are
resolved); the router owns only the HTTP surface.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.utils._signature import accepts_keyword
from tempest_fastapi_sdk.webpush.schemas import WebPushSubscriptionSchema
from tempest_fastapi_sdk.webpush.service import WebPushSubscriptionService


def make_web_push_router(
    *,
    service_factory: Callable[[AsyncSession], WebPushSubscriptionService[Any]],
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    current_user_id: Callable[..., Any],
    prefix: str = "/api/push",
    tags: list[str] | None = None,
    store_user_agent: bool = True,
    vapid_public_key: str | Callable[[], str] | None = None,
    transfer_ownership: bool = False,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build a router with ``POST /subscribe`` and ``POST /unsubscribe``.

    Both endpoints accept the raw ``PushSubscription.toJSON()`` body the
    browser produces (a :class:`WebPushSubscriptionSchema`), so the
    ``tempest-react-sdk`` ``WebPushClient`` callbacks hit them with no
    payload mangling:

    * ``POST {prefix}/subscribe`` -> ``service.subscribe`` (idempotent by
      endpoint). Stores the ``User-Agent`` as the device label when
      ``store_user_agent`` is set.
    * ``POST {prefix}/unsubscribe`` -> ``service.unsubscribe`` (delete by
      endpoint, scoped to the authenticated user; no-op when absent or
      owned by another account).

    Both require authentication via ``current_user_id``.

    Args:
        service_factory (Callable[[AsyncSession], WebPushSubscriptionService]):
            Builds a request-scoped service from the yielded session
            (typically ``lambda s: WebPushSubscriptionService(
            BaseRepository(s, model=Model), dispatcher)``).
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): Yields
            a request-scoped DB session (the project's ``get_session``).
        current_user_id (Callable[..., Any]): A FastAPI dependency that
            resolves the authenticated user's :class:`~uuid.UUID`.
        prefix (str): URL prefix. Defaults to ``"/api/push"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["push"]``.
        store_user_agent (bool): When ``True`` (default), persist the
            request ``User-Agent`` header as the device label.
        vapid_public_key (str | Callable[[], str] | None): When set, mount a
            public ``GET {prefix}/vapid-public-key`` returning
            ``{"public_key": ...}`` so the browser can subscribe without the
            key being baked into the frontend build. Accepts a string or a
            zero-arg callable (resolved per request). ``None`` (default)
            omits the route.
        transfer_ownership (bool): Let ``POST {prefix}/subscribe`` move
            an endpoint registered to another account to the caller. Off by
            default (#632): the stored row is left untouched and the
            caller gets the same answer as a new subscription. Turn on only
            where moving devices between accounts is a real case; the
            service override must then accept ``transfer_ownership=``.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.
    """
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["push"]))

    if vapid_public_key is not None:

        @router.get(
            "/vapid-public-key",
            summary=route_docs.summary("webpush.get_vapid_public_key"),
            description=route_docs.description("webpush.get_vapid_public_key"),
            status_code=status.HTTP_200_OK,
        )
        async def get_vapid_public_key() -> dict[str, str]:
            """Return the VAPID public key the browser subscribes with.

            Public + unauthenticated. Returns ``""`` when the key is unset
            (Web Push not configured), which lets the frontend hide the
            opt-in.

            Returns:
                dict[str, str]: ``{"public_key": <url-safe base64 or "">}``.
            """
            key = vapid_public_key() if callable(vapid_public_key) else vapid_public_key
            return {"public_key": key or ""}

    _session = session_provider_for(session_factory)

    def _service(
        session: AsyncSession = Depends(_session),
    ) -> WebPushSubscriptionService[Any]:
        return service_factory(session)

    @router.post(
        "/subscribe",
        summary=route_docs.summary("webpush.subscribe"),
        description=route_docs.description("webpush.subscribe"),
        status_code=status.HTTP_201_CREATED,
    )
    async def subscribe(
        subscription: WebPushSubscriptionSchema,
        request: Request,
        user_id: UUID = Depends(current_user_id),
        service: WebPushSubscriptionService[Any] = Depends(_service),
    ) -> dict[str, str]:
        """Persist the device subscription sent by the browser.

        Args:
            subscription (WebPushSubscriptionSchema): The browser
                ``PushSubscription.toJSON()`` payload.
            request (Request): Used to read the ``User-Agent`` label.
            user_id (UUID): The authenticated user (FK owner).
            service (WebPushSubscriptionService): Request-scoped service.

        Returns:
            dict[str, str]: ``{"status": "subscribed"}``.
        """
        user_agent = request.headers.get("user-agent") if store_user_agent else None
        if transfer_ownership:
            await service.subscribe(
                user_id,
                subscription,
                user_agent=user_agent,
                transfer_ownership=True,
            )
        else:
            await service.subscribe(user_id, subscription, user_agent=user_agent)
        return {"status": "subscribed"}

    @router.post(
        "/unsubscribe",
        summary=route_docs.summary("webpush.unsubscribe"),
        description=route_docs.description("webpush.unsubscribe"),
        status_code=status.HTTP_200_OK,
    )
    async def unsubscribe(
        subscription: WebPushSubscriptionSchema,
        user_id: UUID = Depends(current_user_id),
        service: WebPushSubscriptionService[Any] = Depends(_service),
    ) -> dict[str, str]:
        """Remove the caller's own device subscription (idempotent).

        The delete is scoped to ``user_id``: an endpoint registered to
        another account is left in place and the answer is the same ``200``
        as for an unknown endpoint, so the route never reveals who owns it.
        A ``WebPushSubscriptionService`` subclass whose ``unsubscribe``
        override predates the ``user_id`` keyword still gets the scoping —
        the router checks ownership through ``list_for_user`` and calls the
        override only for the caller's own subscription.

        Args:
            subscription (WebPushSubscriptionSchema): The subscription to
                drop; only its ``endpoint`` is used.
            user_id (UUID): The authenticated user; only their
                subscriptions can be removed.
            service (WebPushSubscriptionService): Request-scoped service.

        Returns:
            dict[str, str]: ``{"status": "unsubscribed"}``.
        """
        endpoint = subscription.endpoint
        if accepts_keyword(service.unsubscribe, "user_id"):
            await service.unsubscribe(endpoint, user_id=user_id)
        elif any(
            row.endpoint == endpoint for row in await service.list_for_user(user_id)
        ):
            await service.unsubscribe(endpoint)
        return {"status": "unsubscribed"}

    return router


__all__: list[str] = [
    "make_web_push_router",
]
