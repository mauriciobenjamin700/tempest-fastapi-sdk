"""Base Pydantic schema shared by every DTO in the SDK.

Re-exported from :mod:`tempest_common.schemas.base` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.schemas.base``, the module whose code
reads it.
"""

from tempest_common.schemas.base import BaseSchema as BaseSchema

__all__: list[str] = [
    "BaseSchema",
]
