"""The bucket visibility probe, its startup gate and its readiness check (#1329)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tempest_fastapi_sdk.exceptions import StorageException
from tempest_fastapi_sdk.settings import EnvironmentSettings, StorageSettings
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
