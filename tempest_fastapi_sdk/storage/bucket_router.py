"""Bucket-routed S3 client with FastAPI/Starlette download responses (#1104).

The framework-free implementation lives in
:class:`tempest_common.storage.BucketRoutedS3Client`. This thin subclass
also inherits the SDK's :class:`~tempest_fastapi_sdk.storage.AsyncS3Client`
so ``isinstance(client, AsyncS3Client)`` holds and ``download_response``,
``accel_redirect_response`` and ``serve_object`` remain available.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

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

    def __init__(
        self,
        endpoint: str,
        access_key: str,
        secret_key: str,
        *,
        bucket_credentials: Mapping[str, BucketCredentialLike],
        default_bucket: str = "uploads",
        secure: bool = False,
        region: str = "us-east-1",
        session_token: str | None = None,
        public_endpoint: str | None = None,
        public_secure: bool | None = None,
        accel_redirect: bool = False,
        accel_prefix: str = "/_bucket/",
        enabled: bool = True,
        public_buckets: Collection[str] = (),
    ) -> None:
        """Create the clients and remember which buckets are public.

        Args:
            endpoint (str): ``host[:port]`` without scheme.
            access_key (str): Primary access key.
            secret_key (str): Primary secret key.
            bucket_credentials (Mapping[str, BucketCredentialLike]): Bucket
                name to the credential that reaches it.
            default_bucket (str): Bucket of a call that names none.
            secure (bool): Use HTTPS when ``True``.
            region (str): S3 region.
            session_token (str | None): STS session token of the primary
                credential only.
            public_endpoint (str | None): Split-endpoint host presigned URLs
                are signed against.
            public_secure (bool | None): HTTPS for ``public_endpoint``.
            accel_redirect (bool): Delivery mode read by the SDK's
                ``serve_object``.
            accel_prefix (str): Internal nginx location of
                ``X-Accel-Redirect``.
            enabled (bool): ``False`` skips building per-bucket clients.
            public_buckets (Collection[str]): Buckets whose files
                :meth:`download_response` serves with
                ``Cross-Origin-Resource-Policy: cross-origin``. It changes
                response headers only, never who may read the bucket.
        """
        super().__init__(
            endpoint,
            access_key,
            secret_key,
            bucket_credentials=bucket_credentials,
            default_bucket=default_bucket,
            secure=secure,
            region=region,
            session_token=session_token,
            public_endpoint=public_endpoint,
            public_secure=public_secure,
            accel_redirect=accel_redirect,
            accel_prefix=accel_prefix,
            enabled=enabled,
        )
        self.public_buckets = frozenset(public_buckets)


__all__: list[str] = [
    "BucketCredentialLike",
    "BucketRoutedS3Client",
]
