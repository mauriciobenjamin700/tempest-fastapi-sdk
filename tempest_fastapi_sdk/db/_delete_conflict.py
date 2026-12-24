"""Tell a delete refused by a reference from another write refused beside it.

A delete ends in a flush and a ``COMMIT`` that carry whatever the session had
pending, so the ``IntegrityError`` that comes out is not always about the row
being deleted. The repositories ask here before raising their
``delete_conflict_exception``.
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapper, RelationshipDirection

from tempest_fastapi_sdk.db.integrity import (
    IntegrityFailure,
    IntegrityViolationEnum,
    parse_integrity_error,
    refused_row_is_referenced,
)

ROW_WRITES: tuple[str, ...] = ("INSERT", "UPDATE")
"""Statements whose foreign-key violation is never a refused ``DELETE``."""


def has_pending_writes(session: AsyncSession) -> bool:
    """Return whether the session holds changes it has not flushed.

    Args:
        session (AsyncSession): The session about to run a delete.

    Returns:
        bool: ``True`` when an instance was added, changed or marked for
        deletion since the last flush.
    """
    return bool(session.new or session.dirty or session.deleted)


def row_is_still_referenced(
    error: IntegrityError, model: type[object], *, pending: bool
) -> bool:
    """Tell whether a delete failed because another row points at its row.

    * A refused ``INSERT`` or ``UPDATE`` is another write (the audit row of
      ``delete_audited`` included), with one exception: the ORM's own
      ``UPDATE child SET parent_id = NULL``, which ``delete_audited`` causes
      on a ``relationship()`` without ``passive_deletes`` and a ``NOT NULL``
      key refuses.
    * A deferred key is refused by ``COMMIT``, which has no statement.
      Postgres's sentence says which side was refused. Where the text does not
      (SQLite, translated messages), it is taken for the delete only when
      nothing else was pending.

    Args:
        error (IntegrityError): What the database raised.
        model (type[object]): The mapped class of the deleted row.
        pending (bool): :func:`has_pending_writes` before the delete.

    Returns:
        bool: ``True`` when the refusal is about the deleted row.
    """
    failure = parse_integrity_error(error)
    statement = (error.statement or "").lstrip().upper()
    if failure.kind is IntegrityViolationEnum.NOT_NULL:
        return statement.startswith("UPDATE") and _is_child_key(failure, model)
    if failure.kind is not IntegrityViolationEnum.FOREIGN_KEY:
        return False
    if statement:
        return not statement.startswith(ROW_WRITES)
    referenced = refused_row_is_referenced(failure.message)
    return not pending if referenced is None else referenced


def _is_child_key(failure: IntegrityFailure, model: type[object]) -> bool:
    """Tell whether a column is the key of one of the model's collections.

    Args:
        failure (IntegrityFailure): A violation naming table and column.
        model (type[object]): The mapped class of the deleted row.

    Returns:
        bool: ``True`` when a one-to-many ``relationship()`` of the model is
        joined on that column of the child.
    """
    return any(
        relation.direction is RelationshipDirection.ONETOMANY
        and any(
            (getattr(column.table, "name", None), column.name)
            == (failure.table, failure.column)
            for column in relation.remote_side
        )
        for relation in cast("Mapper[Any]", inspect(model)).relationships
    )


__all__: list[str] = [
    "has_pending_writes",
    "row_is_still_referenced",
]
