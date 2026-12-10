"""Async wrapper around the official ``minio`` SDK.

Exposes the operations a typical FastAPI service actually needs:
bucket lifecycle (ensure / exists / list / remove), object I/O
(put / get / stream / stat / list / remove / copy) and presigned
URLs (GET / PUT). Everything else (versioning, lifecycle XML,
SSE-KMS, multipart tuning) is available via the underlying
``client`` attribute — drop down when you need it.

The official ``minio`` package is *synchronous*. To honor the SDK's
async-first convention we wrap every blocking call in
``asyncio.to_thread`` — the calling coroutine yields while the
upload/download runs in the default executor, so the event loop
stays responsive under load.

That one wrapper (:func:`~tempest_fastapi_sdk.storage._errors.run_s3`)
also translates every ``minio.error.S3Error`` and ``urllib3`` transport
error into :class:`~tempest_fastapi_sdk.exceptions.StorageException`
(``502``), :class:`~tempest_fastapi_sdk.exceptions.StorageUnavailableException`
(``503``) or :class:`~tempest_fastapi_sdk.exceptions.StorageObjectNotFoundException`
(``404``), raised ``from`` the original — no ``minio`` error reaches the
caller.

The ``minio`` import is **lazy**: the dependency only loads when
:class:`AsyncMinIOClient` is instantiated, so projects that don't
use object storage are not forced to install the extra.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, BinaryIO, TypeVar

from tempest_fastapi_sdk.exceptions.integration import IntegrationDisabledException
from tempest_fastapi_sdk.storage._errors import run_s3

if TYPE_CHECKING:
    from minio import Minio
    from minio.datatypes import Object as _MinioObject


from tempest_fastapi_sdk.storage._minio_presign import _MinIOPresignMixin
from tempest_fastapi_sdk.storage._minio_serve import _MinIOServeMixin

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class ObjectStat:
    """Subset of object metadata returned by :meth:`AsyncMinIOClient.stat_object`.

    The full ``minio.datatypes.Object`` instance is also reachable via
    the ``raw`` attribute when you need the long tail of fields
    (version id, owner, restoration state, etc.).

    Attributes:
        bucket (str): Bucket the object lives in.
        key (str): Object key (S3 path).
        size (int): Size in bytes.
        etag (str | None): Server-side ETag (quotes stripped).
        content_type (str | None): MIME type recorded at upload.
        last_modified (datetime | None): Last modification timestamp
            in UTC.
        metadata (dict[str, str]): User metadata keyed without the
            ``x-amz-meta-`` prefix.
        raw (minio.datatypes.Object | None): Underlying ``minio``
            ``Object`` for advanced use (versioning id, owner, restore
            state, …). ``None`` when the stat did not come from MinIO:
            ``LocalObjectStorageClient`` and ``FakeObjectStorageClient``
            have no ``minio`` object to hand back, so code that must run
            against every backend narrows it before reading.
    """

    bucket: str
    key: str
    size: int
    etag: str | None
    content_type: str | None
    last_modified: datetime | None
    metadata: dict[str, str]
    raw: _MinioObject | None


@dataclass(frozen=True, slots=True)
class PutObjectItem:
    """One object to upload in an :meth:`AsyncMinIOClient.put_objects` batch.

    Mirrors the per-object arguments of :meth:`AsyncMinIOClient.put_object`
    so a single batch can carry heterogeneous payloads — different content
    types, metadata, or unknown-length streams.

    Attributes:
        key (str): Destination object key.
        data (bytes | BinaryIO): Payload. ``bytes`` is wrapped in a
            ``BytesIO``; file-like objects are forwarded as-is and require
            ``length``.
        content_type (str): MIME type. ``"application/octet-stream"`` by
            default.
        metadata (dict[str, str] | None): User metadata stored under the
            ``x-amz-meta-`` namespace by ``minio``; pass plain names.
        length (int | None): Payload size in bytes. Required for file-like
            data; pass ``-1`` for unknown-length streams to trigger
            multipart upload. Computed automatically for ``bytes``.
        part_size (int): Multipart chunk size in bytes. At least 5 MiB.
            Default 10 MiB.
    """

    key: str
    data: bytes | BinaryIO
    content_type: str = "application/octet-stream"
    metadata: dict[str, str] | None = None
    length: int | None = None
    part_size: int = 10 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ObjectDeleteError:
    """One key that :meth:`AsyncMinIOClient.remove_objects` failed to delete.

    Attributes:
        key (str): Object key the store refused to delete.
        code (str): S3 error code reported for the key (``AccessDenied``,
            ``InternalError``, ...).
        message (str): Human-readable message reported by the store.
    """

    key: str
    code: str
    message: str


class AsyncMinIOClient(_MinIOServeMixin, _MinIOPresignMixin):
    """Async-friendly facade over ``minio.Minio``.

    Use as an async context manager when you want explicit cleanup,
    or hold a long-lived instance on the FastAPI app — the
    underlying ``Minio`` client is thread-safe and reuses its
    connection pool.

    Example:

        >>> from tempest_fastapi_sdk.storage import AsyncMinIOClient
        >>> storage = AsyncMinIOClient(
        ...     endpoint="localhost:9000",
        ...     access_key="minioadmin",
        ...     secret_key="minioadmin",
        ...     default_bucket="uploads",
        ... )
        >>> await storage.ensure_bucket()
        >>> await storage.put_object("hello.txt", b"world")
        >>> body = await storage.get_object_bytes("hello.txt")
        >>> assert body == b"world"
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
    ) -> None:
        """Initialize the client.

        Args:
            endpoint (str): ``host[:port]`` without scheme. Used for
                every server-side operation.
            access_key (str): S3 access key.
            secret_key (str): S3 secret key.
            default_bucket (str): Bucket used by object operations
                when no explicit ``bucket`` keyword is passed.
                Created by :meth:`ensure_bucket`.
            secure (bool): Use HTTPS when ``True``.
            region (str): S3 region. Match the bucket region for
                AWS S3; any value works for MinIO.
            session_token (str | None): Optional STS session token
                for temporary credentials.
            public_endpoint (str | None): Split-endpoint mode. When set,
                presigned URLs (:meth:`presigned_get_url` /
                :meth:`presigned_put_url`) are signed against this host
                instead of ``endpoint`` — for deployments where the
                backend reaches MinIO over a private network but the
                browser must hit a public, TLS-terminated host. A
                ``scheme://`` prefix and any trailing path are stripped,
                and ``https://`` implies ``public_secure=True``. ``None``
                signs presigned URLs with ``endpoint`` (unchanged).
            public_secure (bool | None): HTTPS for ``public_endpoint``.
                ``None`` falls back to ``secure`` (unless a ``https://``
                scheme on ``public_endpoint`` forces it).
            accel_redirect (bool): Delivery mode of :meth:`serve_object`.
                ``True`` answers with an ``X-Accel-Redirect`` for nginx to
                fetch the object (:meth:`accel_redirect_response`);
                ``False`` (default) streams the bytes through the app
                (:meth:`download_response`).
            accel_prefix (str): Internal nginx location the
                ``X-Accel-Redirect`` points into, and the default
                ``internal_prefix`` of :meth:`accel_redirect_response`.
                Must start with ``/``. Default ``"/_bucket/"``.
            enabled (bool): ``False`` builds a client for an integration
                switched off by ``STORAGE_ENABLED=false``: no ``minio``
                client is created (nor imported), and every operation —
                anything that reaches :attr:`client` — raises
                :class:`~tempest_fastapi_sdk.exceptions.IntegrationDisabledException`
                (``503``, ``details={"integration": "storage"}``).
                ``StorageSettings.storage_kwargs`` passes it. Default
                ``True``.

        Raises:
            ValueError: When ``accel_prefix`` does not start with ``/``.
            ImportError: When the ``minio`` package is not
                installed and ``enabled`` is ``True``. Install the
                ``[minio]`` extra: ``pip install tempest-fastapi-sdk[minio]``.

        Notes:
            In split-endpoint mode a second client is built with the
            same credentials, whose only job is signing presigned URLs
            against the public host. SigV4 signs the ``Host`` header,
            so the URL has to be *signed* with the public endpoint —
            rewriting the host afterwards would invalidate the
            signature.
        """
        self.enabled: bool = enabled
        self.accel_redirect: bool = accel_redirect
        self.accel_prefix: str = self._check_accel_prefix(accel_prefix)
        self.endpoint: str = endpoint
        self.default_bucket: str = default_bucket
        self.region: str = region
        self.secure: bool = secure
        self._minio: Minio | None = None
        self._presign_minio: Minio | None = None
        self.public_endpoint: str | None = None
        self.public_secure: bool = secure
        if not enabled:
            return

        try:
            from minio import Minio
        except ImportError as exc:  # pragma: no cover - exercised via extras
            raise ImportError(
                "AsyncMinIOClient requires the 'minio' package. "
                "Install with: pip install tempest-fastapi-sdk[minio]"
            ) from exc

        self._minio = Minio(
            endpoint,
            access_key=access_key,
            secret_key=secret_key,
            secure=secure,
            region=region,
            session_token=session_token,
        )

        self._presign_minio = self._minio
        if public_endpoint:
            host, resolved_secure = self._split_public_endpoint(
                public_endpoint, default_secure=secure, override=public_secure
            )
            self.public_endpoint = host
            self.public_secure = resolved_secure
            self._presign_minio = Minio(
                host,
                access_key=access_key,
                secret_key=secret_key,
                secure=resolved_secure,
                region=region,
                session_token=session_token,
            )

    @property
    def client(self) -> Minio:
        """Return the underlying ``minio.Minio`` used for server-side calls.

        Every operation of this class goes through it (or through
        :attr:`_presign_client`), which is what makes a disabled client
        refuse all of them at one point.

        Returns:
            Minio: The configured ``minio`` client.

        Raises:
            IntegrationDisabledException: When the client was built with
                ``enabled=False``.
        """
        if self._minio is None:
            raise IntegrationDisabledException("storage")
        return self._minio

    @property
    def _presign_client(self) -> Minio:
        """Return the client that signs presigned URLs.

        The same object as :attr:`client` unless ``public_endpoint`` was
        given, in which case it signs against the public host.

        Returns:
            Minio: The signing client.

        Raises:
            IntegrationDisabledException: When the client was built with
                ``enabled=False``.
        """
        if self._presign_minio is None:
            raise IntegrationDisabledException("storage")
        return self._presign_minio

    @staticmethod
    def _check_accel_prefix(prefix: str) -> str:
        """Validate an internal nginx prefix for ``X-Accel-Redirect``.

        nginx resolves the header value as a URI on the same server, so a
        value without the leading ``/`` never matches the internal location.

        Args:
            prefix (str): The configured prefix, e.g. ``"/_bucket/"``.

        Returns:
            str: The same prefix.

        Raises:
            ValueError: When ``prefix`` does not start with ``/``.
        """
        if not prefix.startswith("/"):
            raise ValueError(
                f"accel prefix must start with '/', got {prefix!r} "
                "(nginx matches X-Accel-Redirect against its own locations)"
            )
        return prefix

    @staticmethod
    def _split_public_endpoint(
        endpoint: str,
        *,
        default_secure: bool,
        override: bool | None,
    ) -> tuple[str, bool]:
        """Parse a public endpoint into ``(host[:port], secure)``.

        Accepts a bare ``host[:port]`` or a ``scheme://host[:port]/path``
        value (``minio-py`` rejects scheme/path, so both are stripped).
        The ``secure`` flag is resolved as: explicit ``override`` →
        ``https`` scheme → ``default_secure``.

        Args:
            endpoint (str): The configured public endpoint.
            default_secure (bool): Fallback when no scheme / override.
            override (bool | None): Explicit ``public_secure`` value.

        Returns:
            tuple[str, bool]: The bare host and the resolved secure flag.
        """
        value = endpoint.strip()
        scheme_secure: bool | None = None
        if "://" in value:
            scheme, _, value = value.partition("://")
            scheme_secure = scheme.lower() == "https"
        host = value.split("/", 1)[0].rstrip("/")
        if override is not None:
            secure = override
        elif scheme_secure is not None:
            secure = scheme_secure
        else:
            secure = default_secure
        return host, secure

    async def __aenter__(self) -> AsyncMinIOClient:
        """Enter the async context — no-op, returns self.

        Returns:
            AsyncMinIOClient: This instance.
        """
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Exit the async context — no-op (``minio`` has no close)."""
        del exc_type, exc, tb
        return None

    def _bucket(self, bucket: str | None) -> str:
        """Return ``bucket`` when provided, else ``default_bucket``."""
        return bucket or self.default_bucket

    def _client_for(self, bucket: str) -> Minio:
        """Return the ``minio`` client that talks to ``bucket``.

        Every bucket-scoped operation resolves its client here, so a
        subclass that holds one credential per bucket
        (:class:`~tempest_fastapi_sdk.storage.BucketRoutedMinIOClient`)
        only overrides this method and :meth:`_presign_client_for`. This
        class has a single credential and returns :attr:`client` for any
        bucket.

        Args:
            bucket (str): The resolved bucket of the operation.

        Returns:
            Minio: The client signed with the credential of ``bucket``.

        Raises:
            IntegrationDisabledException: When the client was built with
                ``enabled=False``.
        """
        del bucket
        return self.client

    def _presign_client_for(self, bucket: str) -> Minio:
        """Return the client that signs presigned URLs for ``bucket``.

        Args:
            bucket (str): The resolved bucket of the operation.

        Returns:
            Minio: :attr:`_presign_client` in this class.

        Raises:
            IntegrationDisabledException: When the client was built with
                ``enabled=False``.
        """
        del bucket
        return self._presign_client

    # ------------------------------------------------------------------
    # Bucket lifecycle
    # ------------------------------------------------------------------

    async def bucket_exists(self, bucket: str | None = None) -> bool:
        """Check whether ``bucket`` exists.

        Args:
            bucket (str | None): Target bucket; defaults to
                ``default_bucket``.

        Returns:
            bool: ``True`` when the bucket exists and is reachable
            with the configured credentials.
        """
        target = self._bucket(bucket)
        return await run_s3(self._client_for(target).bucket_exists, target)

    async def ensure_bucket(self, bucket: str | None = None) -> bool:
        """Create the bucket if it does not exist yet.

        Args:
            bucket (str | None): Target bucket; defaults to
                ``default_bucket``.

        Returns:
            bool: ``True`` when a bucket was created, ``False``
            when it already existed.
        """
        target = self._bucket(bucket)

        def _ensure() -> bool:
            if self._client_for(target).bucket_exists(target):
                return False
            self._client_for(target).make_bucket(target, location=self.region)
            return True

        return await run_s3(_ensure)

    async def list_buckets(self) -> list[str]:
        """Return every bucket reachable with the current credentials.

        Returns:
            list[str]: Bucket names. Empty list when none exist.
        """

        def _list() -> list[str]:
            return [b.name for b in self.client.list_buckets()]

        return await run_s3(_list)

    async def remove_bucket(self, bucket: str | None = None) -> None:
        """Delete an empty bucket.

        Args:
            bucket (str | None): Target bucket; defaults to
                ``default_bucket``.

        Raises:
            StorageException: When the bucket is missing or non-empty, or
                the store cannot be reached (``StorageUnavailableException``).
        """
        target = self._bucket(bucket)
        await run_s3(self._client_for(target).remove_bucket, target)

    # ------------------------------------------------------------------
    # Object I/O
    # ------------------------------------------------------------------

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
        """Upload an object.

        Accepts both raw ``bytes`` and any binary file-like object
        (``open("file", "rb")``, ``BytesIO``, ``UploadFile.file``).
        For unknown-length streams pass ``length=-1`` to enable
        multipart upload via ``part_size`` chunks.

        Args:
            key (str): Destination object key.
            data (bytes | BinaryIO): Payload. ``bytes`` is wrapped
                in a ``BytesIO``; file-like objects are forwarded
                as-is.
            bucket (str | None): Override target bucket.
            content_type (str): MIME type. ``"application/octet-stream"``
                by default.
            metadata (dict[str, str] | None): User metadata. Keys
                are stored under the ``x-amz-meta-`` namespace by
                ``minio`` automatically — pass plain names.
            length (int | None): Payload size in bytes. Required
                for unknown-length streams; computed automatically
                when ``data`` is ``bytes``.
            part_size (int): Chunk size for multipart upload (when
                ``length`` is ``-1`` or larger than 5 GiB). Must be
                at least 5 MiB. Default 10 MiB.

        Returns:
            str: ETag of the uploaded object (quotes stripped).

        Raises:
            StorageException: When the upload fails — a rejected
                credential, a missing bucket or refused content (``502``), or a
                store that cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        target_bucket = self._bucket(bucket)
        if isinstance(data, bytes | bytearray):
            stream: BinaryIO = BytesIO(bytes(data))
            payload_length: int = len(data) if length is None else length
        else:
            stream = data
            if length is None:
                raise ValueError(
                    "length must be provided for file-like data; pass -1 "
                    "for unknown-length streams to trigger multipart upload"
                )
            payload_length = length

        def _put() -> str:
            result = self._client_for(target_bucket).put_object(
                target_bucket,
                key,
                stream,
                payload_length,
                content_type=content_type,
                metadata=metadata,  # type: ignore[arg-type]
                part_size=part_size,
            )
            return (result.etag or "").strip('"')

        return await run_s3(_put)

    async def fput_object(
        self,
        key: str,
        file_path: str | Path,
        *,
        bucket: str | None = None,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> str:
        """Upload a file from disk.

        Args:
            key (str): Destination object key.
            file_path (str | Path): Source path on disk.
            bucket (str | None): Override target bucket.
            content_type (str): MIME type.
            metadata (dict[str, str] | None): User metadata.

        Returns:
            str: ETag of the uploaded object (quotes stripped).

        Raises:
            FileNotFoundError: When ``file_path`` does not exist.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        target_bucket = self._bucket(bucket)
        path = Path(file_path)

        def _fput() -> str:
            result = self._client_for(target_bucket).fput_object(
                target_bucket,
                key,
                str(path),
                content_type=content_type,
                metadata=metadata,  # type: ignore[arg-type]
            )
            return (result.etag or "").strip('"')

        return await run_s3(_fput)

    async def get_object_bytes(
        self,
        key: str,
        *,
        bucket: str | None = None,
    ) -> bytes:
        """Download an object as bytes.

        Suitable for small objects. For large payloads prefer
        :meth:`stream_object` to avoid loading everything in memory.

        Args:
            key (str): Object key.
            bucket (str | None): Override source bucket.

        Returns:
            bytes: Object payload.

        Raises:
            StorageObjectNotFoundException: When the object is missing.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        target = self._bucket(bucket)

        def _get() -> bytes:
            response = self._client_for(target).get_object(target, key)
            try:
                return response.read()
            finally:
                response.close()
                response.release_conn()

        return await run_s3(_get)

    async def fget_object(
        self,
        key: str,
        file_path: str | Path,
        *,
        bucket: str | None = None,
    ) -> Path:
        """Download an object straight to disk.

        Args:
            key (str): Object key.
            file_path (str | Path): Destination path. Parent
                directories are created if missing.
            bucket (str | None): Override source bucket.

        Returns:
            Path: The path the object was written to.

        Raises:
            StorageObjectNotFoundException: When the object is missing.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        target = self._bucket(bucket)
        path = Path(file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        await run_s3(
            self._client_for(target).fget_object,
            target,
            key,
            str(path),
        )
        return path

    async def stat_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
    ) -> ObjectStat:
        """Fetch metadata for an object without downloading it.

        Args:
            key (str): Object key.
            bucket (str | None): Override source bucket.

        Returns:
            ObjectStat: Subset of fields commonly needed by callers.
            Use ``.raw`` for the full ``minio`` ``Object`` (never ``None``
            on this client).

        Raises:
            StorageObjectNotFoundException: When the object is missing.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        target = self._bucket(bucket)
        raw = await run_s3(self._client_for(target).stat_object, target, key)
        metadata: dict[str, str] = {
            k.removeprefix("x-amz-meta-"): v
            for k, v in (raw.metadata or {}).items()
            if k.lower().startswith("x-amz-meta-")
        }
        return ObjectStat(
            bucket=target,
            key=key,
            size=int(raw.size or 0),
            etag=(raw.etag or "").strip('"') or None,
            content_type=raw.content_type,
            last_modified=raw.last_modified,
            metadata=metadata,
            raw=raw,
        )

    async def list_objects(
        self,
        prefix: str = "",
        *,
        bucket: str | None = None,
        recursive: bool = True,
    ) -> list[str]:
        """List object keys under a prefix.

        Args:
            prefix (str): Prefix filter. Empty string returns
                everything.
            bucket (str | None): Override source bucket.
            recursive (bool): Walk into pseudo-directories.
                ``False`` returns only the immediate level.

        Returns:
            list[str]: Object keys. Empty list when no matches —
            matching the SDK convention of "no rows is not an
            error".
        """
        target = self._bucket(bucket)

        def _list() -> list[str]:
            return [
                obj.object_name or ""
                for obj in self._client_for(target).list_objects(
                    target,
                    prefix=prefix,
                    recursive=recursive,
                )
            ]

        return await run_s3(_list)

    async def remove_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
        version_id: str | None = None,
    ) -> None:
        """Delete an object (or a specific version).

        Args:
            key (str): Object key.
            bucket (str | None): Override target bucket.
            version_id (str | None): When the bucket has
                versioning enabled, the specific version to delete.

        Raises:
            StorageException: When the delete fails for a reason other
                than "already gone" (deletes are idempotent on S3).
        """
        target = self._bucket(bucket)
        await run_s3(
            self._client_for(target).remove_object,
            target,
            key,
            version_id=version_id,
        )

    async def remove_objects(
        self,
        keys: Iterable[str],
        *,
        bucket: str | None = None,
    ) -> list[ObjectDeleteError]:
        """Delete many objects with S3 batch deletes.

        Uses ``Minio.remove_objects``, which sends one ``DeleteObjects``
        request per 1000 keys instead of one ``DELETE`` per key. Duplicate
        keys are collapsed. Keys that do not exist count as deleted (S3
        deletes are idempotent), so they never appear in the result.

        Args:
            keys (Iterable[str]): Object keys to delete.
            bucket (str | None): Override target bucket.

        Returns:
            list[ObjectDeleteError]: The keys the store refused to delete,
            with the reported error. Empty list when every key was deleted.

        Raises:
            StorageException: When a whole batch request fails (a
                rejected credential, a missing bucket, or
                ``StorageUnavailableException`` for the network).
        """
        from minio.deleteobjects import DeleteObject

        target = self._bucket(bucket)
        unique = list(dict.fromkeys(keys))
        if not unique:
            return []

        def _remove() -> list[ObjectDeleteError]:
            return [
                ObjectDeleteError(
                    key=error.name or "",
                    code=error.code or "",
                    message=error.message or "",
                )
                for error in self._client_for(target).remove_objects(
                    target,
                    [DeleteObject(key) for key in unique],
                )
            ]

        return await run_s3(_remove)

    async def copy_object(
        self,
        source_key: str,
        dest_key: str,
        *,
        source_bucket: str | None = None,
        dest_bucket: str | None = None,
    ) -> str:
        """Copy an object inside the same store.

        Args:
            source_key (str): Source object key.
            dest_key (str): Destination object key.
            source_bucket (str | None): Source bucket; defaults to
                ``default_bucket``.
            dest_bucket (str | None): Destination bucket; defaults
                to ``default_bucket``.

        Returns:
            str: ETag of the copied object (quotes stripped).

        Raises:
            StorageObjectNotFoundException: When the source is missing.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        from minio.commonconfig import CopySource

        src_bucket = source_bucket or self.default_bucket
        dst_bucket = dest_bucket or self.default_bucket

        def _copy() -> str:
            result = self._client_for(dst_bucket).copy_object(
                dst_bucket,
                dest_key,
                CopySource(src_bucket, source_key),
            )
            return (result.etag or "").strip('"')

        return await run_s3(_copy)


__all__: list[str] = [
    "AsyncMinIOClient",
    "ObjectDeleteError",
    "ObjectStat",
    "PutObjectItem",
]
