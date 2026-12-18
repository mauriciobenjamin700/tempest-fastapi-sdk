"""Models, engines and sessions for the ``get_or_create`` / ``add_or_return`` tests.

Issues #1092 and #1093. Every behavior runs on a SQLite **file** and on a
real PostgreSQL: the concurrency cases need two connections with their
own transactions, and a shared in-memory database behind ``StaticPool``
is a single connection, so the "concurrent" sessions would be one
transaction and prove nothing.

PostgreSQL comes from ``TEST_POSTGRES_URL`` when it is set, otherwise
from a ``postgres:16-alpine`` container started once per package under
its own name and port. The ``postgres`` parameter carries the ``docker``
marker: the default run exercises SQLite and ``make test-docker`` adds
PostgreSQL.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import String, Table, UniqueConstraint, Uuid
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.db import TenantScopedRepository, enable_sqlite_savepoints

POSTGRES_IMAGE: str = "postgres:16-alpine"
POSTGRES_CONTAINER: str = "tempest-get-or-create-live"
POSTGRES_PORT: int = 55482

TENANT_A: UUID = uuid4()
TENANT_B: UUID = uuid4()


class FavoriteModel(BaseModel):
    """A user's favorite route: the unique pair from the #1092 report."""

    __tablename__ = "_goc_favorite"
    __table_args__ = (
        UniqueConstraint("user_ref", "route_ref", name="uq_goc_favorite"),
    )

    user_ref: Mapped[str] = mapped_column(String(32))
    route_ref: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(32))
    nickname: Mapped[str | None] = mapped_column(String(32), nullable=True)


class TenantTagModel(BaseModel):
    """A tag unique by name within a tenant."""

    __tablename__ = "_goc_tenant_tag"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_goc_tenant_tag"),)

    tenant_id: Mapped[UUID] = mapped_column(Uuid())
    name: Mapped[str] = mapped_column(String(32))


class SharedCodeModel(BaseModel):
    """A tenant row whose unique code does **not** include the tenant column."""

    __tablename__ = "_goc_shared_code"

    tenant_id: Mapped[UUID] = mapped_column(Uuid())
    code: Mapped[str] = mapped_column(String(32), unique=True)


class NoKeyModel(BaseModel):
    """A table with no unique key besides the primary key."""

    __tablename__ = "_goc_no_key"

    name: Mapped[str] = mapped_column(String(32))


class TwoKeysModel(BaseModel):
    """A table with two independent unique keys."""

    __tablename__ = "_goc_two_keys"

    email: Mapped[str] = mapped_column(String(64), unique=True)
    handle: Mapped[str] = mapped_column(String(32), unique=True)


TABLES: list[Table] = [
    FavoriteModel.__table__,  # type: ignore[list-item]
    TenantTagModel.__table__,  # type: ignore[list-item]
    SharedCodeModel.__table__,  # type: ignore[list-item]
    NoKeyModel.__table__,  # type: ignore[list-item]
    TwoKeysModel.__table__,  # type: ignore[list-item]
]

FAVORITE_KEY: list[str] = ["user_ref", "route_ref"]


def favorites(
    session: AsyncSession, *, autocommit: bool = True
) -> BaseRepository[FavoriteModel]:
    """Build the favorite repository.

    Args:
        session (AsyncSession): The session.
        autocommit (bool): Forwarded to :class:`BaseRepository`.

    Returns:
        BaseRepository[FavoriteModel]: The repository.
    """
    return BaseRepository(session, model=FavoriteModel, autocommit=autocommit)


def tenant_tags(
    session: AsyncSession, tenant_id: UUID
) -> TenantScopedRepository[TenantTagModel]:
    """Build the tag repository bound to one tenant.

    Args:
        session (AsyncSession): The session.
        tenant_id (UUID): The bound tenant.

    Returns:
        TenantScopedRepository[TenantTagModel]: The repository.
    """
    return TenantScopedRepository(session, model=TenantTagModel, tenant_id=tenant_id)


def shared_codes(
    session: AsyncSession, tenant_id: UUID
) -> TenantScopedRepository[SharedCodeModel]:
    """Build the shared-code repository bound to one tenant.

    Args:
        session (AsyncSession): The session.
        tenant_id (UUID): The bound tenant.

    Returns:
        TenantScopedRepository[SharedCodeModel]: The repository.
    """
    return TenantScopedRepository(session, model=SharedCodeModel, tenant_id=tenant_id)


@pytest.fixture(scope="package")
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
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    subprocess.run(["docker", "rm", "-f", POSTGRES_CONTAINER], capture_output=True)
    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            POSTGRES_CONTAINER,
            "-e",
            "POSTGRES_PASSWORD=probe",
            "-e",
            "POSTGRES_DB=probe",
            "-p",
            f"{POSTGRES_PORT}:5432",
            POSTGRES_IMAGE,
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"could not start {POSTGRES_IMAGE}: {started.stderr.strip()}")
    try:
        for _ in range(60):
            ready = subprocess.run(
                ["docker", "exec", POSTGRES_CONTAINER, "pg_isready", "-U", "postgres"],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.skip("postgres never became ready")
        time.sleep(1)
        yield f"postgresql+asyncpg://postgres:probe@127.0.0.1:{POSTGRES_PORT}/probe"
    finally:
        subprocess.run(["docker", "rm", "-f", POSTGRES_CONTAINER], capture_output=True)


@pytest_asyncio.fixture(
    params=["sqlite", pytest.param("postgres", marks=pytest.mark.docker)],
)
async def engine(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> AsyncIterator[AsyncEngine]:
    """Yield an engine with the test tables, on each dialect.

    Args:
        request (pytest.FixtureRequest): Carries the dialect parameter.
        tmp_path (Path): Directory for the SQLite file.

    Yields:
        AsyncEngine: The engine; the tables are dropped afterwards.
    """
    if request.param == "sqlite":
        built = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'goc.db'}")
        enable_sqlite_savepoints(built)
    else:
        built = create_async_engine(request.getfixturevalue("postgres_url"))
    async with built.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all, tables=TABLES)
        await connection.run_sync(BaseModel.metadata.create_all, tables=TABLES)
    yield built
    async with built.begin() as connection:
        await connection.run_sync(BaseModel.metadata.drop_all, tables=TABLES)
    await built.dispose()


@pytest.fixture
def maker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return a session factory that expires on commit, the SQLAlchemy default.

    Expiring on commit is the setting under which reading an attribute
    after the commit would lazy-load (``MissingGreenlet``), so every test
    runs under it.

    Args:
        engine (AsyncEngine): The engine.

    Returns:
        async_sessionmaker[AsyncSession]: The factory.
    """
    return async_sessionmaker(engine, expire_on_commit=True)


@pytest_asyncio.fixture
async def session(
    maker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Yield one session on the parametrized engine.

    Args:
        maker (async_sessionmaker[AsyncSession]): The factory.

    Yields:
        AsyncSession: The session.
    """
    async with maker() as opened:
        yield opened
