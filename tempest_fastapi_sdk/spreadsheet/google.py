"""Partial re-export of ``tempest_common.spreadsheet.google`` (#1104).

``GoogleSheetAccessError`` and ``GoogleSheetRowError`` are the SDK's HTTP
subclasses from :mod:`tempest_fastapi_sdk.exceptions.spreadsheet`.
"""

from tempest_common.spreadsheet.google import (
    DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES as DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES,
)
from tempest_common.spreadsheet.google import (
    DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES as DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES,
)
from tempest_common.spreadsheet.google import (
    download_google_sheet_xlsx as download_google_sheet_xlsx,
)
from tempest_common.spreadsheet.google import (
    google_sheet_export_url as google_sheet_export_url,
)
from tempest_common.spreadsheet.google import (
    read_google_sheet as read_google_sheet,
)
from tempest_common.spreadsheet.google import (
    read_google_sheet_as as read_google_sheet_as,
)
from tempest_common.spreadsheet.google import (
    read_google_sheet_xlsx as read_google_sheet_xlsx,
)

from tempest_fastapi_sdk.exceptions.spreadsheet import (
    GoogleSheetAccessError as GoogleSheetAccessError,
)
from tempest_fastapi_sdk.exceptions.spreadsheet import (
    GoogleSheetRowError as GoogleSheetRowError,
)

__all__: list[str] = [
    "DEFAULT_GOOGLE_CSV_MAX_DOWNLOAD_BYTES",
    "DEFAULT_GOOGLE_SHEET_MAX_DOWNLOAD_BYTES",
    "GoogleSheetAccessError",
    "GoogleSheetRowError",
    "download_google_sheet_xlsx",
    "google_sheet_export_url",
    "read_google_sheet",
    "read_google_sheet_as",
    "read_google_sheet_xlsx",
]
