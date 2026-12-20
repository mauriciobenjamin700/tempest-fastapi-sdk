"""Bucket-routed S3 client with FastAPI/Starlette download responses (#1104).

The framework-free implementation lives in
:class:`tempest_common.storage.BucketRoutedS3Client`. This thin subclass
also inherits the SDK's :class:`~tempest_fastapi_sdk.storage.AsyncS3Client`
so ``isinstance(client, AsyncS3Client)`` holds and ``download_response``,
``accel_redirect_response`` and ``serve_object`` remain available.
"""

from __future__ import annotations

from tempest_common.storage.bucket_router import (
    BucketCredentialLike as BucketCredentialLike,
)
from tempest_common.storage.bucket_router import (
    BucketRoutedS3Client as CommonBucketRoutedS3Client,
)

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)
from tempest_fastapi_sdk.storage.s3_client import AsyncS3Client

register_common_error_classes()


class BucketRoutedS3Client(CommonBucketRoutedS3Client, AsyncS3Client):
    """An :class:`AsyncS3Client` that signs each bucket with its own key."""


__all__: list[str] = [
    "BucketCredentialLike",
    "BucketRoutedS3Client",
]
