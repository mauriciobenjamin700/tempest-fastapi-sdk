"""Streamed, memoized SHA-256 digests for immutable artifact sources.

Re-exported from :mod:`tempest_common.storage.digest` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global, or clears a cache, uses
``tempest_common.storage.digest``, the module whose code reads it.

:func:`object_digest` reads through the client it is given, so this module
registers the SDK's storage exceptions on import
(``register_extracted_errors``): a client built straight from
``tempest_common.storage`` raises them too.
"""

from tempest_common.storage.digest import file_digest as file_digest
from tempest_common.storage.digest import object_digest as object_digest
from tempest_common.storage.digest import read_file_digest as read_file_digest

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.storage")

__all__: list[str] = [
    "file_digest",
    "object_digest",
    "read_file_digest",
]
