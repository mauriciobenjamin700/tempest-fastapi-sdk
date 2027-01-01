# Testing: database, helpers and factories

Index: [Testing](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing.md).

## Test a repository against an in-memory database

Use it when the test talks to the repository directly, with no HTTP and no
lifespan: one in-memory `AsyncDatabaseManager` per test, with the tables
created from the metadata.

```python
# tests/repositories/conftest.py
from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager

import src.db.models  # noqa: F401 — side-effect: registers every model on BaseModel.metadata


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncDatabaseManager, None]:
    """Fresh in-memory DB per test."""
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    try:
        yield manager
    finally:
        await manager.drop_tables()
        await manager.disconnect()


@pytest_asyncio.fixture
async def session(db: AsyncDatabaseManager) -> AsyncGenerator[AsyncSession, None]:
    """Managed session bound to the in-memory DB."""
    async for s in db.session_dependency():
        yield s
```

Here `:memory:` works: the tables come from `create_tables()` on the same
connection, not from a migration.

### The repository test

```python
# tests/repositories/test_user.py
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import UserNotFoundError
from src.db.models import UserModel
from src.db.repositories import UserRepository


class TestUserRepository:
    async def test_get_by_email_raises_when_missing(
        self, session: AsyncSession
    ) -> None:
        repo = UserRepository(session)
        with pytest.raises(UserNotFoundError):
            await repo.get({"email": "ghost@example.com"})

    async def test_add_and_get(self, session: AsyncSession) -> None:
        repo = UserRepository(session)
        user = await repo.add(
            UserModel(
                email="ana@example.com",
                name="Ana",
                hashed_password="<bcrypt-hash>",
            )
        )
        loaded = await repo.get_by_id(user.id)
        assert loaded.email == "ana@example.com"
```

!!! warning "`BaseUserModel` columns"
    The abstract `BaseUserModel` declares **`email`**, **`hashed_password`**, **`is_admin`**, **`last_login_at`** and **`email_verified_at`**, and inherits **`id`**, **`is_active`**, **`created_at`** and **`updated_at`** from `BaseModel`. The **`name`** column used in the examples is **not** part of `BaseUserModel` — it's added by the project's own `UserModel`. The non-default fields (`email` + `hashed_password`) are `nullable=False`, so omitting either one raises `IntegrityError` on flush. Also note: the column is **`hashed_password`** — not `password_hash`.

## Helpers from `tempest_fastapi_sdk.testing`

`tempest_fastapi_sdk.testing` provides framework-agnostic helpers that don't require `pytest` to be importable — wrap them in `@pytest.fixture` inside the consuming project's `conftest.py`. Useful when a test doesn't need a full `AsyncDatabaseManager` (no lifespan, no health-check probes).

| Helper | Signature | Purpose |
| --- | --- | --- |
| `create_test_engine` | `(database_url="sqlite+aiosqlite:///:memory:", *, echo=False, foreign_keys=True) -> AsyncEngine` | Build a throwaway `AsyncEngine` (StaticPool when in-memory); on SQLite it checks foreign keys and applies the savepoint fix the manager applies. |
| `create_test_session_factory` | `(engine) -> async_sessionmaker[AsyncSession]` | Build a sessionmaker bound to the engine (`expire_on_commit=False`). |
| `init_test_metadata` | `async (engine, metadata=None) -> None` | Create every table (defaults to `BaseModel.metadata`). |
| `drop_test_metadata` | `async (engine, metadata=None) -> None` | Drop every table. |
| `make_test_database` | `async (database_url=..., *, metadata=None) -> AsyncIterator[async_sessionmaker[AsyncSession]]` | Async context manager — yields a **session factory** with metadata pre-created, drops + disposes on exit. |
| `make_test_session` | `async (database_url=..., *, metadata=None) -> AsyncIterator[AsyncSession]` | Async context manager — yields **one `AsyncSession`** on top of a fresh `make_test_database`. |

```python
# tests/conftest.py
from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.testing import make_test_database, make_test_session


@pytest_asyncio.fixture
async def session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Yield a session factory backed by a fresh in-memory DB per test."""
    async with make_test_database() as factory:
        yield factory


@pytest_asyncio.fixture
async def session() -> AsyncGenerator[AsyncSession, None]:
    """Yield a single AsyncSession backed by a fresh in-memory DB."""
    async with make_test_session() as s:
        yield s
```

Use the `make_test_session()` context manager for ad-hoc tests that don't need a shared fixture:

