"""Presigned-URL and bounded batch methods of :class:`AsyncMinIOClient`.

:class:`AsyncMinIOClient` (in :mod:`tempest_fastapi_sdk.storage.minio_client`)
inherits them from :class:`_MinIOPresignMixin`.
"""

from __future__ import annotations

import asyncio
import warnings
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, TypeVar

from tempest_fastapi_sdk.storage._errors import call_s3, run_s3

if TYPE_CHECKING:
    from tempest_fastapi_sdk.storage.minio_client import PutObjectItem
    from tempest_fastapi_sdk.storage.presign import PresignedPost

from tempest_fastapi_sdk.storage._minio_surface import _MinIOClientSurface

_T = TypeVar("_T")


class _MinIOPresignMixin(_MinIOClientSurface):
    """Presigned GET/PUT/POST URLs and the bounded batch helpers."""

    async def presigned_get_url(
        self,
        key: str,
        *,
        bucket: str | None = None,
        expires: timedelta = timedelta(hours=1),
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool | None = None,
    ) -> str:
        """Generate a temporary download URL.

        With ``filename``, ``media_type`` or ``as_attachment`` the headers
        the store answers with are signed into the URL as S3 ``response-*``
        overrides, the same ones :meth:`download_response` signs — so the
        link serves the type the server checked, not the one the uploader
        declared. Changing them in the URL breaks the signature. With none
        of them the store answers with what it stored.

        Args:
            key (str): Object key.
            bucket (str | None): Override source bucket.
            expires (timedelta): URL lifetime. Maximum is 7 days
                (S3 hard limit).
            filename (str | None): Name presented to the client; signs a
                ``Content-Disposition``.
            media_type (str | None): ``Content-Type`` the store answers
                with, a bare ``type/subtype``.
            as_attachment (bool | None): ``True`` forces a download;
                ``False`` asks for ``inline``, granted only when
                ``media_type`` is inline-safe. ``None`` with a ``filename``
                means ``True``.

        Returns:
            str: Pre-signed HTTPS URL that anyone with the link
            can ``GET`` until expiry.

        Raises:
            ValueError: When ``media_type`` is not a bare ``type/subtype``.
        """
        from tempest_fastapi_sdk.storage.presign import download_overrides

        target = self._bucket(bucket)
        overrides = download_overrides(
            key,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
        )
        if not overrides:
            return await run_s3(
                self._presign_client_for(target).presigned_get_object,
                target,
                key,
                expires,
            )
        response_headers: dict[str, str | list[str] | tuple[str]] = dict(overrides)
        return await run_s3(
            self._presign_client_for(target).presigned_get_object,
            target,
            key,
            expires,
            response_headers=response_headers,
        )

    async def presigned_put_url(
        self,
        key: str,
        *,
        bucket: str | None = None,
        expires: timedelta = timedelta(minutes=15),
    ) -> str:
        """Generate a temporary upload URL.

        Lets the browser ``PUT`` directly to MinIO/S3 without the
        bytes touching the FastAPI process — ideal for large
        files.

        Args:
            key (str): Destination object key.
            bucket (str | None): Override target bucket.
            expires (timedelta): URL lifetime. Maximum is 7 days.

        Returns:
            str: Pre-signed HTTPS URL accepting a ``PUT`` with the
            object body until expiry.
        """
        target = self._bucket(bucket)
        return await run_s3(
            self._presign_client_for(target).presigned_put_object,
            target,
            key,
            expires,
        )

    async def presigned_post_policy(
        self,
        key: str,
        *,
        max_bytes: int,
        content_type: str | None = None,
        min_bytes: int = 0,
        bucket: str | None = None,
        expires: timedelta = timedelta(minutes=15),
    ) -> PresignedPost:
        """Generate a form upload the store caps at ``max_bytes``.

        A presigned ``PUT`` signs nothing about the body, so the service
        only learns the size after the bytes landed. An S3 ``POST`` policy
        carries a ``content-length-range`` condition, and the store refuses
        the upload itself (``400 EntityTooLarge`` / ``EntityTooSmall``) —
        the same cap the local backend's route applies. The key, and the
        ``Content-Type`` when given, are ``eq`` conditions too: the form
        cannot be reused for another object or another type.

        The URL is path-style (``<scheme>://<host>/<bucket>``) on the
        signing host — ``public_endpoint`` when set.

        Signing is local: with ``region`` set (it always is here) the
        client never asks the store for the bucket's region, so it runs in
        the event loop. ``minio`` 7.2.20 calls ``datetime.utcnow()`` while
        signing; that ``DeprecationWarning`` is silenced around the call,
        because a service running ``filterwarnings = ["error"]`` would
        otherwise fail every upload it tries to sign.

        Args:
            key (str): Destination object key.
            max_bytes (int): Largest accepted file, in bytes.
            content_type (str | None): The only ``Content-Type`` accepted;
                sent in the form fields. ``None`` leaves it free.
            min_bytes (int): Smallest accepted file. Default ``0``.
            bucket (str | None): Override target bucket.
            expires (timedelta): Policy lifetime. Maximum is 7 days.

        Returns:
            PresignedPost: The URL, the form fields to send before the file,
            and the cap.

        Raises:
            ValueError: When the size range is empty or inverted, or
                ``content_type`` is not a bare ``type/subtype``.
            IntegrationDisabledException: When the client was built with
                ``enabled=False``.
        """
        signer = self._presign_client_for(self._bucket(bucket))
        from minio.datatypes import PostPolicy

        from tempest_fastapi_sdk.storage.presign import (
            MEDIA_TYPE_PATTERN,
            PresignedPost,
            check_post_limits,
        )
        from tempest_fastapi_sdk.utils.datetime import utcnow

        check_post_limits(min_bytes=min_bytes, max_bytes=max_bytes)
        if content_type is not None and not MEDIA_TYPE_PATTERN.fullmatch(content_type):
            raise ValueError(f"content_type must be type/subtype, got {content_type!r}")
        target = self._bucket(bucket)
        policy = PostPolicy(target, utcnow() + expires)
        policy.add_equals_condition("key", key)
        if content_type is not None:
            policy.add_equals_condition("Content-Type", content_type)
        policy.add_content_length_range_condition(min_bytes, max_bytes)
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message=r"datetime\.datetime\.utcnow\(\) is deprecated",
                category=DeprecationWarning,
            )
            signed = call_s3(signer.presigned_post_policy, policy)
        fields: dict[str, str] = {"key": key}
        if content_type is not None:
            fields["Content-Type"] = content_type
        fields.update(signed)
        host = self.public_endpoint or self.endpoint
        scheme = "https" if self.public_secure else "http"
        return PresignedPost(
            url=f"{scheme}://{host}/{target}",
            max_bytes=max_bytes,
            fields=fields,
        )

    async def _gather_bounded(
        self,
        calls: Sequence[Callable[[], Awaitable[_T]]],
        max_concurrency: int,
    ) -> list[_T]:
        """Run ``calls`` concurrently under an in-flight ceiling.

        Every object operation is dispatched to a worker thread; scheduling
        thousands at once would saturate the default executor and spike
        memory. A semaphore bounds how many run at the same time while
        preserving result order. Semantics are fail-fast — the first
        exception propagates, matching the behaviour of awaiting the
        operations one by one.

        Each operation is passed as a zero-argument factory and only called
        once a slot is free, so no coroutine object exists before it is
        awaited: rejecting ``max_concurrency`` creates none, and nothing is
        left behind to emit ``RuntimeWarning: coroutine ... was never
        awaited``.

        Args:
            calls (Sequence[Callable[[], Awaitable[_T]]]): Zero-argument
                factories, one per operation.
            max_concurrency (int): Maximum awaited at once; at least 1.

        Returns:
            list[_T]: Results in the same order as ``calls``.

        Raises:
            ValueError: If ``max_concurrency`` is less than 1.
        """
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        semaphore = asyncio.Semaphore(max_concurrency)

        async def _run(call: Callable[[], Awaitable[_T]]) -> _T:
            async with semaphore:
                return await call()

        return await asyncio.gather(*(_run(call) for call in calls))

    async def presigned_get_urls(
        self,
        keys: Iterable[str],
        *,
        bucket: str | None = None,
        expires: timedelta = timedelta(hours=1),
        max_concurrency: int = 16,
    ) -> dict[str, str]:
        """Generate presigned download URLs for many keys concurrently.

        Duplicate keys are collapsed, so each object is signed once and
        appears a single time in the result. Signing is fail-fast: the
        first failure aborts the batch and propagates.

        Args:
            keys (Iterable[str]): Object keys to sign.
            bucket (str | None): Override source bucket for every key.
            expires (timedelta): URL lifetime for every key. Maximum is
                7 days (S3 hard limit).
            max_concurrency (int): Maximum signings awaited at once.

        Returns:
            dict[str, str]: Mapping of each unique key to its presigned
            GET URL.

        Raises:
            ValueError: If ``max_concurrency`` is less than 1.
            StorageException: When signing a key fails.
        """
        unique = list(dict.fromkeys(keys))
        urls = await self._gather_bounded(
            [
                partial(self.presigned_get_url, key, bucket=bucket, expires=expires)
                for key in unique
            ],
            max_concurrency,
        )
        return dict(zip(unique, urls, strict=True))

    async def put_objects(
        self,
        items: Iterable[PutObjectItem],
        *,
        bucket: str | None = None,
        max_concurrency: int = 16,
    ) -> dict[str, str]:
        """Upload many objects concurrently.

        Uploads are fail-fast: the first failure aborts the batch and
        propagates. When two items share a key the later one wins in the
        returned mapping, matching last-write-wins on the store.

        Args:
            items (Iterable[PutObjectItem]): The objects to upload, each
                carrying its key, payload and per-object options.
            bucket (str | None): Override target bucket for every item.
            max_concurrency (int): Maximum uploads awaited at once.

        Returns:
            dict[str, str]: Mapping of each item's key to the uploaded
            object's ETag (quotes stripped).

        Raises:
            ValueError: If ``max_concurrency`` is less than 1, or an item
                with file-like data omits ``length``.
            StorageException: When the store refuses an upload
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        batch = list(items)
        etags = await self._gather_bounded(
            [
                partial(
                    self.put_object,
                    item.key,
                    item.data,
                    bucket=bucket,
                    content_type=item.content_type,
                    metadata=item.metadata,
                    length=item.length,
                    part_size=item.part_size,
                )
                for item in batch
            ],
            max_concurrency,
        )
        return dict(zip((item.key for item in batch), etags, strict=True))

    async def get_objects_bytes(
        self,
        keys: Iterable[str],
        *,
        bucket: str | None = None,
        max_concurrency: int = 16,
    ) -> dict[str, bytes]:
        """Download many objects as bytes concurrently.

        Duplicate keys are collapsed, so each object is fetched once.
        Downloads are fail-fast: the first failure aborts the batch and
        propagates. Suitable for small objects — stream large payloads
        individually via :meth:`stream_object`.

        Args:
            keys (Iterable[str]): Object keys to download.
            bucket (str | None): Override source bucket for every key.
            max_concurrency (int): Maximum downloads awaited at once.

        Returns:
            dict[str, bytes]: Mapping of each unique key to its payload.

        Raises:
            ValueError: If ``max_concurrency`` is less than 1.
            StorageObjectNotFoundException: When a key is missing.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        unique = list(dict.fromkeys(keys))
        blobs = await self._gather_bounded(
            [partial(self.get_object_bytes, key, bucket=bucket) for key in unique],
            max_concurrency,
        )
        return dict(zip(unique, blobs, strict=True))
