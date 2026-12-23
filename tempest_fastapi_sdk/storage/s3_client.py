"""Async S3 client with FastAPI/Starlette download responses (#1104).

The framework-free implementation lives in
:class:`tempest_common.storage.AsyncS3Client`. This thin subclass adds only
``download_response``, ``accel_redirect_response`` and ``serve_object``.
"""

from __future__ import annotations

from collections.abc import Collection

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

    def __init__(
        self,
        endpoint: str,
        access_key: str,
        secret_key: str,
        *,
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
        """Create the client and remember which buckets are public.

        Args:
            endpoint (str): ``host[:port]`` without scheme.
            access_key (str): S3 access key.
            secret_key (str): S3 secret key.
            default_bucket (str): Bucket used when no ``bucket`` keyword is
                passed.
            secure (bool): Use HTTPS when ``True``.
            region (str): S3 region.
            session_token (str | None): Optional STS session token.
            public_endpoint (str | None): Split-endpoint host used to sign
                presigned URLs.
            public_secure (bool | None): HTTPS for ``public_endpoint``.
            accel_redirect (bool): Delivery mode read by the SDK's
                ``serve_object``.
            accel_prefix (str): Internal nginx prefix for
                ``X-Accel-Redirect``. Must start with ``/``.
            enabled (bool): ``False`` skips importing ``minio`` and raises
                :class:`~tempest_common.storage.IntegrationDisabledError`
                on every operation.
            public_buckets (Collection[str]): Buckets whose files
                :meth:`download_response` serves with
                ``Cross-Origin-Resource-Policy: cross-origin``. It changes
                response headers only, never who may read the bucket.
        """
        super().__init__(
            endpoint,
            access_key,
            secret_key,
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
        self.public_buckets: frozenset[str] = frozenset(public_buckets)


__all__: list[str] = [
    "AsyncS3Client",
    "ObjectDeleteError",
    "ObjectStat",
    "PutObjectItem",
]
