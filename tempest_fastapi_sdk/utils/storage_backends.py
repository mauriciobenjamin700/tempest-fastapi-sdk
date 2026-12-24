"""Pluggable backends for :class:`~tempest_fastapi_sdk.utils.UploadUtils`.

Re-exported from :mod:`tempest_common.storage.upload_storage`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.storage.upload_storage``, the module whose code reads it.

* :class:`LocalUploadStorage` writes to disk under a base directory, each
  chunk in a worker thread. The default when no backend is given to
  :class:`~tempest_fastapi_sdk.utils.UploadUtils`.
* :class:`S3UploadStorage` streams to S3 through an existing
  :class:`~tempest_fastapi_sdk.storage.AsyncS3Client`. Requires the ``[s3]``
  extra.

Validation of the extension, the MIME type and the size stays in
:class:`~tempest_fastapi_sdk.utils.UploadUtils`, so the same checks run against
every backend.

The common code raises ``InvalidFileTypeError`` and ``PayloadTooLargeError``
through ``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_extracted_errors``), so importing it alone
raises ``InvalidFileTypeException`` and ``FileTooLargeException`` without
loading FastAPI until one is raised.
"""

from tempest_common.storage.upload_storage import ContentValidator as ContentValidator
from tempest_common.storage.upload_storage import (
    LocalUploadStorage as LocalUploadStorage,
)
from tempest_common.storage.upload_storage import S3UploadStorage as S3UploadStorage
from tempest_common.storage.upload_storage import (
    SupportsWebViewLink as SupportsWebViewLink,
)
from tempest_common.storage.upload_storage import UploadResult as UploadResult
from tempest_common.storage.upload_storage import UploadStorage as UploadStorage

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.media", "tempest_common.storage")

__all__: list[str] = [
    "ContentValidator",
    "LocalUploadStorage",
    "S3UploadStorage",
    "SupportsWebViewLink",
    "UploadResult",
    "UploadStorage",
]
