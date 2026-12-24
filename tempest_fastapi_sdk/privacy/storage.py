"""Object storage scoped to one data subject, exported and erased as a unit.

Re-exported from :mod:`tempest_common.storage.subject` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.storage.subject``, the
module whose code reads it.

:class:`SubjectStorageClient` is satisfied by
:class:`~tempest_fastapi_sdk.storage.AsyncS3Client`,
:class:`~tempest_fastapi_sdk.storage.LocalObjectStorageClient` and, in a test,
:class:`~tempest_fastapi_sdk.testing.fakes.FakeObjectStorageClient`.

This module registers the SDK's storage exceptions on import
(``register_extracted_errors``), so a client built straight from
``tempest_common.storage`` raises them too. FastAPI is loaded only when one is
raised.
"""

from tempest_common.storage.subject import SubjectErasureError as SubjectErasureError
from tempest_common.storage.subject import SubjectObjectStorage as SubjectObjectStorage
from tempest_common.storage.subject import SubjectStorageClient as SubjectStorageClient

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.storage")

__all__: list[str] = [
    "SubjectErasureError",
    "SubjectObjectStorage",
    "SubjectStorageClient",
]
