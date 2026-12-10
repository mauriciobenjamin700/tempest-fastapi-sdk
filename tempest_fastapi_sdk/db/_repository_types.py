"""Type parameters, aliases and constants of the generic repository.

:class:`~tempest_fastapi_sdk.db.repository.BaseRepository` inherits this
unchanged; the split only keeps :mod:`tempest_fastapi_sdk.db.repository`
under the repository's file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import (
    Any,
    ClassVar,
    Protocol,
    TypeAlias,
)
from uuid import UUID

from sqlalchemy.orm import (
    Mapper,
)
from sqlalchemy.sql.base import ReadOnlyColumnCollection
from typing_extensions import TypeVar

from tempest_fastapi_sdk.db._coercion import coerce_to_column
from tempest_fastapi_sdk.exceptions.validation import (
    ValidationException,
)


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

    :func:`~tempest_fastapi_sdk.schemas.encode_cursor` serializes through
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
