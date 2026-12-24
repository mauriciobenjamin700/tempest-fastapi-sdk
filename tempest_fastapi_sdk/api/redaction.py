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
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Final

from fastapi.exceptions import ValidationException
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from tempest_fastapi_sdk.db.integrity import (
    describe_database_error,
    dotted_type_name,
)

ExceptionRedactor = Callable[[BaseException], BaseException]
"""Map the exception a handler caught to the one its log record carries.

Receives the original exception and returns what goes into ``exc_info``:
the same object when there is nothing to hide, or a stand-in whose text
is safe to write to disk. Must not raise and must not mutate its
argument — the original is still the one ``on_server_error`` receives.
"""


_Summarizer = Callable[[BaseException], str | None]
"""Return the safe text of an exception that quotes data, else ``None``."""

_INPUT_WITHHELD: Final[str] = "input withheld from the log"
"""Suffix of every redacted validation line."""


class RedactedError(Exception):
    """Stand-in for one link of an exception chain, safe to log.

    The traceback module formats an exception from its type, its text,
    its frames and its ``__cause__``/``__context__`` links. A stand-in
    keeps the frames (``__traceback__`` is the original's, so every
    ``File ..., line ...`` entry is unchanged) and the chain shape, and
    replaces only the text. The original type is not lost: it opens the
    text, as ``sqlalchemy.exc.IntegrityError: ...``.

    Attributes:
        original_type (str): Dotted name of the type this link stands
            in for.
    """

    def __init__(self, original_type: str, text: str) -> None:
        """Build the stand-in.

        Args:
            original_type (str): Dotted name of the replaced type.
            text (str): What the log line says after the type.
        """
        super().__init__(f"{original_type}: {text}" if text else original_type)
        self.original_type: str = original_type


def _links(error: BaseException) -> list[BaseException]:
    """Return the exceptions directly reachable from ``error``.

    Args:
        error (BaseException): The link to expand.

    Returns:
        list[BaseException]: The cause, the context and, for an
        exception group, its members.
    """
    reachable: list[BaseException] = []
    if error.__cause__ is not None:
        reachable.append(error.__cause__)
    if error.__context__ is not None:
        reachable.append(error.__context__)
    if isinstance(error, BaseExceptionGroup):
        reachable.extend(error.exceptions)
    return reachable


def _summarize_database_error(error: BaseException) -> str | None:
    """Summarize a ``DBAPIError``.

    Args:
        error (BaseException): One link of a chain.

    Returns:
        str | None: The summary, or ``None`` for any other exception.
    """
    if isinstance(error, DBAPIError):
        return describe_database_error(error)
    return None


def _summarize_validation_error(error: BaseException) -> str | None:
    """Summarize a pydantic or FastAPI validation error.

    Keeps the ``type`` and the ``loc`` of each item and nothing else.
    ``input`` and ``ctx`` hold the value, and so can ``msg``: a validator
    that raises ``ValueError(f"bad e-mail {value}")`` puts it there, and
    pydantic's own ``union_tag_invalid`` quotes the tag it received.

    Args:
        error (BaseException): One link of a chain.

    Returns:
        str | None: The summary, or ``None`` for any other exception.
    """
    items: Sequence[object]
    if isinstance(error, ValidationError):
        items = error.errors(
            include_url=False, include_context=False, include_input=False
        )
        where = f" for {error.title}"
    elif isinstance(error, ValidationException):
        items = error.errors()
        where = f" in {error.endpoint_path}" if error.endpoint_path else ""
    else:
        return None
    noun = "error" if len(items) == 1 else "errors"
    fields = ", ".join(_describe_item(item) for item in items)
    return f"{len(items)} validation {noun}{where}: {fields}; {_INPUT_WITHHELD}"


def _describe_item(item: object) -> str:
    """Write one validation item as ``loc (type)``.

    Args:
        item (object): An entry of ``errors()``. FastAPI's exceptions carry
            whatever the raiser passed, so it may not be a mapping.

    Returns:
        str: The text, naming only the location and the error type.
    """
    if not isinstance(item, Mapping):
        return "unknown"
    loc = item.get("loc") or ("__root__",)
    parts = loc if isinstance(loc, (list, tuple)) else (loc,)
    return f"{'.'.join(str(part) for part in parts)} ({item.get('type', 'unknown')})"


def _summarize_rejected_value(error: BaseException) -> str | None:
    """Summarize either kind of exception that quotes the refused value.

    Args:
        error (BaseException): One link of a chain.

    Returns:
        str | None: The summary, or ``None`` for any other exception.
    """
    return _summarize_database_error(error) or _summarize_validation_error(error)


