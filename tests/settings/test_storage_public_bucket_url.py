"""``storage_public_bucket_url`` and ``build_stored_path_layout`` (#1294)."""

from __future__ import annotations

from typing import Any

import pytest

from tempest_fastapi_sdk.settings import StorageSettings
from tempest_fastapi_sdk.storage import AsyncS3Client, StoredPathKind

KINDS: dict[str, StoredPathKind] = {
    "images": StoredPathKind(path_prefix="/images/", bucket="images"),
    "covers": StoredPathKind(
        path_prefix="/covers/",
        bucket="covers",
        public_base_url="https://cdn.example.com/covers",
    ),
    "documents": StoredPathKind(path_prefix="/documents/", bucket="documents"),
}


def _settings(**values: Any) -> StorageSettings:
    """Build the settings with no ``.env``."""
    return StorageSettings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({}, "http://localhost:9000/images"),
        (
            {"STORAGE_ENDPOINT": "s3.dev", "STORAGE_SECURE": True},
            "https://s3.dev/images",
        ),
        ({"STORAGE_ENDPOINT": "https://s3.dev/"}, "https://s3.dev/images"),
        ({"STORAGE_PUBLIC_ENDPOINT": "cdn.dev"}, "http://cdn.dev/images"),
        ({"STORAGE_PUBLIC_ENDPOINT": "cdn.dev/"}, "http://cdn.dev/images"),
        ({"STORAGE_PUBLIC_ENDPOINT": "https://cdn.dev/"}, "https://cdn.dev/images"),
        (
            {"STORAGE_PUBLIC_ENDPOINT": "cdn.dev", "STORAGE_SECURE": True},
            "https://cdn.dev/images",
        ),
        (
            {"STORAGE_PUBLIC_ENDPOINT": "cdn.dev", "STORAGE_PUBLIC_SECURE": True},
            "https://cdn.dev/images",
        ),
        (
            {
                "STORAGE_PUBLIC_ENDPOINT": "https://cdn.dev",
                "STORAGE_PUBLIC_SECURE": False,
            },
            "http://cdn.dev/images",
        ),
        ({"STORAGE_PUBLIC_SECURE": True}, "http://localhost:9000/images"),
        ({"STORAGE_BACKEND": "local"}, None),
    ],
)
def test_the_url_of_a_bucket(values: dict[str, Any], expected: str | None) -> None:
    assert _settings(**values).storage_public_bucket_url("images") == expected


@pytest.mark.parametrize(
    "values",
    [
        {"STORAGE_PUBLIC_ENDPOINT": "https://cdn.dev/"},
        {"STORAGE_PUBLIC_ENDPOINT": "cdn.dev:9443", "STORAGE_PUBLIC_SECURE": True},
        {"STORAGE_PUBLIC_ENDPOINT": "http://cdn.dev", "STORAGE_SECURE": True},
        {"STORAGE_ENDPOINT": "s3.dev:9000", "STORAGE_SECURE": True},
    ],
)
async def test_the_address_is_the_one_of_a_signed_url(values: dict[str, Any]) -> None:
    settings = _settings(**values)
    client = settings.build_storage_client()
    assert isinstance(client, AsyncS3Client)

    signed = await client.presigned_get_url("a.png", bucket="images")

    assert signed.startswith(f"{settings.storage_public_bucket_url('images')}/a.png?")


def test_an_empty_bucket_is_refused() -> None:
    with pytest.raises(ValueError, match="bucket"):
        _settings().storage_public_bucket_url(" ")


def test_the_layout_fills_the_public_buckets() -> None:
    layout = _settings(
        STORAGE_PUBLIC_ENDPOINT="https://s3.dev", STORAGE_PUBLIC_BUCKETS=["images"]
    ).build_stored_path_layout(KINDS)

    assert layout.public_url("/images/a.png") == "https://s3.dev/images/a.png"
    assert layout.public_url("/covers/a.png") == "https://cdn.example.com/covers/a.png"
    assert layout.kinds["documents"].public is False
    assert KINDS["images"].public is False


def test_the_layout_keeps_the_kind_private_on_the_local_backend() -> None:
    layout = _settings(
        STORAGE_BACKEND="local", STORAGE_PUBLIC_BUCKETS=["images"]
    ).build_stored_path_layout(KINDS)

    assert layout.kinds["images"].public is False
