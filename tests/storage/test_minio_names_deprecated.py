"""The MinIO-era names keep working until 1.10.0, warning with the S3 name.

1.0.0 renamed the object-storage surface from MinIO to S3
(``AsyncMinIOClient`` → ``AsyncS3Client``, the ``minio_client`` module →
``s3_client``, ``[minio]`` → ``[s3]``). Each old name is a
``DEPRECATIONS`` entry with ``removed_in="1.10.0"``; these tests pin that
the old spelling resolves to the very same object and warns once with the
replacement.
"""

from __future__ import annotations

import importlib
import sys
import warnings

import pytest

from tempest_fastapi_sdk.artifacts import ArtifactRegistry
from tempest_fastapi_sdk.core import TempestDeprecationWarning
from tempest_fastapi_sdk.settings import StorageSettings
from tempest_fastapi_sdk.storage import AsyncS3Client, BucketRoutedS3Client
from tempest_fastapi_sdk.storage import s3_client as s3_module
from tempest_fastapi_sdk.utils import S3UploadStorage


def _forget(module: object, name: str) -> None:
    """Drop a name the module ``__getattr__`` cached, so it warns again.

    Args:
        module (object): The module that cached it.
        name (str): The cached attribute.
    """
    vars(module).pop(name, None)


class TestModuleAttributes:
    @pytest.mark.parametrize(
        ("module_name", "old", "new"),
        [
            ("tempest_fastapi_sdk.storage", "AsyncMinIOClient", AsyncS3Client),
            (
                "tempest_fastapi_sdk.storage",
                "BucketRoutedMinIOClient",
                BucketRoutedS3Client,
            ),
            (
                "tempest_fastapi_sdk.storage.bucket_router",
                "BucketRoutedMinIOClient",
                BucketRoutedS3Client,
            ),
            ("tempest_fastapi_sdk.utils", "MinIOUploadStorage", S3UploadStorage),
            (
                "tempest_fastapi_sdk.utils.storage_backends",
                "MinIOUploadStorage",
                S3UploadStorage,
            ),
        ],
    )
    def test_the_old_name_warns_and_is_the_same_object(
        self, module_name: str, old: str, new: object
    ) -> None:
        module = importlib.import_module(module_name)
        _forget(module, old)
        try:
            with pytest.warns(TempestDeprecationWarning, match=r"removed in 1\.10\.0"):
                value = getattr(module, old)
        finally:
            _forget(module, old)
        assert value is new

    def test_an_unknown_name_still_raises(self) -> None:
        storage = importlib.import_module("tempest_fastapi_sdk.storage")
        with pytest.raises(AttributeError):
            storage.NoSuchClient  # noqa: B018


class TestMinioClientModule:
    def test_importing_the_old_module_warns_and_re_exports(self) -> None:
        sys.modules.pop("tempest_fastapi_sdk.storage.minio_client", None)
        storage = importlib.import_module("tempest_fastapi_sdk.storage")
        _forget(storage, "minio_client")
        try:
            with pytest.warns(
                TempestDeprecationWarning,
                match=r"storage\.minio_client is deprecated since 1\.0\.0",
            ):
                legacy = importlib.import_module(
                    "tempest_fastapi_sdk.storage.minio_client"
                )
        finally:
            sys.modules.pop("tempest_fastapi_sdk.storage.minio_client", None)
            _forget(storage, "minio_client")
        assert legacy.AsyncMinIOClient is AsyncS3Client
        assert legacy.ObjectStat is s3_module.ObjectStat
        assert legacy.PutObjectItem is s3_module.PutObjectItem
        assert legacy.ObjectDeleteError is s3_module.ObjectDeleteError


class TestRenamedMembers:
    def test_minio_kwargs_warns_and_equals_storage_kwargs(self) -> None:
        settings = StorageSettings(_env_file=None)
        with pytest.warns(TempestDeprecationWarning, match="storage_kwargs"):
            legacy = settings.minio_kwargs()
        assert legacy == settings.storage_kwargs()

    def test_the_minio_keyword_of_artifact_registry_maps_to_s3(self) -> None:
        client = object()
        with pytest.warns(TempestDeprecationWarning, match="pass 's3' instead"):
            registry: ArtifactRegistry[object] = ArtifactRegistry(  # type: ignore[type-var]
                object(),  # type: ignore[arg-type]
                minio=client,  # type: ignore[call-arg]
            )
        assert registry.s3 is client

    def test_the_minio_attribute_reads_and_writes_s3(self) -> None:
        registry: ArtifactRegistry[object] = ArtifactRegistry(object())  # type: ignore[type-var, arg-type]
        client = object()
        with pytest.warns(TempestDeprecationWarning, match="ArtifactRegistry.s3"):
            registry.minio = client  # type: ignore[assignment]
        assert registry.s3 is client
        with pytest.warns(TempestDeprecationWarning, match="ArtifactRegistry.s3"):
            assert registry.minio is client

    def test_the_new_names_do_not_warn(self) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            ArtifactRegistry(object(), s3=None)  # type: ignore[type-var, arg-type]
            StorageSettings(_env_file=None).storage_kwargs()
