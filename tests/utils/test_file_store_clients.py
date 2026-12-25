"""``FileStoreUtils``, ``UploadUtils`` and ``DownloadUtils`` over any client (#1245)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from fastapi import FastAPI, Request, UploadFile
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.datastructures import Headers
from starlette.responses import Response

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.exceptions import (
    FileTooLargeException,
    StorageObjectNotFoundException,
)
from tempest_fastapi_sdk.storage import (
    LocalObjectStorageClient,
    ObjectStorageClient,
    ObjectUploadStorage,
)
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient
from tempest_fastapi_sdk.utils import (
    DownloadUtils,
    FileStoreUtils,
    S3UploadStorage,
    UploadUtils,
)


def _upload(content: bytes, filename: str = "a.txt") -> UploadFile:
    """Build an upload over an in-memory buffer.

    Args:
        content (bytes): The payload.
        filename (str): The declared name.

    Returns:
        UploadFile: The upload.
    """
    return UploadFile(
        file=BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": "text/plain"}),
    )


async def _body(response: Response) -> bytes:
    """Read a streamed response to the end.

    Args:
        response (Response): What ``download`` returned.

    Returns:
        bytes: The whole body.
    """
    assert isinstance(response, StreamingResponse)
    chunks: list[bytes] = []
    async for chunk in response.body_iterator:
        assert isinstance(chunk, bytes)
        chunks.append(chunk)
    return b"".join(chunks)


@pytest.fixture
def local(tmp_path: Path) -> LocalObjectStorageClient:
    """Build the local client.

    Args:
        tmp_path (Path): Root of the store.

    Returns:
        LocalObjectStorageClient: The client.
    """
    return LocalObjectStorageClient(
        tmp_path / "store",
        default_bucket="files",
        signing_secret="s" * 32,
        public_url="http://test",
    )


@pytest.fixture(params=["local", "fake"])
def client(
    request: pytest.FixtureRequest, local: LocalObjectStorageClient
) -> ObjectStorageClient:
    """Yield each client that is not an ``AsyncS3Client``.

    The fake has no ``download_response``, so it also covers a client that
    offers the protocol and nothing else.

    Args:
        request (pytest.FixtureRequest): Names the client.
        local (LocalObjectStorageClient): The local client.

    Returns:
        ObjectStorageClient: The client.
    """
    if request.param == "local":
        return local
    return FakeObjectStorageClient(default_bucket="files")


class TestFileStoreOverAnyClient:
    async def test_saves_reads_and_deletes(self, client: ObjectStorageClient) -> None:
        assert await client.ensure_bucket() is True
        store: FileStoreUtils = FileStoreUtils(client)
        key = await store.save(_upload(b"hello"), subdir="docs")
        assert await store.exists(key) is True
        assert await _body(await store.download(str(key))) == b"hello"
        assert (await client.stat_object(str(key))).content_type == "text/plain"
        assert await store.delete(key) is True
        assert await store.exists(key) is False
        assert await store.delete(key) is False

    async def test_replace_removes_the_old_object(
        self, client: ObjectStorageClient
    ) -> None:
        store = FileStoreUtils(client)
        old = await store.save(_upload(b"old"), filename="a.txt")
        new = await store.replace(old, _upload(b"new"), filename="b.txt")
        assert await client.list_objects() == [str(new)]

    async def test_presigned_links_come_from_the_client(
        self, client: ObjectStorageClient
    ) -> None:
        store = FileStoreUtils(client)
        key = str(await store.save(_upload(b"x")))
        assert (await store.presigned_get_url(key) or "").startswith("http")
        assert (await store.presigned_put_url(key) or "").startswith("http")

    async def test_an_oversized_upload_keeps_the_previous_object(
        self, client: ObjectStorageClient
    ) -> None:
        store = FileStoreUtils(client, max_size_bytes=4, chunk_size=2)
        await store.save(_upload(b"ok"), filename="a.txt")
        with pytest.raises(FileTooLargeException):
            await store.save(_upload(b"123456"), filename="a.txt")
        assert await _body(await store.download("a.txt")) == b"ok"

    def test_exposes_the_client_without_calling_it_s3(
        self, client: ObjectStorageClient
    ) -> None:
        store = FileStoreUtils(client)
        assert store.object_client is client
        assert store.client is None
        assert isinstance(store.backend, ObjectUploadStorage)

    async def test_the_halves_work_on_their_own(
        self, client: ObjectStorageClient
    ) -> None:
        key = await UploadUtils(client).save(_upload(b"alone"), subdir="d")
        response = await DownloadUtils(client).download(key.name, subdir="d")
        assert await _body(response) == b"alone"

    async def test_a_missing_object_is_one_error(
        self, client: ObjectStorageClient
    ) -> None:
        with pytest.raises(StorageObjectNotFoundException) as caught:
            await FileStoreUtils(client).download("nope.txt")
        assert isinstance(caught.value, FileNotFoundError)

    def test_resolve_needs_a_directory(self, client: ObjectStorageClient) -> None:
        with pytest.raises(RuntimeError, match="storage client"):
            FileStoreUtils(client).resolve("a.txt")


def test_the_route_answers_404_and_206_over_the_local_client(
    local: LocalObjectStorageClient,
) -> None:
    store = FileStoreUtils(local)
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/files")
    async def _save(file: UploadFile) -> str:
        return str(await store.save(file, filename="a.txt"))

    @app.get("/files/{key:path}")
    async def _read(key: str, request: Request) -> Response:
        return await store.download(key, request=request)

    http = TestClient(app, raise_server_exceptions=False)
    http.post("/files", files={"file": ("a.txt", b"0123456789", "text/plain")})
    partial = http.get("/files/a.txt", headers={"range": "bytes=2-4"})
    assert (partial.status_code, partial.content) == (206, b"234")
    for path in ("nope.txt", "%2e%2e/secret"):
        missing = http.get(f"/files/{path}")
        assert missing.status_code == 404
        assert missing.json()["code"] == "STORAGE_OBJECT_NOT_FOUND"


async def test_a_double_without_write_stream_still_goes_through_put_object() -> None:
    """A double written for the ``AsyncS3Client``-only signature keeps working."""

    class _OldDouble:
        def __init__(self) -> None:
            self.objects: dict[str, bytes] = {}

        async def put_object(
            self,
            key: str,
            data: bytes,
            *,
            bucket: str | None = None,
            content_type: str = "",
            metadata: dict[str, str] | None = None,
        ) -> str:
            self.objects[key] = data
            return "etag"

        async def presigned_get_url(self, key: str, *, bucket: str | None) -> str:
            return f"https://fake/{key}"

    double = _OldDouble()
    store = FileStoreUtils(double)  # type: ignore[arg-type]
    await store.save(_upload(b"x"), filename="a.txt")
    assert double.objects == {"a.txt": b"x"}
    assert isinstance(store.backend, S3UploadStorage)
    assert store.client is double  # type: ignore[comparison-overlap]
