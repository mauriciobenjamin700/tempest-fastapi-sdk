"""Turn a delete the database refuses into an answer the operator can read.

A ``RESTRICT`` (or ``NO ACTION``) foreign key refuses the ``DELETE`` of a row
other rows still reference. That is an expected outcome, so the panel answers
it with a flash, or ``409`` for a JSON caller, instead of a ``500`` (#1333).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from tempest_fastapi_sdk.admin._router_base import logger
from tempest_fastapi_sdk.admin.i18n import admin_plural, admin_text
from tempest_fastapi_sdk.db._delete_conflict import (
    has_pending_writes,
    row_is_still_referenced,
)
from tempest_fastapi_sdk.db.integrity import (
    describe_database_error,
    parse_integrity_error,
)
from tempest_fastapi_sdk.exceptions import AppException

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession

ROW_STILL_REFERENCED: str = "ROW_STILL_REFERENCED"
"""``code`` of the ``409`` a JSON caller gets for a refused delete."""


_PG_BLOCKING_TABLE: re.Pattern[str] = re.compile(
    r'foreign key constraint "[^"]*" on table "(?P<table>[^"]+)"'
)
"""Postgres names the deleted row's table first and the referencing one here."""


def _blocking_table(error: IntegrityError) -> str | None:
    """Read which table still references the row, when the database says.

    Args:
        error (IntegrityError): The refused delete.

    Returns:
        str | None: The table, or ``None`` on SQLite, which never names it.
    """
    failure = parse_integrity_error(error)
    named = _PG_BLOCKING_TABLE.search(failure.message)
    return named["table"] if named is not None else failure.table


class _DeleteRefusedError(Exception):
    """A delete was refused, and rolled back, for a reason worth showing.

    Attributes:
        table (str | None): The table whose rows still reference the one being
            deleted. ``None`` when the database does not say (SQLite).
        message (str | None): The repository's own refusal, when its
            ``delete_conflict_exception`` (or its override of a delete) is
            what raised.
    """

    def __init__(self, *, table: str | None = None, message: str | None = None) -> None:
        """Keep what blocked the delete.

        Args:
            table (str | None): The referencing table, when known.
            message (str | None): The repository's own refusal, when it gave one.
        """
        super().__init__(message or table or "")
        self.table: str | None = table
        self.message: str | None = message

    def text(self, locale: str) -> str:
        """Describe the refusal of a single row.

        Args:
            locale (str): The panel's language.

        Returns:
            str: The repository's message, or the catalog's.
        """
        if self.message is not None:
            return self.message
        if self.table is None:
            return admin_text(locale, "delete.error.referenced")
        return admin_text(locale, "delete.error.referenced_by", table=self.table)


@asynccontextmanager
async def refusing_referenced(
    db_session: AsyncSession, model: type[object]
) -> AsyncIterator[None]:
    """Raise :class:`_DeleteRefusedError` when the block's delete is refused.

    Translates the foreign-key violation of a row still referenced, and an
    ``AppException`` with status ``409``, which is how a repository refuses a
    delete in its own words. Any other error goes through untouched. The
    session is rolled back before raising.

    Args:
        db_session (AsyncSession): The session the delete runs on.
        model (type[object]): The mapped class of the deleted rows.

    Yields:
        None: Control, to run the delete.

    Raises:
        _DeleteRefusedError: When the delete was refused.
    """
    pending = has_pending_writes(db_session)
    try:
        yield
    except IntegrityError as exc:
        await db_session.rollback()
        if not row_is_still_referenced(exc, model, pending=pending):
            raise
        logger.warning(
            "Admin delete of %s refused: %s",
            model.__name__,
            describe_database_error(exc),
        )
        raise _DeleteRefusedError(table=_blocking_table(exc)) from exc
    except AppException as exc:
        if exc.status_code != status.HTTP_409_CONFLICT:
            raise
        await db_session.rollback()
        raise _DeleteRefusedError(message=exc.message) from exc


def bulk_refusal_text(
    locale: str, deleted: int, refusals: Sequence[_DeleteRefusedError]
) -> str:
    """Describe a bulk delete some rows of which were refused.

    Args:
        locale (str): The panel's language.
        deleted (int): How many rows were deleted.
        refusals (Sequence[_DeleteRefusedError]): One per row refused.

    Returns:
        str: The counts, then each distinct reason once.
    """
    reasons = dict.fromkeys(refusal.text(locale) for refusal in refusals)
    return " ".join(
        [
            admin_plural(locale, "bulk_delete.deleted", deleted),
            admin_plural(locale, "bulk_delete.blocked", len(refusals)),
            *reasons,
        ]
    )


def wants_json(request: Request) -> bool:
    """Tell whether the caller asked for JSON and not for a page.

    Args:
        request (Request): The inbound request.

    Returns:
        bool: ``True`` when ``Accept`` names ``application/json`` and does not
        name ``text/html``, which every browser form post does.
    """
    accept = request.headers.get("accept", "").lower()
    return "application/json" in accept and "text/html" not in accept


def refusal_json(
    detail: str, *, deleted: int, refusals: Sequence[_DeleteRefusedError]
) -> JSONResponse:
    """Answer a JSON caller, in the SDK's error envelope.

    Args:
        detail (str): The text a page would flash.
        deleted (int): How many rows were deleted anyway.
        refusals (Sequence[_DeleteRefusedError]): One per row refused.

    Returns:
        JSONResponse: ``409`` with ``code`` :data:`ROW_STILL_REFERENCED`.
    """
    tables = sorted({item.table for item in refusals if item.table is not None})
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "detail": detail,
            "code": ROW_STILL_REFERENCED,
            "details": {
                "deleted": deleted,
                "blocked": len(refusals),
                "tables": tables,
            },
        },
    )


__all__: list[str] = [
    "ROW_STILL_REFERENCED",
    "_DeleteRefusedError",
    "bulk_refusal_text",
    "refusal_json",
    "refusing_referenced",
    "wants_json",
]
