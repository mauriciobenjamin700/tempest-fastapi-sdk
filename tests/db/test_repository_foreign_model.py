"""``BaseRepository`` over models outside ``BaseModel`` with an integer key (#909)."""

import hashlib
import re
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import Boolean, String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.db import (
    AuditRequestMixin,
    BaseAuditLogModel,
    BaseRepository,
    IntegerPrimaryKeyMixin,
    NaiveTimestampMixin,
)
from tempest_fastapi_sdk.exceptions import NotFoundException

ROOT: Path = Path(__file__).resolve().parents[2]
ERROR_LINE: re.Pattern[str] = re.compile(r":(\d+): error: .*\[([a-z-]+)\]$")


class ForeignBase(DeclarativeBase):
    """A service-owned declarative base."""


class Coupon(IntegerPrimaryKeyMixin, NaiveTimestampMixin, ForeignBase):
    """Integer-keyed table without ``is_active``."""

    __tablename__ = "coupon_909"

    code: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    uses: Mapped[int] = mapped_column(default=0, nullable=False)


class Flagged(IntegerPrimaryKeyMixin, NaiveTimestampMixin, ForeignBase):
    """Integer-keyed table with its own ``is_active`` (default ``False``)."""

    __tablename__ = "flagged_909"

    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class NoTimestamp(ForeignBase):
    """Mapped, but without ``created_at``."""

    __tablename__ = "no_timestamp_909"

    id: Mapped[int] = mapped_column(primary_key=True)


class NotMapped:
    """A plain class, not mapped by SQLAlchemy."""


class AuditLog(AuditRequestMixin, BaseAuditLogModel):
    """Audit model, to prove the audited path refuses a foreign model."""

    __tablename__ = "audit_log_909"


@pytest.fixture
async def foreign_session() -> AsyncIterator[AsyncSession]:
    """Yield a session over an in-memory SQLite with the foreign tables.

    Yields:
        AsyncSession: A session bound to a fresh in-memory database.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(ForeignBase.metadata.create_all)
        await connection.run_sync(
            lambda sync: AuditLog.__table__.create(sync),
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


def _coupons(session: AsyncSession) -> BaseRepository[Coupon, object, int]:
    """Build the integer-keyed coupon repository.

    Args:
        session (AsyncSession): The session to bind.

    Returns:
        BaseRepository[Coupon, object, int]: The repository.
    """
    return BaseRepository(session, model=Coupon)


class TestConstruction:
    def test_accepts_foreign_declarative_model(
        self, foreign_session: AsyncSession
    ) -> None:
        assert _coupons(foreign_session).model is Coupon

    def test_refuses_unmapped_class(self, foreign_session: AsyncSession) -> None:
        with pytest.raises(TypeError, match="must be a mapped SQLAlchemy class"):
            BaseRepository(foreign_session, model=NotMapped)  # type: ignore[type-var]

    def test_refuses_model_without_created_at(
        self, foreign_session: AsyncSession
    ) -> None:
        with pytest.raises(TypeError, match="missing: created_at"):
            BaseRepository(foreign_session, model=NoTimestamp)


class TestIntegerKeyCrud:
    async def test_add_get_by_id_update_delete(
        self, foreign_session: AsyncSession
    ) -> None:
        repo = _coupons(foreign_session)
        created = await repo.add(Coupon(code="A"))
        assert created.id == 1
        fetched = await repo.get_by_id(1)
        assert fetched.code == "A"
        fetched.uses = 3
        await repo.update(fetched)
        assert (await repo.get_by_id(1)).uses == 3
        assert await repo.resolve(1) is fetched
        await repo.delete(1)
        with pytest.raises(NotFoundException):
            await repo.get_by_id(1)

    async def test_list_paginate_and_cursor(
        self, foreign_session: AsyncSession
    ) -> None:
        repo = _coupons(foreign_session)
        await repo.add_all([Coupon(code=f"C{index}") for index in range(5)])
        assert len(await repo.list()) == 5
        page = await repo.paginate(page=1, page_size=2)
        assert page["total"] == 5
        assert len(page["items"]) == 2
        first = await repo.cursor_paginate(limit=2, order_by="id", ascending=True)
        assert [row.id for row in first["items"]] == [1, 2]
        second = await repo.cursor_paginate(
            cursor=first["next_cursor"], limit=2, order_by="id", ascending=True
        )
        assert [row.id for row in second["items"]] == [3, 4]

    async def test_exists_excluding_and_delete_batch(
        self, foreign_session: AsyncSession
    ) -> None:
        repo = _coupons(foreign_session)
        await repo.add_all([Coupon(code="X"), Coupon(code="Y")])
        assert await repo.exists_excluding({"code": "X"}, exclude_id=1) is False
        assert await repo.exists_excluding({"code": "X"}, exclude_id=2) is True
        assert await repo.delete_batch([1, 2]) == 2
        assert await repo.count() == 0

    async def test_bulk_upsert_returns_integer_ids(
        self, foreign_session: AsyncSession
    ) -> None:
        repo = _coupons(foreign_session)
        ids = await repo.bulk_upsert(
            [{"code": "U1", "uses": 1}, {"code": "U2", "uses": 2}],
            conflict_columns=["code"],
            returning_ids=True,
        )
        assert sorted(ids) == [1, 2]
        await repo.bulk_upsert(
            [{"code": "U1", "uses": 9}],
            conflict_columns=["code"],
            update_columns=["uses"],
        )
        assert (await repo.get({"code": "U1"})).uses == 9


class TestActiveFlag:
    async def test_soft_delete_without_is_active_explains(
        self, foreign_session: AsyncSession
    ) -> None:
        repo = _coupons(foreign_session)
        await repo.add(Coupon(code="A"))
        with pytest.raises(TypeError, match="does not map an `is_active` column"):
            await repo.soft_delete(1)
        with pytest.raises(TypeError, match=r"BaseRepository\.restore"):
            await repo.restore(1)

    async def test_soft_delete_and_restore_with_own_is_active(
        self, foreign_session: AsyncSession
    ) -> None:
        repo: BaseRepository[Flagged, object, int] = BaseRepository(
            foreign_session, model=Flagged
        )
        await repo.add(Flagged())
        assert (await repo.restore(1)).is_active is True
        assert (await repo.soft_delete(1)).is_active is False


class TestAudit:
    async def test_audited_write_refuses_foreign_model(
        self, foreign_session: AsyncSession
    ) -> None:
        repo: BaseRepository[Coupon, object, int] = BaseRepository(
            foreign_session, model=Coupon, audit_model=AuditLog
        )
        with pytest.raises(TypeError, match="record the change with record_event"):
            await repo.add_audited(Coupon(code="A"))

    async def test_record_event_works_on_foreign_model(
        self, foreign_session: AsyncSession
    ) -> None:
        repo: BaseRepository[Coupon, object, int] = BaseRepository(
            foreign_session, model=Coupon, audit_model=AuditLog
        )
        coupon = await repo.add(Coupon(code="A"))
        entry = await repo.record_event("coupon.redeemed", subject=coupon)
        await repo.commit()
        assert entry.entity_id == "1"
        assert entry.event == "coupon.redeemed"


TYPING_SNIPPET: str = """\
from uuid import uuid4

