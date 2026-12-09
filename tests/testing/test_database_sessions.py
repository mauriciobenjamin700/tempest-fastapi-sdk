"""How ``create_test_engine`` behaves when a test opens several sessions.

An in-memory engine hands every session the same connection. That is what
lets sequential sessions see each other's committed rows, and it is also why
two sessions whose transactions overlap are not isolated. A file URL gives
each session its own connection.
"""

from pathlib import Path

import pytest
from sqlalchemy import String, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.pool import AsyncAdaptedQueuePool, StaticPool

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.testing import (
    create_test_engine,
    create_test_session_factory,
    init_test_metadata,
)


class SessionProbe(BaseModel):
    __tablename__ = "session_probe_for_testing_helpers"
    label: Mapped[str] = mapped_column(String(32), nullable=False)


async def _seed(engine: AsyncEngine) -> None:
    """Create the tables and commit one ``SessionProbe`` row.

    Args:
        engine (AsyncEngine): The engine under test.
    """
    await init_test_metadata(engine)
    factory = create_test_session_factory(engine)
    async with factory() as session:
        session.add(SessionProbe(label="before"))
        await session.commit()


async def _overlap(engine: AsyncEngine) -> str | None:
    """Run a write whose transaction overlaps another session's read.

    A reader selects, a writer updates without committing, the reader
    closes, then the writer commits.

    Args:
        engine (AsyncEngine): The engine under test.

    Returns:
        str | None: The label a fresh session reads back afterwards.
    """
    factory = create_test_session_factory(engine)
    reader = factory()
    writer = factory()
    await reader.execute(select(SessionProbe))
    await writer.execute(update(SessionProbe).values(label="after"))
    await reader.close()
    await writer.commit()
    await writer.close()
    async with factory() as check:
        return (await check.execute(select(SessionProbe.label))).scalar()


class TestInMemory:
    async def test_uses_a_single_shared_connection(self) -> None:
        engine = create_test_engine()
        try:
            assert isinstance(engine.pool, StaticPool)
        finally:
            await engine.dispose()

    async def test_sequential_sessions_see_committed_rows(self) -> None:
        engine = create_test_engine()
        try:
            await _seed(engine)
            factory = create_test_session_factory(engine)
            async with factory() as session:
                labels = (await session.execute(select(SessionProbe.label))).all()
            assert [row.label for row in labels] == ["before"]
        finally:
            await engine.dispose()

    async def test_overlapping_sessions_are_not_isolated(self) -> None:
        """The overlap fails instead of committing the write."""
        engine = create_test_engine()
        try:
            await _seed(engine)
            with pytest.raises(
                OperationalError,
                match="cannot start a transaction within a transaction",
            ):
                await _overlap(engine)
        finally:
            await engine.dispose()


class TestFile:
    async def test_gives_each_session_its_own_connection(self, tmp_path: Path) -> None:
        engine = create_test_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
        try:
            assert isinstance(engine.pool, AsyncAdaptedQueuePool)
        finally:
            await engine.dispose()

    async def test_overlapping_sessions_keep_the_write(self, tmp_path: Path) -> None:
        engine = create_test_engine(f"sqlite+aiosqlite:///{tmp_path}/test.db")
        try:
            await _seed(engine)
            assert await _overlap(engine) == "after"
        finally:
            await engine.dispose()
