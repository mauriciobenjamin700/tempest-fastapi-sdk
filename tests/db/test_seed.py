"""Tests for ``seed_missing``, the additive catalog seed (#1200)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import (
    DateTime,
    Dialect,
    Index,
    MetaData,
    String,
    TypeDecorator,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, validates

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import (
    QueryCounter,
    SeedReport,
    UtcDateTime,
    current_query_stats,
    seed_missing,
    track_queries,
)


class _KindEnum(BaseStrEnum):
    """Typed key column."""

    BASIC = "basic"
    PRO = "pro"


class _GenreModel(BaseModel):
    """Catalog row whose unique index ignores case, like the issue's table."""

    __tablename__ = "seed_genre"
    __table_args__ = (
        Index("uq_seed_genre_lower_name", func.lower(text("name")), unique=True),
    )

    name: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(String(200), nullable=True)


class _PlanModel(BaseModel):
    """Catalog row keyed by two columns, one of them typed."""

    __tablename__ = "seed_plan"
    __table_args__ = (UniqueConstraint("kind", "region", name="uq_seed_plan"),)

    kind: Mapped[_KindEnum] = mapped_column(nullable=False)
    region: Mapped[str] = mapped_column(String(10), nullable=False)
    price_cents: Mapped[int] = mapped_column(nullable=False, default=0)


class _LowerCase(TypeDecorator[str]):
    """Column type that rewrites the text on its way to the database."""

    impl = String(50)
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        """Lower the text.

        Args:
            value (str | None): The value given.
            dialect (Dialect): The dialect in use.

        Returns:
            str | None: The value stored.
        """
        return value.lower() if value is not None else None


class _CouponModel(BaseModel):
    """Catalog row whose key changes between the seed and the table.

    It has a metadata of its own: in the shared one, a migration another test
    generates would render ``_LowerCase`` as a name of this module.
    """

    __tablename__ = "seed_coupon"
    metadata = MetaData()

    code: Mapped[str] = mapped_column(String(50), unique=True)
    slug: Mapped[str] = mapped_column(_LowerCase(), unique=True)

    @validates("code")
    def _normalize(self, _key: str, value: str) -> str:
        return value.strip().upper()


class _FeedModel(BaseModel):
    """Catalog row keyed by an instant, plain and with the SDK's type."""

    __tablename__ = "seed_feed"

    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), unique=True)
    closes_at: Mapped[datetime] = mapped_column(UtcDateTime(), unique=True)


ROWS: list[dict[str, object]] = [{"name": "Sertanejo"}, {"name": "Forró"}]


async def _names(session: AsyncSession) -> list[str]:
    """Read the stored genre names in order.

    Args:
        session (AsyncSession): The database session.

    Returns:
        list[str]: The names.
    """
    result = await session.execute(select(_GenreModel.name).order_by(_GenreModel.name))
    return [*result.scalars().all()]


class TestCreatesOnlyWhatIsMissing:
    """The second run inserts nothing and changes nothing."""

    async def test_second_run_only_skips(self, session: AsyncSession) -> None:
        """Created the first time, skipped the second."""
        first = await seed_missing(session, _GenreModel, ROWS, key="name")
        second = await seed_missing(session, _GenreModel, ROWS, key="name")

        assert first == SeedReport("_GenreModel", created=("Sertanejo", "Forró"))
        assert second == SeedReport("_GenreModel", skipped=("Sertanejo", "Forró"))
        assert await _names(session) == ["Forró", "Sertanejo"]

    async def test_an_edited_row_is_left_alone(self, session: AsyncSession) -> None:
        """What a person wrote in the panel survives the next seed."""
        await seed_missing(session, _GenreModel, ROWS, key="name")
        genre = (
            await session.execute(
                select(_GenreModel).where(_GenreModel.name == "Forró")
            )
        ).scalar_one()
        genre.description = "edited by hand"
        await session.flush()

        await seed_missing(
            session,
            _GenreModel,
            [{"name": "Forró", "description": "from the seed"}],
            key="name",
        )

        await session.refresh(genre)
        assert genre.description == "edited by hand"

    async def test_no_rows(self, session: AsyncSession) -> None:
        """An empty catalog is an empty report."""
        assert await seed_missing(session, _GenreModel, [], key="name") == SeedReport(
            "_GenreModel"
        )

    async def test_the_same_key_twice_in_the_rows(self, session: AsyncSession) -> None:
        """The first one wins instead of failing on the unique index."""
        report = await seed_missing(
            session,
            _GenreModel,
            [{"name": "Samba"}, {"name": "samba"}],
            key="name",
            case_insensitive=True,
        )

        assert (report.created, report.skipped) == (("Samba",), ("samba",))


class TestKeyComparison:
    """How a given key is matched to a stored one."""

    async def test_case_insensitive_skips_the_other_spelling(
        self, session: AsyncSession
    ) -> None:
        """Accents included: ``FORRÓ`` is ``Forró``."""
        session.add_all([_GenreModel(name="SERTANEJO"), _GenreModel(name="FORRÓ")])
        await session.flush()

        report = await seed_missing(
            session, _GenreModel, ROWS, key="name", case_insensitive=True
        )

        assert report.created == ()
        assert await _names(session) == ["FORRÓ", "SERTANEJO"]

    async def test_exact_comparison_hits_the_index(self, session: AsyncSession) -> None:
        """The default is exact, so this index refuses the row."""
        session.add(_GenreModel(name="SERTANEJO"))
        await session.flush()

        with pytest.raises(IntegrityError):
            await seed_missing(session, _GenreModel, ROWS, key="name")
        await session.rollback()

    async def test_composite_key_with_a_typed_column(
        self, session: AsyncSession
    ) -> None:
        """Both columns decide, and text is read as the column's enum."""
        session.add(_PlanModel(kind=_KindEnum.BASIC, region="br", price_cents=1))
        await session.flush()

        report = await seed_missing(
            session,
            _PlanModel,
            [
                {"kind": "basic", "region": "br", "price_cents": 990},
                {"kind": _KindEnum.BASIC, "region": "us", "price_cents": 990},
                {"kind": _KindEnum.PRO, "region": "br", "price_cents": 1990},
            ],
            key=("kind", "region"),
        )

        assert report.skipped == ("basic / br",)
        assert len(report.created) == 2

    async def test_uuid_key_given_as_text(self, session: AsyncSession) -> None:
        """A key read from a JSON fixture is text; the column holds a UUID."""
        fixed: UUID = uuid4()
        session.add(_GenreModel(id=fixed, name="Samba"))
        await session.flush()

        report = await seed_missing(
            session, _GenreModel, [{"id": str(fixed), "name": "Outro"}], key="id"
        )

        assert report.skipped == (str(fixed),)


