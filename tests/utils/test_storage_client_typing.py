"""What a consumer's strict type checker says about the storage helpers (#1245).

``make type`` only reads the package, so a parameter that refuses the client
the docs tell the consumer to pass shows up on the consumer's machine first.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests._mypy_cache import BARE, mypy_cache

OLD_CONSUMER: str = """
from datetime import timedelta
from pathlib import Path

from fastapi import UploadFile
from starlette.responses import Response

from tempest_fastapi_sdk.storage import AsyncS3Client, BucketRoutedS3Client
from tempest_fastapi_sdk.utils import DownloadUtils, FileStoreUtils, UploadUtils


class Avatars(FileStoreUtils):
    def __init__(self, source: str | Path | AsyncS3Client) -> None:
        super().__init__(source, max_size_bytes=1)


class Uploads(UploadUtils):
    def __init__(self, source: str | Path | AsyncS3Client | None = None) -> None:
        super().__init__(source)


def build(source: str | Path | AsyncS3Client) -> FileStoreUtils:
    return FileStoreUtils(source)


async def use(s3: AsyncS3Client, routed: BucketRoutedS3Client, f: UploadFile) -> None:
    store: FileStoreUtils = FileStoreUtils(s3)
    client: AsyncS3Client | None = store.client
    if store.client is not None:
        urls: dict[str, str] = await store.client.presigned_get_urls(["a"])
        await store.client.fput_object("a", "/a")
        print(urls, client)
    uploads: UploadUtils = UploadUtils(s3)
    downloads: DownloadUtils = DownloadUtils(routed)
    key: Path = await uploads.save(f)
    response: Response = await downloads.download(str(key))
    url: str | None = await store.presigned_get_url("a", expires=timedelta(hours=1))
    print(response, url, build("x"), DownloadUtils(Path("x")), Avatars(s3), Uploads(s3))
"""
"""Code written when the helpers only took an ``AsyncS3Client``."""

NEW_CONSUMER: str = """
from fastapi import UploadFile

from tempest_fastapi_sdk.settings import StorageSettings
from tempest_fastapi_sdk.storage import (
    LocalObjectStorageClient,
    ObjectStorageClient,
    ObjectUploadStorage,
)
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient
from tempest_fastapi_sdk.utils import (
    DownloadUtils,
    FileStoreUtils,
    UploadStorage,
    UploadUtils,
)

local: LocalObjectStorageClient = LocalObjectStorageClient(
    "var/storage", public_url="http://localhost:8000", signing_secret="s" * 32
)
local_store: FileStoreUtils = FileStoreUtils(local)
settings_store: FileStoreUtils = FileStoreUtils(
    StorageSettings().build_storage_client(), max_size_bytes=10
)
uploads: UploadUtils = UploadUtils(local)
downloads: DownloadUtils = DownloadUtils(local)
fake_store: FileStoreUtils = FileStoreUtils(FakeObjectStorageClient())
backend: UploadStorage = ObjectUploadStorage(local)


async def generic(client: ObjectStorageClient, file: UploadFile) -> str | None:
    await client.ensure_bucket()
    store: FileStoreUtils = FileStoreUtils(client)
    found: ObjectStorageClient | None = store.object_client
    print(found, UploadUtils(client), DownloadUtils(client))
    key = await store.save(file)
    return await store.presigned_get_url(str(key))
"""
"""Code that passes the local client, the fake and the bare protocol."""

WRONG_CONSUMER: str = """
from tempest_fastapi_sdk.utils import FileStoreUtils

FileStoreUtils(object())
"""
"""A call that must still be refused."""


def test_old_and_new_consumers_pass_strict_and_a_wrong_one_does_not(
    tmp_path: Path,
) -> None:
    for name, source in (
        ("old_consumer", OLD_CONSUMER),
        ("new_consumer", NEW_CONSUMER),
        ("wrong_consumer", WRONG_CONSUMER),
    ):
        (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")
    (tmp_path / "mypy.ini").write_text("[mypy]\n", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--strict",
            "--config-file",
            "mypy.ini",
            "--python-executable",
            sys.executable,
            "--cache-dir",
            str(mypy_cache("storage-client", BARE)),
            "old_consumer.py",
            "new_consumer.py",
            "wrong_consumer.py",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    errors = [line for line in result.stdout.splitlines() if ": error:" in line]
    assert len(errors) == 1, result.stdout + result.stderr
    assert errors[0].startswith("wrong_consumer.py")
    assert "[arg-type]" in errors[0]
