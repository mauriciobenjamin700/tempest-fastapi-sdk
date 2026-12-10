"""Streaming and download-response methods of :class:`AsyncMinIOClient`.

:class:`AsyncMinIOClient` (in :mod:`tempest_fastapi_sdk.storage.minio_client`)
inherits them from :class:`_MinIOServeMixin`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.storage._errors import run_s3

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response, StreamingResponse


from tempest_fastapi_sdk.storage._minio_surface import _MinIOClientSurface


class _MinIOServeMixin(_MinIOClientSurface):
    """Stream an object and answer a download with it, through the app or nginx."""

    async def stream_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
        chunk_size: int = 64 * 1024,
        offset: int = 0,
        length: int | None = None,
    ) -> AsyncIterator[bytes]:
        """Stream an object (or one byte range of it) in fixed-size chunks.

        The whole network read still runs in a worker thread —
        each ``chunk_size`` read is one ``asyncio.to_thread``
        round-trip — but the event loop yields between chunks so
        other requests progress.

        ``offset`` and ``length`` are forwarded to ``Minio.get_object``,
        which turns them into a ``Range`` header on the request to the
        store, so only that slice crosses the network — what a ``206``
        response needs. A whole-object read (the defaults) still calls
        ``get_object(bucket, key)`` without them, so a test double written
        against the older two-argument call keeps working.

        Args:
            key (str): Object key.
            bucket (str | None): Override source bucket.
            chunk_size (int): Bytes per chunk. Default 64 KiB.
            offset (int): First byte to read. Default ``0``.
            length (int | None): How many bytes to read from ``offset``.
                ``None`` (default) reads to the end of the object.

        Returns:
            AsyncIterator[bytes]: Async generator yielding chunks
            until the stream ends.

        Raises:
            ValueError: When ``offset`` is negative, or ``length`` or
                ``chunk_size`` is not positive.
            StorageObjectNotFoundException: When the object is missing.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        if offset < 0:
            raise ValueError("offset must be zero or positive")
        if length is not None and length < 1:
            raise ValueError("length must be at least 1; pass None to read to the end")
        if chunk_size < 1:
            raise ValueError("chunk_size must be at least 1")
        target = self._bucket(bucket)
        if offset == 0 and length is None:
            response = await run_s3(self._client_for(target).get_object, target, key)
        else:
            response = await run_s3(
                self._client_for(target).get_object,
                target,
                key,
                offset=offset,
                length=length or 0,
            )

        async def _iter() -> AsyncIterator[bytes]:
            try:
                while True:
                    chunk = await run_s3(response.read, chunk_size)
                    if not chunk:
                        return
                    yield chunk
            finally:
                await run_s3(response.close)
                await run_s3(response.release_conn)

        return _iter()

    async def download_response(
        self,
        key: str,
        *,
        request: Request | None = None,
        bucket: str | None = None,
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool = True,
        chunk_size: int = 64 * 1024,
        cache_control: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> StreamingResponse:
        """Stream an object straight to the client as a download response.

        Reads the object's metadata (for the content type, length and
        validators) and streams its bytes **through the app** — the file
        never lands on the app's disk nor loads fully into memory. Reach for
        this when the download must be auth-gated or the MinIO endpoint is
        not publicly reachable; prefer :meth:`presigned_get_url` to offload
        the transfer to MinIO directly when the client can hit it.

        Every response carries ``Accept-Ranges: bytes`` plus the object's
        ``ETag`` (quoted) and ``Last-Modified``, and the download security
        headers of
        :data:`~tempest_fastapi_sdk.api.static.DEFAULT_STATIC_SECURITY_HEADERS`,
        since the bytes reach the client on the API's origin with the type
        stored at upload. Pass ``request`` to let the client use the
        validators:

        * ``If-None-Match`` matching the ETag — or, when no
          ``If-None-Match`` is sent, ``If-Modified-Since`` not older than
          the object — answers ``304`` with no body, without reading the
          object.
        * ``Range: bytes=a-b``, ``bytes=a-`` or ``bytes=-n`` answers ``206``
          with ``Content-Range``, reading **only** that slice from the store
          (``offset``/``length`` on ``get_object``). This is what lets a
          ``<video>`` seek and a download manager resume.
        * A range starting at or past the end answers ``416`` with
          ``Content-Range: bytes */<size>``.
        * Several ranges (``bytes=0-1,5-6``), an unparseable ``Range``, or an
          ``If-Range`` that no longer matches the object serve the whole
          object with ``200`` — RFC 9110 allows ignoring ``Range``, and it
          avoids a ``multipart/byteranges`` body.

        Without ``request`` no request header is read and the response is
        always ``200`` with the whole object.

        Args:
            key (str): Object key.
            request (Request | None): The incoming request, whose ``Range``,
                ``If-Range``, ``If-None-Match`` and ``If-Modified-Since``
                headers are honoured. ``None`` always serves the whole
                object.
            bucket (str | None): Override source bucket.
            filename (str | None): Name presented to the client. Defaults
                to the object key's basename.
            media_type (str | None): Content type. Defaults to the object's
                stored content type, then a guess from ``filename``, then
                ``application/octet-stream``.
            as_attachment (bool): ``True`` forces a download; ``False`` asks
                for ``inline`` (e.g. view a PDF in-browser), granted only
                when the resolved type is in
                :data:`~tempest_fastapi_sdk.utils.download.INLINE_SAFE_MEDIA_TYPES`.
                Default ``True``.
            chunk_size (int): Bytes per streamed chunk. Default 64 KiB.
            cache_control (str | None): ``Cache-Control`` value, for example
                ``"private, max-age=3600"``. ``None`` sends none.
            headers (dict[str, str] | None): Extra response headers. One
                named like a security default replaces that default.

        Returns:
            StreamingResponse: Response ready to return from a router —
            ``200``, ``206``, ``304`` or ``416``; the last two carry an empty
            body.

        Raises:
            StorageObjectNotFoundException: When the object is missing.
            StorageException: When the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        from tempest_fastapi_sdk.storage._download import object_download_response

        return await object_download_response(
            self,
            key,
            request=request,
            bucket=bucket,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
            chunk_size=chunk_size,
            cache_control=cache_control,
            headers=headers,
        )

    async def accel_redirect_response(
        self,
        key: str,
        *,
        bucket: str | None = None,
        internal_prefix: str | None = None,
        expires: timedelta = timedelta(minutes=5),
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool = True,
        cache_control: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Hand the transfer to nginx with an ``X-Accel-Redirect`` header.

        The route keeps the authorisation decision and nginx moves the
        bytes: the response is empty and carries
        ``X-Accel-Redirect: <internal_prefix><bucket>/<key>?X-Amz-...``, a
        URL presigned against the **internal** ``endpoint`` — never
        ``public_endpoint`` — so the bucket stays private and the client
        only ever sees the backend's domain. nginx follows the header into
        an ``internal`` location that proxies to the bucket; the client's
        ``Range`` and ``If-None-Match`` travel with that request, so ``206``
        and ``304`` come from the store itself.

        SigV4 signs the ``Host`` header and the path, so the internal
        location must strip the prefix (``proxy_pass`` with a trailing
        ``/``) and send ``Host`` equal to ``endpoint``; otherwise the store
        answers ``403 SignatureDoesNotMatch``. The storage recipe carries
        the full nginx block.

        ``Content-Disposition``, ``Content-Type`` and ``Cache-Control`` are
        not set on this response but signed into the URL as the S3
        ``response-*`` overrides, so the store returns them with the bytes.
        Measured on nginx 1.27.5: the upstream's ``Content-Type`` wins over
        the one the app sets, and a ``Content-Disposition`` set on both
        reaches the client twice.

        The download security headers
        (:data:`~tempest_fastapi_sdk.api.static.DEFAULT_STATIC_SECURITY_HEADERS`)
        are **not** set here: S3 has no ``response-*`` override for them, and
        nginx answers with the store's response — measured on nginx 1.22.1,
        1.27.5 and 1.29.8, a ``Content-Security-Policy`` the app sets on the
        empty response does not reach the client. They belong in the
        internal location, as ``add_header ... always``; the storage
        recipe's nginx block carries them.

        No ``stat`` is made: a missing object surfaces as the store's
        ``404`` through nginx instead of a
        ``StorageObjectNotFoundException`` here.

        Args:
            key (str): Object key.
            bucket (str | None): Override source bucket.
            internal_prefix (str | None): The nginx ``internal`` location
                the header points into, starting with ``/``. ``None`` uses
                ``accel_prefix`` from the constructor (``"/_bucket/"`` by
                default).
            expires (timedelta): Lifetime of the presigned URL. nginx uses
                it at once, so it only has to outlive the hop. Default five
                minutes.
            filename (str | None): Name presented to the client. Defaults to
                the object key's basename.
            media_type (str | None): Content type the store should answer
                with, a bare ``type/subtype`` checked by
                :func:`~tempest_fastapi_sdk.storage.presign.download_overrides`
                exactly as :meth:`presigned_get_url` checks it. ``None`` keeps
                the type stored with the object.
            as_attachment (bool): ``True`` (default) forces a download.
                ``False`` asks for ``inline`` — what ``<video>`` and
                ``<img>`` want — and is granted only when ``media_type`` is
                passed and is in
                :data:`~tempest_fastapi_sdk.utils.download.INLINE_SAFE_MEDIA_TYPES`.
                No ``stat`` is made, so with ``media_type=None`` the type the
                store will answer with is unknown here and the object is
                served as ``attachment``; a type passed in is signed into the
                URL, so it is also the type the client receives.
            cache_control (str | None): ``Cache-Control`` the store should
                answer with. ``None`` sends none.
            headers (dict[str, str] | None): Extra headers on the app's
                response.

        Returns:
            Response: An empty ``200`` carrying ``X-Accel-Redirect``, for
            nginx to replace with the object.

        Raises:
            ValueError: When ``internal_prefix`` does not start with ``/``,
                or when ``media_type`` is not a bare ``type/subtype``
                (parameters, a comma or a line break are refused before
                anything is signed).
        """
        from urllib.parse import urlsplit

        from starlette.responses import Response

        from tempest_fastapi_sdk.storage.presign import download_overrides

        prefix = (
            self.accel_prefix
            if internal_prefix is None
            else self._check_accel_prefix(internal_prefix)
        )
        overrides: dict[str, str | list[str] | tuple[str]] = dict(
            download_overrides(
                key,
                filename=filename,
                media_type=media_type,
                as_attachment=as_attachment,
            )
        )
        if cache_control is not None:
            overrides["response-cache-control"] = cache_control
        target = self._bucket(bucket)
        url = await run_s3(
            self._client_for(target).presigned_get_object,
            target,
            key,
            expires,
            response_headers=overrides,
        )
        signed = urlsplit(url)
        response_headers: dict[str, str] = dict(headers or {})
        response_headers["x-accel-redirect"] = (
            f"{prefix.rstrip('/')}{signed.path}?{signed.query}"
        )
        return Response(status_code=200, headers=response_headers)

    async def serve_object(
        self,
        key: str,
        *,
        request: Request | None = None,
        bucket: str | None = None,
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool = True,
        cache_control: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Serve an object the way the constructor's ``accel_redirect`` says.

        One route, two delivery modes chosen by configuration
        (``STORAGE_ACCEL_REDIRECT`` via :meth:`StorageSettings.storage_kwargs`):
        ``accel_redirect=False`` proxies the bytes through the app with
        :meth:`download_response`; ``True`` answers with
        :meth:`accel_redirect_response` into ``accel_prefix``. Both honour
        ``Range`` and revalidation — the first in the app, the second in the
        store behind nginx.

        Args:
            key (str): Object key.
            request (Request | None): The incoming request. Proxy mode needs
                it for ``206``/``304``/``416``; redirect mode ignores it,
                because nginx forwards the client's headers itself.
            bucket (str | None): Override source bucket.
            filename (str | None): Name presented to the client. Defaults to
                the object key's basename.
            media_type (str | None): Content type. ``None`` uses the type
                stored with the object.
            as_attachment (bool): ``True`` (default) forces a download;
                ``False`` asks for ``inline``, granted only to a type in
                :data:`~tempest_fastapi_sdk.utils.download.INLINE_SAFE_MEDIA_TYPES`.
                Proxy mode checks the type stored with the object; redirect
                mode makes no ``stat`` and checks only ``media_type``, so
                pass it there to serve inline.
            cache_control (str | None): ``Cache-Control`` value. ``None``
                sends none.
            headers (dict[str, str] | None): Extra headers on the app's
                response. In proxy mode, one named like a security default
                replaces that default.

        Returns:
            Response: A :class:`StreamingResponse` (proxy mode) or an empty
            ``X-Accel-Redirect`` response (redirect mode).

        Raises:
            StorageObjectNotFoundException: Proxy mode, when the object is
                missing.
            StorageException: Proxy mode, when the store refuses the request
                (``502``) or cannot be reached (``StorageUnavailableException``,
                ``503``).
        """
        if self.accel_redirect:
            return await self.accel_redirect_response(
                key,
                bucket=bucket,
                filename=filename,
                media_type=media_type,
                as_attachment=as_attachment,
                cache_control=cache_control,
                headers=headers,
            )
        return await self.download_response(
            key,
            request=request,
            bucket=bucket,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
            cache_control=cache_control,
            headers=headers,
        )
