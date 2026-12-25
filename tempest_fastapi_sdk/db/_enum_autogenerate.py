"""Autogenerate hooks that render enum types and diff their members.

:mod:`tempest_fastapi_sdk.db.enum_migrations` re-exports every public name
defined here, which is where consumers import them from; the split only
keeps that module under the repository's file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Final, Literal, cast

import sqlalchemy as sa
from alembic.autogenerate.api import AutogenContext
from alembic.operations.ops import (
    AddColumnOp,
    AlterColumnOp,
    CreateTableOp,
    DropColumnOp,
    MigrationScript,
    ModifyTableOps,
)
from alembic.runtime.migration import MigrationContext

from tempest_fastapi_sdk.db._enum_base import (
    EnumColumnRef,
    _check_name,
    _naming_convention,
)
from tempest_fastapi_sdk.db._enum_check_ops import CreateEnumCheckOp, DropEnumCheckOp
from tempest_fastapi_sdk.db._enum_introspection import (
    _declared_check_names,
    _declared_enum_types,
    _existing_enum_types,
    _renamed_enum_types,
)
from tempest_fastapi_sdk.db._enum_replace_ops import RenameEnumTypeOp, ReplaceEnumOp
from tempest_fastapi_sdk.db.datetime_type import NaiveUtcDateTime, UtcDateTime
from tempest_fastapi_sdk.db.enum_list import EnumList
from tempest_fastapi_sdk.db.service_secret import SecretText

_OMIT_FROM_MIGRATION: Final[Literal[False]] = cast("Literal[False]", None)
"""What :func:`render_enum_types` answers to leave an object out of the file.

