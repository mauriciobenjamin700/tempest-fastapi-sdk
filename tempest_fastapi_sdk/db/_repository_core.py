"""Shared state, transaction control and query helpers of the repository.

:class:`~tempest_fastapi_sdk.db.repository.BaseRepository` inherits this
unchanged; the split only keeps :mod:`tempest_fastapi_sdk.db.repository`
under the repository's file-size ceiling.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import date, datetime
from typing import (
    Any,
    ClassVar,
    Generic,
    List,
    NoReturn,
    cast,
)

from sqlalchemy import (
    func,
    inspect,
    select,
)
from sqlalchemy.engine.interfaces import IsolationLevel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    ColumnProperty,
    InstanceState,
    RelationshipProperty,
    selectinload,
)
from sqlalchemy.sql.elements import ColumnElement

from tempest_fastapi_sdk.db._repository_types import (
    _EAGER_RELATIONSHIP_LOADERS,
    _RELOAD_BATCH_SIZE,
    ModelType,
    PrimaryKeyT,
    ResponseT,
)
from tempest_fastapi_sdk.db.audit import (
    BaseAuditLogModel,
)
from tempest_fastapi_sdk.db.explain import ExplainReport, explain_queries
from tempest_fastapi_sdk.db.expressions import (
    Q,
    WhereClause,
    build_filter_condition,
)
from tempest_fastapi_sdk.db.integrity import (
    IntegrityViolationEnum,
    describe_database_error,
    parse_integrity_error,
)
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.search import (
    ColumnRef,
    TextSearchLanguageEnum,
    TextSearchWeightEnum,
    TokenMatchEnum,
    _secret_search_columns,
    like_search_condition,
    supports_full_text,
)
from tempest_fastapi_sdk.db.search import (
    full_text_condition as build_full_text_condition,
)
from tempest_fastapi_sdk.db.signals import RepositorySignalEnum, emit
from tempest_fastapi_sdk.db.transaction import in_transaction, savepoint, transaction
from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.validation import (
    OrderByNotAllowedException,
    PageSizeTooLargeException,
    ValidationException,
)

logger = logging.getLogger("tempest_fastapi_sdk.db.repository")
"""The repository's logger, under the public module's name so filters keep matching."""

_ROW_WRITES: tuple[str, ...] = ("INSERT", "UPDATE")
"""Statements whose foreign-key violation is never a refused ``DELETE``."""


class _RepositoryCore(Generic[ModelType, ResponseT, PrimaryKeyT]):
    """State every repository operation reads, and the helpers they share.

    The attributes are set by :meth:`BaseRepository.__init__`; they are
    declared here so the operations split across the private bases type-check.
    """

    orderable_columns: ClassVar[frozenset[str] | None]
    searchable_columns: ClassVar[frozenset[str] | None]
    max_page_size: ClassVar[int | None]
    reload_after_insert: ClassVar[bool]
    session: AsyncSession
    model: type[ModelType]
    not_found_exception: type[AppException]
    create_conflict_exception: type[AppException]
    update_conflict_exception: type[AppException]
    bulk_create_conflict_exception: type[AppException]
    bulk_update_conflict_exception: type[AppException]
    delete_conflict_exception: type[AppException] | None
    autocommit: bool
    _not_found_message: str
    _create_conflict_message: str
    _update_conflict_message: str
    _bulk_create_conflict_message: str
    _bulk_update_conflict_message: str
    _delete_conflict_message: str
    _audit_model: type[BaseAuditLogModel] | None
    _orderable_columns: frozenset[str] | None
    _searchable_columns: frozenset[str] | None
    _max_page_size: int | None

    @property
    def _id_column(self) -> ColumnElement[PrimaryKeyT]:
        """Return the mapped ``id`` column of :attr:`model`.

        :class:`RepositoryModelProtocol` names only ``__mapper__``, so the
        column is read from the mapper the constructor already checked.

        Returns:
            ColumnElement[PrimaryKeyT]: The ``id`` column.
        """
        return cast("ColumnElement[PrimaryKeyT]", self.model.__mapper__.columns["id"])

    @property
    def _created_at_column(self) -> ColumnElement[datetime]:
        """Return the mapped ``created_at`` column of :attr:`model`.

        Returns:
            ColumnElement[datetime]: The ``created_at`` column.
        """
        return cast(
            "ColumnElement[datetime]", self.model.__mapper__.columns["created_at"]
        )

    def _require_active_flag(self, operation: str) -> None:
        """Refuse an ``is_active`` operation on a model without the column.

        Args:
            operation (str): The method name, quoted in the error.

        Raises:
            TypeError: When :attr:`model` does not map ``is_active``.
        """
        if "is_active" not in self.model.__mapper__.attrs:
            raise TypeError(
                f"BaseRepository.{operation} flips `is_active`, and "
                f"{self.model.__name__} does not map an `is_active` column; "
                "compose ActiveFlagMixin or delete the row with delete()",
            )

    async def _commit(self) -> None:
        """End a write method, committing only when this repository owns it.

        The write methods call this instead of ``session.commit()`` so
        one implementation decides, in one place, whether the statement
        becomes durable now or joins a larger unit of work. It flushes —
        making the rows visible to the rest of the transaction without
        committing — in either of two cases:

        * a :func:`~tempest_fastapi_sdk.db.transaction.transaction` block
          is open on the session, so the block owns the single commit; or
        * the repository was built with ``autocommit=False``, so the
          caller owns it.

        Otherwise it commits, which is the default single-write behavior.
        """
        if self.autocommit and not in_transaction(self.session):
            await self.session.commit()
            return
        await self.session.flush()

    async def _rollback_after_failure(self) -> None:
        """Undo a failed write, unless an open block owns the rollback.

        SQLAlchemy requires a rollback after a failed flush before the
        session can be used again, which is why each write method calls
        this in its error path. Inside a
        :func:`~tempest_fastapi_sdk.db.transaction.transaction` block,
        rolling back here would silently discard every earlier write in
        the block while the caller is still holding it open — so the
        rollback is left to the block, which performs it as the
        exception propagates out.
        """
        if in_transaction(self.session):
            return
        await self.session.rollback()

    async def commit(self) -> None:
        """Commit the session's pending work.

        Exists because the repository is the boundary that owns the
        session: a service composing business rules should be able to
        say "this is the durable point" without reaching for
        ``repository.session`` and coupling itself to SQLAlchemy. It is
        also more honest than the alternative it replaces — calling
        ``update`` purely for its commit side effect.

        Inside an open
        :func:`~tempest_fastapi_sdk.db.transaction.transaction` block
        this flushes instead, because committing there would break the
        block's all-or-nothing guarantee. That makes the call safe to
        leave in place when a caller later wraps the code in a block,
        which a bare ``session.commit()`` is not.
        """
        if in_transaction(self.session):
            await self.session.flush()
            return
        await self.session.commit()

    async def flush(self) -> None:
        """Send pending changes to the database without committing.

        Use it to make a row visible to subsequent statements in the
        same transaction — typically to read back a server-generated
        primary key before inserting a child row that references it.

        This forwards to the session unconditionally; it is the one
        member of the transaction group with no branching of its own,
        and it is kept for the same reason as :meth:`commit` — so
        callers never need a reference to ``session``.
        """
        await self.session.flush()

    async def rollback(self) -> None:
        """Discard the session's pending, uncommitted work.

        Raises:
            RuntimeError: When a
                :func:`~tempest_fastapi_sdk.db.transaction.transaction`
                block is open. A rollback there would discard the whole
                block — including writes made by other repositories
                sharing the session — while the caller believes it is
                undoing only its own step. Raise or let the exception
                propagate to abort the block, or wrap the recoverable
                part in :meth:`savepoint`.
        """
        if in_transaction(self.session):
            raise RuntimeError(
                "rollback() inside an open transaction() block would discard "
                "the entire block, not just this repository's work. Let the "
                "exception propagate to abort the block, or use savepoint() "
                "for a step you intend to recover from.",
            )
        await self.session.rollback()

    def transaction(
        self,
        *,
        isolation_level: IsolationLevel | None = None,
    ) -> AbstractAsyncContextManager[AsyncSession]:
        """Group every write on this session into a single commit.

        Sugar for
        :func:`tempest_fastapi_sdk.db.transaction.transaction` bound to
        this repository's session. Because the block is tracked on the
        session — not on the repository — repositories that share the
        session join the same block:

        ```python
        async with orders.transaction():
            await orders.add(order)
            await items.add_all(rows)   # different repository, same block
        ```

        Args:
            isolation_level (IsolationLevel | None): Level of the
                transaction, as in
                :func:`~tempest_fastapi_sdk.db.transaction.transaction`.

        Returns:
            AbstractAsyncContextManager[AsyncSession]: The block; the
            session is yielded so it can be bound with ``as``.
        """
        return transaction(self.session, isolation_level=isolation_level)

    def explain(
        self,
        *,
        analyze: bool = True,
    ) -> AbstractAsyncContextManager[ExplainReport]:
        """Capture the query plan of everything run inside the block.

        Sugar for
        :func:`tempest_fastapi_sdk.db.explain.explain_queries` bound to
        this repository's session. A development tool — it re-runs each
        captured ``SELECT`` to measure it, so it does not belong in a
        hot request path:

        ```python
        async with repository.explain() as report:
            await repository.paginate(filters={"status": "open"}, page=3)
        print(report.report())
        ```

        Args:
            analyze (bool): Whether ``SELECT`` statements may be executed
                a second time to collect measured timings. Writes are
                never re-executed regardless.

        Returns:
            AbstractAsyncContextManager[ExplainReport]: The block; the
            report fills in on exit.
        """
        return explain_queries(self.session, analyze=analyze)

    def savepoint(self) -> AbstractAsyncContextManager[AsyncSession]:
        """Run a nested, individually revertible unit of work.

        Sugar for :func:`tempest_fastapi_sdk.db.transaction.savepoint`
        bound to this repository's session. Use it for a step whose
        failure you intend to catch without losing the surrounding work.

        Returns:
            AbstractAsyncContextManager[AsyncSession]: The savepoint
            block; the session is yielded so it can be bound with ``as``.
        """
        return savepoint(self.session)

    def _require_audit_model(self) -> type[BaseAuditLogModel]:
        """Return the configured audit model or raise.

        Returns:
            type[BaseAuditLogModel]: The repository's audit model.

        Raises:
            RuntimeError: When the repository was built without an
                ``audit_model``.
        """
        if self._audit_model is None:
            raise RuntimeError(
                f"{type(self).__name__} was created without an audit_model; "
                "pass audit_model=... to record an audit trail.",
            )
        return self._audit_model

    def _require_snapshot_audit_model(self) -> type[BaseAuditLogModel]:
        """Return the audit model for a write that snapshots the row.

        ``add_audited``, ``update_audited`` and ``delete_audited`` redact
        the snapshot with ``__audit_redact__`` and ``__secret_columns__``,
        which only :class:`~tempest_fastapi_sdk.db.model.BaseModel`
        declares. :meth:`record_event` stores no snapshot and goes through
        :meth:`_require_audit_model` alone.

        Returns:
            type[BaseAuditLogModel]: The repository's audit model.

        Raises:
            RuntimeError: When the repository was built without an
                ``audit_model``.
            TypeError: When :attr:`model` does not inherit from
                :class:`~tempest_fastapi_sdk.db.model.BaseModel`.
        """
        audit_model = self._require_audit_model()
        if not issubclass(self.model, BaseModel):
            raise TypeError(
                "The audited writes redact the snapshot with __audit_redact__ "
                f"and __secret_columns__ from BaseModel, and "
                f"{self.model.__name__} does not inherit from it; record the "
                "change with record_event instead.",
            )
        return audit_model

    def _apply_filters(
        self,
        query: Any,
        filters: dict[str, Any],
    ) -> Any:
        """Apply filter conditions to a select/delete/update query.

        See the class docstring for the recognized conventions. The
        per-field logic is shared with :class:`Q` via
        :func:`build_filter_condition`; the ``start_in`` / ``end_in``
        whole-day range keys are dict-only sugar handled here.

        A ``None`` value means ``IS NULL`` on a bare column, so
        ``{"deleted_at": None}`` matches the rows that were never
        deleted. The exception is the ``start_in`` / ``end_in`` pair,
        where ``None`` keeps meaning "no bound on this side" — they are
        the two ends of a range, not a value to match.

        Args:
            query: The SQLAlchemy ``Select``, ``Delete`` or
                ``Update`` to mutate.
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.

        Returns:
            The same query with the additional ``WHERE`` clauses.
        """
        for field, value in filters.items():
            if field in ("start_in", "end_in") and value is None:
                continue

            if field in ("start_in", "end_in") and isinstance(value, date):
                column = getattr(
                    self.model,
                    "date",
                    getattr(self.model, "created_at", None),
                )
                if column is not None:
                    if field == "start_in":
                        query = query.where(func.date(column) >= value)
                    else:
                        query = query.where(func.date(column) <= value)
                continue

            condition = build_filter_condition(self.model, field, value)
            if condition is not None:
                query = query.where(condition)
        return query

    def _apply_where(self, query: Any, where: WhereClause | None) -> Any:
        """Apply a :class:`Q` tree or a ready-made clause to a query.

        A :class:`Q` is resolved against ``self.model`` first; anything
        else is already a bound SQLAlchemy clause and goes straight into
        the ``WHERE``. That second path is what lets a search condition
        from :mod:`tempest_fastapi_sdk.db.search` compose with the normal
        read methods instead of needing its own pagination.

        Args:
            query: The SQLAlchemy query to mutate.
            where (WhereClause | None): The condition tree, a resolved
                clause, or ``None``.

        Returns:
            The query, with the resolved clause added when non-empty.
        """
        if where is None:
            return query
        clause = where.resolve(self.model) if isinstance(where, Q) else where
        if clause is not None:
            query = query.where(clause)
        return query

    @property
    def dialect(self) -> str:
        """Return the SQLAlchemy dialect name of the bound database.

        Read at call time rather than cached at construction because the
        same repository class runs against PostgreSQL in production and
        SQLite under test, and the search layer branches on it.

        Returns:
            str: The dialect name (``"postgresql"``, ``"sqlite"``, …).
        """
        return self.session.get_bind().dialect.name

    @property
    def supports_full_text(self) -> bool:
        """Whether the bound database can rank a full-text search.

        Lets a caller tell a ranked result from an unranked one — on
        SQLite :meth:`full_text_search` still returns the right rows, it
        just cannot order them by relevance.

        Returns:
            bool: ``True`` when the backend has a full-text engine.
        """
        return supports_full_text(self.dialect)

    def search_condition(
        self,
        term: str,
        *,
        fields: Sequence[ColumnRef],
        token_match: TokenMatchEnum = TokenMatchEnum.ALL,
    ) -> ColumnElement[bool] | None:
        """Build a portable substring-search condition over ``fields``.

        Identical on every backend: each whitespace-separated token is
        matched case-insensitively against every listed column, with the
        user's own ``%`` and ``_`` escaped so they match literally.

        Returned rather than executed so it composes with the normal
        reads — pass it as ``where=`` to :meth:`paginate` and the search
        is paginated and counted like any other filter:

        ```python
        page = await repository.paginate(
            where=repository.search_condition("joao", fields=["name", "email"]),
            page=2,
        )
        ```

        Args:
            term (str): The raw search term.
            fields (Sequence[ColumnRef]): Columns to search, by name or
                as mapped attributes (``UserModel.name``).
            token_match (TokenMatchEnum): Whether every token must match
                (default) or any single one is enough.

        Returns:
            ColumnElement[bool] | None: The condition, or ``None`` for a
            blank term — passing that back as ``where=`` applies no
            filter, so an empty search box lists everything.

        Raises:
            ValidationException: When ``fields`` is empty or names a
                column the model does not have, a secret column, or one
                outside ``searchable_columns``.
        """
        return like_search_condition(
            self.model,
            term,
            fields,
            token_match=token_match,
            searchable=self._searchable_columns,
        )

    def full_text_condition(
        self,
        term: str,
        *,
        fields: Sequence[ColumnRef],
        language: TextSearchLanguageEnum = TextSearchLanguageEnum.PORTUGUESE,
        weights: Mapping[str, TextSearchWeightEnum] | None = None,
        token_match: TokenMatchEnum = TokenMatchEnum.ALL,
    ) -> ColumnElement[bool] | None:
        """Build a full-text condition, or the portable fallback.

        On PostgreSQL this stems the term (so ``comprou`` finds
        ``comprar``), drops stop words and accepts the search syntax
        users already type — ``"exact phrase"``, ``-excluded``. On any
        other backend it degrades to :meth:`search_condition`, which
        finds the right rows without stemming or ranking.

        Args:
            term (str): The raw search term.
            fields (Sequence[ColumnRef]): Columns to search.
            language (TextSearchLanguageEnum): Stemming configuration.
            weights (Mapping[str, TextSearchWeightEnum] | None): Per-column
                weight for the relevance score, keyed by column name.
                Pass the same mapping to :meth:`full_text_search`.
            token_match (TokenMatchEnum): Used only by the fallback path.

        Returns:
            ColumnElement[bool] | None: The condition, or ``None`` for a
            blank term.

        Raises:
            ValidationException: When ``fields`` is empty or names a
                column the model does not have, a secret column, or one
                outside ``searchable_columns``.
        """
        return build_full_text_condition(
            self.model,
            term,
            fields,
            language=language,
            weights=weights,
            dialect=self.dialect,
            token_match=token_match,
            searchable=self._searchable_columns,
        )

    def _resolve_order_column(self, order_by: str) -> Any:
        """Resolve ``order_by`` to a real, orderable column on the model.

        ``order_by`` reaches the repository straight from a query parameter
        (:class:`~tempest_fastapi_sdk.schemas.BasePaginationFilterSchema` declares it
        as a plain ``str``), so it is untrusted input. A bare
        ``getattr(self.model, order_by)`` turned any other name into an
        ``AttributeError`` — and, worse, a name that happens to exist on the
        class but is not a column (``metadata``, ``registry``) into an
        ``AttributeError`` one frame later on ``.desc()``. Both surfaced as an
        HTTP 500 on a request that is merely wrong.

        Resolution goes through the mapper's column set and, when declared,
        through ``orderable_columns``. The refusal never lists the mapper:
        with a declared set, ``details["allowed"]`` is that set; without
        one, ``allowed`` is omitted, because the full column list
        (``hashed_password`` included) is the map of what to try next.

        ``hashed_password`` and the model's ``__secret_columns__`` are
        refused whatever ``orderable_columns`` says, the same set the text
        search refuses. Sorting by a secret ranks every row by it, and
        :meth:`cursor_paginate` writes the last row's sort value into
        ``next_cursor`` (plain base64 JSON), so ordering by
        ``hashed_password`` handed the hash itself to the caller.

        Args:
            order_by (str): The column name requested by the caller.

        Returns:
            Any: The ``QueryableAttribute`` to order by.

        Raises:
            OrderByNotAllowedException: When ``order_by`` is not a mapped
                column, is a secret column, or is outside the declared
                ``orderable_columns``.
        """
        allowed = self._orderable_columns
        mapped = order_by in self.model.__mapper__.columns
        secret = order_by in _secret_search_columns(self.model)
        if mapped and not secret and (allowed is None or order_by in allowed):
            column: Any = getattr(self.model, order_by)
            return column
        raise OrderByNotAllowedException(order_by, allowed=allowed)

    def _resolve_cursor_order_column(self, order_by: str) -> Any:
        """Resolve ``order_by`` for :meth:`cursor_paginate`, refusing nullable.

        The keyset is ``col < :last OR (col = :last AND id < :last_id)``,
        and no comparison with ``NULL`` is true. Ordered by a nullable
        column, every row holding ``NULL`` falls out of every page after
        the first, and a page that ends on one encodes ``"value": null``,
        so the next page comes back empty and the walk stops early.
        Measured on SQLite through a real endpoint, five rows with
        ``price`` ``30, 20, NULL, 10, NULL`` walked at ``limit=2`` returned
        three (#947). The cursor therefore accepts only ``NOT NULL``
        columns; :meth:`paginate` (offset) is unaffected and keeps them.

        Args:
            order_by (str): The column name requested by the caller.

        Returns:
            Any: The ``QueryableAttribute`` to order by.

        Raises:
            OrderByNotAllowedException: When ``order_by`` is refused by
                :meth:`_resolve_order_column`, or names a nullable column.
                For the latter ``details["reason"]`` is ``"nullable"`` and
                ``details["allowed"]``, when a set is declared, lists only
                its non-nullable members.
        """
        column = self._resolve_order_column(order_by)
        columns = self.model.__mapper__.columns
        if not columns[order_by].nullable:
            return column
        allowed = self._orderable_columns
        cursor_allowed = (
            None
            if allowed is None
            else [
                name
                for name in allowed
                if name in columns and not columns[name].nullable
            ]
        )
        raise OrderByNotAllowedException(
            order_by,
            allowed=cursor_allowed,
            reason="nullable",
        )

    def _check_page_size(self, page_size: int) -> None:
        """Refuse a page size below 1 or above this repository's ceiling.

        The lower bound is unconditional: ``0`` reached ``paginate``'s
        page count as a ``ZeroDivisionError``, and a negative size became a
        negative ``LIMIT`` (every row on SQLite, a database error on
        Postgres). It is a :class:`ValidationException`, like the ceiling,
        so a router that forwards the value without its own bound answers
        422 rather than 500.

        Args:
            page_size (int): The requested ``page_size`` or cursor
                ``limit``.

        Raises:
            ValidationException: When ``page_size`` is below 1.
            PageSizeTooLargeException: When ``max_page_size`` is set and
                ``page_size`` exceeds it.
        """
        if page_size < 1:
            raise ValidationException(
                message="page_size must be at least 1",
                field="page_size",
                details={"page_size": page_size},
            )
        ceiling = self._max_page_size
        if ceiling is not None and page_size > ceiling:
            raise PageSizeTooLargeException(page_size, max_page_size=ceiling)

    def _relationship_options(self, with_: list[str]) -> list[Any]:
        """Build eager-load loader options for the given relationship paths.

        Each entry is a relationship name on ``self.model`` and may be
        dotted to traverse nested relationships (e.g. ``"posts.comments"``
        loads ``posts`` then each post's ``comments``). Every hop uses
        ``selectinload`` (a separate ``SELECT ... IN`` per level), which
        avoids the row multiplication of a join and works for both
        collection and scalar relationships.

        Args:
            with_ (list[str]): Relationship paths to eager-load.

        Returns:
            list[Any]: SQLAlchemy loader options to pass to
            ``query.options(*...)``.

        Raises:
            ValueError: When a path segment is not a relationship on the
                model reached at that hop.
        """
        options: list[Any] = []
        for path in with_:
            current: type[Any] = self.model
            loader: Any = None
            for part in path.split("."):
                mapper = inspect(current, raiseerr=False)
                if mapper is None or part not in mapper.relationships:
                    raise ValueError(
                        f"{current.__name__} has no relationship {part!r} "
                        f"(eager-load path {path!r})",
                    )
                attr = getattr(current, part)
                loader = (
                    selectinload(attr) if loader is None else loader.selectinload(attr)
                )
                current = mapper.relationships[part].mapper.class_
            options.append(loader)
        return options

    async def _emit_signal(
        self,
        signal: RepositorySignalEnum,
        instance: ModelType,
    ) -> None:
        """Emit ``signal`` for ``instance`` to any registered handlers.

        Args:
            signal (RepositorySignalEnum): The lifecycle moment.
            instance (ModelType): The ORM row passed to each handler.
        """
        await emit(type(instance), signal, instance)

    def _prepare_insert(self, model: ModelType) -> None:
        """Adjust an instance right before an insert method adds it.

        A no-op here. Every instance insert path (:meth:`add`,
        :meth:`add_all`, :meth:`save_with_outbox`, :meth:`add_audited`)
        calls it, so a subclass that must stamp a column on every new
        row (the tenant id, in
        :class:`~tempest_fastapi_sdk.db.tenant.TenantScopedRepository`)
        does it in one place instead of overriding each method.

        Args:
            model (ModelType): The instance about to be inserted.
        """

    async def _check_instance_write(self, model: ModelType) -> None:
        """Validate an attached instance before it is updated or deleted.

        A no-op here. :meth:`update`, :meth:`update_many`,
        :meth:`update_audited` and :meth:`delete_audited` call it inside
        their error handling, so an exception raised by an override
        rolls the pending change back like any other failed write.

        Args:
            model (ModelType): The instance about to be written.
        """

    def _prepare_insert_rows(self, rows: List[dict[str, Any]]) -> List[dict[str, Any]]:
        """Return the row mappings a bulk insert should actually write.

        Returns ``rows`` unchanged here. :meth:`bulk_create_values` and
        :meth:`bulk_upsert` call it, so a subclass can stamp a column on
        every row of a statement that bypasses the unit of work.

        Args:
            rows (List[dict[str, Any]]): The caller's row mappings.

        Returns:
            List[dict[str, Any]]: The mappings to insert.
        """
        return rows

    @staticmethod
    def _needs_reload(model: object) -> bool:
        """Tell whether ``model`` still lacks a value a refresh would load.

        After the flush the ORM already holds every value it sent (Python
        ``default``s included) and every server-generated value it
        fetched back — the autoincrement key and, under SQLAlchemy's
        default ``eager_defaults="auto"``, ``server_default``/``Computed``
        columns read through ``RETURNING`` where the dialect has it. What
        is left unloaded is what the database produced without telling
        the ORM, or everything when the session expires on commit
        (``expire_on_commit=True``). Deferred columns and lazily loaded
        relationships are not counted, because ``session.refresh``
        leaves them unloaded too.

        Args:
            model (object): A persisted mapped instance.

        Returns:
            bool: ``True`` when a non-deferred column or an eagerly
            loaded relationship is unloaded.
        """
        state = cast("InstanceState[object]", inspect(model))
        mapper = state.mapper
        for key in state.unloaded:
            prop = mapper.attrs[key]
            if isinstance(prop, ColumnProperty) and not prop.deferred:
                return True
            if (
                isinstance(prop, RelationshipProperty)
                and prop.lazy in _EAGER_RELATIONSHIP_LOADERS
            ):
                return True
        return False

    async def _load_server_values(self, models: Sequence[ModelType]) -> None:
        """Load the server-generated values the insert left unloaded.

        Replaces a ``session.refresh`` per row, which cost one ``SELECT``
        for every instance even when the flush had already loaded all of
        them. Instances that :meth:`_needs_reload` clears cost nothing —
        the common case under :class:`AsyncDatabaseManager`, whose
        sessions keep values on commit — unless :attr:`reload_after_insert`
        is set. The rest are re-read with one
        ``SELECT ... WHERE pk IN (...)`` per mapped class and
        :data:`_RELOAD_BATCH_SIZE` keys, with ``populate_existing`` so the
        rows overwrite the identity-mapped instances in place, exactly
        as a refresh would. The keys come from each instance's identity
        key, which survives the expiry, so collecting them costs no lazy
        load. A lone instance, or a class with a composite primary key,
        falls back to ``session.refresh``.

        Args:
            models (Sequence[ModelType]): The instances just inserted.
        """
        stale: dict[type[ModelType], list[ModelType]] = {}
        for model in models:
            if self.reload_after_insert or self._needs_reload(model):
                stale.setdefault(type(model), []).append(model)
        for cls, group in stale.items():
            mapper = cast("InstanceState[ModelType]", inspect(group[0])).mapper
            if len(group) == 1 or len(mapper.primary_key) != 1:
                for model in group:
                    await self.session.refresh(model)
                continue
            pk_column = mapper.primary_key[0]
            for start in range(0, len(group), _RELOAD_BATCH_SIZE):
                keys: list[object] = []
                for model in group[start : start + _RELOAD_BATCH_SIZE]:
                    state = cast("InstanceState[ModelType]", inspect(model))
                    if state.identity is not None:
                        keys.append(state.identity[0])
                statement = (
                    select(cls)
                    .where(pk_column.in_(keys))
                    .execution_options(populate_existing=True)
                )
                result = await self.session.execute(statement)
                result.unique().scalars().all()

    def _upsert_conflict_where(self) -> ColumnElement[bool] | None:
        """Return the condition an existing row must meet to be upserted over.

        ``None`` here, so :meth:`bulk_upsert` with
        ``on_conflict="update"`` rewrites any conflicting row. A
        subclass returns a predicate on the existing row (rendered as
        the ``WHERE`` of ``ON CONFLICT ... DO UPDATE``) to leave rows
        outside its scope untouched.

        Returns:
            ColumnElement[bool] | None: The predicate, or ``None``.
        """
        return None

    def _raise_delete_conflict(self, error: IntegrityError, operation: str) -> None:
        """Raise :attr:`delete_conflict_exception` for a row still referenced.

        Called by every delete method after the rollback. Returns without
        raising — so the caller re-raises the ``IntegrityError`` — when no
        class was configured, when the violation is not a foreign key, and
        when the statement the database refused is an ``INSERT`` or an
        ``UPDATE``: the delete's flush also runs whatever the session had
        pending (the audit row of :meth:`delete_audited` included), and a
        broken key there says nothing about the row being deleted. SQLite
        names neither table nor constraint for a foreign key, so the
        statement is what tells the two apart on both dialects. A deferred
        constraint fails at ``COMMIT``, which has no statement, and counts.

        Args:
            error (IntegrityError): What the database raised.
            operation (str): Method name, for the log line.

        Raises:
            AppException: ``self.delete_conflict_exception`` instantiated
                with ``self._delete_conflict_message``, chained to ``error``.
        """
        if self.delete_conflict_exception is None:
            return
        if parse_integrity_error(error).kind is not IntegrityViolationEnum.FOREIGN_KEY:
            return
        if (error.statement or "").lstrip().upper().startswith(_ROW_WRITES):
            return
        logger.warning(
            "IntegrityError on %s.%s: %s",
            self.model.__name__,
            operation,
            describe_database_error(error),
        )
        raise self.delete_conflict_exception(
            message=self._delete_conflict_message,
        ) from error

    def _raise_not_found(self) -> NoReturn:
        """Raise the configured not-found exception with the resolved message.

        Raises:
            AppException: Always — ``self.not_found_exception``
                instantiated with ``self._not_found_message``.
        """
        raise self.not_found_exception(message=self._not_found_message)
