"""Human-friendly cron helpers - schedule periodic tasks without cron syntax.

Cron expressions like ``"0 9 * * MON-FRI"`` are terse and error-prone.
This module lets you schedule the common cases by name instead:

* :class:`CronEnum` - ready-made expressions (``CronEnum.EVERY_WEEKDAY_9AM``).
* :class:`CronOffsetEnum` - timezone offsets by place (``CronOffsetEnum.BRASILIA``)
  so you never hand-write ``"-03:00"``.
* :class:`WeekdayEnum` - day-of-week tokens (``WeekdayEnum.MON``).
* Builder functions - :func:`daily`, :func:`weekdays`, :func:`hourly`,
  :func:`every_n_minutes`, … - for parameterized schedules.

Every builder returns a plain cron string, so it drops straight into
``@tq.cron(...)`` / ``AsyncTaskScheduler.cron(...)``::

    from tempest_fastapi_sdk.tasks import CronEnum, CronOffsetEnum, daily

    @tq.cron(CronEnum.EVERY_WEEKDAY_9AM, cron_offset=CronOffsetEnum.BRASILIA)
    async def daily_digest() -> None: ...

    @tq.cron(daily(hour=9), cron_offset=CronOffsetEnum.BRASILIA)   # same thing
    async def other_digest() -> None: ...

The module has **no** third-party dependency, so it imports without the
``[tasks]`` extra.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from datetime import timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tempest_fastapi_sdk.core import BaseStrEnum

_NUMERIC_OFFSET_RE: Final[re.Pattern[str]] = re.compile(r"^([+-])(\d{2}):(\d{2})$")
"""Matches the ``"±HH:MM"`` offsets :class:`CronOffsetEnum` hands out."""

_CRON_FIELDS: Final[tuple[tuple[str, int, int], ...]] = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day of month", 1, 31),
    ("month", 1, 12),
    ("day of week", 0, 6),
)
"""Name and inclusive range of each of the five fields, in order.

Ported from pycron's ``is_now``, which TaskIQ's scheduler calls on every
tick: day of week counts Sunday as ``0`` and never matches ``7``.
"""

_DAY_OF_WEEK_INDEX: Final[int] = 4
"""Position of the day-of-week field, the only one that takes names."""

_DAY_NUMBERS: Final[dict[str, int]] = {
    name.lower(): number
    for names in (calendar.day_name, calendar.day_abbr)
    for number, name in enumerate((*names[6:], *names[:6]))
}
"""Weekday names pycron resolves in the day-of-week field, Sunday ``0``.

