"""Keep the values an exception quotes out of the 5xx log.

A database that refuses a write explains itself, and the explanation
quotes the row. Postgres answers a duplicate with::

    duplicate key value violates unique constraint "users_cpf_key"
    DETAIL:  Key (cpf)=(123.456.789-00) already exists.

``asyncpg`` hands that sentence to SQLAlchemy verbatim, SQLAlchemy puts
it in ``str(IntegrityError)``, and a log record that carries the
exception in ``exc_info`` prints it on the last line of the traceback —
into ``error.log``, into ``500.log``, into the logs router and the
``/admin/logs`` panel. The value is whatever the client sent: a CPF, an
e-mail, a Pix key, a phone number.

``create_async_engine(..., hide_parameters=True)`` does not help, and
that was measured against Postgres 16 rather than assumed: it replaces
the ``[parameters: ...]`` block SQLAlchemy appends, but the ``DETAIL``
line is the **server's** text, relayed by the driver, and stays.

A validation error quotes the value too. ``str(pydantic.ValidationError)``
prints ``input_value='...'`` for every field, and FastAPI's
``ResponseValidationError`` prints the whole error dictionaries, ``input``
and ``ctx`` included: a schema built inside the server from a bad row
writes the password it refused to the same files.

:func:`redact_rejected_values` covers both and is what the SDK's 5xx
handlers apply before they log; :func:`redact_database_errors` covers the
database alone. Neither changes the exception the application raised, the
response, or what ``on_server_error`` receives — only the object the log
record points at.

The rewriting is :func:`tempest_common.redaction.safe_exc_info`, which hides
the types registered as quoting data. Importing this module registers
FastAPI's validation errors, and :mod:`tempest_fastapi_sdk.db.integrity`, which
it imports, registers ``sqlalchemy.exc.DBAPIError``. A type of yours joins them with
:func:`register_exception_describer`.

An application that catches the exception itself writes the line with
:func:`describe_exception` in the message and :func:`safe_exc_info` in
``exc_info=``. Both are the ``tempest-common`` objects, re-exported here because
here the registrations above are guaranteed: imported from ``tempest_common``
in a process that loaded neither FastAPI's nor the database's half, they would
write those two kinds as they are.
"""

from __future__ import annotations

from collections.abc import Mapping

from fastapi.exceptions import ValidationException
from sqlalchemy.exc import DBAPIError
from tempest_common.redaction import (
    ExceptionRedactor as ExceptionRedactor,
)
from tempest_common.redaction import RedactedError as RedactedError
from tempest_common.redaction import describe_exception as describe_exception
from tempest_common.redaction import (
    describe_validation_error as describe_validation_error,
)
from tempest_common.redaction import (
    describe_validation_errors as describe_validation_errors,
)
from tempest_common.redaction import dotted_type_name
from tempest_common.redaction import (
    register_exception_describer as register_exception_describer,
)
from tempest_common.redaction import safe_exc_info as safe_exc_info

import tempest_fastapi_sdk.db.integrity  # noqa: F401


def _as_entry(item: object) -> Mapping[str, object]:
    """Return one item of a FastAPI error as an ``errors()`` entry.

    Args:
        item (object): FastAPI's exceptions carry whatever the raiser passed,
            so it may not be a mapping.

    Returns:
        Mapping[str, object]: The item, or an entry that does not print it.
    """
    if isinstance(item, Mapping):
        return item
    return {"type": "unknown", "msg": "entry withheld: it is not a mapping"}


def _describe_fastapi_error(error: ValidationException) -> str:
    """Summarize a FastAPI validation error without the refused values.

    Args:
        error (ValidationException): A request, WebSocket or response
            validation error.

    Returns:
        str: The ``loc``, ``msg`` and ``type`` of each entry, opened by the
        route, or a notice when the error cannot list its entries: failing
        must not bring the raw text back.
    """
    try:
        entries = [_as_entry(item) for item in error.errors()]
        return describe_validation_errors(entries, title=error.endpoint_path)
    except Exception as failure:
        return f"text withheld: its summary raised {dotted_type_name(failure)}"


register_exception_describer(ValidationException, _describe_fastapi_error)


