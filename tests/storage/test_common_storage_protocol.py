"""The storage protocol of ``tempest-common`` and the SDK pieces that meet it."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from tempest_fastapi_sdk.exceptions import FileTooLargeException
from tempest_fastapi_sdk.storage import (
    LocalObjectStorageClient,
    ObjectStorageClient,
    ObjectUploadStorage,
    copy_storage,
)
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    """Yield the parts as an async stream.

    Args:
        *parts (bytes): The chunks.

    Yields:
        bytes: Each part.
    """
    for part in parts:
        yield part


def _clients(tmp_path: Path) -> list[ObjectStorageClient]:
    """Build the two clients a test can use without a server.

    Args:
        tmp_path (Path): Directory of the local client.

    Returns:
        list[ObjectStorageClient]: The local client and the fake.
    """
    return [
        LocalObjectStorageClient(
            tmp_path,
            default_bucket="files",
            signing_secret="s" * 32,
            public_url="http://test",
        ),
        FakeObjectStorageClient(default_bucket="files"),
    ]


class TestBothClientsBehaveAlike:
    async def test_the_bucket_exists_only_after_ensure(self, tmp_path: Path) -> None:
        for client in _clients(tmp_path):
            assert await client.bucket_exists() is False
            assert await client.ensure_bucket() is True
            assert await client.ensure_bucket() is False
            assert await client.bucket_exists() is True

    async def test_an_oversized_stream_keeps_the_previous_object(
        self, tmp_path: Path
    ) -> None:
        for client in _clients(tmp_path):
            await client.ensure_bucket()
            await client.write_stream("a.txt", _chunks(b"ok"))
            with pytest.raises(FileTooLargeException):
                await client.write_stream("a.txt", _chunks(b"123", b"456"), max_bytes=4)
            assert (await client.stat_object("a.txt")).size == 2

    async def test_the_upload_backend_writes_through_the_client(
        self, tmp_path: Path
    ) -> None:
        for client in _clients(tmp_path):
            await client.ensure_bucket()
            result = await ObjectUploadStorage(client).write_stream(
                "a.txt", _chunks(b"he", b"llo"), content_type="text/plain"
            )
            assert result.size == 5
            assert (await client.stat_object("a.txt")).content_type == "text/plain"


async def test_copy_storage_from_disk_to_the_fake(tmp_path: Path) -> None:
    source, target = _clients(tmp_path)
    await source.ensure_bucket()
    await target.ensure_bucket()
    await source.put_object("a/b.txt", b"hello", content_type="text/plain")
    report = await copy_storage(source, target)
    assert report.copied == ("a/b.txt",)
    assert await target.list_objects() == ["a/b.txt"]
