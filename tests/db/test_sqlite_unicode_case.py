"""SQLite folds accents in case-insensitive filters, as PostgreSQL does (#945).

SQLite's built-in ``lower()`` knows only ``A``-``Z``, and SQLAlchemy
compiles ``ilike`` on SQLite to ``lower(col) LIKE lower(?)``. Measured
against ``postgres:17-alpine`` with rows ``Café`` / ``CAFÉ`` / ``Ação``:
the expected column below is what PostgreSQL returned, and what SQLite
returns once :func:`~tempest_fastapi_sdk.db.enable_sqlite_unicode_case` is
registered on every connection.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import String, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.testing import create_test_engine


class AccentProbe(BaseModel):
    """A row with only a name, the column the shortcut filter reads."""

    __tablename__ = "unicode_case_probe"

    name: Mapped[str] = mapped_column(String(32))


@pytest.fixture
async def repo(session: AsyncSession) -> BaseRepository[AccentProbe]:
    """Return a repository holding ``Café``, ``CAFÉ`` and ``Ação``.

    Args:
        session (AsyncSession): The suite's session.

    Returns:
        BaseRepository[AccentProbe]: The repository under test.
    """
    repository: BaseRepository[AccentProbe] = BaseRepository(
        session,
        model=AccentProbe,
    )
    for name in ("Café", "CAFÉ", "Ação"):
        await repository.add(AccentProbe(name=name))
    return repository


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"name__icontains": "CAFÉ"}, ["CAFÉ", "Café"]),
        ({"name__icontains": "café"}, ["CAFÉ", "Café"]),
        ({"name": "AÇÃO"}, ["Ação"]),
        ({"name__iexact": "CAFÉ"}, ["CAFÉ", "Café"]),
        ({"name__ilike": "%ÇÃ%"}, ["Ação"]),
        ({"name__startswith": "AÇ"}, ["Ação"]),
        ({"name__endswith": "fé"}, ["CAFÉ", "Café"]),
        ({"name__contains": "çã"}, ["Ação"]),
    ],
)
async def test_contract_matches_postgres(
    repo: BaseRepository[AccentProbe],
    filters: dict[str, Any],
    expected: list[str],
) -> None:
    rows = await repo.list(filters=filters)

    assert sorted(row.name for row in rows) == expected


async def test_plain_like_keeps_sqlite_ascii_folding(
    repo: BaseRepository[AccentProbe],
) -> None:
    """``like`` does not call ``lower``: only ASCII letters fold.

    PostgreSQL's ``LIKE`` is case-sensitive and answers ``['CAFÉ']`` for
    ``CAF%`` and ``[]`` for ``café`` — the doc already calls plain
    ``like`` backend-defined.
    """
    assert sorted(
        row.name for row in await repo.list(filters={"name__like": "CAF%"})
    ) == ["CAFÉ", "Café"]
    assert [row.name for row in await repo.list(filters={"name__like": "CAFé"})] == [
        "Café",
    ]


async def test_lower_and_upper_fold_unicode_and_keep_null(
    session: AsyncSession,
) -> None:
    folded = (
        await session.execute(
            select(func.lower("ÇÃO É"), func.upper("ção é"), func.lower(None)),
        )
    ).one()

    assert tuple(folded) == ("ção é", "ÇÃO É", None)


async def test_test_engine_gets_it_too() -> None:
    engine = create_test_engine()
    try:
        async with engine.connect() as connection:
            value = (await connection.execute(text("select lower('ÁÉ')"))).scalar()
    finally:
        await engine.dispose()

    assert value == "áé"


async def test_file_database_gets_it_on_every_connection(tmp_path: Any) -> None:
    manager = AsyncDatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'case.db'}")
    await manager.connect()
    try:
        for _ in range(2):
            async with manager.engine.connect() as connection:
                value = (
                    await connection.execute(text("select upper('ação')"))
                ).scalar()
                assert value == "AÇÃO"
    finally:
        await manager.disconnect()
