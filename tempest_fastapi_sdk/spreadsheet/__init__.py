"""Spreadsheet generation — ``.xlsx`` documents a recipient can work with.

Since 1.3.6 (#1104) the framework-free core is re-exported from
``tempest-common`` (:mod:`tempest_common.spreadsheet`). The exception
classes remain the SDK's HTTP subclasses so FastAPI answers ``422``/``413``/
``502`` without extra handlers.

Names load on first access (PEP 562) through :func:`__getattr__`. Type
checkers read the names from the ``TYPE_CHECKING`` block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.spreadsheet.formats import (
        BR_CURRENCY_FORMAT as BR_CURRENCY_FORMAT,
    )
    from tempest_fastapi_sdk.spreadsheet.formats import (
        BR_CURRENCY_FORMAT_NO_SYMBOL as BR_CURRENCY_FORMAT_NO_SYMBOL,
    )
    from tempest_fastapi_sdk.spreadsheet.formats import (
        BR_DATE_FORMAT as BR_DATE_FORMAT,
    )
    from tempest_fastapi_sdk.spreadsheet.formats import (
        BR_DATETIME_FORMAT as BR_DATETIME_FORMAT,
    )
    from tempest_fastapi_sdk.spreadsheet.formats import (
        BR_INTEGER_FORMAT as BR_INTEGER_FORMAT,
    )
    from tempest_fastapi_sdk.spreadsheet.formats import (
        BR_PERCENT_FORMAT as BR_PERCENT_FORMAT,
    )
    from tempest_fastapi_sdk.spreadsheet.formats import (
        BR_QUANTITY_FORMAT as BR_QUANTITY_FORMAT,
    )
    from tempest_fastapi_sdk.spreadsheet.formats import TEXT_FORMAT as TEXT_FORMAT
    from tempest_fastapi_sdk.spreadsheet.google import (
        DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES as DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES,
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES as DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES,  # noqa: E501
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        GoogleSheetAccessError as GoogleSheetAccessError,
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        GoogleSheetRowError as GoogleSheetRowError,
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        download_google_sheet_xlsx as download_google_sheet_xlsx,
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        google_sheet_export_url as google_sheet_export_url,
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        read_google_sheet as read_google_sheet,
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        read_google_sheet_as as read_google_sheet_as,
    )
    from tempest_fastapi_sdk.spreadsheet.google import (
        read_google_sheet_xlsx as read_google_sheet_xlsx,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        DEFAULT_MAX_CONCURRENT_XLSX_READS as DEFAULT_MAX_CONCURRENT_XLSX_READS,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        DEFAULT_XLSX_MAX_COMPRESSION_RATIO as DEFAULT_XLSX_MAX_COMPRESSION_RATIO,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        DEFAULT_XLSX_MAX_ROWS as DEFAULT_XLSX_MAX_ROWS,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        DEFAULT_XLSX_MAX_UNCOMPRESSED_BYTES as DEFAULT_XLSX_MAX_UNCOMPRESSED_BYTES,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        InvalidSpreadsheetError as InvalidSpreadsheetError,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        SheetNotFoundError as SheetNotFoundError,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        SpreadsheetRowError as SpreadsheetRowError,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        SpreadsheetTooLargeError as SpreadsheetTooLargeError,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        XlsxCellValue as XlsxCellValue,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import XlsxSource as XlsxSource
    from tempest_fastapi_sdk.spreadsheet.reader import read_xlsx as read_xlsx
    from tempest_fastapi_sdk.spreadsheet.reader import read_xlsx_as as read_xlsx_as
    from tempest_fastapi_sdk.spreadsheet.reader import (
        read_xlsx_as_async as read_xlsx_as_async,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        read_xlsx_async as read_xlsx_async,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        read_xlsx_sheets as read_xlsx_sheets,
    )
    from tempest_fastapi_sdk.spreadsheet.reader import (
        read_xlsx_sheets_async as read_xlsx_sheets_async,
    )
    from tempest_fastapi_sdk.spreadsheet.styles import (
        DEFAULT_SHEET_STYLE as DEFAULT_SHEET_STYLE,
    )
    from tempest_fastapi_sdk.spreadsheet.styles import SheetStyle as SheetStyle
    from tempest_fastapi_sdk.spreadsheet.writer import CellValue as CellValue
    from tempest_fastapi_sdk.spreadsheet.writer import Column as Column
    from tempest_fastapi_sdk.spreadsheet.writer import Formula as Formula
    from tempest_fastapi_sdk.spreadsheet.writer import SheetWriter as SheetWriter
    from tempest_fastapi_sdk.spreadsheet.writer import new_workbook as new_workbook
    from tempest_fastapi_sdk.spreadsheet.writer import (
        workbook_to_bytes as workbook_to_bytes,
    )
    from tempest_fastapi_sdk.utils.media_types import (
        XLSX_MEDIA_TYPE as XLSX_MEDIA_TYPE,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "BR_CURRENCY_FORMAT": "tempest_fastapi_sdk.spreadsheet.formats",
    "BR_CURRENCY_FORMAT_NO_SYMBOL": "tempest_fastapi_sdk.spreadsheet.formats",
    "BR_DATETIME_FORMAT": "tempest_fastapi_sdk.spreadsheet.formats",
    "BR_DATE_FORMAT": "tempest_fastapi_sdk.spreadsheet.formats",
    "BR_INTEGER_FORMAT": "tempest_fastapi_sdk.spreadsheet.formats",
    "BR_PERCENT_FORMAT": "tempest_fastapi_sdk.spreadsheet.formats",
    "BR_QUANTITY_FORMAT": "tempest_fastapi_sdk.spreadsheet.formats",
    "DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES": "tempest_fastapi_sdk.spreadsheet.google",
    "DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES": "tempest_fastapi_sdk.spreadsheet.google",
    "DEFAULT_MAX_CONCURRENT_XLSX_READS": "tempest_fastapi_sdk.spreadsheet.reader",
    "DEFAULT_SHEET_STYLE": "tempest_fastapi_sdk.spreadsheet.styles",
    "DEFAULT_XLSX_MAX_COMPRESSION_RATIO": "tempest_fastapi_sdk.spreadsheet.reader",
    "DEFAULT_XLSX_MAX_ROWS": "tempest_fastapi_sdk.spreadsheet.reader",
    "DEFAULT_XLSX_MAX_UNCOMPRESSED_BYTES": "tempest_fastapi_sdk.spreadsheet.reader",
    "TEXT_FORMAT": "tempest_fastapi_sdk.spreadsheet.formats",
    "XLSX_MEDIA_TYPE": "tempest_fastapi_sdk.utils.media_types",
    "CellValue": "tempest_fastapi_sdk.spreadsheet.writer",
    "Column": "tempest_fastapi_sdk.spreadsheet.writer",
    "Formula": "tempest_fastapi_sdk.spreadsheet.writer",
    "GoogleSheetAccessError": "tempest_fastapi_sdk.spreadsheet.google",
    "GoogleSheetRowError": "tempest_fastapi_sdk.spreadsheet.google",
    "InvalidSpreadsheetError": "tempest_fastapi_sdk.spreadsheet.reader",
    "SheetNotFoundError": "tempest_fastapi_sdk.spreadsheet.reader",
    "SheetStyle": "tempest_fastapi_sdk.spreadsheet.styles",
    "SheetWriter": "tempest_fastapi_sdk.spreadsheet.writer",
    "SpreadsheetRowError": "tempest_fastapi_sdk.spreadsheet.reader",
    "SpreadsheetTooLargeError": "tempest_fastapi_sdk.spreadsheet.reader",
    "XlsxCellValue": "tempest_fastapi_sdk.spreadsheet.reader",
    "XlsxSource": "tempest_fastapi_sdk.spreadsheet.reader",
    "download_google_sheet_xlsx": "tempest_fastapi_sdk.spreadsheet.google",
    "google_sheet_export_url": "tempest_fastapi_sdk.spreadsheet.google",
    "new_workbook": "tempest_fastapi_sdk.spreadsheet.writer",
    "read_google_sheet": "tempest_fastapi_sdk.spreadsheet.google",
    "read_google_sheet_as": "tempest_fastapi_sdk.spreadsheet.google",
    "read_google_sheet_xlsx": "tempest_fastapi_sdk.spreadsheet.google",
    "read_xlsx": "tempest_fastapi_sdk.spreadsheet.reader",
    "read_xlsx_as": "tempest_fastapi_sdk.spreadsheet.reader",
    "read_xlsx_as_async": "tempest_fastapi_sdk.spreadsheet.reader",
    "read_xlsx_async": "tempest_fastapi_sdk.spreadsheet.reader",
    "read_xlsx_sheets": "tempest_fastapi_sdk.spreadsheet.reader",
    "read_xlsx_sheets_async": "tempest_fastapi_sdk.spreadsheet.reader",
    "workbook_to_bytes": "tempest_fastapi_sdk.spreadsheet.writer",
}
"""Exported name → submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import an exported name on first access and cache it.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "BR_CURRENCY_FORMAT",
    "BR_CURRENCY_FORMAT_NO_SYMBOL",
    "BR_DATETIME_FORMAT",
    "BR_DATE_FORMAT",
    "BR_INTEGER_FORMAT",
    "BR_PERCENT_FORMAT",
    "BR_QUANTITY_FORMAT",
    "DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES",
    "DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES",
    "DEFAULT_MAX_CONCURRENT_XLSX_READS",
    "DEFAULT_SHEET_STYLE",
    "DEFAULT_XLSX_MAX_COMPRESSION_RATIO",
    "DEFAULT_XLSX_MAX_ROWS",
    "DEFAULT_XLSX_MAX_UNCOMPRESSED_BYTES",
    "TEXT_FORMAT",
    "XLSX_MEDIA_TYPE",
    "CellValue",
    "Column",
    "Formula",
    "GoogleSheetAccessError",
    "GoogleSheetRowError",
    "InvalidSpreadsheetError",
    "SheetNotFoundError",
    "SheetStyle",
    "SheetWriter",
    "SpreadsheetRowError",
    "SpreadsheetTooLargeError",
    "XlsxCellValue",
    "XlsxSource",
    "download_google_sheet_xlsx",
    "google_sheet_export_url",
    "new_workbook",
    "read_google_sheet",
    "read_google_sheet_as",
    "read_google_sheet_xlsx",
    "read_xlsx",
    "read_xlsx_as",
    "read_xlsx_as_async",
    "read_xlsx_async",
    "read_xlsx_sheets",
    "read_xlsx_sheets_async",
    "workbook_to_bytes",
]
