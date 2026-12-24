"""Tests for ``BaseRepository.count_by`` (#1251).

A status panel needs every status, the empty ones included, and a total that
does not silently leave rows out. These cover a native enum column, a plain
string column, the filters ``count`` accepts, the tenant scope and stored
values the enum does not have.
"""

from __future__ import annotations

from enum import Enum, IntEnum
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Enum as SQLEnum
from sqlalchemy import Integer, String, Uuid, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import (
    Q,
    QueryCounter,
    TenantScopedRepository,
    current_query_stats,
    track_queries,
)
from tempest_fastapi_sdk.exceptions import UnknownFilterKeyException


class _StatusEnum(BaseStrEnum):
    """Stored by value, the SDK's default."""

    PENDING = "pending"
    PAID = "paid"
    CANCELED = "canceled"


class _ChannelEnum(Enum):
    """Stored by name, SQLAlchemy's default."""

    WEB = 1
    STORE = 2


class _LevelEnum(IntEnum):
    """Members held by an ``Integer`` column."""

    LOW = 1
    HIGH = 2


class _OrderModel(BaseModel):
    """Row with one column per way of storing an enum."""

    __tablename__ = "count_by_order"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    status: Mapped[_StatusEnum] = mapped_column(nullable=False)
    channel: Mapped[_ChannelEnum] = mapped_column(SQLEnum(_ChannelEnum))
    level: Mapped[int] = mapped_column(Integer(), nullable=False)
    label: Mapped[str | None] = mapped_column(String(20), nullable=True)


class _OtherModel(BaseModel):
    """A model whose column the order repository must refuse."""

    __tablename__ = "count_by_other"

    status: Mapped[str] = mapped_column(String(20), nullable=False)


TENANT: UUID = uuid4()
OTHER_TENANT: UUID = uuid4()


def _order(
    status: _StatusEnum,
    *,
    tenant_id: UUID = TENANT,
    channel: _ChannelEnum = _ChannelEnum.WEB,
    level: int = 1,
    label: str | None = "pending",
) -> _OrderModel:
    return _OrderModel(
        tenant_id=tenant_id,
        status=status,
        channel=channel,
        level=level,
        label=label,
    )


async def _seed(session: AsyncSession) -> BaseRepository[_OrderModel]:
    """Insert three orders and return their repository.

    Args:
        session (AsyncSession): The database session.

    Returns:
        BaseRepository[_OrderModel]: Bound to ``session``.
    """
    repo = BaseRepository(session, model=_OrderModel)
    await repo.add_all(
        [
            _order(_StatusEnum.PENDING),
            _order(_StatusEnum.PENDING, level=2, label="paid"),
            _order(_StatusEnum.PAID, tenant_id=OTHER_TENANT),
        ]
    )
    return repo


class TestEveryMemberIsAKey:
    """Members without a row are zero, whatever the storage."""

    async def test_native_enum_stored_by_value(self, session: AsyncSession) -> None:
        """The keys are members, in declaration order."""
        repo = await _seed(session)

        counts = await repo.count_by(_OrderModel.status, _StatusEnum)

        assert counts == {
            _StatusEnum.PENDING: 2,
            _StatusEnum.PAID: 1,
            _StatusEnum.CANCELED: 0,
        }
        assert list(counts) == list(_StatusEnum)
        assert all(isinstance(key, _StatusEnum) for key in counts)

    async def test_native_enum_stored_by_name(self, session: AsyncSession) -> None:
        """A column whose type stores ``WEB`` is still read as the member."""
        repo = await _seed(session)

        counts = await repo.count_by(_OrderModel.channel, _ChannelEnum)

        assert counts == {_ChannelEnum.WEB: 3, _ChannelEnum.STORE: 0}

    async def test_string_and_integer_columns(self, session: AsyncSession) -> None:
        """A column with no enum type is matched by the member's value."""
        repo = await _seed(session)

        assert await repo.count_by(_OrderModel.label, _StatusEnum) == {
            _StatusEnum.PENDING: 2,
            _StatusEnum.PAID: 1,
            _StatusEnum.CANCELED: 0,
        }
        assert await repo.count_by("level", _LevelEnum) == {
            _LevelEnum.LOW: 2,
            _LevelEnum.HIGH: 1,
        }

    async def test_empty_table(self, session: AsyncSession) -> None:
        """No row at all is every member at zero."""
        repo = BaseRepository(session, model=_OrderModel)

        assert await repo.count_by(_OrderModel.status, _StatusEnum) == dict.fromkeys(
            _StatusEnum, 0
        )


