"""Tests for the composable column mixins behind ``BaseModel`` (#908)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import String, select, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import StatementError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.schema import CreateTable

from tempest_fastapi_sdk.db import (
    ActiveFlagMixin,
    BaseModel,
    IntegerPrimaryKeyMixin,
    NaiveTimestampMixin,
    NaiveUtcDateTime,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from tempest_fastapi_sdk.db.enum_migrations import render_enum_types


class LegacyBase(DeclarativeBase):
    """A service-owned declarative base, outside the SDK's ``BaseModel``."""


class LegacyRow(IntegerPrimaryKeyMixin, NaiveTimestampMixin, LegacyBase):
    """Integer key + naive UTC timestamps, no ``is_active``."""

    __tablename__ = "legacy_row"

    name: Mapped[str] = mapped_column(String(32), nullable=False)


class AwareLegacyRow(UUIDPrimaryKeyMixin, ActiveFlagMixin, TimestampMixin, LegacyBase):
    """The ``BaseModel`` column set composed on a foreign base."""

    __tablename__ = "aware_legacy_row"


class RegressionWidget(BaseModel):
    """A plain ``BaseModel`` table pinning the pre-mixin DDL."""

    __tablename__ = "regression_widget"

    name: Mapped[str] = mapped_column(String(50), nullable=False)


BASE_MODEL_POSTGRES_DDL: str = (
    "\nCREATE TABLE regression_widget (\n"
    "\tname VARCHAR(50) NOT NULL, \n"
    "\tid UUID NOT NULL, \n"
    "\tis_active BOOLEAN NOT NULL, \n"
    "\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n"
    "\tupdated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n"
    "\tCONSTRAINT pk_regression_widget PRIMARY KEY (id)\n"
    ")\n\n"
)
"""DDL ``BaseModel`` emitted before the split, captured on ``main``."""

BASE_MODEL_SQLITE_DDL: str = (
    "\nCREATE TABLE regression_widget (\n"
    "\tname VARCHAR(50) NOT NULL, \n"
    "\tid CHAR(32) NOT NULL, \n"
    "\tis_active BOOLEAN NOT NULL, \n"
    "\tcreated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL, \n"
    "\tupdated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL, \n"
    "\tCONSTRAINT pk_regression_widget PRIMARY KEY (id)\n"
    ")\n\n"
)
"""SQLite DDL ``BaseModel`` emitted before the split, captured on ``main``."""


