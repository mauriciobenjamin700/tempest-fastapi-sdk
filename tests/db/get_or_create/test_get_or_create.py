"""``BaseRepository.get_or_create``: atomic create-or-fetch by natural key (#1092)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tempest_fastapi_sdk import ConflictException
from tests.db.get_or_create.conftest import (
    FAVORITE_KEY,
    TENANT_A,
    TENANT_B,
    FavoriteModel,
    SharedCodeModel,
    TenantTagModel,
    favorites,
    shared_codes,
    tenant_tags,
)


@contextmanager
def captured_sql(engine: AsyncEngine) -> Iterator[list[str]]:
    """Record every statement the engine sends while the block runs.

    Args:
        engine (AsyncEngine): The engine to listen on.

    Yields:
        list[str]: The SQL strings, in order, filled as they run.
    """
    statements: list[str] = []

    def record(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        """Append the statement.

        Args:
            conn (object): The connection.
            cursor (object): The DBAPI cursor.
            statement (str): The SQL.
            parameters (object): Bound parameters.
            context (object): Execution context.
            executemany (bool): Whether it is an executemany.
        """
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def _count(maker: async_sessionmaker[AsyncSession], model: type[Any]) -> int:
    """Count the rows of ``model`` from a fresh session.

    Args:
        maker (async_sessionmaker[AsyncSession]): The factory.
        model (type[Any]): The mapped class.

    Returns:
        int: The row count.
    """
    async with maker() as check:
        return int(await check.scalar(select(func.count()).select_from(model)) or 0)


class TestCreateOrFetch:
    """New key creates, existing key returns the stored row untouched."""

    async def test_new_key_is_created(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """A key that does not exist is inserted and reported as created."""
        row, created = await favorites(session).get_or_create(
            {"user_ref": "u1", "route_ref": "r1", "label": "home"},
            conflict_columns=FAVORITE_KEY,
        )
        assert created is True
        assert row.id is not None
        assert row.label == "home"
        assert row.created_at is not None
        assert await _count(maker, FavoriteModel) == 1

    async def test_existing_key_returns_the_stored_row_without_update(
        self,
        engine: AsyncEngine,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """The second call reads the row: no UPDATE, ``updated_at`` unchanged."""
        async with maker() as first_session:
            first, _ = await favorites(first_session).get_or_create(
                {"user_ref": "u1", "route_ref": "r1", "label": "home"},
                conflict_columns=FAVORITE_KEY,
            )
            first_id = first.id
            first_updated_at = first.updated_at
        await asyncio.sleep(0.05)
        async with maker() as other_session:
            with captured_sql(engine) as statements:
                again, created = await favorites(other_session).get_or_create(
                    {"user_ref": "u1", "route_ref": "r1", "label": "work"},
                    conflict_columns=FAVORITE_KEY,
                )
            assert created is False
            assert again.id == first_id
            assert again.label == "home"
            assert again.updated_at == first_updated_at
        writes = [
            sql
            for sql in statements
            if sql.lstrip().upper().startswith("UPDATE") or "DO UPDATE" in sql.upper()
        ]
        assert writes == []
        assert any("DO NOTHING" in sql.upper() for sql in statements)
        async with maker() as check:
            stored = await check.get(FavoriteModel, first_id)
            assert stored is not None
            assert stored.updated_at == first_updated_at
            assert stored.label == "home"
        assert await _count(maker, FavoriteModel) == 1

    async def test_defaults_apply_only_on_create(
        self,
        session: AsyncSession,
    ) -> None:
        """``defaults`` fill the new row and leave an existing one alone."""
        repo = favorites(session)
        created_row, created = await repo.get_or_create(
            {"user_ref": "u1", "route_ref": "r1"},
            conflict_columns=FAVORITE_KEY,
            defaults={"label": "home", "nickname": "casa"},
        )
        assert created is True
        assert (created_row.label, created_row.nickname) == ("home", "casa")
        existing, created = await repo.get_or_create(
            {"user_ref": "u1", "route_ref": "r1"},
            conflict_columns=FAVORITE_KEY,
            defaults={"label": "work", "nickname": "trabalho"},
        )
        assert created is False
        assert (existing.label, existing.nickname) == ("home", "casa")

    async def test_attributes_read_after_commit_without_lazy_load(
        self,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """Both outcomes come back loaded under ``expire_on_commit=True``."""
        async with maker() as opened:
            repo = favorites(opened)
            row, _ = await repo.get_or_create(
                {"user_ref": "u1", "route_ref": "r1", "label": "home"},
                conflict_columns=FAVORITE_KEY,
            )
            assert row.label == "home"
            assert row.updated_at is not None
            again, _ = await repo.get_or_create(
                {"user_ref": "u1", "route_ref": "r1", "label": "home"},
                conflict_columns=FAVORITE_KEY,
            )
            assert again.nickname is None
            assert again.created_at is not None


class TestErrors:
    """What the method refuses, and the conflicts it does not resolve."""

    async def test_other_constraint_raises_conflict(
        self, session: AsyncSession
    ) -> None:
        """A NOT NULL violation is not the resolved conflict: 409 exception."""
        with pytest.raises(ConflictException):
            await favorites(session).get_or_create(
                {"user_ref": "u1", "route_ref": "r1"},
                conflict_columns=FAVORITE_KEY,
            )

    async def test_session_is_usable_after_a_conflict(
        self,
        session: AsyncSession,
    ) -> None:
        """The failed insert is rolled back, so the next call works."""
        repo = favorites(session)
        with pytest.raises(ConflictException):
            await repo.get_or_create(
                {"user_ref": "u1", "route_ref": "r1"},
                conflict_columns=FAVORITE_KEY,
            )
        _, created = await repo.get_or_create(
            {"user_ref": "u1", "route_ref": "r1", "label": "home"},
            conflict_columns=FAVORITE_KEY,
        )
        assert created is True

    @pytest.mark.parametrize(
        ("values", "columns", "defaults", "message"),
        [
            ({"user_ref": "u1"}, [], None, "at least one conflict column"),
            ({"user_ref": "u1"}, FAVORITE_KEY, None, "missing from values"),
            (
                {"user_ref": "u1", "route_ref": "r1", "label": "a"},
                FAVORITE_KEY,
                {"label": "b"},
                "both values and defaults",
            ),
        ],
    )
    async def test_invalid_arguments_are_rejected(
        self,
        session: AsyncSession,
        values: dict[str, object],
        columns: list[str],
        defaults: dict[str, object] | None,
        message: str,
    ) -> None:
        """Arguments that cannot identify the row raise before any SQL."""
        with pytest.raises(ValueError, match=message):
            await favorites(session).get_or_create(
                values,
                conflict_columns=columns,
                defaults=defaults,
            )


class TestTransaction:
    """``commit=False`` joins the caller's transaction."""

    async def test_commit_false_inside_transaction_commits_with_the_block(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """The row becomes durable when the block exits, not before."""
        repo = favorites(session)
        async with repo.transaction():
            row, created = await repo.get_or_create(
                {"user_ref": "u1", "route_ref": "r1", "label": "home"},
                conflict_columns=FAVORITE_KEY,
                commit=False,
            )
            assert created is True
            again, created_again = await repo.get_or_create(
                {"user_ref": "u1", "route_ref": "r1", "label": "home"},
                conflict_columns=FAVORITE_KEY,
                commit=False,
            )
            assert created_again is False
            assert again.id == row.id
        assert await _count(maker, FavoriteModel) == 1

    async def test_commit_false_rolls_back_with_the_block(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """An exception in the block discards the created row."""
        repo = favorites(session)
        with pytest.raises(RuntimeError):
            async with repo.transaction():
                await repo.get_or_create(
                    {"user_ref": "u1", "route_ref": "r1", "label": "home"},
                    conflict_columns=FAVORITE_KEY,
                    commit=False,
                )
                raise RuntimeError("abort")
        assert await _count(maker, FavoriteModel) == 0


class TestConcurrency:
    """Two sessions with the same key create one row and never fail."""

    async def test_second_session_waits_then_returns_the_first_row(
        self,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """Forced interleaving: B blocks on A's open insert, then reads it.

        Session A creates the row and holds its transaction open; B's
        call must still be pending; A commits; B finishes with
        ``created=False`` and A's row.
        """
        values = {"user_ref": "u1", "route_ref": "r1", "label": "home"}
        async with maker() as first_session, maker() as second_session:
            first = favorites(first_session, autocommit=False)
            second = favorites(second_session, autocommit=False)
            first_row, first_created = await first.get_or_create(
                values, conflict_columns=FAVORITE_KEY
            )
            first_id = first_row.id
            pending = asyncio.create_task(
                second.get_or_create(values, conflict_columns=FAVORITE_KEY),
            )
            await asyncio.sleep(0.3)
            assert not pending.done()
            await first.commit()
            second_row, second_created = await asyncio.wait_for(pending, timeout=10)
            assert second_row.id == first_id
            await second.commit()
        assert (first_created, second_created) == (True, False)
        assert await _count(maker, FavoriteModel) == 1

    async def test_racing_sessions_create_once(
        self,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """Five sessions racing on one key: one ``created=True``, no exception."""

        async def attempt() -> tuple[object, bool]:
            async with maker() as opened:
                row, created = await favorites(opened).get_or_create(
                    {"user_ref": "u1", "route_ref": "r1", "label": "home"},
                    conflict_columns=FAVORITE_KEY,
                )
                return row.id, created

        results = await asyncio.gather(*(attempt() for _ in range(5)))
        assert sum(created for _, created in results) == 1
        assert len({row_id for row_id, _ in results}) == 1
        assert await _count(maker, FavoriteModel) == 1


class TestTenantScope:
    """The tenant is stamped on the insert and ANDed on the read."""

    async def test_same_name_in_two_tenants_is_two_rows(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """Each tenant creates its own row under a tenant-scoped key."""
        key = ["tenant_id", "name"]
        a_row, a_created = await tenant_tags(session, TENANT_A).get_or_create(
            {"tenant_id": TENANT_A, "name": "vip"}, conflict_columns=key
        )
        a_id, a_tenant = a_row.id, a_row.tenant_id
        b_row, b_created = await tenant_tags(session, TENANT_B).get_or_create(
            {"tenant_id": TENANT_A, "name": "vip"}, conflict_columns=key
        )
        b_id, b_tenant = b_row.id, b_row.tenant_id
        assert (a_created, b_created) == (True, True)
        assert (a_tenant, b_tenant) == (TENANT_A, TENANT_B)
        assert a_id != b_id
        again, created = await tenant_tags(session, TENANT_B).get_or_create(
            {"tenant_id": TENANT_B, "name": "vip"}, conflict_columns=key
        )
        assert created is False
        assert again.id == b_id
        assert await _count(maker, TenantTagModel) == 2

    async def test_other_tenants_row_is_never_returned(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """A key held by another tenant raises the conflict, not that row."""
        owner, _ = await shared_codes(session, TENANT_A).get_or_create(
            {"code": "X1"}, conflict_columns=["code"]
        )
        assert owner.tenant_id == TENANT_A
        with pytest.raises(ConflictException):
            await shared_codes(session, TENANT_B).get_or_create(
                {"code": "X1"}, conflict_columns=["code"]
            )
        async with maker() as check:
            stored = (await check.scalars(select(SharedCodeModel))).all()
            assert [(row.code, row.tenant_id) for row in stored] == [("X1", TENANT_A)]
