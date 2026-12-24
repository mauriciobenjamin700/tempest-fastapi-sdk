"""Base SQLAlchemy ORM model and composable column mixins."""

import enum
from datetime import datetime
from typing import Any, ClassVar
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Integer, MetaData, Uuid, func
from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    declared_attr,
    mapped_column,
)
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import NamedFromClause

from tempest_fastapi_sdk.db.datetime_type import NaiveUtcDateTime, UtcDateTime
from tempest_fastapi_sdk.db.enums import TempestEnum
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.dict import modify_dict
from tempest_fastapi_sdk.utils.naming import to_snake_case

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
"""Alembic-friendly naming convention applied to every constraint.

Constraint names become deterministic across machines and DB engines,
so ``alembic revision --autogenerate`` only emits real schema diffs
instead of churn from auto-generated identifiers.

Composite unique constraints, indexes and foreign keys are named after
**every** column, joined with ``_``: ``UniqueConstraint("title",
"release_year")`` on ``books`` is ``uq_books_title_release_year``. The
``column_0_N_*`` tokens SQLAlchemy expands render a one-column
constraint exactly like the ``column_0_*`` tokens did, so a
single-column name (``uq_books_title``, ``ix_books_title``) is the same
as before by construction.

Until the composite fix the templates read only the first column
(:data:`~tempest_fastapi_sdk.db.naming.LEGACY_NAMING_CONVENTION`), so
``UniqueConstraint("title")`` and ``UniqueConstraint("title",
"release_year")`` were both ``uq_books_title``: PostgreSQL refuses the
second with ``relation "uq_books_title" already exists`` while SQLite
accepts both. A database created under that convention holds the old
names for its composite constraints;
:func:`~tempest_fastapi_sdk.db.naming.legacy_constraint_renames` lists
them and writes the ``RENAME`` statements.

A name longer than the dialect's identifier limit (63 characters on
PostgreSQL) is shortened by SQLAlchemy when it emits the DDL: the first
55 characters, ``_``, and the last four hex digits of the full name's
MD5 — the same on every run. SQLite has no limit and keeps the full
name. Joining with ``_`` leaves one ambiguity the convention cannot
remove: columns ``("a_b", "c")`` and ``("a", "b_c")`` render the same
name, and such a pair needs an explicit ``name=``.
"""


def _naive_utcnow() -> datetime:
    """Return the current UTC instant as a timezone-naive ``datetime``.

    Used as the Python-side ``default`` / ``onupdate`` for
    :class:`NaiveTimestampMixin` so the instance attribute is already naive
    right after ``session.flush()``, matching what a subsequent ``SELECT``
    returns from a ``TIMESTAMP WITHOUT TIME ZONE`` column.

    Returns:
        datetime: Current UTC time with ``tzinfo=None``.
    """
    return utcnow().replace(tzinfo=None)


class _NaiveUtcNow(FunctionElement[datetime]):
    """Server-side "now, in UTC, without timezone" for naive timestamp DDL.

    ``NOW()`` on a ``TIMESTAMP WITHOUT TIME ZONE`` column in PostgreSQL
    stores the wall clock of the **session** ``TimeZone``, so a server
    outside UTC would write local time into a column whose convention is
    UTC. This construct compiles to ``timezone('utc', now())`` on
    PostgreSQL and to ``CURRENT_TIMESTAMP`` elsewhere (UTC on SQLite).
    """

    inherit_cache = True


@compiles(_NaiveUtcNow)
def _compile_naive_utc_now(
    element: _NaiveUtcNow, compiler: SQLCompiler, **kw: object
) -> str:
    """Compile :class:`_NaiveUtcNow` for dialects without a special form.

    Args:
        element (_NaiveUtcNow): The construct being compiled.
        compiler (SQLCompiler): The active SQL compiler.
        **kw (object): Compiler keyword arguments, unused.

    Returns:
        str: ``CURRENT_TIMESTAMP``.
    """
    return "CURRENT_TIMESTAMP"


@compiles(_NaiveUtcNow, "postgresql")
def _compile_naive_utc_now_postgresql(
    element: _NaiveUtcNow, compiler: SQLCompiler, **kw: object
) -> str:
    """Compile :class:`_NaiveUtcNow` for PostgreSQL.

    Args:
        element (_NaiveUtcNow): The construct being compiled.
        compiler (SQLCompiler): The active SQL compiler.
        **kw (object): Compiler keyword arguments, unused.

    Returns:
        str: ``timezone('utc', now())``, the current UTC wall clock
        regardless of the session ``TimeZone``.
    """
    return "timezone('utc', now())"


