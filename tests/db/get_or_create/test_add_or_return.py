"""``BaseRepository.add_or_return``: the instance-taking ``get_or_create`` (#1093)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import Column, Index, Integer, MetaData, String, Table, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk import BaseRepository, ConflictException
from tempest_fastapi_sdk.db import RepositorySignalEnum, connect, disconnect
from tests.db.get_or_create.conftest import (
    TENANT_A,
    TENANT_B,
    FavoriteModel,
    NoKeyModel,
    SharedCodeModel,
    TenantTagModel,
    TwoKeysModel,
    favorites,
    shared_codes,
    tenant_tags,
)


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


def _favorite(label: str = "home") -> FavoriteModel:
    """Build a transient favorite for the ``(u1, r1)`` key.

    Args:
        label (str): The label column.

    Returns:
        FavoriteModel: The instance, not in any session.
    """
    return FavoriteModel(user_ref="u1", route_ref="r1", label=label)


class TestAddOrReturn:
    """New instance is inserted; repeated key returns the stored row."""

    async def test_new_instance_is_created(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """The row is written, defaults filled, and reported as created."""
        row, created = await favorites(session).add_or_return(_favorite())
        assert created is True
        assert row.id is not None
        assert row.created_at is not None
        assert row.label == "home"
        assert await _count(maker, FavoriteModel) == 1

    async def test_existing_key_returns_the_database_row(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """The stored row comes back; the instance passed in is discarded.

        Nothing is written, the discarded instance is not pending in the
        session, and a following flush does not raise.
        """
        repo = favorites(session)
        first, _ = await repo.add_or_return(_favorite())
        first_id, first_updated_at = first.id, first.updated_at
        await asyncio.sleep(0.05)
        duplicate = _favorite(label="work")
        row, created = await repo.add_or_return(duplicate)
        assert created is False
        assert row.id == first_id
        assert row.label == "home"
        assert row.updated_at == first_updated_at
        assert row is not duplicate
        assert duplicate not in session
        await session.flush()
        await session.commit()
        assert await _count(maker, FavoriteModel) == 1

    async def test_conflict_columns_are_inferred_from_the_one_constraint(
        self,
        session: AsyncSession,
    ) -> None:
        """With one UNIQUE constraint, ``conflict_columns`` is optional."""
        repo = favorites(session)
        assert repo._infer_conflict_columns() == ["user_ref", "route_ref"]
        await repo.add_or_return(_favorite())
        _, created = await repo.add_or_return(_favorite())
        assert created is False

    async def test_unique_column_is_inferred(self, session: AsyncSession) -> None:
        """A single ``unique=True`` column is the inferred key."""
        repo = shared_codes(session, TENANT_A)
        assert repo._infer_conflict_columns() == ["code"]

    async def test_explicit_conflict_columns(self, session: AsyncSession) -> None:
        """An explicit key is used as given, even where inference would fail."""
        repo = BaseRepository(session, model=TwoKeysModel)
        _, created = await repo.add_or_return(
            TwoKeysModel(email="a@x.io", handle="a"), conflict_columns=["email"]
        )
        assert created is True
        row, created = await repo.add_or_return(
            TwoKeysModel(email="a@x.io", handle="a"), conflict_columns=["email"]
        )
        assert created is False
        assert row.handle == "a"

    @pytest.mark.parametrize(
        ("model", "instance", "found"),
        [
            (NoKeyModel, NoKeyModel(name="a"), "no unique constraint"),
            (TwoKeysModel, TwoKeysModel(email="a@x.io", handle="a"), "2: "),
        ],
    )
    async def test_inference_refuses_zero_or_several_keys(
        self,
        session: AsyncSession,
        model: type[Any],
        instance: object,
        found: str,
    ) -> None:
        """Zero or several unique keys raise instead of picking one."""
        repo: BaseRepository[Any] = BaseRepository(session, model=model)
        expected = "pass conflict_columns explicitly"
        with pytest.raises(ValueError, match=expected) as info:
            await repo.add_or_return(instance)
        assert found in str(info.value)

    async def test_persisted_instance_is_rejected(self, session: AsyncSession) -> None:
        """An instance already in the session is not a new row."""
        repo = favorites(session)
        row, _ = await repo.add_or_return(_favorite())
        with pytest.raises(ValueError, match="already in a session"):
            await repo.add_or_return(row)

    async def test_missing_key_value_is_rejected(self, session: AsyncSession) -> None:
        """A conflict column never set on the instance cannot identify the row."""
        with pytest.raises(ValueError, match="have no value"):
            await favorites(session).add_or_return(
                FavoriteModel(user_ref="u1", label="home")
            )

    async def test_other_constraint_raises_conflict(
        self, session: AsyncSession
    ) -> None:
        """A NOT NULL violation still raises the conflict exception."""
        with pytest.raises(ConflictException):
            await favorites(session).add_or_return(
                FavoriteModel(user_ref="u1", route_ref="r1")
            )

    async def test_signals_are_not_emitted(self, session: AsyncSession) -> None:
        """Like ``bulk_upsert``, neither method fires repository signals."""
        seen: list[RepositorySignalEnum] = []

        async def handler(instance: object) -> None:
            """Record the signal.

            Args:
                instance (object): The row.
            """
            seen.append(RepositorySignalEnum.POST_SAVE)

        connect(FavoriteModel, RepositorySignalEnum.POST_SAVE, handler)
        try:
            repo = favorites(session)
            await repo.add_or_return(_favorite())
            await repo.get_or_create(
                {"user_ref": "u2", "route_ref": "r2", "label": "x"},
                conflict_columns=["user_ref", "route_ref"],
            )
            assert seen == []
            await repo.add(FavoriteModel(user_ref="u3", route_ref="r3", label="y"))
            assert seen == [RepositorySignalEnum.POST_SAVE]
        finally:
            disconnect(FavoriteModel, RepositorySignalEnum.POST_SAVE, handler)


class TestTransactionAndConcurrency:
    """``commit=False`` and racing sessions."""

    async def test_commit_false_inside_transaction(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """Both calls join the block, which commits one row on exit."""
        repo = favorites(session)
        async with repo.transaction():
            row, created = await repo.add_or_return(_favorite(), commit=False)
            again, created_again = await repo.add_or_return(_favorite(), commit=False)
            assert (created, created_again) == (True, False)
            assert again.id == row.id
            assert await _count(maker, FavoriteModel) == 0
        assert await _count(maker, FavoriteModel) == 1

    async def test_racing_sessions_create_one_row(
        self,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """Five sessions adding the same key: one row, no exception."""

        async def attempt() -> tuple[object, bool]:
            async with maker() as opened:
                row, created = await favorites(opened).add_or_return(_favorite())
                return row.id, created

        results = await asyncio.gather(*(attempt() for _ in range(5)))
        assert sum(created for _, created in results) == 1
        assert len({row_id for row_id, _ in results}) == 1
        assert await _count(maker, FavoriteModel) == 1


class TestTenantScope:
    """The bound tenant is stamped on the instance and scopes the read."""

    async def test_each_tenant_gets_its_own_row(
        self,
        session: AsyncSession,
        maker: async_sessionmaker[AsyncSession],
    ) -> None:
        """The inferred key includes the tenant, so names do not collide."""
        a_row, a_created = await tenant_tags(session, TENANT_A).add_or_return(
            TenantTagModel(name="vip")
        )
        a_id, a_tenant = a_row.id, a_row.tenant_id
        b_row, b_created = await tenant_tags(session, TENANT_B).add_or_return(
            TenantTagModel(tenant_id=TENANT_A, name="vip")
        )
        assert (a_created, b_created) == (True, True)
        assert (a_tenant, b_row.tenant_id) == (TENANT_A, TENANT_B)
        assert b_row.id != a_id
        assert await _count(maker, TenantTagModel) == 2

    async def test_other_tenants_row_is_never_returned(
        self,
        session: AsyncSession,
    ) -> None:
        """A code held by another tenant raises, it does not leak the row."""
        await shared_codes(session, TENANT_A).add_or_return(SharedCodeModel(code="X1"))
        with pytest.raises(ConflictException):
            await shared_codes(session, TENANT_B).add_or_return(
                SharedCodeModel(code="X1")
            )


class TestInferenceShapes:
    """Unique indexes count; partial ones and the primary key do not."""

    def _repo_for(self, table: Table) -> BaseRepository[Any]:
        """Build a repository stand-in exposing only the inference helper.

        Args:
            table (Table): The table to infer from.

        Returns:
            BaseRepository[Any]: An uninitialised repository whose model
            maps to ``table``.
        """

        class _Mapper:
            local_table = table

        class _Model:
            __mapper__ = _Mapper()
            __name__ = "Probe"

        repo: BaseRepository[Any] = BaseRepository.__new__(BaseRepository)
        repo.model = _Model
        return repo

    def test_unique_index_counts(self) -> None:
        """A full unique index is a candidate key."""
        table = Table(
            "probe",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("slug", String(10)),
            Index("ix_probe_slug", "slug", unique=True),
        )
        assert self._repo_for(table)._infer_conflict_columns() == ["slug"]

    def test_partial_index_is_ignored(self) -> None:
        """A partial unique index cannot be targeted by columns alone."""
        table = Table(
            "probe",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("slug", String(10)),
            Column("email", String(10), unique=True),
            Index("ix_probe_slug", "slug", unique=True, postgresql_where="slug <> ''"),
        )
        assert self._repo_for(table)._infer_conflict_columns() == ["email"]

    def test_index_duplicating_a_constraint_counts_once(self) -> None:
        """``unique=True, index=True`` is one key, not two."""
        table = Table(
            "probe",
            MetaData(),
            Column("id", Integer, primary_key=True),
            Column("slug", String(10), unique=True, index=True),
        )
        assert self._repo_for(table)._infer_conflict_columns() == ["slug"]
