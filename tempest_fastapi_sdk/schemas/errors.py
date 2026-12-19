"""The error envelope every ``AppException`` is serialized into.

Re-exported from :mod:`tempest_common.schemas.errors`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.schemas.errors``, the module whose code reads it.
"""

from tempest_common.schemas.errors import ErrorResponseSchema as ErrorResponseSchema

__all__: list[str] = [
    "ErrorResponseSchema",
]