def _holds_database_error(error: BaseException) -> bool:
    """Tell whether a ``DBAPIError`` is anywhere in ``error``'s graph.

    Args:
        error (BaseException): Where to start.

    Returns:
        bool: ``True`` when it is on top, in ``__cause__``, in
        ``__context__`` or inside an exception group.
    """
    seen: set[int] = set()
    pending: list[BaseException] = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, DBAPIError):
            return True
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
        pending.extend(
            link
            for link in (current.__cause__, current.__context__)
            if link is not None
        )
    return False


def redact_database_errors(error: BaseException) -> BaseException:
    """Return ``error``, or a stand-in when a database error is in it.

    The database half of :func:`redact_rejected_values`, which is the
    default ``redact_exception`` of every SDK 5xx handler. Walks the
    ``__cause__``/``__context__`` chain and exception-group members; when
    none is a ``sqlalchemy.exc.DBAPIError`` the original comes back
    untouched, so a non-database 500 logs exactly as before. Otherwise
    the chain is rebuilt from :class:`RedactedError` links that keep
    every frame and replace the database error's text with a summary —
    for an ``IntegrityError``, ``unique violation; constraint=...;
    table=...; columns=...`` — ending in
    :data:`~tempest_fastapi_sdk.db.WITHHELD_NOTICE`.

    What is lost, on purpose: the driver's exception (asyncpg's
    ``UniqueViolationError`` and SQLAlchemy's adapter around it), whose
    text repeats the server sentence. Its type survives in the summary
    as ``driver=...``. An exception raised above it with that sentence in
    its own text (``f"refused: {exc}"``) has the part replaced too.

    When the graph holds a validation error next to the database one, the
    refused value of both is hidden: the record is rebuilt either way.

    Example:

        >>> from sqlalchemy.exc import IntegrityError
        >>> from tempest_fastapi_sdk.api import redact_database_errors
        >>>
        >>> def logged(error: IntegrityError) -> str:
        ...     return str(redact_database_errors(error))

    Args:
        error (BaseException): The exception a handler caught.

    Returns:
        BaseException: ``error`` itself, or its redacted copy.
    """
    return safe_exc_info(error) if _holds_database_error(error) else error


def redact_rejected_values(error: BaseException) -> BaseException:
    """Return ``error``, or a stand-in when it quotes a refused value.

    The default ``redact_exception`` of every SDK 5xx handler, of the
    alerts and of the task dead letter. Covers what
    :func:`redact_database_errors` covers and the validation errors:
    ``pydantic.ValidationError`` and FastAPI's ``RequestValidationError``,
    ``WebSocketRequestValidationError`` and ``ResponseValidationError``.
    They are replaced wherever they are — on top, in ``__cause__``, in
    ``__context__`` or inside an exception group — by ``Login: 1 validation
    error; password: String should have at most 5 characters
    [string_too_long]``. ``input`` and ``ctx`` go, and the frames stay.

    The message of a validator of yours is replaced by ``message withheld:
    it repeats the input`` when it quotes a value of the input. An exception
    raised above the refused one with its text (``f"refused: {exc}"``) has
    that part replaced too.

    When none of these kinds is in the graph the original comes back untouched.

    What it does not reach: a validator message that shows only **a piece**
    of the value (its last four digits); and a value the client sent as a
    dictionary **key**, which is part of ``loc``.

    Example:

        >>> from pydantic import BaseModel, Field, ValidationError
        >>> from tempest_fastapi_sdk.api import redact_rejected_values
        >>>
        >>> class Login(BaseModel):
        ...     password: str = Field(max_length=5)
        >>>
        >>> def logged(password: str) -> str:
        ...     try:
        ...         Login(password=password)
        ...     except ValidationError as error:
        ...         return str(redact_rejected_values(error))
        ...     return ""

    Args:
        error (BaseException): The exception a handler caught.

    Returns:
        BaseException: ``error`` itself, or its redacted copy.
    """
    return safe_exc_info(error)


__all__: list[str] = [
    "ExceptionRedactor",
    "RedactedError",
    "describe_exception",
    "describe_validation_error",
    "describe_validation_errors",
    "redact_database_errors",
    "redact_rejected_values",
    "register_exception_describer",
    "safe_exc_info",
]