def _holds_match(error: BaseException, summarize: _Summarizer) -> bool:
    """Tell whether ``error``'s graph holds an exception to summarize.

    Args:
        error (BaseException): Where to start.
        summarize (_Summarizer): Decides which links quote data.

    Returns:
        bool: ``True`` when the chain or a group member holds one.
    """
    seen: set[int] = set()
    pending: list[BaseException] = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if summarize(current) is not None:
            return True
        pending.extend(_links(current))
    return False


def _links_below(
    error: BaseException,
) -> tuple[BaseException | None, BaseException | None]:
    """Return the ``__cause__`` and ``__context__`` a copy keeps.

    Below a ``DBAPIError`` is the driver's exception, whose text is the
    same server sentence, so nothing is kept. A pydantic
    ``ValidationError`` has a cause only under
    ``validation_error_cause=True``: the group of the validators' own
    exceptions, whose text may quote the value.

    Args:
        error (BaseException): The link being copied.

    Returns:
        tuple[BaseException | None, BaseException | None]: The cause and the
        context to copy.
    """
    if isinstance(error, DBAPIError):
        return None, None
    if isinstance(error, ValidationError):
        return None, error.__context__
    return error.__cause__, error.__context__


def _rebuild(
    error: BaseException,
    memo: dict[int, Exception],
    summarize: _Summarizer,
) -> Exception:
    """Build the safe-to-log copy of one link and everything it reaches.

    A link ``summarize`` answers for becomes a :class:`RedactedError`
    carrying the summary, and loses what :func:`_links_below` leaves out.
    Any other link keeps its text and its notes, and is rebuilt only so its
    ``__cause__`` can point at the redacted copy — the original is never
    mutated. An exception group is rebuilt as a group, member by member.

    Every copy is an ``Exception`` — a :class:`RedactedError` or an
    ``ExceptionGroup`` of them — even when the original is a bare
    ``BaseException`` such as ``KeyboardInterrupt``. That is what lets a
    ``BaseExceptionGroup`` holding one be rebuilt as an ``ExceptionGroup``,
    which refuses non-``Exception`` members.

    Args:
        error (BaseException): The link to copy.
        memo (dict[int, Exception]): Copies already built, by the
            original's ``id``, which is what keeps a cyclic chain from
            recursing forever.
        summarize (_Summarizer): Decides which links quote data, and what
            they say instead.

    Returns:
        Exception: The copy, with the original's frames.
    """
    known = memo.get(id(error))
    if known is not None:
        return known
    copy: Exception
    summary = summarize(error)
    if summary is None and isinstance(error, BaseExceptionGroup):
        members: list[Exception] = [
            _rebuild(member, memo, summarize) for member in error.exceptions
        ]
        copy = ExceptionGroup(f"{dotted_type_name(error)}: {error.message}", members)
    else:
        text = str(error) if summary is None else summary
        copy = RedactedError(dotted_type_name(error), text)
    if summary is None:
        for note in getattr(error, "__notes__", ()):
            copy.add_note(note)
    memo[id(error)] = copy
    cause, context = _links_below(error)
    if cause is not None:
        copy.__cause__ = _rebuild(cause, memo, summarize)
    if context is not None:
        copy.__context__ = _rebuild(context, memo, summarize)
    copy.__suppress_context__ = error.__suppress_context__
    return copy.with_traceback(error.__traceback__)


def _redact(error: BaseException, summarize: _Summarizer) -> BaseException:
    """Return ``error``, or its copy when a link of it quotes data.

    Args:
        error (BaseException): The exception a handler caught.
        summarize (_Summarizer): Decides which links quote data.

    Returns:
        BaseException: ``error`` itself, or its redacted copy.
    """
    if not _holds_match(error, summarize):
        return error
    return _rebuild(error, {}, summarize)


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
    as ``driver=...``.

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
    return _redact(error, _summarize_database_error)


def redact_rejected_values(error: BaseException) -> BaseException:
    """Return ``error``, or a stand-in when it quotes a refused value.

    The default ``redact_exception`` of every SDK 5xx handler, of the
    alerts and of the task dead letter. Covers what
    :func:`redact_database_errors` covers and the validation errors:
    ``pydantic.ValidationError`` and FastAPI's ``RequestValidationError``,
    ``WebSocketRequestValidationError`` and ``ResponseValidationError``.
    They are replaced wherever they are — on top, in ``__cause__``, in
    ``__context__`` or inside an exception group — by ``1 validation error
    for Login: password (string_too_long); input withheld from the log``.
    The frames stay.

    When neither kind is in the graph the original comes back untouched.

    Two things it does not reach. ``loc`` is kept, so a value the client
    sent as a dictionary **key** is still named. And an ordinary exception
    keeps its text: ``raise RuntimeError(str(validation_error))`` copies
    the value into a message this function has no way to recognize.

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
    return _redact(error, _summarize_rejected_value)


__all__: list[str] = [
    "ExceptionRedactor",
    "RedactedError",
    "redact_database_errors",
    "redact_rejected_values",
]
