"""Generic async repository with CRUD + filter + pagination primitives."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Iterable
from typing import (
    Any,
    ClassVar,
    List,
    cast,
)

from sqlalchemy import (
    CursorResult,
    delete,
    inspect,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    Mapper,
)

from tempest_fastapi_sdk.db._delete_conflict import has_pending_writes
from tempest_fastapi_sdk.db._repository_get_or_create import _RepositoryGetOrCreate
from tempest_fastapi_sdk.db._repository_types import (
    DEFAULT_SYNC_WATERMARK_LAG as DEFAULT_SYNC_WATERMARK_LAG,
)
from tempest_fastapi_sdk.db._repository_types import (
    REQUIRED_REPOSITORY_COLUMNS as REQUIRED_REPOSITORY_COLUMNS,
)
from tempest_fastapi_sdk.db._repository_types import (
    ModelType as ModelType,
)
from tempest_fastapi_sdk.db._repository_types import (
    PrimaryKeyT as PrimaryKeyT,
)
from tempest_fastapi_sdk.db._repository_types import (
    RepositoryModelProtocol as RepositoryModelProtocol,
)
from tempest_fastapi_sdk.db._repository_types import (
    ResponseT as ResponseT,
)
from tempest_fastapi_sdk.db._repository_types import (
    UpsertSet as UpsertSet,
)
from tempest_fastapi_sdk.db._repository_types import (
    _coerce_cursor_value as _coerce_cursor_value,
)
from tempest_fastapi_sdk.db.audit import (
    BaseAuditLogModel,
)
from tempest_fastapi_sdk.db.expressions import (
    WhereClause,
)
from tempest_fastapi_sdk.db.search import (
    _secret_search_columns,
)
from tempest_fastapi_sdk.db.signals import RepositorySignalEnum, has_handlers
from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.conflict import ConflictException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException

logger = logging.getLogger(__name__)


class BaseRepository(_RepositoryGetOrCreate[ModelType, ResponseT, PrimaryKeyT]):
    """Base async repository with generic CRUD operations.

    Generic parameters:
        ModelType: The SQLAlchemy ORM model managed by the repository.
        ResponseT: Optional API response schema returned by
            :meth:`map_to_response`. Defaults to ``Any`` so
            ``BaseRepository[Model]`` stays compatible; pass
            ``BaseRepository[Model, ResponseSchema]`` to type
            :meth:`map_to_response` and bind :class:`BaseService` to the
            same schema.
        PrimaryKeyT: Optional primary-key type used by :meth:`get_by_id`,
            :meth:`delete`, :meth:`delete_batch`, :meth:`soft_delete`,
            :meth:`restore`, :meth:`resolve`, :meth:`exists_excluding` and
            ``bulk_upsert(returning_ids=True)``. Defaults to ``UUID``.

    The model does not have to inherit from
    :class:`~tempest_fastapi_sdk.db.model.BaseModel`: any mapped class with
    an ``id`` and a ``created_at`` (:class:`RepositoryModelProtocol`) is
    accepted, so ``BaseRepository[LegacyModel, LegacyResponse, int]`` runs
    CRUD, pagination and upsert over an integer-keyed table.

    Instantiate directly for plain CRUD (``BaseRepository(session,
    model=UserModel)``) or subclass when adding custom queries — the
    subclass forwards ``model`` / ``not_found_exception`` to
    ``super().__init__`` instead of declaring class attributes. The
    constructor signature is the contract. The two exceptions are the
    pagination guards ``orderable_columns`` and ``max_page_size``, which a
    subclass may declare as class attributes (mirroring the filter
    schema, where the same names live) **or** pass to the constructor —
    the constructor wins.

    Sorting is an oracle when ``order_by`` comes from a query parameter:
    ordering users by ``wallet`` ranks every row by balance, and a caller
    who controls their own row extracts another row's value by binary
    search over where theirs lands. Declaring ``orderable_columns`` makes
    every other column a 422 (:class:`OrderByNotAllowedException`,
    ``details["allowed"]`` listing only the declared set). Left ``None``,
    any mapped column still sorts — the historical behavior — but the
    refusal no longer publishes the mapper's column list.

    Text search is the same oracle on the searched column: ``fields`` that
    come from a query parameter let a caller learn, row by row, whether a
    column contains a substring. :meth:`search`, :meth:`search_condition`,
    :meth:`full_text_search` and :meth:`full_text_condition` therefore
    always refuse ``hashed_password`` and the model's
    ``__secret_columns__``, and ``searchable_columns`` (class attribute or
    constructor argument, like ``orderable_columns``) narrows ``fields`` to
    a declared set. The 422 names the rejected field and, only when a set
    is declared, ``details["allowed"]``.

    Every ``filters`` argument is a mapping from column name to the value
    that column must hold, and the pairs are ANDed:
    ``{"user_id": 1234, "is_active": True}`` selects the rows where
    ``user_id = 1234`` **and** ``is_active`` is true. A plain value is
    exact equality — on a string column that includes case, so
    ``{"status": "OPEN"}`` does not match ``"open"`` (measured on SQLite).
    An empty mapping adds no condition.

    A key the model has no SQL-expressible attribute for — a typo such as
    ``{"usr_id": 1234}``, or an unknown operator suffix such as
    ``{"user_id__bogus": 1}`` — raises
    :class:`~tempest_fastapi_sdk.exceptions.UnknownFilterKeyException` (422,
    ``code="UNKNOWN_FILTER_KEY"``, ``details={"filter": <key>}``) before
    any statement runs, in every method that takes ``filters`` and in
    :class:`Q`. Until #465 the key was dropped in silence: with only a
    misspelled key, :meth:`list` and :meth:`count` matched every row, and
    :meth:`bulk_update` and :meth:`delete_many` changed every row in the
    table.

    On top of equality, the following conventions apply:

    * ``name`` (string) → case-insensitive ``ILIKE %value%`` search.
    * ``bool`` values → ``.is_(value)`` (correct SQL boolean check).
    * non-string iterable values (``list`` / ``set`` / ``tuple`` /
      ``frozenset`` / ``range`` / generator / ``dict`` view) →
      ``.in_(values)`` membership; the iterable is materialized once, so
      passing a ``set`` needs no manual conversion to a ``list``.
    * ``date`` values → ``func.date(column) == value`` whole-day match.
    * ``start_in`` / ``end_in`` (date) → range filter against the
      model's ``date`` column when present, falling back to
      ``created_at``.
    * ``<column>__<op>`` suffix → operator filter, where ``<op>`` is one of:
      ``gt`` / ``gte`` / ``lt`` / ``lte`` / ``ne`` (comparison, e.g.
      ``{"updated_at__gt": watermark}`` → ``updated_at > watermark``),
      ``in`` / ``notin`` / ``not_in`` (membership; ``not_in`` aliases
      ``notin``), ``between`` (``{"price__between": (10, 20)}`` →
      ``price BETWEEN 10 AND 20``; value is an ordered two-item list/tuple),
      ``iexact`` (case-insensitive equality), ``like`` / ``ilike`` (raw
      un-escaped ``LIKE`` with your own wildcards), ``isnull``, and
      ``contains`` / ``icontains`` / ``startswith`` / ``endswith`` (escaped
      ``ILIKE``). Comparison suffixes are timestamp-precise, unlike
      ``start_in`` / ``end_in`` (whole-day); this is what delta-sync queries
      filter on. A ``None`` value on one of these suffixes has nothing to
      compare against, so the condition is dropped **with a**
      :class:`~tempest_fastapi_sdk.db.DroppedFilterWarning`.
    * ``None`` on a bare column → ``col IS NULL``
      (``{"deleted_at": None}`` matches what was never deleted), and on
      ``__ne`` → ``col IS NOT NULL``. It used to be dropped, which
      silently widened the query to every row — see
      :func:`~tempest_fastapi_sdk.build_filter_condition`.

    All error messages can be customized per repository instance via
    the constructor kwargs (``not_found_message``,
    ``create_conflict_message``, etc.); when omitted, sensible defaults
    derived from ``self.model.__name__`` are used.

    Each message has a matching **exception class** kwarg
    (``not_found_exception``, ``conflict_exception`` and the
    per-operation ``create_conflict_exception`` / ``update_…`` /
    ``bulk_create_…`` / ``bulk_update_…`` / ``delete_…``). They exist
    because a message alone cannot be branched on: the default ``ConflictException``
    answers ``code = "CONFLICT"``, so every duplicate-key failure in the
    service looks identical to a client. Passing a domain subclass —
    which declares its own ``code`` — makes the 409 identifiable without
    the repository knowing anything about the domain.

    The same three abstract mappers ``map_to_schema`` / ``map_to_model``
    / ``map_to_response`` are kept so concrete repositories own the
    translation between ORM rows and DTOs.

    Attributes:
        model (type[ModelType]): The SQLAlchemy model class operated on.
        not_found_exception (type[AppException]): Exception class raised
            when single-record lookups miss.
        create_conflict_exception (type[AppException]): Exception class
            raised when ``add`` / ``save_with_outbox`` / ``add_audited``
            hit ``IntegrityError``.
        update_conflict_exception (type[AppException]): Same, for
            ``update`` / ``update_audited``.
        bulk_create_conflict_exception (type[AppException]): Same, for
            ``add_all`` / ``bulk_create_values`` / ``bulk_upsert``.
        bulk_update_conflict_exception (type[AppException]): Same, for
            ``update_many`` / ``bulk_update`` / ``update_returning``.
        delete_conflict_exception (type[AppException] | None): Exception
            class raised when ``delete`` / ``delete_many`` /
            ``delete_batch`` / ``delete_audited`` hit a row a foreign key
            still references. ``None`` — the default — lets the
            ``IntegrityError`` through.
        session (AsyncSession): The async database session.
        orderable_columns (ClassVar[frozenset[str] | None]): Class-level
            default for the columns ``order_by`` may name in
            :meth:`paginate`, :meth:`cursor_paginate` and
            :meth:`changes_since`. ``None`` accepts any mapped column that
            is not ``hashed_password`` or in ``__secret_columns__``.
        searchable_columns (ClassVar[frozenset[str] | None]): Class-level
            default for the columns ``fields`` may name in the text-search
            methods. ``None`` accepts any mapped column that is not
            ``hashed_password`` or in ``__secret_columns__``.
        max_page_size (ClassVar[int | None]): Class-level default ceiling
            on ``page_size`` (and the cursor ``limit``). ``None`` — the
            default, because internal callers such as the admin export
            page by the thousand — applies no ceiling.
        reload_after_insert (ClassVar[bool]): Whether :meth:`add`,
            :meth:`add_all`, :meth:`save_with_outbox` and
            :meth:`add_audited` re-read every inserted row after the
            commit. ``False`` — the default — re-reads only rows the flush
            left with an unloaded column, which under
            :class:`AsyncDatabaseManager` sessions is none. Set it on a
            subclass whose table has a trigger that rewrites a column the
            ORM sent a value for: the flush cannot know about that write,
            so without the re-read the instance keeps the value it sent.
    """

    orderable_columns: ClassVar[frozenset[str] | None] = None
    searchable_columns: ClassVar[frozenset[str] | None] = None
    max_page_size: ClassVar[int | None] = None
    reload_after_insert: ClassVar[bool] = False

    def __init__(
        self,
        session: AsyncSession,
        *,
        model: type[ModelType],
        not_found_exception: type[AppException] = NotFoundException,
        conflict_exception: type[AppException] = ConflictException,
        create_conflict_exception: type[AppException] | None = None,
        update_conflict_exception: type[AppException] | None = None,
        bulk_create_conflict_exception: type[AppException] | None = None,
        bulk_update_conflict_exception: type[AppException] | None = None,
        delete_conflict_exception: type[AppException] | None = None,
        not_found_message: str | None = None,
        create_conflict_message: str | None = None,
        update_conflict_message: str | None = None,
        bulk_create_conflict_message: str | None = None,
        bulk_update_conflict_message: str | None = None,
        delete_conflict_message: str | None = None,
        audit_model: type[BaseAuditLogModel] | None = None,
        autocommit: bool = True,
        orderable_columns: Iterable[str] | None = None,
        max_page_size: int | None = None,
        searchable_columns: Iterable[str] | None = None,
    ) -> None:
        """Initialize the repository.

        Every ``*_message`` kwarg is optional — when not provided, the
        repository falls back to a generic message derived from the
        model class name (e.g. ``"User not found"``,
        ``"Conflict creating User"``).

        Every ``*_exception`` kwarg is optional too, and each one pairs
        with the ``*_message`` of the same name. Passing a domain
        subclass is what gives the failure a ``code`` of its own:
        ``ConflictException`` answers ``"CONFLICT"``, so a client cannot
        tell a duplicate coin pack apart from any other 409 (the same
        reason :class:`AppException` warns when a subclass declares no
        ``code``). Conflicts resolve most-specific-first —
        ``create_conflict_exception`` if given, else
        ``conflict_exception``, else :class:`ConflictException` — so one
        kwarg can cover every write, or each write can differ.
        ``delete_conflict_exception`` is the one that does not fall back:
        a delete never translated its ``IntegrityError``, so covering it
        with ``conflict_exception`` would change the exception existing
        code catches.

        The class is instantiated as ``cls(message=...)``, the same
        contract ``not_found_exception`` already has, so a subclass must
        accept a ``message`` keyword. Declaring ``code`` in the class
        body and taking ``message`` optionally satisfies both.

        Args:
            session (AsyncSession): The async database session.
            model (type[ModelType]): The SQLAlchemy model class this
                repository operates on. Required.
            not_found_exception (type[AppException]): Exception class
                raised when single-record lookups miss. Defaults to
                :class:`NotFoundException`; pass a domain-specific
                subclass for richer 404 messages. It is instantiated as
                ``exception_class(message=...)``, so a class whose
                ``__init__`` takes only the record id — the shape one
                writes first, since the id is what the *caller* holds —
                turns every miss into a ``TypeError``: a 500 where the
                404 belongs, with nothing naming the cause.
                :func:`~tempest_fastapi_sdk.exceptions.not_found_exception` builds
                a class that accepts both call shapes.
            conflict_exception (type[AppException]): Exception class
                raised when an insert or an update hits
                ``IntegrityError``. Defaults to
                :class:`ConflictException`; the per-operation kwargs
                below override it. It does not cover the deletes.
            create_conflict_exception (type[AppException] | None):
                Overrides ``conflict_exception`` for ``add``,
                ``save_with_outbox`` and ``add_audited``.
            update_conflict_exception (type[AppException] | None):
                Overrides ``conflict_exception`` for ``update`` and
                ``update_audited``.
            bulk_create_conflict_exception (type[AppException] | None):
                Overrides ``conflict_exception`` for ``add_all``,
                ``bulk_create_values`` and ``bulk_upsert``.
            bulk_update_conflict_exception (type[AppException] | None):
                Overrides ``conflict_exception`` for ``update_many``,
                ``bulk_update`` and ``update_returning``.
            delete_conflict_exception (type[AppException] | None):
                Exception class raised when ``delete``, ``delete_many``,
                ``delete_batch`` or ``delete_audited`` is refused by a
                foreign key that still references the row (``ON DELETE
                RESTRICT`` / ``NO ACTION``). The transaction is rolled
                back first. Any other integrity violation keeps its
                ``IntegrityError``, and so does this one when the kwarg
                is ``None``.
            not_found_message (str | None): Message used when ``get``,
                ``get_by_id``, ``delete``, ``soft_delete`` or
                ``restore`` find no matching record.
            create_conflict_message (str | None): Message used when
                ``add`` raises ``IntegrityError``.
            update_conflict_message (str | None): Message used when
                ``update`` raises ``IntegrityError``.
            bulk_create_conflict_message (str | None): Message used
                when ``add_all`` raises ``IntegrityError``.
            bulk_update_conflict_message (str | None): Message used
                when ``update_many``, ``bulk_update`` or
                ``update_returning`` raises ``IntegrityError``.
            delete_conflict_message (str | None): Message of
                ``delete_conflict_exception``. Defaults to ``"Conflict
                deleting <Model>"``.
            autocommit (bool): Whether a write method commits on its own.
                ``True`` (the default) keeps the historical behavior —
                ``add`` / ``update`` / ``delete`` each end in a
                ``COMMIT``. ``False`` makes every write flush instead,
                leaving the commit to an explicit :meth:`commit` or to a
                :meth:`transaction` block; reach for it when a whole
                repository belongs to a caller-owned unit of work. It
                does **not** disable :meth:`commit` — an explicit call
                still commits.
            orderable_columns (Iterable[str] | None): The columns
                ``order_by`` may name on this instance. ``None`` falls back
                to the class attribute of the same name.
            max_page_size (int | None): Inclusive ceiling on
                ``page_size`` / ``limit`` for this instance. ``None``
                falls back to the class attribute of the same name.
            searchable_columns (Iterable[str] | None): The columns the
                text-search methods may name in ``fields`` on this
                instance. ``None`` falls back to the class attribute of the
                same name.

        Raises:
            TypeError: When ``model`` is not a mapped SQLAlchemy class, or
                does not map the ``id`` and ``created_at`` attributes
                :class:`RepositoryModelProtocol` requires.
            ValueError: When the effective ``orderable_columns`` names
                something that is not a mapped column of ``model`` — a
                declaration typo would otherwise refuse the column the
                listing meant to allow, on every request — or names
                ``hashed_password`` or a ``__secret_columns__`` entry, or
                when the effective ``max_page_size`` is below 1, or when the
                effective ``searchable_columns`` names an unmapped column,
                ``hashed_password`` or a ``__secret_columns__`` entry.
        """
        mapper = inspect(model, raiseerr=False) if isinstance(model, type) else None
        if not isinstance(mapper, Mapper):
            raise TypeError(
                "BaseRepository `model` must be a mapped SQLAlchemy class "
                f"(a DeclarativeBase subclass with __tablename__); got {model!r}",
            )
        missing = [
            name for name in REQUIRED_REPOSITORY_COLUMNS if name not in mapper.attrs
        ]
        if missing:
            raise TypeError(
                f"BaseRepository `model` {model.__name__} must map "
                f"{', '.join(REQUIRED_REPOSITORY_COLUMNS)}; "
                f"missing: {', '.join(missing)}",
            )
        self.session: AsyncSession = session
        self.model: type[ModelType] = model
        self.not_found_exception: type[AppException] = not_found_exception
        self.create_conflict_exception: type[AppException] = (
            create_conflict_exception or conflict_exception
        )
        self.update_conflict_exception: type[AppException] = (
            update_conflict_exception or conflict_exception
        )
        self.bulk_create_conflict_exception: type[AppException] = (
            bulk_create_conflict_exception or conflict_exception
        )
        self.bulk_update_conflict_exception: type[AppException] = (
            bulk_update_conflict_exception or conflict_exception
        )
        self.delete_conflict_exception: type[AppException] | None = (
            delete_conflict_exception
        )
        name = self.model.__name__
        self._not_found_message: str = not_found_message or f"{name} not found"
        self._create_conflict_message: str = (
            create_conflict_message or f"Conflict creating {name}"
        )
        self._update_conflict_message: str = (
            update_conflict_message or f"Conflict updating {name}"
        )
        self._bulk_create_conflict_message: str = (
            bulk_create_conflict_message or f"Conflict creating {name} batch"
        )
        self._bulk_update_conflict_message: str = (
            bulk_update_conflict_message or f"Conflict updating {name} batch"
        )
        self._delete_conflict_message: str = (
            delete_conflict_message or f"Conflict deleting {name}"
        )
        self._audit_model: type[BaseAuditLogModel] | None = audit_model
        self.autocommit: bool = autocommit
        declared = (
            frozenset(orderable_columns)
            if orderable_columns is not None
            else type(self).orderable_columns
        )
        if declared is not None:
            unknown = declared - set(mapper.columns.keys())
            if unknown:
                raise ValueError(
                    f"orderable_columns names columns {name!r} does not map: "
                    f"{sorted(unknown)}",
                )
            secret_order = declared & _secret_search_columns(model)
            if secret_order:
                raise ValueError(
                    f"orderable_columns names secret columns of {name!r}: "
                    f"{sorted(secret_order)}",
                )
        self._orderable_columns: frozenset[str] | None = declared
        searchable = (
            frozenset(searchable_columns)
            if searchable_columns is not None
            else type(self).searchable_columns
        )
        if searchable is not None:
            unknown = searchable - set(mapper.columns.keys())
            if unknown:
                raise ValueError(
                    f"searchable_columns names columns {name!r} does not map: "
                    f"{sorted(unknown)}",
                )
            secret = searchable & _secret_search_columns(model)
            if secret:
                raise ValueError(
                    f"searchable_columns names secret columns of {name!r}: "
                    f"{sorted(secret)}",
                )
        self._searchable_columns: frozenset[str] | None = searchable
        ceiling = (
            max_page_size if max_page_size is not None else type(self).max_page_size
        )
        if ceiling is not None and ceiling < 1:
            raise ValueError("max_page_size must be at least 1")
        self._max_page_size: int | None = ceiling

    async def delete(self, id: PrimaryKeyT) -> None:
        """Delete a single row by its primary key.

        Fires ``PRE_DELETE`` before and ``POST_DELETE`` after the
        commit **only when a handler is registered** — otherwise the
        row is never loaded and this stays a single ``DELETE``
        statement. When signals are active the row is loaded once,
        passed to the handlers, and detached before commit so its
        column values remain readable in ``POST_DELETE``.

        Args:
            id (PrimaryKeyT): The primary key.

        Raises:
            AppException: ``self.not_found_exception`` if no record
                with ``id`` exists; ``self.delete_conflict_exception``,
                when one was configured and a foreign key still
                references the row.
            IntegrityError: Any other integrity violation, and that one
                too when no class was configured.
        """
        pending = has_pending_writes(self.session)
        try:
            instance: ModelType | None = None
            wants_signals = has_handlers(
                self.model, RepositorySignalEnum.PRE_DELETE
            ) or has_handlers(self.model, RepositorySignalEnum.POST_DELETE)
            if wants_signals:
                instance = await self.get_or_none({"id": id})
                if instance is None:
                    self._raise_not_found()
                await self._emit_signal(RepositorySignalEnum.PRE_DELETE, instance)

            query = delete(self.model).where(self._id_column == id)
            result = cast(CursorResult[Any], await self.session.execute(query))
            if result.rowcount == 0:
                self._raise_not_found()

            if instance is not None:
                self.session.expunge(instance)
            await self._commit()

            if instance is not None:
                await self._emit_signal(RepositorySignalEnum.POST_DELETE, instance)
        except AppException:
            raise
        except IntegrityError as exc:
            await self._rollback_after_failure()
            self._raise_delete_conflict(exc, "delete", pending=pending)
            raise
        except Exception:
            await self._rollback_after_failure()
            raise

    async def delete_many(
        self,
        filters: dict[str, Any],
        where: WhereClause | None = None,
    ) -> int:
        """Delete every row matching ``filters``.

        An empty ``filters`` dict (and no ``where``) deletes every row
        in the table. Callers must opt in explicitly — the behavior is
        intentional.

        Args:
            filters (dict[str, Any]): Column name to the value identifying the rows
                to delete, ANDed together, e.g.
                ``{"user_id": 1234, "is_active": True}``. A list is ``IN``, ``None``
                is ``IS NULL``, and a ``<column>__<op>`` key applies an operator
                (``{"price__gte": 10}``); every convention is listed on this class.
                An unknown column or operator raises ``UnknownFilterKeyException``
                before the statement runs, so a typo never widens the write.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            int: The number of rows deleted.

        Raises:
            AppException: ``self.delete_conflict_exception``, when one was
                configured and a foreign key still references a matching
                row; no row is deleted.
            IntegrityError: Any other integrity violation, and that one
                too when no class was configured.
        """
        pending = has_pending_writes(self.session)
        try:
            query = delete(self.model)
            if filters:
                query = self._apply_filters(query, filters)
            query = self._apply_where(query, where)
            result = cast(CursorResult[Any], await self.session.execute(query))
            await self._commit()
            return result.rowcount or 0
        except IntegrityError as exc:
            await self._rollback_after_failure()
            self._raise_delete_conflict(exc, "delete_many", pending=pending)
            raise
        except Exception:
            await self._rollback_after_failure()
            raise

    async def delete_batch(self, ids: List[PrimaryKeyT]) -> int:
        """Delete several rows by primary key.

        Args:
            ids (list[PrimaryKeyT]): The primary keys to delete.

        Returns:
            int: The number of rows deleted.

        Raises:
            AppException: ``self.delete_conflict_exception``, when one was
                configured and a foreign key still references one of the
                rows; no row is deleted.
            IntegrityError: Any other integrity violation, and that one
                too when no class was configured.
        """
        pending = has_pending_writes(self.session)
        try:
            query = delete(self.model).where(self._id_column.in_(ids))
            result = cast(CursorResult[Any], await self.session.execute(query))
            await self._commit()
            return result.rowcount or 0
        except IntegrityError as exc:
            await self._rollback_after_failure()
            self._raise_delete_conflict(exc, "delete_batch", pending=pending)
            raise
        except Exception:
            await self._rollback_after_failure()
            raise

    async def soft_delete(self, id: PrimaryKeyT) -> ModelType:
        """Soft-delete a row by setting ``is_active=False``.

        Loads the row, flips ``is_active``, persists. Returns the
        refreshed instance so callers can inspect the post-state.

        Args:
            id (PrimaryKeyT): The primary key.

        Returns:
            ModelType: The row with ``is_active=False``.

        Raises:
            TypeError: When :attr:`model` does not map ``is_active``.
            AppException: ``self.not_found_exception`` if no record
                with ``id`` exists.
        """
        self._require_active_flag("soft_delete")
        instance = await self.get_by_id(id)
        setattr(instance, "is_active", False)  # noqa: B010
        return await self.update(instance)

    async def restore(self, id: PrimaryKeyT) -> ModelType:
        """Reactivate a soft-deleted row by setting ``is_active=True``.

        Args:
            id (PrimaryKeyT): The primary key.

        Returns:
            ModelType: The row with ``is_active=True``.

        Raises:
            TypeError: When :attr:`model` does not map ``is_active``.
            AppException: ``self.not_found_exception`` if no record
                with ``id`` exists.
        """
        self._require_active_flag("restore")
        instance = await self.get_by_id(id)
        setattr(instance, "is_active", True)  # noqa: B010
        return await self.update(instance)

    def map_to_schema(self, instance: ModelType) -> object:
        """Map an ORM row to its schema/domain representation.

        Concrete repositories MUST implement this to bridge the data
        layer and the rest of the application.

        Args:
            instance (ModelType): The ORM row to convert.

        Returns:
            object: The schema/domain object.

        Raises:
            NotImplementedError: Always — subclasses must override.
        """
        raise NotImplementedError(
            "Subclasses must implement map_to_schema",
        )

    def map_to_model(self, data: dict[str, Any]) -> ModelType:
        """Build an ORM instance from a plain ``dict`` payload.

        Default implementation constructs ``self.model(**data)``;
        override for custom field mapping.

        Args:
            data (dict[str, Any]): The payload.

        Returns:
            ModelType: A new (unpersisted) ORM instance.
        """
        return self.model(**data)

    def map_to_response(self, instance: ModelType) -> ResponseT | Awaitable[ResponseT]:
        """Map an ORM row to its API response schema.

        Concrete repositories MUST implement this when used from the
        service or router layer. Subclasses may implement it either
        synchronously (returning ``ResponseT``) or as ``async def``
        (returning ``Awaitable[ResponseT]``).

        Args:
            instance (ModelType): The ORM row to convert.

        Returns:
            ResponseT | Awaitable[ResponseT]: The response schema, or an
            awaitable resolving to it.

        Raises:
            NotImplementedError: Always — subclasses must override.
        """
        raise NotImplementedError(
            "Subclasses must implement map_to_response",
        )


__all__: list[str] = [
    "BaseRepository",
    "RepositoryModelProtocol",
    "UpsertSet",
]
