"""Constants, value types and SQL helpers the enum-migration modules share.

:mod:`tempest_fastapi_sdk.db.enum_migrations` re-exports every public name
defined here, which is where consumers import them from; the split only
keeps that module under the repository's file-size ceiling.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

import sqlalchemy as sa
from alembic.operations import Operations

from tempest_fastapi_sdk.db.model import NAMING_CONVENTION

OLD_TYPE_SUFFIX: Final[str] = "__old"
"""Suffix for the temporary name the outgoing PostgreSQL type is renamed to.

The rename has to happen before the replacement type can take the real
name, and the placeholder must not collide with anything a project could
plausibly have declared.
"""


SQLITE_DIALECT: Final[str] = "sqlite"
"""SQLAlchemy's dialect name for SQLite."""


_CHECK_IN_LIST_RE = re.compile(
    r"\bIN\s*\((?P<values>(?:\s*'(?:[^']|'')*'\s*,?)+)\)",
    re.IGNORECASE,
)
"""Matches the ``IN ('a', 'b')`` list SQLAlchemy emits for an enum CHECK.

Used to read back the members SQLite is currently enforcing. Deliberately
narrow: a hand-written CHECK in another shape does not match, and the
column is then reported as undetectable rather than diffed against a
guess.
"""


_SQL_STRING_RE = re.compile(r"'((?:[^']|'')*)'")


_CHECK_COLUMN_RE = re.compile(
    r'^\s*\(?\s*(?:"(?P<quoted>(?:[^"]|"")+)"|(?P<bare>[^\s"(]+))\s+IN\s*\(',
    re.IGNORECASE,
)
"""Matches the column an enum ``CHECK`` constrains: ``status IN (``.

Anchored at the start of the expression, so the check of
``store_age_range`` is never mistaken for the check of ``age_range`` —
a substring test matched both, and a rebuild aimed at one column dropped
the other's check with it.
"""


@dataclass(frozen=True)
class EnumColumnRef:
    """A column that uses an enum type.

    A named pair rather than a bare tuple so a migration file reads
    ``EnumColumnRef(table="order", column="status")`` and a swapped
    argument is a type error instead of a silent mis-migration.

    Attributes:
        table (str): The table holding the column.
        column (str): The column name.
    """

    table: str
    column: str


@dataclass(frozen=True)
class EnumTypeState:
    """The members of one enum type, and where they are used.

    Attributes:
        name (str): The database type name (PostgreSQL) or the enum name
            carried by the ``CHECK`` constraint (SQLite).
        values (tuple[str, ...]): The members, in order.
        columns (tuple[EnumColumnRef, ...]): Columns typed by it.
    """

    name: str
    values: tuple[str, ...]
    columns: tuple[EnumColumnRef, ...]


def _is_enum_check(constraint: sa.Constraint, column: str) -> bool:
    """Whether ``constraint`` is the generated enum check for ``column``.

    Matching on the generated shape rather than on the name means an
    unrelated business rule expressed as a ``CHECK`` survives the
    rebuild, which a name-based match could not guarantee across
    projects with their own naming conventions.

    Args:
        constraint (sa.Constraint): A reflected table constraint.
        column (str): The column whose enum check is being replaced.

    Returns:
        bool: ``True`` when the constraint is this column's enum check.
    """
    if not isinstance(constraint, sa.CheckConstraint):
        return False
    sqltext = str(constraint.sqltext)
    return _check_column(sqltext) == column and _parse_check_values(sqltext) is not None


def _check_column(sqltext: str) -> str | None:
    """Return the column an enum ``CHECK`` expression constrains.

    Args:
        sqltext (str): The constraint's SQL text, as SQLAlchemy emits it
            or as the inspector reflects it.

    Returns:
        str | None: The column name, unquoted, or ``None`` when the text
        does not start with ``<column> IN (``.
    """
    match = _CHECK_COLUMN_RE.match(sqltext)
    if match is None:
        return None
    quoted = match.group("quoted")
    if quoted is not None:
        return quoted.replace('""', '"')
    return match.group("bare")


