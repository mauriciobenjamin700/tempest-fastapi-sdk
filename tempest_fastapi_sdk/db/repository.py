"""Generic async repository with CRUD + filter + pagination primitives."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import date, datetime, timedelta
from typing import (
    Any,
    ClassVar,
    Generic,
    List,
    Literal,
    NoReturn,
    Protocol,
    TypeAlias,
    cast,
    overload,
)
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    Select,
    delete,
    func,
    insert,
    inspect,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    ColumnProperty,
    InstanceState,
    Mapper,
    RelationshipProperty,
    selectinload,
)
from sqlalchemy.sql.base import ReadOnlyColumnCollection
from sqlalchemy.sql.elements import ColumnElement
from typing_extensions import TypeVar

from tempest_fastapi_sdk.db._coercion import coerce_to_column
from tempest_fastapi_sdk.db.audit import (
    AuditRequestContext,
    BaseAuditLogModel,
    snapshot_model,
)
from tempest_fastapi_sdk.db.explain import ExplainReport, explain_queries
from tempest_fastapi_sdk.db.expressions import (
    F,
    Q,
    WhereClause,
    build_filter_condition,
)
from tempest_fastapi_sdk.db.integrity import describe_database_error
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.pages import ChangesPageDict, CursorPageDict, OffsetPageDict
from tempest_fastapi_sdk.db.search import (
    ColumnRef,
    TextSearchLanguageEnum,
    TextSearchWeightEnum,
    TokenMatchEnum,
    _secret_search_columns,
    full_text_rank,
    like_search_condition,
    supports_full_text,
)
from tempest_fastapi_sdk.db.search import (
    full_text_condition as build_full_text_condition,
)
from tempest_fastapi_sdk.db.signals import RepositorySignalEnum, emit, has_handlers
from tempest_fastapi_sdk.db.transaction import in_transaction, savepoint, transaction
from tempest_fastapi_sdk.db.upsert import dialect_insert
from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.conflict import ConflictException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.exceptions.validation import (
    OrderByNotAllowedException,
    PageSizeTooLargeException,
    ValidationException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

logger = logging.getLogger(__name__)


class RepositoryModelProtocol(Protocol):
    """Structural contract a model must meet to back a :class:`BaseRepository`.

    Any SQLAlchemy-mapped class satisfies it, whether it inherits from the
    SDK's :class:`~tempest_fastapi_sdk.db.model.BaseModel` or from a
    service-owned ``DeclarativeBase`` composed with
    :class:`~tempest_fastapi_sdk.db.model.IntegerPrimaryKeyMixin` and
    :class:`~tempest_fastapi_sdk.db.model.NaiveTimestampMixin`.

    The protocol names only ``__mapper__``. The ``id`` and ``created_at``
    columns the repository also needs are checked by the constructor on
    the mapper, at runtime: declaring them here as read-only properties
    made mypy (1.x) reject ``BaseModel`` itself whenever
    ``BaseRepository[SomeModel]`` was written before the model's
    ``Mapped[...]`` annotations were analysed, and that is the order a
    repository module that imports its model has. The key type the
    signatures use comes from the third type parameter, ``PrimaryKeyT``.

    Attributes:
        __mapper__ (Mapper[Any]): The mapper SQLAlchemy attaches to every
            declaratively mapped class.
    """

    __mapper__: ClassVar[Mapper[Any]]


ModelType = TypeVar("ModelType", bound=RepositoryModelProtocol)
ResponseT = TypeVar("ResponseT", covariant=True, default=Any)
"""API response schema returned by :meth:`BaseRepository.map_to_response`.

Optional — defaults to ``Any``, so ``BaseRepository[Model]`` remains
compatible. Pass it explicitly (``BaseRepository[Model, ResponseSchema]``)
to bind :meth:`BaseRepository.map_to_response` and :class:`BaseService` to
that response schema.
"""

PrimaryKeyT = TypeVar("PrimaryKeyT", default=UUID)
"""Primary-key type of the rows a :class:`BaseRepository` manages.

Optional — defaults to ``UUID``, so ``BaseRepository[Model]`` and
``BaseRepository[Model, ResponseSchema]`` keep the signatures they always
had. An integer-keyed model passes it explicitly
(``BaseRepository[Model, ResponseSchema, int]``) and the type-checker then
refuses ``get_by_id(uuid4())``.
"""

UpsertSet: TypeAlias = (
    Mapping[str, Any]
    | Callable[[ReadOnlyColumnCollection[str, Any]], Mapping[str, Any]]
)
"""The ``set_`` of :meth:`BaseRepository.bulk_upsert`.

Either the ``SET`` mapping itself (column to value or SQL expression) or a
callable that receives ``stmt.excluded`` — the row the statement tried to
insert — and returns that mapping, since ``excluded`` only exists once the
statement does.
"""

REQUIRED_REPOSITORY_COLUMNS: tuple[str, ...] = ("id", "created_at")
"""Mapped attributes the :class:`BaseRepository` constructor requires."""

_RELOAD_BATCH_SIZE: int = 500
"""Most primary keys one reload ``SELECT ... WHERE pk IN (...)`` binds.

Keeps the statement under SQLite's bound-parameter limit (999 before
3.32) while still turning a 100-row :meth:`BaseRepository.add_all` into
one statement.
"""

_EAGER_RELATIONSHIP_LOADERS: frozenset[str] = frozenset(
    {"joined", "selectin", "subquery", "immediate"},
)
"""Relationship ``lazy=`` strategies a ``session.refresh`` loads eagerly."""

DEFAULT_SYNC_WATERMARK_LAG: timedelta = timedelta(seconds=5)
"""How far :meth:`BaseRepository.changes_since` sets its mark behind "now".

``updated_at`` is stamped at flush time and becomes visible at commit, so
a write whose transaction is still open when a pull runs carries an
``updated_at`` older than the pull. A mark taken at "now" would put that
write behind every later ``since``, and no incremental pull would ever
return it. Setting the mark this far back makes the next pull re-read the
window, which catches any such write whose transaction lasted less than
the lag, and any clock disagreement between replicas smaller than it.

