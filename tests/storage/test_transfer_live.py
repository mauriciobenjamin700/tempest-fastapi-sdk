"""Copy, migrate and audit between a real S3 server and the local disk.

Opt-in (``make test-docker``). Covers the acceptance criteria of #1213, #1245
and #1247 that only a server can show, and drives ``tempest storage`` in a
process of its own, whose ``argv`` and output are checked for the secret.

``TEMPEST_TEST_S3_ENDPOINT`` points the tests at a server that is already
running, with ``minioadmin``/``minioadmin``. Without it they start MinIO, or
SeaweedFS where the MinIO image cannot be pulled (Docker Hub refused it on
2026-12-25).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import tracemalloc
import uuid
from collections.abc import AsyncIterator, Iterator
from io import BytesIO
from pathlib import Path

import pytest
from fastapi import UploadFile

from tempest_fastapi_sdk.cli.docker_compose import MINIO_IMAGE
from tempest_fastapi_sdk.exceptions import StorageException, StorageIntegrityException
from tempest_fastapi_sdk.storage import (
    AsyncS3Client,
    LocalObjectStorageClient,
    ObjectStorageClient,
    StoredPathKind,
    StoredPathLayout,
    copy_storage,
)
from tempest_fastapi_sdk.utils import FileStoreUtils
from tests.storage.tus.test_restart import free_port

SERVERS: tuple[tuple[str, int, tuple[str, ...]], ...] = (
    (MINIO_IMAGE, 9000, ("server", "/data")),
    ("chrislusf/seaweedfs:latest", 8333, ("server", "-s3")),
)
"""Image, S3 port and command of each server tried, in order."""

ACCESS_KEY: str = "minioadmin"
SECRET_KEY: str = "minioadmin"
CONTAINER: str = "tempest-storage-transfer-probe"
BIG: int = 128 * 1024 * 1024
"""Size of the object that must not sit whole in memory.

The ``minio`` client uploads 10 MiB parts in parallel, so the peak levels off
near 50 MiB: a 48 MiB object would not tell it from one read whole.
"""

pytestmark = pytest.mark.docker

SETTINGS_SOURCE: str = """
from tempest_fastapi_sdk.settings import (
    DatabaseSettings,
    ServerSettings,
    StorageSettings,
)


class Settings(ServerSettings, DatabaseSettings, StorageSettings):
    pass


settings = Settings()
"""

MODELS_SOURCE: str = """
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.storage import StoredPathKind


class LiveOwnerModel(BaseModel):
    __tablename__ = "live_owner"

    photo: Mapped[str | None] = mapped_column(default=None)


