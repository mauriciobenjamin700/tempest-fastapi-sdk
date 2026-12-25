"""Convert a client-supplied value into the Python type of a column.

Shared by the dict filter engine
(:func:`~tempest_fastapi_sdk.db.expressions.build_filter_condition`) and
the cursor decoder of
:meth:`~tempest_fastapi_sdk.BaseRepository.cursor_paginate`.
Both receive values that crossed a text boundary — a query string, a
base64 JSON cursor — and both used to hand them to the driver as they
came. SQLite compares across types without complaint and answers ``[]``;
PostgreSQL types the bind parameter and refuses the statement, which the
handler reported as a 500 (#944 for filters, the cursor fix before it).
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from enum import Enum
from uuid import UUID

from tempest_fastapi_sdk.db.enum_list import EnumList
from tempest_fastapi_sdk.utils.datetime import to_utc

_TRUE_STRINGS: frozenset[str] = frozenset({"true", "t", "1", "yes", "on"})
"""Spellings a boolean column accepts as ``True``, compared lowercased."""

_FALSE_STRINGS: frozenset[str] = frozenset({"false", "f", "0", "no", "off"})
"""Spellings a boolean column accepts as ``False``, compared lowercased."""


def wants_timezone(column_type: object) -> bool:
    """Return whether a column type stores an aware ``datetime``.

    ``TIMESTAMP`` answers through its own ``timezone`` flag, but a
    ``TypeDecorator`` — :class:`~tempest_fastapi_sdk.db.UtcDateTime`, or a
    project's own — carries the flag on the type it wraps, so reading
    the attribute off the outer type alone answers ``False`` for a
    column that is in fact aware. The wrapped type is read through
    ``impl_instance``, not ``impl``: the latter is the *class* on a
    decorator that declares ``impl = TIMESTAMP``, and a class has no
    ``timezone`` flag to find.

    Args:
        column_type (object): The column's SQLAlchemy type.

    Returns:
        bool: ``True`` when values of this column carry a timezone.
    """
    seen: set[int] = set()
    current: object | None = column_type
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        flag = getattr(current, "timezone", None)
        if flag is not None:
            return bool(flag)
        current = getattr(current, "impl_instance", None) or getattr(
            current,
            "impl",
            None,
        )
    return False


def column_python_type(column: object) -> type[object] | None:
    """Return the Python type a column's values have, when it names one.

    Args:
        column (object): A mapped attribute or a core column.

    Returns:
        type[object] | None: The column type's ``python_type``, or
        ``None`` when the attribute has no SQL type (a relationship) or
        the type declines to name one (``NullType``, a ``TypeDecorator``
        that does not override it).
    """
    column_type = getattr(column, "type", None)
    if column_type is None:
        return None
    try:
        python_type = column_type.python_type
    except NotImplementedError:
        return None
    return python_type if isinstance(python_type, type) else None


def _parse_string(column: object, python_type: type[object], value: str) -> object:
    """Parse a string into ``python_type``.

    Args:
        column (object): The column, read for the timezone of a
            ``datetime`` type.
        python_type (type[object]): The column's Python type.
        value (str): The string to parse.

    Returns:
        object: The parsed value, or ``value`` unchanged for a type this
        table does not cover.

    Raises:
        ValueError: When the string does not spell a value of the type.
    """
    if python_type is bool:
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
        raise ValueError(value)
    if python_type is datetime:
        parsed = datetime.fromisoformat(value)
        if wants_timezone(getattr(column, "type", None)):
            return to_utc(parsed)
        return to_utc(parsed).replace(tzinfo=None)
    if python_type is date:
        return date.fromisoformat(value)
    if python_type is time:
        return time.fromisoformat(value)
    if python_type is UUID:
        return UUID(value)
    if python_type is Decimal:
        try:
            return Decimal(value)
        except InvalidOperation as exc:
            raise ValueError(value) from exc
    if python_type is int:
        return int(value)
    if python_type is float:
        return float(value)
    if issubclass(python_type, Enum):
        try:
            return python_type(value)
        except ValueError:
            members = python_type.__members__
            if value in members:
                return members[value]
            raise
    return value


def coerce_to_column(column: object, value: object) -> object:
    """Convert ``value`` into the Python type of ``column``.

    Only two kinds of value are converted, the ones that reach the
    database from a text boundary:

    * a ``str`` aimed at a non-text column is parsed — ``"30"`` into
      ``30`` for an ``Integer``, an ISO string into a ``datetime`` (aware
      or naive, following the column), ``"true"`` / ``"false"`` /
      ``"1"`` / ``"0"`` / ``"yes"`` / ``"no"`` / ``"on"`` / ``"off"`` into
      a ``bool``, a member's value **or** name into an ``Enum`` member;
    * an ``int`` / ``float`` / ``Decimal`` / ``UUID`` aimed at a text
      column becomes its ``str``. ``bool`` is not converted.

    Everything else passes through untouched: ``None``, a value already
    of the column's type, a ``date`` compared against a ``datetime``
    column, and any column whose type names no Python type.

    ``int`` parsing is strict: ``"1.5"`` is refused for an ``Integer``
    column rather than truncated.

    Args:
        column (object): A mapped attribute or a core column.
        value (object): The value to convert.

    Returns:
        object: The value in the column's Python type, or unchanged.

    Raises:
        ValueError: When a string does not spell a value of the column's
            type (``"abc"`` for an ``Integer``, ``"maybe"`` for a
            ``Boolean``, ``"yesterday"`` for a ``DateTime``), or when the
            column is an :class:`~tempest_fastapi_sdk.db.EnumList` and the
            value is not a list: one member compared against the whole
            array matches no row.
    """
    if value is None:
        return value
    column_type = getattr(column, "type", None)
    if isinstance(column_type, EnumList) and not isinstance(value, list | tuple):
        raise ValueError(
            f"{value!r} is not a list of {column_type.enum_class.__name__}"
        )
    python_type = column_python_type(column)
    if python_type is None:
        return value
    if python_type is str:
        if isinstance(value, (int, float, Decimal, UUID)) and not isinstance(
            value, bool
        ):
            return str(value)
        return value
    if not isinstance(value, str) or isinstance(value, python_type):
        return value
    try:
        return _parse_string(column, python_type, value)
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(f"{value!r} is not a valid {python_type.__name__}") from exc


__all__: list[str] = [
    "coerce_to_column",
    "column_python_type",
    "wants_timezone",
]
