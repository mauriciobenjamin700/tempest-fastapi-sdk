"""Opt-in FastAPI router for the checkout's coupon field.

One route, and it only quotes. Spending a use belongs to the route that
creates the purchase, which knows the real price and calls
:meth:`~tempest_fastapi_sdk.coupons.CouponService.claim` inside its own
transaction.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.coupons.schemas import (
    CouponQuoteRequestSchema,
    CouponQuoteSchema,
)
from tempest_fastapi_sdk.coupons.service import CouponService
from tempest_fastapi_sdk.db.user_id import UserId


def make_coupons_router(
    *,
    service_factory: Callable[[AsyncSession], CouponService[Any]],
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    current_user_id: Callable[..., Any],
    prefix: str = "/api/coupons",
    tags: list[str] | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build the coupon quote router.

    * ``POST {prefix}/quote`` -> what a code does to a price. Always
      ``200`` for a business refusal, with ``rejection`` filled in, so the
      screen shows the reason next to the field.

    The route tells a code that exists from one that does not. Mount it
    behind a rate limit, or somebody will try codes until one answers.

    Args:
        service_factory (Callable[[AsyncSession], CouponService]): Builds a
            request-scoped service from the session.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): Yields
            a request-scoped DB session.
        current_user_id (Callable[..., Any]): FastAPI dependency resolving
            the authenticated user's primary key, a :class:`~uuid.UUID` or
            an ``int``.
        prefix (str): URL prefix. Defaults to ``"/api/coupons"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["coupons"]``.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.
    """
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["coupons"]))

    _session = session_provider_for(session_factory)

    def _service(session: AsyncSession = Depends(_session)) -> CouponService[Any]:
        return service_factory(session)

    @router.post(
        "/quote",
        response_model=CouponQuoteSchema,
        summary=route_docs.summary("coupons.quote"),
        description=route_docs.description("coupons.quote"),
    )
    async def quote(
        payload: CouponQuoteRequestSchema,
        user_id: UserId = Depends(current_user_id),
        service: CouponService[Any] = Depends(_service),
    ) -> CouponQuoteSchema:
        """Say what a coupon would do to a price, spending nothing.

        Args:
            payload (CouponQuoteRequestSchema): The code and the price.
            user_id (UserId): The authenticated user.
            service (CouponService): Request-scoped service.

        Returns:
            CouponQuoteSchema: The discount, or why there is none.
        """
        return await service.evaluate(
            payload.code,
            user_id=user_id,
            amount_cents=payload.amount_cents,
            currency=payload.currency,
            context=payload.context,
        )

    return router


__all__: list[str] = ["make_coupons_router"]
