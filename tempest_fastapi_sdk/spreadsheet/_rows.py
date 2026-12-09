"""Errors and row helpers shared by the spreadsheet readers.

The exceptions :mod:`tempest_fastapi_sdk.spreadsheet.reader` raises, and the
numbering and validation steps the ``.xlsx`` and Google readers share. Split
out of :mod:`tempest_fastapi_sdk.spreadsheet.reader`, which re-exports every
public name from its own path.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.upload import FileTooLargeException


class InvalidSpreadsheetError(AppException):
    """The source is not an ``.xlsx`` workbook.

    Raised for anything ``openpyxl`` cannot open as one: a CSV or an old
    binary ``.xls`` renamed to ``.xlsx``, an empty upload, a ZIP that is
    not an Office document. ``details["reason"]`` carries the engine's
    message for whoever debugs it.

    The status is ``422``: in the common case — a user uploading a file
    to an endpoint — the input is what is wrong.
    """

    message: str = "The file is not a valid .xlsx spreadsheet."
    code: str = "SPREADSHEET_INVALID"
    status_code: int = 422


class SheetNotFoundError(AppException):
    """The workbook has no tab with the requested name or index.

    ``details["sheet"]`` is what was asked for and ``details["available"]``
    lists the tab names the workbook does have, in tab order. Note that a
    tab name keeps its whitespace: a tab shown as ``Setembro`` may be
    called ``"Setembro "``.
    """

    message: str = "The spreadsheet has no such sheet."
    code: str = "SPREADSHEET_SHEET_NOT_FOUND"
    status_code: int = 422


class SpreadsheetRowError(AppException):
    """One row of a workbook tab did not validate against the target model.

    The same contract as
    :class:`~tempest_fastapi_sdk.spreadsheet.google.GoogleSheetRowError`
    (which is a subclass, so ``except SpreadsheetRowError`` covers both
    readers): ``details["row"]`` is the row number the spreadsheet shows —
    header = 1 — and ``details["errors"]`` is Pydantic's error list without
    the ``url`` and ``ctx`` keys. ``details["sheet"]`` names the tab.
    """

    message: str = "A row of the spreadsheet failed validation."
    code: str = "SPREADSHEET_ROW_INVALID"
    status_code: int = 422


class SpreadsheetTooLargeError(FileTooLargeException):
    """The workbook is past one of the limits the readers enforce.

    Raised before the work the limit protects: the decompressed size and
    the compression ratio are read from the ZIP's central directory before
    ``openpyxl`` opens the file, the row limit trips on the first row past
    it, and the download limit stops the transfer as soon as the body
    passes it. Nothing is truncated: a sheet over a limit is refused, never
    read in part.

    ``details["limit"]`` names the limit — ``"uncompressed_bytes"``,
    ``"compression_ratio"``, ``"rows"`` or ``"download_bytes"`` —,
    ``details["max"]`` its value, and ``details["actual"]`` what was found
    (for ``"rows"`` and ``"download_bytes"``, the count at which reading
    stopped). ``details["member"]`` names the ZIP member for the ratio and
    ``details["sheet"]`` the tab for the row limit (``None`` for a CSV export,
    which carries no tab name).

    A subclass of :class:`~tempest_fastapi_sdk.exceptions.FileTooLargeException`,
    so the status is ``413`` like the SDK's upload limit, and
    ``except FileTooLargeException`` covers both.
    """

    message: str = "The spreadsheet is too large to read."
    code: str = "SPREADSHEET_TOO_LARGE"
    status_code: int = 413


def _check_limit(name: str, value: float | None) -> None:
    """Reject a limit that is not positive.

    Args:
        name (str): The parameter's name, for the message.
        value (float | None): The limit; ``None`` disables it.

    Raises:
        ValueError: If ``value`` is zero or negative.
    """
    if value is not None and value <= 0:
        raise ValueError(f"{name} must be positive or None, got {value!r}.")


def _is_blank(value: object) -> bool:
    """Tell whether a cell counts as empty.

    ``None`` (an empty ``.xlsx`` cell) and ``""`` (an empty CSV cell) are
    blank; ``0`` and ``False`` are values.

    Args:
        value (object): The cell value.

    Returns:
        bool: ``True`` when the cell is empty.
    """
    return value is None or value == ""


def _number_rows[CellT](
    header: Sequence[str],
    records: Iterable[Sequence[CellT]],
    pad: CellT,
    *,
    max_rows: int | None = None,
    sheet: str | None = None,
) -> list[tuple[int, dict[str, CellT]]]:
    """Key the records under a header row and number them as the sheet does.

    Shared by the CSV and the ``.xlsx`` readers, so both define the edge
    cases the same way: a record blank within the header's width is
    skipped but still counts toward the numbering; a record shorter than
    the header is padded with ``pad``; cells beyond the header's width are
    ignored. Header names are taken verbatim, so an empty header cell is
    the key ``""`` and a repeated name keeps the **last** column's value.

    ``records`` is consumed lazily, so with ``max_rows`` the records after
    the first one over the limit are never read.

    Args:
        header (Sequence[str]): The column names (row 1).
        records (Iterable[Sequence[CellT]]): The rows after the header, in
            order, one per spreadsheet row — blank ones included.
        pad (CellT): Value for the cells a short record lacks.
        max_rows (int | None): Most data rows (blank ones excluded) to
            accept; ``None`` accepts any number.
        sheet (str | None): The tab's name, reported in the error;
            ``None`` when the source has none (a CSV export).

    Returns:
        list[tuple[int, dict[str, CellT]]]: ``(row_number, row)`` pairs,
        the header being row 1.

    Raises:
        SpreadsheetTooLargeError: On the data row past ``max_rows``, with
            ``details["limit"] == "rows"``.
    """
    width: int = len(header)
    rows: list[tuple[int, dict[str, CellT]]] = []
    for offset, record in enumerate(records):
        cells: list[CellT] = list(record[:width])
        if all(_is_blank(cell) for cell in cells):
            continue
        if max_rows is not None and len(rows) >= max_rows:
            subject: str = "The sheet" if sheet is None else f"Sheet {sheet!r}"
            raise SpreadsheetTooLargeError(
                message=(
                    f"{subject} has more than {max_rows} data rows "
                    f"(reading stopped at row {offset + 2})."
                ),
                details={
                    "limit": "rows",
                    "max": max_rows,
                    "actual": len(rows) + 1,
                    "sheet": sheet,
                    "row": offset + 2,
                },
            )
        cells.extend([pad] * (width - len(cells)))
        rows.append((offset + 2, dict(zip(header, cells, strict=True))))
    return rows


def _validate_rows[CellT, ModelT: BaseModel](
    rows: Iterable[tuple[int, dict[str, CellT]]],
    schema: type[ModelT],
    *,
    omit_blank: bool,
    row_error: Callable[[int, list[dict[str, Any]]], AppException],
) -> list[ModelT]:
    """Validate numbered rows into ``schema``, stopping at the first failure.

    Args:
        rows (Iterable[tuple[int, dict[str, CellT]]]): Output of
            :func:`_number_rows`.
        schema (type[ModelT]): The model each row validates into.
        omit_blank (bool): Drop blank cells (``None`` / ``""``) before
            validating, so a blank cell means *absent*.
        row_error (Callable[[int, list[dict[str, Any]]], AppException]):
            Builds the exception for a failing row from its number and
            Pydantic's error list.

    Returns:
        list[ModelT]: One instance per row, in order.

    Raises:
        AppException: Whatever ``row_error`` builds, chained to the
            :class:`pydantic.ValidationError`.
    """
    models: list[ModelT] = []
    for row_number, row in rows:
        payload: dict[str, CellT] = (
            {key: value for key, value in row.items() if not _is_blank(value)}
            if omit_blank
            else row
        )
        try:
            models.append(schema.model_validate(payload))
        except ValidationError as exc:
            errors: list[dict[str, Any]] = [
                dict(error)
                for error in exc.errors(include_url=False, include_context=False)
            ]
            raise row_error(row_number, errors) from exc
    return models


__all__: list[str] = [
    "InvalidSpreadsheetError",
    "SheetNotFoundError",
    "SpreadsheetRowError",
    "SpreadsheetTooLargeError",
]