KINDS = {"images": StoredPathKind(path_prefix="/images/", bucket="BUCKET")}
"""


def _client(endpoint: str, bucket: str) -> AsyncS3Client:
    """Build an S3 client for one bucket.

    Args:
        endpoint (str): ``host:port`` of the server.
        bucket (str): The default bucket.

    Returns:
        AsyncS3Client: The client.
    """
    return AsyncS3Client(
        endpoint=endpoint,
        access_key=ACCESS_KEY,
        secret_key=SECRET_KEY,
        default_bucket=bucket,
    )


def _wait_ready(endpoint: str) -> bool:
    """Wait until the server creates a bucket.

    Args:
        endpoint (str): ``host:port`` of the server.

    Returns:
        bool: ``False`` after 60 seconds without an answer.
    """
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            asyncio.run(_client(endpoint, "ready").ensure_bucket())
            return True
        except Exception:
            time.sleep(1)
    return False


@pytest.fixture(scope="module")
def endpoint() -> Iterator[str]:
    """Yield the ``host:port`` of a running S3 server.

    Yields:
        str: The endpoint.
    """
    running = os.environ.get("TEMPEST_TEST_S3_ENDPOINT")
    if running:
        yield running
        return
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    port = free_port()
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    try:
        for image, inner, command in SERVERS:
            publish = f"127.0.0.1:{port}:{inner}"
            started = subprocess.run(
                [
                    *("docker", "run", "-d", "--rm", "--name", CONTAINER),
                    *("-p", publish, image, *command),
                ],
                capture_output=True,
            )
            if started.returncode == 0:
                break
        else:
            pytest.fail("no S3 server image could be started")
        if not _wait_ready(f"127.0.0.1:{port}"):
            pytest.fail("the S3 server never became ready")
        yield f"127.0.0.1:{port}"
    finally:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)


@pytest.fixture
async def s3(endpoint: str) -> AsyncIterator[AsyncS3Client]:
    """Yield a client over a bucket of this test alone, not created yet.

    Args:
        endpoint (str): The server.

    Yields:
        AsyncS3Client: The client.
    """
    async with _client(endpoint, f"t-{uuid.uuid4().hex[:12]}") as client:
        yield client


@pytest.fixture
def local(tmp_path: Path) -> LocalObjectStorageClient:
    """Build the local client.

    Args:
        tmp_path (Path): Parent of the store.

    Returns:
        LocalObjectStorageClient: The client.
    """
    return LocalObjectStorageClient(
        tmp_path / "store",
        default_bucket="files",
        signing_secret="s" * 32,
        public_url="http://test",
    )


@pytest.fixture(params=["s3-to-local", "local-to-s3"])
def sides(
    request: pytest.FixtureRequest,
    s3: AsyncS3Client,
    local: LocalObjectStorageClient,
) -> tuple[ObjectStorageClient, ObjectStorageClient]:
    """Yield source and target, in both directions.

    Args:
        request (pytest.FixtureRequest): Names the direction.
        s3 (AsyncS3Client): The S3 side.
        local (LocalObjectStorageClient): The local side.

    Returns:
        tuple[ObjectStorageClient, ObjectStorageClient]: Source and target.
    """
    return (s3, local) if request.param == "s3-to-local" else (local, s3)


async def _read(client: ObjectStorageClient, key: str) -> bytes:
    """Read one object whole.

    Args:
        client (ObjectStorageClient): The store.
        key (str): Object key.

    Returns:
        bytes: The payload.
    """
    return b"".join([chunk async for chunk in await client.stream_object(key)])


class _StopsAfter:
    """A source that dies when the object after ``limit`` is opened."""

    def __init__(self, inner: ObjectStorageClient, limit: int) -> None:
        self._inner = inner
        self._left = limit
        self.list_objects = inner.list_objects
        self.stat_object = inner.stat_object

    async def stream_object(
        self,
        key: str,
        *,
        bucket: str | None = None,
        chunk_size: int = 64 * 1024,
        offset: int = 0,
        length: int | None = None,
    ) -> AsyncIterator[bytes]:
        if self._left == 0:
            raise ConnectionError("interrupted")
        self._left -= 1
        return await self._inner.stream_object(
            key, bucket=bucket, chunk_size=chunk_size, offset=offset, length=length
        )


class TestCopyBothWays:
    async def test_copies_verifies_and_leaves_the_source_alone(
        self, sides: tuple[ObjectStorageClient, ObjectStorageClient]
    ) -> None:
        source, target = sides
        await source.ensure_bucket()
        await source.put_object(
            "a/foto da mãe.png",
            b"png",
            content_type="image/png",
            metadata={"owner": "42"},
        )
        await source.put_object("empty.txt", b"", content_type="text/plain")
        before = [await source.stat_object(key) for key in await source.list_objects()]

        planned = await copy_storage(source, target, dry_run=True)
        assert len(planned.copied) == 2
        assert await target.bucket_exists() is False
        report = await copy_storage(source, target)

        assert report.copied == ("a/foto da mãe.png", "empty.txt")
        copied = await target.stat_object("a/foto da mãe.png")
        assert copied.content_type == "image/png"
        assert copied.metadata == {"owner": "42"}
        assert await _read(target, "a/foto da mãe.png") == b"png"
        after = [await source.stat_object(key) for key in await source.list_objects()]
        assert [(s.key, s.etag, s.last_modified) for s in after] == [
            (s.key, s.etag, s.last_modified) for s in before
        ]

    async def test_resumes_after_an_interruption(
        self, sides: tuple[ObjectStorageClient, ObjectStorageClient]
    ) -> None:
        source, target = sides
        await source.ensure_bucket()
        for name in ("1", "2", "3"):
            await source.put_object(name, name.encode())
        with pytest.raises(ConnectionError):
            await copy_storage(_StopsAfter(source, 2), target)
        report = await copy_storage(source, target)
        assert (report.skipped, report.copied) == (("1", "2"), ("3",))

    async def test_a_copy_that_differs_raises_and_is_not_kept(
        self,
        sides: tuple[ObjectStorageClient, ObjectStorageClient],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        source, target = sides
        await source.ensure_bucket()
        await source.put_object("a.txt", b"right")
        write = target.write_stream

        async def _corrupts(key: str, chunks: AsyncIterator[bytes], **_: object) -> str:
            async def _wrong() -> AsyncIterator[bytes]:
                async for chunk in chunks:
                    yield chunk[::-1]

            return await write(key, _wrong())

        monkeypatch.setattr(target, "write_stream", _corrupts)
        with pytest.raises(StorageIntegrityException) as caught:
            await copy_storage(source, target)
        assert caught.value.failed_keys == ("a.txt",)
        assert await target.list_objects() == []

    async def test_a_large_object_never_sits_whole_in_memory(
        self, sides: tuple[ObjectStorageClient, ObjectStorageClient], tmp_path: Path
    ) -> None:
        source, target = sides
        await source.ensure_bucket()
        block = os.urandom(1024 * 1024)
        expected = hashlib.sha256(block * (BIG // len(block))).hexdigest()

        async def _blocks() -> AsyncIterator[bytes]:
            for _ in range(BIG // len(block)):
                yield block

        await source.write_stream("big.bin", _blocks())
        tracemalloc.start()
        try:
            await copy_storage(source, target)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert peak < BIG // 2, peak
        digest = hashlib.sha256()
        async for chunk in await target.stream_object("big.bin"):
            digest.update(chunk)
        assert digest.hexdigest() == expected


@pytest.mark.parametrize("backend", ["s3", "local"])
async def test_layout_and_file_store_on_both_backends(
    backend: str,
    s3: AsyncS3Client,
    local: LocalObjectStorageClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client: ObjectStorageClient = s3 if backend == "s3" else local
    bucket = f"docs-{uuid.uuid4().hex[:12]}"
    layout = StoredPathLayout(
        client,
        {
            "docs": StoredPathKind(path_prefix="/docs/", bucket=bucket),
            "pics": StoredPathKind(path_prefix="/pics/", bucket=f"{bucket}-pics"),
        },
    )
    assert await layout.ensure_buckets() == [bucket, f"{bucket}-pics"]
    assert await layout.ensure_buckets() == []
    saved = [await layout.save("docs", b"x", "application/pdf") for _ in range(3)]
    saved.append(await layout.save("pics", b"x", "image/png"))
    assert (await layout.link(saved[0])).startswith("http")

    listed: list[str | None] = []
    list_objects = client.list_objects

    async def _counted(prefix: str = "", *, bucket: str | None = None) -> list[str]:
        listed.append(bucket)
        return await list_objects(prefix, bucket=bucket)

    monkeypatch.setattr(client, "list_objects", _counted)
    paths = [*saved, "/docs/gone.pdf", "/pics/gone.png"]
    assert await layout.find_missing(paths) == ["/docs/gone.pdf", "/pics/gone.png"]
    assert sorted(map(str, listed)) == [bucket, f"{bucket}-pics"]

    assert await client.ensure_bucket() is True
    store = FileStoreUtils(client)
    key = await store.save(UploadFile(BytesIO(b"hi"), filename="a.txt"))
    assert await store.exists(key) is True
    assert await _read(client, str(key)) == b"hi"
    assert await store.delete(key) is True
    assert await store.exists(key) is False


@pytest.fixture
def project(tmp_path: Path, endpoint: str, s3: AsyncS3Client) -> Path:
    """Write a project whose settings read the environment.

    Args:
        tmp_path (Path): Project root.
        endpoint (str): The S3 server.
        s3 (AsyncS3Client): Names the bucket.

    Returns:
        Path: The project root.
    """
    for package in ("core", "db"):
        (tmp_path / "src" / package).mkdir(parents=True)
        (tmp_path / "src" / package / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "core" / "settings.py").write_text(
        SETTINGS_SOURCE, encoding="utf-8"
    )
    (tmp_path / "src" / "db" / "models.py").write_text(
        MODELS_SOURCE.replace("BUCKET", s3.default_bucket), encoding="utf-8"
    )
    return tmp_path


def _tempest(
    project: Path, endpoint: str, bucket: str, *args: str, secret: str = SECRET_KEY
) -> subprocess.CompletedProcess[str]:
    """Run ``tempest storage`` in a process of its own.

    Args:
        project (Path): Working directory.
        endpoint (str): The S3 server.
        bucket (str): ``STORAGE_DEFAULT_BUCKET``.
        *args (str): Arguments after ``storage``.
        secret (str): ``STORAGE_SECRET_KEY``.

    Returns:
        subprocess.CompletedProcess[str]: The finished process.
    """
    result = subprocess.run(
        [sys.executable, "-m", "tempest_fastapi_sdk.cli.main", "storage", *args],
        cwd=project,
        env={
            "PATH": "/usr/bin:/bin",
            "STORAGE_ENDPOINT": endpoint,
            "STORAGE_ACCESS_KEY": ACCESS_KEY,
            "STORAGE_SECRET_KEY": secret,
            "STORAGE_DEFAULT_BUCKET": bucket,
            "STORAGE_LOCAL_DIR": str(project / "store"),
            "DATABASE_URL": f"sqlite+aiosqlite:///{project / 'app.db'}",
        },
        capture_output=True,
        text=True,
    )
    assert secret not in result.stdout + result.stderr
    return result


async def test_the_commands_end_to_end(
    project: Path, endpoint: str, s3: AsyncS3Client
) -> None:
    """Folder to S3, S3 to disk, disk to another bucket, then the audit."""
    bucket = s3.default_bucket
    (project / "old").mkdir()
    (project / "old" / "a.png").write_bytes(b"png")

    async def _run(*args: str) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(_tempest, project, endpoint, bucket, *args)

    dry = await _run("migrate-dir", "old", "s3", "--dry-run")
    assert "would copy 1 object(s)" in dry.stdout, dry.stderr
    assert await s3.bucket_exists() is False
    migrated = await _run("migrate-dir", "old", "s3")
    assert migrated.returncode == 0, migrated.stderr
    assert (await s3.stat_object("a.png")).content_type == "image/png"
    down = await _run("copy", "s3", "local")
    assert "copied 1 object(s), 3 byte(s)" in down.stdout, down.stderr
    up = await _run("copy", "local", f"s3:{bucket}-2")
    assert "copied 1 object(s), 3 byte(s)" in up.stdout, up.stderr
    again = await _run("copy", "local", f"s3:{bucket}-2")
    assert "copied 0 object(s), 0 byte(s); skipped 1" in again.stdout

    with sqlite3.connect(project / "app.db") as connection:
        connection.execute("CREATE TABLE live_owner (id TEXT, photo TEXT)")
        connection.executemany(
            "INSERT INTO live_owner VALUES ('1', ?)",
            [("/images/a.png",), ("/images/gone.png",)],
        )
    connection.close()
    for store in ("s3", "local"):
        audit = await _run(
            *("audit", "--layout", "src.db.models:KINDS", "--store", store),
            *("--column", "src.db.models:LiveOwnerModel.photo"),
        )
        assert audit.returncode == 1, audit.stderr
        assert audit.stdout.splitlines() == ["missing /images/gone.png"]


async def test_a_refused_credential_is_not_printed(
    project: Path, endpoint: str, s3: AsyncS3Client
) -> None:
    await s3.ensure_bucket()
    wrong = "wrong-secret-value-123"
    refused = AsyncS3Client(endpoint, ACCESS_KEY, wrong)
    try:
        await refused.bucket_exists(s3.default_bucket)
    except StorageException:
        pass
    else:
        pytest.skip("this server checks no credential (SeaweedFS default)")
    result = await asyncio.to_thread(
        _tempest,
        project,
        endpoint,
        s3.default_bucket,
        "copy",
        "s3",
        "local",
        secret=wrong,
    )
    assert result.returncode == 1
    assert result.stderr.startswith("error: ")
    assert not (project / "store").exists() or not list(
        (project / "store").rglob("*.*")
    )