class UUIDPrimaryKeyMixin:
    """Declarative mixin providing a portable UUID v4 primary key ``id``.

    Uses :class:`sqlalchemy.Uuid` so the same Python type works across
    PostgreSQL, MySQL, SQLite and MSSQL.

    Attributes:
        id (UUID): Primary key, generated as UUID v4 by default.
    """

    id: Mapped[UUID] = mapped_column(
        Uuid(),
        primary_key=True,
        default=uuid4,
        doc="Primary key. UUID v4 generated by default.",
    )


class IntegerPrimaryKeyMixin:
    """Declarative mixin providing an auto-incrementing integer primary key ``id``.

    Intended for services adopting the SDK on top of an existing schema
    whose tables use ``INTEGER`` / ``SERIAL`` primary keys. Emits
    ``SERIAL`` on PostgreSQL and ``INTEGER`` (ROWID autoincrement) on
    SQLite.

    Attributes:
        id (int): Auto-incrementing integer primary key.
    """

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        doc="Primary key. Auto-incrementing integer.",
    )


class ActiveFlagMixin:
    """Declarative mixin providing the canonical ``is_active`` boolean flag.

    Kept separate from :class:`~tempest_fastapi_sdk.db.mixins.SoftDeleteMixin`
    (which adds an opt-in ``deleted_at`` timestamp column alongside
    ``is_active``) so existing tables that either omit ``is_active`` or
    define it with their own semantics and default can compose only the
    columns they actually have.

    Attributes:
        is_active (bool): Whether the record is active. Defaults to ``True``.
    """

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        doc="Soft-delete flag. True means the record is active.",
    )


class TimestampMixin:
    """Declarative mixin providing timezone-aware UTC ``created_at`` / ``updated_at``.

    Uses :class:`~tempest_fastapi_sdk.db.datetime_type.UtcDateTime`
    (``TIMESTAMP WITH TIME ZONE``) so both PostgreSQL and SQLite bind and
    return aware UTC datetimes. For existing databases whose convention is
    ``TIMESTAMP WITHOUT TIME ZONE``, compose :class:`NaiveTimestampMixin`
    instead.

    Attributes:
        created_at (datetime): Creation timestamp populated on flush and
            backed by ``server_default=NOW()``.
        updated_at (datetime): Last-update timestamp refreshed on every
            ORM ``UPDATE`` and backed by ``server_default=NOW()``.
    """

    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        nullable=False,
        default=utcnow,
        server_default=func.now(),
        doc=(
            "Creation timestamp. Populated by Python on flush "
            "(``default=utcnow``) so the instance attribute is set "
            "immediately after ``session.flush()`` without needing "
            "a refresh. ``server_default=NOW()`` is kept as the DDL "
            "fallback for raw SQL inserts and migrations."
        ),
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
        doc=(
            "Last-update timestamp. Refreshed by Python on every "
            "ORM-issued UPDATE (``onupdate=utcnow``) so the instance "
            "stays in sync without a refresh round-trip."
        ),
    )


class NaiveTimestampMixin:
    """Declarative mixin providing timezone-naive UTC ``created_at`` / ``updated_at``.

    Sibling of :class:`TimestampMixin` for existing databases storing UTC
    timestamps in ``TIMESTAMP WITHOUT TIME ZONE`` columns. Exposed as a
    static declarative mixin class (rather than a dynamic class factory)
    so SQLAlchemy Declarative, ``mypy --strict``, Pyright and Pylance
    resolve ``created_at`` and ``updated_at`` statically without plugins.

    Uses :class:`~tempest_fastapi_sdk.db.datetime_type.NaiveUtcDateTime`,
    which accepts naive or aware UTC values, strips UTC ``tzinfo`` on bind,
    refuses non-UTC offsets with ``ValueError``, and always reads back
    naive ``datetime`` values.

    Attributes:
        created_at (datetime): Naive UTC creation timestamp populated on
            flush and backed by a server default of the current UTC time.
        updated_at (datetime): Naive UTC last-update timestamp refreshed
            on every ORM ``UPDATE`` and backed by a server default of
            the current UTC time.
    """

    created_at: Mapped[datetime] = mapped_column(
        NaiveUtcDateTime,
        nullable=False,
        default=_naive_utcnow,
        server_default=_NaiveUtcNow(),
        doc=(
            "Naive UTC creation timestamp. Populated by Python on flush "
            "as a timezone-naive UTC datetime, with the current UTC time as "
            "the DDL fallback."
        ),
    )
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUtcDateTime,
        nullable=False,
        default=_naive_utcnow,
        onupdate=_naive_utcnow,
        server_default=_NaiveUtcNow(),
        doc=(
            "Naive UTC last-update timestamp. Refreshed by Python on every "
            "ORM-issued UPDATE as a timezone-naive UTC datetime."
        ),
    )


