"""Which rows point at which, read from the database one key set at a time.

:func:`~tempest_fastapi_sdk.db.deletion_impact.deletion_impact` replays a
delete in memory. What it replays is read here: for every row the delete can
reach, the rows that reference it, as primary keys. No entity is loaded and no
other column is selected.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from sqlalchemy import (
    Column,
    ColumnElement,
    Executable,
    FromClause,
    MetaData,
    Table,
    and_,
    func,
    or_,
    select,
)
from sqlalchemy import tuple_ as sql_tuple
from sqlalchemy.exc import NoReferencedTableError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapper
from sqlalchemy.sql.schema import ForeignKeyConstraint

from tempest_fastapi_sdk._foreign_keys import ondelete_action

RowId = tuple[str, tuple[object, ...]]
"""One row: the table's ``fullname`` and the values that identify it."""

MAX_BIND_PARAMETERS: Final[int] = 5_000
"""Bind parameters per statement.

asyncpg refuses a statement above 32 767 and SQLite, by default, above 32 766.
"""

MAX_KEYLESS_ROWS: Final[int] = 100
"""Rows per statement when a table has no primary key.

They are matched by an ``OR`` of comparisons, and SQLite refuses an expression
deeper than 1000.
"""

NO_ACTION: Final[str] = "NO ACTION"
RESTRICT: Final[str] = "RESTRICT"
CASCADE: Final[str] = "CASCADE"
SET_NULL: Final[str] = "SET NULL"
SET_DEFAULT: Final[str] = "SET DEFAULT"


@dataclass(frozen=True, eq=False)
class ReferencingKey:
    """One foreign key, seen from the table it points at.

    Attributes:
        constraint (ForeignKeyConstraint): The key as declared.
        child (Table): The table that owns the key.
        parent (Table): The table it references.
        action (str): ``ON DELETE`` action without a column list.
        local (frozenset[str]): Names of the key's columns in ``child``.
        cleared (frozenset[str]): Columns that ``SET NULL`` or
            ``SET DEFAULT`` writes; a subset of ``local`` when PostgreSQL's
            ``SET NULL (column)`` names them.
        refuses_clearing (bool): Whether writing them violates ``NOT NULL``.
        deferred (bool): Whether the check waits for ``COMMIT``. ``RESTRICT``
            never does.
    """

    constraint: ForeignKeyConstraint
    child: Table
    parent: Table
    action: str
    local: frozenset[str]
    cleared: frozenset[str]
    refuses_clearing: bool
    deferred: bool

    @classmethod
    def read(cls, constraint: ForeignKeyConstraint) -> ReferencingKey:
        """Describe a declared foreign key.

        Args:
            constraint (ForeignKeyConstraint): A key whose referenced table
                is in the metadata.

        Returns:
            ReferencingKey: The description.
        """
        action, _, listed = ondelete_action(constraint).partition("(")
        action = action.strip()
        local = frozenset(column.name for column in constraint.columns)
        names = {
            name.strip().strip('"') for name in listed.rstrip(") ").split(",") if name
        }
        cleared = frozenset(name for name in local if name.upper() in names) or local
        columns = [column for column in constraint.columns if column.name in cleared]
        refuses = any(
            not column.nullable
            and not (action == SET_DEFAULT and column.server_default is not None)
            for column in columns
        )
        return cls(
            constraint=constraint,
            child=constraint.table,
            parent=constraint.referred_table,
            action=action,
            local=local,
            cleared=cleared,
            refuses_clearing=refuses,
            deferred=(
                action != RESTRICT
                and bool(constraint.deferrable)
                and (constraint.initially or "").upper() == "DEFERRED"
            ),
        )


def _referencing_keys(metadata: MetaData) -> dict[str, list[ReferencingKey]]:
    """Group every foreign key of the metadata by the table it references.

    Args:
        metadata (MetaData): The tables to read.

    Returns:
        dict[str, list[ReferencingKey]]: Referenced table's ``fullname`` to
        the keys pointing at it. A key whose target is not in the metadata is
        left out: it cannot reference a table that is.
    """
    keys: dict[str, list[ReferencingKey]] = defaultdict(list)
    for table in metadata.tables.values():
        for constraint in table.foreign_key_constraints:
            try:
                key = ReferencingKey.read(constraint)
            except NoReferencedTableError:
                continue
            keys[key.parent.fullname].append(key)
    return keys


def chunked(
    rows: Sequence[tuple[object, ...]], *, size: int
) -> Iterator[Sequence[tuple[object, ...]]]:
    """Split identities so that one statement stays under the bind limit.

    Args:
        rows (Sequence[tuple[object, ...]]): The identities.
        size (int): Rows per piece.

    Yields:
        Sequence[tuple[object, ...]]: The next piece.
    """
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def match_identities(
    columns: Sequence[ColumnElement[Any]], identities: Sequence[tuple[object, ...]]
) -> ColumnElement[bool]:
    """Build the condition that selects rows by primary key.

    Args:
        columns (Sequence[ColumnElement[Any]]): The key columns.
        identities (Sequence[tuple[object, ...]]): Their values, row by row.

    Returns:
        ColumnElement[bool]: An ``IN`` condition.
    """
    if len(columns) == 1:
        return columns[0].in_([identity[0] for identity in identities])
    return sql_tuple(*columns).in_(identities)