Ported from pycron's ``DAY_NAMES`` and ``DAY_ABBRS``: full and
three-letter names, compared case-insensitively.
"""

_CRON_STEP_RE: Final[re.Pattern[str]] = re.compile(r"^\*/(\d+)$", re.ASCII)
"""Matches ``*/S``, the stepped wildcard."""

_CRON_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\w+)-(\w+)(?:/(\d+))?$", re.ASCII
)
"""Matches ``A-B`` and ``A-B/S``."""


class WeekdayEnum(BaseStrEnum):
    """Day-of-week tokens for the cron day-of-week field.

    Members carry the three-letter cron token (``"MON"`` … ``"SUN"``) so
    they read clearly in a schedule and drop straight into the builder
    functions.
    """

    MON = "MON"
    TUE = "TUE"
    WED = "WED"
    THU = "THU"
    FRI = "FRI"
    SAT = "SAT"
    SUN = "SUN"


class CronOffsetEnum(BaseStrEnum):
    """Timezone offsets for ``cron_offset``, by place instead of digits.

    A cron expression is anchored to UTC unless you pass an offset. Pick
    the member for your region instead of hand-writing ``"-03:00"``:

    * ``UTC`` - ``+00:00``.
    * ``BRASILIA`` - ``-03:00`` (BRT; most of Brazil, incl. SP/RJ/DF).
    * ``FERNANDO_DE_NORONHA`` - ``-02:00``.
    * ``MANAUS`` - ``-04:00`` (Amazonas / Mato Grosso).
    * ``ACRE`` - ``-05:00`` (Acre / western Amazonas).
    """

    UTC = "+00:00"
    BRASILIA = "-03:00"
    FERNANDO_DE_NORONHA = "-02:00"
    MANAUS = "-04:00"
    ACRE = "-05:00"


class CronEnum(BaseStrEnum):
    """Ready-made cron expressions for the most common schedules.

    Pass a member straight to ``@tq.cron(...)`` - it *is* a cron string,
    so no conversion is needed. For anything parameterized (a specific
    hour, weekday, day of month) use the builder functions instead.
    """

    EVERY_MINUTE = "* * * * *"
    EVERY_5_MINUTES = "*/5 * * * *"
    EVERY_10_MINUTES = "*/10 * * * *"
    EVERY_15_MINUTES = "*/15 * * * *"
    EVERY_30_MINUTES = "*/30 * * * *"
    HOURLY = "0 * * * *"
    DAILY_MIDNIGHT = "0 0 * * *"
    DAILY_NOON = "0 12 * * *"
    DAILY_9AM = "0 9 * * *"
    EVERY_WEEKDAY_9AM = "0 9 * * MON-FRI"
    EVERY_MONDAY = "0 0 * * MON"
    FIRST_OF_MONTH = "0 0 1 * *"


def _check(value: int, low: int, high: int, name: str) -> int:
    """Return ``value`` if within ``[low, high]``, else raise.

    Args:
        value (int): The value to validate.
        low (int): Inclusive lower bound.
        high (int): Inclusive upper bound.
        name (str): Field name, used in the error message.

    Returns:
        int: The validated value.

    Raises:
        ValueError: When ``value`` is out of range.
    """
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}, got {value}")
    return value


def _dow(day: WeekdayEnum | str) -> str:
    """Return the cron day-of-week token for ``day``.

    Args:
        day (WeekdayEnum | str): A :class:`WeekdayEnum` member or a raw token
            (``"MON"``, ``"MON-FRI"``, ``"1"`` …).

    Returns:
        str: The day-of-week token as a plain string.
    """
    return day.value if isinstance(day, WeekdayEnum) else str(day)


def every_minute() -> str:
    """Return a cron expression firing every minute (``"* * * * *"``).

    Returns:
        str: The cron expression.
    """
    return "* * * * *"


def every_n_minutes(n: int) -> str:
    """Return a cron expression firing every ``n`` minutes.

    Args:
        n (int): The minute step, ``1``-``59``.

    Returns:
        str: e.g. ``"*/5 * * * *"`` for ``n=5``.

    Raises:
        ValueError: When ``n`` is outside ``1``-``59``.
    """
    return f"*/{_check(n, 1, 59, 'n')} * * * *"


def hourly(minute: int = 0) -> str:
    """Return a cron expression firing once an hour at ``minute``.

    Args:
        minute (int): Minute past the hour, ``0``-``59``.

    Returns:
        str: e.g. ``"30 * * * *"`` for ``minute=30``.

    Raises:
        ValueError: When ``minute`` is out of range.
    """
    return f"{_check(minute, 0, 59, 'minute')} * * * *"


def daily(hour: int = 0, minute: int = 0) -> str:
    """Return a cron expression firing once a day at ``hour:minute``.

    Args:
        hour (int): Hour of day, ``0``-``23``.
        minute (int): Minute past the hour, ``0``-``59``.

    Returns:
        str: e.g. ``"0 9 * * *"`` for ``hour=9``.

    Raises:
        ValueError: When ``hour`` / ``minute`` is out of range.
    """
    return f"{_check(minute, 0, 59, 'minute')} {_check(hour, 0, 23, 'hour')} * * *"


def weekly(day: WeekdayEnum | str, hour: int = 0, minute: int = 0) -> str:
    """Return a cron expression firing once a week on ``day`` at ``hour:minute``.

    Args:
        day (WeekdayEnum | str): The weekday (``WeekdayEnum.MON`` or a raw token).
        hour (int): Hour of day, ``0``-``23``.
        minute (int): Minute past the hour, ``0``-``59``.

    Returns:
        str: e.g. ``"0 9 * * MON"``.

    Raises:
        ValueError: When ``hour`` / ``minute`` is out of range.
    """
    m = _check(minute, 0, 59, "minute")
    h = _check(hour, 0, 23, "hour")
    return f"{m} {h} * * {_dow(day)}"


def weekdays(hour: int = 0, minute: int = 0) -> str:
    """Return a cron expression firing Mon-Fri at ``hour:minute``.

    Args:
        hour (int): Hour of day, ``0``-``23``.
        minute (int): Minute past the hour, ``0``-``59``.

    Returns:
        str: e.g. ``"0 9 * * MON-FRI"``.

    Raises:
        ValueError: When ``hour`` / ``minute`` is out of range.
    """
    m = _check(minute, 0, 59, "minute")
    h = _check(hour, 0, 23, "hour")
    return f"{m} {h} * * MON-FRI"


def weekends(hour: int = 0, minute: int = 0) -> str:
    """Return a cron expression firing Sat-Sun at ``hour:minute``.

    Args:
        hour (int): Hour of day, ``0``-``23``.
        minute (int): Minute past the hour, ``0``-``59``.

    Returns:
        str: e.g. ``"0 9 * * SAT,SUN"``.

    Raises:
        ValueError: When ``hour`` / ``minute`` is out of range.
    """
    m = _check(minute, 0, 59, "minute")
    h = _check(hour, 0, 23, "hour")
    return f"{m} {h} * * SAT,SUN"


def monthly(day: int = 1, hour: int = 0, minute: int = 0) -> str:
    """Return a cron expression firing once a month on ``day`` at ``hour:minute``.

    Args:
        day (int): Day of month, ``1``-``31``.
        hour (int): Hour of day, ``0``-``23``.
        minute (int): Minute past the hour, ``0``-``59``.

    Returns:
        str: e.g. ``"0 0 1 * *"`` for the first of the month at midnight.

    Raises:
        ValueError: When ``day`` / ``hour`` / ``minute`` is out of range.
    """
    m = _check(minute, 0, 59, "minute")
    h = _check(hour, 0, 23, "hour")
    d = _check(day, 1, 31, "day")
    return f"{m} {h} {d} * *"


def _cron_value(token: str, field: int, *, names: bool) -> int:
    """Return the integer ``token`` stands for in cron field ``field``.

    Args:
        token (str): A number, or a weekday name when ``names`` is set.
        field (int): Index into :data:`_CRON_FIELDS`.
        names (bool): Whether weekday names are accepted here.

    Returns:
        int: The value, within the field's range.

    Raises:
        ValueError: When ``token`` is neither a number nor an accepted
            name, or falls outside the field's range.
    """
    name, low, high = _CRON_FIELDS[field]
    if names and token.lower() in _DAY_NUMBERS:
        return _DAY_NUMBERS[token.lower()]
    if not token.isascii() or not token.isdigit():
        accepted: str = "a number or a weekday name" if names else "a number"
        raise ValueError(f"{name} field: {token!r} is not {accepted}")
    return _check(int(token), low, high, f"{name} field value")


def _cron_step(token: str, field: int) -> int:
    """Return the step ``token`` declares, refusing ``0``.

    Args:
        token (str): The digits after ``/``.
        field (int): Index into :data:`_CRON_FIELDS`.

    Returns:
        int: The step, at least ``1``.

    Raises:
        ValueError: When the step is ``0``.
    """
    step: int = int(token)
    if step < 1:
        raise ValueError(
            f"{_CRON_FIELDS[field][0]} field: step must be at least 1, got {step}"
        )
    return step


def _check_cron_item(item: str, field: int) -> None:
    """Validate one comma-separated item of cron field ``field``.

    Accepts the forms pycron evaluates: ``N``, ``A-B``, ``A-B/S`` and
    ``*/S``, with weekday names in the day-of-week field except inside a
    stepped range, where pycron parses the start as a number and the item
    never matches.

    Args:
        item (str): The item, already stripped.
        field (int): Index into :data:`_CRON_FIELDS`.

    Raises:
        ValueError: When the item has none of those forms, a value is out
            of range, a step is ``0``, or a range runs backwards.
    """
    name: str = _CRON_FIELDS[field][0]
    names: bool = field == _DAY_OF_WEEK_INDEX
    step_match: re.Match[str] | None = _CRON_STEP_RE.fullmatch(item)
    if step_match is not None:
        _cron_step(step_match.group(1), field)
        return
    range_match: re.Match[str] | None = _CRON_RANGE_RE.fullmatch(item)
    if range_match is not None:
        start_token, end_token, step_token = range_match.groups()
        stepped: bool = step_token is not None
        start: int = _cron_value(start_token, field, names=names and not stepped)
        end: int = _cron_value(end_token, field, names=names)
        if stepped:
            _cron_step(step_token, field)
        if start > end:
            raise ValueError(
                f"{name} field: range {item!r} runs backwards, which the "
                f"scheduler does not wrap; list the values instead (e.g. "
                f"'SAT,SUN')"
            )
        return
    if "/" in item or "-" in item or item == "*":
        raise ValueError(f"{name} field: {item!r} is not one of N, A-B, A-B/S or */S")
    _cron_value(item, field, names=names)


def validate_cron(expr: str) -> str:
    """Return ``expr`` once it is a cron expression the scheduler can run.

    TaskIQ's scheduler evaluates cron with ``pycron.is_now`` on every
    tick and guards the call with ``except ValueError`` only (measured on
    taskiq 0.12.6 and pycron 3.2.0). A zero step (``"*/0 * * * *"``)
    raises ``ZeroDivisionError`` there, which escapes the guard and ends
    the scheduler loop: every schedule in the process stops firing, not
    only the broken one. Other mistakes are quieter: pycron reads
    ``"60 * * * *"``, ``"* * * JAN *"`` or ``"* * * * 7"`` without error
    and simply never matches. Checking here moves every one of those to
    declaration time, where the traceback names the caller.

    The accepted grammar is what pycron evaluates: five fields separated
    by single spaces (minute ``0``-``59``, hour ``0``-``23``, day of
    month ``1``-``31``, month ``1``-``12``, day of week ``0``-``6`` with
    Sunday as ``0``); each field is ``*`` or a comma-separated list of
    ``N``, ``A-B``, ``A-B/S`` or ``*/S`` with ``S >= 1`` and ``A <= B``;
    the day of week also takes weekday names (``MON``, ``monday``)
    outside stepped ranges. Month names, ``7`` for Sunday, ``L``, ``#``,
    ``?`` and macros such as ``@daily`` are refused because pycron does
    not evaluate them.

    Args:
        expr (str): The cron expression, or a :class:`CronEnum` member.

    Returns:
        str: ``expr`` unchanged.

    Raises:
        ValueError: When ``expr`` is not a string or does not follow the
            grammar above; the message names the field and the token.
    """
    if not isinstance(expr, str):
        raise ValueError(f"cron expression must be a string, got {type(expr).__name__}")
    fields: list[str] = expr.split(" ")
    if len(fields) != len(_CRON_FIELDS) or any(not part for part in fields):
        raise ValueError(
            f"cron expression {expr!r} must have exactly 5 fields separated "
            f"by single spaces (minute hour day-of-month month day-of-week)"
        )
    for index, part in enumerate(fields):
        if part == "*":
            continue
        for item in part.split(","):
            try:
                _check_cron_item(item, index)
            except ValueError as exc:
                raise ValueError(f"cron expression {expr!r}: {exc}") from None
    return expr


def normalize_cron_offset(value: str | timedelta) -> str | timedelta:
    """Return ``cron_offset`` in the form TaskIQ actually applies.

    TaskIQ reads ``cron_offset`` two different ways
    (``taskiq/cli/scheduler/run.py``, measured on taskiq 0.12.6): a
    :class:`~datetime.timedelta` is *added* to the current time, while a
    :class:`str` is handed to :class:`zoneinfo.ZoneInfo` as an IANA key.
    A numeric string such as ``"-03:00"`` is therefore not a key at all,
    and reaches the scheduler loop as ``ZoneInfoNotFoundError`` — which
    the loop does not catch (its ``except`` covers ``CronValueError``
    only), so it stops scheduling for **every** task in the process, not
    just the one that declared the offset.

    So the numeric forms this SDK hands out (:class:`CronOffsetEnum`) are
    converted to the ``timedelta`` TaskIQ applies, and any other string
    is resolved as an IANA key here, at declaration time, where the
    traceback still names the caller.

    A fixed offset also needs no time zone database, which an IANA key
    does: on an image without one, ``ZoneInfo("UTC")`` already raises.

    Args:
        value (str | timedelta): A :class:`CronOffsetEnum` member, a
            ``"±HH:MM"`` offset, an IANA key
            (``"America/Sao_Paulo"``), or a
            :class:`~datetime.timedelta`.

    Returns:
        str | timedelta: A ``timedelta`` for the numeric forms, or the
        IANA key unchanged once it is known to resolve.

    Raises:
        ValueError: When ``value`` is a string that is neither a
            ``"±HH:MM"`` offset nor a resolvable time zone key.
    """
    if isinstance(value, timedelta):
        return value

    text: str = str(value)
    match: re.Match[str] | None = _NUMERIC_OFFSET_RE.fullmatch(text)
    if match is not None:
        sign, hours, minutes = match.groups()
        delta: timedelta = timedelta(hours=int(hours), minutes=int(minutes))
        return -delta if sign == "-" else delta

    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"cron_offset {text!r} is neither a '±HH:MM' offset nor a time "
            f"zone key this interpreter can resolve. Pass a CronOffsetEnum "
            f"member or a '±HH:MM' string for a fixed offset, or an IANA "
            f"key such as 'America/Sao_Paulo' to follow daylight saving — "
            f"the latter needs a time zone database on the image, so a "
            f"slim one has to install the 'tzdata' package."
        ) from exc
    return text


def normalize_schedule(spec: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return ``spec`` with every entry's ``cron`` checked and offset normalized.

    Applies :func:`validate_cron` to each entry's ``cron`` and
    :func:`normalize_cron_offset` to each entry that declares an offset,
    so a raw schedule spec reaches the broker in a form TaskIQ's
    scheduler loop can evaluate without stopping. Entries are
    shallow-copied, leaving the caller's list and dicts untouched.

    Args:
        spec (Iterable[dict[str, Any]]): Schedule entries, each carrying
            one of ``cron``, ``interval`` or ``time``, and optionally
            ``cron_offset``.

    Returns:
        list[dict[str, Any]]: The normalized entries, in order.

    Raises:
        ValueError: When an entry's ``cron`` is not an expression
            :func:`validate_cron` accepts, or its ``cron_offset`` is a
            string that is neither a ``"±HH:MM"`` offset nor a resolvable
            time zone key.
    """
    normalized: list[dict[str, Any]] = []
    for entry in spec:
        copied: dict[str, Any] = dict(entry)
        cron: Any = copied.get("cron")
        if cron is not None:
            validate_cron(cron)
        offset: Any = copied.get("cron_offset")
        if offset is not None:
            copied["cron_offset"] = normalize_cron_offset(offset)
        normalized.append(copied)
    return normalized


__all__: list[str] = [
    "CronEnum",
    "CronOffsetEnum",
    "WeekdayEnum",
    "daily",
    "every_minute",
    "every_n_minutes",
    "hourly",
    "monthly",
    "normalize_cron_offset",
    "normalize_schedule",
    "validate_cron",
    "weekdays",
    "weekends",
    "weekly",
]
