"""Finding the repeated query and its line: tests, requests, tasks (#1341, #1343)."""

from __future__ import annotations

import asyncio
import logging
import sysconfig
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import ForeignKey, create_engine, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    selectinload,
)

from tempest_fastapi_sdk.api.middlewares import SlowRequestMiddleware, SlowRequestSample
from tempest_fastapi_sdk.db import (
    BaseRepository,
    QueryCounter,
    current_repeated_queries,
    record_queries,
    track_queries,
)
from tempest_fastapi_sdk.db.query_recorder import _is_project_file, normalize_statement
from tempest_fastapi_sdk.testing import (
    assert_max_queries,
    assert_no_repeated_queries,
    create_test_engine,
)

HERE: str = Path(__file__).name


class Base(DeclarativeBase):
    """Tables of this module."""


class Author(Base):
    """A parent row."""

    __tablename__ = "nplus_author"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    name: Mapped[str]
    books: Mapped[list[Book]] = relationship()


class Book(Base):
    """A child row."""

    __tablename__ = "nplus_book"
    id: Mapped[int] = mapped_column(primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("nplus_author.id"))


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    """Hold four authors with a book each.

    Yields:
        AsyncEngine: The engine.
    """
    it = create_test_engine()
    async with it.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with AsyncSession(it) as session:
        session.add_all(
            Author(id=i, name=f"secret-{i}", books=[Book(id=i)]) for i in range(1, 5)
        )
        await session.commit()
    yield it
    await it.dispose()


async def find_author(session: AsyncSession, author_id: int) -> Author | None:
    """Read one author, as a repository method does.

    Args:
        session (AsyncSession): The session.
        author_id (int): The id.

    Returns:
        Author | None: The author.
    """
    found: Author | None = await session.scalar(
        select(Author).where(Author.id == author_id)
    )
    return found


async def list_one_by_one(session: AsyncSession) -> None:
    """Read each author in a loop: the N+1.

    Args:
        session (AsyncSession): The session.
    """
    for author_id in range(1, 5):
        await find_author(session, author_id)


class TestAssertNoRepeated:
    async def test_names_the_query_and_both_lines(self, engine: AsyncEngine) -> None:
        with pytest.raises(AssertionError) as caught:
            async with AsyncSession(engine) as session:
                with assert_no_repeated_queries(engine):
                    await list_one_by_one(session)
        message = str(caught.value)
        assert "4x in" in message
        assert "WHERE nplus_author.id = ?" in message
        lines = [line for line in message.splitlines() if "    at " in line]
        assert [line.rsplit(" ", 1)[1] for line in lines[:2]] == [
            "find_author",
            "list_one_by_one",
        ]
        assert all(HERE in line for line in lines)

    async def test_selectinload_passes(self, engine: AsyncEngine) -> None:
        async with AsyncSession(engine) as session:
            with assert_no_repeated_queries(engine) as recording:
                query = select(Author).options(selectinload(Author.books))
                assert len((await session.scalars(query)).all()) == 4
        assert recording.count == 2

    async def test_three_separate_lines_are_not_a_loop(
        self, engine: AsyncEngine
    ) -> None:
        async with AsyncSession(engine) as session:
            with assert_no_repeated_queries(engine):
                await find_author(session, 1)
                await find_author(session, 2)
                await find_author(session, 3)

    async def test_gather_over_an_sdk_repository(self, engine: AsyncEngine) -> None:
        """No line of the project is in the task's stack; it still counts."""

        async def one(author_id: int) -> None:
            async with AsyncSession(engine) as session:
                await session.get(Author, author_id)

        with (
            pytest.raises(AssertionError, match="4x"),
            assert_no_repeated_queries(engine),
        ):
            for author_id in range(1, 5):
                await asyncio.create_task(one(author_id))

    async def test_sdk_frames_are_not_the_origin(self, engine: AsyncEngine) -> None:
        async with AsyncSession(engine) as session:
            repository: BaseRepository[Author] = BaseRepository(session, model=Author)
            with record_queries(engine) as recording:
                for author_id in range(1, 5):
                    await repository.get_or_none({"id": author_id})
        (query,) = recording.repeated()
        assert query.count == 4
        assert HERE in query.origin[0]

    async def test_a_lazy_load_on_a_sync_engine(self) -> None:
        sync_engine = create_engine("sqlite://")
        Base.metadata.create_all(sync_engine)
        with Session(sync_engine) as session:
            session.add_all(Author(id=i, name="a") for i in range(1, 5))
            session.commit()
            with record_queries(sync_engine) as recording:
                for author in session.scalars(select(Author)).all():
                    assert author.books == []
        (query,) = recording.repeated()
        assert "nplus_book" in query.statement
        assert query.total_ms > 0
        sync_engine.dispose()

    async def test_the_error_of_the_block_is_the_one_raised(
        self, engine: AsyncEngine
    ) -> None:
        async with AsyncSession(engine) as session:
            with pytest.raises(KeyError), assert_no_repeated_queries(engine):
                await list_one_by_one(session)
                raise KeyError("mine")

    async def test_listeners_are_removed(self, engine: AsyncEngine) -> None:
        with record_queries(engine) as recording:
            pass
        async with AsyncSession(engine) as session:
            await find_author(session, 1)
        assert recording.count == 0

    @pytest.mark.parametrize("bad", [0, 1])
    def test_min_repeats_is_checked_before_the_block(
        self, engine: AsyncEngine, bad: int
    ) -> None:
        with (
            pytest.raises(ValueError, match="min_repeats"),
            assert_no_repeated_queries(engine, min_repeats=bad),
        ):
            pytest.fail("the block ran")


