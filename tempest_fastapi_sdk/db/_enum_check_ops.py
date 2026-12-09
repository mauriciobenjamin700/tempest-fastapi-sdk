"""Alembic operations that add and drop enum ``CHECK``s and types.

:mod:`tempest_fastapi_sdk.db.enum_migrations` re-exports every public name
defined here, which is where consumers import them from; the split only
keeps that module under the repository's file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic.autogenerate import renderers
from alembic.autogenerate.api import AutogenContext
from alembic.autogenerate.render import _alembic_autogenerate_prefix
from alembic.operations import BatchOperations, MigrateOperation, Operations
from sqlalchemy.sql.elements import conv

from tempest_fastapi_sdk.db._enum_base import (
    SQLITE_DIALECT,
    _check_column,
    _parse_check_values,
    _sql_string,
)
from tempest_fastapi_sdk.db.search import POSTGRESQL_DIALECT


@Operations.register_operation("create_enum_check")
@BatchOperations.register_operation("create_enum_check", "batch_create_enum_check")
class CreateEnumCheckOp(MigrateOperation):
    """Create the ``CHECK`` that enforces an enum column on SQLite.

    SQLite has no enum type: the members live in a ``CHECK`` named by the
    naming convention. Left to ``sa.Enum(create_constraint=True)`` inside
    ``batch_alter_table``, that check is named after the **type**, so two
    columns of one enum produce two checks under one name and the batch,
    which keys constraints by name, keeps only the last — the other column
    then accepts any value, with nothing reporting it. This operation names
    the check explicitly, per column.

    It is a no-op on every other backend: PostgreSQL enforces the members
    through the native type and carries no ``CHECK``.

    :func:`sqlite_enum_checks` emits it after every enum ``add_column``
    (and after a ``create_table`` whose columns share an enum); it is also
    callable by hand as ``op.create_enum_check(...)`` or, inside a batch,
    ``batch_op.create_enum_check(...)``.

    Attributes:
        table_name (str): The table holding the column.
        column_name (str): The enum column.
        values (tuple[str, ...]): The members the check allows.
        name (str): The constraint name, used as given.
        schema (str | None): The table's schema.
    """

    def __init__(
        self,
        table_name: str,
        column_name: str,
        values: Sequence[str],
        *,
        name: str,
        schema: str | None = None,
    ) -> None:
        """Record which check to create.

        Args:
            table_name (str): The table holding the column.
            column_name (str): The enum column.
            values (Sequence[str]): The members the check allows.
            name (str): The constraint name, used as given (the naming
                convention is not applied a second time).
            schema (str | None): The table's schema.
        """
        self.table_name: str = table_name
        self.column_name: str = column_name
        self.values: tuple[str, ...] = tuple(values)
        self.name: str = name
        self.schema: str | None = schema

    @classmethod
    def create_enum_check(
        cls,
        operations: Operations,
        table_name: str,
        column_name: str,
        values: Sequence[str],
        *,
        name: str,
        schema: str | None = None,
    ) -> None:
        """Entry point registered as ``op.create_enum_check(...)``.

        Args:
            operations (Operations): Alembic's operations proxy.
            table_name (str): The table holding the column.
            column_name (str): The enum column.
            values (Sequence[str]): The members the check allows.
            name (str): The constraint name.
            schema (str | None): The table's schema.
        """
        operations.invoke(
            cls(table_name, column_name, values, name=name, schema=schema),
        )

    @classmethod
    def batch_create_enum_check(
        cls,
        operations: BatchOperations,
        column_name: str,
        values: Sequence[str],
        *,
        name: str,
    ) -> None:
        """Entry point registered as ``batch_op.create_enum_check(...)``.

        Args:
            operations (BatchOperations): Alembic's batch proxy.
            column_name (str): The enum column.
            values (Sequence[str]): The members the check allows.
            name (str): The constraint name.
        """
        operations.invoke(
            cls(
                operations.impl.table_name,
                column_name,
                values,
                name=name,
                schema=operations.impl.schema,
            ),
        )

    def reverse(self) -> DropEnumCheckOp:
        """Return the operation that undoes this one.

        Returns:
            DropEnumCheckOp: The drop of this column's enum check.
        """
        return DropEnumCheckOp(self.table_name, self.column_name, schema=self.schema)

    def to_diff_tuple(self) -> tuple[Any, ...]:
        """Describe the change so ``alembic check`` can report it.

        Returns:
            tuple[Any, ...]: ``("create_enum_check", <table>, <column>)``.
        """
        return ("create_enum_check", self.table_name, self.column_name)


@Operations.implementation_for(CreateEnumCheckOp)
def _run_create_enum_check(
    operations: Operations | BatchOperations,
    operation: CreateEnumCheckOp,
) -> None:
    """Add the check on SQLite, through a batch; skip every other backend.

    Inside a ``batch_alter_table`` the constraint joins the batch's own
    rebuild; outside one, a batch is opened for it, because SQLite cannot
    ``ALTER TABLE ... ADD CONSTRAINT``.

    Args:
        operations (Operations): Alembic's operations proxy, or the batch
            proxy when invoked as ``batch_op.create_enum_check``.
        operation (CreateEnumCheckOp): The check to create.
    """
    dialect = operations.migration_context.dialect
    if dialect.name != SQLITE_DIALECT:
        return
    labels = ", ".join(_sql_string(value) for value in operation.values)
    condition = (
        f"{dialect.identifier_preparer.quote(operation.column_name)} IN ({labels})"
    )
    if isinstance(operations, BatchOperations):
        operations.create_check_constraint(conv(operation.name), condition)
        return
    with operations.batch_alter_table(
        operation.table_name, schema=operation.schema
    ) as batch:
        batch.create_check_constraint(conv(operation.name), condition)


@Operations.register_operation("drop_enum_check")
@BatchOperations.register_operation("drop_enum_check", "batch_drop_enum_check")
class DropEnumCheckOp(MigrateOperation):
    """Drop the SQLite ``CHECK`` of an enum column, before dropping the column.

    SQLite's batch mode copies every reflected ``CHECK`` into the rebuilt
    table and cannot tell which column a check text names, so
    ``batch_op.drop_column("age_range")`` rebuilt the table with
    ``CHECK (age_range IN (...))`` still attached and failed with
    ``no such column: age_range`` — the downgrade of every enum
    ``add_column`` broke. This operation reads the table's checks, picks the
    ones in the generated ``<column> IN (...)`` shape for this column, and
    drops them by name, whatever name they carry.

    It is a no-op on every other backend. :func:`sqlite_enum_checks` emits it
    before every enum ``drop_column``.

    Attributes:
        table_name (str): The table holding the column.
        column_name (str): The enum column.
        schema (str | None): The table's schema.
    """

    def __init__(
        self,
        table_name: str,
        column_name: str,
        *,
        schema: str | None = None,
    ) -> None:
        """Record which column's check to drop.

        Args:
            table_name (str): The table holding the column.
            column_name (str): The enum column.
            schema (str | None): The table's schema.
        """
        self.table_name: str = table_name
        self.column_name: str = column_name
        self.schema: str | None = schema

    @classmethod
    def drop_enum_check(
        cls,
        operations: Operations,
        table_name: str,
        column_name: str,
        *,
        schema: str | None = None,
    ) -> None:
        """Entry point registered as ``op.drop_enum_check(...)``.

        Args:
            operations (Operations): Alembic's operations proxy.
            table_name (str): The table holding the column.
            column_name (str): The enum column.
            schema (str | None): The table's schema.
        """
        operations.invoke(cls(table_name, column_name, schema=schema))

    @classmethod
    def batch_drop_enum_check(
        cls,
        operations: BatchOperations,
        column_name: str,
    ) -> None:
        """Entry point registered as ``batch_op.drop_enum_check(...)``.

        Args:
            operations (BatchOperations): Alembic's batch proxy.
            column_name (str): The enum column.
        """
        operations.invoke(
            cls(
                operations.impl.table_name,
                column_name,
                schema=operations.impl.schema,
            ),
        )

    def to_diff_tuple(self) -> tuple[Any, ...]:
        """Describe the change so ``alembic check`` can report it.

        Returns:
            tuple[Any, ...]: ``("drop_enum_check", <table>, <column>)``.
        """
        return ("drop_enum_check", self.table_name, self.column_name)


@Operations.implementation_for(DropEnumCheckOp)
def _run_drop_enum_check(
    operations: Operations | BatchOperations,
    operation: DropEnumCheckOp,
) -> None:
    """Drop the column's enum checks on SQLite; skip every other backend.

    Args:
        operations (Operations): Alembic's operations proxy, or the batch
            proxy when invoked as ``batch_op.drop_enum_check``.
        operation (DropEnumCheckOp): The drop to perform.

    Raises:
        NotImplementedError: On SQLite in offline (``--sql``) mode, where
            the checks cannot be read.
    """
    context = operations.migration_context
    if context.dialect.name != SQLITE_DIALECT:
        return
    if context.as_sql:
        raise NotImplementedError(
            "drop_enum_check needs a live connection on SQLite: it reads the "
            "table's CHECK constraints to find the ones naming the column.",
        )
    inspector = sa.inspect(operations.get_bind())
    names = list(
        dict.fromkeys(
            str(check["name"])
            for check in inspector.get_check_constraints(
                operation.table_name, schema=operation.schema
            )
            if check.get("name")
            and _check_column(str(check.get("sqltext") or "")) == operation.column_name
            and _parse_check_values(str(check.get("sqltext") or "")) is not None
        ),
    )
    if not names:
        return
    if isinstance(operations, BatchOperations):
        for name in names:
            operations.drop_constraint(conv(name), type_="check")
        return
    with operations.batch_alter_table(
        operation.table_name, schema=operation.schema
    ) as batch:
        for name in names:
            batch.drop_constraint(conv(name), type_="check")


@renderers.dispatch_for(CreateEnumCheckOp)
def _render_create_enum_check(
    autogen_context: AutogenContext,
    operation: CreateEnumCheckOp,
) -> str:
    """Render :class:`CreateEnumCheckOp`, as ``batch_op.`` inside a batch.

    Args:
        autogen_context (AutogenContext): Alembic's rendering context.
        operation (CreateEnumCheckOp): The operation to render.

    Returns:
        str: The ``create_enum_check(...)`` call.
    """
    prefix = _alembic_autogenerate_prefix(autogen_context)
    parts = [] if prefix == "batch_op." else [repr(operation.table_name)]
    parts.extend(
        [
            repr(operation.column_name),
            repr(list(operation.values)),
            f"name={operation.name!r}",
        ],
    )
    if operation.schema and prefix != "batch_op.":
        parts.append(f"schema={operation.schema!r}")
    return f"{prefix}create_enum_check({', '.join(parts)})"


@renderers.dispatch_for(DropEnumCheckOp)
def _render_drop_enum_check(
    autogen_context: AutogenContext,
    operation: DropEnumCheckOp,
) -> str:
    """Render :class:`DropEnumCheckOp`, as ``batch_op.`` inside a batch.

    Args:
        autogen_context (AutogenContext): Alembic's rendering context.
        operation (DropEnumCheckOp): The operation to render.

    Returns:
        str: The ``drop_enum_check(...)`` call.
    """
    prefix = _alembic_autogenerate_prefix(autogen_context)
    parts = [] if prefix == "batch_op." else [repr(operation.table_name)]
    parts.append(repr(operation.column_name))
    if operation.schema and prefix != "batch_op.":
        parts.append(f"schema={operation.schema!r}")
    return f"{prefix}drop_enum_check({', '.join(parts)})"


@Operations.register_operation("create_enum_type")
class CreateEnumTypeOp(MigrateOperation):
    """Create a PostgreSQL ``ENUM`` type, and do nothing on other backends.

    ``op.create_table`` creates the native type of its enum columns;
    ``op.add_column`` does not, so adding an enum column whose type is new
    to an existing table failed with ``type "<name>" does not exist``.
    :func:`create_enum_types_on_add_column` puts this operation ahead of
    such an ``add_column``; it is also callable by hand as
    ``op.create_enum_type("order_status_enum", ["open", "done"])``.

    Online, the type is created only when it does not exist yet, so a type
    another table already uses is left alone. In offline (``--sql``) mode
    there is no connection to ask, and a plain ``CREATE TYPE`` is written.
    SQLite has no type — the members live in a ``CHECK`` — so the operation
    is a no-op there.

    Reversible: :meth:`reverse` is :class:`DropEnumTypeOp`.

    Attributes:
        name (str): The enum type name.
        values (tuple[str, ...]): The members, in order.
        schema (str | None): The schema holding the type, or ``None`` for
            the connection's search path.
    """

    def __init__(
        self,
        name: str,
        values: Sequence[str],
        *,
        schema: str | None = None,
    ) -> None:
        """Record which type to create.

        Args:
            name (str): The enum type name.
            values (Sequence[str]): The members, in order.
            schema (str | None): The schema holding the type.
        """
        self.name: str = name
        self.values: tuple[str, ...] = tuple(values)
        self.schema: str | None = schema

    @classmethod
    def create_enum_type(
        cls,
        operations: Operations,
        name: str,
        values: Sequence[str],
        *,
        schema: str | None = None,
    ) -> None:
        """Entry point registered as ``op.create_enum_type(...)``.

        Args:
            operations (Operations): Alembic's operations proxy.
            name (str): The enum type name.
            values (Sequence[str]): The members, in order.
            schema (str | None): The schema holding the type.
        """
        operations.invoke(cls(name, values, schema=schema))

    def reverse(self) -> DropEnumTypeOp:
        """Return the operation that undoes this one.

        Returns:
            DropEnumTypeOp: The drop of this type.
        """
        return DropEnumTypeOp(self.name, schema=self.schema)

    def to_diff_tuple(self) -> tuple[Any, ...]:
        """Describe the change so ``alembic check`` can report it.

        Returns:
            tuple[Any, ...]: ``("create_enum_type", <name>, <members>)``.
        """
        return ("create_enum_type", self.name, self.values)


@Operations.implementation_for(CreateEnumTypeOp)
def _run_create_enum_type(
    operations: Operations,
    operation: CreateEnumTypeOp,
) -> None:
    """Emit ``CREATE TYPE`` on PostgreSQL when the type is missing.

    Args:
        operations (Operations): Alembic's operations proxy.
        operation (CreateEnumTypeOp): The type to create.
    """
    context = operations.migration_context
    dialect = context.dialect
    if dialect.name != POSTGRESQL_DIALECT:
        return
    if not context.as_sql:
        exists = (
            operations.get_bind()
            .execute(
                sa.text(
                    "SELECT 1 FROM pg_type t "
                    "JOIN pg_namespace n ON n.oid = t.typnamespace "
                    "WHERE t.typname = :name "
                    "AND n.nspname = COALESCE(:schema, current_schema())",
                ),
                {"name": operation.name, "schema": operation.schema},
            )
            .first()
        )
        if exists is not None:
            return
    preparer = dialect.identifier_preparer
    name = preparer.quote(operation.name)
    if operation.schema:
        name = f"{preparer.quote_schema(operation.schema)}.{name}"
    labels = ", ".join(_sql_string(value) for value in operation.values)
    operations.execute(f"CREATE TYPE {name} AS ENUM ({labels})")


@renderers.dispatch_for(CreateEnumTypeOp)
def _render_create_enum_type(
    autogen_context: AutogenContext,
    operation: CreateEnumTypeOp,
) -> str:
    """Render :class:`CreateEnumTypeOp` as the call that reproduces it.

    Args:
        autogen_context (AutogenContext): Alembic's rendering context.
        operation (CreateEnumTypeOp): The operation to render.

    Returns:
        str: The ``op.create_enum_type(...)`` call.
    """
    parts = [repr(operation.name), repr(list(operation.values))]
    if operation.schema:
        parts.append(f"schema={operation.schema!r}")
    return f"op.create_enum_type({', '.join(parts)})"


@Operations.register_operation("drop_enum_type")
class DropEnumTypeOp(MigrateOperation):
    """Drop a PostgreSQL ``ENUM`` type, and do nothing on other backends.

    ``op.drop_table`` removes the table but not the native type its
    ``create_table`` created, so a ``downgrade`` followed by an
    ``upgrade`` fails with ``type "<name>" already exists``. This
    operation emits ``DROP TYPE IF EXISTS``, which is safe to run when
    the type is already gone. SQLite has no type to drop — the enum
    lives in a ``CHECK`` that leaves with its table — so the operation
    is a no-op there and on every other backend.

    :func:`drop_enum_types_on_downgrade` appends it to autogenerated
    downgrades; it is also callable by hand as
    ``op.drop_enum_type("order_status_enum")``.

    Attributes:
        name (str): The enum type name.
        schema (str | None): The schema holding the type, or ``None``
            for the connection's search path.
    """

    def __init__(self, name: str, *, schema: str | None = None) -> None:
        """Record which type to drop.

        Args:
            name (str): The enum type name.
            schema (str | None): The schema holding the type.
        """
        self.name: str = name
        self.schema: str | None = schema

    @classmethod
    def drop_enum_type(
        cls,
        operations: Operations,
        name: str,
        *,
        schema: str | None = None,
    ) -> None:
        """Entry point registered as ``op.drop_enum_type(...)``.

        Args:
            operations (Operations): Alembic's operations proxy.
            name (str): The enum type name.
            schema (str | None): The schema holding the type.
        """
        operations.invoke(cls(name, schema=schema))


@Operations.implementation_for(DropEnumTypeOp)
def _run_drop_enum_type(operations: Operations, operation: DropEnumTypeOp) -> None:
    """Emit ``DROP TYPE IF EXISTS`` on PostgreSQL; skip every other backend.

    The dialect is read from the migration context rather than from a
    bind, so the statement also lands in an offline (``--sql``) script.

    Args:
        operations (Operations): Alembic's operations proxy.
        operation (DropEnumTypeOp): The drop to perform.
    """
    dialect = operations.migration_context.dialect
    if dialect.name != POSTGRESQL_DIALECT:
        return
    preparer = dialect.identifier_preparer
    name = preparer.quote(operation.name)
    if operation.schema:
        name = f"{preparer.quote_schema(operation.schema)}.{name}"
    operations.execute(f"DROP TYPE IF EXISTS {name}")


@renderers.dispatch_for(DropEnumTypeOp)
def _render_drop_enum_type(
    autogen_context: AutogenContext,
    operation: DropEnumTypeOp,
) -> str:
    """Render :class:`DropEnumTypeOp` as the call that reproduces it.

    Args:
        autogen_context (AutogenContext): Alembic's rendering context.
        operation (DropEnumTypeOp): The operation to render.

    Returns:
        str: The ``op.drop_enum_type(...)`` call.
    """
    parts = [repr(operation.name)]
    if operation.schema:
        parts.append(f"schema={operation.schema!r}")
    return f"op.drop_enum_type({', '.join(parts)})"
