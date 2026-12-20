"""Async S3 client with FastAPI/Starlette download responses (#1104).

The framework-free implementation lives in
:class:`tempest_common.storage.AsyncS3Client`. This thin subclass adds only
``download_response``, ``accel_redirect_response`` and ``serve_object``.
"""

from __future__ import annotations

from tempest_common.storage.s3_client import (
    AsyncS3Client as CommonAsyncS3Client,
)
from tempest_common.storage.s3_client import (
    ObjectDeleteError as ObjectDeleteError,
)
from tempest_common.storage.s3_client import (
    ObjectStat as ObjectStat,
)
from tempest_common.storage.s3_client import (
    PutObjectItem as PutObjectItem,
)

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)
from tempest_fastapi_sdk.storage._s3_serve import _S3ServeMixin

register_common_error_classes()


class AsyncS3Client(_S3ServeMixin, CommonAsyncS3Client):
    """Async S3-compatible client with FastAPI/Starlette response helpers.

    Inherits all object, bucket and presign operations from
    :class:`tempest_common.storage.AsyncS3Client` and adds
    :meth:`download_response`, :meth:`accel_redirect_response` and
    :meth:`serve_object`.
    """


__all__: list[str] = [
    "AsyncS3Client",
    "ObjectDeleteError",
    "ObjectStat",
    "PutObjectItem",
]
