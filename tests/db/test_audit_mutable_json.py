"""The audit trail of a JSON column that is changed in place.

``snapshot_model`` used to hand back the row's own list or dict, so the
"before" followed the change and ``update_audited`` stored no difference.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import JSON, String, select
from sqlalchemy.ext.mutable import MutableDict, MutableList
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.db import BaseAuditLogModel, snapshot_model


class MutableDocument(BaseModel):
    """A row with every shape of JSON column."""

    __tablename__ = "audit_mutable_document"

    name: Mapped[str] = mapped_column(String(32))
    tags: Mapped[list[str]] = mapped_column(MutableList.as_mutable(JSON))
    meta: Mapped[dict[str, object]] = mapped_column(MutableDict.as_mutable(JSON))
    plain: Mapped[dict[str, list[int]]] = mapped_column(JSON)


class MutableDocumentAudit(BaseAuditLogModel):
    """Its audit table."""

    __tablename__ = "audit_mutable_document_audit"


def _document() -> MutableDocument:
    """Build a row.

    Returns:
        MutableDocument: Not added to any session.
    """
    return MutableDocument(
        name="a", tags=["x"], meta={"deep": {"n": [1]}}, plain={"k": [1]}
    )


@pytest.fixture
async def repository() -> AsyncIterator[BaseRepository[MutableDocument]]:
    """Yield an audited repository over an empty database.

    Yields:
        BaseRepository[MutableDocument]: The repository.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        yield BaseRepository(
            session, model=MutableDocument, audit_model=MutableDocumentAudit
        )
    await db.disconnect()


async def _last_changes(
    repository: BaseRepository[MutableDocument],
) -> dict[str, object]:
    """Read back the newest audit entry.

    Args:
        repository (BaseRepository[MutableDocument]): The repository.

    Returns:
        dict[str, object]: Its ``changes``, from the database.
    """
    repository.session.expire_all()
    entries = await repository.session.scalars(
        select(MutableDocumentAudit).order_by(MutableDocumentAudit.created_at)
    )
    return dict(entries.all()[-1].changes)


async def test_update_audited_records_an_in_place_change(
    repository: BaseRepository[MutableDocument],
) -> None:
    """The entry has the old and the new value, at any depth."""
    row = await repository.add(_document())
    before = repository.snapshot(row)
    row.tags.append("y")
    row.meta["extra"] = True
    await repository.update_audited(row, before=before)
    changes = await _last_changes(repository)
    assert changes["tags"] == {"before": ["x"], "after": ["x", "y"]}
    assert changes["meta"] == {
        "before": {"deep": {"n": [1]}},
        "after": {"deep": {"n": [1]}, "extra": True},
    }
    assert "plain" not in changes


async def test_a_change_the_database_does_not_get_is_not_recorded(
    repository: BaseRepository[MutableDocument],
) -> None:
    """A plain ``JSON`` column does not track changes; the entry agrees with it."""
    row = await repository.add(_document())
    before = repository.snapshot(row)
    row.name = "b"
    row.plain["k"].append(2)
    await repository.update_audited(row, before=before)
    changes = await _last_changes(repository)
    assert changes["name"] == {"before": "a", "after": "b"}
    stored = await repository.first({"name": "b"})
    assert stored is not None
    assert stored.plain == {"k": [1]}
    assert "plain" not in changes


def test_the_snapshot_shares_nothing_with_the_row() -> None:
    """Nested values are copied, into plain JSON types."""
    row = _document()
    before = snapshot_model(row)
    assert type(before["tags"]) is list
    assert type(before["meta"]) is dict
    row.tags.append("y")
    row.meta["deep"]["n"].append(2)  # type: ignore[index]
    row.plain["k"].append(2)
    assert before["tags"] == ["x"]
    assert before["meta"] == {"deep": {"n": [1]}}
    assert before["plain"] == {"k": [1]}
    json.dumps({key: before[key] for key in ("tags", "meta", "plain")})


async def test_create_and_delete_entries_store_plain_json(
    repository: BaseRepository[MutableDocument],
) -> None:
    """Both snapshots come back as the row was, and the entry is detached."""
    row = _document()
    entry = MutableDocumentAudit.for_create(row)
    row.tags.append("later")
    assert entry.changes["after"]["tags"] == ["x"]
    row = await repository.add_audited(_document())
    row_id = row.id
    created = (await _last_changes(repository))["after"]
    assert isinstance(created, dict)
    assert (created["tags"], created["meta"]) == (["x"], {"deep": {"n": [1]}})
    row = await repository.get_by_id(row_id)
    await repository.delete_audited(row)
    removed = (await _last_changes(repository))["before"]
    assert isinstance(removed, dict)
    assert (removed["tags"], removed["plain"]) == (["x"], {"k": [1]})
