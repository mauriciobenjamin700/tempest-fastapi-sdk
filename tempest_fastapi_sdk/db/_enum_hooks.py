"""Autogenerate hooks that create and drop native enum types.

:mod:`tempest_fastapi_sdk.db.enum_migrations` re-exports every public name
defined here, which is where consumers import them from; the split only
keeps that module under the repository's file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from alembic.operations.ops import (
    AddColumnOp,
    CreateTableOp,
    DropColumnOp,
    DropTableOp,
    MigrationScript,
)
from alembic.runtime.migration import MigrationContext

from tempest_fastapi_sdk.db._enum_check_ops import CreateEnumTypeOp, DropEnumTypeOp
from tempest_fastapi_sdk.db._enum_introspection import (
    _metadata_tables,
    _native_enum_types,
)

_TypeKey = tuple[str | None, str]
"""A native enum type: ``(schema, type name)``."""


_ColumnKey = tuple[str | None, str, str]
"""A column: ``(schema, table name, column name)``."""


@dataclass
class _SchemaChanges:
    """What one list of operations creates and drops.

    Attributes:
        dropped_tables (dict[tuple[str | None, str], sa.Table]): Each
            ``drop_table``'s table, keyed by ``(schema, name)``.
        created_tables (list[sa.Table]): Each ``create_table``'s table.
        dropped_columns (dict[_ColumnKey, Any]): Each ``drop_column``'s
            column type, when autogenerate recorded it, else ``None``.
        added_columns (dict[_ColumnKey, Any]): Each ``add_column``'s
            column type.
    """

    dropped_tables: dict[tuple[str | None, str], sa.Table]
    created_tables: list[sa.Table]
    dropped_columns: dict[_ColumnKey, Any]
    added_columns: dict[_ColumnKey, Any]


def _schema_changes(op_list: Sequence[Any]) -> _SchemaChanges:
    """Collect the tables and columns a list of operations creates and drops.

    Walks nested operation containers too — a batch block is a
    ``ModifyTableOps`` holding its ``add_column`` / ``drop_column``.

    Args:
        op_list (Sequence[Any]): The operations to walk.

    Returns:
        _SchemaChanges: What the operations create and drop.
    """
    changes = _SchemaChanges({}, [], {}, {})

    def _walk(items: Sequence[Any]) -> None:
        """Record every table and column operation in ``items``.

        Args:
            items (Sequence[Any]): The operations to walk.
        """
        for operation in items:
            if isinstance(operation, DropTableOp):
                key = (operation.schema, operation.table_name)
                changes.dropped_tables[key] = operation.to_table()
            elif isinstance(operation, CreateTableOp):
                changes.created_tables.append(operation.to_table())
            elif isinstance(operation, AddColumnOp):
                column_key = (
                    operation.schema,
                    operation.table_name,
                    operation.column.name,
                )
                changes.added_columns[column_key] = operation.column.type
            elif isinstance(operation, DropColumnOp):
                column_key = (
                    operation.schema,
                    operation.table_name,
                    operation.column_name,
                )
                try:
                    dropped_type: Any = operation.to_column().type
                except (AttributeError, ValueError):
                    dropped_type = None
                changes.dropped_columns[column_key] = dropped_type
            nested: Any = getattr(operation, "ops", None)
            if isinstance(nested, list):
                _walk(nested)

    _walk(op_list)
    return changes


def _native_enum_key(type_: Any) -> _TypeKey | None:
    """Return ``(schema, name)`` of a named native enum type.

    Args:
        type_ (Any): A column type.

    Returns:
        _TypeKey | None: The key, or ``None`` for any other type — a
        non-native enum is a ``VARCHAR`` plus ``CHECK`` and has no type.
    """
    if isinstance(type_, sa.Enum) and type_.native_enum and type_.name:
        return (type_.schema, type_.name)
    return None


def _enum_holders(tables: Sequence[sa.Table]) -> dict[_TypeKey, set[_ColumnKey]]:
    """Map every native enum type to the columns that use it.

    Args:
        tables (Sequence[sa.Table]): The metadata's tables.

    Returns:
        dict[_TypeKey, set[_ColumnKey]]: Type to the columns typed by it.
    """
    holders: dict[_TypeKey, set[_ColumnKey]] = {}
    for table in tables:
        for column in table.columns:
            key = _native_enum_key(column.type)
            if key is not None:
                holders.setdefault(key, set()).add(
                    (table.schema, table.name, column.name),
                )
    return holders


def create_enum_types_on_add_column(
    context: MigrationContext,
    revision: str | Iterable[str | None],
    directives: list[MigrationScript],
) -> None:
    """Put :class:`CreateEnumTypeOp` ahead of an ``add_column`` with a new enum.

    An ``alembic revision --autogenerate`` hook. Only ``create_table``
    creates the PostgreSQL ``ENUM`` its columns use; adding an enum column
    whose type is new to an existing table rendered just
    ``ALTER TABLE ... ADD COLUMN age_source age_source_enum``, which
    failed with ``type "age_source_enum" does not exist``. For each native
    enum type an ``add_column`` uses, the hook inserts
    ``op.create_enum_type(name, values)`` before the operation (before the
    whole batch block, when there is one) — unless a ``create_table`` of
    the same revision creates it, or a column the revision does not
    touch already uses it. The upgrade and the downgrade are both
    handled: a downgrade that re-adds a dropped enum column recreates its
    type the same way.

    The operation checks ``pg_type`` before creating, so a type that
    exists is never recreated, and it is a no-op outside PostgreSQL.

    Args:
        context (MigrationContext): Alembic's ``MigrationContext``.
        revision (str | Iterable[str | None]): The revision being
            generated.
        directives (list[MigrationScript]): The scripts to amend.
    """
    if not directives:
        return
    metadata = context.opts.get("target_metadata")
    holders = _enum_holders(_metadata_tables(metadata)) if metadata is not None else {}
    script = directives[0]
    for container in (script.upgrade_ops, script.downgrade_ops):
        if container is None:
            continue
        changes = _schema_changes(container.ops)
        created = {
            key for table in changes.created_tables for key in _native_enum_types(table)
        }
        touched = set(changes.added_columns) | set(changes.dropped_columns)
        result: list[Any] = []
        emitted: set[_TypeKey] = set()
        for operation in container.ops:
            for type_ in _added_enum_types(operation):
                key = _native_enum_key(type_)
                if key is None or key in created or key in emitted:
                    continue
                untouched = {
                    holder
                    for holder in holders.get(key, set())
                    if holder not in touched
                    and (holder[0], holder[1]) not in changes.dropped_tables
                }
                if untouched:
                    continue
                emitted.add(key)
                result.append(
                    CreateEnumTypeOp(key[1], list(type_.enums), schema=key[0]),
                )
            result.append(operation)
        container.ops[:] = result


def _added_enum_types(operation: Any) -> list[sa.Enum]:
    """List the enum types the ``add_column`` operations inside ``operation`` use.

    Args:
        operation (Any): A top-level operation; a batch block is walked.

    Returns:
        list[sa.Enum]: The types, in order.
    """
    if isinstance(operation, AddColumnOp):
        type_ = operation.column.type
        return [type_] if isinstance(type_, sa.Enum) else []
    nested: Any = getattr(operation, "ops", None)
    if not isinstance(nested, list):
        return []
    return [type_ for item in nested for type_ in _added_enum_types(item)]


def drop_enum_types_on_downgrade(
    context: MigrationContext,
    revision: str | Iterable[str | None],
    directives: list[MigrationScript],
) -> None:
    """Append :class:`DropEnumTypeOp` after the tables and columns a downgrade drops.

    An ``alembic revision --autogenerate`` hook. The downgrade Alembic
    writes for a new table is only ``op.drop_table(...)``, and for a new
    column only ``drop_column(...)``; both leave the PostgreSQL ``ENUM``
    type behind, so the next ``upgrade`` fails with
    ``type "<name>" already exists``. For every native enum type used by a
    table or a column this downgrade drops, the hook appends
    ``op.drop_enum_type(name)`` at the end of the downgrade — but only
    when nothing that survives the downgrade still uses it: every column
    of the type in the metadata is dropped (with its table or on its
    own), and no table or column the downgrade recreates declares it. A
    type shared by two tables is therefore dropped by the revision that
    removes the last one.

    The decision is made from the metadata alone, with no database
    connection, and the operation itself is a no-op outside PostgreSQL,
    so the same migration runs on SQLite. Compose it with the other
    hooks through
    :func:`~tempest_fastapi_sdk.db.alembic_hooks.compose_hooks`.

    Args:
        context (MigrationContext): Alembic's ``MigrationContext``.
        revision (str | Iterable[str | None]): The revision being
            generated.
        directives (list[MigrationScript]): The scripts to amend.
    """
    if not directives:
        return
    downgrade_ops = directives[0].downgrade_ops
    if downgrade_ops is None:
        return
    metadata = context.opts.get("target_metadata")
    if metadata is None:
        return

    changes = _schema_changes(downgrade_ops.ops)
    if not changes.dropped_tables and not changes.dropped_columns:
        return

    tables = _metadata_tables(metadata)
    holders = _enum_holders(tables)
    kept = {
        key for table in changes.created_tables for key in _native_enum_types(table)
    }
    kept.update(
        key
        for type_ in changes.added_columns.values()
        if (key := _native_enum_key(type_)) is not None
    )

    candidates: dict[_TypeKey, None] = {}
    by_name = {(table.schema, table.name): table for table in tables}
    for table_key, table in changes.dropped_tables.items():
        for source in (table, by_name.get(table_key)):
            if source is not None:
                candidates.update(dict.fromkeys(_native_enum_types(source)))
    for (schema, table_name, column_name), type_ in changes.dropped_columns.items():
        declared = by_name.get((schema, table_name))
        if declared is not None and column_name in declared.c:
            type_ = declared.c[column_name].type
        key = _native_enum_key(type_)
        if key is not None:
            candidates[key] = None

    for key in candidates:
        survivors = {
            holder
            for holder in holders.get(key, set())
            if holder not in changes.dropped_columns
            and (holder[0], holder[1]) not in changes.dropped_tables
        }
        if key in kept or survivors:
            continue
        downgrade_ops.ops.append(DropEnumTypeOp(key[1], schema=key[0]))
