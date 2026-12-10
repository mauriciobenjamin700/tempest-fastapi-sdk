"""Database scenarios: the SDK repository against hand-written SQLAlchemy.

Every app opens one :class:`AsyncDatabaseManager` in its lifespan, the way a
service does, and takes the request session from the dependency
:func:`session_dependency_for` builds (the routes live at module level, so
FastAPI can resolve their postponed annotations). The same app serves both paths:

* ``/items/...`` goes through :class:`BaseRepository` (``get_by_id``,
  ``paginate``, ``add``);
* ``/raw/items/...`` runs the statements a developer would write without
  the repository, on the same session and model.

The difference between a ``db_*_repo_*`` scenario and its ``db_*_raw_*``
baseline is therefore what the repository adds per request. Two backends:
SQLite (a file, ``aiosqlite``, WAL) and PostgreSQL (``asyncpg``, the
container the runner starts).

Reads hit ``bench_item``, seeded once with :data:`SEED_ROWS` rows whose ids
and timestamps are deterministic, so a probe can name a fixed id and every
page holds the same rows. Writes go to ``bench_write``, so the inserts of
one scenario never change the table the reads measure.

With ``--workers > 1`` every worker runs the lifespan. Schema creation and
seeding happen under an exclusive ``flock`` on a file next to the SQLite
database (every worker lives on this machine), and seeding only runs when
the table is empty, so the first worker seeds and the others find it done.
"""

from __future__ import annotations

import asyncio
import fcntl
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query
from pydantic import Field
from sqlalchemy import Index, Integer, String, delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from scripts.bench.scenario import Probe, Scenario, ServiceName
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.db import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    session_dependency_for,
)
from tempest_fastapi_sdk.schemas import BasePaginationSchema

SEED_ROWS: int = 10_000
"""Rows in ``bench_item``."""

WRITE_TABLE_CAP: int = 200_000
"""``bench_write`` is emptied at startup once it holds more than this."""

SEED_CHUNK: int = 1_000
"""Rows per ``INSERT`` statement while seeding."""

SEED_EPOCH: datetime = datetime(2026, 1, 1, tzinfo=UTC)
"""``created_at`` of seed row 0; row ``i`` is ``i`` seconds later."""

PROBE_ROW: int = 5_000
"""Seed index the GET probes ask for."""

PROBE_PAGE: int = 10
"""Page the listing probes ask for."""

PROBE_PAGE_SIZE: int = 20
"""Page size the listing probes ask for."""

CREATE_BODY: str = '{"name": "widget", "quantity": 3}'
"""Body of the create probes."""


class BenchItemModel(BaseModel):
    """The read table: a typical small row.

    ``created_at`` is indexed, as in a service that lists by it: it is the
    column ``paginate`` orders by when ``order_by`` is ``None``.

    Attributes:
        name (str): Item name.
        quantity (int): Quantity.
    """

    __tablename__ = "bench_item"
    __table_args__ = (Index("ix_bench_item_created_at", "created_at"),)

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)


class BenchWriteModel(BaseModel):
    """The write table, same shape as :class:`BenchItemModel`.

    Attributes:
        name (str): Item name.
        quantity (int): Quantity.
    """

    __tablename__ = "bench_write"

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)


class ItemCreateSchema(BaseSchema):
    """Create payload.

    Attributes:
        name (str): Item name.
        quantity (int): Quantity.
    """

    name: str = Field(min_length=1, max_length=80)
    quantity: int = Field(ge=0)


class ItemResponseSchema(BaseSchema):
    """Row as the API answers it.

    Attributes:
        id (UUID): Primary key.
        name (str): Item name.
        quantity (int): Quantity.
        created_at (datetime): Creation time.
    """

    id: UUID
    name: str
    quantity: int
    created_at: datetime


ItemPageSchema = BasePaginationSchema[ItemResponseSchema]
"""Listing envelope."""


def seed_id(index: int) -> UUID:
    """Return the deterministic id of seed row ``index``.

    Args:
        index (int): Row index, ``0 <= index < SEED_ROWS``.

    Returns:
        UUID: ``UUID(int=index + 1)``.
    """
    return UUID(int=index + 1)


