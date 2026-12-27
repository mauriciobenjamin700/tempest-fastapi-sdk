"""A SQL console for the admin, with a policy in front of it.

Every serious admin panel grows one of these — phpMyAdmin, Adminer,
Metabase's native query, Django SQL Explorer — because eventually someone
needs an answer the list view cannot give. This is that console, plus the
guard rails to make it survivable.

## Read this before you enable it

**A SQL filter in the application is defence in depth, not a security
boundary.** The analyser here parses statements properly (via `sqlglot`)
rather than matching strings, which stops the ordinary mistakes: a
`DROP` typed by someone who only meant to `SELECT`, an `UPDATE` with no
`WHERE`, a query against a table that holds card data. It will not stop a
determined operator with time — SQL has CTEs, subqueries, functions,
dialect extensions and comment tricks, and any parser-based allowlist is
a game of coverage.

The boundary that actually holds is the **database user**. A role granted
only `SELECT` on three tables cannot `DROP` anything no matter what
reaches it:

```sql
CREATE ROLE admin_console LOGIN PASSWORD '…';
GRANT CONNECT ON DATABASE app TO admin_console;
GRANT SELECT ON orders, customers, invoices TO admin_console;
```

Point the console at *that* connection, then use the policy below to
narrow further and to produce a readable refusal instead of a database
error. Used that way the two layers complement each other. Used alone,
the policy is a speed bump.

The console is **off by default** and every attempt — allowed or refused
— goes to the audit hook.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from pydantic import Field

from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.schemas.base import BaseSchema

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager

_EXTRA_HINT: str = (
    "The admin SQL console requires sqlglot. Install with: "
    "pip install tempest-fastapi-sdk[admin-sql]"
)


def _require_sqlglot() -> Any:
    """Import ``sqlglot`` or raise a helpful error.

    Returns:
        Any: The ``sqlglot`` module.

    Raises:
        ImportError: When the ``[admin-sql]`` extra is not installed.
    """
    try:
        import sqlglot
    except ImportError as exc:
        raise ImportError(_EXTRA_HINT) from exc
    return sqlglot


class SqlCapabilityEnum(BaseStrEnum):
    """What a console may do, one statement family per member.

    Split the way an operator thinks about risk rather than the way SQL
    groups keywords: ``DELETE`` is separate from ``UPDATE`` because losing
    rows and corrupting them are different incidents, and ``DROP`` is
    separate from the rest of DDL because it is the one nobody undoes.

    * ``READ`` — ``SELECT``, ``WITH`` … ``SELECT``, ``DESCRIBE``, the
      ``PRAGMA`` forms that only report (``table_info(t)``, a bare
      ``PRAGMA journal_mode``), and ``EXPLAIN`` / ``SHOW`` only where
      sqlglot parses them into a typed expression (the ``mysql``
      dialect). Under ``postgres``, ``sqlite`` and no dialect, sqlglot 30
      falls back to a generic ``Command`` for ``EXPLAIN`` and ``SHOW``,
      so they classify as ``ADMIN``. A statement that reads at the top
      and writes inside — a data-modifying CTE, MySQL's
      ``EXPLAIN ANALYZE``, which executes what it explains — takes the
      capability of the write.
    * ``INSERT`` — adds rows.
    * ``UPDATE`` — changes rows.
    * ``DELETE`` — removes rows.
    * ``DDL`` — ``CREATE`` / ``ALTER`` / ``COMMENT``.
    * ``DROP`` — ``DROP`` and ``TRUNCATE``: irreversible structure loss.
    * ``ADMIN`` — ``GRANT`` / ``REVOKE`` / ``SET`` and anything the
      analyser cannot classify. Unknown statements land here on purpose,
      so a construct nobody anticipated needs the most privileged
      capability rather than slipping through as harmless.
    """

    READ = "read"
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"
    DDL = "ddl"
    DROP = "drop"
    ADMIN = "admin"


#: Statement families that change data or structure.
MUTATING: frozenset[SqlCapabilityEnum] = frozenset(
    {
        SqlCapabilityEnum.INSERT,
        SqlCapabilityEnum.UPDATE,
        SqlCapabilityEnum.DELETE,
        SqlCapabilityEnum.DDL,
        SqlCapabilityEnum.DROP,
        SqlCapabilityEnum.ADMIN,
    },
)

_EXPRESSION_CAPABILITY: dict[str, SqlCapabilityEnum] = {
    "Select": SqlCapabilityEnum.READ,
    "Union": SqlCapabilityEnum.READ,
    "Intersect": SqlCapabilityEnum.READ,
    "Except": SqlCapabilityEnum.READ,
    "Subquery": SqlCapabilityEnum.READ,
    "With": SqlCapabilityEnum.READ,
    "Describe": SqlCapabilityEnum.READ,
    "Show": SqlCapabilityEnum.READ,
    "Pragma": SqlCapabilityEnum.READ,
    "Insert": SqlCapabilityEnum.INSERT,
    "Update": SqlCapabilityEnum.UPDATE,
    "Delete": SqlCapabilityEnum.DELETE,
    "Merge": SqlCapabilityEnum.UPDATE,
    "Create": SqlCapabilityEnum.DDL,
    "Alter": SqlCapabilityEnum.DDL,
    "AlterTable": SqlCapabilityEnum.DDL,
    "Comment": SqlCapabilityEnum.DDL,
    "Drop": SqlCapabilityEnum.DROP,
    "TruncateTable": SqlCapabilityEnum.DROP,
    "Grant": SqlCapabilityEnum.ADMIN,
    "Revoke": SqlCapabilityEnum.ADMIN,
    "Set": SqlCapabilityEnum.ADMIN,
    "Transaction": SqlCapabilityEnum.ADMIN,
    "Commit": SqlCapabilityEnum.ADMIN,
    "Rollback": SqlCapabilityEnum.ADMIN,
}
"""sqlglot expression class name to capability.

