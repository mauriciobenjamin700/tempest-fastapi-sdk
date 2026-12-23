"""Session-scoped transaction control shared by every repository.

Every :class:`~tempest_fastapi_sdk.db.repository.BaseRepository` write
commits on its own, which is the right default for a single-statement
use case and the wrong one the moment a business rule spans two writes:

```python
await orders.add(order)      # committed here
await items.add_all(rows)    # ...and if this fails, the order is already durable
```

:func:`transaction` closes that hole. The block's depth counter lives on
``session.info`` — **not** on the repository — so every repository bound
to the same :class:`~sqlalchemy.ext.asyncio.AsyncSession` sees the same
open block, which is what makes a service orchestrating several
repositories work:

```python
async with transaction(session):
    await orders.add(order)      # flush only
    await items.add_all(rows)    # flush only
# clean exit -> one COMMIT   |   exception -> one ROLLBACK
```

Nesting is re-entrant: an inner block joins the outer one and only the
outermost exit commits. To let an inner failure be caught and recovered
from without discarding the outer work, use :func:`savepoint`.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Final, get_args

from sqlalchemy.engine.interfaces import IsolationLevel
from sqlalchemy.ext.asyncio import AsyncSession

TRANSACTION_DEPTH_KEY: Final[str] = "tempest_transaction_depth"
"""Key under which the open-block depth is stored in ``session.info``.

