"""Tests for tempest_fastapi_sdk.storage.AsyncMinIOClient.

Uses an in-memory fake of the ``minio.Minio`` surface so tests run
offline. The real client is exercised in the bundled example
project documented in ``docs/recipes/storage.md``.
"""

from __future__ import annotations

import gc
import warnings
from collections.abc import Awaitable, Callable
from datetime import timedelta
from io import BytesIO
from pathlib import Path

import pytest

from tempest_fastapi_sdk.storage import (
    AsyncMinIOClient,
    ObjectDeleteError,
    PutObjectItem,
)
from tests.storage._minio_fakes import (
    _FakeMinio,
    _RecordingMinio,
)


class TestBuckets:
    async def test_ensure_bucket_creates_then_no_op(
        self, client: AsyncMinIOClient
    ) -> None:
        assert await client.ensure_bucket() is True
        assert await client.ensure_bucket() is False

    async def test_bucket_exists_roundtrip(self, client: AsyncMinIOClient) -> None:
        assert await client.bucket_exists() is False
        await client.ensure_bucket()
        assert await client.bucket_exists() is True

    async def test_list_buckets(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket("a")
        await client.ensure_bucket("b")
        assert sorted(await client.list_buckets()) == ["a", "b"]

    async def test_remove_bucket(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket("ephemeral")
        await client.remove_bucket("ephemeral")
        assert await client.bucket_exists("ephemeral") is False


class TestObjectIO:
    async def test_put_then_get_bytes(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        etag = await client.put_object("hello.txt", b"world")
        assert etag == "etag-hello.txt"
        assert await client.get_object_bytes("hello.txt") == b"world"

    async def test_put_object_requires_length_for_streams(
        self, client: AsyncMinIOClient
    ) -> None:
        await client.ensure_bucket()
        with pytest.raises(ValueError, match="length must be provided"):
            await client.put_object("k", BytesIO(b"x"))

    async def test_fput_and_fget(
        self, client: AsyncMinIOClient, tmp_path: Path
    ) -> None:
        await client.ensure_bucket()
        src = tmp_path / "src.bin"
        src.write_bytes(b"on-disk")
        await client.fput_object("dest.bin", src)
        dst = tmp_path / "dst.bin"
        await client.fget_object("dest.bin", dst)
        assert dst.read_bytes() == b"on-disk"

    async def test_stat_object_returns_metadata(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object(
            "with-meta.txt",
            b"abc",
            content_type="text/plain",
            metadata={"owner": "ana"},
        )
        stat = await client.stat_object("with-meta.txt")
        assert stat.size == 3
        assert stat.content_type == "text/plain"
        assert stat.metadata == {"owner": "ana"}
        assert stat.etag == "etag-with-meta.txt"

    async def test_list_objects_prefix(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object("img/a.png", b"a")
        await client.put_object("img/b.png", b"b")
        await client.put_object("doc/c.pdf", b"c")
        assert sorted(await client.list_objects("img/")) == [
            "img/a.png",
            "img/b.png",
        ]

    async def test_list_objects_empty_returns_list(
        self, client: AsyncMinIOClient
    ) -> None:
        await client.ensure_bucket()
        assert await client.list_objects("missing/") == []

    async def test_remove_objects_is_one_batch_call(
        self, client: AsyncMinIOClient, fake_minio: _FakeMinio
    ) -> None:
        await client.ensure_bucket()
        for key in ("a/1", "a/2", "b/1"):
            await client.put_object(key, b"x")
        errors = await client.remove_objects(["a/1", "a/2", "a/1"])
        assert errors == []
        assert fake_minio.batch_deletes == [["a/1", "a/2"]]
        assert await client.list_objects() == ["b/1"]

    async def test_remove_objects_reports_refused_keys(
        self, client: AsyncMinIOClient, fake_minio: _FakeMinio
    ) -> None:
        await client.ensure_bucket()
        for key in ("a/1", "a/2"):
            await client.put_object(key, b"x")
        fake_minio.refuse.add("a/2")
        errors = await client.remove_objects(["a/1", "a/2"])
        assert errors == [
            ObjectDeleteError(key="a/2", code="AccessDenied", message="no")
        ]
        assert await client.list_objects() == ["a/2"]

    async def test_remove_objects_empty_skips_request(
        self, client: AsyncMinIOClient, fake_minio: _FakeMinio
    ) -> None:
        assert await client.remove_objects([]) == []
        assert fake_minio.batch_deletes == []

    async def test_remove_object(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object("temp.txt", b"x")
        await client.remove_object("temp.txt")
        assert await client.list_objects() == []

    async def test_copy_object(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        await client.put_object("src.txt", b"copy me")
        etag = await client.copy_object("src.txt", "dst.txt")
        assert etag == "etag-dst.txt"
        assert await client.get_object_bytes("dst.txt") == b"copy me"

    async def test_stream_object_chunks(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        payload = b"abcdefghij" * 2  # 20 bytes
        await client.put_object("big.bin", payload)
        stream = await client.stream_object("big.bin", chunk_size=7)
        collected = b""
        async for chunk in stream:
            collected += chunk
        assert collected == payload


class TestPresigned:
    async def test_get_url(self, client: AsyncMinIOClient) -> None:
        url = await client.presigned_get_url("k", expires=timedelta(hours=2))
        assert "op=GET" in url
        assert "exp=7200" in url

    async def test_put_url(self, client: AsyncMinIOClient) -> None:
        url = await client.presigned_put_url("k", expires=timedelta(minutes=5))
        assert "op=PUT" in url
        assert "exp=300" in url


class TestBatch:
    async def test_presigned_get_urls_maps_each_key(
        self, client: AsyncMinIOClient
    ) -> None:
        urls = await client.presigned_get_urls(
            ["a.txt", "b.txt"], expires=timedelta(hours=2)
        )
        assert set(urls) == {"a.txt", "b.txt"}
        assert "op=GET" in urls["a.txt"]
        assert "exp=7200" in urls["b.txt"]

    async def test_presigned_get_urls_collapses_duplicates(
        self, client: AsyncMinIOClient
    ) -> None:
        urls = await client.presigned_get_urls(["dup", "dup", "other"])
        assert set(urls) == {"dup", "other"}

    async def test_presigned_get_urls_empty(self, client: AsyncMinIOClient) -> None:
        assert await client.presigned_get_urls([]) == {}

    async def test_put_objects_uploads_all(self, client: AsyncMinIOClient) -> None:
        await client.ensure_bucket()
        etags = await client.put_objects(
            [
                PutObjectItem(key="one.txt", data=b"1"),
                PutObjectItem(key="two.txt", data=b"22", content_type="text/plain"),
            ]
        )
        assert etags == {"one.txt": "etag-one.txt", "two.txt": "etag-two.txt"}
        assert await client.get_object_bytes("one.txt") == b"1"
        assert await client.get_object_bytes("two.txt") == b"22"

    async def test_get_objects_bytes_maps_each_key(
        self, client: AsyncMinIOClient
    ) -> None:
        await client.ensure_bucket()
        await client.put_object("x.txt", b"xx")
        await client.put_object("y.txt", b"yy")
        blobs = await client.get_objects_bytes(["x.txt", "y.txt", "x.txt"])
        assert blobs == {"x.txt": b"xx", "y.txt": b"yy"}

    async def test_batch_rejects_non_positive_concurrency(
        self, client: AsyncMinIOClient
    ) -> None:
        with pytest.raises(ValueError, match="max_concurrency must be at least 1"):
            await client.presigned_get_urls(["a"], max_concurrency=0)

    @pytest.mark.parametrize(
        "method", ["presigned_get_urls", "put_objects", "get_objects_bytes"]
    )
    async def test_rejected_concurrency_leaves_no_unawaited_coroutine(
        self, client: AsyncMinIOClient, method: str
    ) -> None:
        """Regression for #1019: rejecting ``max_concurrency`` builds no coroutine.

        Each batch used to create one coroutine per key before
        ``_gather_bounded`` validated the ceiling, so the ``ValueError``
        left them unawaited and the garbage collector emitted one
        ``RuntimeWarning`` per key. The exception is dropped before
        ``gc.collect()`` because its traceback keeps those coroutines alive.
        """
        batches: dict[str, Callable[[], Awaitable[object]]] = {
            "presigned_get_urls": lambda: client.presigned_get_urls(
                ["a", "b", "c"], max_concurrency=0
            ),
            "put_objects": lambda: client.put_objects(
                [PutObjectItem(key="a", data=b"1"), PutObjectItem(key="b", data=b"2")],
                max_concurrency=0,
            ),
            "get_objects_bytes": lambda: client.get_objects_bytes(
                ["a", "b"], max_concurrency=0
            ),
        }
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            raised = False
            try:
                await batches[method]()
            except ValueError:
                raised = True
            gc.collect()
        assert raised
        assert [str(w.message) for w in caught if w.category is RuntimeWarning] == []


class TestSplitEndpoint:
    async def test_presign_uses_public_endpoint(
        self, recording_minio: list[_RecordingMinio]
    ) -> None:
        client = AsyncMinIOClient(
            endpoint="internal:9000",
            access_key="ak",
            secret_key="sk",
            default_bucket="uploads",
            public_endpoint="storage.example.com",
            public_secure=True,
        )
        # Two clients built: internal (ops) + public (presign).
        assert len(recording_minio) == 2
        assert client.public_endpoint == "storage.example.com"
        assert client.public_secure is True

        url = await client.presigned_get_url("k")
        assert url.startswith("https://storage.example.com/uploads/k")

        put = await client.presigned_put_url("k")
        assert put.startswith("https://storage.example.com/uploads/k")

    async def test_ops_still_use_internal_endpoint(
        self, recording_minio: list[_RecordingMinio]
    ) -> None:
        client = AsyncMinIOClient(
            endpoint="internal:9000",
            access_key="ak",
            secret_key="sk",
            public_endpoint="storage.example.com",
        )
        # The ops client is the internal one; the presign client is public.
        assert client.client.endpoint == "internal:9000"
        assert client._presign_client.endpoint == "storage.example.com"

    async def test_no_public_endpoint_signs_with_internal(
        self, recording_minio: list[_RecordingMinio]
    ) -> None:
        client = AsyncMinIOClient(
            endpoint="internal:9000",
            access_key="ak",
            secret_key="sk",
            default_bucket="uploads",
        )
        # Single client; presign falls back to it.
        assert len(recording_minio) == 1
        assert client.public_endpoint is None
        assert client._presign_client is client.client

        url = await client.presigned_get_url("k")
        assert url.startswith("http://internal:9000/uploads/k")

    def test_scheme_in_public_endpoint_implies_secure(
        self, recording_minio: list[_RecordingMinio]
    ) -> None:
        client = AsyncMinIOClient(
            endpoint="internal:9000",
            access_key="ak",
            secret_key="sk",
            public_endpoint="https://storage.example.com/base/",
        )
        # scheme stripped to bare host, https → secure, trailing path dropped.
        assert client.public_endpoint == "storage.example.com"
        assert client.public_secure is True

    def test_explicit_public_secure_overrides_scheme(
        self, recording_minio: list[_RecordingMinio]
    ) -> None:
        client = AsyncMinIOClient(
            endpoint="internal:9000",
            access_key="ak",
            secret_key="sk",
            public_endpoint="https://storage.example.com",
            public_secure=False,
        )
        assert client.public_secure is False