def _naming_convention(
    metadata: sa.MetaData | Sequence[sa.MetaData] | None,
) -> dict[Any, Any]:
    """Return the naming convention of the target metadata.

    Args:
        metadata (sa.MetaData | Sequence[sa.MetaData] | None): The target
            metadata.

    Returns:
        dict[Any, Any]: The first metadata's convention, or the SDK's
        :data:`~tempest_fastapi_sdk.db.model.NAMING_CONVENTION` when there
        is none.
    """
    if isinstance(metadata, sa.MetaData):
        return dict(metadata.naming_convention)
    if metadata:
        return dict(metadata[0].naming_convention)
    return dict(NAMING_CONVENTION)


def _check_name(
    convention: dict[Any, Any],
    table: str,
    column: str,
    enum_type: sa.Enum,
    *,
    per_column: bool = False,
) -> str:
    """Name an enum check the way the naming convention would.

    Used for a column the metadata does not declare (a downgrade re-adding
    a column the upgrade removed). The name comes from SQLAlchemy applying
    ``convention`` to a scratch table, not from a template rebuilt here.

    Args:
        convention (dict[Any, Any]): The naming convention.
        table (str): The table name.
        column (str): The column name.
        enum_type (sa.Enum): The column's enum type.
        per_column (bool): Whether the column shares its enum with an
            earlier column of the table, which suffixes the column name.

    Returns:
        str: The constraint name.
    """
    base = enum_type.name or column
    constraint_name = f"{base}_{column}" if per_column else base
    scratch = sa.Table(
        table,
        sa.MetaData(naming_convention=convention),
        sa.Column(column, sa.String()),
    )
    probe = sa.CheckConstraint(scratch.c[column].is_not(None), name=constraint_name)
    scratch.append_constraint(probe)
    return str(probe.name)


def _parse_check_values(sqltext: str) -> tuple[str, ...] | None:
    """Extract the member list from a ``col IN ('a', 'b')`` check.

    Args:
        sqltext (str): The constraint's SQL text as reported by the
            inspector.

    Returns:
        tuple[str, ...] | None: The members, or ``None`` when the text is
        not in the generated shape.
    """
    match = _CHECK_IN_LIST_RE.search(sqltext)
    if match is None:
        return None
    return tuple(
        value.replace("''", "'")
        for value in _SQL_STRING_RE.findall(match.group("values"))
    )


def _column_default(operations: Operations, ref: EnumColumnRef) -> str | None:
    """Read a PostgreSQL column's current default expression.

    Args:
        operations (Operations): Alembic's operations proxy.
        ref (EnumColumnRef): The column to inspect.

    Returns:
        str | None: The default expression, or ``None`` when the column
        has none.
    """
    row = (
        operations.get_bind()
        .execute(
            sa.text(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name = :table AND column_name = :column",
            ),
            {"table": ref.table, "column": ref.column},
        )
        .first()
    )
    if row is None:
        return None
    default: str | None = row[0]
    return default


def _cast_expression(column: str, value_map: dict[str, str]) -> str:
    """Build the ``USING`` source that casts a column to the new type.

    Args:
        column (str): The already-quoted column name.
        value_map (dict[str, str]): Renames to apply during the cast.

    Returns:
        str: A text expression producing the new value per row.
    """
    if not value_map:
        return f"{column}::text"
    cases = " ".join(
        f"WHEN {_sql_string(old)} THEN {_sql_string(new)}"
        for old, new in value_map.items()
    )
    return f"CASE {column}::text {cases} ELSE {column}::text END"


def _remapped_default(default: str, value_map: dict[str, str]) -> str:
    """Rewrite a column default so it names a member the new type has.

    A default is stored as ``'open'::order_status_enum``; the type name
    is dropped because the ``SET DEFAULT`` runs after the column already
    has the new type, and the literal is remapped when the member was
    renamed.

    Args:
        default (str): The default expression read from the database.
        value_map (dict[str, str]): Renames applied to rows.

    Returns:
        str: The default expression to restore.
    """
    literal = _SQL_STRING_RE.search(default)
    if literal is None:
        return default
    value = literal.group(1).replace("''", "'")
    return _sql_string(value_map.get(value, value))


def _sql_string(value: str) -> str:
    """Quote a value as a SQL string literal.

    Args:
        value (str): The raw value.

    Returns:
        str: The quoted literal, with embedded quotes doubled.
    """
    escaped = value.replace("'", "''")
    return f"'{escaped}'"
