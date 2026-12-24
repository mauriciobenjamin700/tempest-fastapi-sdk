"""The ``user_id`` column every per-user table of the SDK declares.

A service adopts the SDK with either primary-key type: ``UUID``, the one
:class:`~tempest_fastapi_sdk.db.BaseModel` brings, or an auto-incrementing
integer (:class:`~tempest_fastapi_sdk.db.IntegerPrimaryKeyMixin`). A table
that points at the user has to follow it, so the ``make_*_model`` factories
take ``user_id_type=`` and build the column here, in one place, instead of
each deciding what an integer key means.
"""

from __future__ import annotations

from typing import TypeAlias, overload
from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, Uuid
from sqlalchemy.orm import MappedColumn, mapped_column
from typing_extensions import TypeVar

UserId: TypeAlias = UUID | int
"""A user's primary key: the two types the SDK's per-user tables accept."""

UserIdType: TypeAlias = type[UUID] | type[int]
"""What ``user_id_type=`` takes: the ``UUID`` class or the ``int`` class."""

UserIdT = TypeVar("UserIdT", bound=UserId, default=UUID)
"""The user key type a generic service is bound to; ``UUID`` when omitted."""


@overload
def user_id_column(
    user_table: str,
    *,
    user_id_type: type[UUID] = ...,
    ondelete: str = ...,
    index: bool = ...,
) -> MappedColumn[UUID]: ...


@overload
def user_id_column(
    user_table: str,
    *,
    user_id_type: type[int],
    ondelete: str = ...,
    index: bool = ...,
) -> MappedColumn[int]: ...


@overload
def user_id_column(
    user_table: str,
    *,
    user_id_type: UserIdType,
    ondelete: str = ...,
    index: bool = ...,
) -> MappedColumn[UUID] | MappedColumn[int]: ...


def user_id_column(
    user_table: str,
    *,
    user_id_type: UserIdType = UUID,
    ondelete: str = "CASCADE",
    index: bool = True,
) -> MappedColumn[UUID] | MappedColumn[int]:
    """Build the ``NOT NULL`` foreign key to the project's user table.

    ``UUID`` becomes ``Uuid`` and ``int`` becomes ``BigInteger``. The wide
    integer is deliberate: PostgreSQL accepts a ``BIGINT`` foreign key on an
    ``INTEGER`` or a ``BIGINT`` primary key, so one mapping serves both.

    The type is written on the column instead of being inferred from the
    referenced table, so a factory called with the wrong ``user_id_type``
    is refused by PostgreSQL when the constraint is created, not discovered
    later by the first insert.

    Args:
        user_table (str): Table name of the concrete user model.
        user_id_type (UserIdType): The user primary key's Python type,
            ``UUID`` or ``int``.
        ondelete (str): ``ON DELETE`` action of the foreign key.
        index (bool): Whether to index the column by itself. ``False`` when
            a composite index of the table already starts with it.

    Returns:
        MappedColumn[UUID] | MappedColumn[int]: The column, ready to be
        assigned to a mapped class.

    Raises:
        TypeError: If ``user_id_type`` is neither ``UUID`` nor ``int``.
    """
    foreign_key = ForeignKey(f"{user_table}.id", ondelete=ondelete)
    if user_id_type is UUID:
        return mapped_column(Uuid, foreign_key, nullable=False, index=index)
    if user_id_type is int:
        return mapped_column(BigInteger, foreign_key, nullable=False, index=index)
    raise TypeError(f"user_id_type must be UUID or int, got {user_id_type!r}")


__all__: list[str] = [
    "UserId",
    "UserIdT",
    "UserIdType",
    "user_id_column",
]
