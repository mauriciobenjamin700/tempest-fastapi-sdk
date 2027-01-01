"""``tempest storage check --visibility`` and ``--expect-*`` (#1329)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.main import app
from tests.storage._anonymous_store import AnonymousStore, serve

runner = CliRunner()

SETTINGS_SOURCE: str = """
from tempest_fastapi_sdk.settings import ServerSettings, StorageSettings


class Settings(ServerSettings, StorageSettings):
    pass


settings = Settings()
"""
"""Body of the scratch project's ``src/core/settings.py``."""


@pytest.fixture
def store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolated_project_imports: None,
) -> Iterator[AnonymousStore]:
    """Stand inside a project with a private and a public bucket.

    Args:
        tmp_path (Path): Project root.
        monkeypatch (pytest.MonkeyPatch): Environment patcher.
        isolated_project_imports (None): Shared CLI isolation fixture.

    Yields:
        AnonymousStore: The store the CLI's client is replaced with.
    """
    core = tmp_path / "src" / "core"
    core.mkdir(parents=True)
    (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
    (core / "__init__.py").write_text("", encoding="utf-8")
    (core / "settings.py").write_text(SETTINGS_SOURCE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STORAGE_DEFAULT_BUCKET", "documents")
    monkeypatch.setenv("STORAGE_PUBLIC_BUCKETS", '["images"]')
    with serve(AnonymousStore(readable=["images"])) as running:

        class Client:
            """Hands the CLI the running store."""

            def __init__(self, **kwargs: Any) -> None:
                """Apply the declared public buckets to the store."""
                running.public_buckets = frozenset(kwargs["public_buckets"])

            async def __aenter__(self) -> AnonymousStore:
                """Return the store."""
                return running

            async def __aexit__(self, *_: object) -> None:
                """Close nothing."""

        monkeypatch.setattr("tempest_fastapi_sdk.storage.AsyncS3Client", Client)
        yield running


def check(*options: str) -> tuple[int, str]:
    """Run ``tempest storage check``.

    Args:
        *options (str): Extra arguments.

    Returns:
        tuple[int, str]: Exit code, and stdout with stderr.
    """
    result = runner.invoke(app, ["storage", "check", *options])
    return result.exit_code, result.stdout + result.stderr


def test_every_bucket_as_declared(store: AnonymousStore) -> None:
    code, output = check("--visibility")
    assert code == 0, output
    assert "'documents'" in output and "'images'" in output


def test_exposed_private_bucket_exits_one(store: AnonymousStore) -> None:
    store.readable.add("documents")
    code, output = check("--visibility")
    assert code == 1
    assert "error: bucket 'documents' (declared private): unsigned GET -> 200" in output
    assert store.leftovers() == []


def test_denied_public_bucket_exits_one(store: AnonymousStore) -> None:
    store.readable.clear()
    code, output = check("--visibility", "--bucket", "images")
    assert code == 1
    assert "'images'" in output and "403" in output
    assert "'documents'" not in output


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["--expect-private"], 0),
        (["--expect-public"], 1),
        (["--expect-public", "--bucket", "images"], 0),
        (["--expect-private", "--bucket", "images"], 1),
    ],
)
def test_expectation_overrides_the_settings(
    store: AnonymousStore, options: list[str], expected: int
) -> None:
    """One bucket is probed: the one named, or the default."""
    code, output = check(*options)
    assert code == expected, output
    assert len(store.requests) == 1


def test_without_the_flags_nothing_is_written(
    store: AnonymousStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def list_buckets() -> list[str]:
        return ["documents"]

    monkeypatch.setattr(store, "list_buckets", list_buckets, raising=False)
    store._bucket("documents")
    code, output = check()
    assert code == 0, output
    assert store.calls == ["bucket_exists"]
