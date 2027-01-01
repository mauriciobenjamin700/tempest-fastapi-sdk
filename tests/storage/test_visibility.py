"""The bucket visibility probe, its startup gate and its readiness check (#1329)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tempest_fastapi_sdk.exceptions import StorageException
from tempest_fastapi_sdk.settings import (
    BackupSettings,
    EnvironmentSettings,
    StorageSettings,
)
from tempest_fastapi_sdk.storage import (
    AsyncS3Client,
    BucketVisibilityOutcomeEnum,
    LocalObjectStorageClient,
    StorageVisibilityError,
    make_bucket_visibility_check,
    verify_bucket_visibility,
)
from tests.storage._anonymous_store import AnonymousStore, serve


class Settings(EnvironmentSettings, StorageSettings):
    """Storage settings of an app that knows its environment."""


def make_settings(env: str, **values: Any) -> Settings:
    """Build settings that pass the production guard.

    Args:
        env (str): ``ENV``.
        **values (Any): Fields to override.

    Returns:
        Settings: The settings.
    """
    fields: dict[str, Any] = {
        "ENV": env,
        "STORAGE_ENDPOINT": "s3.example.com",
        "STORAGE_ACCESS_KEY": "key",
        "STORAGE_SECRET_KEY": "secret",
        "STORAGE_SECURE": True,
        "STORAGE_DEFAULT_BUCKET": "documents",
        "STORAGE_PUBLIC_BUCKETS": ["images"],
        "STORAGE_VERIFY_VISIBILITY": True,
        **values,
    }
    return Settings(_env_file=None, **fields)


@pytest.fixture
def store() -> Iterator[AnonymousStore]:
    """Serve a private ``documents`` and a public ``images``, both correct.

    Yields:
        AnonymousStore: The store.
    """
    with serve(AnonymousStore(public_buckets=["images"], readable=["images"])) as it:
        yield it


class TestProbe:
    async def test_buckets_that_answer_as_declared(self, store: AnonymousStore) -> None:
        reports = await verify_bucket_visibility(store)
        assert [(r.bucket, r.public, r.status_code, r.ok) for r in reports] == [
            ("documents", False, 403, True),
            ("images", True, 200, True),
        ]
        assert sorted(bucket for bucket, _ in store.written) == ["documents", "images"]
        assert store.leftovers() == []

    async def test_the_get_carries_no_signature(self, store: AnonymousStore) -> None:
        await verify_bucket_visibility(store)
        assert len(store.requests) == 2
        assert not any("?" in target for target in store.requests)
        assert store.authorized == []

    async def test_private_bucket_open_to_anyone(self, store: AnonymousStore) -> None:
        store.readable.add("documents")
        (report,) = await verify_bucket_visibility(store, ["documents"])
        assert report.outcome is BucketVisibilityOutcomeEnum.EXPOSED
        assert "'documents'" in str(report) and "200" in str(report)
        assert store.leftovers() == []

    async def test_public_bucket_that_denies(self, store: AnonymousStore) -> None:
        store.readable.clear()
        (report,) = await verify_bucket_visibility(store, ["images"])
        assert report.outcome is BucketVisibilityOutcomeEnum.UNREADABLE
        assert report.status_code == 403
        assert store.leftovers() == []

    @pytest.mark.parametrize("bucket", ["documents", "images"])
    @pytest.mark.parametrize("reply", [(200, b"<html>"), (404, b""), (502, b"")])
    async def test_an_answer_that_proves_nothing(
        self, store: AnonymousStore, bucket: str, reply: tuple[int, bytes]
    ) -> None:
        """A catch-all page or a proxy error is neither open nor denied."""
        store.replies[bucket] = reply
        (report,) = await verify_bucket_visibility(store, [bucket])
        assert report.outcome is BucketVisibilityOutcomeEnum.UNVERIFIED
        assert report.status_code == reply[0]
        assert store.leftovers() == []

    async def test_unreachable_public_address(self, store: AnonymousStore) -> None:
        store.base_url = "http://127.0.0.1:1"
        (report,) = await verify_bucket_visibility(store, ["documents"], timeout=0.2)
        assert report.outcome is BucketVisibilityOutcomeEnum.UNVERIFIED
        assert report.status_code is None
        assert "the unsigned GET failed with Connect" in report.detail
        assert store.leftovers() == []

    async def test_one_refused_write_does_not_hide_the_other_bucket(
        self, store: AnonymousStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        put = store.put_object

        async def refuse_documents(key: str, data: bytes, *, bucket: str) -> str:
            if bucket == "documents":
                raise StorageException(s3_code="NoSuchBucket")
            return await put(key, data, bucket=bucket)

        monkeypatch.setattr(store, "put_object", refuse_documents)
        documents, images = await verify_bucket_visibility(store)
        assert documents.outcome is BucketVisibilityOutcomeEnum.UNVERIFIED
        assert "NoSuchBucket" in documents.detail
        assert images.ok

    async def test_a_probe_that_cannot_be_deleted_is_logged(
        self,
        store: AnonymousStore,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        async def refuse(key: str, *, bucket: str) -> None:
            raise StorageException(s3_code="AccessDenied")

        monkeypatch.setattr(store, "remove_object", refuse)
        (report,) = await verify_bucket_visibility(store, ["documents"])
        assert report.ok
        (left,) = store.leftovers()
        assert left.removeprefix("documents/") in caplog.text

    async def test_nothing_to_probe(self, tmp_path: Path) -> None:
        local = LocalObjectStorageClient(
            tmp_path, public_url="http://127.0.0.1:1", signing_secret="s"
        )
        disabled = AsyncS3Client("x:1", "a", "b", enabled=False)
        assert await verify_bucket_visibility(local) == []
        assert await verify_bucket_visibility(disabled) == []


class TestStartup:
    async def test_production_refuses_an_exposed_bucket(
        self, store: AnonymousStore
    ) -> None:
        store.readable.add("documents")
        with pytest.raises(StorageVisibilityError, match="'documents'") as caught:
            await make_settings("production").verify_storage_visibility(store)
        assert [r.bucket for r in caught.value.reports] == ["documents"]
        assert store.leftovers() == []

    async def test_development_only_logs_it(
        self, store: AnonymousStore, caplog: pytest.LogCaptureFixture
    ) -> None:
        store.readable.add("documents")
        await make_settings("development").verify_storage_visibility(store)
        assert [r.levelno for r in caplog.records] == [logging.ERROR]

    async def test_production_boots_with_an_unreadable_public_bucket(
        self, store: AnonymousStore, caplog: pytest.LogCaptureFixture
    ) -> None:
        store.readable.clear()
        settings = make_settings("production")
        reports = await settings.verify_storage_visibility(store)
        assert [r.ok for r in reports] == [True, False]
        assert "'images'" in caplog.text
        assert [r.levelno for r in caplog.records] == [logging.ERROR]

    async def test_production_boots_when_nothing_was_proved(
        self, store: AnonymousStore
    ) -> None:
        store.replies["documents"] = (502, b"")
        reports = await make_settings("production").verify_storage_visibility(
            store, buckets=["documents"]
        )
        assert [r.outcome for r in reports] == [BucketVisibilityOutcomeEnum.UNVERIFIED]

    async def test_off_by_default(self, store: AnonymousStore) -> None:
        store.readable.add("documents")
        settings = make_settings("production", STORAGE_VERIFY_VISIBILITY=False)
        assert await settings.verify_storage_visibility(store) == []
        assert store.calls == []
        default = StorageSettings.model_fields["STORAGE_VERIFY_VISIBILITY"].default
        assert default is False


class TestReadiness:
    async def test_reuses_the_answer_within_the_interval(
        self, store: AnonymousStore
    ) -> None:
        check = make_bucket_visibility_check(store)
        assert await check() is True
        store.readable.add("documents")
        assert await check() is True
        assert len(store.requests) == 2

    async def test_fails_while_exposed_and_recovers(
        self, store: AnonymousStore
    ) -> None:
        check = make_bucket_visibility_check(store, interval=0)
        store.readable.add("documents")
        assert await check() is False
        store.readable.discard("documents")
        assert await check() is True

    async def test_an_unreadable_public_bucket_stays_ready(
        self, store: AnonymousStore
    ) -> None:
        store.readable.clear()
        assert await make_bucket_visibility_check(store)() is True


class BackedUpSettings(EnvironmentSettings, BackupSettings, StorageSettings):
    """Settings of a service with one credential for every bucket."""


def single_credential(**values: Any) -> BackedUpSettings:
    """Build the settings of #1340: nothing but lists name the buckets.

    Args:
        **values (Any): Fields to override.

    Returns:
        BackedUpSettings: The settings.
    """
    fields: dict[str, Any] = {
        "ENV": "development",
        "STORAGE_PUBLIC_BUCKETS": ["images"],
        "STORAGE_VISIBILITY_BUCKETS": ["documents"],
        "STORAGE_VERIFY_VISIBILITY": True,
        "BACKUP_ENABLED": True,
        "BACKUP_BUCKET": "backups",
        **values,
    }
    return BackedUpSettings(_env_file=None, **fields)


def refuse_uploads(
    store: AnonymousStore, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    """Make writes to ``uploads`` fail with an S3 code.

    Args:
        store (AnonymousStore): The store.
        monkeypatch (pytest.MonkeyPatch): Patcher.
        code (str): The S3 code.
    """
    put = store.put_object

    async def refuse(key: str, data: bytes, *, bucket: str) -> str:
        if bucket == "uploads":
            raise StorageException(s3_code=code)
        return await put(key, data, bucket=bucket)

    monkeypatch.setattr(store, "put_object", refuse)


class TestBucketsOfTheSettings:
    """One credential serves every bucket, so no credential names them (#1340)."""

    @pytest.mark.parametrize("code", ["NoSuchBucket", "AccessDenied"])
    async def test_every_bucket_is_probed_and_an_unused_default_is_fine(
        self,
        store: AnonymousStore,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        code: str,
    ) -> None:
        refuse_uploads(store, monkeypatch, code)
        store.default_bucket = "uploads"
        reports = await single_credential().verify_storage_visibility(store)
        assert {r.bucket: str(r.outcome) for r in reports} == {
            "uploads": "unused",
            "images": "ok",
            "documents": "ok",
            "backups": "ok",
        }
        assert all(r.ok for r in reports)
        assert caplog.records == []

    async def test_another_failure_of_the_unused_default_is_reported(
        self, store: AnonymousStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refuse_uploads(store, monkeypatch, "InvalidAccessKeyId")
        reports = await single_credential().verify_storage_visibility(store)
        assert [r.bucket for r in reports if not r.ok] == ["uploads"]

    async def test_an_unused_default_that_exists_is_still_probed(
        self, store: AnonymousStore
    ) -> None:
        store.readable.add("uploads")
        reports = await single_credential().verify_storage_visibility(store)
        assert [r.bucket for r in reports if not r.ok] == ["uploads"]

    async def test_named_buckets_are_never_optional(
        self, store: AnonymousStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refuse_uploads(store, monkeypatch, "NoSuchBucket")
        settings = single_credential()
        (report,) = await settings.verify_storage_visibility(store, buckets=["uploads"])
        assert not report.ok
        for values in (
            {"STORAGE_DEFAULT_BUCKET": "uploads"},
            {"STORAGE_VISIBILITY_BUCKETS": ["uploads"]},
        ):
            assert (
                single_credential(**values).visibility_kwargs()["optional_buckets"]
                == []
            )

    def test_a_default_set_in_the_class_is_not_optional(self) -> None:
        class Mine(StorageSettings):
            STORAGE_DEFAULT_BUCKET: str = "mine"

        assert Mine(_env_file=None).visibility_kwargs()["optional_buckets"] == []

    async def test_an_exposed_backup_is_caught_even_when_listed_public(
        self, store: AnonymousStore
    ) -> None:
        store.readable.add("backups")
        settings = single_credential(STORAGE_PUBLIC_BUCKETS=["images", "backups"])
        reports = await settings.verify_storage_visibility(store)
        assert [str(r.outcome) for r in reports if r.bucket == "backups"] == ["exposed"]

    def test_the_backup_bucket_counts_only_while_backup_is_on(self) -> None:
        settings = single_credential(BACKUP_ENABLED=False)
        assert "backups" not in settings.visibility_kwargs()["buckets"]

    def test_an_empty_name_is_refused(self) -> None:
        with pytest.raises(ValueError, match="STORAGE_VISIBILITY_BUCKETS has an"):
            single_credential(STORAGE_VISIBILITY_BUCKETS=[" "])

    async def test_readiness_covers_the_same_buckets(
        self, store: AnonymousStore
    ) -> None:
        kwargs = single_credential().visibility_kwargs()
        check = make_bucket_visibility_check(store, interval=0, **kwargs)
        assert await check() is True
        store.readable.add("backups")
        assert await check() is False
