"""Pagination request and response primitives.

Re-exported from :mod:`tempest_common.schemas.pagination`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.schemas.pagination``, the module whose code reads it.

The common code raises ``OrderByNotAllowedError``/``InvalidInputError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_extracted_errors``), so importing it alone
raises the SDK classes without loading FastAPI until one is raised.
"""

from tempest_common.schemas.pagination import (
    DEFAULT_MAX_CURSOR_LIMIT as DEFAULT_MAX_CURSOR_LIMIT,
)
from tempest_common.schemas.pagination import (
    DEFAULT_MAX_PAGE_SIZE as DEFAULT_MAX_PAGE_SIZE,
)
from tempest_common.schemas.pagination import (
    BasePaginationFilterSchema as BasePaginationFilterSchema,
)
from tempest_common.schemas.pagination import (
    BasePaginationSchema as BasePaginationSchema,
)
from tempest_common.schemas.pagination import (
    CompactPaginationFilterSchema as CompactPaginationFilterSchema,
)
from tempest_common.schemas.pagination import (
    CompactPaginationSchema as CompactPaginationSchema,
)
from tempest_common.schemas.pagination import (
    CursorPaginationFilterSchema as CursorPaginationFilterSchema,
)
from tempest_common.schemas.pagination import (
    CursorPaginationSchema as CursorPaginationSchema,
)
from tempest_common.schemas.pagination import SyncFilterSchema as SyncFilterSchema
from tempest_common.schemas.pagination import (
    SyncPaginationSchema as SyncPaginationSchema,
)
from tempest_common.schemas.pagination import decode_cursor as decode_cursor
from tempest_common.schemas.pagination import encode_cursor as encode_cursor

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.schemas")

__all__: list[str] = [
    "DEFAULT_MAX_CURSOR_LIMIT",
    "DEFAULT_MAX_PAGE_SIZE",
    "BasePaginationFilterSchema",
    "BasePaginationSchema",
    "CursorPaginationFilterSchema",
    "CursorPaginationSchema",
    "SyncFilterSchema",
    "SyncPaginationSchema",
    "decode_cursor",
    "encode_cursor",
]
