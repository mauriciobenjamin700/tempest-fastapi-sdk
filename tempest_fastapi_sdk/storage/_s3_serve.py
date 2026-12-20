"""Starlette/FastAPI download methods of :class:`AsyncS3Client` (#1104)."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from tempest_common.storage._errors import run_s3
from tempest_common.storage._s3_stream import _S3StreamMixin

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response, StreamingResponse


class _S3ServeMixin(_S3StreamMixin):
    """Answer a download with an S3 object, through the app or nginx."""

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

        Args:
            key (str): Object key.
            request (Request | None): Incoming request for validator/range
                headers.
            bucket (str | None): Override source bucket.
            filename (str | None): Name presented to the client.
            media_type (str | None): Content type override.
            as_attachment (bool): ``True`` forces download; ``False`` asks
                for ``inline`` when safe.
            chunk_size (int): Bytes per streamed chunk. Default 64 KiB.
            cache_control (str | None): ``Cache-Control`` value.
            headers (dict[str, str] | None): Extra response headers.

        Returns:
            StreamingResponse: ``200``, ``206``, ``304`` or ``416``.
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

        Args:
            key (str): Object key.
            bucket (str | None): Override source bucket.
            internal_prefix (str | None): nginx ``internal`` location prefix.
            expires (timedelta): Lifetime of the presigned URL.
            filename (str | None): Name presented to the client.
            media_type (str | None): Content type signed into the URL.
            as_attachment (bool): ``True`` forces download; ``False`` asks
                for ``inline`` when safe.
            cache_control (str | None): ``Cache-Control`` signed into the URL.
            headers (dict[str, str] | None): Extra response headers.

        Returns:
            Response: An empty ``200`` carrying ``X-Accel-Redirect``.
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
        """Serve an object according to ``accel_redirect``.

        Args:
            key (str): Object key.
            request (Request | None): Incoming request for proxy mode.
            bucket (str | None): Override source bucket.
            filename (str | None): Name presented to the client.
            media_type (str | None): Content type override.
            as_attachment (bool): ``True`` forces download; ``False`` asks
                for ``inline`` when safe.
            cache_control (str | None): ``Cache-Control`` value.
            headers (dict[str, str] | None): Extra response headers.

        Returns:
            Response: ``StreamingResponse`` (proxy) or ``X-Accel-Redirect``.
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


__all__: list[str] = ["_S3ServeMixin"]
