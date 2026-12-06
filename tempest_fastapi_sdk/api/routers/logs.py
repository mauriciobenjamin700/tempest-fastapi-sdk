"""Structured log-reading endpoint backed by the on-disk JSON files."""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, params
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from tempest_fastapi_sdk.api.dependencies.auth import make_token_dependency
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.core.logging import (
    HTTP_500_LOG_FILE,
    LEVEL_LOG_FILES,
)
from tempest_fastapi_sdk.schemas.logs import (
    LogEntrySchema,
    LogFilesClearedSchema,
)
from tempest_fastapi_sdk.schemas.pagination import BasePaginationSchema

logger = logging.getLogger(__name__)

LogSource = Literal[
    "all",
    "debug",
    "info",
    "warning",
    "error",
    "critical",
    "500",
]
"""Selectable log source for the ``/logs`` endpoint.

``"all"`` merges every per-level file (excluding ``500.log`` to avoid
duplicating ``error.log`` rows); the rest map to a single file.
"""

DEFAULT_MAX_RECORDS_PER_FILE: int = 20_000
"""How many of the newest records are read from each log file per request.

A bound is required, not tuning: without one the endpoint materialized every
line of every selected file before paginating, so a service whose log
directory had grown to gigabytes answered with a dead worker. 20k records per
file is far past any page a caller can reach (the largest page is
``max_page_size``) while keeping the read a bounded, predictable cost.
"""

_LEVEL_FILE_BY_NAME: dict[str, str] = {
    logging.getLevelName(levelno).lower(): filename
    for levelno, filename in LEVEL_LOG_FILES.items()
}


_NUMBERED_BACKUP = re.compile(r"^\d+$")
"""Suffix ``RotatingFileHandler`` gives a backup: ``info.log.1``, ``.2``..."""

_TIMED_BACKUP = re.compile(r"^\d{4}-\d{2}-\d{2}(?:_\d{2}(?:-\d{2}(?:-\d{2})?)?)?$")
"""Suffix ``TimedRotatingFileHandler`` gives a backup.

Ported from the ``suffix`` formats of
``logging.handlers.TimedRotatingFileHandler.__init__`` (CPython 3.13):
``%Y-%m-%d_%H-%M-%S`` for ``S``, ``%Y-%m-%d_%H-%M`` for ``M``,
``%Y-%m-%d_%H`` for ``H`` and ``%Y-%m-%d`` for ``D``, ``MIDNIGHT`` and
``W0``-``W6``. Anchored on both ends so ``info.log.gz`` or an editor's
``info.log.swp`` is never read as a backup.
"""


def rotated_log_files(path: str | Path) -> list[Path]:
    """List the rotated backups of one log file, newest first.

    :func:`~tempest_fastapi_sdk.configure_logging` rotates either by size
    (``info.log.1`` is the newest backup, higher numbers are older) or by
    time (``info.log.2026-10-20``, ``info.log.2026-10-20_13`` for hourly
    rotation; later dates are newer). Both shapes are listed, so a reader
    sees the same history whichever mode wrote it — and a directory that
    switched modes keeps showing the files the old mode left behind.

    Order is by modification time, newest first, which is correct across
    both naming schemes; files with the same modification time fall back
    to the scheme's own order (lower number first, later date first).

    Args:
        path (str | Path): The live log file (``logs/info.log``). It does
            not need to exist.

    Returns:
        list[Path]: The existing backups, newest first. Empty when the
        directory or the backups do not exist.
    """
    live = Path(path)
    parent = live.parent
    if not parent.is_dir():
        return []
    prefix = f"{live.name}."
    found: list[tuple[float, int, str, Path]] = []
    for candidate in parent.iterdir():
        name = candidate.name
        if not name.startswith(prefix):
            continue
        suffix = name[len(prefix) :]
        if _NUMBERED_BACKUP.fullmatch(suffix):
            rank = int(suffix)
            tiebreak = ""
        elif _TIMED_BACKUP.fullmatch(suffix):
            rank = 0
            tiebreak = suffix
        else:
            continue
        try:
            if not candidate.is_file():
                continue
            mtime = candidate.stat().st_mtime
        except OSError:
            continue
        found.append((mtime, rank, tiebreak, candidate))
    found.sort(key=lambda item: (-item[0], item[1], _reverse_key(item[2])))
    return [item[3] for item in found]


