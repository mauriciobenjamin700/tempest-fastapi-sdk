"""Partial re-export of ``tempest_common.spreadsheet.reader`` (#1104).

The four exception classes are the SDK's HTTP subclasses from
:mod:`tempest_fastapi_sdk.exceptions.spreadsheet`. ``_READ_SEMAPHORES`` is
re-exported from ``tempest_common.spreadsheet.reader`` so both packages
share one per-loop semaphore table.
"""

from tempest_common.spreadsheet._rows import _number_rows as _number_rows
from tempest_common.spreadsheet.reader import (
    _READ_SEMAPHORES as _READ_SEMAPHORES,
)
from tempest_common.spreadsheet.reader import (
    DEFAULT_MAX_CONCURRENT_XLSX_READS as DEFAULT_MAX_CONCURRENT_XLSX_READS,
)
from tempest_common.spreadsheet.reader import (
    DEFAULT_XLSX_MAX_COMPRESSION_RATIO as DEFAULT_XLSX_MAX_COMPRESSION_RATIO,
)
from tempest_common.spreadsheet.reader import (
    DEFAULT_XLSX_MAX_ROWS as DEFAULT_XLSX_MAX_ROWS,
)
from tempest_common.spreadsheet.reader import (
    DEFAULT_XLSX_MAX_UNCOMPRESSED_BYTES as DEFAULT_XLSX_MAX_UNCOMPRESSED_BYTES,
)
from tempest_common.spreadsheet.reader import (
    XlsxCellValue as XlsxCellValue,
)
from tempest_common.spreadsheet.reader import XlsxSource as XlsxSource
from tempest_common.spreadsheet.reader import _read_semaphore as _read_semaphore
from tempest_common.spreadsheet.reader import (
    _require_openpyxl as _require_openpyxl,
)
from tempest_common.spreadsheet.reader import read_xlsx as read_xlsx
from tempest_common.spreadsheet.reader import read_xlsx_as as read_xlsx_as
from tempest_common.spreadsheet.reader import (
    read_xlsx_as_async as read_xlsx_as_async,
)
from tempest_common.spreadsheet.reader import read_xlsx_async as read_xlsx_async
from tempest_common.spreadsheet.reader import (
    read_xlsx_sheets as read_xlsx_sheets,
)
from tempest_common.spreadsheet.reader import (
    read_xlsx_sheets_async as read_xlsx_sheets_async,
)

from tempest_fastapi_sdk.exceptions.spreadsheet import (
    InvalidSpreadsheetError as InvalidSpreadsheetError,
)
from tempest_fastapi_sdk.exceptions.spreadsheet import (
    SheetNotFoundError as SheetNotFoundError,
)
from tempest_fastapi_sdk.exceptions.spreadsheet import (
    SpreadsheetRowError as SpreadsheetRowError,
)
from tempest_fastapi_sdk.exceptions.spreadsheet import (
    SpreadsheetTooLargeError as SpreadsheetTooLargeError,
)

__all__: list[str] = [
    "DEFAULT_MAX_CONCURRENT_XLSX_READS",
    "DEFAULT_XLSX_MAX_COMPRESSION_RATIO",
    "DEFAULT_XLSX_MAX_ROWS",
    "DEFAULT_XLSX_MAX_UNCOMPRESSED_BYTES",
    "InvalidSpreadsheetError",
    "SheetNotFoundError",
    "SpreadsheetRowError",
    "SpreadsheetTooLargeError",
    "XlsxCellValue",
    "XlsxSource",
    "read_xlsx",
    "read_xlsx_as",
    "read_xlsx_as_async",
    "read_xlsx_async",
    "read_xlsx_sheets",
    "read_xlsx_sheets_async",
]
