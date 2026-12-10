"""Filter values are converted to the column type before the query (#944).

A value from the query string arrives as ``str``. Unconverted, SQLite
compared it against the ``INTEGER`` column and matched nothing (``[]``),
while PostgreSQL refused even ``{"price": "30"}`` with ``operator does
not exist: integer = character varying`` and the handler answered 500.
Measured on SQLite in memory and ``postgres:17-alpine``. The value is now
converted from the column's ``python_type``; one that does not convert is
an :class:`~tempest_fastapi_sdk.exceptions.InvalidFilterValueException` (422).
"""

from __future__ import annotations

import enum
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import String, select
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.db import Q
from tempest_fastapi_sdk.db.expressions import build_filter_condition
from tempest_fastapi_sdk.exceptions import (
    InvalidFilterValueException,
    ValidationException,
)

REF: UUID = UUID("12345678-1234-5678-1234-567812345678")
"""The ``ref`` of the seeded row."""


class CoercionColorEnum(enum.StrEnum):
    """An enum column whose member names differ from their values."""

    RED = "red"
    BLUE = "blue"


class CoercionProbe(BaseModel):
    """One column per Python type the conversion table covers."""

    __tablename__ = "filter_coercion_probe"

    name: Mapped[str] = mapped_column(String(32))
    price: Mapped[int | None] = mapped_column(nullable=True)
    weight: Mapped[float | None] = mapped_column(nullable=True)
    active: Mapped[bool] = mapped_column(default=True)
    ref: Mapped[UUID | None] = mapped_column(nullable=True)
    color: Mapped[CoercionColorEnum | None] = mapped_column(nullable=True)


@pytest.fixture
async def repo(session: AsyncSession) -> BaseRepository[CoercionProbe]:
    """Return a repository holding one row, ``Café`` at price 30.

    Args:
        session (AsyncSession): The suite's session.

    Returns:
        BaseRepository[CoercionProbe]: The repository under test.
    """
    repository: BaseRepository[CoercionProbe] = BaseRepository(
        session,
        model=CoercionProbe,
    )
    await repository.add(
        CoercionProbe(
            name="Café",
            price=30,
            weight=1.5,
            active=True,
            ref=REF,
            color=CoercionColorEnum.RED,
        ),
    )
    return repository


class TestUnconvertibleValueIsA422:
    """The issue's table: each of these answered ``[]`` / 500 before."""

    @pytest.mark.parametrize(
        "filters",
        [
            {"price__between": ["x", 100]},
            {"price": "abc"},
            {"price__gt": "abc"},
            {"price__in": ["30", "abc"]},
            {"price": "1.5"},
            {"active": "maybe"},
            {"ref": "not-a-uuid"},
            {"created_at__gte": "yesterday"},
            {"color": "green"},
        ],
    )
    async def test_refused_before_the_statement(
        self,
        repo: BaseRepository[CoercionProbe],
        filters: dict[str, Any],
    ) -> None:
        with pytest.raises(InvalidFilterValueException) as caught:
            await repo.list(filters=filters)

        key = next(iter(filters))
        assert isinstance(caught.value, ValidationException)
        assert caught.value.status_code == 422
        assert caught.value.code == "INVALID_FILTER_VALUE"
        assert caught.value.details["filter"] == key

    def test_q_objects_share_the_rule(self) -> None:
        with pytest.raises(InvalidFilterValueException):
            Q(price="abc").resolve(CoercionProbe)


class TestConvertibleValueMatches:
    """A string that spells the type now finds the row on every backend."""

    @pytest.mark.parametrize(
        "filters",
        [
            {"price": "30"},
            {"price__gte": "30"},
            {"price__in": ["30", "20"]},
            {"price__between": ["10", "40"]},
            {"weight__lt": "2.5"},
            {"active": "true"},
            {"active": "1"},
            {"ref": str(REF)},
            {"created_at__gte": "2020-01-01T00:00:00"},
            {"color": "red"},
            {"color": "RED"},
            {"name": "café"},
        ],
    )
    async def test_row_found(
        self,
        repo: BaseRepository[CoercionProbe],
        filters: dict[str, Any],
    ) -> None:
        rows = await repo.list(filters=filters)

        assert [row.name for row in rows] == ["Café"]

    async def test_number_on_a_text_column_becomes_text(
        self,
        repo: BaseRepository[CoercionProbe],
    ) -> None:
        await repo.add(CoercionProbe(name="5", price=1))

        rows = await repo.list(filters={"name__in": [5]})

        assert [row.name for row in rows] == ["5"]

    async def test_values_of_the_right_type_pass_through(
        self,
        repo: BaseRepository[CoercionProbe],
    ) -> None:
        moment = datetime(2020, 1, 1, tzinfo=UTC)

        rows = await repo.list(
            filters={"price": 30, "active": True, "created_at__gte": moment},
        )

        assert [row.name for row in rows] == ["Café"]


class TestPostgresBindTypes:
    """What asyncpg would receive, without a server.

    Before the fix ``{"price": "30"}`` bound the string ``'30'`` against an
    ``INTEGER`` column, which PostgreSQL refuses.
    """

    @pytest.mark.parametrize(
        ("field", "value", "expected"),
        [
            ("price", "30", 30),
            ("price__gt", "30", 30),
            ("weight__lt", "2.5", 2.5),
            ("ref", str(REF), REF),
            ("name__ne", 5, "5"),
        ],
    )
    def test_bound_value_has_the_column_type(
        self,
        field: str,
        value: object,
        expected: object,
    ) -> None:
        condition = build_filter_condition(CoercionProbe, field, value)
        assert condition is not None
        compiled = (
            select(CoercionProbe).where(condition).compile(dialect=PGDialect_asyncpg())
        )

        bound = list(compiled.params.values())
        assert bound == [expected]
        assert type(bound[0]) is type(expected)
