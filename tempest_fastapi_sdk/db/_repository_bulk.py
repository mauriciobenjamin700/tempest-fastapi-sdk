"""Set-based updates, bulk inserts and upserts of the repository.

:class:`~tempest_fastapi_sdk.db.repository.BaseRepository` inherits this
unchanged; the split only keeps :mod:`tempest_fastapi_sdk.db.repository`
under the repository's file-size ceiling.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import (
    Any,
    List,
    Literal,
    cast,
    overload,
)

from sqlalchemy import (
    ColumnElement,
    CursorResult,
    and_,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from tempest_fastapi_sdk.db._repository_types import (
    ModelType,
    PrimaryKeyT,
    ResponseT,
    UpsertSet,
)
from tempest_fastapi_sdk.db._repository_writes import _RepositoryWrites
from tempest_fastapi_sdk.db.expressions import (
    F,
    WhereClause,
)
from tempest_fastapi_sdk.db.integrity import describe_database_error
from tempest_fastapi_sdk.db.upsert import dialect_insert

logger = logging.getLogger("tempest_fastapi_sdk.db.repository")
"""The repository's logger, under the public module's name so filters keep matching."""


class _RepositoryBulk(_RepositoryWrites[ModelType, ResponseT, PrimaryKeyT]):
    """Write many rows in one statement: ``UPDATE ... WHERE``, insert, upsert."""

    async def bulk_update(
        self,
        filters: dict[str, Any],
        values: dict[str, Any],
    ) -> int:
        """Issue a single ``UPDATE ... WHERE`` against the table.

        Bypasses the unit-of-work entirely — useful for mass mutations
        that don't need to refresh each affected row in the session.

        A value may be an :class:`F` expression to compute the new value
        from existing columns in the database — ``{"stock": F("stock") -
        1}`` decrements atomically, with no read-modify-write race.

        Args:
            filters (dict[str, Any]): Column name to the value identifying the rows
                to mutate, ANDed together, e.g.
                ``{"user_id": 1234, "is_active": True}``. A list is ``IN``, ``None``
                is ``IS NULL``, and a ``<column>__<op>`` key applies an operator
                (``{"price__gte": 10}``); every convention is listed on this class.
                An unknown column or operator raises ``UnknownFilterKeyException``
                before the statement runs, so a typo never widens the write.
                An empty mapping is rejected to prevent accidental table-wide
                updates.
            values (dict[str, Any]): Column-value pairs to set on the
                matching rows. An :class:`F` value is resolved to a SQL
                expression against this repository's model.

        Returns:
            int: The number of rows affected.

        Raises:
            ValueError: If ``filters`` is empty.
            ConflictException: On integrity violations.
        """
        if not filters:
            raise ValueError(
                "bulk_update requires non-empty filters; "
                "pass an explicit truthy condition to update every row."
            )
        affected, _ = await self._execute_update(
            filters,
            values,
            None,
            (),
            operation="bulk_update",
        )
        return affected

    async def update_returning(
        self,
        filters: dict[str, Any],
        values: dict[str, Any],
        *,
        returning: Sequence[str],
        where: WhereClause | None = None,
    ) -> List[dict[str, Any]]:
        """Run one conditional ``UPDATE ... RETURNING`` and hand back the rows.

        The read-back half of :meth:`bulk_update`: the same single
        statement, with the post-update value of each ``returning``
        column read in the same round trip. That is what turns a
        conditional write into a decision the caller can act on —
        ``{"wallet_cents": F("wallet_cents") - 500}`` filtered by
        ``{"id": user_id, "wallet_cents__gte": 500}`` either debits and
        returns the new balance, or matches nothing and returns ``[]``,
        with no window between the check and the write for a concurrent
        request to slip into.

        Reading first and writing after is the shape this replaces, and
        a ``SELECT ... FOR UPDATE`` does not rescue it portably: the
        SQLite dialect drops ``FOR UPDATE`` from the emitted SQL without
        a warning, so the lock exists only on PostgreSQL.

        ``RETURNING`` needs PostgreSQL, or SQLite 3.35 or newer.

        Args:
            filters (dict[str, Any]): Column name to the value identifying the rows
                to mutate, ANDed together, e.g.
                ``{"user_id": 1234, "is_active": True}``. A list is ``IN``, ``None``
                is ``IS NULL``, and a ``<column>__<op>`` key applies an operator
                (``{"price__gte": 10}``); every convention is listed on this class.
                An unknown column or operator raises ``UnknownFilterKeyException``
                before the statement runs, so a typo never widens the write.
            values (dict[str, Any]): Column-value pairs to set. An
                :class:`F` value is resolved against this repository's
                model, so the new value is computed by the database.
            returning (Sequence[str]): Names of the mapped columns to read
                back from each updated row. Must not be empty.
            where (WhereClause | None): An extra condition ANDed with
                ``filters`` — a :class:`Q` tree, or a bound SQLAlchemy
                clause for what a filter dict cannot express (a
                correlated subquery, say).

        Returns:
            list[dict[str, Any]]: One mapping per updated row, keyed by
            the ``returning`` names. An empty list means no row matched
            the condition.

        Raises:
            ValueError: If ``returning`` is empty, or if both ``filters``
                and ``where`` are empty.
            ConflictException: On integrity violations (the
                ``bulk_update_conflict_exception`` of this instance).
        """
        if not returning:
            raise ValueError("update_returning requires at least one column")
        if not filters and where is None:
            raise ValueError(
                "update_returning requires non-empty filters or a where clause; "
                "pass an explicit truthy condition to update every row."
            )
        _, rows = await self._execute_update(
            filters,
            values,
            where,
            [getattr(self.model, name) for name in returning],
            operation="update_returning",
        )
        return [
            {name: row[index] for index, name in enumerate(returning)} for row in rows
        ]

    async def _execute_update(
        self,
        filters: dict[str, Any],
        values: dict[str, Any],
        where: WhereClause | None,
        returning: Sequence[Any],
        *,
        operation: str,
    ) -> tuple[int, List[Any]]:
        """Execute one ``UPDATE`` built from filters, values and a clause.

        Shared by :meth:`bulk_update` and :meth:`update_returning` so the
        two keep one error path. Rows of a ``RETURNING`` statement are
        read before the commit, because a cursor cannot be read after it.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException`` before the statement runs, so a typo
                never widens the write.
            values (dict[str, Any]): Column-value pairs; :class:`F` values
                are resolved against this repository's model.
            where (WhereClause | None): Extra condition, or ``None``.
            returning (Sequence[Any]): Mapped columns to read back; empty
                for a plain ``UPDATE`` whose row count is all that matters.
            operation (str): Method name, for the log line.

        Returns:
            tuple[int, list[Any]]: The affected row count and the
            returned rows (empty when the statement returns none).

        Raises:
            ConflictException: On integrity violations.
        """
        resolved_values = {
            key: value.resolve(self.model) if isinstance(value, F) else value
            for key, value in values.items()
        }
        try:
            query = update(self.model)
            if returning:
                query = query.returning(*returning)
            query = self._apply_filters(query, filters)
            query = self._apply_where(query, where)
            query = query.values(**resolved_values)
            result = await self.session.execute(query)
            rows: List[Any] = [*result.all()] if returning else []
            affected = (
                len(rows)
                if returning
                else cast(CursorResult[Any], result).rowcount or 0
            )
            await self._commit()
            return affected, rows
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.%s: %s",
                self.model.__name__,
                operation,
                describe_database_error(exc),
            )
            raise self.bulk_update_conflict_exception(
                message=self._bulk_update_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def bulk_create_values(
        self,
        rows: List[dict[str, Any]],
    ) -> int:
        """Insert many rows in a single ``INSERT ... VALUES (...), (...)`` statement.

        Unlike :meth:`add_all`, this bypasses the unit-of-work — the
        rows are not refreshed nor attached to the session. Use when
        you have a large batch (≥ 50 rows) and don't need the ORM
        instances back; the round-trip count drops from ``N`` to ``1``.

        A conflict on any unique constraint fails the whole statement
        with the repository's conflict exception and rolls the session
        back (unless an open :meth:`transaction` block owns the
        rollback). When a conflict is the expected outcome, use
        :meth:`bulk_upsert` with ``on_conflict="nothing"`` instead.

        Args:
            rows (list[dict[str, Any]]): One mapping per row,
                keyed by column name (not attribute name; usually
                they match for SDK models).

        Returns:
            int: The driver's row count for the statement — the number
            of rows inserted, which is ``len(rows)`` unless a trigger
            skipped some. A count of ``0`` is returned as ``0``; only a
            driver that reports ``-1`` (count unknown) falls back to
            ``len(rows)``.

        Raises:
            ConflictException: On unique / FK violations.
            ValueError: When ``rows`` is empty.
        """
        if not rows:
            raise ValueError("bulk_create_values requires at least one row.")
        rows = self._prepare_insert_rows(rows)
        try:
            query = insert(self.model).values(rows)
            result = cast(CursorResult[Any], await self.session.execute(query))
            await self._commit()
            return self._reported_rowcount(result, fallback=len(rows))
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.bulk_create_values: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.bulk_create_conflict_exception(
                message=self._bulk_create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    @staticmethod
    def _reported_rowcount(result: CursorResult[Any], *, fallback: int) -> int:
        """Return the driver's row count, keeping a real ``0``.

        ``rowcount`` is ``-1`` when the driver cannot tell (SQLite does
        this for a statement with ``RETURNING``). Only that case uses
        ``fallback``: the earlier ``result.rowcount or fallback`` turned
        a genuine ``0`` into ``fallback`` as well.

        Args:
            result (CursorResult[Any]): The executed statement's result.
            fallback (int): The count to report when the driver answers
                ``-1``.

        Returns:
            int: ``result.rowcount`` when it is ``>= 0``, else
            ``fallback``.
        """
        count = result.rowcount
        return count if count >= 0 else fallback

    @overload
    async def bulk_upsert(
        self,
        rows: List[dict[str, Any]],
        *,
        conflict_columns: List[str],
        update_columns: List[str] | None = None,
        on_conflict: Literal["update", "nothing"] = "update",
        set_: UpsertSet | None = None,
        conflict_where: ColumnElement[bool] | None = None,
        commit: bool = True,
        returning: Literal["rows"],
    ) -> List[ModelType]: ...

    @overload
    async def bulk_upsert(
        self,
        rows: List[dict[str, Any]],
        *,
        conflict_columns: List[str],
        update_columns: List[str] | None = None,
        on_conflict: Literal["update", "nothing"] = "update",
        set_: UpsertSet | None = None,
        conflict_where: ColumnElement[bool] | None = None,
        commit: bool = True,
        returning: Literal["ids"],
    ) -> List[PrimaryKeyT]: ...

    @overload
    async def bulk_upsert(
        self,
        rows: List[dict[str, Any]],
        *,
        conflict_columns: List[str],
        update_columns: List[str] | None = None,
        on_conflict: Literal["update", "nothing"] = "update",
        set_: UpsertSet | None = None,
        conflict_where: ColumnElement[bool] | None = None,
        commit: bool = True,
        returning: Literal["count"],
    ) -> int: ...

    @overload
    async def bulk_upsert(
        self,
        rows: List[dict[str, Any]],
        *,
        conflict_columns: List[str],
        update_columns: List[str] | None = None,
        on_conflict: Literal["update", "nothing"] = "update",
        set_: UpsertSet | None = None,
        conflict_where: ColumnElement[bool] | None = None,
        commit: bool = True,
        returning: None = None,
        returning_ids: Literal[False] = False,
    ) -> int: ...

    @overload
    async def bulk_upsert(
        self,
        rows: List[dict[str, Any]],
        *,
        conflict_columns: List[str],
        update_columns: List[str] | None = None,
        on_conflict: Literal["update", "nothing"] = "update",
        set_: UpsertSet | None = None,
        conflict_where: ColumnElement[bool] | None = None,
        commit: bool = True,
        returning: None = None,
        returning_ids: Literal[True],
    ) -> List[PrimaryKeyT]: ...

    async def bulk_upsert(
        self,
        rows: List[dict[str, Any]],
        *,
        conflict_columns: List[str],
        update_columns: List[str] | None = None,
        on_conflict: Literal["update", "nothing"] = "update",
        set_: UpsertSet | None = None,
        conflict_where: ColumnElement[bool] | None = None,
        commit: bool = True,
        returning: Literal["ids", "rows", "count"] | None = None,
        returning_ids: bool = False,
    ) -> int | List[PrimaryKeyT] | List[ModelType]:
        """Insert many rows in one round-trip, resolving key conflicts.

        Picks the dialect-specific upsert syntax automatically —
        Postgres (``postgresql.insert``) and SQLite
        (``sqlite.insert``) are supported. Other dialects raise
        :class:`NotImplementedError` so the caller can fall back to
        a transactional ``SELECT FOR UPDATE`` loop.

        ``on_conflict`` picks what a row whose ``conflict_columns``
        already exist does:

        * ``"update"`` (the default) issues
          ``ON CONFLICT (...) DO UPDATE SET ...``: the existing row is
          rewritten with the incoming values of ``update_columns``.
        * ``"nothing"`` issues ``ON CONFLICT (...) DO NOTHING``: the
          existing row is left untouched and the incoming one is
          dropped. This is the idempotent insert — running the same
          batch twice, or from two sessions at once, creates each key
          exactly once and never fails on that key. The conflict is
          resolved by the database, so no exception is raised and no
          rollback happens: the caller's transaction stays intact.
          Measured on PostgreSQL 16 and SQLite 3.47: a second session
          inserting the same keys waits for the first to commit, then
          skips them.

        Only a conflict on ``conflict_columns`` is resolved. A
        violation of any other constraint (another unique index, a
        foreign key, ``NOT NULL``) still fails the statement with the
        repository's conflict exception, as :meth:`bulk_create_values`
        does.

        Args:
            rows (list[dict[str, Any]]): One mapping per row.
            conflict_columns (list[str]): The columns whose
                conflict triggers the ``ON CONFLICT`` clause —
                typically the natural-key columns (e.g.
                ``["sku"]``). Must be backed by a UNIQUE index.
            update_columns (list[str] | None): Columns to refresh
                on conflict, for ``on_conflict="update"``. ``None``
                updates every column except ``conflict_columns`` and
                the primary key. Must be ``None`` (or empty) with
                ``on_conflict="nothing"``, which updates nothing.
            on_conflict (Literal["update", "nothing"]): ``"update"``
                rewrites the conflicting row, ``"nothing"`` keeps it.
            set_ (UpsertSet | None): The ``SET`` clause for
                ``on_conflict="update"`` when a plain copy of the incoming
                value is not enough: a mapping of column to value or SQL
                expression (``Model.uses + 1``, a ``case(...)``), or a
                callable that receives ``stmt.excluded`` and returns that
                mapping, for expressions over the incoming row
                (``lambda excluded: {"uses": Model.uses + excluded.uses}``).
                Mutually exclusive with ``update_columns``.
            conflict_where (ColumnElement[bool] | None): Condition the
                existing row must meet to be updated, rendered as the
                ``WHERE`` of ``DO UPDATE`` (``Model.owner_id == user_id``).
                A conflicting row that fails it is left untouched and is
                missing from ``returning="ids"`` and ``"rows"``. A scoped
                repository adds its own condition on top. Only with
                ``on_conflict="update"``.
            commit (bool): ``True`` (the default) ends the call the way
                every write method does. ``False`` only flushes, as a
                repository built with ``autocommit=False`` would, so the
                upsert joins the caller's open transaction and the caller
                commits.
            returning (Literal["ids", "rows", "count"] | None): What to
                return. ``"rows"`` adds ``RETURNING`` of the whole model and
                returns the inserted or updated instances, loaded with
                ``populate_existing`` so an instance already in the session
                shows the new values. After a commit (which expires every
                instance) they are reloaded with one ``SELECT ... IN``, so
                reading an attribute does not hit the database lazily —
                the ``MissingGreenlet`` an ``AsyncSession`` raises there.
                ``"ids"`` is ``returning_ids=True``, ``"count"`` is
                ``returning_ids=False``. ``None`` defers to
                ``returning_ids``.
            returning_ids (bool): ``False`` returns a count. ``True``
                adds ``RETURNING id`` and returns the primary keys
                instead: with ``"nothing"`` they are exactly the rows
                this call created (what a caller needs to publish one
                event per new row); with ``"update"`` they are every
                row inserted **or** updated, since neither dialect
                tells the two apart portably. The order is the
                database's, not necessarily the order of ``rows``.

        Returns:
            int | list[PrimaryKeyT]: With ``returning_ids=False``, a count.
            For ``"update"`` it is the driver's row count, which on
            PostgreSQL and SQLite is rows inserted plus rows updated
            (a conflicting row counts once). For ``"nothing"`` it is
            the number of rows actually inserted — ``0`` when every key
            already existed — taken from ``RETURNING`` so it does not
            depend on the driver's ``rowcount``. With
            ``returning_ids=True``, the list of primary keys described
            above. With ``returning="rows"``, the model instances.

        Raises:
            ConflictException: On integrity errors other than the
                resolved conflict on ``conflict_columns``.
            NotImplementedError: When the active SQLAlchemy dialect
                has no native upsert.
            ValueError: When ``rows`` is empty; when ``on_conflict`` is
                not ``"update"`` / ``"nothing"``; when ``"nothing"`` is
                given a non-empty ``update_columns`` (a column list that
                would be ignored is almost always a mistaken call); or
                when ``"update"`` resolves to no column to update — use
                ``"nothing"`` for that; when ``set_`` is combined with
                ``update_columns`` or with ``"nothing"``; when
                ``conflict_where`` is given with ``"nothing"``; or when
                ``returning`` is combined with ``returning_ids=True``.
        """
        if not rows:
            raise ValueError("bulk_upsert requires at least one row.")
        if on_conflict not in ("update", "nothing"):
            raise ValueError(
                f"bulk_upsert: on_conflict must be 'update' or 'nothing', "
                f"got {on_conflict!r}.",
            )
        if on_conflict == "nothing" and update_columns:
            raise ValueError(
                "bulk_upsert: update_columns has no effect with "
                "on_conflict='nothing'; drop it, or use on_conflict='update'.",
            )
        if set_ is not None and (update_columns or on_conflict == "nothing"):
            raise ValueError(
                "bulk_upsert: set_ replaces update_columns and only applies to "
                "on_conflict='update'; pass one of them.",
            )
        if conflict_where is not None and on_conflict == "nothing":
            raise ValueError(
                "bulk_upsert: conflict_where only applies to on_conflict='update'.",
            )
        if returning is not None and returning_ids:
            raise ValueError(
                "bulk_upsert: returning replaces returning_ids; pass one of them.",
            )
        mode: Literal["ids", "rows", "count"] = returning or (
            "ids" if returning_ids else "count"
        )

        rows = self._prepare_insert_rows(rows)
        stmt: Any = dialect_insert(self.session, self.model).values(rows)

        if on_conflict == "nothing":
            stmt = stmt.on_conflict_do_nothing(index_elements=conflict_columns)
        else:
            if set_ is not None:
                update_set: Mapping[str, Any] = (
                    set_(stmt.excluded) if callable(set_) else set_
                )
            elif update_columns is None:
                pk_columns = {
                    col.name for col in self.model.__mapper__.local_table.primary_key
                }
                skip = set(conflict_columns) | pk_columns
                update_columns = [
                    col.name
                    for col in self.model.__mapper__.local_table.columns
                    if col.name not in skip
                ]
            if set_ is None:
                if not update_columns:
                    raise ValueError(
                        "bulk_upsert: no column to update on conflict; "
                        "use on_conflict='nothing' to keep existing rows.",
                    )
                update_set = {
                    col: getattr(stmt.excluded, col) for col in update_columns
                }
            conditions = [
                condition
                for condition in (self._upsert_conflict_where(), conflict_where)
                if condition is not None
            ]
            stmt = stmt.on_conflict_do_update(
                index_elements=conflict_columns,
                set_=update_set,
                where=and_(*conditions) if conditions else None,
            )
        use_returning = mode == "ids" or on_conflict == "nothing"
        if mode == "rows":
            stmt = stmt.returning(self.model)
        elif use_returning:
            stmt = stmt.returning(self._id_column)

        ids: List[PrimaryKeyT] = []
        upserted: List[ModelType] = []
        try:
            if mode == "rows":
                upserted = list(
                    (
                        await self.session.scalars(
                            stmt,
                            execution_options={"populate_existing": True},
                        )
                    ).all()
                )
                ids = [
                    cast(
                        "PrimaryKeyT",
                        self.model.__mapper__.primary_key_from_instance(row)[0],
                    )
                    for row in upserted
                ]
            else:
                result = cast(CursorResult[Any], await self.session.execute(stmt))
                ids = list(result.scalars().all()) if use_returning else []
            if commit:
                await self._commit()
            else:
                await self.session.flush()
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.bulk_upsert: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.bulk_create_conflict_exception(
                message=self._bulk_create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise
        if mode == "rows":
            if commit and upserted:
                await self.session.execute(
                    select(self.model)
                    .where(self._id_column.in_(ids))
                    .execution_options(populate_existing=True),
                )
            return upserted
        if mode == "ids":
            return ids
        if use_returning:
            return len(ids)
        return self._reported_rowcount(result, fallback=len(rows))
