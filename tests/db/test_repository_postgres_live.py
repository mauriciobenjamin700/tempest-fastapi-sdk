"""``delete_conflict_exception``, ``count_by`` and ``seed_missing`` on PostgreSQL.

The SQLite tests cover the rules (#1248, #1251, #1200). What SQLite cannot
show is a native ``ENUM`` type, whose ``GROUP BY`` returns the database's own
label, and a foreign key refused inside a transaction that asyncpg then aborts.

PostgreSQL comes from ``TEST_POSTGRES_URL`` when it is set, otherwise from a
``postgres:16-alpine`` container of this module's own name and port. The
``docker`` marker keeps it out of the default run; ``make test-docker`` adds it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from enum import Enum
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import Enum as SQLEnum
from sqlalchemy import ForeignKey, String, Table, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel, BaseRepository, ConflictException
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import seed_missing

pytestmark = pytest.mark.docker

POSTGRES_IMAGE: str = "postgres:16-alpine"
POSTGRES_CONTAINER: str = "tempest-repository-live"
POSTGRES_PORT: int = 55489


class _LiveStateEnum(BaseStrEnum):
    """Stored by value in a native type."""

    OPEN = "open"
    CLOSED = "closed"


class _LiveChannelEnum(Enum):
    """Stored by name in a native type."""

    WEB = 1
    STORE = 2


class _LiveShelfModel(BaseModel):
    """Parent row, with one native enum per way of storing it."""

    __tablename__ = "live_shelf"

    name: Mapped[str] = mapped_column(String(50), nullable=False)
    state: Mapped[_LiveStateEnum] = mapped_column(nullable=False)
    channel: Mapped[_LiveChannelEnum] = mapped_column(SQLEnum(_LiveChannelEnum))


class _LiveBookModel(BaseModel):
    """Child row that keeps its shelf from being deleted."""

    __tablename__ = "live_book"

    shelf_id: Mapped[UUID] = mapped_column(
        ForeignKey("live_shelf.id", ondelete="RESTRICT"), nullable=False
    )


class _ShelfInUseException(ConflictException):
    """The domain 409 a service wires in."""

    code: str = "SHELF_IN_USE"


TABLES: list[Table] = [
    _LiveShelfModel.__table__,  # type: ignore[list-item]
    _LiveBookModel.__table__,  # type: ignore[list-item]
]


@pytest.fixture(scope="module")
def postgres_url() -> Iterator[str]:
    """Yield a PostgreSQL URL: ``TEST_POSTGRES_URL`` or a fresh container.

    Yields:
        str: An async SQLAlchemy URL.
    """
    configured = os.environ.get("TEST_POSTGRES_URL")
    if configured:
        yield configured
        return
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    started = subprocess.run(
        [
            *("docker", "run", "-d", "--rm", "--name", POSTGRES_CONTAINER),
            *("-e", "POSTGRES_PASSWORD=probe", "-e", "POSTGRES_DB=probe"),
            *("-p", f"127.0.0.1:{POSTGRES_PORT}:5432", POSTGRES_IMAGE),
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"could not start {POSTGRES_IMAGE}: {started.stderr.strip()}")
    try:
        probe = [
            *("docker", "exec", POSTGRES_CONTAINER),
            *("pg_isready", "-h", "127.0.0.1", "-U", "postgres"),
        ]
        for _ in range(60):
            if subprocess.run(probe, capture_output=True).returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.skip("postgres never became ready")
        yield f"postgresql+asyncpg://postgres:probe@127.0.0.1:{POSTGRES_PORT}/probe"
    finally:
        subprocess.run(["docker", "rm", "-f", POSTGRES_CONTAINER], capture_output=True)


@pytest_asyncio.fixture
async def live_session(postgres_url: str) -> AsyncIterator[AsyncSession]:
    """Yield a session over freshly created tables.

    Args:
        postgres_url (str): The server.

    Yields:
        AsyncSession: The session.
    """
    engine = create_async_engine(postgres_url)
    async with engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all, tables=TABLES)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(BaseModel.metadata.drop_all, tables=TABLES)
        await engine.dispose()


def _shelf(name: str, state: _LiveStateEnum) -> _LiveShelfModel:
    return _LiveShelfModel(name=name, state=state, channel=_LiveChannelEnum.STORE)


async def test_delete_conflict(live_session: AsyncSession) -> None:
    """The configured class, then the raw error, then a session that works."""
    shelf = _shelf("a", _LiveStateEnum.OPEN)
    live_session.add(shelf)
    await live_session.flush()
    live_session.add(_LiveBookModel(shelf_id=shelf.id))
    await live_session.commit()
    shelf_id = shelf.id
    configured = BaseRepository(
        live_session,
        model=_LiveShelfModel,
        delete_conflict_exception=_ShelfInUseException,
    )
    plain = BaseRepository(live_session, model=_LiveShelfModel)

    with pytest.raises(_ShelfInUseException):
        await configured.delete(shelf_id)
    with pytest.raises(_ShelfInUseException):
        await configured.delete_many({"id": shelf_id})
    with pytest.raises(IntegrityError):
        await plain.delete(shelf_id)
    assert await plain.count() == 1


async def test_count_by_on_native_enums(live_session: AsyncSession) -> None:
    """The label the server groups by is read back as the member."""
    live_session.add_all(
        [_shelf("a", _LiveStateEnum.OPEN), _shelf("b", _LiveStateEnum.OPEN)]
    )
    await live_session.commit()
    repo = BaseRepository(live_session, model=_LiveShelfModel)

    assert await repo.count_by(_LiveShelfModel.state, _LiveStateEnum) == {
        _LiveStateEnum.OPEN: 2,
        _LiveStateEnum.CLOSED: 0,
    }
    assert await repo.count_by(_LiveShelfModel.channel, _LiveChannelEnum) == {
        _LiveChannelEnum.WEB: 0,
        _LiveChannelEnum.STORE: 2,
    }


async def test_a_label_only_the_database_has(live_session: AsyncSession) -> None:
    """``ALTER TYPE ... ADD VALUE`` ran before the code learned the value."""
    type_name = _LiveShelfModel.__table__.c.state.type.name  # type: ignore[attr-defined]
    await live_session.execute(text(f"ALTER TYPE {type_name} ADD VALUE 'archived'"))
    await live_session.commit()
    live_session.add_all(
        [_shelf("a", _LiveStateEnum.OPEN), _shelf("b", _LiveStateEnum.OPEN)]
    )
    await live_session.flush()
    await live_session.execute(
        text("UPDATE live_shelf SET state = 'archived' WHERE name = 'b'")
    )
    await live_session.commit()
    repo = BaseRepository(live_session, model=_LiveShelfModel)

    with pytest.raises(ValueError, match=r"'archived' \(1\)"):
        await repo.count_by(_LiveShelfModel.state, _LiveStateEnum)
    counts = await repo.count_by(
        _LiveShelfModel.state, _LiveStateEnum, unknown="ignore"
    )
    assert counts == {_LiveStateEnum.OPEN: 1, _LiveStateEnum.CLOSED: 0}


async def test_seed_missing_with_a_native_enum_key(live_session: AsyncSession) -> None:
    """Text from a fixture matches the stored member."""
    live_session.add(_shelf("A", _LiveStateEnum.OPEN))
    await live_session.commit()

    report = await seed_missing(
        live_session,
        _LiveShelfModel,
        [
            {"name": "a", "state": "open", "channel": _LiveChannelEnum.WEB},
            {"name": "a", "state": "closed", "channel": _LiveChannelEnum.WEB},
        ],
        key=("name", "state"),
        case_insensitive=True,
    )

    assert report.skipped == ("a / open",)
    assert report.created == ("a / closed",)