def sqlite_url() -> str:
    """Return the SQLite URL the scenarios share.

    ``BENCH_SQLITE_PATH`` overrides the default file under the temp dir.

    Returns:
        str: A ``sqlite+aiosqlite`` URL to a file.
    """
    default = Path(tempfile.gettempdir()) / "tfs-bench-db" / "bench.sqlite3"
    path = Path(os.environ.get("BENCH_SQLITE_PATH", str(default)))
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{path}"


def postgres_url() -> str:
    """Return the PostgreSQL URL the runner exported.

    Returns:
        str: ``BENCH_POSTGRES_URL``.

    Raises:
        RuntimeError: When the variable is missing (container not started).
    """
    url = os.environ.get("BENCH_POSTGRES_URL")
    if not url:
        raise RuntimeError("BENCH_POSTGRES_URL is not set; the scenario needs postgres")
    return url


def _lock_path(db: AsyncDatabaseManager) -> Path:
    """Return the lock file that serializes schema setup for one backend.

    Args:
        db (AsyncDatabaseManager): The manager being prepared.

    Returns:
        Path: A file in the temp dir, one per backend.
    """
    backend = "sqlite" if db.is_sqlite else "postgres"
    folder = Path(tempfile.gettempdir()) / "tfs-bench-db"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"setup-{backend}.lock"


async def prepare_database(db: AsyncDatabaseManager) -> None:
    """Create the tables and seed ``bench_item``, once across processes.

    Holds an exclusive ``flock`` for the whole setup, so concurrent workers
    run it one at a time; ``CREATE TABLE`` checks first and seeding only
    runs on an empty table, which makes every run after the first a no-op.
    ``bench_write`` is emptied when it outgrew :data:`WRITE_TABLE_CAP`, so a
    long run of create probes does not keep slowing the next one down.

    Args:
        db (AsyncDatabaseManager): A connected manager.
    """
    handle = _lock_path(db).open("a")
    try:
        await asyncio.to_thread(fcntl.flock, handle.fileno(), fcntl.LOCK_EX)
        tables = [
            BaseModel.metadata.tables[name] for name in ("bench_item", "bench_write")
        ]
        async with db.engine.begin() as conn:
            await conn.run_sync(
                lambda sync: BaseModel.metadata.create_all(sync, tables=tables)
            )
        async with db.transaction() as session:
            seeded = await session.scalar(
                select(func.count()).select_from(BenchItemModel)
            )
            if not seeded:
                for start in range(0, SEED_ROWS, SEED_CHUNK):
                    rows = [
                        {
                            "id": seed_id(i),
                            "name": f"item-{i}",
                            "quantity": i % 100,
                            "is_active": True,
                            "created_at": SEED_EPOCH + timedelta(seconds=i),
                            "updated_at": SEED_EPOCH + timedelta(seconds=i),
                        }
                        for i in range(start, min(start + SEED_CHUNK, SEED_ROWS))
                    ]
                    await session.execute(insert(BenchItemModel), rows)
            written = await session.scalar(
                select(func.count()).select_from(BenchWriteModel)
            )
            if (written or 0) > WRITE_TABLE_CAP:
                await session.execute(delete(BenchWriteModel))
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


_ACTIVE: dict[str, AsyncDatabaseManager] = {}
"""The manager of the app this process serves (one app per process)."""


def get_db() -> AsyncDatabaseManager:
    """Return the manager :func:`build_app` registered in this process.

    Returns:
        AsyncDatabaseManager: The manager.
    """
    return _ACTIVE["db"]


get_session = session_dependency_for(get_db)
"""Request-scoped session, the SDK's dependency for a lazily built manager."""

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def item_repository(
    session: SessionDep,
) -> BaseRepository[BenchItemModel, ItemResponseSchema, UUID]:
    """Build the read repository for this request.

    Args:
        session (AsyncSession): Request session.

    Returns:
        BaseRepository[BenchItemModel, ItemResponseSchema, UUID]: Repository.
    """
    return BaseRepository(session, model=BenchItemModel)


