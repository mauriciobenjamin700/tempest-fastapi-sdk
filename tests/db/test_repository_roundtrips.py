"""Statements :class:`BaseRepository` inserts and pagination emit (#952).

``add``/``add_all`` used to ``session.refresh`` every row after the
commit — 100 ``SELECT`` statements for a 100-row batch — and
``paginate`` counted a subquery that kept its ``ORDER BY``. These tests
count what reaches the cursor through ``before_cursor_execute``.
"""

from collections.abc import AsyncGenerator, Iterator
from contextlib import contextmanager
from typing import Any, cast

import pytest
import pytest_asyncio
from sqlalchemy import ForeignKey, Integer, String, event, inspect, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstanceState, Mapped, mapped_column, relationship

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository


class RoundtripRow(BaseModel):
    __tablename__ = "roundtrip_row"

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        server_default=text("'server'"),
    )


class RoundtripParent(BaseModel):
    __tablename__ = "roundtrip_parent"

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    children: Mapped[list["RoundtripChild"]] = relationship(lazy="selectin")


class RoundtripChild(BaseModel):
    __tablename__ = "roundtrip_child"

    parent_id: Mapped[Any] = mapped_column(
        ForeignKey("roundtrip_parent.id"),
        nullable=False,
    )


class Recorder:
    """Collects every SQL statement an engine sends to the cursor."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def __call__(self, *args: Any, **_kwargs: Any) -> None:
        self.statements.append(str(args[2]))

    @property
    def selects(self) -> list[str]:
        return [s for s in self.statements if s.lstrip().upper().startswith("SELECT")]


@contextmanager
def recording(engine: AsyncEngine) -> Iterator[Recorder]:
    recorder = Recorder()
    event.listen(engine.sync_engine, "before_cursor_execute", recorder)
    try:
        yield recorder
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", recorder)


def rows(count: int, prefix: str = "r") -> list[RoundtripRow]:
    return [
        RoundtripRow(name=f"{prefix}{index}", category=f"c{index % 3}")
        for index in range(count)
    ]


def assert_loaded(model: object) -> None:
    state = cast("InstanceState[object]", inspect(model))
    unloaded = state.unloaded
    assert not unloaded, f"attributes left unloaded: {sorted(unloaded)}"


@pytest_asyncio.fixture
async def expiring_session(
    db: AsyncDatabaseManager,
) -> AsyncGenerator[AsyncSession]:
    """A session that expires every instance on commit, unlike the SDK's."""
    assert db._engine is not None
    maker = async_sessionmaker(db._engine, expire_on_commit=True)
    async with maker() as session:
        yield session


class TestInsertRoundTrips:
    async def test_add_all_emits_no_select_per_row(
        self, db: AsyncDatabaseManager, session: AsyncSession
    ) -> None:
        assert db._engine is not None
        repo = BaseRepository(session, model=RoundtripRow)
        batch = rows(100)
        with recording(db._engine) as recorder:
            await repo.add_all(batch)
        assert recorder.selects == []
        for model in batch:
            assert_loaded(model)
            assert model.label == "server"

    async def test_add_emits_no_select(
        self, db: AsyncDatabaseManager, session: AsyncSession
    ) -> None:
        assert db._engine is not None
        repo = BaseRepository(session, model=RoundtripRow)
        model = RoundtripRow(name="solo", category="c")
        with recording(db._engine) as recorder:
            await repo.add(model)
        assert recorder.selects == []
        assert_loaded(model)
        assert model.created_at is not None

    async def test_expired_batch_reloads_in_one_select(
        self, db: AsyncDatabaseManager, expiring_session: AsyncSession
    ) -> None:
        assert db._engine is not None
        repo = BaseRepository(expiring_session, model=RoundtripRow)
        batch = rows(100, prefix="e")
        with recording(db._engine) as recorder:
            await repo.add_all(batch)
        assert len(recorder.selects) == 1
        for index, model in enumerate(batch):
            assert_loaded(model)
            assert model.name == f"e{index}"
            assert model.label == "server"

    async def test_expired_single_row_is_refreshed(
        self, db: AsyncDatabaseManager, expiring_session: AsyncSession
    ) -> None:
        assert db._engine is not None
        repo = BaseRepository(expiring_session, model=RoundtripRow)
        model = RoundtripRow(name="lone", category="c")
        with recording(db._engine) as recorder:
            await repo.add(model)
        assert len(recorder.selects) == 1
        assert_loaded(model)

    async def test_eager_relationship_is_still_loaded(
        self, session: AsyncSession
    ) -> None:
        repo = BaseRepository(session, model=RoundtripParent)
        parents = await repo.add_all(
            [RoundtripParent(name="a"), RoundtripParent(name="b")]
        )
        for parent in parents:
            assert_loaded(parent)
            assert parent.children == []

    async def test_reloaded_rows_are_the_same_instances(
        self, expiring_session: AsyncSession
    ) -> None:
        repo = BaseRepository(expiring_session, model=RoundtripRow)
        batch = rows(3, prefix="s")
        returned = await repo.add_all(batch)
        assert returned is batch
        stored = (await expiring_session.execute(select(RoundtripRow))).scalars()
        assert {id(model) for model in stored} == {id(model) for model in batch}