class TestSameScopeAsCount:
    """``filters``, ``where`` and the tenant narrow it the way ``count`` does."""

    async def test_filters_and_where(self, session: AsyncSession) -> None:
        """Both are ANDed onto the one statement."""
        repo = await _seed(session)

        by_filter = await repo.count_by(
            _OrderModel.status, _StatusEnum, filters={"level": 2}
        )
        by_where = await repo.count_by(
            _OrderModel.status,
            _StatusEnum,
            filters={"tenant_id": TENANT},
            where=Q(level=1),
        )

        assert by_filter[_StatusEnum.PENDING] == 1
        assert sum(by_where.values()) == 1

    async def test_unknown_filter_is_refused(self, session: AsyncSession) -> None:
        """A typo does not count the whole table."""
        repo = await _seed(session)

        with pytest.raises(UnknownFilterKeyException):
            await repo.count_by(_OrderModel.status, _StatusEnum, filters={"lvl": 1})

    async def test_tenant_scope(self, session: AsyncSession) -> None:
        """The other tenant's paid order is not counted, with or without filters."""
        await _seed(session)
        repo = TenantScopedRepository(session, model=_OrderModel, tenant_id=TENANT)

        plain = await repo.count_by(_OrderModel.status, _StatusEnum)
        crossed = await repo.count_by(
            _OrderModel.status, _StatusEnum, filters={"tenant_id": OTHER_TENANT}
        )

        assert plain == {
            _StatusEnum.PENDING: 2,
            _StatusEnum.PAID: 0,
            _StatusEnum.CANCELED: 0,
        }
        assert sum(crossed.values()) == 0

    async def test_one_statement(
        self, db: AsyncDatabaseManager, session: AsyncSession
    ) -> None:
        """The zeros come from the enum, not from a query per member.

        The transaction is already open, so the ``BEGIN`` SQLite counts as a
        statement is not among the ones measured.
        """
        repo = await _seed(session)
        await repo.count()
        counter = QueryCounter(db.engine)
        counter.attach()
        try:
            with track_queries():
                await repo.count_by(_OrderModel.status, _StatusEnum)
                issued = current_query_stats().count
        finally:
            counter.detach()

        assert issued == 1


class TestStoredValueOutsideTheEnum:
    """``unknown`` decides what a value the enum lacks does."""

    @staticmethod
    async def _with_a_stray(session: AsyncSession) -> BaseRepository[_OrderModel]:
        """Write values straight to the table, as a legacy migration would.

        Args:
            session (AsyncSession): The database session.

        Returns:
            BaseRepository[_OrderModel]: Bound to ``session``.
        """
        repo = await _seed(session)
        await session.execute(text("PRAGMA ignore_check_constraints=ON"))
        await session.execute(
            text("UPDATE count_by_order SET status='lost', label=NULL WHERE level=2")
        )
        await session.commit()
        return repo

    async def test_raises_by_default_naming_the_value(
        self, session: AsyncSession
    ) -> None:
        """The message says which value and how many rows hold it."""
        repo = await self._with_a_stray(session)

        with pytest.raises(ValueError, match=r"_OrderModel\.status .*'lost' \(1\)"):
            await repo.count_by(_OrderModel.status, _StatusEnum)

    async def test_null_is_outside_the_enum(self, session: AsyncSession) -> None:
        """A nullable column with a ``NULL`` row is not a silent undercount."""
        repo = await self._with_a_stray(session)

        with pytest.raises(ValueError, match=r"None \(1\)"):
            await repo.count_by(_OrderModel.label, _StatusEnum)

    async def test_ignore_leaves_them_out(self, session: AsyncSession) -> None:
        """The rows of a known member still count."""
        repo = await self._with_a_stray(session)

        counts = await repo.count_by(_OrderModel.status, _StatusEnum, unknown="ignore")
        labels = await repo.count_by(_OrderModel.label, _StatusEnum, unknown="ignore")

        assert counts == {
            _StatusEnum.PENDING: 1,
            _StatusEnum.PAID: 1,
            _StatusEnum.CANCELED: 0,
        }
        assert sum(labels.values()) == 2


class TestColumnArgument:
    """Only a column of the repository's own model is accepted."""

    @pytest.mark.parametrize("column", ["statuz", "metadata"])
    async def test_unmapped_name(self, session: AsyncSession, column: str) -> None:
        """A name the mapper does not know fails before any statement."""
        repo = BaseRepository(session, model=_OrderModel)

        with pytest.raises(ValueError, match=column):
            await repo.count_by(column, _StatusEnum)

    async def test_column_of_another_model(self, session: AsyncSession) -> None:
        """Same key, other table: refused instead of grouped by the wrong one."""
        repo = BaseRepository(session, model=_OrderModel)

        with pytest.raises(ValueError, match="does not map"):
            await repo.count_by(_OtherModel.status, _StatusEnum)
