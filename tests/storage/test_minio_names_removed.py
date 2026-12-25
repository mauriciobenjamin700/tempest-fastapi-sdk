"""The MinIO-era names are gone in 1.0.0, with no alias.

1.0.0 renamed the object-storage surface from MinIO to S3
(``AsyncMinIOClient`` → ``AsyncS3Client``, the ``minio_client`` module →
``s3_client``, ``[minio]`` → ``[s3]``). A major release breaks directly, so
none of the old spellings resolves: these tests pin the failure a 0.x
caller meets (``ImportError``, ``ModuleNotFoundError``, ``AttributeError``,
``TypeError``) and that the ``[minio]`` extra left ``pyproject.toml``.
"""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

import pytest

from tempest_fastapi_sdk.artifacts import ArtifactRegistry
from tempest_fastapi_sdk.core.deprecation import DEPRECATIONS
from tempest_fastapi_sdk.settings import StorageSettings

PYPROJECT: Path = Path(__file__).resolve().parents[2] / "pyproject.toml"
"""The repository's ``pyproject.toml``, read for the extras table."""


class TestModuleAttributes:
    @pytest.mark.parametrize(
        ("module_name", "old"),
        [
            ("tempest_fastapi_sdk.storage", "AsyncMinIOClient"),
            ("tempest_fastapi_sdk.storage", "BucketRoutedMinIOClient"),
            ("tempest_fastapi_sdk.storage.bucket_router", "BucketRoutedMinIOClient"),
            ("tempest_fastapi_sdk.utils", "MinIOUploadStorage"),
            ("tempest_fastapi_sdk.utils.storage_backends", "MinIOUploadStorage"),
        ],
    )
    def test_the_old_name_does_not_resolve(self, module_name: str, old: str) -> None:
        module = importlib.import_module(module_name)
        assert not hasattr(module, old)
        with pytest.raises(ImportError):
            exec(f"from {module_name} import {old}", {})


class TestMinioClientModule:
    def test_the_old_module_is_gone(self) -> None:
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("tempest_fastapi_sdk.storage.minio_client")


class TestRenamedMembers:
    def test_minio_kwargs_is_gone(self) -> None:
        settings = StorageSettings(_env_file=None)
        with pytest.raises(AttributeError):
            settings.minio_kwargs()  # type: ignore[attr-defined]

    def test_the_minio_keyword_of_artifact_registry_is_refused(self) -> None:
        with pytest.raises(TypeError, match="minio"):
            ArtifactRegistry(  # type: ignore[type-var]
                object(),  # type: ignore[arg-type]
                minio=object(),  # type: ignore[call-arg]
            )

    def test_the_minio_attribute_is_gone(self) -> None:
        registry: ArtifactRegistry[object] = ArtifactRegistry(object())  # type: ignore[type-var, arg-type]
        assert not hasattr(registry, "minio")


class TestNoAliasLeft:
    def test_the_registry_has_no_minio_entry(self) -> None:
        assert [entry for entry in DEPRECATIONS if "minio" in entry.old.lower()] == []

    def test_the_minio_extra_is_gone(self) -> None:
        extras = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"][
            "optional-dependencies"
        ]
        assert "minio" not in extras
        assert extras["s3"] == ["tempest-common[s3]>=0.7.1"]
