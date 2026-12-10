"""Deprecated alias of :mod:`tempest_fastapi_sdk.storage.s3_client`.

1.0.0 renamed the module with the client (``AsyncMinIOClient`` became
:class:`~tempest_fastapi_sdk.storage.AsyncS3Client`). Importing this module
emits :class:`~tempest_fastapi_sdk.core.TempestDeprecationWarning` once and
hands back the same objects under the old names; it is removed in 1.10.0.
Import from :mod:`tempest_fastapi_sdk.storage` instead.
"""

from tempest_fastapi_sdk.core.deprecation import find_deprecation, warn_deprecated
from tempest_fastapi_sdk.storage.s3_client import AsyncS3Client
from tempest_fastapi_sdk.storage.s3_client import (
    ObjectDeleteError as ObjectDeleteError,
)
from tempest_fastapi_sdk.storage.s3_client import ObjectStat as ObjectStat
from tempest_fastapi_sdk.storage.s3_client import PutObjectItem as PutObjectItem

warn_deprecated(find_deprecation("tempest_fastapi_sdk.storage", "minio_client"))

AsyncMinIOClient = AsyncS3Client
"""The pre-1.0 name of :class:`~tempest_fastapi_sdk.storage.AsyncS3Client`."""

__all__: list[str] = [
    "AsyncMinIOClient",
    "ObjectDeleteError",
    "ObjectStat",
    "PutObjectItem",
]
