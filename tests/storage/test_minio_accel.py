"""``X-Accel-Redirect`` delivery and ``serve_object`` of ``AsyncMinIOClient``.

Uses the in-memory fake of ``minio.Minio`` from ``tests/storage/_minio_fakes.py``.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from tempest_fastapi_sdk import (
    AsyncMinIOClient,
)
from tests.storage._minio_fakes import (
    _FakeMinio,
    _RecordingMinio,
    _request,
)


class TestAccelRedirect:
    async def test_header_points_into_internal_prefix(
        self, client: AsyncMinIOClient, fake_minio: _FakeMinio
    ) -> None:
        response = await client.accel_redirect_response("videos/aula.mp4")
        assert response.status_code == 200
        assert response.body == b""
        assert (
            response.headers["x-accel-redirect"]
            == "/_bucket/uploads/videos/aula.mp4?op=GET&exp=300"
        )
        assert "content-disposition" not in response.headers
        assert "content-type" not in response.headers
        overrides = fake_minio.presign_overrides[-1]
        assert overrides == {
            "response-content-disposition": (
                "attachment; filename=\"aula.mp4\"; filename*=UTF-8''aula.mp4"
            )
        }

    async def test_inline_needs_a_safe_media_type(
        self, client: AsyncMinIOClient, fake_minio: _FakeMinio
    ) -> None:
        """No ``stat`` is made, so only a type the caller names can go inline."""
        await client.accel_redirect_response(
            "aula.mp4", media_type="video/mp4", as_attachment=False
        )
        named = fake_minio.presign_overrides[-1]
        assert named["response-content-disposition"].startswith("inline;")
        assert named["response-content-type"] == "video/mp4"

        await client.accel_redirect_response("aula.mp4", as_attachment=False)
        unnamed = fake_minio.presign_overrides[-1]
        assert unnamed["response-content-disposition"].startswith("attachment;")

        await client.accel_redirect_response(
            "page.html", media_type="text/html", as_attachment=False
        )
        unsafe = fake_minio.presign_overrides[-1]
        assert unsafe["response-content-disposition"].startswith("attachment;")

    @pytest.mark.parametrize(
        "media_type",
        [
            "image/png;x=,text/html",
            "image/png\r\nX-Injected: 1",
            "text/plain; charset=utf-8",
        ],
    )
    async def test_media_type_checked_like_presigned_get_url(
        self, client: AsyncMinIOClient, fake_minio: _FakeMinio, media_type: str
    ) -> None:
        """The redirect signs only a bare ``type/subtype``, like the presigned link."""
        with pytest.raises(ValueError, match="type/subtype"):
            await client.presigned_get_url("a.png", media_type=media_type)
        with pytest.raises(ValueError, match="type/subtype"):
            await client.accel_redirect_response(
                "a.png", media_type=media_type, as_attachment=False
            )
        assert fake_minio.presign_overrides == []

    async def test_serve_object_redirect_refuses_smuggled_media_type(
        self, fake_minio: _FakeMinio
    ) -> None:
        """``serve_object`` in redirect mode reaches the same check."""
        client = AsyncMinIOClient(
            endpoint="fake:9000", access_key="ak", secret_key="sk", accel_redirect=True
        )
        with pytest.raises(ValueError, match="type/subtype"):
            await client.serve_object(
                "a.png", media_type="image/png;x=,text/html", as_attachment=False
            )
        assert fake_minio.presign_overrides == []

    async def test_overrides_carry_type_cache_and_attachment(
        self, client: AsyncMinIOClient, fake_minio: _FakeMinio
    ) -> None:
        response = await client.accel_redirect_response(
            "k",
            bucket="media",
            internal_prefix="/_media",
            expires=timedelta(seconds=30),
            filename="relatório.pdf",
            media_type="application/pdf",
            as_attachment=True,
            cache_control="private, max-age=60",
            headers={"x-trace": "1"},
        )
        assert response.headers["x-accel-redirect"] == "/_media/media/k?op=GET&exp=30"
        assert response.headers["x-trace"] == "1"
        overrides = fake_minio.presign_overrides[-1]
        assert overrides["response-content-type"] == "application/pdf"
        assert overrides["response-cache-control"] == "private, max-age=60"
        assert overrides["response-content-disposition"].startswith("attachment;")
        assert "relat%C3%B3rio.pdf" in overrides["response-content-disposition"]

    async def test_rejects_prefix_without_leading_slash(
        self, client: AsyncMinIOClient
    ) -> None:
        with pytest.raises(ValueError, match="must start with '/'"):
            await client.accel_redirect_response("k", internal_prefix="_bucket/")

    def test_constructor_rejects_prefix_without_leading_slash(
        self, fake_minio: _FakeMinio
    ) -> None:
        with pytest.raises(ValueError, match="must start with '/'"):
            AsyncMinIOClient(
                endpoint="fake:9000", access_key="a", secret_key="s", accel_prefix="x"
            )

    async def test_signs_against_internal_endpoint_not_public(
        self, recording_minio: list[_RecordingMinio]
    ) -> None:
        client = AsyncMinIOClient(
            endpoint="bucket:9000",
            access_key="ak",
            secret_key="sk",
            default_bucket="uploads",
            public_endpoint="https://storage.example.com",
        )
        response = await client.accel_redirect_response("k")
        assert response.headers["x-accel-redirect"] == "/_bucket/uploads/k?op=GET"
        assert await client.presigned_get_url("k") == (
            "https://storage.example.com/uploads/k?op=GET"
        )


class TestServeObject:
    async def test_proxy_mode_by_default(
        self, client: AsyncMinIOClient, stored: _FakeMinio
    ) -> None:
        response = await client.serve_object(
            "video.mp4", request=_request(range="bytes=0-9")
        )
        assert response.status_code == 206
        assert "x-accel-redirect" not in response.headers

    async def test_redirect_mode_from_constructor(self, fake_minio: _FakeMinio) -> None:
        client = AsyncMinIOClient(
            endpoint="fake:9000",
            access_key="ak",
            secret_key="sk",
            accel_redirect=True,
            accel_prefix="/_media/",
        )
        response = await client.serve_object(
            "video.mp4", as_attachment=False, cache_control="no-cache"
        )
        assert response.headers["x-accel-redirect"].startswith(
            "/_media/uploads/video.mp4?"
        )
        assert fake_minio.presign_overrides[-1]["response-cache-control"] == "no-cache"
        assert fake_minio.get_calls == []
