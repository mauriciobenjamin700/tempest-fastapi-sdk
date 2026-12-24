"""Summarize validation errors without the values they refused.

Ported from tempest-common's ``tempest_common.redaction.exceptions``, which
the version this SDK requires does not have yet. The text is the same on
purpose, so importing it from there later changes no log line.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Final, get_args

from pydantic_core.core_schema import ErrorType

MAX_DESCRIBED_ERRORS: Final[int] = 20
"""Errors :func:`describe_validation_errors` writes before counting the rest.

Ported from tempest-common's ``MAX_DESCRIBED_ERRORS``.
"""

WITHHELD_VALIDATION_MESSAGE: Final[str] = "message withheld: it repeats the input"
"""What replaces a validation message that quotes the refused value.

Ported from tempest-common's ``WITHHELD_VALIDATION_MESSAGE``.
"""

_MAX_INPUT_VALUES: Final[int] = 10_000
"""Values of the input compared with a message before giving up on it."""

_SHORT_VALUE: Final[int] = 4
"""Below this many letters and digits a value must stand alone in the message.

``1`` is inside ``10`` and ``SP`` is inside ``resposta`` without being quoted.
A longer value counts wherever it is, even glued to other letters.
"""

_RUN: Final[re.Pattern[str]] = re.compile(r"\d+|[^\W\d_]+")
"""One run of digits or of letters: ``cvv123`` is ``cvv`` and ``123``."""

_ECHOING_ERROR_TYPES: Final[frozenset[str]] = frozenset(
    {
        "assertion_error",
        "get_attribute_error",
        "iteration_error",
        "mapping_type",
        "union_tag_invalid",
        "value_error",
    }
)
"""pydantic error types whose message carries text built from the input.

