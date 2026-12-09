"""Generic async service skeleton wrapping a repository."""

from __future__ import annotations

import inspect
from typing import Any, Generic
from uuid import UUID

from typing_extensions import TypeVar

from tempest_fastapi_sdk.db.pages import OffsetPageDict
from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.schemas.base import BaseSchema

RepositoryT = TypeVar(
    "RepositoryT", bound=BaseRepository[Any, Any, Any], covariant=True
)
"""Concrete repository class the service delegates to. All three of
:class:`BaseRepository`'s parameters are spelled as ``Any``: omitting
``PrimaryKeyT`` would fill it with ``UUID`` via PEP 696 and reject any
repository whose key type is not ``UUID``."""
ResponseT = TypeVar("ResponseT")
UpdateT = TypeVar("UpdateT", bound=BaseSchema, default=BaseSchema)
"""Update-payload schema. Defaults to :class:`BaseSchema`, so a service
declared as ``BaseService[Repo, Resp]`` keeps working; pass a third
argument (``BaseService[Repo, Resp, MyUpdateSchema]``) to type ``update``."""
PrimaryKeyT = TypeVar("PrimaryKeyT", default=UUID)
"""Primary-key type accepted by :meth:`BaseService.get_by_id`,
:meth:`BaseService.update` and :meth:`BaseService.delete`. Defaults to
``UUID``, so ``BaseService[Repo, Resp]`` and
``BaseService[Repo, Resp, Update]`` keep the signatures they always had;
pass a fourth argument (``BaseService[Repo, Resp, Update, int]``) for a
non-UUID primary key."""