The cost is that rows changed inside the window come back on the next pull
too, so the client must apply items idempotently (upsert by ``id``), which
the offline-sync recipe already requires. Five seconds covers a request
transaction with room to spare; a service with longer write transactions
passes a larger ``watermark_lag``.
"""


def _coerce_cursor_value(column: Any, value: Any) -> Any:
    """Rehydrate a decoded cursor value into the column's Python type.

    :func:`~tempest_fastapi_sdk.encode_cursor` serializes through
    ``json.dumps(default=str)``, so a ``datetime`` leaves as an ISO
    string, a ``UUID`` as its hex form and a ``Decimal`` as digits. On
    SQLite the string comes back and compares fine (dynamic typing, and
    the ISO layout even sorts correctly), which is why the defect never
    reached the suite. PostgreSQL types the bind parameter and refuses
    the comparison outright::

        operator does not exist: timestamp with time zone < character varying

    so the second page of any cursor-paginated query ordered by a
    non-textual column answered 500. Passing the string through
    ``bindparam(type_=column.type)`` does not help either: the SQLAlchemy
    type marks the parameter, it does not parse the value, and asyncpg
    then rejects a ``str`` where it expects a ``datetime``. The
    conversion has to happen in Python, here; the table lives in
    :func:`~tempest_fastapi_sdk.db._coercion.coerce_to_column`, shared
    with the filter engine.

    Naive/aware for ``datetime`` follows the column: a ``timezone=True``
    column gets a UTC-aware value (PostgreSQL ``timestamptz`` rejects
    naive input under a non-UTC session), a naive column gets the offset
    stripped after normalizing to UTC.

    The cursor comes from the client, so a value that does not convert —
    or a JSON list / object where a scalar belongs — is a 422 on the
    ``cursor`` input, not a server error (#946).

    Args:
        column (Any): The mapped column the value is compared against.
        value (Any): The decoded cursor value.

    Returns:
        Any: The value in the column's Python type, or the value
        unchanged when no conversion applies.

    Raises:
        ValidationException: When the value is not a scalar, or a string
            does not parse into the column's Python type — a tampered or
            truncated cursor.
    """
    if isinstance(value, (list, dict)):
        raise ValidationException(message="Invalid cursor", field="cursor")
    try:
        return coerce_to_column(column, value)
    except ValueError as exc:
        raise ValidationException(message="Invalid cursor", field="cursor") from exc


class BaseRepository(Generic[ModelType, ResponseT, PrimaryKeyT]):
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
    :class:`~tempest_fastapi_sdk.UnknownFilterKeyException` (422,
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
      :class:`~tempest_fastapi_sdk.DroppedFilterWarning`.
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
    ``bulk_create_…`` / ``bulk_update_…``). They exist because a message
    alone cannot be branched on: the default ``ConflictException``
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
        session (AsyncSession): The async database session.
        orderable_columns (ClassVar[frozenset[str] | None]): Class-level
            default for the columns ``order_by`` may name in
            :meth:`paginate`, :meth:`cursor_paginate` and
            :meth:`changes_since`. ``None`` accepts any mapped column.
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
        not_found_message: str | None = None,
        create_conflict_message: str | None = None,
        update_conflict_message: str | None = None,
        bulk_create_conflict_message: str | None = None,
        bulk_update_conflict_message: str | None = None,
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
                :func:`~tempest_fastapi_sdk.not_found_exception` builds
                a class that accepts both call shapes.
            conflict_exception (type[AppException]): Exception class
                raised when a write hits ``IntegrityError``. Defaults to
                :class:`ConflictException`; the per-operation kwargs
                below override it.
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
                listing meant to allow, on every request — or when the
                effective ``max_page_size`` is below 1, or when the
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

    def transaction(self) -> AbstractAsyncContextManager[AsyncSession]:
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

        Returns:
            AbstractAsyncContextManager[AsyncSession]: The block; the
            session is yielded so it can be bound with ``as``.
        """
        return transaction(self.session)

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
        (:class:`~tempest_fastapi_sdk.BasePaginationFilterSchema` declares it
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

        Args:
            order_by (str): The column name requested by the caller.

        Returns:
            Any: The ``QueryableAttribute`` to order by.

        Raises:
            OrderByNotAllowedException: When ``order_by`` is not a mapped
                column, or is outside the declared ``orderable_columns``.
        """
        allowed = self._orderable_columns
        mapped = order_by in self.model.__mapper__.columns
        if mapped and (allowed is None or order_by in allowed):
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

    def _raise_not_found(self) -> NoReturn:
        """Raise the configured not-found exception with the resolved message.

        Raises:
            AppException: Always — ``self.not_found_exception``
                instantiated with ``self._not_found_message``.
        """
        raise self.not_found_exception(message=self._not_found_message)

    async def get(
        self,
        filters: dict[str, Any],
        for_update: bool = False,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> ModelType:
        """Return the single record matching ``filters``.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            for_update (bool): Whether to acquire a row-level lock
                (``SELECT ... FOR UPDATE``). Defaults to ``False``.
            with_ (list[str] | None): Relationship paths to eager-load
                (``selectinload``), dotted for nested relations (e.g.
                ``["author", "comments.replies"]``). Avoids the
                lazy-load ``MissingGreenlet`` error when accessing
                relationships outside the session's async context.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters`` for ``OR`` / ``NOT`` logic the dict cannot
                express.

        Returns:
            ModelType: The matching row.

        Raises:
            AppException: ``self.not_found_exception`` with the
                configured ``not_found_message`` if no record
                matches the filters.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        instance = await self.get_or_none(
            filters, for_update=for_update, with_=with_, where=where
        )
        if instance is None:
            self._raise_not_found()
        return instance

    async def get_or_none(
        self,
        filters: dict[str, Any],
        for_update: bool = False,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> ModelType | None:
        """Return the single record matching ``filters`` or ``None``.

        Unlike :meth:`get`, never raises when nothing matches.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            for_update (bool): Whether to acquire a row-level lock.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            ModelType | None: The matching row, or ``None``.

        Raises:
            ValueError: When a ``with_`` path names a non-relationship.
        """
        query = select(self.model)
        query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        if with_:
            query = query.options(*self._relationship_options(with_))
        if for_update:
            query = query.with_for_update()
        result = await self.session.execute(query)
        instance = result.unique().scalars().one_or_none()
        return cast("ModelType | None", instance)

    async def get_by_id(
        self,
        id: PrimaryKeyT,
        for_update: bool = False,
        with_: list[str] | None = None,
    ) -> ModelType:
        """Return the record with the given primary key.

        Args:
            id (PrimaryKeyT): The primary key to look up.
            for_update (bool): Whether to acquire a row-level lock.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`.

        Returns:
            ModelType: The matching row.

        Raises:
            AppException: ``self.not_found_exception`` if no record
                with ``id`` exists.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        return await self.get({"id": id}, for_update=for_update, with_=with_)

    async def resolve(
        self,
        ref: PrimaryKeyT | ModelType,
        for_update: bool = False,
    ) -> ModelType:
        """Resolve an ``id``-or-instance reference to a model instance.

        Accepts either a primary key or an already-loaded model instance
        and always returns the instance. This removes the
        ``if isinstance(x, UUID): ... else: ...`` boilerplate services
        reimplement whenever a method takes ``UUID | Model``. Anything that
        is not an instance of :attr:`model` is treated as a primary key.

        When given a **detached** instance (one whose session has been
        closed — e.g. a user loaded by an auth dependency on its own
        short-lived session) it is re-attached to this repository's
        session via :meth:`AsyncSession.merge`. Returning it as-is would
        later raise ``InvalidRequestError: Instance is not persistent
        within this Session`` on the first ``commit`` / ``refresh``.
        ``merge`` issues a ``SELECT`` only when the row is not already in
        this session's identity map.

        Args:
            ref (PrimaryKeyT | ModelType): The primary key to look up, or an
                already-loaded instance to attach and return.
            for_update (bool): Whether to acquire a row-level lock when
                ``ref`` is a primary key (ignored when an instance is given).

        Returns:
            ModelType: The resolved instance, attached to this session.

        Raises:
            AppException: ``self.not_found_exception`` when ``ref`` is a
                primary key with no matching row.
        """
        if not isinstance(ref, self.model):
            return await self.get_by_id(cast("PrimaryKeyT", ref), for_update=for_update)
        if cast("InstanceState[ModelType]", inspect(ref)).detached:
            return await self.session.merge(ref)
        return ref

    async def exists(
        self,
        filters: dict[str, Any],
        where: WhereClause | None = None,
    ) -> bool:
        """Return whether at least one row matches ``filters``.

        Executes a ``SELECT 1 ... LIMIT 1`` so the row is never
        fully loaded.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            bool: ``True`` if at least one row matches.
        """
        query = select(self._id_column)
        query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        query = query.limit(1)
        result = await self.session.execute(query)
        return result.scalar() is not None

    async def exists_excluding(
        self,
        filters: dict[str, Any],
        *,
        exclude_id: PrimaryKeyT | None,
    ) -> bool:
        """Return whether another row matches ``filters``, excluding one id.

        The "is this value already taken by someone *else*?" check that
        unique-field validation needs on update — e.g. confirming a new
        email / phone / username isn't used by a different record before
        saving. When ``exclude_id`` is ``None`` (the create case, no row
        to exclude yet) it behaves exactly like :meth:`exists`.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``. For this check the usual shape is one
                unique column, ``{"phone": "+5511..."}``.
            exclude_id (PrimaryKeyT | None): The primary key to exclude from the
                match (typically the row being updated). ``None`` excludes
                nothing.

        Returns:
            bool: ``True`` if a row other than ``exclude_id`` matches.
        """
        effective = filters if exclude_id is None else {**filters, "id__ne": exclude_id}
        return await self.exists(effective)

    async def first(
        self,
        filters: dict[str, Any] | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> ModelType | None:
        """Return the first matching row or ``None``.

        Convenience wrapper around :meth:`list` for cases that only
        need one row but want to control ordering.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            order_by: A SQLAlchemy column expression to order by.
                ``None`` keeps insertion order.
            ascending (bool): Whether to order ascending.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            ModelType | None: The first matching row, or ``None``.

        Raises:
            ValueError: When a ``with_`` path names a non-relationship.
        """
        query = select(self.model)
        if filters:
            query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        if with_:
            query = query.options(*self._relationship_options(with_))
        if order_by is not None:
            query = query.order_by(order_by if ascending else order_by.desc())
        query = query.limit(1)
        result = await self.session.execute(query)
        instance = result.unique().scalars().one_or_none()
        return instance

    async def list(
        self,
        filters: dict[str, Any] | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> list[ModelType]:
        """Return every record matching ``filters``.

        Returns ``[]`` (never raises) when nothing matches, in line
        with the SDK collection convention.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            order_by: A SQLAlchemy column expression (e.g.
                ``MyModel.name``). ``None`` keeps insertion order.
            ascending (bool): Whether to order ascending. Ignored
                when ``order_by`` is ``None``.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`. Uses ``selectinload``, so N related
                rows cost one extra query, not N.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters`` for ``OR`` / ``NOT`` logic (e.g.
                ``Q(a=1) | Q(b=2)``).

        Returns:
            list[ModelType]: The matching rows.

        Raises:
            ValueError: When a ``with_`` path names a non-relationship.
        """
        query = select(self.model)

        if filters:
            query = self._apply_filters(query, filters)

        query = self._apply_where(query, where)

        if with_:
            query = query.options(*self._relationship_options(with_))

        if order_by is not None:
            query = query.order_by(order_by if ascending else order_by.desc())

        result = await self.session.execute(query)
        return list(result.unique().scalars().all())

    async def search(
        self,
        term: str,
        *,
        fields: Sequence[ColumnRef],
        token_match: TokenMatchEnum = TokenMatchEnum.ALL,
        filters: dict[str, Any] | None = None,
        where: WhereClause | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: List[str] | None = None,
        limit: int | None = None,
    ) -> List[ModelType]:
        """Return rows whose ``fields`` contain the search term.

        The portable layer: same behavior on PostgreSQL and SQLite, no
        index or extension required. Each whitespace-separated token is
        matched case-insensitively against every listed column, and the
        user's own ``%`` / ``_`` are escaped so they match literally.

        Returns ``[]`` when nothing matches, per the SDK collection
        convention. A blank term applies no text filter, so the result
        is whatever ``filters`` / ``where`` alone select — an empty
        search box lists rather than hides.

        Args:
            term (str): The raw search term.
            fields (Sequence[ColumnRef]): Columns to search, by name or
                as mapped attributes (``UserModel.name``).
            token_match (TokenMatchEnum): Whether every token must match
                (default) or any single one is enough.
            filters (dict[str, Any] | None): Extra conditions ANDed with the search,
                column name to value, e.g. ``{"user_id": 1234, "is_active": True}``.
                A list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            where (WhereClause | None): A further condition ANDed in.
            order_by: A SQLAlchemy column expression. ``None`` keeps
                insertion order — this layer has no relevance score to
                order by; use :meth:`full_text_search` for that.
            ascending (bool): Order direction; ignored without
                ``order_by``.
            with_ (List[str] | None): Relationship paths to eager-load.
            limit (int | None): Cap on rows returned.

        Returns:
            List[ModelType]: The matching rows.

        Raises:
            ValidationException: When ``fields`` is empty or names a
                column the model does not have, a secret column, or one
                outside ``searchable_columns``.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        condition = like_search_condition(
            self.model,
            term,
            fields,
            token_match=token_match,
            searchable=self._searchable_columns,
        )
        return await self._run_search(
            condition,
            rank=None,
            filters=filters,
            where=where,
            order_by=order_by,
            ascending=ascending,
            with_=with_,
            limit=limit,
        )

    async def full_text_search(
        self,
        term: str,
        *,
        fields: Sequence[ColumnRef],
        language: TextSearchLanguageEnum = TextSearchLanguageEnum.PORTUGUESE,
        weights: Mapping[str, TextSearchWeightEnum] | None = None,
        token_match: TokenMatchEnum = TokenMatchEnum.ALL,
        filters: dict[str, Any] | None = None,
        where: WhereClause | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: List[str] | None = None,
        limit: int | None = None,
    ) -> List[ModelType]:
        """Return rows matching the term, ranked by relevance on PostgreSQL.

        Stems the term against ``language`` (so ``comprou`` finds
        ``comprar``), drops stop words, and accepts the syntax users
        already type in a search box — ``"exact phrase"`` and
        ``-excluded``. Results come back ordered by ``ts_rank``,
        strongest first.

        On a backend without full-text support this degrades to
        :meth:`search`: the right rows, unranked and unstemmed. Read
        :attr:`supports_full_text` when the caller needs to know which
        of the two it got.

        Args:
            term (str): The raw search term.
            fields (Sequence[ColumnRef]): Columns to search.
            language (TextSearchLanguageEnum): Stemming configuration.
            weights (Mapping[str, TextSearchWeightEnum] | None): Per-column
                weight for the score, keyed by column name; columns left
                out rank lowest. A term in a title outranking the same
                term in a body is this parameter.
            token_match (TokenMatchEnum): Used only on the fallback path;
                PostgreSQL already treats separate words as ``AND``.
            filters (dict[str, Any] | None): Extra conditions ANDed in, column name
                to value, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            where (WhereClause | None): A further condition ANDed in.
            order_by: An explicit ordering that **replaces** the
                relevance ranking. Leave it ``None`` to rank.
            ascending (bool): Direction for an explicit ``order_by``.
            with_ (List[str] | None): Relationship paths to eager-load.
            limit (int | None): Cap on rows returned.

        Returns:
            List[ModelType]: The matching rows, ranked where the backend
            can rank them.

        Raises:
            ValidationException: When ``fields`` is empty or names a
                column the model does not have, a secret column, or one
                outside ``searchable_columns``.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        condition = build_full_text_condition(
            self.model,
            term,
            fields,
            language=language,
            weights=weights,
            dialect=self.dialect,
            token_match=token_match,
            searchable=self._searchable_columns,
        )
        rank = (
            None
            if order_by is not None
            else full_text_rank(
                self.model,
                term,
                fields,
                language=language,
                weights=weights,
                dialect=self.dialect,
                searchable=self._searchable_columns,
            )
        )
        return await self._run_search(
            condition,
            rank=rank,
            filters=filters,
            where=where,
            order_by=order_by,
            ascending=ascending,
            with_=with_,
            limit=limit,
        )

    async def _run_search(
        self,
        condition: ColumnElement[bool] | None,
        *,
        rank: ColumnElement[Any] | None,
        filters: dict[str, Any] | None,
        where: WhereClause | None,
        order_by: Any | None,
        ascending: bool,
        with_: List[str] | None,
        limit: int | None,
    ) -> List[ModelType]:
        """Execute a search query built by :meth:`search` or its full-text peer.

        Shared so both entry points assemble the query the same way and
        only differ in the condition and the ordering they hand in.

        Args:
            condition (ColumnElement[bool] | None): The text condition,
                or ``None`` for a blank term (no text filter applied).
            rank (ColumnElement[Any] | None): Relevance expression to
                order by, descending. ``None`` leaves ordering to
                ``order_by``.
            filters (dict[str, Any] | None): Extra conditions ANDed in, column name
                to value, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            where (WhereClause | None): A further condition ANDed in.
            order_by: Explicit ordering, applied when ``rank`` is
                ``None``.
            ascending (bool): Direction for ``order_by``.
            with_ (List[str] | None): Relationship paths to eager-load.
            limit (int | None): Cap on rows returned.

        Returns:
            List[ModelType]: The matching rows.
        """
        query = select(self.model)
        if condition is not None:
            query = query.where(condition)
        if filters:
            query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        if with_:
            query = query.options(*self._relationship_options(with_))
        if rank is not None:
            query = query.order_by(rank.desc())
        elif order_by is not None:
            query = query.order_by(order_by if ascending else order_by.desc())
        if limit is not None:
            query = query.limit(limit)

        result = await self.session.execute(query)
        return list(result.unique().scalars().all())

    @staticmethod
    def _count_query(query: Select[Any]) -> Select[tuple[int]]:
        """Build the ``COUNT(*)`` statement that totals ``query``'s rows.

        The ``ORDER BY`` is dropped before ``query`` becomes the counted
        subquery: ordering cannot change how many rows a statement
        returns, and keeping it makes the database sort every matching
        row only to count them (SQLite plans a ``TEMP B-TREE`` for an
        unindexed column). Dropping it also sidesteps PostgreSQL's
        ``SELECT DISTINCT`` rule that every ``ORDER BY`` expression
        appear in the select list. A ``DISTINCT ON`` statement keeps one
        row per group with or without the ordering, so its count is
        unchanged too.

        The ordering stays when ``query`` carries a ``LIMIT``,
        ``OFFSET`` or ``FETCH``: ``FETCH ... WITH TIES`` returns a number
        of rows that depends on the order, and keeping the ordering in
        all three keeps the counted set exactly the one the caller
        built. SQLAlchemy exposes no public accessor for those clauses,
        hence the read of the ``Select`` private attributes.

        Args:
            query (Select[Any]): The filtered statement to count.

        Returns:
            Select[tuple[int]]: ``SELECT count(*) FROM (<query>)``.
        """
        if (
            query._limit_clause is None
            and query._offset_clause is None
            and query._fetch_clause is None
        ):
            query = query.order_by(None)
        return select(func.count()).select_from(query.subquery())

    async def paginate(
        self,
        filters: dict[str, Any] | None = None,
        order_by: str | None = None,
        page: int = 1,
        page_size: int = 20,
        ascending: bool = True,
        query: Select[Any] | None = None,
        where: WhereClause | None = None,
    ) -> OffsetPageDict[ModelType]:
        """Return a single page of records matching ``filters``.

        When ``order_by`` is ``None``, falls back to
        ``self.model.created_at.desc()``. The total count is computed
        from the same filtered (and possibly joined) query, so custom
        queries with joins still report a correct total.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            order_by (str | None): Column name to order by, or
                ``None`` to fall back to ``created_at desc``.
            page (int): The 1-indexed page number.
            page_size (int): The number of items per page.
            ascending (bool): Whether to order ascending. Ignored
                when ``order_by`` is ``None``.
            query (Select[Any] | None): A pre-built ``Select``; if
                ``None``, defaults to ``select(self.model)``.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``; applied to both the page and its count.

        Returns:
            OffsetPageDict[ModelType]: A mapping with keys ``items``, ``total``,
            ``page``, ``page_size``, ``pages`` — the same names
            :class:`BasePaginationSchema` declares, so the envelope maps
            across field by field.

        Raises:
            OrderByNotAllowedException: When ``order_by`` names something
                that is not a mapped column, or is outside
                ``orderable_columns``. It arrives from a query parameter,
                so a bad value answers 422 rather than crashing the
                request.
            ValidationException: When ``page`` or ``page_size`` is below 1.
                A negative ``OFFSET`` is a database error on Postgres, so
                the refusal happens before the query is built.
            PageSizeTooLargeException: When ``max_page_size`` is set and
                ``page_size`` exceeds it.
        """
        if page < 1:
            raise ValidationException(
                message="page must be at least 1",
                field="page",
                details={"page": page},
            )
        self._check_page_size(page_size)
        if query is None:
            query = select(self.model)

        if filters:
            query = self._apply_filters(query, filters)

        query = self._apply_where(query, where)
        count_query = self._count_query(query)

        if order_by is None:
            query = query.order_by(self._created_at_column.desc())
        else:
            column = self._resolve_order_column(order_by)
            query = query.order_by(column if ascending else column.desc())

        total_result = await self.session.execute(count_query)
        total = total_result.scalar() or 0

        offset = (page - 1) * page_size
        query = query.offset(offset).limit(page_size)

        result = await self.session.execute(query)
        items = list(result.unique().scalars().all())

        pages = (total + page_size - 1) // page_size

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
        }

    async def cursor_paginate(
        self,
        filters: dict[str, Any] | None = None,
        cursor: str | None = None,
        limit: int = 20,
        order_by: str = "created_at",
        ascending: bool = False,
        query: Select[Any] | None = None,
    ) -> CursorPageDict[ModelType]:
        """Return a single cursor-paginated page of records.

        Cursor pagination orders by ``(order_by, id)`` so the result
        is stable under concurrent inserts and scales without a
        ``COUNT(*)``. The cursor encodes the last row's
        ``(order_by_value, id)`` so the next page can continue
        precisely past it. The encoded value is JSON, so it comes back
        as a string for every non-JSON type; it is rehydrated into the
        column's Python type (``datetime``, ``date``, ``time``,
        ``UUID``, ``Decimal``, ``Enum``) before the comparison is built,
        which is what keeps the predicate valid on PostgreSQL.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            cursor (str | None): Opaque cursor from the previous page;
                ``None`` requests the first page.
            limit (int): Maximum items to return in this page.
            order_by (str): Column to sort by. Must be a mapped,
                ``NOT NULL`` column: the keyset comparison skips ``NULL``,
                so a nullable column is refused with
                ``OrderByNotAllowedException`` (``details["reason"]`` is
                ``"nullable"``). ``created_at`` and ``id`` qualify.
            ascending (bool): Whether to sort ascending. Defaults to
                ``False``.
            query (Select[Any] | None): A pre-built ``Select`` to
                paginate; if ``None``, defaults to
                ``select(self.model)``. Mirrors :meth:`paginate` so a
                hand-built query (joins, ``IS NULL`` predicates the
                filter dict can't express, etc.) can still be
                cursor-paginated. ``filters`` and the cursor/order
                clauses are applied on top of it.

        Returns:
            CursorPageDict[ModelType]: Mapping with ``items``, ``next_cursor``,
            ``has_more`` and ``limit``.

        Raises:
            OrderByNotAllowedException: When ``order_by`` is not a mapped
                column on the model, is outside ``orderable_columns``, or
                is nullable — it comes from a query parameter, so a bad
                value is a 422 and not a server error.
            PageSizeTooLargeException: When ``max_page_size`` is set and
                ``limit`` exceeds it.
            ValidationException: When ``limit`` is below 1, or when
                ``cursor`` is malformed — not
                base64 JSON, missing ``value`` / ``id``, or carrying a
                value that does not convert into the column's type. The
                cursor comes from the client, so this is a 422 with
                ``field="cursor"``, not a server error.
        """
        from tempest_fastapi_sdk.schemas.pagination import (
            decode_cursor,
            encode_cursor,
        )

        self._check_page_size(limit)
        column = self._resolve_cursor_order_column(order_by)

        if query is None:
            query = select(self.model)
        if filters:
            query = self._apply_filters(query, filters)

        if cursor is not None:
            try:
                payload = decode_cursor(cursor)
            except ValueError as exc:
                raise ValidationException(
                    message="Invalid cursor",
                    field="cursor",
                ) from exc
            if payload.get("value") is None or payload.get("id") is None:
                raise ValidationException(message="Invalid cursor", field="cursor")
            last_value = _coerce_cursor_value(column, payload["value"])
            last_id = _coerce_cursor_value(self._id_column, payload["id"])
            if ascending:
                query = query.where(
                    (column > last_value)
                    | ((column == last_value) & (self._id_column > last_id)),
                )
            else:
                query = query.where(
                    (column < last_value)
                    | ((column == last_value) & (self._id_column < last_id)),
                )

        primary = column if ascending else column.desc()
        secondary = self._id_column if ascending else self._id_column.desc()
        query = query.order_by(primary, secondary).limit(limit + 1)

        result = await self.session.execute(query)
        rows = list(result.unique().scalars().all())
        has_more = len(rows) > limit
        items = rows[:limit]

        next_cursor: str | None = None
        if has_more and items:
            last = items[-1]
            next_cursor = encode_cursor(
                {
                    "value": getattr(last, order_by),
                    "id": last.id,
                },
            )

        return {
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
            "limit": limit,
        }

    async def changes_since(
        self,
        since: datetime | None,
        *,
        filters: dict[str, Any] | None = None,
        cursor: str | None = None,
        limit: int = 50,
        order_by: str = "updated_at",
        include_deleted: bool = True,
        watermark_lag: timedelta = DEFAULT_SYNC_WATERMARK_LAG,
    ) -> ChangesPageDict[ModelType]:
        """Return the rows that changed since a high-water mark.

        The backbone of offline-first / delta sync: an offline client
        (mobile app, PWA) replays only what changed since its last
        successful pull instead of refetching the whole table. Rows are
        ordered ascending by ``order_by`` (oldest change first) and
        tie-broken by ``id``, so the client can advance its watermark
        monotonically and resume mid-stream with the returned cursor.

        Recommended watermark protocol:

        1. First sync: call with ``since=None`` (returns everything,
           cursor-paginated). Drain every page via ``next_cursor``.
        2. Persist the returned ``server_time`` (NOT the max
           ``updated_at`` of the items) as the next ``since``.
        3. Next sync: call with that ``since``. The filter is
           ``updated_at > since`` (strict), and ``server_time`` is
           captured *before* the query runs, so a write stamped after
           that instant surfaces on the following pull.

        ``server_time`` is set ``watermark_lag`` behind the instant the
        query started (:data:`DEFAULT_SYNC_WATERMARK_LAG`, five seconds).
        ``updated_at`` is stamped at flush time, not at commit, so a write
        that flushed before the pull and committed after it is older than
        the pull; with the mark at "now" no incremental pull would ever
        return it. Behind by the lag, the next pull re-reads the window and
        finds it, as long as its transaction lasted less than the lag. The
        same covers replicas whose clocks disagree by less than the lag.
        Rows changed inside the window therefore arrive twice: apply items
        idempotently (upsert by ``id``). ``timedelta(0)`` restores the
        mark at "now", and the loss with it.

        When the model mixes in
        :class:`tempest_fastapi_sdk.SoftDeleteMixin`, keep
        ``include_deleted=True`` (the default) so soft-deleted rows are
        returned as tombstones (``deleted_at`` set) and the client can
        mirror the deletion locally. A pull that filtered them out would
        leave deleted rows stranded on the device forever.

        Args:
            since (datetime | None): Only rows whose ``order_by`` column
                is strictly greater than this are returned. ``None``
                returns every row (initial full sync).
            filters (dict[str, Any] | None): Extra conditions applied on top, column
                name to value, e.g. ``{"user_id": 1234, "is_active": True}``. A list
                is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``. Typically the tenant/owner scope,
                ``{"user_id": user_id}``. Do NOT pass an owner-less filter set: this
                method never scopes by itself.
            cursor (str | None): Opaque cursor from the previous page;
                ``None`` requests the first page.
            limit (int): Maximum items per page. Defaults to ``50``.
            order_by (str): Timestamp column the watermark applies to.
                Defaults to ``"updated_at"``. Must exist on the model.
            include_deleted (bool): Whether to include soft-deleted
                rows (tombstones). Defaults to ``True``. Ignored when
                the model has no ``deleted_at`` column.
            watermark_lag (timedelta): How far behind the query start
                ``server_time`` is set. Defaults to
                :data:`DEFAULT_SYNC_WATERMARK_LAG`. Must not be negative.

        Returns:
            ChangesPageDict[ModelType]: The :meth:`cursor_paginate` mapping
            (``items`` / ``next_cursor`` / ``has_more`` / ``limit``)
            plus ``server_time`` (:class:`datetime`) — the instant the
            query started minus ``watermark_lag``, to be persisted as the
            next ``since``.

        Raises:
            OrderByNotAllowedException: When ``order_by`` is not a mapped
                column on the model, or is outside ``orderable_columns`` —
                declare the watermark column there when you declare the
                set.
            PageSizeTooLargeException: When ``max_page_size`` is set and
                ``limit`` exceeds it.
            ValidationException: When ``limit`` is below 1, or when
                ``cursor`` is malformed (422,
                ``field="cursor"``).
            ValueError: When ``watermark_lag`` is negative.
        """
        if watermark_lag < timedelta(0):
            raise ValueError(
                f"watermark_lag must not be negative, got {watermark_lag!r}",
            )
        server_time = utcnow() - watermark_lag

        combined: dict[str, Any] = dict(filters or {})
        if since is not None:
            combined[f"{order_by}__gt"] = since

        base_query: Select[Any] | None = None
        if not include_deleted and hasattr(self.model, "deleted_at"):
            base_query = select(self.model).where(
                self.model.deleted_at.is_(None),  # type: ignore[attr-defined]
            )

        page = await self.cursor_paginate(
            filters=combined,
            cursor=cursor,
            limit=limit,
            order_by=order_by,
            ascending=True,
            query=base_query,
        )
        return {**page, "server_time": server_time}

    async def add(self, model: ModelType) -> ModelType:
        """Insert ``model`` into the database.

        Args:
            model (ModelType): The instance to insert.

        Returns:
            ModelType: The same instance with the ``id``, the timestamp
            columns and every other database-generated value loaded.
            Values the flush already brought back are not re-read; only
            what is still unloaded costs a ``SELECT`` (see
            :meth:`_load_server_values`).

        Raises:
            ConflictException: On integrity violations (unique
                constraint, FK error, etc.).
        """
        self._prepare_insert(model)
        try:
            await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            self.session.add(model)
            await self._commit()
            await self._load_server_values([model])
            await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.add: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def add_all(self, models: List[ModelType]) -> List[ModelType]:
        """Insert several models in a single transaction.

        Args:
            models (list[ModelType]): The instances to insert.

        Returns:
            list[ModelType]: The same list, every instance with its
            database-generated values loaded. Instances the flush left
            complete cost no ``SELECT``; the rest are re-read together,
            one ``SELECT`` per mapped class and batch of keys, instead of
            one per row (see :meth:`_load_server_values`).

        Raises:
            ConflictException: On integrity violations.
        """
        for model in models:
            self._prepare_insert(model)
        try:
            for model in models:
                await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            self.session.add_all(models)
            await self._commit()
            await self._load_server_values(models)
            for model in models:
                await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return models
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.add_all: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.bulk_create_conflict_exception(
                message=self._bulk_create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def save_with_outbox(
        self,
        model: ModelType,
        event: BaseModel,
    ) -> ModelType:
        """Insert ``model`` and an outbox ``event`` in one transaction.

        This is the write half of the transactional outbox pattern: the
        business row and the event row commit together, so an event can
        never reference a row that was rolled back (and a committed row
        always has its event durably queued). A separate
        :class:`~tempest_fastapi_sdk.db.outbox.OutboxRelay` later
        publishes the event and marks it sent.

        Args:
            model (ModelType): The business instance to insert.
            event (BaseModel): The outbox row to insert alongside it —
                typically ``OutboxModel.new_event(topic, payload)``.

        Returns:
            ModelType: The ``model`` instance after ``refresh`` so its
            ``id`` and timestamp columns are populated.

        Raises:
            ConflictException: On integrity violations (the whole
                transaction — model and event — is rolled back).
        """
        self._prepare_insert(model)
        try:
            self.session.add(model)
            self.session.add(event)
            await self._commit()
            await self._load_server_values([model])
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.save_with_outbox: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    @staticmethod
    def snapshot(model: ModelType) -> dict[str, Any]:
        """Capture a model's column values for a later audit diff.

        Take this **before** mutating an instance, then pass it to
        :meth:`update_audited` so the audit entry can diff before/after.

        Args:
            model (ModelType): The instance to snapshot.

        Returns:
            dict[str, Any]: A JSON-able ``{column: value}`` snapshot.
        """
        return snapshot_model(cast(BaseModel, model))

    async def add_audited(
        self,
        model: ModelType,
        *,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        event: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> ModelType:
        """Insert ``model`` and a ``create`` audit row in one transaction.

        Requires the repository to be built with ``audit_model=...``. The
        business row and the audit row commit together, so the trail can
        never reference a row that was rolled back.

        Args:
            model (ModelType): The instance to insert.
            actor (str | None): Who performed the create (user id,
                e-mail, ``"system"``, ...).
            context (dict[str, Any] | None): Extra metadata (request id,
                reason, ...).
            event (str | None): Domain event name (``"consent.granted"``);
                needs :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                on the audit model.
            ip (str | None): Client IP; needs ``AuditRequestMixin``.
            user_agent (str | None): User agent; needs ``AuditRequestMixin``.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` from
                :meth:`~tempest_fastapi_sdk.db.audit.AuditRequestContext.from_request`;
                mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Returns:
            ModelType: The instance after ``refresh``.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When an origin value targets a column the audit
                model does not have (the transaction is rolled back).
            ConflictException: On integrity violations (the whole
                transaction is rolled back).
        """
        audit_model = self._require_snapshot_audit_model()
        self._prepare_insert(model)
        try:
            self.session.add(model)
            await self.session.flush()
            entry = audit_model.for_create(
                cast(BaseModel, model),
                actor=actor,
                context=context,
                event=event,
                ip=ip,
                user_agent=user_agent,
                request_context=request_context,
                actor_id=actor_id,
                columns=columns,
            )
            self.session.add(entry)
            await self._commit()
            await self._load_server_values([model])
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.add_audited: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.create_conflict_exception(
                message=self._create_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def update_audited(
        self,
        model: ModelType,
        before: dict[str, Any],
        *,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        event: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> ModelType:
        """Persist mutations on ``model`` and an ``update`` audit row.

        ``before`` is a snapshot taken with :meth:`snapshot` *before* the
        instance was mutated; the audit row stores the changed-field
        diff. The business update and the audit row commit together.

        Args:
            model (ModelType): The mutated, session-attached instance.
            before (dict[str, Any]): The pre-mutation snapshot.
            actor (str | None): Who performed the update.
            context (dict[str, Any] | None): Extra metadata.
            event (str | None): Domain event name (``"consent.granted"``);
                needs :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                on the audit model.
            ip (str | None): Client IP; needs ``AuditRequestMixin``.
            user_agent (str | None): User agent; needs ``AuditRequestMixin``.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` from
                :meth:`~tempest_fastapi_sdk.db.audit.AuditRequestContext.from_request`;
                mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Returns:
            ModelType: The instance after ``refresh``.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When an origin value targets a column the audit
                model does not have.
            ConflictException: On integrity violations.
        """
        audit_model = self._require_snapshot_audit_model()
        try:
            await self._check_instance_write(model)
            entry = audit_model.for_update(
                cast(BaseModel, model),
                before,
                actor=actor,
                context=context,
                event=event,
                ip=ip,
                user_agent=user_agent,
                request_context=request_context,
                actor_id=actor_id,
                columns=columns,
            )
            self.session.add(entry)
            await self._commit()
            await self.session.refresh(model)
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.update_audited: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.update_conflict_exception(
                message=self._update_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def delete_audited(
        self,
        model: ModelType,
        *,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        event: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> None:
        """Delete ``model`` and write a ``delete`` audit row in one tx.

        Snapshots the row before deleting it, so the trail keeps the
        final state of what was removed.

        Args:
            model (ModelType): The session-attached instance to delete.
            actor (str | None): Who performed the delete.
            context (dict[str, Any] | None): Extra metadata.
            event (str | None): Domain event name (``"consent.granted"``);
                needs :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                on the audit model.
            ip (str | None): Client IP; needs ``AuditRequestMixin``.
            user_agent (str | None): User agent; needs ``AuditRequestMixin``.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` from
                :meth:`~tempest_fastapi_sdk.db.audit.AuditRequestContext.from_request`;
                mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When an origin value targets a column the audit
                model does not have.
        """
        audit_model = self._require_snapshot_audit_model()
        try:
            await self._check_instance_write(model)
            entry = audit_model.for_delete(
                cast(BaseModel, model),
                actor=actor,
                context=context,
                event=event,
                ip=ip,
                user_agent=user_agent,
                request_context=request_context,
                actor_id=actor_id,
                columns=columns,
            )
            await self.session.delete(model)
            self.session.add(entry)
            await self._commit()
        except Exception:
            await self._rollback_after_failure()
            raise

    async def record_event(
        self,
        event: str,
        *,
        subject: ModelType | None = None,
        changes: dict[str, Any] | None = None,
        actor: str | None = None,
        context: dict[str, Any] | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
        request_context: AuditRequestContext | None = None,
        actor_id: UUID | None = None,
        columns: Mapping[str, Any] | None = None,
    ) -> BaseAuditLogModel:
        """Write an ``event`` audit row — a domain event with no mutation.

        For facts that change no row of this repository's model ("consent
        granted", "export requested", "login failed"). ``entity`` is this
        repository's model name; ``entity_id`` is ``subject``'s id, or
        ``""`` when the event concerns no single row. Commits like the
        other write methods — or only flushes inside an open
        :meth:`transaction` block / with ``autocommit=False``.

        Args:
            event (str): Domain event name (``"export.requested"``).
            subject (ModelType | None): The row the event concerns.
            changes (dict[str, Any] | None): Optional payload; stored as
                ``{}`` when ``None``.
            actor (str | None): Who triggered the event.
            context (dict[str, Any] | None): Extra metadata.
            ip (str | None): Client IP.
            user_agent (str | None): User agent.
            request_context (AuditRequestContext | None): ``ip`` and
                ``user_agent`` together; mutually exclusive with both.
            actor_id (UUID | None): The author's id, for an audit model
                that declares an ``actor_id`` column.
            columns (Mapping[str, Any] | None): Values for domain columns the
                audit subclass declares (``subject_id``, ``tenant_id``), each
                written to the column of the same name.

        Returns:
            BaseAuditLogModel: The persisted audit row.

        Raises:
            RuntimeError: When no ``audit_model`` was configured.
            ValueError: When the audit model lacks
                :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
                (the event name has nowhere to go), or another origin value
                targets a missing column.
        """
        audit_model = self._require_audit_model()
        entry = audit_model.for_event(
            event,
            entity=self.model.__name__,
            entity_id="" if subject is None else str(getattr(subject, "id", "")),
            changes=changes,
            actor=actor,
            context=context,
            ip=ip,
            user_agent=user_agent,
            request_context=request_context,
            actor_id=actor_id,
            columns=columns,
        )
        try:
            self.session.add(entry)
            await self._commit()
            return entry
        except Exception:
            await self._rollback_after_failure()
            raise

    async def update(self, model: ModelType) -> ModelType:
        """Persist mutations made on an attached ``model``.

        The instance must already be tracked by the session (e.g.
        returned by :meth:`get`) with its fields modified. This
        method only commits and refreshes.

        Args:
            model (ModelType): The mutated instance.

        Returns:
            ModelType: The same instance after ``refresh``.

        Raises:
            ConflictException: On integrity violations.
        """
        try:
            await self._check_instance_write(model)
            await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            await self._commit()
            await self.session.refresh(model)
            await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return model
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.update: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.update_conflict_exception(
                message=self._update_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

    async def update_many(self, models: List[ModelType]) -> List[ModelType]:
        """Commit several mutated instances in a single transaction.

        Args:
            models (list[ModelType]): The mutated instances.

        Returns:
            list[ModelType]: The same list.

        Raises:
            ConflictException: On integrity violations.
        """
        try:
            for model in models:
                await self._check_instance_write(model)
            for model in models:
                await self._emit_signal(RepositorySignalEnum.PRE_SAVE, model)
            await self._commit()
            for model in models:
                await self._emit_signal(RepositorySignalEnum.POST_SAVE, model)
            return models
        except IntegrityError as exc:
            await self._rollback_after_failure()
            logger.warning(
                "IntegrityError on %s.update_many: %s",
                self.model.__name__,
                describe_database_error(exc),
            )
            raise self.bulk_update_conflict_exception(
                message=self._bulk_update_conflict_message,
            ) from exc
        except Exception:
            await self._rollback_after_failure()
            raise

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
                ``update_columns`` or with ``"nothing"``; or when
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
            stmt = stmt.on_conflict_do_update(
                index_elements=conflict_columns,
                set_=update_set,
                where=self._upsert_conflict_where(),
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
                with ``id`` exists.
        """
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
        """
        try:
            query = delete(self.model)
            if filters:
                query = self._apply_filters(query, filters)
            query = self._apply_where(query, where)
            result = cast(CursorResult[Any], await self.session.execute(query))
            await self._commit()
            return result.rowcount or 0
        except Exception:
            await self._rollback_after_failure()
            raise

    async def delete_batch(self, ids: List[PrimaryKeyT]) -> int:
        """Delete several rows by primary key.

        Args:
            ids (list[PrimaryKeyT]): The primary keys to delete.

        Returns:
            int: The number of rows deleted.
        """
        try:
            query = delete(self.model).where(self._id_column.in_(ids))
            result = cast(CursorResult[Any], await self.session.execute(query))
            await self._commit()
            return result.rowcount or 0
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

    async def count(
        self,
        filters: dict[str, Any] | None = None,
        where: WhereClause | None = None,
    ) -> int:
        """Count the rows matching ``filters``.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            int: The matching row count.
        """
        query = select(func.count()).select_from(self.model)
        if filters:
            query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        result = await self.session.execute(query)
        return result.scalar() or 0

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
