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

import re
from collections.abc import Callable, Mapping
from typing import cast

from fastapi.exceptions import ValidationException
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from tempest_fastapi_sdk.api._validation_text import (
    describe_validation_errors,
    text_of,
)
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

    Args:
        error (BaseException): One link of a chain.

    Returns:
        str | None: The ``loc``, ``msg`` and ``type`` of each entry, opened by
        the model name or by the route, or ``None`` for any other exception.
    """
    if isinstance(error, ValidationError):
        return describe_validation_errors(
            cast("list[Mapping[str, object]]", error.errors(include_url=False)),
            title=error.title,
        )
    if isinstance(error, ValidationException):
        return describe_validation_errors(
            [_as_entry(item) for item in error.errors()],
            title=error.endpoint_path,
        )
    return None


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


def _summarize_rejected_value(error: BaseException) -> str | None:
    """Summarize either kind of exception that quotes the refused value.

    Args:
        error (BaseException): One link of a chain.

    Returns:
        str | None: The summary, or ``None`` for any other exception.
    """
    return _summarize_database_error(error) or _summarize_validation_error(error)


def _summary(error: BaseException, summarize: _Summarizer) -> str | None:
    """Run ``summarize``, which must not bring the raw text back by failing.

    Args:
        error (BaseException): One link of a chain.
        summarize (_Summarizer): Decides which links quote data.

    Returns:
        str | None: The safe text, a notice when ``summarize`` raised, or
        ``None`` when the link quotes nothing.
    """
    try:
        return summarize(error)
    except Exception as failure:
        return f"text withheld: its summary raised {dotted_type_name(failure)}"


def _quoted_texts(error: BaseException, summarize: _Summarizer) -> dict[str, str]:
    """Collect the raw texts to hide anywhere in ``error``'s graph.

    A wrapper such as ``raise SignupError(f"refused: {exc}") from exc``
    carries the whole text of the exception below it, so hiding that link
    alone is not enough.

    Args:
        error (BaseException): Where to start.
        summarize (_Summarizer): Decides which links quote data.

    Returns:
        dict[str, str]: Raw text to safe summary, longest first. The text of
        what caused a summarized error is in it too: a driver's exception
        says the same sentence. Empty when nothing in the graph quotes data.
    """
    found: dict[str, str] = {}
    seen: set[int] = set()
    pending: list[BaseException] = [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        pending.extend(_links(current))
        summary = _summary(current, summarize)
        if summary is None:
            continue
        below: BaseException | None = current
        visited: set[int] = set()
        while below is not None and id(below) not in visited:
            visited.add(id(below))
            for raw in (text_of(below), repr(below)):
                if raw.strip():
                    found.setdefault(raw, summary)
            below = below.__cause__
    return dict(sorted(found.items(), key=lambda item: len(item[0]), reverse=True))


def _hide(text: str, quoted: Mapping[str, str]) -> str:
    """Replace every quoted raw text by its summary, in one pass.

    Args:
        text (str): The text of an exception that is not summarized.
        quoted (Mapping[str, str]): What :func:`_quoted_texts` collected,
            never empty.

    Returns:
        str: The text, safe to log.
    """
    pattern = "|".join(re.escape(raw) for raw in quoted)
    return re.sub(pattern, lambda match: quoted[match.group()], text)


def _rebuild(
    error: BaseException,
    memo: dict[int, Exception],
    summarize: _Summarizer,
    quoted: Mapping[str, str],
) -> Exception:
    """Build the safe-to-log copy of one link and everything it reaches.

    A link ``summarize`` answers for becomes a :class:`RedactedError`
    carrying the summary, and its own chain and notes are dropped: what lies
    below it (the driver's exception, the validators' own) repeats the same
    data. Any other link is rebuilt, notes included, so its ``__cause__`` can
    point at the redacted copy — the original is never mutated. An exception
    group is rebuilt as a group, member by member.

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
        quoted (Mapping[str, str]): What :func:`_quoted_texts` collected.

    Returns:
        Exception: The copy, with the original's frames.
    """
    known = memo.get(id(error))
    if known is not None:
        return known
    copy: Exception
    name = dotted_type_name(error)
    summary = _summary(error, summarize)
    if summary is not None:
        copy = RedactedError(name, summary)
        memo[id(error)] = copy
        copy.__suppress_context__ = True
        return copy.with_traceback(error.__traceback__)
    if isinstance(error, BaseExceptionGroup):
        members: list[Exception] = [
            _rebuild(member, memo, summarize, quoted) for member in error.exceptions
        ]
        copy = ExceptionGroup(f"{name}: {_hide(error.message, quoted)}", members)
    else:
        copy = RedactedError(name, _hide(text_of(error), quoted))
    memo[id(error)] = copy
    for note in getattr(error, "__notes__", ()):
        copy.add_note(_hide(str(note), quoted))
    if error.__cause__ is not None:
        copy.__cause__ = _rebuild(error.__cause__, memo, summarize, quoted)
    if error.__context__ is not None:
        copy.__context__ = _rebuild(error.__context__, memo, summarize, quoted)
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
    quoted = _quoted_texts(error, summarize)
    if not quoted:
        return error
    return _rebuild(error, {}, summarize, quoted)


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
    ``__context__`` or inside an exception group — by ``Login: 1 validation
    error; password: String should have at most 5 characters
    [string_too_long]``. ``input`` and ``ctx`` go, and the frames stay.

    The message of a validator of yours is replaced by ``message withheld:
    it repeats the input`` when it quotes a value of the input. An exception
    raised above the refused one with its text (``f"refused: {exc}"``) has
    that part replaced too.

    When neither kind is in the graph the original comes back untouched.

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
    return _redact(error, _summarize_rejected_value)


__all__: list[str] = [
    "ExceptionRedactor",
    "RedactedError",
    "redact_database_errors",
    "redact_rejected_values",
]