``session.info`` is SQLAlchemy's documented per-session user namespace,
which is why the counter can be shared across repositories without any
of them holding a reference to the others. The key is a named constant
rather than an inline literal so a reader grepping for it finds every
use, and so a typo cannot silently create a second counter.
"""

_ISOLATION_KEY: Final[str] = "tempest_transaction_isolation"
"""Key of the level the outermost open block asked for, in ``session.info``."""

_BLOCK_ISOLATION_LEVELS: Final[tuple[str, ...]] = tuple(
    level for level in get_args(IsolationLevel) if level != "AUTOCOMMIT"
)
"""Levels a block accepts; ``AUTOCOMMIT`` would commit write by write."""


async def _apply_isolation_level(session: AsyncSession, level: str) -> None:
    """Start the transaction of ``session`` at ``level``.

    On SQLite nothing is sent: its transactions are serializable already,
    and SQLAlchemy's SQLite dialect raises ``ArgumentError`` for
    ``REPEATABLE READ`` and ``READ COMMITTED``, so a service that runs on
    PostgreSQL could not run its tests.

    Args:
        session (AsyncSession): A session with no transaction open.
        level (str): One of :data:`_BLOCK_ISOLATION_LEVELS`.

    Raises:
        ValueError: When ``level`` is not one of them.
        RuntimeError: When the session is already in a transaction, whose
            level can no longer change.
    """
    if level not in _BLOCK_ISOLATION_LEVELS:
        raise ValueError(
            f"isolation_level must be one of {_BLOCK_ISOLATION_LEVELS}, got {level!r}"
        )
    if session.in_transaction():
        raise RuntimeError(
            "isolation_level needs a new transaction, but the session is already "
            "in a transaction. Open the block before the first query, or commit "
            "or roll back first."
        )
    if session.get_bind().dialect.name == "sqlite":
        return
    try:
        await session.connection(execution_options={"isolation_level": level})
    except BaseException:
        await session.rollback()
        raise


def transaction_depth(session: AsyncSession) -> int:
    """Return how many :func:`transaction` blocks are open on ``session``.

    Args:
        session (AsyncSession): The session to inspect.

    Returns:
        int: ``0`` when no block is open, otherwise the nesting depth.
    """
    depth = session.info.get(TRANSACTION_DEPTH_KEY, 0)
    return depth if isinstance(depth, int) else 0


def in_transaction(session: AsyncSession) -> bool:
    """Report whether a :func:`transaction` block is open on ``session``.

    Repositories call this to decide between ``flush`` and ``commit``:
    inside a block a write must stay uncommitted so the block owns the
    single commit at the end.

    Args:
        session (AsyncSession): The session to inspect.

    Returns:
        bool: ``True`` when at least one block is open.
    """
    return transaction_depth(session) > 0


@asynccontextmanager
async def transaction(
    session: AsyncSession,
    *,
    isolation_level: IsolationLevel | None = None,
) -> AsyncGenerator[AsyncSession, None]:
    """Group every write on ``session`` into a single commit.

    While the block is open, repository writes flush instead of
    committing, so nothing is durable until the outermost block exits
    cleanly. An exception rolls the whole block back and propagates.

    Nesting is re-entrant — an inner block joins the outer one and does
    not commit on its own exit. The depth is restored before the commit
    or rollback runs, so the repository is already back to its normal
    mode by the time that statement is issued.

    Args:
        session (AsyncSession): The session to bind the block to. Every
            repository sharing this session joins the same block.
        isolation_level (IsolationLevel | None): Level of the transaction
            the outermost block opens, e.g. ``"REPEATABLE READ"``. ``None``
            keeps the engine's default. The block must then be the first
            thing the transaction does, and a nested block may only repeat
            the level of the outermost one. ``"AUTOCOMMIT"`` is refused. On
            SQLite every level is accepted and nothing changes.

    Yields:
        AsyncSession: The same session, so ``async with transaction(s) as
        session:`` reads naturally at the call site.

    Raises:
        ValueError: When ``isolation_level`` is not an accepted level.
        RuntimeError: When the level cannot be honoured: the session is
            already in a transaction, or an open block has another level.
        BaseException: Re-raises whatever the body raised, after rolling
            back at the outermost level.

    Notes:
        Catching an exception *inside* the block and continuing leaves
        the session in a failed state — SQLAlchemy requires a rollback
        after a failed flush. Wrap the fallible part in :func:`savepoint`
        when you intend to recover from it.
    """
    depth = transaction_depth(session)
    if depth == 0:
        if isolation_level is not None:
            await _apply_isolation_level(session, isolation_level)
        session.info[_ISOLATION_KEY] = isolation_level
    elif isolation_level is not None:
        current = session.info.get(_ISOLATION_KEY)
        if isolation_level != current:
            raise RuntimeError(
                f"cannot use isolation_level={isolation_level!r}: a transaction "
                f"is already open with isolation_level={current!r}"
            )
    session.info[TRANSACTION_DEPTH_KEY] = depth + 1
    try:
        yield session
    except BaseException:
        session.info[TRANSACTION_DEPTH_KEY] = depth
        if depth == 0:
            session.info.pop(_ISOLATION_KEY, None)
            await session.rollback()
        raise
    else:
        session.info[TRANSACTION_DEPTH_KEY] = depth
        if depth == 0:
            session.info.pop(_ISOLATION_KEY, None)
            await session.commit()


@asynccontextmanager
async def savepoint(session: AsyncSession) -> AsyncGenerator[AsyncSession, None]:
    """Run a nested, individually revertible unit of work.

    Issues a real ``SAVEPOINT`` via ``session.begin_nested()``. A failure
    inside the block rolls back to the savepoint and leaves the
    surrounding transaction usable, which is what lets a caller catch a
    :class:`~tempest_fastapi_sdk.exceptions.conflict.ConflictException`
    and carry on:

    ```python
    async with transaction(session):
        await accounts.add(account)
        try:
            async with savepoint(session):
                await nicknames.add(nickname)
        except ConflictException:
            pass  # the account survives, the nickname is rolled back
    ```

    The block behaves like :func:`transaction` for repository writes —
    it bumps the same depth counter, so writes inside it flush rather
    than commit and the outer block still owns the final commit.

    Args:
        session (AsyncSession): The session to open the savepoint on.

    Yields:
        AsyncSession: The same session.

    Raises:
        BaseException: Re-raises whatever the body raised, after rolling
            back to the savepoint.

    Notes:
        PostgreSQL supports ``SAVEPOINT`` unconditionally. SQLite needs
        :func:`~tempest_fastapi_sdk.db.connection.enable_sqlite_savepoints`,
        which
        :class:`~tempest_fastapi_sdk.db.connection.AsyncDatabaseManager`
        applies to every SQLite engine it builds — without it the
        driver's implicit transaction handling turns the closing
        ``RELEASE SAVEPOINT`` into a **commit**, so a nested block that
        exits cleanly becomes durable even when the outer block is later
        rolled back. A session built from a hand-rolled SQLite engine
        must call that function itself.
    """
    depth = transaction_depth(session)
    session.info[TRANSACTION_DEPTH_KEY] = depth + 1
    try:
        async with session.begin_nested():
            yield session
    finally:
        session.info[TRANSACTION_DEPTH_KEY] = depth


__all__: list[str] = [
    "TRANSACTION_DEPTH_KEY",
    "in_transaction",
    "savepoint",
    "transaction",
    "transaction_depth",
]