def write_repository(
    session: SessionDep,
) -> BaseRepository[BenchWriteModel, ItemResponseSchema, UUID]:
    """Build the write repository for this request.

    Args:
        session (AsyncSession): Request session.

    Returns:
        BaseRepository[BenchWriteModel, ItemResponseSchema, UUID]: Repository.
    """
    return BaseRepository(session, model=BenchWriteModel)


ItemRepoDep = Annotated[
    BaseRepository[BenchItemModel, ItemResponseSchema, UUID],
    Depends(item_repository),
]
WriteRepoDep = Annotated[
    BaseRepository[BenchWriteModel, ItemResponseSchema, UUID],
    Depends(write_repository),
]
PageDep = Annotated[int, Query(ge=1)]
PageSizeDep = Annotated[int, Query(ge=1, le=100)]

router = APIRouter()


@router.get("/items/{item_id}")
async def repo_get(item_id: UUID, repo: ItemRepoDep) -> ItemResponseSchema:
    """Read one row with ``get_by_id``.

    Args:
        item_id (UUID): Row id.
        repo (BaseRepository): Read repository.

    Returns:
        ItemResponseSchema: The row.
    """
    return ItemResponseSchema.model_validate(await repo.get_by_id(item_id))


@router.get("/items")
async def repo_list(
    repo: ItemRepoDep, page: PageDep = 1, page_size: PageSizeDep = 20
) -> ItemPageSchema:
    """Read one page with ``paginate`` (count + offset/limit).

    Args:
        repo (BaseRepository): Read repository.
        page (int): 1-indexed page.
        page_size (int): Rows per page.

    Returns:
        ItemPageSchema: The page.
    """
    return ItemPageSchema.model_validate(
        await repo.paginate(page=page, page_size=page_size)
    )


@router.post("/items", status_code=201)
async def repo_create(body: ItemCreateSchema, repo: WriteRepoDep) -> ItemResponseSchema:
    """Insert one row with ``add`` (commit + refresh).

    Args:
        body (ItemCreateSchema): Payload.
        repo (BaseRepository): Write repository.

    Returns:
        ItemResponseSchema: The new row.
    """
    row = await repo.add(BenchWriteModel(name=body.name, quantity=body.quantity))
    return ItemResponseSchema.model_validate(row)


@router.get("/raw/items/{item_id}")
async def raw_get(item_id: UUID, session: SessionDep) -> ItemResponseSchema:
    """Read one row with a hand-written ``select``.

    Args:
        item_id (UUID): Row id.
        session (AsyncSession): Request session.

    Returns:
        ItemResponseSchema: The row.
    """
    result = await session.execute(
        select(BenchItemModel).where(BenchItemModel.id == item_id)
    )
    return ItemResponseSchema.model_validate(result.scalars().one())


@router.get("/raw/items")
async def raw_list(
    session: SessionDep, page: PageDep = 1, page_size: PageSizeDep = 20
) -> ItemPageSchema:
    """Read one page the way it is written by hand: count the table, then page.

    ``paginate`` counts over the ordered query as a subquery; this counts
    the table directly, so the difference includes that choice.

    Args:
        session (AsyncSession): Request session.
        page (int): 1-indexed page.
        page_size (int): Rows per page.

    Returns:
        ItemPageSchema: The page.
    """
    query = select(BenchItemModel).order_by(BenchItemModel.created_at.desc())
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    result = await session.execute(
        query.offset((page - 1) * page_size).limit(page_size)
    )
    items = [ItemResponseSchema.model_validate(r) for r in result.scalars().all()]
    count = total or 0
    return ItemPageSchema(
        items=items,
        total=count,
        page=page,
        page_size=page_size,
        pages=(count + page_size - 1) // page_size,
    )


