"""Attributes and methods the :class:`AsyncMinIOClient` mixins rely on.

:class:`AsyncMinIOClient` lives in
:mod:`tempest_fastapi_sdk.storage.minio_client` and inherits its serving and
presigning methods from the internal mixins beside this module. Those
methods read attributes ``AsyncMinIOClient.__init__`` sets and call helpers
the class defines; :class:`_MinIOClientSurface` declares them for the type
checker only, so at runtime the mixins add nothing but their own methods.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from minio import Minio

    from tempest_fastapi_sdk.storage.minio_client import ObjectStat


class _MinIOClientSurface:
    """Type-checking view of :class:`AsyncMinIOClient` shared by its mixins.

    Attributes:
        accel_redirect (bool): Delivery mode of ``serve_object``.
        accel_prefix (str): Internal nginx location of ``X-Accel-Redirect``.
        endpoint (str): The S3 endpoint the client talks to.
        public_endpoint (str | None): Host presigned URLs are signed for.
        public_secure (bool): HTTPS for ``public_endpoint``.
    """

    accel_redirect: bool
    accel_prefix: str
    endpoint: str
    public_endpoint: str | None
    public_secure: bool

    if TYPE_CHECKING:

        def _bucket(self, bucket: str | None) -> str:
            """Resolve the bucket a call targets.

            Args:
                bucket (str | None): The explicit bucket, or ``None``.

            Returns:
                str: ``bucket`` or the client's default bucket.
            """
            ...

        def _client_for(self, bucket: str) -> Minio:
            """Return the ``Minio`` client that serves ``bucket``.

            Args:
                bucket (str): The bucket the call targets.

            Returns:
                Minio: The client.
            """
            ...

        def _presign_client_for(self, bucket: str) -> Minio:
            """Return the ``Minio`` client that signs URLs for ``bucket``.

            Args:
                bucket (str): The bucket the URL targets.

            Returns:
                Minio: The signing client.
            """
            ...

        @staticmethod
        def _check_accel_prefix(prefix: str) -> str:
            """Validate an internal nginx prefix for ``X-Accel-Redirect``.

            Args:
                prefix (str): The configured prefix.

            Returns:
                str: The prefix, unchanged.
            """
            ...

        async def put_object(
            self,
            key: str,
            data: bytes | BinaryIO,
            *,
            bucket: str | None = None,
            content_type: str = "application/octet-stream",
            metadata: dict[str, str] | None = None,
            length: int | None = None,
            part_size: int = 10 * 1024 * 1024,
        ) -> str:
            """Upload one object, as ``AsyncMinIOClient.put_object`` does.

            Args:
                key (str): Object key.
                data (bytes | BinaryIO): The body.
                bucket (str | None): Target bucket.
                content_type (str): ``Content-Type`` stored with the object.
                metadata (dict[str, str] | None): User metadata.
                length (int | None): Body length for a stream.
                part_size (int): Multipart part size.

            Returns:
                str: The object's ETag.
            """
            ...

        async def stat_object(
            self,
            key: str,
            *,
            bucket: str | None = None,
        ) -> ObjectStat:
            """Fetch an object's metadata, as ``AsyncMinIOClient.stat_object`` does.

            Args:
                key (str): Object key.
                bucket (str | None): Source bucket.

            Returns:
                ObjectStat: The object's metadata.
            """
            ...

        async def get_object_bytes(
            self,
            key: str,
            *,
            bucket: str | None = None,
        ) -> bytes:
            """Read one object, as ``AsyncMinIOClient.get_object_bytes`` does.

            Args:
                key (str): Object key.
                bucket (str | None): Source bucket.

            Returns:
                bytes: The object's body.
            """
            ...