class CompositeRow(BaseModel):
    __tablename__ = "roundtrip_composite"

    tenant: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False)


class TestPaginateCount:
    @pytest_asyncio.fixture
    async def seeded(self, session: AsyncSession) -> BaseRepository[RoundtripRow]:
        repo = BaseRepository(session, model=RoundtripRow)
        await repo.add_all(rows(25, prefix="p"))
        return repo

    async def test_count_drops_order_by(
        self, db: AsyncDatabaseManager, seeded: BaseRepository[RoundtripRow]
    ) -> None:
        assert db._engine is not None
        with recording(db._engine) as recorder:
            page = await seeded.paginate(page=2, page_size=10, order_by="name")
        count_sql = next(s for s in recorder.selects if "count(" in s.lower())
        assert "ORDER BY" not in count_sql.upper()
        assert page["total"] == 25
        assert [item.name for item in page["items"]] == sorted(
            f"p{index}" for index in range(25)
        )[10:20]

    async def test_count_drops_caller_order_by(
        self, db: AsyncDatabaseManager, seeded: BaseRepository[RoundtripRow]
    ) -> None:
        assert db._engine is not None
        query = select(RoundtripRow).order_by(RoundtripRow.category)
        with recording(db._engine) as recorder:
            page = await seeded.paginate(query=query, filters={"category": "c1"})
        count_sql = next(s for s in recorder.selects if "count(" in s.lower())
        assert "ORDER BY" not in count_sql.upper()
        assert page["total"] == 8

    async def test_count_keeps_order_by_under_limit(
        self, db: AsyncDatabaseManager, seeded: BaseRepository[RoundtripRow]
    ) -> None:
        assert db._engine is not None
        query = select(RoundtripRow).order_by(RoundtripRow.name).limit(5)
        with recording(db._engine) as recorder:
            page = await seeded.paginate(query=query, page_size=50)
        count_sql = next(s for s in recorder.selects if "count(" in s.lower())
        assert "ORDER BY" in count_sql.upper()
        assert page["total"] == 5

    async def test_count_of_distinct_query(
        self, seeded: BaseRepository[RoundtripRow]
    ) -> None:
        query = (
            select(RoundtripRow)
            .where(RoundtripRow.name.in_(["p1", "p2", "p3"]))
            .distinct()
            .order_by(RoundtripRow.name)
        )
        page = await seeded.paginate(query=query, order_by="name")
        assert page["total"] == 3
        assert [item.name for item in page["items"]] == ["p1", "p2", "p3"]


@pytest.mark.parametrize("count", [1, 3])
async def test_composite_key_falls_back_to_refresh(
    db: AsyncDatabaseManager, expiring_session: AsyncSession, count: int
) -> None:
    assert db._engine is not None
    repo = BaseRepository(expiring_session, model=CompositeRow)
    batch = [CompositeRow(tenant=1, code=f"k{index}") for index in range(count)]
    with recording(db._engine) as recorder:
        await repo.add_all(batch)
    assert len(recorder.selects) == count
    for index, model in enumerate(batch):
        assert_loaded(model)
        assert model.code == f"k{index}"


class TriggeredRow(BaseModel):
    __tablename__ = "roundtrip_triggered"

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    stamp: Mapped[str] = mapped_column(String(16), nullable=False, default="python")


class ReloadingRepository(BaseRepository[TriggeredRow]):
    reload_after_insert = True


class TestReloadAfterInsert:
    @pytest_asyncio.fixture
    async def triggered(self, session: AsyncSession) -> AsyncSession:
        await session.execute(
            text(
                "CREATE TRIGGER roundtrip_triggered_stamp AFTER INSERT ON "
                "roundtrip_triggered BEGIN UPDATE roundtrip_triggered "
                "SET stamp = 'trigger' WHERE id = NEW.id; END"
            )
        )
        await session.commit()
        return session

    async def test_default_keeps_the_value_it_sent(
        self, triggered: AsyncSession
    ) -> None:
        repo = BaseRepository(triggered, model=TriggeredRow)
        model = await repo.add(TriggeredRow(name="a"))
        assert model.stamp == "python"

    async def test_flag_rereads_trigger_writes_in_one_select(
        self, db: AsyncDatabaseManager, triggered: AsyncSession
    ) -> None:
        assert db._engine is not None
        repo = ReloadingRepository(triggered, model=TriggeredRow)
        batch = [TriggeredRow(name=f"t{index}") for index in range(50)]
        with recording(db._engine) as recorder:
            await repo.add_all(batch)
        assert len(recorder.selects) == 1
        assert {model.stamp for model in batch} == {"trigger"}

    async def test_flag_refreshes_a_single_add(self, triggered: AsyncSession) -> None:
        repo = ReloadingRepository(triggered, model=TriggeredRow)
        model = await repo.add(TriggeredRow(name="solo"))
        assert model.stamp == "trigger"