class TestAssertMax:
    async def test_counts_statements_but_not_savepoints(
        self, engine: AsyncEngine
    ) -> None:
        async with AsyncSession(engine) as session:
            with assert_max_queries(engine, 1) as recording:
                async with session.begin_nested():
                    await find_author(session, 1)
            assert recording.count == 1
            with (
                pytest.raises(AssertionError, match="1 statements, at most 0"),
                assert_max_queries(engine, 0),
            ):
                await find_author(session, 1)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("a IN (?, ?)", "a IN (?, ?, ?)"),
        ("a IN (%(a_1)s, %(a_2)s)", "a IN (%(a_1)s)"),
        ("a IN ($1::UUID, $2::UUID)", "a IN ($1::UUID)"),
        ("a IN ($1::VARCHAR(9), $2::VARCHAR(9))", "a IN ($1::VARCHAR(9))"),
        ("INSERT INTO t (a) VALUES (?), (?)", "INSERT INTO t (a) VALUES (?)"),
        ("a = 'x''y'\n  AND b = 10", "a = 'z' AND b = 2.5"),
    ],
)
def test_values_do_not_tell_queries_apart(one: str, other: str) -> None:
    assert normalize_statement(one) == normalize_statement(other)


def test_columns_and_names_with_digits_do() -> None:
    assert normalize_statement("SELECT t1.a2 FROM t1") == "SELECT t1.a2 FROM t1"


def test_the_command_that_runs_the_project_is_not_the_project() -> None:
    assert not _is_project_file(f"{sysconfig.get_path('scripts')}/tempest")
    assert _is_project_file("/srv/app/src/server.py")


async def test_no_value_reaches_the_report(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session:
        with record_queries(engine) as recording:
            for name in ("secret-1", "secret-2", "secret-3"):
                await session.scalars(select(Author).where(Author.name == name))
                await session.execute(
                    text(f"SELECT 1 FROM nplus_author WHERE name = '{name}'")
                )
    repeated = recording.repeated()
    assert len(repeated) == 2
    assert "secret" not in "".join(str(query) for query in repeated)


@contextmanager
def counting(engine: AsyncEngine, limit: int | None) -> Iterator[None]:
    """Attach a counter for the block.

    Args:
        engine (AsyncEngine): The engine.
        limit (int | None): ``warn_repeated``.

    Yields:
        None: With the counter attached.
    """
    counter = QueryCounter(engine, warn_repeated=limit)
    counter.attach()
    try:
        yield
    finally:
        counter.detach()


class TestWarnRepeated:
    async def test_one_warning_per_query_and_scope(
        self, engine: AsyncEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        async with AsyncSession(engine) as session:
            with counting(engine, 3), track_queries():
                await list_one_by_one(session)
                (query,) = current_repeated_queries()
        assert (query.count, query.total_ms > 0) == (4, True)
        (record,) = caplog.records
        assert record.levelno == logging.WARNING
        assert "repeated 3 times" in record.message
        assert "find_author" in record.message and "list_one_by_one" in record.message
        assert "secret" not in record.message

    async def test_off_by_default_and_reads_no_stack(
        self,
        engine: AsyncEngine,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "tempest_fastapi_sdk.db.query_counter.query_origin",
            lambda: pytest.fail("read the stack"),
        )
        async with AsyncSession(engine) as session:
            with counting(engine, None), track_queries():
                await list_one_by_one(session)
                assert current_repeated_queries() == []
        assert caplog.records == []

    def test_limit_below_two_is_refused(self, engine: AsyncEngine) -> None:
        with pytest.raises(ValueError, match="warn_repeated"):
            QueryCounter(engine, warn_repeated=1)

    async def test_slow_request_sample_carries_them(self, engine: AsyncEngine) -> None:
        samples: list[SlowRequestSample] = []
        app = FastAPI()
        app.add_middleware(
            SlowRequestMiddleware, threshold_ms=0, on_slow=samples.append
        )

        @app.get("/authors")
        async def authors() -> None:
            """Run the N+1."""
            async with AsyncSession(engine) as session:
                await list_one_by_one(session)

        with counting(engine, 3):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                await client.get("/authors")
        (query,) = samples[0].repeated_queries
        assert query.count == 4
        assert [line.rsplit(" ", 1)[1] for line in query.origin] == [
            "find_author",
            "list_one_by_one",
            "authors",
        ]