class RowLinks:
    """Rows a delete can reach and the references between them.

    Attributes:
        session (AsyncSession): The session the reads run on.
        mapper (Mapper[Any]): Picks the engine when the session has several.
        keys (dict[str, list[ReferencingKey]]): Foreign keys by the table
            they reference.
        children (dict[ReferencingKey, dict[RowId, list[RowId]]]): For each
            key, the rows that reference each parent row.
        weights (dict[RowId, int]): How many identical rows an identity
            stands for. Only a table without a primary key has an entry.
        reachable (set[RowId]): The rows the delete may remove.
    """

    def __init__(self, session: AsyncSession, mapper: Mapper[Any]) -> None:
        """Read the foreign keys of the mapper's metadata.

        Args:
            session (AsyncSession): The session to read with.
            mapper (Mapper[Any]): The mapper of the model being deleted.
        """
        self.session: AsyncSession = session
        self.mapper: Mapper[Any] = mapper
        self.keys: dict[str, list[ReferencingKey]] = _referencing_keys(
            mapper.registry.metadata
        )
        self.children: dict[ReferencingKey, dict[RowId, list[RowId]]] = {}
        self.weights: dict[RowId, int] = {}
        self.reachable: set[RowId] = set()

    def identity_columns(self, table: Table) -> list[Column[object]]:
        """Return the columns that identify a row of a table.

        Args:
            table (Table): The table.

        Returns:
            list[Column[object]]: The primary key. Without one, every column a
            foreign key starts from or points at: rows that agree on those
            meet the same end.
        """
        primary = list(table.primary_key.columns)
        if primary:
            return primary
        linked = {
            column.name
            for constraint in table.foreign_key_constraints
            for column in constraint.columns
        }
        for key in self.keys.get(table.fullname, []):
            linked.update(element.column.name for element in key.constraint.elements)
        return [column for column in table.columns if column.name in linked]

    async def fetch(self, statement: Executable) -> list[tuple[object, ...]]:
        """Run a read without flushing what the session has pending.

        Args:
            statement (Executable): A ``SELECT``.

        Returns:
            list[tuple[object, ...]]: The rows.
        """
        with self.session.no_autoflush:
            result = await self.session.execute(
                statement, bind_arguments={"mapper": self.mapper}
            )
        return [tuple(row) for row in result.all()]

    async def load(
        self, start: Iterable[RowId], cleared: Collection[tuple[RowId, str]]
    ) -> None:
        """Read every reference to the rows, following ``CASCADE`` keys.

        Args:
            start (Iterable[RowId]): The rows the ORM or the ``DELETE``
                statement removes by itself.
            cleared (Collection[tuple[RowId, str]]): Rows and column names the
                ORM sets to ``NULL`` first. A key that lost a column no longer
                cascades, so what lies behind it is not read.
        """
        frontier = list(dict.fromkeys(start))
        seen = self.reachable
        seen.update(frontier)
        while frontier:
            by_table: dict[str, list[tuple[object, ...]]] = defaultdict(list)
            for table_name, identity in frontier:
                by_table[table_name].append(identity)
            frontier = []
            for table_name, identities in by_table.items():
                for key in self.keys.get(table_name, []):
                    for child in await self._load_key(key, identities):
                        if (
                            key.action == CASCADE
                            and child not in seen
                            and not any((child, name) in cleared for name in key.local)
                        ):
                            seen.add(child)
                            frontier.append(child)

    async def _load_key(
        self, key: ReferencingKey, parents: Sequence[tuple[object, ...]]
    ) -> list[RowId]:
        """Read the rows that reference some parents through one key.

        Args:
            key (ReferencingKey): The foreign key.
            parents (Sequence[tuple[object, ...]]): Identities in ``key.parent``.

        Returns:
            list[RowId]: The referencing rows.
        """
        parent = key.parent.alias("referenced")
        child_columns = self.identity_columns(key.child)
        parent_columns = [
            parent.c[column.key] for column in self.identity_columns(key.parent)
        ]
        joined: FromClause = key.child.join(
            parent,
            and_(
                *(
                    element.parent == parent.c[element.column.key]
                    for element in key.constraint.elements
                )
            ),
        )
        keyed = bool(key.child.primary_key.columns)
        statement = select(*child_columns, *parent_columns).select_from(joined)
        if not keyed:
            statement = statement.add_columns(func.count()).group_by(
                *child_columns, *parent_columns
            )
        width = len(child_columns)
        size = MAX_BIND_PARAMETERS // max(len(parent_columns), 1)
        if not key.parent.primary_key.columns:
            size = MAX_KEYLESS_ROWS
        known = self.children.setdefault(key, defaultdict(list))
        reached: list[RowId] = []
        for piece in chunked(parents, size=size):
            condition = (
                match_identities(parent_columns, piece)
                if key.parent.primary_key.columns
                else or_(
                    *(
                        and_(
                            *(
                                column.is_not_distinct_from(value)
                                for column, value in zip(
                                    parent_columns, identity, strict=True
                                )
                            )
                        )
                        for identity in piece
                    )
                )
            )
            for values in await self.fetch(statement.where(condition)):
                child: RowId = (key.child.fullname, values[:width])
                owner: RowId = (
                    key.parent.fullname,
                    values[width : width + len(parent_columns)],
                )
                if not keyed:
                    self.weights[child] = cast("int", values[-1])
                known[owner].append(child)
                reached.append(child)
        return reached


__all__: list[str] = [
    "CASCADE",
    "NO_ACTION",
    "RESTRICT",
    "SET_DEFAULT",
    "SET_NULL",
    "ReferencingKey",
    "RowId",
    "RowLinks",
    "chunked",
    "match_identities",
]
