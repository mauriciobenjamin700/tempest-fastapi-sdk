"""Refuse a payload the database would refuse, before it gets there.

An offline client keeps a failed push and sends it again. A ``4xx`` tells it
that repeating will not help; a ``500`` tells it to try later, for ever. A text
longer than its column is the first kind and PostgreSQL's error would answer
the second. SQLite, on the other hand, takes the same row and hides the
problem from the test suite.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from sqlalchemy import BigInteger, Enum, Integer, SmallInteger, String

from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.exceptions.validation import ValidationException

_INTEGER_BITS: Final[tuple[tuple[type[Integer], int], ...]] = (
    (SmallInteger, 16),
    (BigInteger, 64),
    (Integer, 32),
)
"""Size of each integer column, the subclasses before :class:`Integer`."""


def _has_nul(value: object) -> bool:
    """Tell whether a text, or one inside a JSON value, has a ``NUL``.

    Args:
        value (object): What would be stored.

    Returns:
        bool: ``True`` for a text PostgreSQL stores nowhere.
    """
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, Mapping):
        return any(_has_nul(item) for pair in value.items() for item in pair)
    if isinstance(value, (list, tuple)):
        return any(_has_nul(item) for item in value)
    return False


def refuse_unstorable(model: type[BaseModel], values: Mapping[str, object]) -> None:
    """Check each value against the type of its column.

    Covers the length of a text, the range of an integer and the ``NUL``
    character. The database still checks the rest, such as the precision of
    a ``NUMERIC``.

    Args:
        model (type[BaseModel]): The table.
        values (Mapping[str, object]): Values by column attribute.

    Raises:
        ValidationException: For the first value that does not fit, naming
            the field and the limit, never the value.
    """
    columns = model.__mapper__.columns
    for name, value in values.items():
        if _has_nul(value):
            raise ValidationException("The text has a NUL character", field=name)
        kind = columns[name].type
        if (
            isinstance(kind, String)
            and not isinstance(kind, Enum)
            and isinstance(value, str)
            and kind.length is not None
            and len(value) > kind.length
        ):
            raise ValidationException(
                f"At most {kind.length} characters",
                field=name,
                details={"max_length": kind.length},
            )
        if isinstance(kind, Integer) and isinstance(value, int):
            bits = next(
                size for type_, size in _INTEGER_BITS if isinstance(kind, type_)
            )
            limit = 2 ** (bits - 1)
            if not -limit <= value < limit:
                raise ValidationException(
                    f"Must be between {-limit} and {limit - 1}",
                    field=name,
                    details={"minimum": -limit, "maximum": limit - 1},
                )


__all__: list[str] = ["refuse_unstorable"]
