"""Django-style ``F`` and ``Q`` expression wrappers for SQLAlchemy.

SQLAlchemy already exposes column expressions and ``and_`` / ``or_`` /
``not_``; these wrappers give the terser, string-column-name ergonomics
Django users reach for, and plug straight into
:class:`~tempest_fastapi_sdk.db.repository.BaseRepository`:

* **``F``** references a column *by name* and builds arithmetic against
  it, so an atomic in-database update avoids the read-modify-write race:

  ```python
  # stock = stock - 1, computed in the database, no lost update
  await repository.bulk_update({"id": product_id}, {"stock": F("stock") - 1})
  ```

* **``Q``** captures the repository's dict-filter conventions (``name``
  ILIKE, ``field__gte`` comparisons, iterable ``IN``, …) as an object you
  combine with ``&`` / ``|`` / ``~`` for real ``OR`` / ``NOT`` trees:

  ```python
  rows = await repository.list(
      where=Q(status="open") | Q(priority__gte=5),
  )
  ```

Both resolve lazily against the repository's model, so the same wrapper
works for any model the repository is bound to.
"""

from __future__ import annotations

import operator
import warnings
from collections.abc import Callable, Iterable, Mapping
from datetime import date
from typing import Any, cast

from sqlalchemy import SQLColumnExpression, and_, func, not_, or_
from sqlalchemy.orm import QueryableAttribute
from sqlalchemy.sql.elements import ColumnElement

from tempest_fastapi_sdk.db._coercion import coerce_to_column
from tempest_fastapi_sdk.exceptions.validation import (
    InvalidFilterValueException,
    UnknownFilterKeyException,
)

#: Suffix-to-operator map for ``<column>__<op>`` comparison filters.
COMPARISON_OPS: dict[str, Callable[[Any, Any], Any]] = {
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
    "ne": operator.ne,
}

#: Every ``<column>__<op>`` suffix the filter engine understands. A suffix
#: outside this set raises :class:`UnknownFilterKeyException` instead of
#: being dropped.
FILTER_OPERATORS: frozenset[str] = frozenset(
    {
        *COMPARISON_OPS,
        "in",
        "notin",
        "not_in",
        "between",
        "iexact",
        "like",
        "ilike",
        "isnull",
        "contains",
        "icontains",
        "startswith",
        "endswith",
    },
)


class DroppedFilterWarning(UserWarning):
    """Warns that a filter key was ignored instead of applied.

    Raised when a ``None`` reaches an operator that cannot express it —
    ``{"price__gt": None}``, ``{"id__in": None}`` — so the condition is
    dropped and the query answers with **more** rows than the caller
    asked for. That silent widening is the shape the old ``None``
    handling had everywhere, and it is expensive precisely because the
    result still looks plausible.

    Silence it per-project when a dict is deliberately built with
    optional keys::

        import warnings

        from tempest_fastapi_sdk.db import DroppedFilterWarning

        warnings.filterwarnings("ignore", category=DroppedFilterWarning)
    """


