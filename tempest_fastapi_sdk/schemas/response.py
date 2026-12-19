"""Response schema base and composable field mixins surfaced to clients.

Re-exported from :mod:`tempest_common.schemas.response`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.schemas.response``, the module whose code reads it.
"""

from tempest_common.schemas.response import _UUID_ID_EXAMPLE as _UUID_ID_EXAMPLE
from tempest_common.schemas.response import (
    ActiveFlagSchemaMixin as ActiveFlagSchemaMixin,
)
from tempest_common.schemas.response import BaseResponseSchema as BaseResponseSchema
from tempest_common.schemas.response import IdT as IdT
from tempest_common.schemas.response import (
    PrimaryKeySchemaMixin as PrimaryKeySchemaMixin,
)
from tempest_common.schemas.response import TimestampSchemaMixin as TimestampSchemaMixin
from tempest_common.schemas.response import _fit_id_example as _fit_id_example

__all__: list[str] = [
    "ActiveFlagSchemaMixin",
    "BaseResponseSchema",
    "PrimaryKeySchemaMixin",
    "TimestampSchemaMixin",
]
