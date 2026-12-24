"""Opt-in FastAPI router: the four routes of a synced resource."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any, TypeAlias
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.schemas.pagination import (
    SyncFilterSchema,
    SyncPaginationSchema,
)
from tempest_fastapi_sdk.sync.service import OwnedSyncService

_AnySyncService: TypeAlias = OwnedSyncService[Any, Any, Any, Any, Any]
"""A sync service of any resource."""


def make_sync_router(
    *,
    service_factory: Callable[[AsyncSession], _AnySyncService],
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    current_user_id: Callable[..., Any],
    upsert_schema: type[BaseSchema],
    response_schema: type[BaseSchema],
    prefix: str,
    tags: list[str] | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build the router of one synced resource; call it once per resource.

    * ``GET {prefix}/changes`` -> what changed since the watermark.
    * ``PUT {prefix}/{record_id}`` -> push, safe to repeat.
    * ``GET {prefix}/{record_id}`` -> one live record.
    * ``DELETE {prefix}/{record_id}`` -> tombstone, safe to repeat.

    A record of another account answers ``404`` on every route.

    Args:
        service_factory (Callable[[AsyncSession], OwnedSyncService]): Builds
            a request-scoped service from the session.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): Yields
            a request-scoped DB session.
        current_user_id (Callable[..., Any]): FastAPI dependency resolving
            the authenticated user's primary key, a :class:`~uuid.UUID` or
            an ``int``.
        upsert_schema (type[BaseSchema]): Body of the ``PUT``.
        response_schema (type[BaseSchema]): The service's
            ``response_schema``, for the OpenAPI document.
        prefix (str): URL prefix, such as ``"/api/batches"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["sync"]``.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.
    """
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["sync"]))

    _session = session_provider_for(session_factory)

    def _service(
        session: AsyncSession = Depends(_session),
    ) -> _AnySyncService:
        return service_factory(session)

    @router.get(
        "/changes",
        response_model=SyncPaginationSchema.__class_getitem__(response_schema),
        summary=route_docs.summary("sync.get_changes"),
        description=route_docs.description("sync.get_changes"),
    )
    async def get_changes(
        filters: Annotated[SyncFilterSchema, Query()],
        user_id: UserId = Depends(current_user_id),
        service: _AnySyncService = Depends(_service),
    ) -> SyncPaginationSchema[BaseSchema]:
        """Return the caller's records changed since the watermark.

        Args:
            filters (SyncFilterSchema): Watermark, cursor and page size.
            user_id (UserId): The authenticated user.
            service (OwnedSyncService): Request-scoped service.

        Returns:
            SyncPaginationSchema[BaseSchema]: The page.
        """
        page: SyncPaginationSchema[BaseSchema] = await service.get_changes(
            user_id, filters
        )
        return page

    async def upsert(
        record_id: UUID,
        data: BaseSchema,
        user_id: UserId = Depends(current_user_id),
        service: _AnySyncService = Depends(_service),
    ) -> BaseSchema:
        """Create the record or replace it.

        Args:
            record_id (UUID): The ``id`` the client generated.
            data (BaseSchema): The payload, an ``upsert_schema``.
            user_id (UserId): The authenticated user.
            service (OwnedSyncService): Request-scoped service.

        Returns:
            BaseSchema: The record as stored.
        """
        record: BaseSchema = await service.upsert(user_id, record_id, data)
        return record

    upsert.__annotations__["data"] = upsert_schema
    router.put(
        "/{record_id}",
        response_model=response_schema,
        summary=route_docs.summary("sync.upsert"),
        description=route_docs.description("sync.upsert"),
    )(upsert)

    @router.get(
        "/{record_id}",
        response_model=response_schema,
        summary=route_docs.summary("sync.get_record"),
        description=route_docs.description("sync.get_record"),
    )
    async def get_record(
        record_id: UUID,
        user_id: UserId = Depends(current_user_id),
        service: _AnySyncService = Depends(_service),
    ) -> BaseSchema:
        """Return one live record of the caller.

        Args:
            record_id (UUID): The record.
            user_id (UserId): The authenticated user.
            service (OwnedSyncService): Request-scoped service.

        Returns:
            BaseSchema: The record.
        """
        record: BaseSchema = await service.get_owned(user_id, record_id)
        return record

    @router.delete(
        "/{record_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        summary=route_docs.summary("sync.delete_record"),
        description=route_docs.description("sync.delete_record"),
    )
    async def delete_record(
        record_id: UUID,
        user_id: UserId = Depends(current_user_id),
        service: _AnySyncService = Depends(_service),
    ) -> None:
        """Turn a record of the caller into a tombstone.

        Args:
            record_id (UUID): The record.
            user_id (UserId): The authenticated user.
            service (OwnedSyncService): Request-scoped service.
        """
        await service.delete_owned(user_id, record_id)

    return router


__all__: list[str] = ["make_sync_router"]