def escape_like(value: str) -> str:
    """Escape LIKE/ILIKE wildcards so user input is treated literally.

    Backslash is escaped first to avoid double-escaping the others.

    Args:
        value (str): The raw user-supplied search term.

    Returns:
        str: The same string with ``\\``, ``%`` and ``_`` escaped.
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _as_membership(value: Any) -> list[Any] | None:
    """Materialize a membership collection to a list, or ``None`` for a scalar.

    A membership collection is any iterable that is not a string, bytes-like
    object or mapping — ``list``, ``tuple``, ``set``, ``frozenset``, ``range``,
    ``dict`` views and one-shot generators all qualify. Materializing to a list
    consumes a one-shot iterator exactly once and hands SQLAlchemy's ``in_`` a
    concrete, re-iterable sequence (a bare generator would be exhausted by the
    count/page double-use). ``str`` / ``bytes`` / ``Mapping`` are treated as
    scalars, so a plain string value never degrades into a character ``IN``.

    Args:
        value (Any): The candidate filter value.

    Returns:
        list[Any] | None: The materialized members, or ``None`` when ``value``
            is a scalar to be matched by equality.
    """
    if isinstance(value, (str, bytes, bytearray, Mapping)):
        return None
    if isinstance(value, Iterable):
        return list(value)
    return None


def resolve_filter_key(model: type[Any], field: str) -> tuple[Any, str | None]:
    """Split a ``filters`` key into its model attribute and operator.

    ``"user_id"`` resolves to ``(Model.user_id, None)`` and
    ``"user_id__gte"`` to ``(Model.user_id, "gte")``. The attribute must be
    SQL-expressible: a mapped column, a relationship, a
    ``column_property`` or the class-level expression of a
    ``hybrid_property``. A plain Python attribute — a method, a
    ``@property``, a class constant — does not qualify, because comparing
    it to a value has no SQL reading.

    This is the check :func:`build_filter_condition` runs on every key, so
    configuration that carries filter keys (an admin ``Lens``, say) can
    run it once at startup instead of on the first request.

    Args:
        model (type[Any]): The model class the key belongs to.
        field (str): The filter key, optionally ``<column>__<op>``.

    Returns:
        tuple[Any, str | None]: The resolved attribute and the operator
            suffix, or ``None`` as the suffix for a bare column.

    Raises:
        UnknownFilterKeyException: When the column part names no
            SQL-expressible attribute of ``model``, or the suffix is not in
            :data:`FILTER_OPERATORS`. ``filter_key`` is the full key.
    """
    base, op = field, None
    if "__" in field:
        base, _, op = field.rpartition("__")
        if op not in FILTER_OPERATORS:
            raise UnknownFilterKeyException(field)
    attribute = getattr(model, base, None)
    if not isinstance(attribute, (QueryableAttribute, ColumnElement)):
        raise UnknownFilterKeyException(field)
    return attribute, op


def _typed(column: Any, value: Any, field: str) -> Any:
    """Convert one filter value into the column's Python type.

    A value that crossed the query string arrives as ``str``. SQLite
    compares it against an ``INTEGER`` column without complaint and
    matches nothing, so ``{"price": "abc"}`` answered ``[]``; asyncpg
    types the bind parameter and PostgreSQL refused even ``{"price":
    "30"}`` with ``operator does not exist: integer = character
    varying``, which reached the client as a 500 (#944). Converting here,
    before any statement is built, gives both backends the same rows and
    turns a value that does not convert into a 422.

    Args:
        column (Any): The resolved model column.
        value (Any): One comparison value (a single member of an ``in``
            list, one bound of a ``between`` pair).
        field (str): The full ``filters`` key, suffix included.

    Returns:
        Any: The value in the column's Python type, or unchanged when no
        conversion applies (see
        :func:`~tempest_fastapi_sdk.db._coercion.coerce_to_column`).

    Raises:
        InvalidFilterValueException: When a string does not spell a value
            of the column's type.
    """
    try:
        return coerce_to_column(column, value)
    except ValueError as exc:
        raise InvalidFilterValueException(field, value) from exc


def _suffix_condition(column: Any, op: str, value: Any, field: str) -> Any:
    """Build the clause for a ``<column>__<op>`` suffix (non-``isnull``).

    Kept explicit — a plain ``if`` per operator, no operator-name magic —
    so the supported set is greppable and typed. The recognized operators:

    * ``gt`` / ``gte`` / ``lt`` / ``lte`` / ``ne`` — comparisons (from
      :data:`COMPARISON_OPS`).
    * ``in`` / ``notin`` / ``not_in`` — membership. ``not_in`` is a
      readability alias for ``notin``. A non-string iterable is
      materialized once and used as is; a bare scalar is wrapped in a
      one-item list, so ``{"status__in": "open"}`` becomes ``IN ('open')``
      and the condition still narrows the ``WHERE``.
    * ``between`` — ``col BETWEEN lo AND hi``. The value must be an ordered
      two-item ``list`` / ``tuple`` ``(lo, hi)``; anything else is refused. A
      ``set`` is rejected because its order is undefined.
    * ``iexact`` — case-insensitive equality, ``lower(col) == lower(value)``.
    * ``like`` / ``ilike`` — raw ``LIKE`` / ``ILIKE`` with the caller's own
      ``%`` / ``_`` wildcards, **not** escaped. Use these when you want to
      control the pattern yourself; prefer ``contains`` / ``startswith`` /
      ``endswith`` for escaped user input. ``ilike`` is always
      case-insensitive; plain ``like`` case-sensitivity is backend-defined
      (SQLite folds ASCII case, PostgreSQL does not) — reach for ``ilike``
      or ``iexact`` when you need portable case handling.
    * ``contains`` / ``icontains`` / ``startswith`` / ``endswith`` —
      case-insensitive ``ILIKE`` with the value escaped as a literal substring
      / prefix / suffix.

    Args:
        column (Any): The resolved model column.
        op (str): The suffix operator (``gt``/``in``/``between``/…).
        value (Any): The comparison value.
        field (str): The full ``filters`` key, suffix included, used to name
            the refused value in :class:`InvalidFilterValueException`.

    Returns:
        Any: The SQLAlchemy clause, or ``None`` for an unknown operator.

    Raises:
        InvalidFilterValueException: When the value does not have the shape
            the operator requires (``between`` without a two-item pair), or
            a string does not convert into the column's Python type.
    """
    op_func = COMPARISON_OPS.get(op)
    if op_func is not None:
        return op_func(column, _typed(column, value, field))
    if op in ("in", "notin", "not_in"):
        members = _as_membership(value)
        if members is None:
            members = [value]
        typed = [_typed(column, member, field) for member in members]
        return column.in_(typed) if op == "in" else column.notin_(typed)
    if op == "between":
        if isinstance(value, (list, tuple)) and len(value) == 2:
            return column.between(
                _typed(column, value[0], field),
                _typed(column, value[1], field),
            )
        raise InvalidFilterValueException(field, value)
    if op == "iexact":
        return func.lower(column) == func.lower(value)
    if op == "like":
        return column.like(value)
    if op == "ilike":
        return column.ilike(value)
    if op in ("contains", "icontains"):
        return column.ilike(f"%{escape_like(str(value))}%", escape="\\")
    if op == "startswith":
        return column.ilike(f"{escape_like(str(value))}%", escape="\\")
    if op == "endswith":
        return column.ilike(f"%{escape_like(str(value))}", escape="\\")
    return None


def build_filter_condition(
    model: type[Any],
    field: str,
    value: object,
) -> ColumnElement[bool] | None:
    """Build one WHERE condition from a ``field``/``value`` pair.

    Implements the shared filter conventions used by both
    ``BaseRepository`` dict filters and :class:`Q`:

    * ``<column>__<op>`` suffix operator, one of:
      ``gt`` / ``gte`` / ``lt`` / ``lte`` / ``ne`` (comparison),
      ``in`` / ``notin`` / ``not_in`` (membership; value is any non-string
      iterable — ``list`` / ``set`` / ``tuple`` / generator — ``not_in`` is
      an alias of ``notin``; a bare scalar is wrapped in a one-item list),
      ``between`` (``col BETWEEN lo AND hi``; value is an ordered two-item
      ``(lo, hi)`` ``list`` / ``tuple``),
      ``iexact`` (case-insensitive equality),
      ``like`` / ``ilike`` (raw, un-escaped ``LIKE`` with caller wildcards),
      ``isnull`` (``IS NULL`` when truthy, ``IS NOT NULL`` when falsy),
      ``contains`` / ``icontains`` / ``startswith`` / ``endswith``
      (case-insensitive ``ILIKE`` substring / prefix / suffix, escaped).
    * ``None`` on a bare column → ``col IS NULL``; on ``__ne`` →
      ``col IS NOT NULL``.
    * ``name`` (string) → case-insensitive ``ILIKE %value%``.
    * ``bool`` → ``.is_(value)``.
    * ``date`` → ``func.date(column) == value`` whole-day match.
    * non-string iterable (``list`` / ``set`` / ``tuple`` / ``frozenset`` /
      ``range`` / generator / ``dict`` view) → ``.in_(value)``.
    * otherwise → equality.

    An unknown column or an unknown operator raises
    :class:`UnknownFilterKeyException` naming the key. Both used to yield
    ``None``, which the caller skipped: ``{"usr_id": 1234}`` matched every
    row on a read, and every row in the table on ``bulk_update`` /
    ``delete_many`` (measured on SQLite, #465). A typo has no safe reading,
    so it is refused before any statement is built.

    A *value* that cannot express its operator raises
    :class:`InvalidFilterValueException` for the same reason: a malformed
    ``between`` pair used to be dropped, so ``{"created_at__between": x}``
    with the wrong shape widened ``bulk_update`` / ``delete_many`` /
    ``update_returning`` to every row the filter did not name (measured on
    SQLite, #484). A shape error is refused before any statement is built.

    Every comparison value — the scalar of ``gt`` / ``lt`` / equality,
    each member of ``in``, each bound of ``between`` — is first converted
    into the column's Python type: ``"30"`` becomes ``30`` for an
    ``Integer``, an ISO string a ``datetime``, ``"true"`` a ``bool``, a
    number a ``str`` for a text column. A string that does not convert
    (``{"price": "abc"}``) raises :class:`InvalidFilterValueException`.
    Unconverted, it answered ``[]`` on SQLite and 500 on PostgreSQL, which
    refused even ``{"price": "30"}`` (measured on ``postgres:17-alpine``,
    #944). The pattern operators (``like`` / ``ilike`` / ``iexact`` /
    ``contains`` / ``startswith`` / ``endswith``) keep their value as is.

    ``None`` used to be dropped the same way, which was the wrong
    default in the worst direction: ``{"left_at": None}`` — the obvious
    spelling of "still a member" — silently matched **every** row, so
    the query returned *more* than asked for. Measured in a consumer,
    that meant someone who had left a group kept receiving its
    messages. A filter that errs toward fewer rows shows up as an empty
    screen on the first manual test; this one shows up as data nobody
    looks at twice.

    ``None`` now means ``IS NULL``, as in any ORM. Where it has no
    reading at all — ``__gt``, ``__between``, ``__in`` and friends — the
    condition is still dropped, but with a
    :class:`DroppedFilterWarning` naming the key, because silence is
    what made the original defect expensive.

    Args:
        model (type[Any]): The model class the field belongs to.
        field (str): The filter key, optionally ``<column>__<op>``.
        value (object): The value to compare against.

    Returns:
        ColumnElement[bool] | None: The condition, or ``None`` to skip —
            only for ``None`` on an operator that cannot express it.

    Raises:
        UnknownFilterKeyException: When the column (the part before
            ``__``) is not an SQL-expressible attribute of ``model``, or
            the suffix is not in :data:`FILTER_OPERATORS`.
        InvalidFilterValueException: When the value does not have the shape
            the operator requires (``between`` without a two-item pair), or
            a string does not convert into the column's Python type.

    Notes:
        ``isnull`` is handled first, because it legitimately carries a
        boolean that may be ``False`` — and ``{"col__isnull": False}``
        must stay ``IS NOT NULL`` rather than being read as "no filter".
    """
    condition: Any
    column, op = resolve_filter_key(model, field)
    if op is not None:
        if op == "isnull":
            return cast(
                "ColumnElement[bool]",
                column.is_(None) if value else column.isnot(None),
            )
        if value is None:
            if op == "ne":
                return cast("ColumnElement[bool]", column.isnot(None))
            base = field.rpartition("__")[0]
            warnings.warn(
                f"filter {field!r} was given None, which has no meaning for "
                f"the {op!r} operator, so the condition is dropped and the "
                f"query returns MORE rows than intended. Use "
                f"{{'{base}__isnull': True}} to match NULL, or leave the key "
                f"out.",
                DroppedFilterWarning,
                stacklevel=3,
            )
            return None
        condition = _suffix_condition(column, op, value, field)
        if condition is None:
            return None
    else:
        if value is None:
            return cast("ColumnElement[bool]", column.is_(None))
        members = _as_membership(value)
        if field == "name" and isinstance(value, str):
            condition = column.ilike(f"%{escape_like(value)}%", escape="\\")
        elif members is not None:
            typed_members = [_typed(column, member, field) for member in members]
            condition = column.in_(typed_members)
        else:
            typed = _typed(column, value, field)
            if isinstance(typed, bool):
                condition = column.is_(typed)
            elif isinstance(typed, date):
                condition = func.date(column) == typed
            else:
                condition = column == typed
    return cast("ColumnElement[bool]", condition)


class F:
    """A lazily-resolved reference to a model column, plus arithmetic.

    ``F("stock")`` resolves to the model's ``stock`` column;
    ``F("stock") - 1`` resolves to ``stock - 1``. Arithmetic accepts
    plain values or other ``F`` instances (``F("price") * F("qty")``)
    and works from either side (``10 - F("stock")``). Pass the result as
    a value in :meth:`BaseRepository.bulk_update` to compute the new
    value in the database.
    """

    __slots__ = ("_builder", "name")

    def __init__(
        self,
        name: str,
        _builder: Callable[[type[Any]], SQLColumnExpression[Any]] | None = None,
    ) -> None:
        """Initialize a column reference.

        Args:
            name (str): The column name on the target model.
            _builder (Callable[[type[Any]], SQLColumnExpression[Any]] | None):
                Internal — the expression builder; defaults to reading the
                column.
        """
        self.name: str = name
        self._builder: Callable[[type[Any]], SQLColumnExpression[Any]] = _builder or (
            lambda model: getattr(model, name)
        )

    def resolve(self, model: type[Any]) -> SQLColumnExpression[Any]:
        """Resolve to a SQLAlchemy column expression against ``model``.

        Args:
            model (type[Any]): The model class to bind the column to.

        Returns:
            SQLColumnExpression[Any]: The mapped attribute for a bare
            ``F("name")``, or the arithmetic expression built on it. Both
            the ORM attribute and a core ``ColumnElement`` are
            ``SQLColumnExpression``.
        """
        return self._builder(model)

    def _combine(
        self,
        op: Callable[[Any, Any], SQLColumnExpression[Any]],
        other: Any,
        *,
        reflected: bool = False,
    ) -> F:
        """Return a new ``F`` applying ``op`` against ``other``.

        Args:
            op (Callable[[Any, Any], SQLColumnExpression[Any]]): The binary
                operator; one operand is always a column expression, so the
                result is one too.
            other (Any): The right-hand operand (value or ``F``).
            reflected (bool): Whether ``self`` is the right-hand side
                (``other op self``) for reflected operators.

        Returns:
            F: A new lazily-resolved expression.
        """

        def builder(model: type[Any]) -> SQLColumnExpression[Any]:
            """Resolve both operands against ``model`` and apply ``op``.

            Args:
                model (type[Any]): The model class to bind the columns to.

            Returns:
                SQLColumnExpression[Any]: The combined expression.
            """
            left = self._builder(model)
            right = other.resolve(model) if isinstance(other, F) else other
            return op(right, left) if reflected else op(left, right)

        return F(self.name, builder)

    def __add__(self, other: Any) -> F:
        return self._combine(operator.add, other)

    def __radd__(self, other: Any) -> F:
        return self._combine(operator.add, other, reflected=True)

    def __sub__(self, other: Any) -> F:
        return self._combine(operator.sub, other)

    def __rsub__(self, other: Any) -> F:
        return self._combine(operator.sub, other, reflected=True)

    def __mul__(self, other: Any) -> F:
        return self._combine(operator.mul, other)

    def __rmul__(self, other: Any) -> F:
        return self._combine(operator.mul, other, reflected=True)

    def __truediv__(self, other: Any) -> F:
        return self._combine(operator.truediv, other)

    def __rtruediv__(self, other: Any) -> F:
        return self._combine(operator.truediv, other, reflected=True)


class Q:
    """A composable set of filter conditions.

    ``Q(status="open", priority__gte=5)`` is the ``AND`` of those two
    conditions (same conventions as a repository filter dict). Combine
    with ``&`` / ``|`` and negate with ``~`` to build arbitrary boolean
    trees:

    ```python
    Q(status="open") | Q(status="pending")   # OR
    Q(active=True) & ~Q(role="guest")         # AND NOT
    ```

    Pass the tree as ``where=`` to a repository read; it resolves to a
    single SQLAlchemy clause against the repository's model.
    """

    __slots__ = ("children", "conditions", "connector", "negated")

    def __init__(self, **conditions: Any) -> None:
        """Build a leaf node from keyword conditions.

        Args:
            **conditions (Any): Filter key/value pairs, ANDed together.
        """
        self.conditions: dict[str, Any] = conditions
        self.children: list[Q] = []
        self.connector: str = "AND"
        self.negated: bool = False

    def _combine(self, other: Q, connector: str) -> Q:
        """Return a new node joining ``self`` and ``other``.

        Args:
            other (Q): The right-hand node.
            connector (str): ``"AND"`` or ``"OR"``.

        Returns:
            Q: The combined node.
        """
        combined = Q()
        combined.connector = connector
        combined.children = [self, other]
        return combined

    def __and__(self, other: Q) -> Q:
        return self._combine(other, "AND")

    def __or__(self, other: Q) -> Q:
        return self._combine(other, "OR")

    def __invert__(self) -> Q:
        clone = Q(**self.conditions)
        clone.children = self.children
        clone.connector = self.connector
        clone.negated = not self.negated
        return clone

    def resolve(self, model: type[Any]) -> ColumnElement[bool] | None:
        """Resolve the tree to a SQLAlchemy clause against ``model``.

        Every condition goes through :func:`build_filter_condition`, so
        a ``Q`` tree reads exactly like the repository's filter dict:
        ``None`` on a bare column is ``col IS NULL`` and on ``__ne`` is
        ``col IS NOT NULL``.

        An unknown column or an unknown operator raises
        :class:`UnknownFilterKeyException` — on ``~Q(usr_id=1)`` a dropped
        condition would otherwise have negated nothing. A value that cannot
        express its operator raises :class:`InvalidFilterValueException`.
        What is still skipped is a ``None`` given to an operator that cannot
        express it (``__gt``, ``__between``, ``__in`` and friends), with a
        :class:`DroppedFilterWarning` naming the key. A node whose
        conditions all resolve to nothing returns ``None``.

        Args:
            model (type[Any]): The model class to bind columns to.

        Returns:
            ColumnElement[bool] | None: The combined clause, or ``None``
            when the node carries no usable condition.

        Raises:
            UnknownFilterKeyException: When a condition names a column
                ``model`` does not have, or an unknown operator.
            InvalidFilterValueException: When a condition's value does not
                have the shape its operator requires.
        """
        clauses: list[ColumnElement[bool]] = []
        for field, value in self.conditions.items():
            condition = build_filter_condition(model, field, value)
            if condition is not None:
                clauses.append(condition)
        for child in self.children:
            resolved = child.resolve(model)
            if resolved is not None:
                clauses.append(resolved)

        if not clauses:
            return None

        combined = or_(*clauses) if self.connector == "OR" else and_(*clauses)
        return not_(combined) if self.negated else combined


WhereClause = Q | ColumnElement[bool]
"""What a repository's ``where=`` accepts.

Either a :class:`Q` tree, which resolves lazily against the repository's
model, or a SQLAlchemy clause that is already bound to its columns. The
second form is what lets a condition built elsewhere — a text search, a
hand-written ``and_`` — flow into ``list`` / ``paginate`` /
``cursor_paginate`` without being re-expressed as filter keywords.
"""


__all__: list[str] = [
    "COMPARISON_OPS",
    "FILTER_OPERATORS",
    "F",
    "Q",
    "WhereClause",
    "build_filter_condition",
    "escape_like",
    "resolve_filter_key",
]