class BaseModel(
    UUIDPrimaryKeyMixin,
    ActiveFlagMixin,
    TimestampMixin,
    AsyncAttrs,
    DeclarativeBase,
):
    """Abstract base for every SQLAlchemy model in the application.

    Composes :class:`UUIDPrimaryKeyMixin`, :class:`ActiveFlagMixin` and
    :class:`TimestampMixin` over :class:`~sqlalchemy.ext.asyncio.AsyncAttrs`
    and :class:`~sqlalchemy.orm.DeclarativeBase`, giving every concrete
    model the four canonical columns: ``id`` (UUID primary key, cross-DB
    portable), ``is_active`` (soft-delete flag), ``created_at`` and
    ``updated_at`` (timezone-aware timestamps managed by the database).

    Services adopting the SDK onto an existing schema with integer keys,
    naive UTC timestamps or without ``is_active`` can compose
    :class:`IntegerPrimaryKeyMixin`, :class:`NaiveTimestampMixin`,
    :class:`TimestampMixin`, :class:`UUIDPrimaryKeyMixin` and
    :class:`ActiveFlagMixin` directly on their own ``DeclarativeBase``.

    The class is marked ``__abstract__`` so SQLAlchemy will not try to
    map it directly. Concrete subclasses get an auto-generated
    ``__tablename__`` from their class name (e.g. ``UserModel`` →
    ``user``, ``OrderItemModel`` → ``order_item``); the ``Model``
    suffix is stripped and the remainder is snake-cased. Explicit
    ``__tablename__`` declarations still win when set.

    Equality and hashing use ``(type, id)`` so the same row loaded
    across different sessions compares equal — useful in tests and
    sets. Unflushed instances (``id is None``) fall back to Python
    identity.

    Attributes:
        metadata (MetaData): Configured with :data:`NAMING_CONVENTION`
            so Alembic generates deterministic constraint names.
        id (UUID): Primary key. Generated as UUID v4. Uses
            ``sqlalchemy.Uuid`` so the same Python type works against
            PostgreSQL, MySQL, SQLite and MSSQL.
        is_active (bool): Whether the record is active. Defaults
            to ``True``.
        created_at (datetime): Creation timestamp populated by the
            database on insert.
        updated_at (datetime): Last-update timestamp refreshed by
            the database on every update.
    """

    __abstract__ = True

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    __audit_redact__: ClassVar[frozenset[str]] = frozenset()
    """Columns the audit trail records as changed but never by value.

    Read by :class:`~tempest_fastapi_sdk.db.audit.BaseAuditLogModel`'s
    ``for_create`` / ``for_update`` / ``for_delete``, which write
    :data:`~tempest_fastapi_sdk.db.audit.AUDIT_REDACTED` in place of the
    value — for a credential like ``totp_secret`` or a push subscription's
    ``auth``. ``hashed_password`` is always redacted, declared or not. A
    name that is not a mapped column raises ``ValueError`` at the first
    audited write, and at ``AdminModel`` construction when the admin
    declares ``audit_model=``.
    """

    __secret_columns__: ClassVar[frozenset[str]] = frozenset()
    """Columns that hold a credential and that no read surface may print.

    The SDK's own models declare theirs — ``MFAMixin`` the TOTP seed,
    the push subscription and device-token models the push endpoint and
    keys, the refresh-token and recovery-code models their digests — and
    a project model may declare its own. Declarations are merged along
    the MRO by :meth:`get_secret_columns`, so a mixin's set survives the
    order the bases are listed in.

    The admin panel treats every name here like ``hashed_password``:
    hidden from the list, the detail view, the export, the sortable
    headers, the inline tables, the edit form and the audit timeline.
    The audit trail redacts them as if they were in ``__audit_redact__``.
    """

    __readonly_columns__: ClassVar[frozenset[str]] = frozenset()
    """Columns only the application's code writes, such as a counter.

    The admin panel shows them and takes no value for them, on the create
    form, the edit form, the bulk edit, the inline tables, the import and
    the audit restore, as if every ``AdminModel`` of the model listed them
    in ``readonly_fields``. A form holds the value it was opened with, so
    saving a counter through one undoes what happened meanwhile. Merged
    along the MRO by :meth:`get_readonly_columns`.

    A row whose ``NOT NULL`` column without a default is named here cannot
    be created through the panel: the form has no input for it. Register
    such a model with ``AdminModel(..., can_create=False)``.
    """

    type_annotation_map: ClassVar[dict[Any, Any]] = {
        enum.Enum: TempestEnum(),
    }
    """Default SQL type for every ``Mapped[SomeEnum]`` annotation.

    Routes enum columns through :class:`~tempest_fastapi_sdk.db.enums.TempestEnum`
    so they store the member **value**, gain a ``CHECK`` constraint on
    backends without a native enum type, and get a collision-free type
    name on PostgreSQL — see that class for why each default differs from
    SQLAlchemy's.

    A model that needs SQLAlchemy's stock behavior for one column can
    still declare it explicitly with ``mapped_column(sqlalchemy.Enum(...))``;
    an explicit type always wins over the annotation map.
    """

    @declared_attr.directive
    def __tablename__(cls) -> str:  # noqa: N805
        """Derive the table name from the class name.

        Strips a trailing ``Model`` suffix and snake-cases the result.
        Concrete subclasses can still set ``__tablename__`` explicitly
        to override this default.

        Returns:
            str: The table name.
        """
        name = cls.__name__.removesuffix("Model")
        return to_snake_case(name) if name else to_snake_case(cls.__name__)

    @classmethod
    def get_table_name(cls) -> str:
        """Return the name of the table this model is mapped to.

        Reads the mapped table, not ``__tablename__``: that is a
        declarative directive the mapper resolves, absent on a model
        declared with ``__table__ = Table(...)``, and typed by
        type-checkers as the directive rather than as ``str``. The mapped
        table's name is the value the database sees in every case — the
        name derived from the class, an explicit ``__tablename__``, or an
        explicit ``__table__``. Under single-table inheritance a subclass
        answers its parent's table, which is where its rows live.

        A classmethod rather than a property, because the common use is on
        the class (a dict key, the admin registry, a test), and chaining
        ``@classmethod`` with ``@property`` was removed in Python 3.13.

        Example:

            >>> from tempest_fastapi_sdk import BaseModel
            >>> class OrderItemModel(BaseModel):
            ...     pass
            >>> OrderItemModel.get_table_name()
            'order_item'

        Returns:
            str: The table name.

        Raises:
            sqlalchemy.exc.NoInspectionAvailable: When called on an
                abstract model, which is not mapped at all.
            TypeError: When the model is mapped onto an unnamed
                selectable (a join or a subquery) rather than a table.
        """
        table = inspect(cls).local_table
        if not isinstance(table, NamedFromClause):
            raise TypeError(
                f"{cls.__name__} is mapped onto {type(table).__name__}, which "
                "has no table name",
            )
        return table.name

    @classmethod
    def get_secret_columns(cls) -> frozenset[str]:
        """Return every ``__secret_columns__`` name declared along the MRO.

        A plain class attribute lookup would return only the first
        declaration found, so ``class User(BaseUserModel, MFAMixin)`` would
        read ``BaseModel``'s empty set before reaching the mixin's. Walking
        the MRO and merging each class's own declaration makes the answer
        independent of the base order.

        Example:

            >>> from tempest_fastapi_sdk.db import BaseUserModel, MFAMixin
            >>> class AgentModel(BaseUserModel, MFAMixin):
            ...     pass
            >>> sorted(AgentModel.get_secret_columns())
            ['totp_secret']

        Returns:
            frozenset[str]: The declared secret column names.
        """
        return cls._merge_declared("__secret_columns__")

    @classmethod
    def get_readonly_columns(cls) -> frozenset[str]:
        """Return every ``__readonly_columns__`` name declared along the MRO.

        Merged like :meth:`get_secret_columns`, so a subclass that declares
        its own does not drop its base's.

        Returns:
            frozenset[str]: The columns no form may write.
        """
        return cls._merge_declared("__readonly_columns__")

    @classmethod
    def _merge_declared(cls, attribute: str) -> frozenset[str]:
        """Join what each class of the MRO declares under ``attribute``.

        Args:
            attribute (str): Name of a ``frozenset[str]`` class attribute.

        Returns:
            frozenset[str]: Every declared name.
        """
        names: set[str] = set()
        for klass in cls.__mro__:
            names.update(klass.__dict__.get(attribute, ()))
        return frozenset(names)

    def __repr__(self) -> str:
        """Render the row as ``ClassName(col=value, ...)``.

        Useful in tests and REPL exploration. Iterates over the
        mapper column attributes so it works for every subclass
        without overrides.

        Returns:
            str: A debug representation of the row.
        """
        cls = self.__class__
        column_attrs = inspect(cls).mapper.column_attrs
        columns = {attr.key: getattr(self, attr.key) for attr in column_attrs}
        columns_str = ", ".join(f"{key}={value!r}" for key, value in columns.items())
        return f"{cls.__name__}({columns_str})"

    def __eq__(self, other: object) -> bool:
        """Compare two rows by ``(type, id)``.

        Two instances of the same model class are equal when their
        primary keys match. Unflushed instances (``id is None``) fall
        back to Python identity to avoid collapsing distinct
        in-memory objects into a single bucket.

        Args:
            other (object): The right-hand operand.

        Returns:
            bool: ``True`` if both sides represent the same row.
        """
        if not isinstance(other, self.__class__):
            return NotImplemented
        if self.id is None or other.id is None:
            return self is other  # type: ignore[unreachable]
        return bool(self.id == other.id)

    def __hash__(self) -> int:
        """Return a hash compatible with :meth:`__eq__`.

        Hashes flushed rows by ``(class name, id)`` so equal rows
        share a bucket. Unflushed rows fall back to ``id(self)`` so
        distinct in-memory objects don't collide in sets/dicts
        before they have a primary key.

        Returns:
            int: The hash value.
        """
        if self.id is None:
            return object.__hash__(self)  # type: ignore[unreachable]
        return hash((type(self).__name__, self.id))

    def to_dict(
        self,
        exclude: list[str] | None = None,
        include: dict[str, Any] | None = None,
        remove_none: bool = False,
    ) -> dict[str, Any]:
        """Serialize the row to a plain ``dict``.

        Args:
            exclude (list[str] | None): Column names to drop from
                the output.
            include (dict[str, Any] | None): Extra entries to merge
                into the output.
            remove_none (bool): Whether to strip keys whose value
                is ``None``.

        Returns:
            dict[str, Any]: The serialized representation.
        """
        column_attrs = inspect(self.__class__).mapper.column_attrs
        data: dict[str, Any] = {
            attr.key: getattr(self, attr.key) for attr in column_attrs
        }
        if remove_none:
            data = {key: value for key, value in data.items() if value is not None}
        return modify_dict(data, exclude=exclude, include=include)

    def update_from_dict(
        self,
        data: dict[str, Any],
        allowed_fields: set[str] | None = None,
    ) -> None:
        """Bulk-assign attributes from a dict.

        Unknown keys are silently ignored — only mapped columns of
        ``self.__class__`` are eligible. When ``allowed_fields`` is
        provided, only the intersection with model columns is
        applied; this is the recommended way to consume external
        payloads (e.g. PATCH bodies) so callers can't write to
        sensitive columns like ``id`` or ``role`` by mistake.

        Args:
            data (dict[str, Any]): The payload (typically
                ``schema.to_dict()``).
            allowed_fields (set[str] | None): Whitelist of column
                names; only these keys are applied. ``None`` accepts
                every mapped column (use only for trusted payloads).
        """
        columns = {c.key for c in inspect(self.__class__).mapper.column_attrs}
        keys = (allowed_fields & columns) if allowed_fields is not None else columns
        for key, value in data.items():
            if key in keys:
                setattr(self, key, value)


__all__: list[str] = [
    "NAMING_CONVENTION",
    "ActiveFlagMixin",
    "BaseModel",
    "IntegerPrimaryKeyMixin",
    "NaiveTimestampMixin",
    "TimestampMixin",
    "UUIDPrimaryKeyMixin",
    "to_snake_case",
]
