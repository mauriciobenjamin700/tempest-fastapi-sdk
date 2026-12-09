"""Read the enum types and ``CHECK``s a live database holds.

:mod:`tempest_fastapi_sdk.db.enum_migrations` re-exports every public name
defined here, which is where consumers import them from; the split only
keeps that module under the repository's file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import sqlalchemy as sa

from tempest_fastapi_sdk.db._enum_base import (
    SQLITE_DIALECT,
    EnumColumnRef,
    EnumTypeState,
    _check_column,
    _parse_check_values,
)
from tempest_fastapi_sdk.db.search import POSTGRESQL_DIALECT


def _metadata_tables(metadata: sa.MetaData | Sequence[sa.MetaData]) -> list[sa.Table]:
    """List every table of the target metadata.

    Alembic accepts ``target_metadata`` as a single ``MetaData`` or as a
    sequence of them.

    Args:
        metadata (sa.MetaData | Sequence[sa.MetaData]): The target
            metadata.

    Returns:
        list[sa.Table]: The tables, across every ``MetaData``.
    """
    collections = [metadata] if isinstance(metadata, sa.MetaData) else metadata
    return [table for item in collections for table in item.tables.values()]


def _native_enum_types(table: sa.Table) -> list[tuple[str | None, str]]:
    """List the native enum types a table's columns use.

    Only named enums with ``native_enum=True`` count: a non-native enum
    is a ``VARCHAR`` plus ``CHECK`` and creates no type to drop.

    Args:
        table (sa.Table): The table to inspect.

    Returns:
        list[tuple[str | None, str]]: ``(schema, type name)`` pairs, in
        column order, without repeats.
    """
    found: dict[tuple[str | None, str], None] = {}
    for column in table.columns:
        enum_type = column.type
        if isinstance(enum_type, sa.Enum) and enum_type.native_enum and enum_type.name:
            found[(enum_type.schema, enum_type.name)] = None
    return list(found)


def _declared_enum_types(metadata: sa.MetaData) -> dict[str, EnumTypeState]:
    """Collect every named enum type declared across the metadata.

    Columns sharing a type are grouped under it, because the replacement
    has to cast all of them in one operation — PostgreSQL will not drop
    the old type while any column still references it.

    Args:
        metadata (sa.MetaData): The project's model metadata.

    Returns:
        dict[str, EnumTypeState]: Type name to its declared state.
    """
    values: dict[str, tuple[str, ...]] = {}
    columns: dict[str, list[EnumColumnRef]] = {}
    for table in metadata.tables.values():
        for column in table.columns:
            enum_type = column.type
            if not isinstance(enum_type, sa.Enum) or not enum_type.name:
                continue
            values[enum_type.name] = tuple(enum_type.enums)
            columns.setdefault(enum_type.name, []).append(
                EnumColumnRef(table=table.name, column=column.name),
            )
    return {
        name: EnumTypeState(
            name=name,
            values=members,
            columns=tuple(columns[name]),
        )
        for name, members in values.items()
    }


def _existing_enum_types(
    connection: sa.Connection,
    declared: dict[str, EnumTypeState],
) -> dict[str, EnumTypeState]:
    """Read the enum members the database currently enforces.

    Args:
        connection (sa.Connection): The live migration connection.
        declared (dict[str, EnumTypeState]): What the metadata declares,
            used to know which tables to inspect on SQLite.

    Returns:
        dict[str, EnumTypeState]: Type name to its state in the
        database. A type the backend cannot report on is absent, which
        the caller treats as "do not touch".
    """
    dialect = connection.dialect.name
    if dialect == POSTGRESQL_DIALECT:
        return _existing_enum_types_postgresql(connection)
    if dialect == SQLITE_DIALECT:
        return _existing_enum_types_sqlite(connection, declared)
    return {}


def _existing_enum_types_postgresql(
    connection: sa.Connection,
) -> dict[str, EnumTypeState]:
    """Read enum labels from ``pg_enum``, in their declared order.

    Order matters: PostgreSQL sorts an enum column by label order, so a
    reordering is a real schema change even when the set is unchanged.

    Args:
        connection (sa.Connection): The live migration connection.

    Returns:
        dict[str, EnumTypeState]: Type name to its state.
    """
    rows = connection.execute(
        sa.text(
            "SELECT t.typname AS name, e.enumlabel AS label "
            "FROM pg_type t "
            "JOIN pg_enum e ON e.enumtypid = t.oid "
            "ORDER BY t.typname, e.enumsortorder",
        ),
    )
    labels: dict[str, list[str]] = {}
    for row in rows:
        labels.setdefault(row.name, []).append(row.label)
    return {
        name: EnumTypeState(name=name, values=tuple(values), columns=())
        for name, values in labels.items()
    }


def _existing_enum_types_sqlite(
    connection: sa.Connection,
    declared: dict[str, EnumTypeState],
) -> dict[str, EnumTypeState]:
    """Read enum members from the ``CHECK`` constraints SQLite enforces.

    Only constraints still in the shape SQLAlchemy generates are read;
    anything else is left out, so a hand-written constraint is never
    diffed against a guess.

    Args:
        connection (sa.Connection): The live migration connection.
        declared (dict[str, EnumTypeState]): What the metadata declares,
            which names the tables and constraints worth inspecting.

    Returns:
        dict[str, EnumTypeState]: Type name to its state.
    """
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names())
    found: dict[str, EnumTypeState] = {}

    for name, wanted in declared.items():
        for ref in wanted.columns:
            if ref.table not in tables:
                continue
            for constraint in inspector.get_check_constraints(ref.table):
                sqltext = constraint.get("sqltext") or ""
                if _check_column(sqltext) != ref.column:
                    continue
                values = _parse_check_values(sqltext)
                if values is None:
                    continue
                found[name] = EnumTypeState(
                    name=name,
                    values=values,
                    columns=wanted.columns,
                )
                break
    return found


def _declared_check_names(
    metadata: sa.MetaData | Sequence[sa.MetaData],
) -> dict[EnumColumnRef, str]:
    """Map each enum column to the name of the ``CHECK`` its type attaches.

    Args:
        metadata (sa.MetaData | Sequence[sa.MetaData]): The target
            metadata.

    Returns:
        dict[EnumColumnRef, str]: The type-bound check name per column,
        as the naming convention rendered it.
    """
    names: dict[EnumColumnRef, str] = {}
    for table in _metadata_tables(metadata):
        for constraint in table.constraints:
            if not (
                isinstance(constraint, sa.CheckConstraint)
                and getattr(constraint, "_type_bound", False)
                and isinstance(constraint.name, str)
            ):
                continue
            for column in constraint.columns:
                ref = EnumColumnRef(table=table.name, column=column.name)
                names[ref] = str(constraint.name)
    return names


def _renamed_enum_types(
    connection: sa.Connection,
    declared: dict[str, EnumTypeState],
    existing: dict[str, EnumTypeState],
    check_names: dict[EnumColumnRef, str],
) -> dict[str, str]:
    """Find declared enum types the database still holds under another name.

    Args:
        connection (sa.Connection): The live migration connection.
        declared (dict[str, EnumTypeState]): What the metadata declares.
        existing (dict[str, EnumTypeState]): What the database holds.
        check_names (dict[EnumColumnRef, str]): The declared check name
            per enum column, read on SQLite.

    Returns:
        dict[str, str]: Declared type name to the name the database holds.
        A type whose columns disagree, or whose old name is still declared
        by the metadata, is left out rather than guessed.
    """
    dialect = connection.dialect.name
    if dialect == POSTGRESQL_DIALECT:
        found = _renamed_enum_types_postgresql(connection, declared, existing)
    elif dialect == SQLITE_DIALECT:
        found = _renamed_enum_types_sqlite(connection, declared, check_names)
    else:
        return {}
    return {
        new: old for new, old in found.items() if old != new and old not in declared
    }


def _renamed_enum_types_postgresql(
    connection: sa.Connection,
    declared: dict[str, EnumTypeState],
    existing: dict[str, EnumTypeState],
) -> dict[str, str]:
    """Read which existing enum type the columns of a missing type use.

    Args:
        connection (sa.Connection): The live migration connection.
        declared (dict[str, EnumTypeState]): What the metadata declares.
        existing (dict[str, EnumTypeState]): The enum types in ``pg_enum``.

    Returns:
        dict[str, str]: Declared type name to the existing type every one
        of its columns uses today.
    """
    renamed: dict[str, str] = {}
    for name, wanted in declared.items():
        if name in existing:
            continue
        used: set[str] = set()
        for ref in wanted.columns:
            row = connection.execute(
                sa.text(
                    "SELECT udt_name FROM information_schema.columns "
                    "WHERE table_name = :table AND column_name = :column",
                ),
                {"table": ref.table, "column": ref.column},
            ).first()
            if row is not None:
                used.add(str(row[0]))
        if len(used) == 1:
            (old_name,) = used
            if old_name in existing:
                renamed[name] = old_name
    return renamed


def _renamed_enum_types_sqlite(
    connection: sa.Connection,
    declared: dict[str, EnumTypeState],
    check_names: dict[EnumColumnRef, str],
) -> dict[str, str]:
    """Read the enum name each column's SQLite ``CHECK`` still carries.

    The declared check name is split around the declared enum name; a
    reflected check on the same column with the same prefix and suffix
    but something else in the middle carries the old enum name. A column
    that already has a check under the declared name, or whose check
    already ends with the declared enum name (a database created under a
    naming convention the metadata does not declare), is not renamed.

    Args:
        connection (sa.Connection): The live migration connection.
        declared (dict[str, EnumTypeState]): What the metadata declares.
        check_names (dict[EnumColumnRef, str]): The declared check name
            per enum column.

    Returns:
        dict[str, str]: Declared type name to the old name its checks
        carry, when every column agrees.
    """
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names())
    renamed: dict[str, str] = {}
    for name, wanted in declared.items():
        old_names: set[str] = set()
        for ref in wanted.columns:
            expected = check_names.get(ref)
            if ref.table not in tables or expected is None or name not in expected:
                continue
            cut = expected.rfind(name)
            prefix, suffix = expected[:cut], expected[cut + len(name) :]
            reflected = [
                str(constraint.get("name") or "")
                for constraint in inspector.get_check_constraints(ref.table)
                if _check_column(str(constraint.get("sqltext") or "")) == ref.column
            ]
            if expected in reflected:
                continue
            for current in reflected:
                if current.endswith(f"{name}{suffix}"):
                    continue
                if (
                    current.startswith(prefix)
                    and current.endswith(suffix)
                    and len(current) > len(prefix) + len(suffix)
                ):
                    old_names.add(current[len(prefix) : len(current) - len(suffix)])
        if len(old_names) == 1:
            renamed[name] = old_names.pop()
    return renamed


def type_bound_check_include_object(
    metadata: sa.MetaData | Sequence[sa.MetaData] | None,
) -> Callable[[object, str | None, str, bool, object], bool]:
    """Build the ``include_object`` filter that hides enum ``CHECK`` drift.

    Alembic's CHECK comparison reads the constraint from the database but
    drops it from the metadata side: it collects metadata CHECKs through
    ``all_table_check_constraints``, which skips the ones a column's type
    attaches (SQLAlchemy marks them ``_type_bound``). On SQLite — where an
    ``Enum`` column is a ``VARCHAR`` plus a ``CHECK`` — the database
    therefore always shows one constraint the metadata does not, and
    ``alembic check`` fails on a clean ``upgrade head`` proposing
    ``remove_constraint`` for ``ck_<table>_<enum>``.

    A reflected ``CHECK`` whose name matches a type-bound CHECK declared in
    ``metadata`` **on the same table** is not drift: the column type
    recreates it. Returning ``False`` skips it; every other object is left
    to Alembic. The table is part of the key because two tables may carry a
    check of the same name under a project's own naming convention, and a
    match on the name alone would hide one table's drift behind the
    other's.

    A reflected enum-shaped ``CHECK`` (``<column> IN (...)``) on a column
    the metadata types with a check-carrying enum is hidden too, whatever
    its name. Its name can legitimately differ from the declared one —
    after :func:`~tempest_fastapi_sdk.db.enums.enum_type_name` stopped
    doubling the ``_enum`` suffix, or in a table an older SDK rebuilt —
    and the name-only match then proposed ``remove_constraint`` for the
    check that enforces the column. Renames and member changes are
    :func:`sync_enum_types`' job, which reads the same check.

    Pass it as ``include_object`` in ``context.configure``;
    :func:`~tempest_fastapi_sdk.db.alembic_env.run_alembic_env` does.

    Args:
        metadata (sa.MetaData | Sequence[sa.MetaData] | None): The
            autogenerate target metadata, or a sequence of metadatas.

    Returns:
        Callable[[object, str | None, str, bool, object], bool]: The
        ``include_object`` callback Alembic expects.
    """
    names = _type_bound_check_names(metadata)
    columns = (
        {(ref.table, ref.column) for ref in _declared_check_names(metadata)}
        if metadata is not None
        else set()
    )

    def include_object(
        object_: object,
        name: str | None,
        type_: str,
        reflected: bool,
        compare_to: object,
    ) -> bool:
        """Keep every object except a table's own type-bound enum check.

        Args:
            object_ (object): The object Alembic is considering — for a
                ``check_constraint`` it is the ``CheckConstraint``, whose
                ``table`` names the scope.
            name (str | None): The object's name, as Alembic reports it.
            type_ (str): The object kind (``"check_constraint"``, ...).
            reflected (bool): Whether the object came from the database.
            compare_to (object): The metadata counterpart, when there is one.

        Returns:
            bool: ``False`` to hide a reflected check that belongs to the
            same table and name as a declared type-bound check, or that
            is the enum check of a declared enum column; ``True``
            otherwise.
        """
        if type_ != "check_constraint" or not reflected:
            return True
        table = getattr(object_, "table", None)
        table_name = getattr(table, "name", None)
        if (table_name, name) in names:
            return False
        sqltext = getattr(object_, "sqltext", None)
        column = _check_column(str(sqltext)) if sqltext is not None else None
        return (table_name, column) not in columns

    return include_object


def _type_bound_check_names(
    metadata: sa.MetaData | Sequence[sa.MetaData] | None,
) -> set[tuple[str | None, str]]:
    """Collect the ``(table, name)`` of the type-bound CHECKs in metadata.

    ``_type_bound`` is the flag SQLAlchemy sets on the ``CheckConstraint``
    a column's ``Enum`` or ``Boolean`` type carries; reading it is a
    deliberate coupling, the same the renderer makes, and
    ``tests/db/test_alembic_env.py`` pins the behaviour end to end. The
    table name is part of the key so a check is matched only against the
    table that declares it.

    Args:
        metadata (sa.MetaData | Sequence[sa.MetaData] | None): The
            autogenerate target metadata, or a sequence of metadatas.

    Returns:
        set[tuple[str | None, str]]: The ``(table name, constraint name)``
        of every named type-bound CHECK. A constraint whose name is not a
        string (SQLAlchemy's symbolic ``NONE_NAME``) is skipped — the
        database has no name to match it.
    """
    if metadata is None:
        return set()
    metadatas: Sequence[sa.MetaData] = (
        (metadata,) if isinstance(metadata, sa.MetaData) else metadata
    )
    names: set[tuple[str | None, str]] = set()
    for single in metadatas:
        for table in single.tables.values():
            for constraint in table.constraints:
                if (
                    isinstance(constraint, sa.CheckConstraint)
                    and getattr(constraint, "_type_bound", False)
                    and isinstance(constraint.name, str)
                ):
                    names.add((table.name, constraint.name))
    return names
