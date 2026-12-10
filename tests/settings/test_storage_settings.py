"""Tests for ``StorageSettings`` and the ``MINIO_*`` names 1.0.0 dropped."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError
from pydantic_settings import SettingsError

from tempest_fastapi_sdk.core import TempestDeprecationWarning
from tempest_fastapi_sdk.settings import (
    EnvironmentSettings,
    StorageSettings,
)
from tempest_fastapi_sdk.settings.mixins import DEV_LOCAL_STORAGE_SIGNING_SECRET
from tempest_fastapi_sdk.storage import AsyncS3Client, LocalObjectStorageClient

RENAMES: dict[str, tuple[str, object]] = {
    "ENDPOINT": ("s3.amazonaws.com", "s3.amazonaws.com"),
    "ACCESS_KEY": ("AKIAEXAMPLE", "AKIAEXAMPLE"),
    "SECRET_KEY": ("secret-value", SecretStr("secret-value")),
    "SECURE": ("true", True),
    "REGION": ("sa-east-1", "sa-east-1"),
    "DEFAULT_BUCKET": ("media", "media"),
    "PUBLIC_ENDPOINT": ("cdn.example.com", "cdn.example.com"),
    "PUBLIC_SECURE": ("true", True),
}
"""Field suffix → (raw environment value, value the field parses it to)."""


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run away from any ``.env`` with no ``MINIO_*``/``STORAGE_*`` set.

    Args:
        tmp_path (Path): Empty working directory.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.

    Returns:
        Path: The working directory, where a test may write a ``.env``.
    """
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith(("MINIO_", "STORAGE_")):
            monkeypatch.delenv(name)
    return tmp_path


class TestRename:
    @pytest.mark.parametrize("suffix", sorted(RENAMES))
    def test_the_old_name_refuses_to_build(
        self, monkeypatch: pytest.MonkeyPatch, suffix: str
    ) -> None:
        """``MINIO_*`` filled the field, with a warning, through 0.x."""
        raw, _parsed = RENAMES[suffix]
        monkeypatch.setenv(f"MINIO_{suffix}", raw)
        with pytest.raises(SettingsError, match=f"MINIO_{suffix} -> STORAGE_{suffix}"):
            StorageSettings()

    @pytest.mark.parametrize("suffix", sorted(RENAMES))
    def test_new_name_fills_the_field(
        self, monkeypatch: pytest.MonkeyPatch, suffix: str
    ) -> None:
        raw, parsed = RENAMES[suffix]
        monkeypatch.setenv(f"STORAGE_{suffix}", raw)
        assert getattr(StorageSettings(), f"STORAGE_{suffix}") == parsed

    def test_storage_settings_declares_no_alias(self) -> None:
        assert StorageSettings.DEPRECATED_ENV_ALIASES == {}
        assert set(StorageSettings.REMOVED_ENV_VARS) == {
            f"MINIO_{suffix}" for suffix in RENAMES
        }

    def test_the_old_class_is_gone(self) -> None:
        import tempest_fastapi_sdk.settings as settings_module

        assert not hasattr(settings_module, "MinIOSettings")
        with pytest.raises(ImportError):
            from tempest_fastapi_sdk.settings import MinIOSettings  # noqa: F401


class TestKwargs:
    def test_minio_kwargs_warns_and_matches_storage_kwargs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_ENDPOINT", "s3.amazonaws.com")
        settings = StorageSettings()
        with pytest.warns(TempestDeprecationWarning, match="storage_kwargs"):
            legacy = settings.minio_kwargs()
        assert legacy == settings.storage_kwargs()
        assert settings.storage_kwargs()["endpoint"] == "s3.amazonaws.com"


class TestLocalBackend:
    def test_s3_is_the_default_backend(self) -> None:
        settings = StorageSettings()
        assert settings.STORAGE_BACKEND == "s3"
        assert isinstance(settings.build_storage_client(), AsyncS3Client)

    def test_local_backend_builds_the_local_client(
        self, monkeypatch: pytest.MonkeyPatch, isolated_env: Path
    ) -> None:
        monkeypatch.setenv("STORAGE_BACKEND", "local")
        monkeypatch.setenv("STORAGE_LOCAL_DIR", str(isolated_env / "store"))
        monkeypatch.setenv("STORAGE_LOCAL_PUBLIC_URL", "https://api.example.com")
        monkeypatch.setenv("STORAGE_LOCAL_ROUTE_PREFIX", "/api/storage")
        monkeypatch.setenv("STORAGE_LOCAL_MAX_UPLOAD_BYTES", "1024")
        monkeypatch.setenv("STORAGE_DEFAULT_BUCKET", "media")
        client = StorageSettings().build_storage_client()
        assert isinstance(client, LocalObjectStorageClient)
        assert client.base_dir == (isolated_env / "store").resolve()
        assert (client.public_url, client.route_prefix) == (
            "https://api.example.com",
            "/api/storage",
        )
        assert (client.default_bucket, client.max_upload_bytes) == ("media", 1024)

    def test_disabled_flag_reaches_the_local_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_BACKEND", "local")
        monkeypatch.setenv("STORAGE_ENABLED", "false")
        assert StorageSettings().local_storage_kwargs()["enabled"] is False
        assert (
            "enabled"
            not in StorageSettings(STORAGE_ENABLED=True).local_storage_kwargs()
        )

    def test_unknown_backend_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("STORAGE_BACKEND", "ftp")
        with pytest.raises(ValidationError):
            StorageSettings()

    def test_local_production_checks_replace_the_s3_ones(self) -> None:
        settings = StorageSettings(STORAGE_BACKEND="local")
        assert settings.production_violations() == [
            "STORAGE_LOCAL_SIGNING_SECRET: empty or still the development placeholder",
            "STORAGE_LOCAL_PUBLIC_URL: local links over plain HTTP",
            "STORAGE_LOCAL_DIR: relative path (use an absolute one)",
        ]

    def test_configured_local_backend_passes(self) -> None:
        settings = StorageSettings(
            STORAGE_BACKEND="local",
            STORAGE_LOCAL_SIGNING_SECRET="a-long-random-production-secret",
            STORAGE_LOCAL_PUBLIC_URL="https://api.example.com",
            STORAGE_LOCAL_DIR="/var/lib/app/storage",
        )
        assert settings.production_violations() == []

    def test_disabled_storage_skips_the_local_checks(self) -> None:
        settings = StorageSettings(STORAGE_BACKEND="local", STORAGE_ENABLED=False)
        assert settings.production_violations() == []

    def test_production_refuses_the_local_placeholder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Composed(EnvironmentSettings, StorageSettings):
            """Environment guard plus storage, as a service composes them."""

        monkeypatch.setenv("ENV", "production")
        monkeypatch.setenv("STORAGE_BACKEND", "local")
        monkeypatch.setenv("STORAGE_LOCAL_PUBLIC_URL", "https://api.example.com")
        monkeypatch.setenv("STORAGE_LOCAL_DIR", "/var/lib/app/storage")
        with pytest.raises(ValidationError) as caught:
            Composed()
        assert "STORAGE_LOCAL_SIGNING_SECRET" in str(caught.value)
        assert DEV_LOCAL_STORAGE_SIGNING_SECRET not in str(caught.value)