def _reverse_key(value: str) -> tuple[int, ...]:
    """Sort key that orders strings descending inside an ascending sort.

    Args:
        value (str): The string to invert.

    Returns:
        tuple[int, ...]: Negated code points, so a later date sorts first.
    """
    return tuple(-ord(char) for char in value)


def _parse_timestamp(value: str) -> datetime | None:
    """Parse an ISO-8601 ``...Z`` timestamp to an aware ``datetime``.

    A timestamp without an offset (written by another process, not by the
    SDK formatter) is read as UTC, like the ``start`` / ``end`` bounds in
    :func:`_as_aware`. Returning it naive made the bound comparison raise
    ``TypeError`` and the whole ``GET /logs`` page answer ``500`` (#1028).

    Args:
        value (str): The timestamp string from a log record.

    Returns:
        datetime | None: The parsed, offset-aware datetime, or ``None``
        when the value is missing or malformed.
    """
    if not value:
        return None
    try:
        return _as_aware(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _as_aware(moment: datetime) -> datetime:
    """Return ``moment`` in UTC, assuming UTC when it carries no offset.

    The ``start`` / ``end`` query parameters arrive through Pydantic, which
    accepts an offset-free value like ``2026-01-01T00:00:00`` and hands back
    a **naive** datetime. Log timestamps are always aware (the formatter
    writes ``...Z``), and comparing the two raises ``TypeError: can't
    compare offset-naive and offset-aware datetimes`` — an HTTP 500 on what
    is really a well-formed request. Reading a bare timestamp as UTC is the
    only interpretation consistent with the records it filters.

    Args:
        moment (datetime): The bound supplied by the caller.

    Returns:
        datetime: The same instant, guaranteed offset-aware.
    """
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment


def is_log_dir_unset(log_dir: str | Path) -> bool:
    """Return whether ``log_dir`` is the empty string that disables files.

    ``configure_logging(log_dir="")`` (and ``LOG_DIR=""``) means "no file
    logging". Handed to :class:`~pathlib.Path`, the same empty string
    becomes ``.``, the current working directory — so a reader would list
    whatever ``*.log`` sits there, and a clear would truncate it. Only a
    ``str`` can be empty this way; a ``Path`` was built deliberately.

    Args:
        log_dir (str | Path): The configured directory.

    Returns:
        bool: ``True`` for an empty or whitespace-only string.
    """
    return isinstance(log_dir, str) and not log_dir.strip()


def _require_log_dir(log_dir: str | Path, *, caller: str) -> Path:
    """Turn ``log_dir`` into a path, refusing the empty string.

    Args:
        log_dir (str | Path): The configured directory.
        caller (str): Function name for the error message.

    Returns:
        Path: The directory.

    Raises:
        ValueError: When ``log_dir`` is an empty or whitespace-only string.
    """
    if is_log_dir_unset(log_dir):
        raise ValueError(
            f"{caller}: log_dir is empty, which means file logging is off; "
            f"refusing to use the current working directory instead"
        )
    return Path(log_dir)


def resolve_log_files(
    log_dir: str | Path,
    source: LogSource,
    *,
    include_http_500: bool = False,
) -> list[Path]:
    """Resolve which files a ``source`` selector points at.

    Public because the mapping from a level name to a file name is the
    SDK's layout decision, not the caller's: a service that wants to
    truncate, archive, ship or count these files was re-deriving
    ``{"info": "info.log", ...}`` from :data:`LEVEL_LOG_FILES` by hand,
    and that copy drifts the day a level is added.

    ``include_http_500`` is the one place the two callers disagree.
    Reading ``"all"`` must **not** include ``500.log``, because every
    record in it is also in ``error.log`` and the page would list it
    twice. Truncating ``"all"`` must include it, because a clear that
    silently left the 500 stream behind is the surprising outcome.

    Args:
        log_dir (str | Path): Directory holding the log files.
        source (LogSource): The requested source selector.
        include_http_500 (bool): Whether ``"all"`` also covers
            ``500.log``. Ignored for every other selector.

    Returns:
        list[Path]: The files the selector covers, existing or not —
        callers decide whether a missing file is skipped or created.

    Raises:
        ValueError: When ``log_dir`` is an empty string (file logging
            off), which :class:`~pathlib.Path` would turn into the current
            working directory.
    """
    base = _require_log_dir(log_dir, caller="resolve_log_files")
    if source == "all":
        names = list(LEVEL_LOG_FILES.values())
        if include_http_500:
            names.append(HTTP_500_LOG_FILE)
        return [base / filename for filename in names]
    if source == "500":
        return [base / HTTP_500_LOG_FILE]
    return [base / _LEVEL_FILE_BY_NAME[source]]


def _is_log_record(parsed: object) -> bool:
    """Return whether a parsed JSON line is a record ``GET /logs`` can serve.

    The check is :class:`LogEntrySchema` itself, so a record that passes here
    is one the router can turn into a response item. Before #1028 the shape
    was only checked when the page was built, and one record without
    ``logger`` (or with a numeric ``level``) failed the whole page with
    ``500``.

    Args:
        parsed (object): The value ``json.loads`` produced for one line.

    Returns:
        bool: ``True`` when ``parsed`` is an object that validates as a
        :class:`LogEntrySchema`.
    """
    if not isinstance(parsed, dict):
        return False
    try:
        LogEntrySchema.model_validate(parsed)
    except ValidationError:
        return False
    return True


@dataclass(slots=True)
class _FileRead:
    """What :func:`_read_newest` got out of one physical file.

    Attributes:
        kept (list[dict[str, Any]]): The newest valid records, oldest first.
        seen (int): How many valid records the file holds in total.
        skipped (int): Non-blank lines that were not a valid record: not
            JSON, not an object, or not a :class:`LogEntrySchema`.
    """

    kept: list[dict[str, Any]]
    seen: int
    skipped: int


def _read_newest(path: Path, limit: int) -> _FileRead:
    """Read the newest ``limit`` JSON records of one physical file.

    The file is decoded as UTF-8 with ``errors="replace"``: a byte that is
    not UTF-8 becomes ``U+FFFD`` instead of raising ``UnicodeDecodeError``
    for the whole request (#1028). Replacing beats dropping the line because
    such a byte almost always sits inside a string value (a message written
    by a process in another encoding); the record stays readable and the
    replacement character shows where the damage is. A byte that breaks the
    JSON structure still fails ``json.loads`` and the line is skipped.

    Args:
        path (Path): The file to read.
        limit (int): How many of its newest records to keep.

    Returns:
        _FileRead: The kept records, the valid-record count and the number
        of lines skipped as invalid.
    """
    window: deque[dict[str, Any]] = deque(maxlen=limit)
    seen = 0
    skipped = 0
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if not _is_log_record(parsed):
                skipped += 1
                continue
            seen += 1
            window.append(parsed)
    return _FileRead(kept=list(window), seen=seen, skipped=skipped)


def _read_entries(
    files: list[Path],
    *,
    max_records_per_file: int = DEFAULT_MAX_RECORDS_PER_FILE,
) -> tuple[list[dict[str, Any]], bool, int]:
    """Read and JSON-parse the newest lines of each log in ``files``.

    Each path is a live log file; its rotated backups
    (:func:`rotated_log_files`, size- or time-based) are read after it,
    newest first, so the history a rotation moved aside is not lost to
    the reader. Missing files are skipped silently; lines that are not a
    valid record (see :func:`_read_newest`) are skipped and counted, so a
    single corrupt line never breaks the endpoint.

    The cap holds per live file **including its backups**: at most
    ``max_records_per_file`` records come out of ``info.log`` and all of
    ``info.log.*`` together, streamed through a bounded
    :class:`collections.deque`, and older backups are not opened once the
    cap is reached. The endpoint sorts newest-first and paginates, so
    older records were never reachable anyway — but reading the whole
    history to find that out meant a service with a multi-gigabyte log
    directory pinned that much memory per request, and the worker died
    before answering. Seven daily backups would otherwise multiply that
    by eight.

    Args:
        files (list[Path]): The live log files to read.
        max_records_per_file (int): Cap on records kept per live file,
            its backups included.

    Returns:
        tuple[list[dict[str, Any]], bool, int]: The parsed records across
        all files, whether any file was truncated by the cap — the caller
        surfaces that so a partial view never reads as a complete one — and
        how many lines of the files read were skipped as invalid.
    """
    entries: list[dict[str, Any]] = []
    truncated = False
    skipped = 0
    for live in files:
        family = (
            [live, *rotated_log_files(live)]
            if live.exists()
            else rotated_log_files(live)
        )
        remaining = max_records_per_file
        for index, file_path in enumerate(family):
            if remaining <= 0:
                truncated = True
                break
            try:
                read = _read_newest(file_path, remaining)
            except FileNotFoundError:
                continue
            skipped += read.skipped
            entries.extend(read.kept)
            remaining -= len(read.kept)
            if read.seen > len(read.kept):
                truncated = True
                break
            if remaining <= 0 and index + 1 < len(family):
                truncated = True
                break
    return entries, truncated, skipped


_MARKDOWN_CONTEXT_KEYS: tuple[str, ...] = (
    "path",
    "method",
    "status_code",
    "request_id",
    "http_500",
)
"""Record keys promoted to the summary table of an exported entry.

The formatter writes ``extra={...}`` fields as top-level keys, so a record
carries whatever the emitting call site attached. These are the ones worth
seeing first when reading a failure: what was requested and which correlation id
to grep for. Everything else still ships under "Other fields", so nothing an
application logged is lost in the export.
"""

_RESERVED_KEYS: frozenset[str] = frozenset(
    {"timestamp", "level", "logger", "name", "message", "exception"}
)
"""Keys rendered outside the extra-fields section, so they are not repeated."""


def _entry_to_markdown(entry: dict[str, Any], *, index: int) -> list[str]:
    """Render one log record as markdown lines.

    A traceback goes into a fenced block so it survives a paste into an issue
    with its indentation intact — which is the whole point of the export, since
    a traceback pasted as prose is unreadable.

    Args:
        entry (dict[str, Any]): The parsed log record.
        index (int): 1-based position in the export, used as the heading number
            so entries stay referenceable ("see #3") in a review thread.

    Returns:
        list[str]: The markdown lines for this record.
    """
    level = str(entry.get("level", "—"))
    timestamp = str(entry.get("timestamp", "—"))
    logger_name = str(entry.get("logger", entry.get("name", "—")))
    lines = [
        f"### {index}. `{level}` · {timestamp}",
        "",
        f"- **Logger:** `{logger_name}`",
        f"- **Message:** {entry.get('message', '')}",
    ]
    for key in _MARKDOWN_CONTEXT_KEYS:
        if key in entry and entry[key] is not None:
            lines.append(f"- **{key}:** `{entry[key]}`")

    extras = {
        key: value
        for key, value in entry.items()
        if key not in _RESERVED_KEYS and key not in _MARKDOWN_CONTEXT_KEYS
    }
    if extras:
        lines.append(
            "- **Other fields:** "
            + ", ".join(f"`{key}={value}`" for key, value in sorted(extras.items()))
        )

    traceback_text = entry.get("exception")
    if traceback_text:
        lines.extend(["", "```pytb", str(traceback_text).rstrip(), "```"])
    lines.append("")
    return lines


def render_entries_markdown(
    entries: list[dict[str, Any]],
    *,
    source: str = "all",
    query: str | None = None,
    truncated_from: int | None = None,
) -> str:
    """Render log records as a markdown document ready to paste into an issue.

    Built for the "a 500 happened, hand me the trace" loop: the on-disk records
    already carry the formatted traceback under ``exception`` (the SDK's
    exception handlers log with ``exc_info=True``), but reading it out of a
    paginated HTML table or a JSON blob is painful. This lays each record out
    with its context fields and puts the traceback in a fenced ``pytb`` block.

    Args:
        entries (list[dict[str, Any]]): The records to render, in the order they
            should appear (the callers pass newest-first).
        source (str): The log source the export came from, echoed in the header
            so a pasted document says what it is.
        query (str | None): The message filter that produced the selection, also
            echoed — an export of a filtered view is otherwise indistinguishable
            from a complete one.
        truncated_from (int | None): When the selection was capped, the total
            number of matching records. Stated in the header rather than left
            implicit, so a partial export never reads as an exhaustive one.

    Returns:
        str: The markdown document. A header is always present, so an empty
            selection still produces something self-describing.
    """
    header = [
        "# Application logs",
        "",
        f"- **Source:** `{source}`",
        f"- **Records:** {len(entries)}",
    ]
    if query:
        header.append(f"- **Message filter:** `{query}`")
    if truncated_from is not None:
        header.append(
            f"- **Truncated:** showing the {len(entries)} most recent of "
            f"{truncated_from} matching records"
        )
    header.append("")

    if not entries:
        header.extend(["_No records matched the current filter._", ""])
        return "\n".join(header)

    body: list[str] = []
    for position, entry in enumerate(entries, start=1):
        body.extend(_entry_to_markdown(entry, index=position))
    return "\n".join(header + body)


def render_entries_json(entries: list[dict[str, Any]]) -> str:
    """Render log records as a pretty-printed JSON array.

    The records are emitted verbatim — every field the application logged,
    traceback included — so the output can be fed to tooling rather than read.
    Non-serializable values fall back to their ``str()`` form so one exotic
    ``extra=`` value cannot fail the whole export.

    Args:
        entries (list[dict[str, Any]]): The records to render.

    Returns:
        str: The JSON document, indented for diff-friendliness.
    """
    return json.dumps(entries, indent=2, ensure_ascii=False, default=str)


@dataclass(frozen=True, slots=True)
class LogReadResult:
    """The outcome of :func:`read_log_entries`.

    Attributes:
        entries (list[dict[str, Any]]): The matching records, already
            filtered and sorted newest first. Each one is the JSON object the
            formatter wrote, verbatim — every ``extra={...}`` key included.
            Empty when nothing matched, or when no selected file exists.
        truncated (bool): Whether at least one selected file held more
            records than ``max_records_per_file``, so its oldest records were
            not read. A partial view must never read as a complete one, so
            callers surface it (the router logs a ``WARNING``).
        skipped (int): Non-blank lines of the files read that were not a
            valid record — not JSON, not an object, or missing a field
            :class:`LogEntrySchema` requires (``timestamp``, ``level``,
            ``logger``, ``message`` as text). They are left out instead of
            failing the read, and the router logs a ``WARNING`` with the
            count.
    """

    entries: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    skipped: int = 0


def read_log_entries(
    log_dir: str | Path,
    source: LogSource = "all",
    *,
    q: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    max_records_per_file: int = DEFAULT_MAX_RECORDS_PER_FILE,
) -> LogReadResult:
    """Read, filter and sort the on-disk JSON logs, newest first.

    The read behind ``GET /logs`` and the admin log page, public so a service
    that needs another response contract does not rewrite it. Rewriting it is
    how the per-file memory bound gets lost: a hand-written reader that loads
    each file whole works on a fresh log directory and kills the worker on a
    multi-gigabyte one.

    Each level file is read together with its rotated backups
    (:func:`rotated_log_files`): ``info.log.1`` under size-based rotation,
    ``info.log.2026-10-20`` under ``configure_logging(rotate_when=...)``.
    Only the newest ``max_records_per_file`` records of each level file,
    backups included, are read through a bounded
    :class:`collections.deque`; ``truncated`` reports when the bound cut a
    file. Missing files are skipped; a line that is not a valid record (not
    JSON, or not a :class:`LogEntrySchema`) is skipped and counted in
    ``skipped``. Files are decoded as UTF-8 with invalid bytes replaced by
    ``U+FFFD``, and a record timestamp without an offset is read as UTC.

    The function is synchronous file I/O. From an ``async`` route, run it off
    the event loop:

    ```python
    result = await asyncio.to_thread(read_log_entries, "logs", "error")
    ```

    Args:
        log_dir (str | Path): Directory holding the log files — the
            ``log_dir`` passed to ``configure_logging``.
        source (LogSource): Which file(s) to read. ``"all"`` merges every
            level and leaves ``500.log`` out, since each of its records is
            also in ``error.log``. Defaults to ``"all"``.
        q (str | None): Case-insensitive substring the message must contain.
        start (datetime | None): Keep records at or after this instant. A
            value without an offset is read as UTC.
        end (datetime | None): Keep records at or before this instant. A
            value without an offset is read as UTC.
        max_records_per_file (int): How many of the newest records are read
            from each level file, its rotated backups included. Defaults to
            :data:`DEFAULT_MAX_RECORDS_PER_FILE`.

    Returns:
        LogReadResult: The matching records, newest first, and whether the
        per-file bound cut any file. An empty ``log_dir`` string (file
        logging off) reads as no files — never as the current directory.
    """
    if is_log_dir_unset(log_dir):
        return LogReadResult()
    files = resolve_log_files(log_dir, source)
    entries, truncated, skipped = _read_entries(
        files, max_records_per_file=max_records_per_file
    )

    lower = _as_aware(start) if start is not None else None
    upper = _as_aware(end) if end is not None else None
    needle = q.lower() if q else None
    filtered: list[dict[str, Any]] = []
    for entry in entries:
        if needle is not None:
            message = str(entry.get("message", "")).lower()
            if needle not in message:
                continue
        if lower is not None or upper is not None:
            moment = _parse_timestamp(str(entry.get("timestamp", "")))
            if moment is None:
                continue
            if lower is not None and moment < lower:
                continue
            if upper is not None and moment > upper:
                continue
        filtered.append(entry)

    filtered.sort(key=lambda item: str(item.get("timestamp", "")), reverse=True)
    return LogReadResult(entries=filtered, truncated=truncated, skipped=skipped)


def clear_log_files(
    log_dir: str | Path,
    source: LogSource = "all",
    *,
    delete_backups: bool = False,
) -> list[str]:
    """Empty the log files a ``source`` selector points at.

    The truncate behind ``DELETE /logs``, public for the same reason as
    :func:`read_log_entries`. Files are **truncated in place**, not unlinked:
    the handlers :func:`tempest_fastapi_sdk.configure_logging` attached hold
    an open descriptor on each path, and deleting the file would leave them
    writing to an inode nothing can read back. A missing file is created
    empty, so the post-condition is the same either way.

    Unlike reading, ``"all"`` covers ``500.log`` as well: a clear that left
    the 500 stream behind is the surprising outcome.

    Rotated backups (:func:`rotated_log_files` — ``info.log.1`` or
    ``info.log.2026-10-20``) are left alone by default, as they always
    were: deleting them is unrecoverable, and a caller that only meant
    "start a clean view" should not lose a week of history. Since
    :func:`read_log_entries` reads them, the page keeps showing the older
    periods after a default clear. Pass ``delete_backups=True`` to remove
    them too — no handler holds them open, so unlinking is safe.

    The function is synchronous file I/O. From an ``async`` route, run it off
    the event loop:

    ```python
    cleared = await asyncio.to_thread(clear_log_files, "logs", "info")
    ```

    Args:
        log_dir (str | Path): Directory holding the log files.
        source (LogSource): Which file(s) to truncate. Defaults to ``"all"``.
        delete_backups (bool): Also delete the rotated backups of each
            file. Defaults to ``False``.

    Returns:
        list[str]: The names of the files that were emptied, in
        :func:`resolve_log_files` order — each followed, under
        ``delete_backups=True``, by the names of the backups deleted next
        to it.

    Raises:
        ValueError: When ``log_dir`` is an empty string (file logging
            off) — truncating the current working directory's files is
            never the intent.
        OSError: When a path cannot be opened for writing, or a backup
            cannot be deleted.
    """
    _require_log_dir(log_dir, caller="clear_log_files")
    paths = resolve_log_files(log_dir, source, include_http_500=True)
    cleared: list[str] = []
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            handle.truncate(0)
        cleared.append(path.name)
        if not delete_backups:
            continue
        for backup in rotated_log_files(path):
            with contextlib.suppress(FileNotFoundError):
                backup.unlink()
            cleared.append(backup.name)
    return cleared


def _as_depends(dependency: Callable[..., Any] | params.Depends) -> params.Depends:
    """Wrap a dependency in ``Depends`` unless it already is one.

    ``dependencies=`` accepts both spellings because FastAPI's own
    ``APIRouter(dependencies=...)`` takes ``Depends(...)`` while a bare
    callable is the shorter form. Wrapping unconditionally turns
    ``Depends(require_admin)`` into ``Depends(Depends(require_admin))``,
    which FastAPI rejects at construction with ``AssertionError: A
    parameter-less dependency must have a callable dependency``.

    Args:
        dependency (Callable[..., Any] | params.Depends): A dependency
            callable, or a ready ``Depends(...)`` / ``Security(...)``.

    Returns:
        params.Depends: The dependency as FastAPI expects it in a route's
        ``dependencies=`` list.
    """
    if isinstance(dependency, params.Depends):
        return dependency
    return params.Depends(dependency)


def make_logs_router(
    *,
    log_dir: str | Path = "logs",
    token_secret: str = "",
    allow_unauthenticated: bool = False,
    dependencies: Sequence[Callable[..., Any] | params.Depends] | None = None,
    prefix: str = "/logs",
    tag: str = "logs",
    header_name: str = "X-Token",
    default_page_size: int = 20,
    max_page_size: int = 200,
    max_records_per_file: int = DEFAULT_MAX_RECORDS_PER_FILE,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build a router that serves the on-disk JSON logs, paginated.

    Mounts ``GET <prefix>`` which reads the files produced by
    :func:`tempest_fastapi_sdk.configure_logging` (called with
    ``log_dir=...``) through :func:`read_log_entries` and returns a
    :class:`BasePaginationSchema` of :class:`LogEntrySchema`, newest
    records first. ``DELETE <prefix>`` empties the same files through
    :func:`clear_log_files`. The router is a shell over those two
    functions; a service that wants another response contract calls them
    directly.

    **Authentication.** Both endpoints run the same gate, built from two
    independent pieces:

    - ``token_secret`` — a shared secret checked in the ``header_name``
      header via :func:`make_token_dependency`. An empty value turns this
      piece off.
    - ``dependencies`` — FastAPI dependencies of the service's own auth
      (an admin JWT check, a role dependency). Each item is either the
      callable or a ready ``Depends(...)`` / ``Security(...)``; both
      spellings are accepted, and a ready one is not wrapped twice.

    The pieces **add up**: with both set, a request needs the header
    **and** has to pass every dependency. With only ``dependencies``, they
    replace the header — no ``X-Token`` is read and none is required. With
    neither, construction is refused unless ``allow_unauthenticated=True``.

    The refusal is fail-closed on purpose. ``make_token_dependency``
    reads an empty secret as "nothing to check", so a router built from
    a settings field the environment left empty would still answer
    ``200`` and the missing gate would look like a working endpoint,
    while ``GET`` hands out tracebacks and request metadata and
    ``DELETE`` truncates the files. Raising turns that gap into a startup
    error, and the opt-out is a named flag the reader of the call site
    sees. An empty ``dependencies`` list does not count as a gate.

    Leading and trailing whitespace in ``token_secret`` is stripped
    before the check and before the comparison. A whitespace-only value
    is not a secret, and a padded one locks clients out: ``httpx``
    refuses to send a header value with surrounding whitespace, and
    uvicorn's ``h11`` parser strips it on arrival.

    Args:
        log_dir (str | Path): Directory holding the log files. Must
            match the ``log_dir`` passed to ``configure_logging``.
            Defaults to ``"logs"``.
        token_secret (str): Shared secret expected in the
            ``header_name`` header. Required unless ``dependencies`` is
            non-empty or ``allow_unauthenticated`` is ``True``.
        allow_unauthenticated (bool): Build the router without any gate,
            answering every request that reaches it. Meant for a local
            run nothing else can reach. Has no effect when
            ``token_secret`` or ``dependencies`` is set. Defaults to
            ``False``.
        dependencies (Sequence[Callable[..., Any] | params.Depends] | None):
            Extra dependencies run on both routes, after the ``X-Token``
            check when there is one. Callables are wrapped in ``Depends``;
            ``Depends(...)`` / ``Security(...)`` objects are used as given.
            Defaults to ``None``.
        prefix (str): URL prefix for the router. Defaults to
            ``"/logs"`` — mount it at the application root, not under
            ``/api``.
        tag (str): OpenAPI tag applied to the endpoints.
        header_name (str): Auth header name. Defaults to ``"X-Token"``.
        default_page_size (int): Page size when the caller omits it.
        max_page_size (int): Upper bound enforced on ``page_size``.
        max_records_per_file (int): How many of the newest records are read
            from each file per request. See
            :data:`DEFAULT_MAX_RECORDS_PER_FILE` — the bound is what keeps a
            large log directory from being read into memory whole. When it
            bites, a warning is logged naming the source.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: A router ready to ``include_router(...)`` on the app.

    Raises:
        ValueError: When ``token_secret`` is empty or whitespace-only,
            ``dependencies`` is empty or ``None``, and
            ``allow_unauthenticated`` is ``False``. Also when ``log_dir``
            is an empty string — file logging is off, and the router would
            otherwise read and truncate the current working directory.
    """
    _require_log_dir(log_dir, caller="make_logs_router")
    secret = token_secret.strip()
    extra = [_as_depends(dependency) for dependency in dependencies or ()]
    if not secret and not extra and not allow_unauthenticated:
        raise ValueError(
            "make_logs_router() needs a non-empty token_secret or dependencies: "
            f"GET {prefix} exposes tracebacks and DELETE {prefix} truncates "
            f"the log files. Pass the secret clients send in {header_name} "
            "(set TOKEN_SECRET, e.g. with `tempest secrets init`), pass "
            "dependencies=[...] with the service's own auth, or pass "
            "allow_unauthenticated=True for a local run nothing else reaches."
        )
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=[tag])
    base_dir = Path(log_dir)
    gate: list[params.Depends] = []
    if secret:
        gate.append(Depends(make_token_dependency(secret, header_name=header_name)))
    gate.extend(extra)

    @router.get(
        "",
        description=route_docs.description("logs.read_logs"),
        summary=route_docs.summary("logs.read_logs"),
        response_model=BasePaginationSchema[LogEntrySchema],
        dependencies=gate,
    )
    async def read_logs(
        source: LogSource = Query(
            default="all",
            description=route_docs.text("logs.read_logs.source"),
        ),
        q: str | None = Query(
            default=None,
            description=route_docs.text("logs.read_logs.q"),
        ),
        start: datetime | None = Query(
            default=None,
            description=route_docs.text("logs.read_logs.start"),
        ),
        end: datetime | None = Query(
            default=None,
            description=route_docs.text("logs.read_logs.end"),
        ),
        page: int = Query(
            default=1, ge=1, description=route_docs.text("logs.read_logs.page")
        ),
        page_size: int = Query(
            default=default_page_size,
            ge=1,
            description=route_docs.text("logs.read_logs.page_size"),
        ),
    ) -> BasePaginationSchema[LogEntrySchema]:
        """Return a paginated, filtered page of log records (newest first).

        Args:
            source (LogSource): Which file(s) to read.
            q (str | None): Case-insensitive message substring filter.
            start (datetime | None): Lower bound on the record timestamp.
            end (datetime | None): Upper bound on the record timestamp.
            page (int): The 1-indexed page number.
            page_size (int): Items per page (capped at ``max_page_size``).

        Returns:
            BasePaginationSchema[LogEntrySchema]: The page of records
            with pagination metadata.
        """
        size = min(page_size, max_page_size)
        result = await run_in_threadpool(
            partial(
                read_log_entries,
                base_dir,
                source,
                q=q,
                start=start,
                end=end,
                max_records_per_file=max_records_per_file,
            )
        )
        if result.truncated:
            logger.warning(
                "Log source %r exceeds %d records per file; older records were "
                "not read for this request.",
                source,
                max_records_per_file,
            )
        if result.skipped:
            logger.warning(
                "Log source %r has %d line(s) that are not valid log records; "
                "they were left out of this response.",
                source,
                result.skipped,
            )

        total = len(result.entries)
        pages = (total + size - 1) // size if total else 0
        offset = (page - 1) * size
        window = result.entries[offset : offset + size]

        return BasePaginationSchema[LogEntrySchema](
            items=[LogEntrySchema.model_validate(item) for item in window],
            total=total,
            page=page,
            page_size=size,
            pages=pages,
        )

    @router.delete(
        "",
        description=route_docs.description("logs.clear_logs"),
        summary=route_docs.summary("logs.clear_logs"),
        response_model=LogFilesClearedSchema,
        dependencies=gate,
    )
    async def clear_logs(
        source: LogSource = Query(
            default="all",
            description=route_docs.text("logs.clear_logs.source"),
        ),
        delete_backups: bool = Query(
            default=False,
            description=route_docs.text("logs.clear_logs.delete_backups"),
        ),
    ) -> LogFilesClearedSchema:
        """Empty the log files a source selector points at.

        The counterpart of the read endpoint, on the same files and
        behind the same gate. See :func:`clear_log_files` for why files
        are truncated in place and why ``"all"`` covers ``500.log``.

        Args:
            source (LogSource): Which file(s) to truncate.
            delete_backups (bool): Also delete the rotated backups.

        Returns:
            LogFilesClearedSchema: The file names that were emptied or
            deleted.
        """
        cleared = await run_in_threadpool(
            partial(clear_log_files, base_dir, source, delete_backups=delete_backups)
        )
        return LogFilesClearedSchema(cleared=cleared)

    return router


__all__: list[str] = [
    "DEFAULT_MAX_RECORDS_PER_FILE",
    "LogReadResult",
    "LogSource",
    "clear_log_files",
    "is_log_dir_unset",
    "make_logs_router",
    "read_log_entries",
    "render_entries_json",
    "render_entries_markdown",
    "resolve_log_files",
    "rotated_log_files",
]