At runtime this is ``None``. Alembic's renderer drops a ``None`` that a
``render_item`` returns for a constraint (``autogenerate/render.py`` keeps
only ``rcons is not None``), but its ``RenderItemFn`` type admits only
``str | Literal[False]``, so a function annotated with ``None`` in its
return is not assignable to ``render_item=`` and fails the consumer's
mypy on ``env.py``. Typing the sentinel as the protocol keeps the
behaviour and the assignment both.
"""


def render_enum_types(
    type_: str,
    obj: object,
    autogen_context: AutogenContext,
) -> str | Literal[False]:
    """Render an SDK column type as a self-contained SQLAlchemy type.

    Alembic's default renders a type it does not know as a dotted path
    into this package — ``tempest_fastapi_sdk.db.…`` — which the
    generated migration never imports, so the file raises ``NameError``
    (or ``F821`` under lint) the first time it runs. The SDK types that
    hit that path:

    * :class:`TempestEnum` renders as ``sa.Enum`` with the members
      spelled out, which avoids the import **and** freezes the members
      as they were when the migration was written — what a migration is
      supposed to record.
    * :class:`~tempest_fastapi_sdk.db.UtcDateTime` renders as
      ``sa.TIMESTAMP(timezone=True)`` and
      :class:`~tempest_fastapi_sdk.db.NaiveUtcDateTime` renders as
      ``sa.TIMESTAMP(timezone=False)``, the exact DDL they emit. The
      Python-side normalization they add is a runtime behaviour of the
      model, not of the schema, so a migration has no reason to carry
      it.
    * :class:`~tempest_fastapi_sdk.db.EnumList` renders as ``sa.JSON()``
      with a ``postgresql.JSONB()`` variant, and adds the import of
      ``postgresql`` to the file through ``autogen_context.imports``. The
      members stay out of it: the database does not check them.

    It also omits the ``CHECK`` constraint that an ``Enum`` (or a
    ``Boolean``) column carries because of its type — the one SQLAlchemy
    marks ``_type_bound``. The ``sa.Enum(..., create_constraint=True)``
    rendered on the column already recreates that ``CHECK`` where the
    backend needs it (SQLite), and PostgreSQL uses the native type.
    Alembic means to skip it on its own, but recognizes it only through
    ``constraint._create_rule.target``, which SQLAlchemy 2.1 no longer
    sets; there the migration came out with two explicit
    ``CheckConstraint`` per enum column, and PostgreSQL refused the
    second (``check constraint "ck_<table>_<enum>" already exists``).
    A ``CheckConstraint`` declared in ``__table_args__`` is not type
    bound and keeps rendering.

    Wire it into ``env.py`` as ``render_item=render_enum_types``.

    Args:
        type_ (str): What Alembic is rendering (``"type"``,
            ``"check"``, ``"column"``, …).
        obj (object): The object to render.
        autogen_context (AutogenContext): Alembic's rendering context.

    Returns:
        str | Literal[False]: The rendered expression; ``None`` (typed as
        ``Literal[False]``, see ``_OMIT_FROM_MIGRATION``) to omit the
        object from the migration; or ``False`` to let Alembic render it
        its own way. The annotation is Alembic's ``RenderItemFn``, so the
        function is assignable to ``render_item=`` under a type checker.
    """
    if type_ == "check":
        return _OMIT_FROM_MIGRATION if getattr(obj, "_type_bound", False) else False
    if type_ != "type":
        return False
    if isinstance(obj, UtcDateTime):
        return "sa.TIMESTAMP(timezone=True)"
    if isinstance(obj, NaiveUtcDateTime):
        return "sa.TIMESTAMP(timezone=False)"
    if isinstance(obj, SecretText):
        return "sa.Text()"
    if isinstance(obj, EnumList):
        autogen_context.imports.add("from sqlalchemy.dialects import postgresql")
        return 'sa.JSON().with_variant(postgresql.JSONB(), "postgresql")'
    if not isinstance(obj, sa.Enum):
        return False
    values = ", ".join(repr(value) for value in obj.enums)
    parts = [values] if values else []
    if obj.name:
        parts.append(f"name={obj.name!r}")
    parts.append(f"native_enum={obj.native_enum!r}")
    parts.append(f"create_constraint={obj.create_constraint!r}")
    return f"sa.Enum({', '.join(parts)})"


def sync_enum_types(
    context: MigrationContext,
    revision: str | Iterable[str | None],
    directives: list[MigrationScript],
) -> None:
    """Append :class:`ReplaceEnumOp` for every enum whose members changed.

    An ``alembic revision --autogenerate`` hook. Reads the enum members
    the database currently enforces, compares them with the metadata,
    and emits a replacement for each difference — the gap that makes
    adding a member to a Python enum a silent no-op today.

    Detection is best-effort **by design**: an enum the backend cannot
    report on is skipped rather than diffed against a guess, because
    emitting a wrong ``replace_enum`` would drop values from live rows.
    PostgreSQL is read from ``pg_enum``; SQLite from the generated
    ``CHECK`` constraint, and only when it still has the generated shape.

    A **renamed** type is detected too, and emitted as
    :class:`RenameEnumTypeOp` ahead of any replacement — the case
    :func:`~tempest_fastapi_sdk.db.enums.enum_type_name` creates for a
    class ending in ``Enum``, whose type used to be
    ``<name>_enum_enum``. On PostgreSQL the declared type is missing and
    every column it types is still typed by one other existing enum that
    the metadata no longer declares; on SQLite the column's enum
    ``CHECK`` carries a name that differs from the declared one only
    where the enum name sits.

    Args:
        context (MigrationContext): Alembic's ``MigrationContext``.
        revision (str | Iterable[str | None]): The revision being
            generated.
        directives (list[MigrationScript]): The scripts to amend.
    """
    if not directives:
        return
    script = directives[0]
    if script.upgrade_ops is None:
        return
    connection = context.connection
    if connection is None:
        return

    metadata = context.opts.get("target_metadata")
    if metadata is None:
        return

    declared = _declared_enum_types(metadata)
    existing = _existing_enum_types(connection, declared)
    renamed = _renamed_enum_types(
        connection, declared, existing, _declared_check_names(metadata)
    )

    for name, wanted in declared.items():
        old_name = renamed.get(name)
        current = existing.get(name)
        if old_name is not None:
            _drop_enum_type_swaps(script.upgrade_ops.ops, {old_name, name})
            if script.downgrade_ops is not None:
                _drop_enum_type_swaps(script.downgrade_ops.ops, {old_name, name})
            _append_with_reverse(
                script,
                RenameEnumTypeOp(old_name, name, columns=wanted.columns),
            )
            current = current or existing.get(old_name)
        if current is None or current.values == wanted.values:
            continue
        _append_with_reverse(
            script,
            ReplaceEnumOp(
                wanted.name,
                new_values=wanted.values,
                old_values=current.values,
                columns=wanted.columns,
            ),
        )


def _append_with_reverse(
    script: MigrationScript,
    operation: RenameEnumTypeOp | ReplaceEnumOp,
) -> None:
    """Append an operation to the upgrade and its reverse to the downgrade.

    The reverse goes to the **front** of the downgrade, so operations
    appended in order are undone in the opposite order, before anything
    autogenerate reversed. Without it the downgrade of a revision that
    renamed or replaced a type was empty, and ``downgrade`` left the
    database on the new definition while marking it as the old one.

    Args:
        script (MigrationScript): The script being generated.
        operation (RenameEnumTypeOp | ReplaceEnumOp): The operation.
    """
    assert script.upgrade_ops is not None
    script.upgrade_ops.ops.append(operation)
    if script.downgrade_ops is not None:
        script.downgrade_ops.ops.insert(0, operation.reverse())


def _drop_enum_type_swaps(op_list: list[Any], names: set[str]) -> None:
    """Remove autogenerate's type change between two names of one enum.

    On PostgreSQL, autogenerate compares an ``Enum`` column by type name
    and proposes ``alter_column(type_=...)`` from the old name to the new
    one — which fails with ``type "<new>" does not exist``, because the
    type is renamed, not created. :class:`RenameEnumTypeOp` replaces it,
    so the swap is dropped (an ``alter_column`` that also changes
    something else keeps that part), and a batch block left empty goes
    with it.

    Args:
        op_list (list[Any]): The operations to edit in place.
        names (set[str]): The old and the new type name.
    """
    for operation in list(op_list):
        nested: Any = getattr(operation, "ops", None)
        if isinstance(nested, list):
            _drop_enum_type_swaps(nested, names)
            if not nested:
                op_list.remove(operation)
            continue
        if not isinstance(operation, AlterColumnOp):
            continue
        before = operation.existing_type
        after = operation.modify_type
        if not (
            isinstance(before, sa.Enum)
            and isinstance(after, sa.Enum)
            and {before.name, after.name} == names
        ):
            continue
        operation.modify_type = None
        if not operation.has_changes():
            op_list.remove(operation)


def sqlite_enum_checks(
    context: MigrationContext,
    revision: str | Iterable[str | None],
    directives: list[MigrationScript],
) -> None:
    """Give every enum column its own SQLite ``CHECK``, and drop it with the column.

    An ``alembic revision --autogenerate`` hook, for the two places where
    the ``CHECK`` an ``sa.Enum(create_constraint=True)`` carries goes wrong
    under the batch mode the SDK's ``env.py`` turns on:

    * **Adding a column.** The check is named after the enum type, so two
      columns of one enum get two checks under one name, and the batch
      keeps one. Every enum ``add_column`` is rewritten to
      ``create_constraint=False`` and followed by
      :class:`CreateEnumCheckOp`, named as the model's metadata names that
      column's check — ``ck_<table>_<enum>``, or ``ck_<table>_<enum>_<column>``
      for the second and later columns of one enum in a table
      (:class:`~tempest_fastapi_sdk.db.enums.TempestEnum`). A
      ``create_table`` whose columns share an enum gets the same treatment
      for those later columns.
    * **Dropping a column.** The batch copies the reflected check that
      names the column into the rebuilt table, which then fails with
      ``no such column``. Every enum ``drop_column`` is preceded by
      :class:`DropEnumCheckOp`.

    Both operations are no-ops outside SQLite, so the same migration runs on
    PostgreSQL with no ``CHECK`` at all. Both the upgrade and the downgrade
    are rewritten. Compose it with the other hooks through
    :func:`~tempest_fastapi_sdk.db.alembic_hooks.compose_hooks`.

    Args:
        context (MigrationContext): Alembic's ``MigrationContext``.
        revision (str | Iterable[str | None]): The revision being
            generated.
        directives (list[MigrationScript]): The scripts to amend.
    """
    if not directives:
        return
    metadata = context.opts.get("target_metadata")
    check_names = _declared_check_names(metadata) if metadata is not None else {}
    convention = _naming_convention(metadata)
    script = directives[0]
    for container in (script.upgrade_ops, script.downgrade_ops):
        if container is not None:
            container.ops[:] = _with_enum_checks(
                container.ops, None, check_names, convention
            )


def _with_enum_checks(
    op_list: Sequence[Any],
    batch_table: str | None,
    check_names: dict[EnumColumnRef, str],
    convention: dict[Any, Any],
) -> list[Any]:
    """Rewrite one list of operations for :func:`sqlite_enum_checks`.

    Args:
        op_list (Sequence[Any]): The operations, top level or inside one
            ``ModifyTableOps`` (a batch block).
        batch_table (str | None): The batch's table, or ``None`` at top
            level.
        check_names (dict[EnumColumnRef, str]): The metadata's check name
            per enum column.
        convention (dict[Any, Any]): The metadata's naming convention, for
            columns the metadata no longer declares.

    Returns:
        list[Any]: The rewritten operations.
    """
    result: list[Any] = []
    for operation in op_list:
        if isinstance(operation, ModifyTableOps):
            operation.ops[:] = _with_enum_checks(
                operation.ops, operation.table_name, check_names, convention
            )
            result.append(operation)
        elif isinstance(operation, AddColumnOp):
            enum_type = _checked_enum(operation.column.type)
            if enum_type is None:
                result.append(operation)
                continue
            operation.column = _without_check(operation.column, enum_type)
            ref = EnumColumnRef(
                table=operation.table_name, column=operation.column.name
            )
            name = check_names.get(ref) or _check_name(
                convention, operation.table_name, operation.column.name, enum_type
            )
            result.extend(
                [
                    operation,
                    CreateEnumCheckOp(
                        operation.table_name,
                        operation.column.name,
                        enum_type.enums,
                        name=name,
                        schema=operation.schema,
                    ),
                ],
            )
        elif isinstance(operation, DropColumnOp):
            if _dropped_enum(operation) is not None:
                result.append(
                    DropEnumCheckOp(
                        operation.table_name,
                        operation.column_name,
                        schema=operation.schema,
                    ),
                )
            result.append(operation)
        elif isinstance(operation, CreateTableOp) and batch_table is None:
            result.append(operation)
            result.extend(_split_shared_enum_checks(operation, check_names, convention))
        else:
            result.append(operation)
    return result


def _split_shared_enum_checks(
    operation: CreateTableOp,
    check_names: dict[EnumColumnRef, str],
    convention: dict[Any, Any],
) -> list[CreateEnumCheckOp]:
    """Give the later columns of a shared enum in a new table their own check.

    The rendered ``sa.Enum`` names every column's check after the type, so
    the second column of one enum would reuse the first one's name — which
    SQLite accepts in ``CREATE TABLE``, and the next batch on the table then
    loses. Those columns are rewritten to ``create_constraint=False`` and
    get a :class:`CreateEnumCheckOp` each, under the metadata's name.

    Args:
        operation (CreateTableOp): The table being created; edited in place.
        check_names (dict[EnumColumnRef, str]): The metadata's check name
            per enum column.
        convention (dict[Any, Any]): The metadata's naming convention.

    Returns:
        list[CreateEnumCheckOp]: The checks to create after the table.
    """
    seen: set[str] = set()
    created: list[CreateEnumCheckOp] = []
    columns = list(operation.columns)
    for index, item in enumerate(columns):
        if not isinstance(item, sa.Column):
            continue
        enum_type = _checked_enum(item.type)
        if enum_type is None or enum_type.name is None:
            continue
        if enum_type.name not in seen:
            seen.add(enum_type.name)
            continue
        ref = EnumColumnRef(table=operation.table_name, column=item.name)
        name = check_names.get(ref) or _check_name(
            convention,
            operation.table_name,
            item.name,
            enum_type,
            per_column=True,
        )
        columns[index] = _without_check(item, enum_type)
        created.append(
            CreateEnumCheckOp(
                operation.table_name,
                item.name,
                enum_type.enums,
                name=name,
                schema=operation.schema,
            ),
        )
    operation.columns = columns
    return created


def _checked_enum(type_: Any) -> sa.Enum | None:
    """Return ``type_`` when it is an enum that carries a ``CHECK``.

    Args:
        type_ (Any): A column type.

    Returns:
        sa.Enum | None: The enum, or ``None`` for any other type or an
        enum created with ``create_constraint=False``.
    """
    if isinstance(type_, sa.Enum) and type_.create_constraint:
        return type_
    return None


def _dropped_enum(operation: DropColumnOp) -> sa.Enum | None:
    """Return the enum type of the column a ``drop_column`` removes.

    Args:
        operation (DropColumnOp): The drop.

    Returns:
        sa.Enum | None: The type, when autogenerate recorded the column
        and it is an enum that carries a ``CHECK``.
    """
    try:
        column = operation.to_column()
    except (AttributeError, ValueError):
        return None
    return _checked_enum(column.type)


def _without_check(column: sa.Column[Any], enum_type: sa.Enum) -> sa.Column[Any]:
    """Copy ``column`` with an equal enum type that carries no ``CHECK``.

    A copy, because the column of an autogenerated operation is the
    model's own ``Column``.

    Args:
        column (sa.Column[Any]): The column to copy.
        enum_type (sa.Enum): Its enum type.

    Returns:
        sa.Column[Any]: The copy, typed ``create_constraint=False``.
    """
    copy = column._copy()
    copy.type = sa.Enum(
        *enum_type.enums,
        name=enum_type.name,
        schema=enum_type.schema,
        native_enum=enum_type.native_enum,
        create_constraint=False,
    )
    return copy
