"""Typed dictionaries returned by the repository pagination methods.

:meth:`~tempest_fastapi_sdk.db.BaseRepository.paginate`,
:meth:`~tempest_fastapi_sdk.db.BaseRepository.cursor_paginate` and
:meth:`~tempest_fastapi_sdk.db.BaseRepository.changes_since` return plain
``dict`` objects at runtime. These :class:`~typing.TypedDict` definitions
name their keys and the type of each value, so ``page["items"]`` is a
``list`` of the repository's model (or of the mapped response, one layer
up in :class:`~tempest_fastapi_sdk.services.BaseService`) instead of
``Any``. The key names match :class:`~tempest_fastapi_sdk.schemas.BasePaginationSchema`
and :class:`~tempest_fastapi_sdk.schemas.CursorPaginationSchema`, so the
envelope still maps across field by field.
"""

from datetime import datetime
from typing import Generic, TypedDict, TypeVar

ItemT = TypeVar("ItemT")
"""The type of every element of ``items``."""


class OffsetPageDict(TypedDict, Generic[ItemT]):
    """One offset page, as returned by ``paginate``.

    Attributes:
        items (list[ItemT]): The rows of this page, in order.
        total (int): Rows matching the query across every page.
        page (int): The 1-indexed page number that was requested.
        page_size (int): The requested page size.
        pages (int): Number of pages at ``page_size`` (``0`` when
            ``total`` is ``0``).
    """

    items: list[ItemT]
    total: int
    page: int
    page_size: int
    pages: int


class CursorPageDict(TypedDict, Generic[ItemT]):
    """One keyset page, as returned by ``cursor_paginate``.

    Attributes:
        items (list[ItemT]): The rows of this page, in order.
        next_cursor (str | None): Opaque cursor for the next page, or
            ``None`` on the last one.
        has_more (bool): Whether another page exists.
        limit (int): The requested page size.
    """

    items: list[ItemT]
    next_cursor: str | None
    has_more: bool
    limit: int


class ChangesPageDict(CursorPageDict[ItemT], Generic[ItemT]):
    """One delta-sync page, as returned by ``changes_since``.

    Attributes:
        server_time (datetime): The watermark to persist as the next
            ``since``.
    """

    server_time: datetime