@router.post("/raw/items", status_code=201)
async def raw_create(body: ItemCreateSchema, session: SessionDep) -> ItemResponseSchema:
    """Insert one row with ``add`` + ``commit`` (no refresh).

    Args:
        body (ItemCreateSchema): Payload.
        session (AsyncSession): Request session.

    Returns:
        ItemResponseSchema: The new row.
    """
    row = BenchWriteModel(name=body.name, quantity=body.quantity)
    session.add(row)
    await session.commit()
    return ItemResponseSchema.model_validate(row)


def build_app(db_url: str) -> FastAPI:
    """Build the app serving the repository and raw routes on ``db_url``.

    Registers the manager for :func:`get_db`; the lifespan connects it,
    prepares the schema and disposes the pool at shutdown.

    Args:
        db_url (str): Database URL.

    Returns:
        FastAPI: The app.
    """
    db = AsyncDatabaseManager(db_url)
    _ACTIVE["db"] = db

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Connect, prepare the schema, and dispose the pool at shutdown.

        Args:
            _app (FastAPI): The app (unused).

        Yields:
            None: While the app serves.
        """
        await db.connect()
        await prepare_database(db)
        yield
        await db.disconnect()

    app = FastAPI(lifespan=lifespan)
    app.include_router(router)
    return app


def sqlite_app() -> FastAPI:
    """App on the SQLite file.

    Returns:
        FastAPI: The app.
    """
    return build_app(sqlite_url())


def postgres_app() -> FastAPI:
    """App on the runner's PostgreSQL container.

    Returns:
        FastAPI: The app.
    """
    return build_app(postgres_url())


_HERE = "scripts.bench.scenarios.db"

_GET_PATH: str = f"/items/{seed_id(PROBE_ROW)}"
_LIST_PATH: str = f"/items?page={PROBE_PAGE}&page_size={PROBE_PAGE_SIZE}"
_CREATE_HEADERS: dict[str, str] = {"content-type": "application/json"}


def _scenarios(backend: str) -> list[Scenario]:
    """Build the six scenarios of one backend, each repo one beside its raw one.

    Args:
        backend (str): ``sqlite`` or ``postgres``.

    Returns:
        list[Scenario]: Raw baseline first, then the repository scenario,
        for get, list and create.
    """
    factory = f"{_HERE}:{backend}_app"
    services: tuple[ServiceName, ...] = ("postgres",) if backend == "postgres" else ()
    probes: list[tuple[str, str, Probe, Probe]] = [
        (
            "get",
            "GET one row by id",
            Probe("/raw" + _GET_PATH),
            Probe(_GET_PATH),
        ),
        (
            "list",
            f"GET page {PROBE_PAGE} of {PROBE_PAGE_SIZE} (count + offset/limit)",
            Probe("/raw" + _LIST_PATH),
            Probe(_LIST_PATH),
        ),
        (
            "create",
            "POST inserting one row",
            Probe(
                "/raw/items",
                method="POST",
                body=CREATE_BODY,
                headers=_CREATE_HEADERS,
                expect_status=201,
            ),
            Probe(
                "/items",
                method="POST",
                body=CREATE_BODY,
                headers=_CREATE_HEADERS,
                expect_status=201,
            ),
        ),
    ]
    scenarios: list[Scenario] = []
    for op, what, raw_probe, repo_probe in probes:
        raw_name = f"db_{backend}_raw_{op}"
        scenarios.append(
            Scenario(
                name=raw_name,
                area="db",
                description=f"{backend}: {what}, hand-written SQLAlchemy",
                factory=factory,
                probe=raw_probe,
                services=services,
            )
        )
        scenarios.append(
            Scenario(
                name=f"db_{backend}_repo_{op}",
                area="db",
                description=f"{backend}: {what}, BaseRepository",
                factory=factory,
                probe=repo_probe,
                services=services,
                baseline=raw_name,
            )
        )
    return scenarios


SCENARIOS: list[Scenario] = [*_scenarios("sqlite"), *_scenarios("postgres")]

__all__: list[str] = [
    "SCENARIOS",
    "BenchItemModel",
    "BenchWriteModel",
    "build_app",
    "postgres_url",
    "prepare_database",
    "seed_id",
    "sqlite_url",
]
