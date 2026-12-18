"""Atomic create-or-fetch by natural key: ``get_or_create`` and ``add_or_return``.

:class:`~tempest_fastapi_sdk.db.repository.BaseRepository` inherits this
unchanged; the split only keeps :mod:`tempest_fastapi_sdk.db.repository`
under the repository's file-size ceiling.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, cast

from sqlalchemy import Column, Index, UniqueConstraint, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import ColumnProperty, InstanceState

from tempest_fastapi_sdk.db._repository_bulk import _RepositoryBulk
from tempest_fastapi_sdk.db._repository_types import (
    ModelType,
    PrimaryKeyT,
    ResponseT,
)
from tempest_fastapi_sdk.db.integrity import describe_database_error
from tempest_fastapi_sdk.db.upsert import dialect_insert

logger = logging.getLogger("tempest_fastapi_sdk.db.repository")
"""The repository's logger, under the public module's name so filters keep matching."""

_GET_OR_CREATE_ATTEMPTS: int = 2
"""How many ``INSERT ... DO NOTHING`` + ``SELECT`` rounds :meth:`get_or_create` runs.

The second round covers a row deleted between the conflicting insert and
the read that should have found it; a third would only loop on a row
that is never visible to this repository (another tenant's, say).
"""


class _RepositoryGetOrCreate(_RepositoryBulk[ModelType, ResponseT, PrimaryKeyT]):
    """Create a row by its natural key, or hand back the one that exists."""

    async def get_or_create(
        self,
        values: Mapping[str, object],
        *,
        conflict_columns: Sequence[str],
        defaults: Mapping[str, object] | None = None,
        commit: bool = True,
    ) -> tuple[ModelType, bool]:
        """Insert the row keyed by ``conflict_columns``, or return the existing one.

        Runs ``INSERT ... ON CONFLICT (conflict_columns) DO NOTHING
        RETURNING *``. A returned row was created by this call. No row
        means the key already exists, and one ``SELECT`` by the key reads
        it. The existing row is never written to: no ``UPDATE``, so no
        row lock, no ``onupdate`` (``updated_at`` keeps its value), no
        trigger.

        This is what ``bulk_upsert(..., on_conflict="nothing",
        returning="rows")`` cannot do alone: with ``DO NOTHING`` the
        ``RETURNING`` clause only yields **inserted** rows, so an existing
        key comes back as ``[]``. And ``first()`` followed by ``add()``
        races: two requests both miss in ``first()`` and the second fails
        on the unique constraint with the conflict exception. Here the
        database resolves the race — a concurrent session inserting the
        same key waits for the first to commit, then skips the insert and
        reads the row, so exactly one caller sees ``created=True``.

        If the key conflicts but the ``SELECT`` finds nothing (the row
        was deleted in between), the round runs once more. When the
        second round finds nothing either, the conflict exception is
        raised instead of looping. That is also what happens when the
        conflicting row is outside this repository's scope: in a
        :class:`~tempest_fastapi_sdk.db.tenant.TenantScopedRepository`
        the tenant column is stamped on the insert and ANDed on the
        ``SELECT``, so a row of another tenant with the same key (under a
        unique constraint that does not include the tenant column) is
        never returned.

        Only a conflict on ``conflict_columns`` is resolved. A violation
        of any other constraint (another unique index, a foreign key,
        ``NOT NULL``) raises the repository's conflict exception, as
        :meth:`add` does. Repository signals are not emitted, as in
        :meth:`bulk_upsert`.

        Args:
            values (Mapping[str, object]): Column name to value for the
                row, keyed by column name as in :meth:`bulk_upsert`.
                Every name in ``conflict_columns`` must be present: those
                values identify the row.
            conflict_columns (Sequence[str]): The natural-key columns.
                They must match a full UNIQUE constraint or unique index
                (or the primary key), as ``ON CONFLICT`` requires.
            defaults (Mapping[str, object] | None): Columns written only
                when the row is created. An existing row keeps its
                values. A name may not appear in both ``values`` and
                ``defaults``.
            commit (bool): ``True`` (the default) ends the call the way
                every write method does. ``False`` only flushes, so the
                call joins the caller's open transaction and the caller
                commits.

        Returns:
            tuple[ModelType, bool]: The row, loaded (reading an attribute
            after the commit does not hit the database lazily), and
            ``True`` when this call created it, ``False`` when it already
            existed.

        Raises:
            ConflictException: On an integrity violation other than the
                resolved conflict, or when the conflicting row is not
                visible to this repository after two rounds (the
                ``create_conflict_exception`` of this instance).
            NotImplementedError: When the dialect is neither PostgreSQL
                nor SQLite.
            ValueError: When ``conflict_columns`` is empty, names a column
                missing from ``values``, or when ``values`` and
                ``defaults`` share a name.
        """
        if not conflict_columns:
            raise ValueError("get_or_create requires at least one conflict column.")
        missing = [name for name in conflict_columns if name not in values]
        if missing:
            raise ValueError(
                f"get_or_create: conflict column(s) {missing} missing from values; "
                "the key identifies the row, so every conflict column needs a value.",
            )
        overlap = sorted(set(values) & set(defaults or {}))
        if overlap:
            raise ValueError(
                f"get_or_create: {overlap} given in both values and defaults; "
                "pass each column once.",
            )
        row = {**values, **(defaults or {})}
        return await self._insert_or_fetch(
            row,
            list(conflict_columns),
            commit=commit,
            operation="get_or_create",
        )

    async def add_or_return(
        self,
        model: ModelType,
        *,
        conflict_columns: Sequence[str] | None = None,
        commit: bool = True,
    ) -> tuple[ModelType, bool]:
        """Insert a new instance, or return the stored row with the same key.

        The instance-taking form of :meth:`get_or_create`, for the call
        site that already builds the model (from ``map_to_model``, a
        schema or a factory) and would otherwise call :meth:`add` and get
        the conflict exception on a repeated key. The values of the
        columns set on ``model`` are inserted with the same atomic
        ``INSERT ... ON CONFLICT DO NOTHING`` and, when the key exists,
        the same ``SELECT`` by key.

        ``model`` is never added to the session. Always use the returned
        instance: on ``created=False`` it is the row from the database
        and ``model`` is discarded, so it is not left pending for the
        next flush to insert (and fail on). Values on ``model`` that
        differ from the existing row are **not** applied — this is not an
        upsert; use :meth:`bulk_upsert` with ``on_conflict="update"`` to
        rewrite the row.

        A column whose attribute was never set, or is ``None`` while the
        column has a default or is part of the primary key, is left out
        of the insert, so its default (``id``, ``created_at``) fills it
        as on a normal flush.

        Args:
            model (ModelType): A transient instance, not yet in a session.
            conflict_columns (Sequence[str] | None): The natural-key
                columns. ``None`` infers them from the table: its only
                UNIQUE constraint or full unique index outside the
                primary key (a ``unique=True`` column counts as one).
                Zero or several candidates raise ``ValueError`` instead
                of picking one.
            commit (bool): As in :meth:`get_or_create`.

        Returns:
            tuple[ModelType, bool]: The persisted row and ``True`` when
            this call created it; the stored row and ``False`` when the
            key already existed.

        Raises:
            ConflictException: As in :meth:`get_or_create`.
            NotImplementedError: When the dialect is neither PostgreSQL
                nor SQLite.
            ValueError: When ``model`` is already in a session or
                persisted, when ``conflict_columns`` is ``None`` and the
                table has zero or several unique constraints, or when a
                conflict column has no value on ``model``.
        """
        state = cast("InstanceState[ModelType]", inspect(model))
        if not state.transient:
            raise ValueError(
                f"add_or_return expects a new {self.model.__name__} instance; "
                "this one is already in a session or persisted.",
            )
        self._prepare_insert(model)
        columns = (
            list(conflict_columns)
            if conflict_columns is not None
            else self._infer_conflict_columns()
        )
        row = self._instance_insert_values(model)
        missing = [name for name in columns if name not in row]
        if missing:
            raise ValueError(
                f"add_or_return: conflict column(s) {missing} have no value on "
                f"the {self.model.__name__} instance.",
            )
        return await self._insert_or_fetch(
            row,
            columns,
            commit=commit,
            operation="add_or_return",
        )

    def _infer_conflict_columns(self) -> list[str]:
        """Return the columns of the table's only unique key outside the primary key.

        Collects every ``UniqueConstraint`` (a ``unique=True`` column
        creates one) and every unique ``Index`` without a partial
        ``WHERE``, which ``ON CONFLICT`` could not target by columns
        alone. A key equal to the primary key is ignored.

        Returns:
            list[str]: The column names of the single candidate.

        Raises:
            ValueError: When the table has no candidate or more than one.
        """
        table = self.model.__mapper__.local_table
        primary = {column.name for column in table.primary_key}
        candidates: list[tuple[str, ...]] = []
        for constraint in getattr(table, "constraints", ()):
            if isinstance(constraint, UniqueConstraint):
                candidates.append(tuple(column.name for column in constraint.columns))
        for index in getattr(table, "indexes", ()):
            if not isinstance(index, Index) or not index.unique:
                continue
            partial = any(
                options.get("where") is not None
                for options in index.dialect_options.values()
            )
            if partial or any(
                getattr(expr, "name", None) is None for expr in index.expressions
            ):
                continue
            candidates.append(tuple(column.name for column in index.columns))
        keys = list(dict.fromkeys(key for key in candidates if set(key) != primary))
        if len(keys) != 1:
            found = "no unique constraint" if not keys else f"{len(keys)}: {keys}"
            raise ValueError(
                f"add_or_return: cannot infer conflict_columns for "
                f"{self.model.__name__} ({found}); pass conflict_columns explicitly.",
            )
        return list(keys[0])

    def _instance_insert_values(self, model: ModelType) -> dict[str, object]:
        """Return the column values set on ``model``, keyed by column name.

        Reads the instance's own state, so an attribute never assigned is
        absent rather than loaded. ``None`` on a column with a default,
        or on a primary-key column, is dropped so the default fills it.

        Args:
            model (ModelType): The transient instance.

        Returns:
            dict[str, object]: Column name to value, ready for an insert.
        """
        state = cast("InstanceState[ModelType]", inspect(model))
        table = self.model.__mapper__.local_table
        values: dict[str, object] = {}
        for prop in state.mapper.column_attrs:
            if not isinstance(prop, ColumnProperty) or prop.key not in state.dict:
                continue
            column = prop.columns[0]
            if not isinstance(column, Column) or column.table is not table:
                continue
            value = state.dict[prop.key]
            if value is None and (
                column.primary_key
                or column.default is not None
                or column.server_default is not None
            ):
                continue
            values[column.name] = value
        return values

    async def _insert_or_fetch(
        self,
        row: dict[str, object],
        conflict_columns: list[str],
        *,
        commit: bool,
        operation: str,
    ) -> tuple[ModelType, bool]:
        """Run the ``DO NOTHING`` insert and, without a row, the read by key.

        Shared by :meth:`get_or_create` and :meth:`add_or_return`. The
        insert goes through :meth:`_prepare_insert_rows`, so a subclass
        that stamps a column on bulk inserts (the tenant id) stamps it
        here too; the read goes through :meth:`_apply_filters`, so the
        same subclass scopes it.

        Args:
            row (dict[str, object]): Column name to value to insert.
            conflict_columns (list[str]): The ``ON CONFLICT`` target.
            commit (bool): Commit (through :meth:`_commit`) or only flush.
            operation (str): Method name, for the log line.

        Returns:
            tuple[ModelType, bool]: The row and whether it was created.

        Raises:
            ConflictException: On another integrity violation, or when
                the conflicting row stays invisible after
                :data:`_GET_OR_CREATE_ATTEMPTS` rounds.
        """
        prepared = self._prepare_insert_rows([dict(row)])[0]
        table = self.model.__mapper__.local_table
        key = {name: prepared[name] for name in conflict_columns}
        found: ModelType | None = None
        created = False
        try:
            for _ in range(_GET_OR_CREATE_ATTEMPTS):
                stmt: Any = (
                    dialect_insert(self.session, self.model)
                    .values(prepared)
                    .on_conflict_do_nothing(index_elements=conflict_columns)
                    .returning(self.model)
                )
                found = (
                    await self.session.scalars(
                        stmt,
                        execution_options={"populate_existing": True},
                    )
                ).first()
                if found is not None:
                    created = True
                    break
                query = select(self.model).where(
                    *(table.c[name] == value for name, value in key.items())
                )
                query = self._apply_filters(query, {})
                found = (
                    await self.session.scalars(
                        query.execution_options(populate_existing=True),
                    )
                ).first()
                if found is not None:
                    break
            if commit:
                await self._commit()
            else:
                await self.session.flush()
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.%s: %s",
                self.model.__name__,
                operation,
                describe_database_error(exc),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise
        if found is None:
            logger.warning(
                "%s.%s: key %s conflicts with a row this repository cannot read",
                self.model.__name__,
                operation,
                sorted(conflict_columns),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            )
        if commit:
            await self._load_server_values([found])
        return found, created