The other built-in ones are fixed templates over the constraint (``String
should have at least 8 characters``). A type that is not built in comes from a
``PydanticCustomError`` and is checked like these.
"""

_TEMPLATE_ERROR_TYPES: Final[frozenset[str]] = (
    frozenset(get_args(ErrorType)) - _ECHOING_ERROR_TYPES
)
"""pydantic error types whose message never repeats the input."""


def text_of(value: object) -> str:
    """Return ``str(value)``, surviving a ``__str__`` that fails.

    Args:
        value (object): Usually an exception.

    Returns:
        str: The text, or the notice the traceback module writes.
    """
    try:
        return str(value)
    except Exception:
        return f"<{type(value).__name__} str() failed>"


def _comparable(text: str) -> str:
    """Reduce a text to its letters and digits, case folded.

    ``123.456.789-00`` and ``12345678900`` compare equal, so a message that
    quotes the normalized value is caught too.

    Args:
        text (str): The text.

    Returns:
        str: The reduced text.
    """
    return "".join(char for char in text.casefold() if char.isalnum())


def _short_runs(message: str) -> frozenset[str]:
    """Return the short texts that stand alone in a message.

    Neighbouring runs are joined too, so ``1-2-3`` yields ``123``.

    Args:
        message (str): The message.

    Returns:
        frozenset[str]: Each text of fewer than :data:`_SHORT_VALUE` letters
        and digits, case folded.
    """
    runs: list[str] = _RUN.findall(message.casefold())
    found: set[str] = set()
    for start in range(len(runs)):
        joined = ""
        for run in runs[start : start + _SHORT_VALUE]:
            joined += run
            if len(joined) >= _SHORT_VALUE:
                break
            found.add(joined)
    return frozenset(found)


def _is_field_name(key: object) -> bool:
    """Tell whether a mapping key reads as a field name instead of as data.

    Args:
        key (object): The key.

    Returns:
        bool: ``True`` for an identifier such as ``start_date``. ``False`` for
        an e-mail, a document number or anything that is not a string.
    """
    return isinstance(key, str) and key.isidentifier()


def _input_texts(value: object) -> Iterator[str]:
    """Walk an input and yield the text of every value inside it.

    A field name is not a value: ``loc`` already writes it, and a message such
    as ``start must come before end`` names two of them. Attribute names of an
    object are left out for the same reason.

    Args:
        value (object): What a validator received: a scalar, a mapping, a
            sequence or an object with attributes.

    Yields:
        str: The text of each scalar, and of each mapping key that does not
        read as a field name.
    """
    seen: set[int] = set()
    pending: list[object] = [value]
    while pending:
        current = pending.pop()
        if current is None or isinstance(current, bool):
            continue
        if isinstance(current, str):
            yield current
            continue
        if isinstance(current, bytes | bytearray):
            yield bytes(current).decode("utf-8", errors="ignore")
            continue
        if id(current) in seen:
            continue
        seen.add(id(current))
        attributes: object = getattr(current, "__dict__", None)
        if isinstance(current, Mapping):
            pending.extend(key for key in current if not _is_field_name(key))
            pending.extend(current.values())
        elif isinstance(current, list | tuple | set | frozenset):
            pending.extend(current)
        elif isinstance(attributes, dict) and attributes:
            pending.extend(attributes.values())
        else:
            yield text_of(current)


def _repeats_input(message: str, value: object) -> bool:
    """Tell whether a message quotes any whole value of the refused input.

    Args:
        message (str): The validation message.
        value (object): The input the validation refused.

    Returns:
        bool: ``True`` when a value appears in the message, or when the input
        is too large to tell.
    """
    reduced = _comparable(message)
    alone = _short_runs(message)
    for count, text in enumerate(_input_texts(value)):
        if count >= _MAX_INPUT_VALUES:
            return True
        needle = _comparable(text)
        if needle:
            short = len(needle) < _SHORT_VALUE
            if needle in (alone if short else reduced):
                return True
        elif text.strip() and text.strip() in message:
            return True
    return False


def _one_line(text: str) -> str:
    """Keep a text on a single log line.

    Args:
        text (str): The text.

    Returns:
        str: The text with every run of whitespace as one space.
    """
    return " ".join(text.split())


def _describe_entry(entry: Mapping[str, object]) -> str:
    """Write one entry of ``errors()`` without its input or context.

    Args:
        entry (Mapping[str, object]): The entry.

    Returns:
        str: ``loc: message [type]``.
    """
    kind = str(entry.get("type", ""))
    message = _one_line(str(entry.get("msg", "")))
    if kind not in _TEMPLATE_ERROR_TYPES and _repeats_input(
        message, entry.get("input")
    ):
        message = WITHHELD_VALIDATION_MESSAGE
    loc: object = entry.get("loc", ())
    parts: Iterable[object] = loc if isinstance(loc, list | tuple) else (loc,)
    where = _one_line(".".join(str(part) for part in parts))
    return f"{where}: {message} [{kind}]" if where else f"{message} [{kind}]"


def describe_validation_errors(
    errors: Iterable[Mapping[str, object]],
    *,
    title: str | None = None,
) -> str:
    """Summarize the entries of ``errors()`` without the refused values.

    Ported from tempest-common's ``describe_validation_errors``. Each entry
    keeps ``loc``, ``msg`` and ``type``; ``input`` and ``ctx`` are left out,
    because both carry the value. A message written by a validator of the
    application (``raise ValueError(...)``) is withheld when it quotes a
    value of the input. One that quotes only a piece of it is kept.

    Args:
        errors (Iterable[Mapping[str, object]]): The entries.
        title (str | None): What was being validated, such as the schema name.

    Returns:
        str: One line, such as ``UserCreateSchema: 1 validation error;
        password: String should have at least 8 characters
        [string_too_short]``.
    """
    entries: list[Mapping[str, object]] = list(errors)
    count = f"{len(entries)} validation error{'' if len(entries) == 1 else 's'}"
    parts: list[str] = [f"{title}: {count}" if title else count]
    described = entries[:MAX_DESCRIBED_ERRORS]
    parts.extend(_describe_entry(entry) for entry in described)
    if len(entries) > len(described):
        parts.append(f"and {len(entries) - len(described)} more")
    return "; ".join(parts)


__all__: list[str] = [
    "MAX_DESCRIBED_ERRORS",
    "WITHHELD_VALIDATION_MESSAGE",
    "describe_validation_errors",
    "text_of",
]
