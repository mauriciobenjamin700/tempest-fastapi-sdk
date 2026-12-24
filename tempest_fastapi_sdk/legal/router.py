"""Opt-in FastAPI router: public reading, acceptance and status."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any, Final

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.legal.documents import LegalDocuments
from tempest_fastapi_sdk.legal.schemas import (
    LegalAcceptanceSchema,
    LegalAcceptRequestSchema,
    LegalDocumentSchema,
    LegalStatusSchema,
)
from tempest_fastapi_sdk.legal.service import LegalService
from tempest_fastapi_sdk.utils.client_ip import get_client_ip, parse_client_ip

_STATUS_SEGMENT: Final[str] = "status"
"""Path segment the status route takes, so no document type may use it."""


def make_legal_router(
    *,
    documents: LegalDocuments,
    service_factory: Callable[[AsyncSession], LegalService[Any]],
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    current_user_id: Callable[..., Any],
    trusted_ip_header: str | None = None,
    prefix: str = "/api/legal",
    tags: list[str] | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build the legal documents router.

    * ``GET {prefix}/{kind}`` -> the version in force. Public: a visitor
      reads the terms before there is an account.
    * ``POST {prefix}/{kind}/accept`` -> record the caller's acceptance.
      Send ``{"version": N}`` with the version on the screen: when a newer
      one came out meanwhile the answer is ``409`` instead of a proof of
      consent to a text the user never saw.
    * ``GET {prefix}/status`` -> what the caller still has to accept.

    Args:
        documents (LegalDocuments): The texts, one instance per process.
        service_factory (Callable[[AsyncSession], LegalService]): Builds a
            request-scoped service from the session.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): Yields
            a request-scoped DB session.
        current_user_id (Callable[..., Any]): FastAPI dependency resolving
            the authenticated user's primary key, a :class:`~uuid.UUID` or
            an ``int``. Not used by the public route.
        trusted_ip_header (str | None): Header the edge proxy sets with the
            client address, as in
            :func:`~tempest_fastapi_sdk.utils.get_client_ip`. ``None``
            records the transport peer, which behind a proxy is the proxy.
        prefix (str): URL prefix. Defaults to ``"/api/legal"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["legal"]``.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: When a document type is called ``status``.
    """
    if _STATUS_SEGMENT in documents.kinds:
        raise ValueError(f"{_STATUS_SEGMENT!r} is a route of this router, not a type")
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["legal"]))

    _session = session_provider_for(session_factory)

    def _service(session: AsyncSession = Depends(_session)) -> LegalService[Any]:
        return service_factory(session)

    @router.get(
        f"/{_STATUS_SEGMENT}",
        response_model=LegalStatusSchema,
        summary=route_docs.summary("legal.get_status"),
        description=route_docs.description("legal.get_status"),
    )
    async def get_status(
        user_id: UserId = Depends(current_user_id),
        service: LegalService[Any] = Depends(_service),
    ) -> LegalStatusSchema:
        """Tell which documents the caller still has to accept.

        Args:
            user_id (UserId): The authenticated user.
            service (LegalService): Request-scoped service.

        Returns:
            LegalStatusSchema: One item per document type.
        """
        return await service.status(user_id)

    @router.get(
        "/{kind}",
        response_model=LegalDocumentSchema,
        summary=route_docs.summary("legal.get_document"),
        description=route_docs.description("legal.get_document"),
    )
    async def get_document(kind: str) -> LegalDocumentSchema:
        """Return the version in force of a document.

        Args:
            kind (str): Document type.

        Returns:
            LegalDocumentSchema: The document.
        """
        return await documents.current(kind)

    @router.post(
        "/{kind}/accept",
        response_model=LegalAcceptanceSchema,
        summary=route_docs.summary("legal.accept"),
        description=route_docs.description("legal.accept"),
    )
    async def accept(
        kind: str,
        request: Request,
        payload: LegalAcceptRequestSchema | None = Body(default=None),
        user_id: UserId = Depends(current_user_id),
        service: LegalService[Any] = Depends(_service),
    ) -> LegalAcceptanceSchema:
        """Record that the caller accepted the version in force.

        Args:
            kind (str): Document type.
            request (Request): Where the address and ``User-Agent`` come
                from.
            payload (LegalAcceptRequestSchema | None): The version read.
            user_id (UserId): The authenticated user.
            service (LegalService): Request-scoped service.

        Returns:
            LegalAcceptanceSchema: The acceptance on record.
        """
        return await service.accept(
            user_id,
            kind,
            version=payload.version if payload is not None else None,
            ip_address=parse_client_ip(
                get_client_ip(request, trusted_header=trusted_ip_header)
            ),
            user_agent=request.headers.get("user-agent"),
        )

    return router


__all__: list[str] = ["make_legal_router"]