from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.db import (
    BaseModel,
    BaseRepository,
    IntegerPrimaryKeyMixin,
    NaiveTimestampMixin,
)


class Base(DeclarativeBase):
    pass


class Coupon(IntegerPrimaryKeyMixin, NaiveTimestampMixin, Base):
    __tablename__ = "coupon"

    code: Mapped[str] = mapped_column(String(16))


class Widget(BaseModel):
    name: Mapped[str] = mapped_column(String(16))


class CouponRepository(BaseRepository[Coupon, object, int]):
    pass


class WidgetRepository(BaseRepository[Widget]):
    pass


async def use(session: AsyncSession) -> None:
    coupons = CouponRepository(session, model=Coupon)
    await coupons.get_by_id(1)
    await coupons.get_by_id(uuid4())
    widgets = WidgetRepository(session, model=Widget)
    await widgets.get_by_id(uuid4())
    await widgets.get_by_id(1)
"""
"""Consumer module: lines 40 and 43 (the mismatched keys) are the only errors."""


def test_type_checker_binds_the_key_type(tmp_path: Path) -> None:
    """``BaseRepository[M, R, int]`` refuses a UUID; the default refuses an int.

    The snippet declares the repositories before anything reads the
    models' ``Mapped[...]`` annotations, the order that made a protocol
    with ``id``/``created_at`` properties reject ``BaseModel`` itself.

    Args:
        tmp_path (Path): pytest's per-test temporary directory.
    """
    mypy_api = pytest.importorskip("mypy.api", reason="mypy is a dev-group dependency")
    module = tmp_path / "consumer_repository.py"
    module.write_text(TYPING_SNIPPET, encoding="utf-8")
    digest: str = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-repo-pk"
    stdout, _stderr, _status = mypy_api.run(
        [
            str(module),
            "--strict",
            "--no-error-summary",
            "--hide-error-context",
            "--no-color-output",
            "--show-error-codes",
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
        ]
    )
    found: set[tuple[int, str]] = set()
    for line in stdout.splitlines():
        match = ERROR_LINE.search(line)
        if match is not None:
            found.add((int(match.group(1)), match.group(2)))
    assert found == {(40, "arg-type"), (43, "arg-type")}, stdout
