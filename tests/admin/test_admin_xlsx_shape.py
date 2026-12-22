"""The ``.xlsx`` import bounds the sheet's shape before ``openpyxl`` reads it.

A 178 KB upload whose one row held ~3.9 million empty ``<c/>`` drove the
reader to ~1.36 GB of RSS, and the same cells placed straight under
``<sheetData>`` (outside any row) were never freed by ``openpyxl`` nor by
the formula scan. The scan now streams first and refuses both shapes,
a cell past column ``XFD`` and a sheet past the cell budget, with
:class:`SpreadsheetTooLargeError`.
"""

from __future__ import annotations

import io
import os
import zipfile

import pytest
from openpyxl import Workbook

from tempest_fastapi_sdk.admin import spreadsheet_io
from tempest_fastapi_sdk.admin.spreadsheet_io import (
    ADMIN_XLSX_IMPORT_MAX_CELLS,
    XLSX_MAX_COLUMNS,
    xlsx_to_csv,
)
from tempest_fastapi_sdk.spreadsheet import (
    InvalidSpreadsheetError,
    SpreadsheetTooLargeError,
)

NS: str = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
HEADER_ROW: str = '<row r="1"><c r="A1" t="inlineStr"><is><t>name</t></is></c></row>'


def _base() -> bytes:
    """Write a one-column workbook with openpyxl.

    Returns:
        bytes: The file.
    """
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["name"])
    sheet.append(["alice"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _with_sheet(sheet_data: str) -> bytes:
    """Replace the first sheet's XML with ``<sheetData>`` holding ``sheet_data``.

    Args:
        sheet_data (str): The children of ``<sheetData>``.

    Returns:
        bytes: The rewritten workbook, deflated at level 9.
    """
    xml = f'<worksheet xmlns="{NS}"><sheetData>{sheet_data}</sheetData></worksheet>'
    source = zipfile.ZipFile(io.BytesIO(_base()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = xml.encode()
            target.writestr(item.filename, data)
    return out.getvalue()


def _audit_payload() -> str:
    """Return the ~15 MiB run of empty cells the audit uploaded.

    Random comments keep the member's compression ratio under the
    reader's 100, as in the recorded payload.

    Returns:
        str: ``<c/>`` x 2500 plus a comment, repeated to ~15 MiB.
    """
    chunks: list[str] = []
    size = 0
    while size < 15 * 1024 * 1024:
        piece = "<c/>" * 2500 + "<!--" + os.urandom(80).hex() + "-->"
        chunks.append(piece)
        size += len(piece)
    return "".join(chunks)


@pytest.mark.asyncio
async def test_the_audited_wide_row_is_refused() -> None:
    raw = _with_sheet(HEADER_ROW + '<row r="2">' + _audit_payload() + "</row>")
    assert len(raw) < 512 * 1024
    with pytest.raises(SpreadsheetTooLargeError) as caught:
        await xlsx_to_csv(raw)
    assert caught.value.details["limit"] in {"columns", "elements_per_row"}


@pytest.mark.asyncio
async def test_the_audited_stray_cells_are_refused() -> None:
    raw = _with_sheet(HEADER_ROW + _audit_payload())
    with pytest.raises(SpreadsheetTooLargeError) as caught:
        await xlsx_to_csv(raw)
    assert caught.value.details["limit"] == "elements_outside_rows"


@pytest.mark.asyncio
async def test_a_row_one_cell_wider_than_xfd_is_refused() -> None:
    raw = _with_sheet(
        HEADER_ROW + '<row r="2">' + "<c/>" * (XLSX_MAX_COLUMNS + 1) + "</row>"
    )
    with pytest.raises(SpreadsheetTooLargeError) as caught:
        await xlsx_to_csv(raw)
    assert caught.value.details["limit"] == "columns"


@pytest.mark.asyncio
async def test_a_row_exactly_xfd_wide_is_read() -> None:
    raw = _with_sheet(
        HEADER_ROW
        + '<row r="2"><c r="A2" t="inlineStr"><is><t>bob</t></is></c>'
        + "<c/>" * (XLSX_MAX_COLUMNS - 1)
        + "</row>"
    )
    assert await xlsx_to_csv(raw) == "name\r\nbob\r\n"


@pytest.mark.asyncio
async def test_a_cell_referenced_past_xfd_is_refused() -> None:
    raw = _with_sheet(HEADER_ROW + '<row r="2"><c r="XFE2"><v>1</v></c></row>')
    with pytest.raises(SpreadsheetTooLargeError) as caught:
        await xlsx_to_csv(raw)
    assert caught.value.details["limit"] == "columns"


@pytest.mark.asyncio
async def test_a_sheet_past_the_cell_budget_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(spreadsheet_io, "ADMIN_XLSX_IMPORT_MAX_CELLS", 3)
    rows = "".join(
        f'<row r="{n}"><c r="A{n}"><v>{n}</v></c></row>' for n in range(2, 5)
    )
    with pytest.raises(SpreadsheetTooLargeError) as caught:
        await xlsx_to_csv(_with_sheet(HEADER_ROW + rows))
    assert caught.value.details["limit"] == "cells"


@pytest.mark.asyncio
async def test_a_fractional_row_number_is_invalid() -> None:
    raw = _with_sheet('<row r="1.5"><c r="A1"><v>1</v></c></row>')
    with pytest.raises(InvalidSpreadsheetError):
        await xlsx_to_csv(raw)


@pytest.mark.asyncio
async def test_a_whole_float_row_number_is_read() -> None:
    raw = _with_sheet(
        '<row r="1.0"><c r="A1" t="inlineStr"><is><t>name</t></is></c></row>'
        '<row r="2.0"><c r="A2" t="inlineStr"><is><t>ann</t></is></c></row>'
    )
    assert await xlsx_to_csv(raw) == "name\r\nann\r\n"


@pytest.mark.asyncio
async def test_bytes_that_are_not_a_zip_stay_invalid() -> None:
    with pytest.raises(InvalidSpreadsheetError):
        await xlsx_to_csv(b"PK\x03\x04 not really a zip")


def test_the_cell_budget_matches_the_csv_cap() -> None:
    from tempest_fastapi_sdk.admin.csv_import import ADMIN_IMPORT_MAX_BYTES

    assert ADMIN_XLSX_IMPORT_MAX_CELLS == ADMIN_IMPORT_MAX_BYTES
    assert XLSX_MAX_COLUMNS == 16_384
