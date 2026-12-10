"""Download responses of ``AsyncMinIOClient``: streaming, ranges, validators.

Uses the in-memory fake of ``minio.Minio`` from ``tests/storage/_minio_fakes.py``.
"""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.api import DEFAULT_STATIC_SECURITY_HEADERS
from tempest_fastapi_sdk.storage import AsyncMinIOClient
from tests.storage._minio_fakes import (
    PAYLOAD,
    _body,
    _FakeMinio,
    _request,
)


class TestDownloadResponse:
    async def test_streams_object_with_headers(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object(
            "docs/report.txt", b"hello world", content_type="text/plain"
        )
        response = await client.download_response("docs/report.txt")

        chunks: list[bytes] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
        assert b"".join(chunks) == b"hello world"

        assert response.media_type == "text/plain"
        disposition = response.headers["content-disposition"]
        assert "attachment" in disposition
        assert "report.txt" in disposition
        assert response.headers["content-length"] == "11"

    async def test_inline_with_custom_filename(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object("k", b"x", content_type="application/pdf")
        response = await client.download_response(
            "k", filename="invoice.pdf", as_attachment=False
        )
        disposition = response.headers["content-disposition"]
        assert "inline" in disposition
        assert "invoice.pdf" in disposition


class TestDownloadResponseSecurity:
    """The proxied bytes reach the client on the API's origin."""

    async def test_stored_html_inline_is_attachment_with_headers(
        self, client: AsyncMinIOClient
    ) -> None:
        await client.ensure_bucket()
        await client.put_object(
            "evil.html", b"<script>alert(1)</script>", content_type="text/html"
        )
        response = await client.download_response("evil.html", as_attachment=False)
        assert response.media_type == "text/html"
        assert response.headers["content-disposition"].startswith("attachment;")
        for name, value in DEFAULT_STATIC_SECURITY_HEADERS.items():
            assert response.headers[name] == value

    async def test_stored_png_stays_inline(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object("p.png", b"\x89PNG", content_type="image/png")
        response = await client.download_response("p.png", as_attachment=False)
        assert response.headers["content-disposition"].startswith("inline;")
        assert response.headers["x-content-type-options"] == "nosniff"

    async def test_headers_ride_on_304_and_416(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        not_modified = await client.download_response(
            "video.mp4", request=_request(if_none_match='"etag-video.mp4"')
        )
        unsatisfiable = await client.download_response(
            "video.mp4", request=_request(range="bytes=500-")
        )
        assert not_modified.status_code == 304
        assert unsatisfiable.status_code == 416
        for response in (not_modified, unsatisfiable):
            for name, value in DEFAULT_STATIC_SECURITY_HEADERS.items():
                assert response.headers[name] == value

    async def test_caller_header_wins(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object("k.pdf", b"%PDF", content_type="application/pdf")
        response = await client.download_response(
            "k.pdf", headers={"Cross-Origin-Resource-Policy": "cross-origin"}
        )
        assert response.headers.getlist("cross-origin-resource-policy") == [
            "cross-origin"
        ]


class TestDownloadUtilsWithMinio:
    async def test_download_delegates_to_minio(self, client: AsyncMinIOClient) -> None:
        from tempest_fastapi_sdk.utils import DownloadUtils

        await client.ensure_bucket()
        await client.put_object("a/b.txt", b"payload", content_type="text/plain")
        downloads = DownloadUtils(client)
        response = await downloads.download("b.txt", subdir="a")

        chunks: list[bytes] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
        assert b"".join(chunks) == b"payload"
        assert "b.txt" in response.headers["content-disposition"]

    def test_resolve_raises_in_minio_mode(self, client: AsyncMinIOClient) -> None:
        from tempest_fastapi_sdk.utils import DownloadUtils

        downloads = DownloadUtils(client)
        with pytest.raises(RuntimeError, match="MinIO-backed"):
            downloads.resolve("anything")


class TestStreamObjectRange:
    async def test_offset_and_length_reach_get_object(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        stream = await client.stream_object("video.mp4", offset=10, length=5)
        assert b"".join([chunk async for chunk in stream]) == PAYLOAD[10:15]
        assert stored.get_calls == [("video.mp4", 10, 5)]

    async def test_default_reads_whole_object(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        stream = await client.stream_object("video.mp4")
        assert b"".join([chunk async for chunk in stream]) == PAYLOAD
        assert stored.get_calls == [("video.mp4", 0, 0)]

    async def test_rejects_negative_offset(self, client: AsyncMinIOClient) -> None:
        with pytest.raises(ValueError, match="offset"):
            await client.stream_object("video.mp4", offset=-1)

    async def test_rejects_non_positive_length(self, client: AsyncMinIOClient) -> None:
        with pytest.raises(ValueError, match="length"):
            await client.stream_object("video.mp4", length=0)


class TestDownloadResponseValidators:
    async def test_without_request_is_full_200_with_validators(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        response = await client.download_response("video.mp4")
        assert response.status_code == 200
        assert await _body(response) == PAYLOAD
        assert response.headers["accept-ranges"] == "bytes"
        assert response.headers["etag"] == '"etag-video.mp4"'
        assert response.headers["last-modified"] == "Thu, 01 Jan 2026 00:00:00 GMT"
        assert response.headers["content-length"] == "100"
        assert "cache-control" not in response.headers
        assert stored.get_calls == [("video.mp4", 0, 0)]

    async def test_cache_control(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        response = await client.download_response(
            "video.mp4", cache_control="private, max-age=60"
        )
        assert response.headers["cache-control"] == "private, max-age=60"

    @pytest.mark.parametrize(
        ("header", "start", "end"),
        [
            ("bytes=10-19", 10, 19),
            ("bytes=90-", 90, 99),
            ("bytes=-5", 95, 99),
            ("bytes=95-500", 95, 99),
            ("bytes=-500", 0, 99),
        ],
    )
    async def test_single_range_is_206_reading_only_the_slice(
        self,
        client: AsyncMinIOClient,
        stored: _FakeMinio,
        header: str,
        start: int,
        end: int,
    ) -> None:
        response = await client.download_response(
            "video.mp4", request=_request(range=header)
        )
        assert response.status_code == 206
        assert await _body(response) == PAYLOAD[start : end + 1]
        assert response.headers["content-range"] == f"bytes {start}-{end}/100"
        assert response.headers["content-length"] == str(end - start + 1)
        assert response.media_type == "video/mp4"
        assert stored.get_calls == [("video.mp4", start, end - start + 1)]

    @pytest.mark.parametrize("header", ["bytes=100-", "bytes=500-600", "bytes=-0"])
    async def test_unsatisfiable_range_is_416(
        self, client: AsyncMinIOClient, stored: _FakeMinio, header: str
    ) -> None:
        response = await client.download_response(
            "video.mp4", request=_request(range=header)
        )
        assert response.status_code == 416
        assert response.headers["content-range"] == "bytes */100"
        assert await _body(response) == b""
        assert stored.get_calls == []

    @pytest.mark.parametrize(
        "header",
        ["bytes=0-1,5-6", "bytes=abc", "items=0-5", "bytes=9-3", "bytes=-", "bytes=²-"],
    )
    async def test_ignored_range_serves_whole_object(
        self, client: AsyncMinIOClient, stored: _FakeMinio, header: str
    ) -> None:
        response = await client.download_response(
            "video.mp4", request=_request(range=header)
        )
        assert response.status_code == 200
        assert await _body(response) == PAYLOAD
        assert "content-range" not in response.headers

    async def test_if_none_match_is_304_without_reading(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        response = await client.download_response(
            "video.mp4",
            request=_request(if_none_match='"etag-video.mp4"', range="bytes=0-1"),
        )
        assert response.status_code == 304
        assert await _body(response) == b""
        assert response.headers["etag"] == '"etag-video.mp4"'
        assert stored.get_calls == []

    async def test_weak_and_listed_if_none_match(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        response = await client.download_response(
            "video.mp4", request=_request(if_none_match='"x", W/"etag-video.mp4"')
        )
        assert response.status_code == 304

    async def test_stale_if_none_match_wins_over_fresh_date(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        response = await client.download_response(
            "video.mp4",
            request=_request(
                if_none_match='"old"',
                if_modified_since="Fri, 01 Jan 2100 00:00:00 GMT",
            ),
        )
        assert response.status_code == 200

    @pytest.mark.parametrize(
        ("since", "status"),
        [
            ("Thu, 01 Jan 2026 00:00:00 GMT", 304),
            ("Fri, 02 Jan 2026 00:00:00 GMT", 304),
            ("Wed, 31 Dec 2025 23:59:59 GMT", 200),
            ("not a date", 200),
        ],
    )
    async def test_if_modified_since(
        self, client: AsyncMinIOClient, stored: _FakeMinio, since: str, status: int
    ) -> None:
        response = await client.download_response(
            "video.mp4", request=_request(if_modified_since=since)
        )
        assert response.status_code == status

    @pytest.mark.parametrize(
        ("if_range", "status"),
        [
            ('"etag-video.mp4"', 206),
            ('"stale"', 200),
            ('W/"etag-video.mp4"', 200),
            ("Thu, 01 Jan 2026 00:00:00 GMT", 206),
            ("Fri, 02 Jan 2026 00:00:00 GMT", 200),
        ],
    )
    async def test_if_range_guards_resume(
        self, client: AsyncMinIOClient, stored: _FakeMinio, if_range: str, status: int
    ) -> None:
        response = await client.download_response(
            "video.mp4", request=_request(range="bytes=10-19", if_range=if_range)
        )
        assert response.status_code == status

    async def test_download_utils_forwards_request(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        from tempest_fastapi_sdk.utils import DownloadUtils

        response = await DownloadUtils(client).download(
            "video.mp4",
            request=_request(range="bytes=0-3"),
            cache_control="no-cache",
        )
        assert response.status_code == 206
        assert response.headers["cache-control"] == "no-cache"
