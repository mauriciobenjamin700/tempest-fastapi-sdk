"""Fixtures for the MinIO client tests: the fake ``minio.Minio`` patched in."""

from __future__ import annotations

from typing import Any

import pytest

from tempest_fastapi_sdk import (
    AsyncMinIOClient,
)
from tests.storage._minio_fakes import (
    PAYLOAD,
    _FakeMinio,
    _RecordingMinio,
)


@pytest.fixture
def fake_minio(monkeypatch: pytest.MonkeyPatch) -> _FakeMinio:
    """Patch ``minio.Minio`` so the client speaks to the fake."""
    fake = _FakeMinio()

    def _factory(*args: Any, **kwargs: Any) -> _FakeMinio:
        del args, kwargs
        return fake

    monkeypatch.setattr("minio.Minio", _factory)
    return fake


@pytest.fixture
def client(fake_minio: _FakeMinio) -> AsyncMinIOClient:
    """Build an ``AsyncMinIOClient`` backed by the fake."""
    del fake_minio
    return AsyncMinIOClient(
        endpoint="fake:9000",
        access_key="ak",
        secret_key="sk",
        default_bucket="uploads",
    )


@pytest.fixture
async def stored(client: AsyncMinIOClient, fake_minio: _FakeMinio) -> _FakeMinio:
    """Store a 100-byte ``video.mp4`` and reset the recorded reads."""
    await client.ensure_bucket()
    await client.put_object("video.mp4", PAYLOAD, content_type="video/mp4")
    fake_minio.get_calls.clear()
    return fake_minio


@pytest.fixture
def recording_minio(monkeypatch: pytest.MonkeyPatch) -> list[_RecordingMinio]:
    """Patch ``minio.Minio`` to record every constructed client."""
    built: list[_RecordingMinio] = []

    def _factory(endpoint: str, *args: Any, **kwargs: Any) -> _RecordingMinio:
        del args
        inst = _RecordingMinio(endpoint, secure=kwargs.get("secure", False))
        built.append(inst)
        return inst

    monkeypatch.setattr("minio.Minio", _factory)
    return built