@pytest.fixture
async def legacy_session() -> AsyncIterator[AsyncSession]:
    """Yield a session over an in-memory SQLite with ``LegacyBase`` tables.

    Yields:
        AsyncSession: A session bound to a fresh in-memory database.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(LegacyBase.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


class TestBaseModelRegression:
    def test_postgres_ddl_unchanged(self) -> None:
        ddl = str(
            CreateTable(RegressionWidget.__table__).compile(
                dialect=postgresql.dialect()
            )
        )
        assert ddl == BASE_MODEL_POSTGRES_DDL

    def test_sqlite_ddl_unchanged(self) -> None:
        ddl = str(
            CreateTable(RegressionWidget.__table__).compile(dialect=sqlite.dialect())
        )
        assert ddl == BASE_MODEL_SQLITE_DDL

    def test_base_model_composes_the_mixins(self) -> None:
        for mixin in (UUIDPrimaryKeyMixin, ActiveFlagMixin, TimestampMixin):
            assert issubclass(BaseModel, mixin)


class TestIntegerAndNaiveDDL:
    def test_postgres_ddl(self) -> None:
        ddl = str(
            CreateTable(LegacyRow.__table__).compile(dialect=postgresql.dialect())
        )
        assert "id SERIAL NOT NULL" in ddl
        assert (
            "created_at TIMESTAMP WITHOUT TIME ZONE "
            "DEFAULT timezone('utc', now()) NOT NULL"
        ) in ddl
        assert (
            "updated_at TIMESTAMP WITHOUT TIME ZONE "
            "DEFAULT timezone('utc', now()) NOT NULL"
        ) in ddl
        assert "is_active" not in ddl

    def test_sqlite_ddl(self) -> None:
        ddl = str(CreateTable(LegacyRow.__table__).compile(dialect=sqlite.dialect()))
        assert "id INTEGER NOT NULL" in ddl
        assert "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL" in ddl

    def test_aware_mixins_on_foreign_base_match_base_model(self) -> None:
        ddl = str(
            CreateTable(AwareLegacyRow.__table__).compile(dialect=postgresql.dialect())
        )
        assert "id UUID NOT NULL" in ddl
        assert "is_active BOOLEAN NOT NULL" in ddl
        assert "created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL" in ddl

    def test_alembic_render_is_plain_timestamp(self) -> None:
        rendered = render_enum_types("type", NaiveUtcDateTime(), None)  # type: ignore[arg-type]
        assert rendered == "sa.TIMESTAMP(timezone=False)"


class TestIntegerAndNaiveSQLite:
    async def test_integer_key_autoincrements(
        self, legacy_session: AsyncSession
    ) -> None:
        first = LegacyRow(name="a")
        second = LegacyRow(name="b")
        legacy_session.add_all([first, second])
        await legacy_session.commit()
        assert (first.id, second.id) == (1, 2)

    async def test_timestamps_are_naive_after_flush_and_reload(
        self, legacy_session: AsyncSession
    ) -> None:
        row = LegacyRow(name="a")
        legacy_session.add(row)
        await legacy_session.commit()
        assert row.created_at.tzinfo is None
        legacy_session.expire_all()
        reloaded = (await legacy_session.scalars(select(LegacyRow))).one()
        assert reloaded.created_at.tzinfo is None
        assert reloaded.updated_at.tzinfo is None

    async def test_aware_utc_is_stored_naive(
        self, legacy_session: AsyncSession
    ) -> None:
        legacy_session.add(
            LegacyRow(name="a", created_at=datetime(2024, 1, 1, 12, tzinfo=UTC))
        )
        await legacy_session.commit()
        legacy_session.expire_all()
        reloaded = (await legacy_session.scalars(select(LegacyRow))).one()
        assert reloaded.created_at == datetime(2024, 1, 1, 12)

    async def test_non_utc_offset_is_refused(
        self, legacy_session: AsyncSession
    ) -> None:
        legacy_session.add(
            LegacyRow(
                name="a",
                created_at=datetime(
                    2024, 1, 1, 12, tzinfo=timezone(timedelta(hours=-3))
                ),
            )
        )
        with pytest.raises(StatementError, match="NaiveUtcDateTime only accepts"):
            await legacy_session.commit()

    async def test_server_default_fills_raw_insert(
        self, legacy_session: AsyncSession
    ) -> None:
        await legacy_session.execute(
            text("INSERT INTO legacy_row (name) VALUES ('raw')")
        )
        row = (await legacy_session.scalars(select(LegacyRow))).one()
        assert row.created_at.tzinfo is None
        assert abs(datetime.now(UTC).replace(tzinfo=None) - row.created_at) < (
            timedelta(minutes=1)
        )

    async def test_uuid_mixin_on_foreign_base(
        self, legacy_session: AsyncSession
    ) -> None:
        row = AwareLegacyRow()
        legacy_session.add(row)
        await legacy_session.commit()
        assert isinstance(row.id, UUID)
        assert row.is_active is True
        assert row.created_at.tzinfo is not None


class TestNaiveUtcDateTime:
    def test_bind_strips_utc(self) -> None:
        value = NaiveUtcDateTime().process_bind_param(
            datetime(2024, 1, 1, tzinfo=UTC), sqlite.dialect()
        )
        assert value == datetime(2024, 1, 1)
        assert value is not None and value.tzinfo is None

    def test_bind_keeps_naive(self) -> None:
        naive = datetime(2024, 1, 1)
        assert NaiveUtcDateTime().process_bind_param(naive, sqlite.dialect()) == naive

    def test_bind_refuses_other_offset(self) -> None:
        with pytest.raises(ValueError, match="Convert the value to UTC"):
            NaiveUtcDateTime().process_bind_param(
                datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=2))),
                sqlite.dialect(),
            )

    def test_none_passes_through(self) -> None:
        dialect = sqlite.dialect()
        assert NaiveUtcDateTime().process_bind_param(None, dialect) is None
        assert NaiveUtcDateTime().process_result_value(None, dialect) is None

    def test_result_is_naive(self) -> None:
        value = NaiveUtcDateTime().process_result_value(
            datetime(2024, 1, 1, tzinfo=UTC), sqlite.dialect()
        )
        assert value == datetime(2024, 1, 1)

    def test_impl_reports_timezone_false(self) -> None:
        assert NaiveUtcDateTime().impl_instance.timezone is False
        assert NaiveUtcDateTime().python_type is datetime
