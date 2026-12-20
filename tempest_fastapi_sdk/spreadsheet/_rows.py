"""Partial re-export of ``tempest_common.spreadsheet._rows`` (#1104).

The four exception classes are the SDK's HTTP subclasses from
:mod:`tempest_fastapi_sdk.exceptions.spreadsheet`.
"""

from tempest_common.spreadsheet._rows import _check_limit as _check_limit
from tempest_common.spreadsheet._rows import _number_rows as _number_rows
from tempest_common.spreadsheet._rows import _validate_rows as _validate_rows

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
    "InvalidSpreadsheetError",
    "SheetNotFoundError",
    "SpreadsheetRowError",
    "SpreadsheetTooLargeError",
]
