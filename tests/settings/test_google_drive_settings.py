"""``GoogleDriveSettings`` and the ``TypedDict`` its mapper returns."""

from __future__ import annotations

import inspect
import json
from typing import get_type_hints

import httpx
import pytest

from tempest_fastapi_sdk.integrations.storage.google_drive import (
    GoogleDriveClient,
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


async def test_client_from_settings_names_the_service_account(
    monkeypatch: pytest.MonkeyPatch, credentials_json: str
) -> None:
    """``GoogleDriveClient.from_settings`` fills ``principal_email`` (#1113)."""
    monkeypatch.delenv("GOOGLE_DRIVE_AUTH", raising=False)
    monkeypatch.setenv("GOOGLE_DRIVE_CREDENTIALS_JSON", credentials_json)
    monkeypatch.delenv("GOOGLE_DRIVE_FOLDER_ID", raising=False)
    settings = GoogleDriveSettings(_env_file=None)

    client = GoogleDriveClient.from_settings(settings)
    try:
        assert isinstance(client.token_provider, ServiceAccountTokenProvider)
        assert client.principal_email == json.loads(credentials_json)["client_email"]
    finally:
        await client.aclose()


async def test_client_from_settings_builds_the_oauth_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In ``oauth`` mode the client gets the refresh-token provider, no email."""
    monkeypatch.setenv("GOOGLE_DRIVE_AUTH", "oauth")
    monkeypatch.setenv("GOOGLE_DRIVE_OAUTH_CLIENT_ID", "cid-123")
    monkeypatch.setenv("GOOGLE_DRIVE_OAUTH_CLIENT_SECRET", "csec-123")
    monkeypatch.setenv("GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN", "rtok-123")
    settings = GoogleDriveSettings(_env_file=None)

    client = GoogleDriveClient.from_settings(settings)
    try:
        assert isinstance(client.token_provider, OAuthRefreshTokenProvider)
        assert client.principal_email is None
    finally:
        await client.aclose()


async def test_client_aclose_closes_only_the_client_it_built(
    monkeypatch: pytest.MonkeyPatch, credentials_json: str
) -> None:
    """A built ``httpx.AsyncClient`` is closed; a caller's one is left open."""
    monkeypatch.delenv("GOOGLE_DRIVE_AUTH", raising=False)
    monkeypatch.setenv("GOOGLE_DRIVE_CREDENTIALS_JSON", credentials_json)
    settings = GoogleDriveSettings(_env_file=None)

    built = GoogleDriveClient.from_settings(settings)
    owned = built._owned_http
    assert owned is not None
    await built.aclose()
    assert owned.is_closed

    async with httpx.AsyncClient() as shared:
        first = GoogleDriveClient.from_settings(settings, http_client=shared)
        second = GoogleDriveClient.from_settings(settings, http_client=shared)
        await first.aclose()
        await second.aclose()
        assert not shared.is_closed


async def test_storage_from_settings_keeps_the_principal_email(
    monkeypatch: pytest.MonkeyPatch, credentials_json: str
) -> None:
    """The storage factory delegating to the client one still names the account."""
    monkeypatch.delenv("GOOGLE_DRIVE_AUTH", raising=False)
    monkeypatch.setenv("GOOGLE_DRIVE_CREDENTIALS_JSON", credentials_json)
    monkeypatch.setenv("GOOGLE_DRIVE_FOLDER_ID", "folder-sa")
    settings = GoogleDriveSettings(_env_file=None)

    storage = GoogleDriveUploadStorage.from_settings(settings)
    try:
        assert (
            storage.client.principal_email
            == json.loads(credentials_json)["client_email"]
        )
    finally:
        await storage.aclose()


@pytest.mark.parametrize(
    ("env", "configured"),
    [
        ({}, False),
        ({"GOOGLE_DRIVE_CREDENTIALS_PATH": "/run/secrets/drive.json"}, True),
        ({"GOOGLE_DRIVE_CREDENTIALS_JSON": "{}"}, True),
        ({"GOOGLE_DRIVE_AUTH": "oauth"}, False),
        (
            {
                "GOOGLE_DRIVE_AUTH": "oauth",
                "GOOGLE_DRIVE_OAUTH_CLIENT_ID": "cid",
                "GOOGLE_DRIVE_OAUTH_CLIENT_SECRET": "csec",
            },
            False,
        ),
        (
            {
                "GOOGLE_DRIVE_AUTH": "oauth",
                "GOOGLE_DRIVE_OAUTH_CLIENT_ID": "cid",
                "GOOGLE_DRIVE_OAUTH_CLIENT_SECRET": "csec",
                "GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN": "rtok",
            },
            True,
        ),
        (
            {
                "GOOGLE_DRIVE_AUTH": "oauth",
                "GOOGLE_DRIVE_CREDENTIALS_JSON": "{}",
            },
            False,
        ),
    ],
)
def test_google_drive_configured_follows_the_selected_mode(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], configured: bool
) -> None:
    """``google_drive_configured`` checks the selected mode's credentials (#1113)."""
    for name in (
        "GOOGLE_DRIVE_AUTH",
        "GOOGLE_DRIVE_CREDENTIALS_PATH",
        "GOOGLE_DRIVE_CREDENTIALS_JSON",
        "GOOGLE_DRIVE_OAUTH_CLIENT_ID",
        "GOOGLE_DRIVE_OAUTH_CLIENT_SECRET",
        "GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    assert GoogleDriveSettings(_env_file=None).google_drive_configured is configured


async def test_storage_on_a_built_client_leaves_its_http_client_open(
    monkeypatch: pytest.MonkeyPatch, credentials_json: str
) -> None:
    """``storage.aclose()`` keeps the client's pool; ``client.aclose()`` closes it."""
    monkeypatch.delenv("GOOGLE_DRIVE_AUTH", raising=False)
    monkeypatch.setenv("GOOGLE_DRIVE_CREDENTIALS_JSON", credentials_json)
    settings = GoogleDriveSettings(_env_file=None)

    client = GoogleDriveClient.from_settings(settings)
    owned = client._owned_http
    assert owned is not None
    storage = GoogleDriveUploadStorage(client, folder_id="folder-a")
    await storage.aclose()
    assert not owned.is_closed
    await client.aclose()
    assert owned.is_closed


def test_default_http_timeout_is_one_object_on_every_path() -> None:
    """The constant lives in ``client``; package and ``storage`` paths resolve."""
    from tempest_fastapi_sdk.integrations.storage import google_drive
    from tempest_fastapi_sdk.integrations.storage.google_drive import client, storage

    assert google_drive.DEFAULT_HTTP_TIMEOUT_SECONDS == 60.0
    expected = client.DEFAULT_HTTP_TIMEOUT_SECONDS
    assert storage.DEFAULT_HTTP_TIMEOUT_SECONDS is expected
    assert google_drive.DEFAULT_HTTP_TIMEOUT_SECONDS is expected
