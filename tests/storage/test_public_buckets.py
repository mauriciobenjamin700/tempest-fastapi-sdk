"""``public_buckets``: a public bucket is served like a public S3 one."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from pydantic import ValidationError
from starlette.responses import StreamingResponse
from tempest_common.storage import AsyncS3Client as CommonAsyncS3Client
from tempest_common.storage import BucketRoutedS3Client as CommonRoutedClient
from tempest_common.storage import (
    LocalObjectStorageClient as CommonLocalClient,
)

from tempest_fastapi_sdk.settings import StorageBucketCredential, StorageSettings
from tempest_fastapi_sdk.storage import (
    AsyncS3Client,
    BucketRoutedS3Client,
    LocalObjectStorageClient,
    object_download_response,
)
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient

CORP: str = "cross-origin-resource-policy"


def _client(tmp_path: Path) -> LocalObjectStorageClient:
    """Build a local store whose ``images`` bucket is public.

    Args:
        tmp_path (Path): Root of the store.

    Returns:
        LocalObjectStorageClient: The store.
    """
    return LocalObjectStorageClient(
        tmp_path,
        public_url="http://127.0.0.1:8000",
        signing_secret="s" * 32,
        public_buckets=["images"],
    )


async def _get(response: StreamingResponse) -> Response:
    """Serve ``response`` once and return what the client receives.

    Args:
        response (StreamingResponse): The response under test.

    Returns:
        Response: The HTTP answer.
    """
    app = FastAPI()

    @app.get("/file")
    def read() -> StreamingResponse:
        return response

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        return await http.get("/file")


class TestLocalPublicBucket:
    async def test_public_bucket_is_cross_origin_and_still_sandboxed(
        self, tmp_path: Path
    ) -> None:
        client = _client(tmp_path)
        await client.put_object("a.png", b"png", bucket="images")

        answer = await _get(await client.download_response("a.png", bucket="images"))

        assert answer.headers[CORP] == "cross-origin"
        assert answer.headers["x-content-type-options"] == "nosniff"
        assert answer.headers["content-security-policy"] == (
            "default-src 'none'; sandbox"
        )

    async def test_other_bucket_stays_same_site(self, tmp_path: Path) -> None:
        client = _client(tmp_path)
        await client.put_object("a.pdf", b"pdf", bucket="documents")

        answer = await _get(
            await object_download_response(client, "a.pdf", bucket="documents")
        )

        assert answer.headers[CORP] == "same-site"

    async def test_default_bucket_when_public(self, tmp_path: Path) -> None:
        client = LocalObjectStorageClient(
            tmp_path,
            public_url="http://127.0.0.1:8000",
            signing_secret="s" * 32,
            default_bucket="images",
            public_buckets=["images"],
        )
        await client.put_object("a.png", b"png")

        answer = await _get(await client.download_response("a.png"))

        assert answer.headers[CORP] == "cross-origin"

    @pytest.mark.parametrize(
        "name", ["Cross-Origin-Resource-Policy", "cross-origin-resource-policy"]
    )
    async def test_caller_header_wins(self, tmp_path: Path, name: str) -> None:
        client = _client(tmp_path)
        await client.put_object("a.png", b"png", bucket="images")

        answer = await _get(
            await client.download_response(
                "a.png", bucket="images", headers={name: "same-origin"}
            )
        )

        assert answer.headers.get_list(CORP) == ["same-origin"]

    async def test_fake_client_follows_the_same_rule(self) -> None:
        client = FakeObjectStorageClient(public_buckets=["images"])
        await client.put_object("a.png", b"png", bucket="images")

        answer = await _get(
            await object_download_response(client, "a.png", bucket="images")
        )

        assert answer.headers[CORP] == "cross-origin"


class TestClients:
    def test_s3_clients_keep_the_list(self) -> None:
        s3 = AsyncS3Client("localhost:9000", "k", "s", public_buckets=["images"])
        routed = BucketRoutedS3Client(
            "localhost:9000",
            "k",
            "s",
            bucket_credentials={
                "docs": StorageBucketCredential(access_key="d", secret_key="d")
            },
            public_buckets=["images"],
        )

        assert s3.public_buckets == routed.public_buckets == frozenset({"images"})
        assert AsyncS3Client("localhost:9000", "k", "s").public_buckets == frozenset()

    @pytest.mark.parametrize(
        ("client", "upstream"),
        [
            (AsyncS3Client, CommonAsyncS3Client),
            (BucketRoutedS3Client, CommonRoutedClient),
            (LocalObjectStorageClient, CommonLocalClient),
        ],
    )
    def test_constructor_is_the_upstream_one_plus_public_buckets(
        self, client: type[object], upstream: type[object]
    ) -> None:
        """A parameter the upstream gains has to be forwarded here."""
        own = dict(inspect.signature(client).parameters)
        public = own.pop("public_buckets")

        assert own == dict(inspect.signature(upstream).parameters)
        assert public.kind is inspect.Parameter.KEYWORD_ONLY
        assert public.default == ()


class TestSettings:
    def test_list_reaches_both_backends(self, tmp_path: Path) -> None:
        settings = StorageSettings(
            STORAGE_PUBLIC_BUCKETS=["images"],
            STORAGE_LOCAL_DIR=str(tmp_path),
        )

        assert settings.storage_kwargs()["public_buckets"] == ["images"]
        assert settings.local_storage_kwargs()["public_buckets"] == ["images"]
        assert settings.build_storage_client().public_buckets == {"images"}

    def test_read_from_the_environment_as_json(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_PUBLIC_BUCKETS", '["images"]')

        assert StorageSettings().STORAGE_PUBLIC_BUCKETS == ["images"]

    def test_empty_by_default(self) -> None:
        settings = StorageSettings()

        assert "public_buckets" not in settings.storage_kwargs()
        assert "public_buckets" not in settings.local_storage_kwargs()

    def test_empty_name_is_refused(self) -> None:
        with pytest.raises(ValidationError, match="empty bucket name"):
            StorageSettings(STORAGE_PUBLIC_BUCKETS=[" "])
