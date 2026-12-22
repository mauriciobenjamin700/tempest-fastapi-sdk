"""A CTE alias shadows only the references that actually resolve to it.

``_tables_of`` used to drop every table whose bare name matched any CTE
alias, so ``WITH secrets AS (SELECT 1) SELECT * FROM main.secrets`` read
the real, denied ``secrets`` table while the analyser reported no table
at all. A schema-qualified reference, and an unqualified one that the
SQL scoping rules resolve to the real table (inside the CTE's own body
or a CTE declared before it, in a non-recursive ``WITH``), now counts.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from tempest_fastapi_sdk.admin.sql_shell import (
    SqlShellDenied,
    SqlShellPolicy,
    SqlShellService,
    analyze_sql,
    check_policy,
)
from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager


@pytest.fixture
async def db() -> AsyncIterator[AsyncDatabaseManager]:
    """Return a manager over an in-memory SQLite with a dummy secret row."""
    from sqlalchemy import text

    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    async with manager.get_session_context() as session:
        await session.execute(text("CREATE TABLE orders (id INTEGER)"))
        await session.execute(text("INSERT INTO orders VALUES (1)"))
        await session.execute(text("CREATE TABLE secrets (token TEXT)"))
        await session.execute(text("INSERT INTO secrets VALUES ('DUMMY-SECRET')"))
        await session.execute(text("CREATE TABLE users (email TEXT)"))
        await session.execute(text("INSERT INTO users VALUES ('u@example.test')"))
    yield manager
    await manager.disconnect()


SHADOWED_DENIED: list[str] = [
    "WITH secrets AS (SELECT 1 AS x) SELECT * FROM main.secrets",
    "WITH Secrets AS (SELECT 1 AS x) SELECT o.id, s.token FROM orders o "
    'JOIN "main"."secrets" s ON 1=1',
    "WITH secrets AS (SELECT * FROM secrets) SELECT * FROM secrets",
    "WITH a AS (SELECT * FROM secrets), secrets AS (SELECT 1) SELECT * FROM a",
]


class TestAnalyzer:
    @pytest.mark.parametrize("sql", SHADOWED_DENIED)
    def test_the_real_table_is_reported(self, sql: str) -> None:
        assert "secrets" in analyze_sql(sql, dialect="sqlite")[0].tables

    def test_postgres_schema_qualified_reference_is_reported(self) -> None:
        statement = analyze_sql(
            "WITH secrets AS (SELECT 1) SELECT * FROM public.secrets",
            dialect="postgres",
        )[0]
        assert statement.tables == ["secrets"]

    def test_an_unqualified_reference_to_the_cte_is_still_an_alias(self) -> None:
        statement = analyze_sql(
            "WITH recent AS (SELECT * FROM orders) SELECT * FROM recent",
        )[0]
        assert statement.tables == ["orders"]

    def test_a_later_cte_sees_an_earlier_one(self) -> None:
        statement = analyze_sql(
            "WITH a AS (SELECT * FROM orders), b AS (SELECT * FROM a) SELECT * FROM b",
        )[0]
        assert statement.tables == ["orders"]

    def test_a_subquery_sees_the_outer_cte(self) -> None:
        statement = analyze_sql(
            "WITH recent AS (SELECT * FROM orders) "
            "SELECT * FROM (SELECT * FROM recent) AS r",
        )[0]
        assert statement.tables == ["orders"]

    def test_a_recursive_cte_may_reference_itself(self) -> None:
        statement = analyze_sql(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n "
            "WHERE i < 3) SELECT * FROM n",
            dialect="postgres",
        )[0]
        assert statement.tables == []


class TestPolicy:
    @pytest.mark.parametrize("sql", SHADOWED_DENIED)
    def test_denied_tables_refuses(self, sql: str) -> None:
        policy = SqlShellPolicy(denied_tables={"secrets"})
        refusal = check_policy(analyze_sql(sql, dialect="sqlite"), policy)
        assert refusal is not None
        assert "secrets" in refusal

    def test_allowed_tables_refuses(self) -> None:
        policy = SqlShellPolicy(allowed_tables={"orders"})
        refusal = check_policy(
            analyze_sql(
                "WITH users AS (SELECT 1) SELECT * FROM main.users",
                dialect="sqlite",
            ),
            policy,
        )
        assert refusal is not None
        assert "users" in refusal


class TestExecution:
    @pytest.mark.asyncio
    async def test_the_denied_row_is_never_returned(
        self,
        db: AsyncDatabaseManager,
    ) -> None:
        service = SqlShellService(
            db,
            policy=SqlShellPolicy(denied_tables={"secrets"}),
            dialect="sqlite",
        )
        with pytest.raises(SqlShellDenied):
            await service.execute(
                "WITH secrets AS (SELECT 1 AS x) SELECT * FROM main.secrets",
            )

    @pytest.mark.asyncio
    async def test_a_benign_cte_still_runs(self, db: AsyncDatabaseManager) -> None:
        service = SqlShellService(
            db,
            policy=SqlShellPolicy(allowed_tables={"orders"}),
            dialect="sqlite",
        )
        result = await service.execute(
            "WITH recent AS (SELECT id FROM orders) SELECT * FROM recent",
        )
        assert result.rows == [[1]]