Anything absent maps to :attr:`SqlCapabilityEnum.ADMIN` — see that member's
docstring for why the unknown case is the privileged one.
"""

_CAPABILITY_RANK: tuple[SqlCapabilityEnum, ...] = (
    SqlCapabilityEnum.READ,
    SqlCapabilityEnum.INSERT,
    SqlCapabilityEnum.UPDATE,
    SqlCapabilityEnum.DELETE,
    SqlCapabilityEnum.DDL,
    SqlCapabilityEnum.DROP,
    SqlCapabilityEnum.ADMIN,
)
"""Capabilities from least to most privileged.

A statement that contains several families — a ``SELECT`` whose CTE
deletes — is classified as the most privileged one it contains, so a
policy has to grant everything the statement will actually do.
"""

_INTROSPECTION_PRAGMAS: frozenset[str] = frozenset(
    {
        "collation_list",
        "compile_options",
        "database_list",
        "foreign_key_check",
        "foreign_key_list",
        "function_list",
        "index_info",
        "index_list",
        "index_xinfo",
        "integrity_check",
        "module_list",
        "pragma_list",
        "quick_check",
        "table_info",
        "table_list",
        "table_xinfo",
    },
)
"""SQLite pragmas that only report, whatever argument they get.

Taken from the SQLite pragma documentation: each of these takes a table,
index or schema name and returns rows describing it, and none of them
changes state.
"""

_ACTION_PRAGMAS: frozenset[str] = frozenset(
    {
        "incremental_vacuum",
        "optimize",
        "shrink_memory",
        "wal_checkpoint",
    },
)
"""SQLite pragmas that act even when written bare.