class TestKeyTheModelRewrites:
    """What is compared is what gets stored, not what was given."""

    @pytest.fixture(autouse=True)
    async def _coupon_table(self, session: AsyncSession) -> None:
        """Create the table of ``_CouponModel``, which the suite does not."""
        await (await session.connection()).run_sync(_CouponModel.metadata.create_all)

    @pytest.mark.parametrize("key", ["code", "slug"])
    async def test_the_second_run_skips(self, session: AsyncSession, key: str) -> None:
        """``@validates`` and a column type both rewrite the key."""
        rows = [{"code": " welcome ", "slug": "Welcome"}]

        first = await seed_missing(session, _CouponModel, rows, key=key)
        await session.commit()
        second = await seed_missing(session, _CouponModel, rows, key=key)

        assert first.created == (rows[0][key],)
        assert (second.created, second.skipped) == ((), (rows[0][key],))

    async def test_two_spellings_of_the_same_key_in_the_rows(
        self, session: AsyncSession
    ) -> None:
        """The model makes them one, so the second is skipped."""
        report = await seed_missing(
            session,
            _CouponModel,
            [{"code": "a", "slug": "one"}, {"code": "A ", "slug": "two"}],
            key="code",
        )

        assert (report.created, report.skipped) == (("a",), ("A ",))

    @pytest.mark.parametrize("key", ["opens_at", "closes_at"])
    @pytest.mark.parametrize("offset", [0, -3])
    async def test_an_aware_datetime(
        self, session: AsyncSession, key: str, offset: int
    ) -> None:
        """SQLite stores no timezone, so the value comes back naive."""
        moment = datetime(2026, 1, 1, 9, tzinfo=timezone(timedelta(hours=offset)))
        rows = [{"opens_at": moment, "closes_at": moment}]

        await seed_missing(session, _FeedModel, rows, key=key)
        await session.commit()
        report = await seed_missing(session, _FeedModel, rows, key=key)

        assert (report.created, report.skipped) == ((), (str(moment),))

    async def test_another_instant_is_another_row(self, session: AsyncSession) -> None:
        """Reading the key as stored does not merge two different ones."""
        first = datetime(2026, 1, 1, tzinfo=UTC)
        second = datetime(2026, 1, 2, tzinfo=UTC)

        report = await seed_missing(
            session,
            _FeedModel,
            [
                {"opens_at": first, "closes_at": first},
                {"opens_at": second, "closes_at": second},
            ],
            key="opens_at",
        )

        assert len(report.created) == 2


class TestSessionOwnership:
    """The caller owns the transaction, and pays one read."""

    async def test_does_not_commit(self, db: AsyncDatabaseManager) -> None:
        """Rolling back undoes the whole seed."""
        async with db.get_session_context() as session:
            await seed_missing(session, _GenreModel, ROWS, key="name")
            await session.rollback()

            assert await _names(session) == []

    async def test_one_query_for_the_keys(
        self, db: AsyncDatabaseManager, session: AsyncSession
    ) -> None:
        """Rows already present cost one ``SELECT``, not one each."""
        await seed_missing(session, _GenreModel, ROWS, key="name")
        counter = QueryCounter(db.engine)
        counter.attach()
        try:
            with track_queries():
                await seed_missing(session, _GenreModel, ROWS, key="name")
                issued = current_query_stats().count
        finally:
            counter.detach()

        assert issued == 1


class TestBadCalls:
    """A wrong call fails by name, before anything is written."""

    @pytest.mark.parametrize("key", ["nome", (), ("name", "nome")])
    async def test_key_that_is_no_column(
        self, session: AsyncSession, key: str | tuple[str, ...]
    ) -> None:
        """The message names the model."""
        with pytest.raises(ValueError, match="_GenreModel"):
            await seed_missing(session, _GenreModel, ROWS, key=key)

    async def test_row_without_the_key(self, session: AsyncSession) -> None:
        """The row's position and the missing column are in the message."""
        with pytest.raises(ValueError, match="row 1 of _GenreModel has no name"):
            await seed_missing(
                session,
                _GenreModel,
                [{"name": "Samba"}, {"description": "x"}],
                key="name",
            )
        assert await _names(session) == []


class TestRender:
    """What ``tempest db seed`` prints."""

    def test_created_rows_are_named(self) -> None:
        """Counts on the first line, names on the second."""
        report = SeedReport("GenreModel", created=("Samba", "Forró"), skipped=("Axé",))

        assert report.render() == (
            "GenreModel: 2 created, 1 already present\n  + Samba, Forró"
        )

    def test_nothing_created_is_one_line(self) -> None:
        """A re-run stays quiet."""
        report = SeedReport("GenreModel", skipped=("Axé",))

        assert report.render() == "GenreModel: 0 created, 1 already present"