class BaseService(Generic[RepositoryT, ResponseT, UpdateT, PrimaryKeyT]):
    """Thin business-logic layer wrapping a :class:`BaseRepository`.

    The default implementation exposes CRUD pass-through methods that
    delegate to the repository and apply ``map_to_response`` so the
    surface matches what routers/controllers consume. Concrete
    services should override methods that involve orchestration
    (multi-repository writes, external side effects, domain rules);
    pure pass-through methods can be left untouched.

    When the concrete repository declares its response schema
    (``BaseRepository[Model, ResponseSchema]``), the mapping methods
    require ``ResponseT`` to agree with that schema instead of relying
    on unchecked ``Any`` propagation.

    Generic parameters:
        RepositoryT: The concrete repository class.
        ResponseT: The response schema returned by the service.
        UpdateT: The update-payload schema accepted by :meth:`update`.
            Optional — defaults to :class:`BaseSchema`, so a two-argument
            ``BaseService[Repo, Resp]`` still works; supply it
            (``BaseService[Repo, Resp, MyUpdateSchema]``) to type the
            ``update`` payload precisely.
        PrimaryKeyT: Primary-key type accepted by :meth:`get_by_id`,
            :meth:`update` and :meth:`delete`. Optional — defaults to
            ``UUID``, so existing two- and three-argument declarations
            stay compatible; pass ``BaseService[Repo, Resp, Update, int]``
            for an integer-keyed entity.

    Attributes:
        repository (RepositoryT): The repository the service delegates to.
    """

    def __init__(self, repository: RepositoryT) -> None:
        """Initialize the service.

        Args:
            repository (RepositoryT): The repository to delegate to.
        """
        self.repository: RepositoryT = repository

    async def _map_to_response(
        self: BaseService[
            BaseRepository[Any, ResponseT, Any], ResponseT, UpdateT, PrimaryKeyT
        ],
        instance: Any,
    ) -> ResponseT:
        """Map an ORM instance to a response, awaiting if needed.

        Supports repositories whose ``map_to_response`` is either
        synchronous (the SDK default) or asynchronous (projects that
        need to await nested lookups while mapping). When the call
        returns an awaitable it is awaited; otherwise the value is
        returned as-is.

        Args:
            instance (Any): The ORM instance to map.

        Returns:
            ResponseT: The mapped response schema.
        """
        result = self.repository.map_to_response(instance)
        if inspect.isawaitable(result):
            return await result
        return result

    async def get_by_id(
        self: BaseService[
            BaseRepository[Any, ResponseT, PrimaryKeyT],
            ResponseT,
            UpdateT,
            PrimaryKeyT,
        ],
        id: PrimaryKeyT,
    ) -> ResponseT:
        """Fetch a single record by primary key and map it to a response.

        Args:
            id (PrimaryKeyT): The primary key.

        Returns:
            ResponseT: The mapped response.

        Raises:
            AppException: ``repository.not_found_exception`` when no
                record matches.
        """
        instance = await self.repository.get_by_id(id)
        return await self._map_to_response(instance)

    async def get_or_none(
        self: BaseService[
            BaseRepository[Any, ResponseT, Any], ResponseT, UpdateT, PrimaryKeyT
        ],
        filters: dict[str, Any],
    ) -> ResponseT | None:
        """Return the matching record (mapped) or ``None``.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on :class:`~tempest_fastapi_sdk.BaseRepository`.
                An unknown column or operator raises ``UnknownFilterKeyException``.

        Returns:
            ResponseT | None: The mapped response, or ``None``.
        """
        instance = await self.repository.get_or_none(filters)
        if instance is None:
            return None
        return await self._map_to_response(instance)

    async def list(
        self: BaseService[
            BaseRepository[Any, ResponseT, Any], ResponseT, UpdateT, PrimaryKeyT
        ],
        filters: dict[str, Any] | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
    ) -> list[ResponseT]:
        """Return every matching record mapped to a response.

        Returns ``[]`` when nothing matches, in line with the SDK
        collection convention (never raises ``*NotFoundError`` for
        empty result sets).

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on :class:`~tempest_fastapi_sdk.BaseRepository`.
                An unknown column or operator raises ``UnknownFilterKeyException``.
            order_by: A SQLAlchemy column expression to order by.
            ascending (bool): Whether to order ascending.

        Returns:
            list[ResponseT]: The mapped responses.
        """
        instances = await self.repository.list(
            filters=filters,
            order_by=order_by,
            ascending=ascending,
        )
        return [await self._map_to_response(i) for i in instances]

    async def paginate(
        self: BaseService[
            BaseRepository[Any, ResponseT, Any], ResponseT, UpdateT, PrimaryKeyT
        ],
        filters: dict[str, Any] | None = None,
        order_by: str | None = None,
        page: int = 1,
        page_size: int = 20,
        ascending: bool = True,
    ) -> OffsetPageDict[ResponseT]:
        """Return an offset page with items mapped to responses.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on :class:`~tempest_fastapi_sdk.BaseRepository`.
                An unknown column or operator raises ``UnknownFilterKeyException``.
            order_by (str | None): Column name to order by.
            page (int): 1-indexed page number.
            page_size (int): Items per page.
            ascending (bool): Whether to order ascending.

        Returns:
            OffsetPageDict[ResponseT]: Mapping with ``items`` (mapped),
            ``total``, ``page``, ``page_size`` and ``pages``.
        """
        result = await self.repository.paginate(
            filters=filters,
            order_by=order_by,
            page=page,
            page_size=page_size,
            ascending=ascending,
        )
        items = [await self._map_to_response(i) for i in result["items"]]
        return {**result, "items": items}

    async def count(self, filters: dict[str, Any] | None = None) -> int:
        """Count the rows matching ``filters``.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on :class:`~tempest_fastapi_sdk.BaseRepository`.
                An unknown column or operator raises ``UnknownFilterKeyException``.

        Returns:
            int: The matching row count.
        """
        return await self.repository.count(filters)

    async def exists(self, filters: dict[str, Any]) -> bool:
        """Whether at least one row matches ``filters``.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on :class:`~tempest_fastapi_sdk.BaseRepository`.
                An unknown column or operator raises ``UnknownFilterKeyException``.

        Returns:
            bool: ``True`` if at least one row matches.
        """
        return await self.repository.exists(filters)

    async def update(
        self: BaseService[
            BaseRepository[Any, ResponseT, PrimaryKeyT],
            ResponseT,
            UpdateT,
            PrimaryKeyT,
        ],
        id: PrimaryKeyT,
        data: UpdateT,
    ) -> ResponseT:
        """Apply a partial update to a record and map it to a response.

        Fetches the row by primary key, copies the fields present in
        ``data`` onto the instance, persists, and returns the mapped
        response. Because :meth:`BaseSchema.to_dict` drops unset and
        ``None`` fields, only the values the caller actually supplied are
        applied — so the same method serves both full (PUT) and partial
        (PATCH) updates.

        Override this in a concrete service when an update needs
        orchestration (cross-repository writes, domain rules, side
        effects); leave it untouched for plain field copies.

        Args:
            id (PrimaryKeyT): The primary key of the record to update.
            data (UpdateT): The update payload (a :class:`BaseSchema`).
                Fields left unset (or ``None``) are not applied.

        Returns:
            ResponseT: The mapped, updated response.

        Raises:
            AppException: ``repository.not_found_exception`` when no
                record with ``id`` exists.
            ConflictException: On integrity violations while persisting.
        """
        instance = await self.repository.get_by_id(id)
        for field, value in data.to_dict().items():
            setattr(instance, field, value)
        updated = await self.repository.update(instance)
        return await self._map_to_response(updated)

    async def delete(
        self: BaseService[
            BaseRepository[Any, Any, PrimaryKeyT], ResponseT, UpdateT, PrimaryKeyT
        ],
        id: PrimaryKeyT,
    ) -> None:
        """Delete a row by primary key.

        Args:
            id (PrimaryKeyT): The primary key.

        Raises:
            AppException: ``repository.not_found_exception`` when no
                record with ``id`` exists.
        """
        await self.repository.delete(id)


__all__: list[str] = [
    "BaseService",
]
