"""Pydantic schema primitives exposed at module level.

Names load on first access (PEP 562) through :func:`__getattr__`, so
importing this package does not import every submodule it re-exports:
:class:`BaseSchema` loads without the pagination and search schemas, whose
validators raise exceptions that need FastAPI. Type checkers read the names
from the ``TYPE_CHECKING`` block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.schemas.base import BaseSchema as BaseSchema
    from tempest_fastapi_sdk.schemas.errors import (
        ErrorResponseSchema as ErrorResponseSchema,
    )
    from tempest_fastapi_sdk.schemas.fields import (
        NormalizedEmail as NormalizedEmail,
    )
    from tempest_fastapi_sdk.schemas.fields import (
        PasswordStr as PasswordStr,
    )
    from tempest_fastapi_sdk.schemas.link_headers import (
        build_pagination_link_header as build_pagination_link_header,
    )
    from tempest_fastapi_sdk.schemas.logs import LogEntrySchema as LogEntrySchema
    from tempest_fastapi_sdk.schemas.logs import (
        LogFilesClearedSchema as LogFilesClearedSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        DEFAULT_MAX_CURSOR_LIMIT as DEFAULT_MAX_CURSOR_LIMIT,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        DEFAULT_MAX_PAGE_SIZE as DEFAULT_MAX_PAGE_SIZE,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        BasePaginationFilterSchema as BasePaginationFilterSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        BasePaginationSchema as BasePaginationSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        CompactPaginationFilterSchema as CompactPaginationFilterSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        CompactPaginationSchema as CompactPaginationSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        CursorPaginationFilterSchema as CursorPaginationFilterSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        CursorPaginationSchema as CursorPaginationSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        SyncFilterSchema as SyncFilterSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        SyncPaginationSchema as SyncPaginationSchema,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        decode_cursor as decode_cursor,
    )
    from tempest_fastapi_sdk.schemas.pagination import (
        encode_cursor as encode_cursor,
    )
    from tempest_fastapi_sdk.schemas.response import (
        ActiveFlagSchemaMixin as ActiveFlagSchemaMixin,
    )
    from tempest_fastapi_sdk.schemas.response import (
        BaseResponseSchema as BaseResponseSchema,
    )
    from tempest_fastapi_sdk.schemas.response import (
        PrimaryKeySchemaMixin as PrimaryKeySchemaMixin,
    )
    from tempest_fastapi_sdk.schemas.response import (
        TimestampSchemaMixin as TimestampSchemaMixin,
    )
    from tempest_fastapi_sdk.schemas.search import (
        DEFAULT_MAX_SEARCH_TERM as DEFAULT_MAX_SEARCH_TERM,
    )
    from tempest_fastapi_sdk.schemas.search import BaseSearchSchema as BaseSearchSchema

_LAZY_ATTRIBUTES: dict[str, str] = {
    "ActiveFlagSchemaMixin": "tempest_fastapi_sdk.schemas.response",
    "BasePaginationFilterSchema": "tempest_fastapi_sdk.schemas.pagination",
    "BasePaginationSchema": "tempest_fastapi_sdk.schemas.pagination",
    "BaseResponseSchema": "tempest_fastapi_sdk.schemas.response",
    "BaseSchema": "tempest_fastapi_sdk.schemas.base",
    "BaseSearchSchema": "tempest_fastapi_sdk.schemas.search",
    "build_pagination_link_header": "tempest_fastapi_sdk.schemas.link_headers",
    "CompactPaginationFilterSchema": "tempest_fastapi_sdk.schemas.pagination",
    "CompactPaginationSchema": "tempest_fastapi_sdk.schemas.pagination",
    "CursorPaginationFilterSchema": "tempest_fastapi_sdk.schemas.pagination",
    "CursorPaginationSchema": "tempest_fastapi_sdk.schemas.pagination",
    "decode_cursor": "tempest_fastapi_sdk.schemas.pagination",
    "DEFAULT_MAX_CURSOR_LIMIT": "tempest_fastapi_sdk.schemas.pagination",
    "DEFAULT_MAX_PAGE_SIZE": "tempest_fastapi_sdk.schemas.pagination",
    "DEFAULT_MAX_SEARCH_TERM": "tempest_fastapi_sdk.schemas.search",
    "encode_cursor": "tempest_fastapi_sdk.schemas.pagination",
    "ErrorResponseSchema": "tempest_fastapi_sdk.schemas.errors",
    "LogEntrySchema": "tempest_fastapi_sdk.schemas.logs",
    "LogFilesClearedSchema": "tempest_fastapi_sdk.schemas.logs",
    "NormalizedEmail": "tempest_fastapi_sdk.schemas.fields",
    "PasswordStr": "tempest_fastapi_sdk.schemas.fields",
    "PrimaryKeySchemaMixin": "tempest_fastapi_sdk.schemas.response",
    "SyncFilterSchema": "tempest_fastapi_sdk.schemas.pagination",
    "SyncPaginationSchema": "tempest_fastapi_sdk.schemas.pagination",
    "TimestampSchemaMixin": "tempest_fastapi_sdk.schemas.response",
}
"""Exported name → submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import an exported name on first access and cache it.

        Defined only when not type checking: a module-level ``__getattr__``
        makes a checker type **every** unknown attribute as ``Any``, so a
        misspelled name would stop being an error in the consumer's code.
        Checkers read the names from the ``TYPE_CHECKING`` block instead.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "DEFAULT_MAX_CURSOR_LIMIT",
    "DEFAULT_MAX_PAGE_SIZE",
    "DEFAULT_MAX_SEARCH_TERM",
    "ActiveFlagSchemaMixin",
    "BasePaginationFilterSchema",
    "BasePaginationSchema",
    "BaseResponseSchema",
    "BaseSchema",
    "BaseSearchSchema",
    "CompactPaginationFilterSchema",
    "CompactPaginationSchema",
    "CursorPaginationFilterSchema",
    "CursorPaginationSchema",
    "ErrorResponseSchema",
    "LogEntrySchema",
    "LogFilesClearedSchema",
    "NormalizedEmail",
    "PasswordStr",
    "PrimaryKeySchemaMixin",
    "SyncFilterSchema",
    "SyncPaginationSchema",
    "TimestampSchemaMixin",
    "build_pagination_link_header",
    "decode_cursor",
    "encode_cursor",
]
