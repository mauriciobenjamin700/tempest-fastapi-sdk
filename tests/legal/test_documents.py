"""Version files, their digest, and the optional shared store."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path

import pytest
from fakeredis import FakeAsyncRedis

from tempest_fastapi_sdk.exceptions import LegalDocumentNotFoundException
from tempest_fastapi_sdk.legal import LegalDocuments

Publish = Callable[..., Path]


class KindEnum(StrEnum):
    """Document types as a project declares them."""

    TERMS = "terms"
    PRIVACY = "privacy"


class TestFiles:
    async def test_the_highest_number_is_in_force(self, publish: Publish) -> None:
        """Compared as a number: ``v10`` comes after ``v9``."""
        for version in (1, 9):
            publish("terms", version, f"# Termos {version}")
        root = publish("terms", 2, "# Termos 2")
        (root / "terms" / "v10.md").write_text(
            "---\npublished_at: 2026-12-10T00:00:00Z\n---\n# Termos 10\n",
            encoding="utf-8",
        )
        documents = LegalDocuments(root, ["terms"])

        current = await documents.current("terms")

        assert (current.version, current.content) == (10, "# Termos 10")
        assert current.published_at == datetime(2026, 12, 10, tzinfo=UTC)
        assert documents.get("terms", 9).content == "# Termos 9"

    async def test_the_digest_is_of_the_text_served(self, publish: Publish) -> None:
        """Anybody can recompute it, and a Windows checkout does not change it."""
        root = publish("terms", 1, "# Política\n\nTexto")
        unix = await LegalDocuments(root, ["terms"]).current("terms")
        path = root / "terms" / "v1.md"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        windows = await LegalDocuments(root, ["terms"]).current("terms")

        assert unix.content_sha256 == sha256(unix.content.encode()).hexdigest()
        assert windows == unix

    async def test_types_come_from_an_enum(self, publish: Publish) -> None:
        """The class itself, and its members, are accepted."""
        publish("terms", 1, "a")
        documents = LegalDocuments(publish("privacy", 1, "b"), KindEnum)

        assert documents.kinds == ("terms", "privacy")
        assert (await documents.current(KindEnum.PRIVACY)).content == "b"

    async def test_unknown_type_never_reaches_the_disk(self, publish: Publish) -> None:
        """Only declared types answer, a path included."""
        documents = LegalDocuments(publish("terms", 1, "a"), ["terms"])
        for kind in ("cookies", "../terms", ""):
            with pytest.raises(LegalDocumentNotFoundException):
                await documents.current(kind)
        with pytest.raises(LegalDocumentNotFoundException):
            documents.get("terms", 7)

    @pytest.mark.parametrize(
        ("name", "text", "message"),
        [
            ("v1.md", "# no header", "header"),
            ("v1.md", "---\ntitle: x\n---\ntext", "ISO 8601"),
            ("v1.md", "---\npublished_at: 2026-12-01T00:00:00\n---\nx", "timezone"),
            ("v1.md", "---\npublished_at: 2026-12-01T00:00:00Z\n---\n\n", "empty"),
            ("v01.md", "x", "leading zeros"),
            ("V2.md", "x", "leading zeros"),
            ("README.md", "x", "no v<N>.md"),
        ],
    )
    def test_a_broken_file_stops_the_boot(
        self, tmp_path: Path, name: str, text: str, message: str
    ) -> None:
        """Including one that would be silently ignored."""
        (tmp_path / "terms").mkdir()
        (tmp_path / "terms" / name).write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            LegalDocuments(tmp_path, ["terms"])

    @pytest.mark.parametrize("kinds", [[], ["../etc"], ["Terms"], ["missing"]])
    def test_bad_declarations(self, tmp_path: Path, kinds: list[str]) -> None:
        """No type, an unsafe name, and a type without a folder."""
        with pytest.raises(ValueError, match="legal document"):
            LegalDocuments(tmp_path, kinds)

    def test_a_version_the_column_cannot_hold(self, publish: Publish) -> None:
        """It would be served, and then every acceptance would fail."""
        root = publish("terms", 1, "x")
        highest = (root / "terms" / "v1.md").rename(root / "terms/v2147483647.md")
        LegalDocuments(root, ["terms"])

        highest.rename(root / "terms" / "v2147483648.md")
        with pytest.raises(ValueError, match="2147483647"):
            LegalDocuments(root, ["terms"])

    async def test_reload_keeps_the_old_text_when_a_file_is_broken(
        self, publish: Publish
    ) -> None:
        """A bad edit on a mounted volume does not take the terms down."""
        root = publish("terms", 1, "one")
        documents = LegalDocuments(root, ["terms"])
        broken = root / "terms" / "v2.md"
        broken.write_text("oops", encoding="utf-8")
        with pytest.raises(ValueError, match="header"):
            documents.reload()
        assert (await documents.current("terms")).version == 1

        broken.unlink()
        publish("terms", 2, "two")
        documents.reload()
        assert (await documents.current("terms")).version == 2


class TestStore:
    async def test_replicas_agree_during_a_deploy(
        self, publish: Publish, tmp_path: Path
    ) -> None:
        """The old replica serves the version the new one published."""
        store = FakeAsyncRedis()
        old = LegalDocuments(publish("terms", 1, "one"), ["terms"], store=store)
        await old.warm_up()
        new = LegalDocuments(publish("terms", 2, "two"), ["terms"], store=store)
        await new.warm_up()

        assert (await old.current("terms")).content == "two"

        await old.warm_up()
        assert (await old.current("terms")).version == 2

    async def test_a_store_that_fails_falls_back_to_the_file(
        self, publish: Publish, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Down, or holding something else under the key."""

        class Down:
            """A store nobody can reach."""

            async def get(self, key: str, /) -> str | None:
                """Fail.

                Args:
                    key (str): Ignored.

                Raises:
                    ConnectionError: Always.
                """
                raise ConnectionError("redis down")

            async def set(self, key: str, value: str, /) -> None:
                """Fail.

                Args:
                    key (str): Ignored.
                    value (str): Ignored.

                Raises:
                    ConnectionError: Always.
                """
                raise ConnectionError("redis down")

        root = publish("terms", 1, "one")
        down = LegalDocuments(root, ["terms"], store=Down())
        await down.warm_up()
        assert (await down.current("terms")).content == "one"
        assert "was not read" in caplog.text

        store = FakeAsyncRedis()
        await store.set("legal:terms", "not a document")
        garbage = LegalDocuments(root, ["terms"], store=store)
        assert (await garbage.current("terms")).content == "one"
        await garbage.warm_up()
        assert b'"version":1' in (await store.get("legal:terms") or b"")
