"""Dialect-aware ``INSERT ... ON CONFLICT`` for PostgreSQL and SQLite."""

from __future__ import annotations

from typing import TypeAlias

from sqlalchemy import Connection, Engine, TableClause
from sqlalchemy.dialects.postgresql import Insert as PostgreSQLInsert
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import Insert as SQLiteInsert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from sqlalchemy.orm import Session

DialectInsert: TypeAlias = PostgreSQLInsert | SQLiteInsert
"""The ``insert`` construct :func:`dialect_insert` returns.

Both members expose ``on_conflict_do_nothing``, ``on_conflict_do_update``
(with ``index_elements``, ``index_where``, ``set_`` and ``where``) and
``excluded``, so code written against the union runs on either database.
"""

SessionOrBind: TypeAlias = (
    AsyncSession | Session | AsyncConnection | Connection | AsyncEngine | Engine
)
"""Anything :func:`dialect_insert` can read the dialect from."""

_UPSERT_DIALECTS: tuple[str, ...] = ("postgresql", "sqlite")
"""Dialect names with a native ``ON CONFLICT`` clause."""


def _dialect_name(session_or_bind: SessionOrBind) -> str:
    """Return the SQLAlchemy dialect name behind a session, connection or engine.

    Args:
        session_or_bind (SessionOrBind): A sync or async session,
            connection or engine.

    Returns:
        str: The dialect name (``"postgresql"``, ``"sqlite"``, ...).
    """
    if isinstance(session_or_bind, (AsyncSession, Session)):
        return session_or_bind.get_bind().dialect.name
    return session_or_bind.dialect.name


def dialect_insert(
    session_or_bind: SessionOrBind,
    model: type[object] | TableClause,
) -> DialectInsert:
    """Return the ``insert`` of the session's dialect, ready for ``ON CONFLICT``.

    The same repository code runs on PostgreSQL in production and SQLite
    under test, and the two ship their ``ON CONFLICT`` support on
    different ``insert`` constructs. This picks the right one from the
    bound dialect, so ``on_conflict_do_nothing``,
    ``on_conflict_do_update(set_=...)`` with expressions over
    ``stmt.excluded`` and ``.returning(Model)`` read the same on both.

    The statement is not executed: it runs in whatever transaction the
    caller has open, and committing is the caller's decision.

    Args:
        session_or_bind (SessionOrBind): Where the dialect is read from.
        model (type[object] | TableClause): The mapped class or table to
            insert into.

    Returns:
        DialectInsert: A ``postgresql.insert`` or ``sqlite.insert``.

    Raises:
        NotImplementedError: When the dialect is neither PostgreSQL nor
            SQLite.
    """
    name = _dialect_name(session_or_bind)
    if name == "postgresql":
        return postgresql_insert(model)
    if name == "sqlite":
        return sqlite_insert(model)
    raise NotImplementedError(
        f"dialect_insert: dialect {name!r} has no ON CONFLICT support here "
        f"(supported: {', '.join(_UPSERT_DIALECTS)}). Drop to a SELECT FOR "
        "UPDATE + UPDATE loop or open an issue at "
        "https://github.com/mauriciobenjamin700/tempest-fastapi-sdk/issues.",
    )


__all__: list[str] = [
    "DialectInsert",
    "SessionOrBind",
    "dialect_insert",
]