Every other bare ``PRAGMA name`` reads the current value of a setting;
these four run an operation instead (rewrite statistics, free pages,
checkpoint the WAL), per the SQLite pragma documentation.
"""


class SqlShellError(Exception):
    """The console refused or could not run a statement."""


class SqlShellDenied(SqlShellError):  # noqa: N818
    """The policy refused the statement.

    Distinct from a database error so a caller can tell "you are not
    allowed" from "your SQL is wrong" — the two need different messages
    and different log severities.
    """


class SqlStatement(BaseSchema):
    """One analysed statement.

    Attributes:
        sql (str): The statement as it will be executed.
        capability (SqlCapabilityEnum): What running it would do.
        tables (list[str]): Tables it touches, lowercased and without a
            schema qualifier.
        has_where (bool): Whether a mutating statement carries a ``WHERE``.
        returns_rows (bool): Whether to expect a result set.
    """

    sql: str = Field(
        title="SQL",
        description="The statement as it will be executed.",
        examples=["SELECT * FROM orders LIMIT 10"],
    )
    capability: SqlCapabilityEnum = Field(
        title="Capability",
        description="What running this statement would do.",
        examples=["read"],
    )
    tables: list[str] = Field(
        default_factory=list,
        title="Tables",
        description="Tables the statement touches.",
        examples=[["orders"]],
    )
    has_where: bool = Field(
        default=False,
        title="Has WHERE",
        description="Whether a mutating statement carries a WHERE clause.",
        examples=[True],
    )
    returns_rows: bool = Field(
        default=False,
        title="Returns rows",
        description="Whether to expect a result set.",
        examples=[True],
    )


class SqlShellPolicy(BaseSchema):
    """What the console is allowed to do.

    The default is the safest useful thing: read-only, every table, a
    thousand rows. Widening it is a deliberate act.

    Attributes:
        capabilities (set[SqlCapabilityEnum]): Statement families allowed.
            Defaults to read-only.
        allowed_tables (set[str]): When non-empty, **only** these tables
            may be touched. Compared lowercased and without schema.
        denied_tables (set[str]): Never touchable, even when listed in
            ``allowed_tables`` — deny wins, so adding a table here cannot
            be undone by a broad allow rule elsewhere.
        max_rows (int): Rows fetched from a result set before truncating.
            Protects the browser and the server, not the database.
        max_statements (int): How many statements one submission may
            carry. Defaults to ``1``: multi-statement input is how an
            allowed `SELECT` smuggles a `DROP` past a reader skimming the
            box.
        require_where (bool): Refuse ``UPDATE`` / ``DELETE`` without a
            ``WHERE``. The single most common console accident.
        statement_timeout_ms (int | None): Server-side statement timeout
            where the dialect supports it. ``None`` leaves the database
            default.
    """

    capabilities: set[SqlCapabilityEnum] = Field(
        default_factory=lambda: {SqlCapabilityEnum.READ},
        title="Capabilities",
        description="Statement families the console may run.",
    )
    allowed_tables: set[str] = Field(
        default_factory=set,
        title="Allowed tables",
        description="When non-empty, the only touchable tables.",
        examples=[{"orders", "customers"}],
    )
    denied_tables: set[str] = Field(
        default_factory=set,
        title="Denied tables",
        description="Never touchable; deny wins over allow.",
        examples=[{"users", "user_tokens"}],
    )
    max_rows: int = Field(
        default=1000,
        gt=0,
        title="Max rows",
        description="Rows fetched before truncating the result.",
        examples=[1000],
    )
    max_statements: int = Field(
        default=1,
        gt=0,
        title="Max statements",
        description="Statements allowed per submission.",
        examples=[1],
    )
    require_where: bool = Field(
        default=True,
        title="Require WHERE",
        description="Refuse UPDATE/DELETE without a WHERE clause.",
        examples=[True],
    )
    statement_timeout_ms: int | None = Field(
        default=10_000,
        gt=0,
        title="Statement timeout (ms)",
        description="Server-side timeout where the dialect supports it.",
        examples=[10_000],
    )

    @property
    def read_only(self) -> bool:
        """Return whether the policy permits nothing that mutates.

        Returns:
            bool: ``True`` when every allowed capability is read-only,
            which is what lets the service open a read-only transaction.
        """
        return not (self.capabilities & MUTATING)

    def table_allowed(self, table: str) -> bool:
        """Return whether ``table`` may be touched.

        Args:
            table (str): The table name, any case.

        Returns:
            bool: Whether the policy permits it. Deny is checked first, so
            a table in both lists is denied.
        """
        name = table.lower()
        if name in {item.lower() for item in self.denied_tables}:
            return False
        if not self.allowed_tables:
            return True
        return name in {item.lower() for item in self.allowed_tables}


class SqlResult(BaseSchema):
    """What running a statement produced.

    Attributes:
        columns (list[str]): Column names, empty for a statement that
            returns no rows.
        rows (list[list[Any]]): The rows, already capped at
            ``policy.max_rows``.
        row_count (int): Rows returned, or rows affected for a mutation.
        truncated (bool): Whether more rows existed than were fetched.
        seconds (float): Wall-clock duration.
        capability (SqlCapabilityEnum): What the statement did.
        statement (str): The statement that ran.
    """

    columns: list[str] = Field(
        default_factory=list,
        title="Columns",
        description="Column names of the result set.",
    )
    rows: list[list[Any]] = Field(
        default_factory=list,
        title="Rows",
        description="The returned rows, capped by the policy.",
    )
    row_count: int = Field(
        default=0,
        title="Row count",
        description="Rows returned, or affected for a mutation.",
        examples=[42],
    )
    truncated: bool = Field(
        default=False,
        title="Truncated",
        description="Whether more rows existed than were fetched.",
        examples=[False],
    )
    seconds: float = Field(
        default=0.0,
        title="Seconds",
        description="Wall-clock duration.",
        examples=[0.031],
    )
    capability: SqlCapabilityEnum = Field(
        default=SqlCapabilityEnum.READ,
        title="Capability",
        description="What the statement did.",
        examples=["read"],
    )
    statement: str = Field(
        default="",
        title="Statement",
        description="The statement that ran.",
    )


class SqlAudit(BaseSchema):
    """One console attempt, allowed or refused.

    Every attempt is audited, including the refused ones — a record of
    what someone *tried* to run is usually more interesting than the list
    of what succeeded.

    Attributes:
        principal (str): Who ran it.
        sql (str): What they submitted, verbatim.
        allowed (bool): Whether the policy let it through.
        capability (SqlCapabilityEnum | None): What it would do, when the
            analyser could tell.
        tables (list[str]): Tables involved.
        reason (str | None): Why it was refused.
        seconds (float): Duration, ``0`` for a refusal.
        row_count (int): Rows returned or affected.
    """

    principal: str = Field(
        title="Principal",
        description="Who ran the statement.",
        examples=["admin@example.com"],
    )
    sql: str = Field(
        title="SQL",
        description="What was submitted, verbatim.",
    )
    allowed: bool = Field(
        title="Allowed",
        description="Whether the policy let it through.",
        examples=[True],
    )
    capability: SqlCapabilityEnum | None = Field(
        default=None,
        title="Capability",
        description="What the statement would do.",
    )
    tables: list[str] = Field(
        default_factory=list,
        title="Tables",
        description="Tables involved.",
    )
    reason: str | None = Field(
        default=None,
        title="Reason",
        description="Why the statement was refused.",
    )
    seconds: float = Field(
        default=0.0,
        title="Seconds",
        description="Duration; zero for a refusal.",
    )
    row_count: int = Field(
        default=0,
        title="Row count",
        description="Rows returned or affected.",
    )


#: Called once per console attempt, allowed or refused.
SqlAuditor = Callable[[SqlAudit], Awaitable[None] | None]


def analyze_sql(sql: str, *, dialect: str | None = None) -> list[SqlStatement]:
    """Parse ``sql`` and describe each statement it contains.

    Example:

        >>> analyze_sql("SELECT id FROM orders WHERE id = 1")[0].capability
        <SqlCapabilityEnum.READ: 'read'>

    Args:
        sql (str): One or more statements.
        dialect (str | None): sqlglot dialect (``"postgres"``,
            ``"sqlite"``). Parsing with the right dialect matters: a
            statement valid in one and not another would otherwise be
            misread.

    Returns:
        list[SqlStatement]: One entry per statement, in order.

    Raises:
        ImportError: When the ``[admin-sql]`` extra is missing.
        SqlShellError: When the SQL does not parse. Refusing unparseable
            input is deliberate — a statement the analyser cannot read is
            a statement the policy cannot judge.
    """
    sqlglot = _require_sqlglot()
    text = sql.strip()
    if not text:
        raise SqlShellError("no statement given")
    try:
        parsed = sqlglot.parse(text, read=dialect)
    except Exception as exc:
        raise SqlShellError(f"could not parse SQL: {exc}") from exc

    statements: list[SqlStatement] = []
    for expression in parsed:
        if expression is None:
            continue
        capability, decisive = _classify(expression)
        tables = _tables_of(expression, sqlglot)
        statements.append(
            SqlStatement(
                sql=expression.sql(dialect=dialect),
                capability=capability,
                tables=tables,
                has_where=decisive.args.get("where") is not None,
                returns_rows=capability == SqlCapabilityEnum.READ,
            ),
        )
    if not statements:
        raise SqlShellError("no statement given")
    return statements


def _classify(expression: Any) -> tuple[SqlCapabilityEnum, Any]:
    """Return what running ``expression`` does, and the node that decides it.

    The top-level node is not enough. Three shapes read at the top and
    write when executed, and each one used to classify as ``READ``:

    * a data-modifying CTE (``WITH gone AS (DELETE … RETURNING *) SELECT
      * FROM gone``) — the walk finds the ``DELETE`` inside;
    * ``EXPLAIN ANALYZE`` in MySQL, which executes the statement it
      explains — it takes the capability of that statement, while a plain
      ``EXPLAIN`` (which only plans) stays ``READ``;
    * a SQLite ``PRAGMA`` that assigns (``journal_mode = DELETE``,
      ``writable_schema = ON``) or acts (``optimize``) — see
      :func:`_pragma_capability`.

    Args:
        expression (Any): A parsed sqlglot expression.

    Returns:
        tuple[SqlCapabilityEnum, Any]: The most privileged capability the
        statement contains, and the node it came from — the caller reads
        ``WHERE`` off that node, so the missing-``WHERE`` rule judges the
        write rather than the ``SELECT`` wrapped around it.
    """
    kind = type(expression).__name__
    if kind == "Pragma":
        return _pragma_capability(expression), expression
    if kind == "Describe":
        style = str(expression.args.get("style") or "").upper()
        inner = expression.args.get("this")
        if style != "ANALYZE" or inner is None:
            return SqlCapabilityEnum.READ, expression
        return _classify(inner)

    capability = _EXPRESSION_CAPABILITY.get(kind, SqlCapabilityEnum.ADMIN)
    decisive = expression
    for node in expression.walk():
        if node is expression:
            continue
        found = _EXPRESSION_CAPABILITY.get(type(node).__name__)
        if found is None or found is SqlCapabilityEnum.READ:
            continue
        if _CAPABILITY_RANK.index(found) > _CAPABILITY_RANK.index(capability):
            capability = found
            decisive = node
    return capability, decisive


def _pragma_capability(expression: Any) -> SqlCapabilityEnum:
    """Classify a SQLite ``PRAGMA``.

    ``READ`` only for the two shapes that cannot change state: an
    introspection pragma (``table_info(orders)``), with or without its
    argument, and a bare setting read (``PRAGMA journal_mode``) that is
    not one of the pragmas that act when bare. Every assignment —
    ``name = value`` and ``name(value)`` alike, which sqlglot parses to
    the same tree — and every action needs ``ADMIN``.

    Args:
        expression (Any): A parsed sqlglot ``Pragma``.

    Returns:
        SqlCapabilityEnum: ``READ`` or ``ADMIN``.
    """
    target = expression.args.get("this")
    bare = type(target).__name__ in {"Var", "Identifier"}
    named = target if bare else getattr(target, "this", None)
    name = str(getattr(named, "name", "") or "").lower()
    if name in _INTROSPECTION_PRAGMAS:
        return SqlCapabilityEnum.READ
    if bare and name and name not in _ACTION_PRAGMAS:
        return SqlCapabilityEnum.READ
    return SqlCapabilityEnum.ADMIN


def _tables_of(expression: Any, sqlglot: Any) -> list[str]:
    """Return every real table an expression references, deduplicated.

    Walks the whole tree, so tables inside CTEs, subqueries and joins are
    found — a policy that only looked at the top-level ``FROM`` would miss
    exactly the places someone hides a table they should not read.

    A reference that **resolves to a CTE** is subtracted, because a CTE
    name is an alias for a query rather than a table: leaving it in makes
    ``WITH recent AS (SELECT … FROM orders) SELECT * FROM recent`` look
    like it touches a table called ``recent``, and an ``allowed_tables``
    policy would refuse a query that only ever reads ``orders``. Only a
    reference the SQL scoping rules bind to the CTE is subtracted (see
    :func:`_resolves_to_cte`): matching the bare name against every alias
    let ``WITH secrets AS (SELECT 1) SELECT * FROM main.secrets`` read the
    real ``secrets`` table while reporting none.

    Args:
        expression (Any): A parsed sqlglot expression.
        sqlglot (Any): The sqlglot module.

    Returns:
        list[str]: Lowercased table names without schema, sorted.
    """
    names: set[str] = set()
    for table in expression.find_all(sqlglot.exp.Table):
        name = table.name
        if name and not _resolves_to_cte(table, sqlglot):
            names.add(str(name).lower())
    return sorted(names)


def _cte_names(ctes: list[Any]) -> set[str]:
    """Return the lowercased alias of each CTE.

    Args:
        ctes (list[Any]): sqlglot ``CTE`` nodes.

    Returns:
        set[str]: Their aliases, lowercased.
    """
    return {str(cte.alias_or_name).lower() for cte in ctes if cte.alias_or_name}


def _resolves_to_cte(table: Any, sqlglot: Any) -> bool:
    """Tell whether a table reference binds to a CTE rather than a table.

    Follows the scoping rule Postgres and the SQL standard use, walking
    from the reference up to the root:

    * a schema- or catalog-qualified reference (``main.secrets``,
      ``public.secrets``) never names a CTE;
    * from the main body of a query, every CTE of its ``WITH`` is
      visible, and so is every CTE of an enclosing query;
    * from inside a CTE's own body, only the CTEs declared **before** it
      are visible — unless the ``WITH`` is ``RECURSIVE``, where all of
      them are, the CTE itself included.

    When in doubt the reference counts as a real table, which only makes
    the policy stricter: SQLite and MySQL let a CTE reference itself
    without ``RECURSIVE``, and such a query is judged as if it read the
    table of that name.

    Args:
        table (Any): A sqlglot ``Table`` node.
        sqlglot (Any): The sqlglot module.

    Returns:
        bool: ``True`` when the reference is a CTE alias.
    """
    if table.args.get("db") or table.args.get("catalog"):
        return False
    name = str(table.name).lower()
    child: Any = table
    node: Any = table.parent
    while node is not None:
        if isinstance(node, sqlglot.exp.With):
            ctes = list(node.expressions)
            position = next((i for i, cte in enumerate(ctes) if cte is child), 0)
            visible = ctes if node.args.get("recursive") else ctes[:position]
            if name in _cte_names(visible):
                return True
        else:
            clause = node.args.get("with_") or node.args.get("with")
            if (
                isinstance(clause, sqlglot.exp.With)
                and clause is not child
                and name in _cte_names(list(clause.expressions))
            ):
                return True
        child = node
        node = node.parent
    return False


def check_policy(
    statements: list[SqlStatement],
    policy: SqlShellPolicy,
) -> str | None:
    """Return why ``statements`` are refused, or ``None`` when allowed.

    Checks in order of bluntness — count, then capability, then tables,
    then the WHERE rule — so the message names the first and most
    fundamental problem rather than a detail behind it.

    Args:
        statements (list[SqlStatement]): The analysed statements.
        policy (SqlShellPolicy): The policy to apply.

    Returns:
        str | None: A human-readable refusal, or ``None`` to allow.
    """
    if len(statements) > policy.max_statements:
        return (
            f"{len(statements)} statements submitted; the policy allows "
            f"{policy.max_statements}"
        )
    for statement in statements:
        if statement.capability not in policy.capabilities:
            allowed = ", ".join(sorted(str(item) for item in policy.capabilities))
            return (
                f"{statement.capability} is not permitted; this console may: "
                f"{allowed or 'nothing'}"
            )
        for table in statement.tables:
            if not policy.table_allowed(table):
                return f"table {table!r} is not accessible from this console"
        if (
            policy.require_where
            and statement.capability
            in {SqlCapabilityEnum.UPDATE, SqlCapabilityEnum.DELETE}
            and not statement.has_where
        ):
            return (
                f"{statement.capability} without a WHERE clause is refused; "
                "add one, or disable require_where in the policy"
            )
    return None


class SqlShellService:
    """Runs console statements under a policy, and audits every attempt.

    Example:

        >>> service = SqlShellService(
        ...     db,
        ...     policy=SqlShellPolicy(
        ...         capabilities={SqlCapabilityEnum.READ},
        ...         denied_tables={"users"},
        ...     ),
        ...     dialect="postgres",
        ... )
        >>> result = await service.execute("SELECT 1", principal="ops@x.com")

    Attributes:
        policy (SqlShellPolicy): What the console may do.
        dialect (str | None): sqlglot dialect used to parse.
    """

    def __init__(
        self,
        db: AsyncDatabaseManager,
        *,
        policy: SqlShellPolicy | None = None,
        dialect: str | None = None,
        auditor: SqlAuditor | None = None,
    ) -> None:
        """Configure the service.

        Args:
            db (AsyncDatabaseManager): The database to run against. Point
                this at a **restricted role** — see the module docstring;
                the policy narrows and explains, the grants enforce.
            policy (SqlShellPolicy | None): What is permitted; a
                read-only default when ``None``.
            dialect (str | None): sqlglot dialect for parsing.
            auditor (SqlAuditor | None): Called once per attempt, allowed
                or refused. Its failures are swallowed so a broken audit
                sink cannot take the console down — but a console you
                cannot audit is one you should turn off, so log there.
        """
        self._db = db
        self.policy = policy or SqlShellPolicy()
        self.dialect = dialect
        self._auditor = auditor

    async def _audit(self, entry: SqlAudit) -> None:
        """Send one entry to the auditor, swallowing its failures."""
        if self._auditor is None:
            return
        try:
            outcome = self._auditor(entry)
            if outcome is not None:
                await outcome
        except Exception:
            pass

    async def execute(self, sql: str, *, principal: str = "unknown") -> SqlResult:
        """Analyse, authorise and run ``sql``.

        Args:
            sql (str): The statement to run.
            principal (str): Who is running it, for the audit trail.

        Returns:
            SqlResult: Columns, rows (capped), row count and timing.

        Raises:
            SqlShellDenied: When the policy refuses it.
            SqlShellError: When it does not parse, or the database
                rejects it.
        """
        try:
            statements = analyze_sql(sql, dialect=self.dialect)
        except SqlShellError as exc:
            await self._audit(
                SqlAudit(
                    principal=principal,
                    sql=sql,
                    allowed=False,
                    reason=str(exc),
                ),
            )
            raise

        refusal = check_policy(statements, self.policy)
        statement = statements[0]
        if refusal is not None:
            await self._audit(
                SqlAudit(
                    principal=principal,
                    sql=sql,
                    allowed=False,
                    capability=statement.capability,
                    tables=statement.tables,
                    reason=refusal,
                ),
            )
            raise SqlShellDenied(refusal)

        started = time.monotonic()
        try:
            result = await self._run(statement)
        except Exception as exc:
            await self._audit(
                SqlAudit(
                    principal=principal,
                    sql=sql,
                    allowed=True,
                    capability=statement.capability,
                    tables=statement.tables,
                    reason=f"database error: {exc}",
                    seconds=time.monotonic() - started,
                ),
            )
            raise SqlShellError(str(exc)) from exc

        result.seconds = time.monotonic() - started
        await self._audit(
            SqlAudit(
                principal=principal,
                sql=sql,
                allowed=True,
                capability=statement.capability,
                tables=statement.tables,
                seconds=result.seconds,
                row_count=result.row_count,
            ),
        )
        return result

    async def _run(self, statement: SqlStatement) -> SqlResult:
        """Execute one approved statement.

        A read under a read-only policy runs inside a transaction that is
        rolled back, so a `SELECT` that turns out to mutate — a function
        with a side effect, a dialect quirk — leaves nothing behind.

        Args:
            statement (SqlStatement): The approved statement.

        Returns:
            SqlResult: The outcome.
        """
        from sqlalchemy import text as sql_text

        async with self._db.get_session_context() as session:
            await self._apply_timeout(session)
            cursor: Any = await session.execute(sql_text(statement.sql))
            result = SqlResult(
                capability=statement.capability,
                statement=statement.sql,
            )
            if cursor.returns_rows:
                columns = list(cursor.keys())
                fetched = cursor.fetchmany(self.policy.max_rows + 1)
                truncated = len(fetched) > self.policy.max_rows
                rows = fetched[: self.policy.max_rows]
                result.columns = columns
                result.rows = [list(row) for row in rows]
                result.row_count = len(result.rows)
                result.truncated = truncated
            else:
                result.row_count = int(cursor.rowcount or 0)
            if self.policy.read_only:
                await session.rollback()
            return result

    async def _apply_timeout(self, session: Any) -> None:
        """Apply the statement timeout where the dialect supports one.

        PostgreSQL has ``SET LOCAL statement_timeout``; SQLite has no
        equivalent, so the setting is silently skipped rather than
        pretending to protect something it does not.

        Args:
            session (Any): The open session.
        """
        if self.policy.statement_timeout_ms is None:
            return
        from sqlalchemy import text as sql_text

        dialect = session.bind.dialect.name if session.bind is not None else ""
        if dialect == "postgresql":
            timeout = int(self.policy.statement_timeout_ms)
            await session.execute(
                sql_text(f"SET LOCAL statement_timeout = {timeout}"),
            )


__all__: list[str] = [
    "MUTATING",
    "SqlAudit",
    "SqlAuditor",
    "SqlCapabilityEnum",
    "SqlResult",
    "SqlShellDenied",
    "SqlShellError",
    "SqlShellPolicy",
    "SqlShellService",
    "SqlStatement",
    "analyze_sql",
    "check_policy",
]
