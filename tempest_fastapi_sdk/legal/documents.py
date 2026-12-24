"""Read versioned legal documents from ``<root>/<kind>/v<N>.md``.

Each file starts with a header and the text follows::

    ---
    published_at: 2026-12-01T00:00:00-03:00
    ---
    # Terms of use

The version in force is the highest ``N``. Publishing a new one is adding a
file, with no migration. Every file is read when the object is built, so a
missing folder or a broken header stops the boot instead of a request.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Iterable
from datetime import datetime
from enum import Enum
from hashlib import sha256
from pathlib import Path
from typing import Final, Protocol

from pydantic import ValidationError

from tempest_fastapi_sdk.exceptions.legal import LegalDocumentNotFoundException
from tempest_fastapi_sdk.legal.models import KIND_MAX_LENGTH, VERSION_MAX
from tempest_fastapi_sdk.legal.schemas import LegalDocumentSchema

logger = logging.getLogger("tempest_fastapi_sdk.legal")

_KIND: Final[re.Pattern[str]] = re.compile(r"[a-z0-9][a-z0-9_-]*")
_VERSION_FILE: Final[re.Pattern[str]] = re.compile(r"v([1-9][0-9]*)\.md")
_ALMOST_VERSION_FILE: Final[re.Pattern[str]] = re.compile(r"v\d+\.\w+", re.IGNORECASE)
_HEADER: Final[re.Pattern[str]] = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)


class LegalDocumentStore(Protocol):
    """Shares the version in force between replicas.

    ``redis.asyncio.Redis`` satisfies it as is.
    """

    def get(self, key: str, /) -> Awaitable[str | bytes | None]:
        """Read a value.

        Args:
            key (str): The key.

        Returns:
            Awaitable[str | bytes | None]: The value, or ``None``.
        """
        ...

    def set(self, key: str, value: str, /) -> Awaitable[object]:
        """Write a value.

        Args:
            key (str): The key.
            value (str): The value.

        Returns:
            Awaitable[object]: Ignored.
        """
        ...


def legal_kind_name(kind: str | Enum) -> str:
    """Return the text of a document type.

    Args:
        kind (str | Enum): The type, as text or as an enum member.

    Returns:
        str: The member's value, or the text itself.
    """
    return str(kind.value) if isinstance(kind, Enum) else kind


def _read(path: Path, kind: str, version: int) -> LegalDocumentSchema:
    """Read and check one version file.

    Line endings are normalized first, so the digest does not depend on the
    machine that checked the file out.

    Args:
        path (Path): The file.
        kind (str): Document type.
        version (int): Version number.

    Returns:
        LegalDocumentSchema: The document.

    Raises:
        ValueError: When the header is missing or has no timezone-aware
            ``published_at``, or the text is empty.
    """
    match = _HEADER.match(path.read_text(encoding="utf-8-sig"))
    if match is None:
        raise ValueError(f"{path}: must start with a '---' header block")
    lines = (line.partition(":") for line in match.group(1).splitlines())
    fields = {name.strip(): value.strip() for name, colon, value in lines if colon}
    try:
        published_at = datetime.fromisoformat(
            fields.get("published_at", "").strip("\"'")
        )
    except ValueError as error:
        raise ValueError(f"{path}: published_at must be ISO 8601") from error
    if published_at.tzinfo is None:
        raise ValueError(f"{path}: published_at must carry a timezone")
    content = match.group(2).strip("\n")
    if not content.strip():
        raise ValueError(f"{path}: the document is empty")
    return LegalDocumentSchema(
        kind=kind,
        version=version,
        published_at=published_at,
        content=content,
        content_sha256=sha256(content.encode()).hexdigest(),
    )


class LegalDocuments:
    """The documents of a service, kept in memory.

    Attributes:
        root (Path): Folder with one subfolder per type.
        kinds (tuple[str, ...]): The types, in the order given.
    """

    def __init__(
        self,
        root: str | Path,
        kinds: Iterable[str | Enum],
        *,
        store: LegalDocumentStore | None = None,
        key_prefix: str = "legal",
    ) -> None:
        """Read every version of every type.

        Args:
            root (str | Path): Folder with one subfolder per type.
            kinds (Iterable[str | Enum]): The types, or an enum class.
            store (LegalDocumentStore | None): Shared store. During a
                rolling deploy it makes every replica answer the newest
                version one of them published. ``None`` keeps the documents
                in this process only.
            key_prefix (str): Prefix of the store's keys.

        Raises:
            ValueError: When there is no type, a type has a name that is not
                lower-case letters, digits, ``-`` and ``_``, or its folder
                or a file in it is not valid.
        """
        self.root: Path = Path(root)
        self.kinds: tuple[str, ...] = tuple(legal_kind_name(kind) for kind in kinds)
        if not self.kinds:
            raise ValueError("at least one legal document type is required")
        for kind in self.kinds:
            if _KIND.fullmatch(kind) is None or len(kind) > KIND_MAX_LENGTH:
                raise ValueError(f"invalid legal document type {kind!r}")
        self._store: LegalDocumentStore | None = store
        self._key_prefix: str = key_prefix
        self._documents: dict[str, dict[int, LegalDocumentSchema]] = {}
        self.reload()

    def reload(self) -> None:
        """Read the files again, keeping the old ones if any is broken.

        For documents on a mounted volume. When they ship with the image,
        the deploy already restarts the process.

        Raises:
            ValueError: When a folder or a file is not valid.
        """
        self._documents = {kind: self._read_kind(kind) for kind in self.kinds}

    def _read_kind(self, kind: str) -> dict[int, LegalDocumentSchema]:
        """Read every version of one type.

        Args:
            kind (str): Document type.

        Returns:
            dict[int, LegalDocumentSchema]: The versions, by number.

        Raises:
            ValueError: When the folder is missing or has no version, a
                number is above :data:`VERSION_MAX`, or a file is named
                almost like a version (``V2.md``, ``v02.md``), which would
                otherwise be ignored and never published.
        """
        folder = self.root / kind
        if not folder.is_dir():
            raise ValueError(f"legal document folder {folder} does not exist")
        versions: dict[int, LegalDocumentSchema] = {}
        for path in sorted(folder.iterdir()):
            match = _VERSION_FILE.fullmatch(path.name)
            if match is not None:
                number = int(match.group(1))
                if number > VERSION_MAX:
                    raise ValueError(f"{path}: the highest version is {VERSION_MAX}")
                versions[number] = _read(path, kind, number)
            elif _ALMOST_VERSION_FILE.fullmatch(path.name) is not None:
                raise ValueError(f"{path}: name it v<N>.md, without leading zeros")
        if not versions:
            raise ValueError(f"legal document folder {folder} has no v<N>.md")
        return versions

    def get(self, kind: str | Enum, version: int) -> LegalDocumentSchema:
        """Return one version from this process's files.

        Args:
            kind (str | Enum): Document type.
            version (int): Version number.

        Returns:
            LegalDocumentSchema: The document.

        Raises:
            LegalDocumentNotFoundException: When there is no such type or
                version.
        """
        found = self._documents.get(legal_kind_name(kind), {}).get(version)
        if found is None:
            raise LegalDocumentNotFoundException()
        return found

    async def current(self, kind: str | Enum) -> LegalDocumentSchema:
        """Return the version in force.

        The newest between this process's files and the store. A store that
        fails is logged and the files answer.

        Args:
            kind (str | Enum): Document type.

        Returns:
            LegalDocumentSchema: The document.

        Raises:
            LegalDocumentNotFoundException: When there is no such type.
        """
        name = legal_kind_name(kind)
        versions = self._documents.get(name)
        if versions is None:
            raise LegalDocumentNotFoundException()
        local = versions[max(versions)]
        shared = await self._shared(name)
        if shared is not None and shared.version > local.version:
            return shared
        return local

    async def warm_up(self) -> None:
        """Publish this process's versions to the store. Call on startup.

        Never replaces a newer version, so an old replica that restarts in
        the middle of a deploy does not bring the old text back. Without a
        store it does nothing, and a store that fails is only logged.
        """
        if self._store is None:
            return
        for kind, versions in self._documents.items():
            local = versions[max(versions)]
            shared = await self._shared(kind)
            if shared is not None and shared.version > local.version:
                continue
            try:
                await self._store.set(self._key(kind), local.model_dump_json())
            except Exception:
                logger.exception("Legal document %s was not shared", kind)

    def _key(self, kind: str) -> str:
        """Return the store key of a type.

        Args:
            kind (str): Document type.

        Returns:
            str: The key.
        """
        return f"{self._key_prefix}:{kind}"

    async def _shared(self, kind: str) -> LegalDocumentSchema | None:
        """Read the store's version of a type.

        Args:
            kind (str): Document type.

        Returns:
            LegalDocumentSchema | None: The document, or ``None`` when there
            is no store, no value, or the value cannot be used.
        """
        if self._store is None:
            return None
        try:
            raw = await self._store.get(self._key(kind))
            return None if raw is None else LegalDocumentSchema.model_validate_json(raw)
        except ValidationError:
            logger.warning("Shared legal document %s is not readable", kind)
        except Exception:
            logger.exception("Shared legal document %s was not read", kind)
        return None


__all__: list[str] = ["LegalDocumentStore", "LegalDocuments", "legal_kind_name"]