```python
from tempest_fastapi_sdk.testing import make_test_session

from src.db.models import UserModel
from src.db.repositories import UserRepository


async def test_repo_directly() -> None:
    async with make_test_session() as session:
        repo = UserRepository(session)
        await repo.add(
            UserModel(
                email="ana@example.com",
                name="Ana",
                hashed_password="<bcrypt-hash>",
            )
        )
        assert await repo.count() == 1
```

!!! warning "`test_session` and `test_database` became `make_test_session` and `make_test_database`"
    pytest collects as a test **every imported function** in a test module
    whose name starts with `test`. With the 0.x names, a
    `from tempest_fastapi_sdk.testing import test_session` gave the suite a
    phantom item, `test_x.py::test_session`, that "passed" without testing
    anything and emitted `PytestReturnNotNoneWarning` — a real failure for
    anyone running with `-W error` or `filterwarnings = ["error"]`.

    The old names left in 1.0.0; switch the import to the new name
    ([1.0 migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-0.md#test_database-and-test_session)).

### The test engine checks foreign keys

`create_test_engine` — and with it `make_test_database` and `make_test_session` —
builds the SQLite engine with the same configuration as
`AsyncDatabaseManager`, minus WAL:

- **foreign keys checked** (`PRAGMA foreign_keys=ON` on every connection):
  an orphan child raises `IntegrityError` and `ON DELETE CASCADE` deletes the
  children, as on PostgreSQL;
- **real savepoints**: a `begin_nested()` that exits cleanly does not commit
  the outer transaction (before, `RELEASE SAVEPOINT` became the final commit
  on SQLite).

The practical consequence: **a test that writes a child seeds the parent
first.** A loose `user_id=uuid4()`, which used to pass on SQLite and would
fail on PostgreSQL, now fails here too:

```python
import pytest
from sqlalchemy import ForeignKey
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.testing import make_test_session


class Base(DeclarativeBase):
    """Declarative base for this example only."""


class Org(Base):
    """Organization: the parent row."""

    __tablename__ = "orgs"

    id: Mapped[int] = mapped_column(primary_key=True)


class Member(Base):
    """Member of an organization."""

    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))


async def test_member_needs_an_existing_org() -> None:
    async with make_test_session(metadata=Base.metadata) as session:
        session.add(Member(id=1, org_id=999))
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            await session.commit()


async def test_member_of_a_seeded_org() -> None:
    async with make_test_session(metadata=Base.metadata) as session:
        session.add(Org(id=1))
        await session.flush()
        session.add(Member(id=1, org_id=1))
        await session.commit()
        assert await session.get(Member, 1) is not None
```

The `flush()` after the parent matters when the two models have no
`relationship()`: without it, SQLAlchemy's unit of work sends the INSERTs in
`add` order, and the child's may go first.

To turn it off — a fixture that reproduces a legacy database with an orphan
on purpose:

```python
from sqlalchemy.ext.asyncio import AsyncEngine

from tempest_fastapi_sdk.testing import create_test_engine

engine: AsyncEngine = create_test_engine(foreign_keys=False)
```

!!! note "SQLite only"
    `foreign_keys` only applies to SQLite. With another backend's URL the
    engine gets no listener at all — PostgreSQL always checks the key.

### Overlapping sessions need a file database

`create_test_engine()` with no URL — and with it `make_test_database` and
`make_test_session` — uses in-memory SQLite with `StaticPool`: **every
session gets the same connection**. That is what lets a session see what the
previous one committed. It is also why two sessions with transactions open at
the same time are not isolated: the second one to write fails with
`OperationalError: cannot start a transaction within a transaction` (a plain
`create_async_engine` over `:memory:` is worse — the write disappears with no
error). Measured in `tests/testing/test_database_sessions.py`.

A test whose sessions overlap — `asyncio.gather`, a task running beside the
test body, two requests in flight — passes a file URL under `tmp_path`, which
gives each session its own connection:

```python
import asyncio
from pathlib import Path

from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk.testing import make_test_database


class Base(DeclarativeBase):
    """Declarative base for this example only."""


class Hit(Base):
    """One row per write."""

    __tablename__ = "hits"

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(32))


async def test_two_writers_at_once(tmp_path: Path) -> None:
    url: str = f"sqlite+aiosqlite:///{tmp_path}/test.db"
    async with make_test_database(url, metadata=Base.metadata) as factory:

        async def write(label: str) -> None:
            async with factory() as session:
                session.add(Hit(label=label))
                await session.commit()

        await asyncio.gather(write("a"), write("b"))
        async with factory() as session:
            labels: list[str] = sorted(
                (await session.execute(select(Hit.label))).scalars()
            )
        assert labels == ["a", "b"]
```

Without the URL (`make_test_database(metadata=Base.metadata)`), this same
test fails at the `gather` with the `OperationalError` above.

!!! tip "A test with one session at a time stays in memory"
    Only the overlap needs a file. A test that opens a session, commits and
    closes it before opening the next one keeps the in-memory default, which
    is faster.

### N+1 in a test: `assert_no_repeated_queries`

`assert_no_repeated_queries(engine)` fails when the same query runs three times or more
from the same lines of your code, and says which lines:

```python
# tests/api/test_orders.py
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from tempest_fastapi_sdk.testing import assert_max_queries, assert_no_repeated_queries


async def test_list_orders_has_no_n_plus_one(
    client: AsyncClient, engine: AsyncEngine
) -> None:
    """Scenario: five orders in the database. Expected: no repeated query."""
    with assert_no_repeated_queries(engine):
        response = await client.get("/api/orders")
    assert response.status_code == 200


async def test_list_orders_budget(client: AsyncClient, engine: AsyncEngine) -> None:
    """Scenario: the same list. Expected: at most three statements."""
    with assert_max_queries(engine, 3):
        await client.get("/api/orders")
```

The failure carries the SQL, the count and up to three lines of the project, innermost
first:

```text
AssertionError: 1 repeated query (5 statements in the block):
5x in 0.4 ms: SELECT users.id, users.name FROM users WHERE users.id = ?
    at src/db/repositories/user.py:31 in get_by_id
    at src/services/order.py:41 in list_orders
    at src/controllers/order.py:22 in list_orders
```

!!! warning "The test database needs several rows"
    With a single order, the N+1 runs its query once and the test passes. Create at least
    three (the default `min_repeats`).

- Values do not count: `WHERE id = 1` and `WHERE id = 2` are the same query, and so are
  `IN` lists of different lengths. The values never show up in the message.
- Three calls written on three lines are not a loop, and pass.
- `BEGIN`, `COMMIT` and `SAVEPOINT` do not count, not even in `assert_max_queries`.
- The recording is of the **engine**: everything using it during the block is included.
- In `asyncio.gather(*(repository.get(i) for i in ids))` the repetition is detected, but
  the task's stack has no line of your project, and the message says so.

To look without failing, `record_queries(engine)`, from `tempest_fastapi_sdk.db`, returns
the recording: `recording.count`, `recording.queries` and `recording.repeated()`. In
development, [`QueryCounter(warn_repeated=...)`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/slow-queries.md#which-query-repeats-warn_repeated)
warns in the log.

### Every schema field documented — `assert_schema_metadata`

`assert_schema_metadata(module)` fails listing each exported field without
`title`, `description` and `examples` (a field holding another schema needs
only the first two). The `tempest new` project already ships the test:

```python
# tests/test_schemas.py
import src.schemas
from tempest_fastapi_sdk.testing import assert_schema_metadata


def test_exported_schemas_carry_metadata() -> None:
    """Cenário: the schemas ``src.schemas`` exports.

    Esperado: every field carries ``title``, ``description`` and ``examples``.
    """
    assert_schema_metadata(src.schemas)
```

`schema_metadata_findings(module)` returns the findings without raising, and
`tempest lint-schemas` prints the same list on the command line — what
counts as a leaf field, inheritance and the real output are in the
[CLI recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cli/lint-schemas.md).

## Model factories — `ModelFactory` + `seq`

Constructing instances with every required field in each test is
repetitive. `ModelFactory` binds the model + default values to the
session; `build()` returns a loose instance, `create()` persists it
(add + flush + refresh) and `create_many(n)` makes several. Per-call
overrides win over the defaults.

```python
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk.testing import ModelFactory, seq

from src.db.models import UserModel


# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

users = ModelFactory(
    session,
    UserModel,
    email=seq("user{n}@example.com"),  # unique per row
    hashed_password="x",
    is_admin=False,
)


async def main() -> None:
    """Run this example."""
    alice = await users.create(is_admin=True)  # one row, one field changed
    team = await users.create_many(5)  # five rows, unique emails
    draft = users.build(email="temp@x.com")  # unsaved instance


asyncio.run(main())
```

**No magic**: the factory never guesses a required field's value — you
declare the defaults. A **callable** default (or override) receives the
row index (an incrementing int) and becomes a per-row generator; `seq(...)`
is the shortcut for the `"{n}"` case. It uses `flush` (not `commit`), so
rows are visible within the test's transaction and rollback stays with
the fixture.

Pass `metadata=` when your project mixes the SDK's `BaseModel.metadata` with a second isolated metadata (rare — keep one `BaseModel` per service whenever possible).
