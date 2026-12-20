"""``GoogleDriveSettings`` and the ``TypedDict`` its mapper returns."""

from __future__ import annotations

import inspect
import json
from typing import get_type_hints

import pytest

from tempest_fastapi_sdk.integrations.storage.google_drive import (
    GoogleDriveUploadStorage,
    OAuthRefreshTokenProvider,
    ServiceAccountTokenProvider,
)
from tempest_fastapi_sdk.settings import (
    GoogleDriveOAuthStorageKwargs,
    GoogleDriveSettings,
    GoogleDriveStorageKwargs,
)

NOT_FROM_SETTINGS: frozenset[str] = frozenset({"http_client", "scopes", "chunk_size"})
"""Factory keywords the settings do not model: runtime objects and tuning."""

OAUTH_NOT_FROM_SETTINGS: frozenset[str] = frozenset(
    {"http_client", "token_uri", "chunk_size"}
)
"""OAuth factory keywords the settings do not model."""


@pytest.fixture
def credentials_json() -> str:
    """A minimal service-account key with a freshly generated RSA key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return json.dumps(
        {
            "type": "service_account",
            "client_email": "sa@demo.iam.gserviceaccount.com",
            "private_key": pem,
        }
    )


def test_typeddict_keys_match_the_factory_signature() -> None:
    keys = set(get_type_hints(GoogleDriveStorageKwargs))
    parameters = inspect.signature(GoogleDriveUploadStorage.from_service_account)
    keyword_only = {
        name
        for name, parameter in parameters.parameters.items()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
    }
    assert keys <= keyword_only
    assert keyword_only - keys == NOT_FROM_SETTINGS


def test_oauth_typeddict_keys_match_the_factory_signature() -> None:
    keys = set(get_type_hints(GoogleDriveOAuthStorageKwargs))
    parameters = inspect.signature(GoogleDriveUploadStorage.from_oauth)
    keyword_only = {
        name
        for name, parameter in parameters.parameters.items()
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY
    }
    assert keys <= keyword_only
    assert keyword_only - keys == OAUTH_NOT_FROM_SETTINGS


def test_default_auth_mode_is_service_account(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in GoogleDriveSettings.model_fields:
        monkeypatch.delenv(name, raising=False)
    settings = GoogleDriveSettings(_env_file=None)
    assert settings.GOOGLE_DRIVE_AUTH == "service_account"


def test_empty_settings_map_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in GoogleDriveSettings.model_fields:
        monkeypatch.delenv(name, raising=False)
    settings = GoogleDriveSettings(_env_file=None)
    assert settings.google_drive_kwargs() == {
        "folder_id": "",
        "credentials_path": None,
        "credentials_json": None,
        "drive_id": None,
    }
    assert settings.google_drive_oauth_kwargs() == {
        "folder_id": "",
        "client_id": "",
        "client_secret": "",
        "refresh_token": "",
        "drive_id": None,
    }


async def test_oauth_kwargs_and_from_settings_build_oauth_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOOGLE_DRIVE_AUTH", "oauth")
    monkeypatch.setenv("GOOGLE_DRIVE_OAUTH_CLIENT_ID", "cid-123")
    monkeypatch.setenv("GOOGLE_DRIVE_OAUTH_CLIENT_SECRET", "csec-123")
    monkeypatch.setenv("GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN", "rtok-123")
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", "folder-oauth")
    monkeypatch.setenv("GOOGLE_DRIVE_DRIVE_ID", "")
    settings = GoogleDriveSettings(_env_file=None)

    assert "csec-123" not in repr(settings)
    assert "rtok-123" not in repr(settings)

    storage = GoogleDriveUploadStorage.from_oauth(
        **settings.google_drive_oauth_kwargs()
    )
    try:
        assert storage.folder_id == "folder-oauth"
        assert storage.drive_id is None
        assert isinstance(storage.client.token_provider, OAuthRefreshTokenProvider)
    finally:
        await storage.aclose()

    from_settings = GoogleDriveUploadStorage.from_settings(settings)
    try:
        assert from_settings.folder_id == "folder-oauth"
        assert isinstance(
            from_settings.client.token_provider, OAuthRefreshTokenProvider
        )
    finally:
        await from_settings.aclose()


async def test_from_settings_defaults_to_service_account(
    monkeypatch: pytest.MonkeyPatch, credentials_json: str
) -> None:
    monkeypatch.delenv("GOOGLE_DRIVE_AUTH", raising=False)
    monkeypatch.setenv("GOOGLE_DRIVE_CREDENTIALS_JSON", credentials_json)
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", "folder-sa")
    settings = GoogleDriveSettings(_env_file=None)

    storage = GoogleDriveUploadStorage.from_settings(settings)
    try:
        assert storage.folder_id == "folder-sa"
        assert isinstance(storage.client.token_provider, ServiceAccountTokenProvider)
    finally:
        await storage.aclose()


async def test_kwargs_splat_into_the_factory(
    monkeypatch: pytest.MonkeyPatch, credentials_json: str
) -> None:
    monkeypatch.setenv("GOOGLE_DRIVE_CREDENTIALS_JSON", credentials_json)
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", "folder-xyz")
    monkeypatch.setenv("GOOGLE_DRIVE_DRIVE_ID", "0ADrive")
    monkeypatch.delenv("GOOGLE_DRIVE_CREDENTIALS_PATH", raising=False)
    settings = GoogleDriveSettings(_env_file=None)

    storage = GoogleDriveUploadStorage.from_service_account(
        **settings.google_drive_kwargs()
    )
    try:
        assert storage.folder_id == "folder-xyz"
        assert storage.drive_id == "0ADrive"
        assert (
            storage.client.principal_email
            == json.loads(credentials_json)["client_email"]
        )
    finally:
        await storage.aclose()
