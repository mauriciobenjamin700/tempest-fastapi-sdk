"""HTTP exceptions for :mod:`tempest_fastapi_sdk.spreadsheet` (#1104).

Each class inherits from its SDK HTTP base and from the matching
framework-free error in :mod:`tempest_common.spreadsheet.errors`, and is
registered in :mod:`tempest_fastapi_sdk.exceptions._common_errors` so
:func:`tempest_common.errors.make_error` returns the SDK class.
"""

from __future__ import annotations

from typing import Any

from tempest_common.spreadsheet.errors import (
    GoogleSheetAccessError as CommonGoogleSheetAccessError,
)
from tempest_common.spreadsheet.errors import (
    GoogleSheetRowError as CommonGoogleSheetRowError,
)
from tempest_common.spreadsheet.errors import (
    InvalidSpreadsheetError as CommonInvalidSpreadsheetError,
)
from tempest_common.spreadsheet.errors import (
    SheetNotFoundError as CommonSheetNotFoundError,
)
from tempest_common.spreadsheet.errors import (
    SpreadsheetRowError as CommonSpreadsheetRowError,
)
from tempest_common.spreadsheet.errors import (
    SpreadsheetTooLargeError as CommonSpreadsheetTooLargeError,
)

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.upload import FileTooLargeException


class InvalidSpreadsheetError(AppException, CommonInvalidSpreadsheetError):
    """The source is not an ``.xlsx`` workbook.

    Raised for anything ``openpyxl`` cannot open as one: a CSV or an old
    binary ``.xls`` renamed to ``.xlsx``, an empty upload, a ZIP that is
    not an Office document. ``details["reason"]`` carries the engine's
    message for whoever debugs it.
    """

    message: str = "The file is not a valid .xlsx spreadsheet."
    code: str = "SPREADSHEET_INVALID"
    status_code: int = 422


class SheetNotFoundError(AppException, CommonSheetNotFoundError):
    """The workbook has no tab with the requested name or index.

    ``details["sheet"]`` is what was asked for and ``details["available"]``
    lists the tab names the workbook does have, in tab order.
    """

    message: str = "The spreadsheet has no such sheet."
    code: str = "SPREADSHEET_SHEET_NOT_FOUND"
    status_code: int = 422

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        message_key: str | None = None,
        message_params: dict[str, Any] | None = None,
        field: str | None = None,
    ) -> None:
        """Initialize the exception, deriving ``sheet`` i18n from ``details``.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level error code.
            status_code (int | None): Override the HTTP status code.
            details (dict[str, Any] | None): Context dict carrying
                ``"sheet"`` and ``"available"``.
            headers (dict[str, str] | None): Optional HTTP headers.
            message_key (str | None): Explicit catalog key override.
            message_params (dict[str, Any] | None): Explicit catalog params.
            field (str | None): Input field name, if any.
        """
        context: dict[str, Any] = dict(details or {})
        if message_params is None and "sheet" in context:
            message_params = {"sheet": context["sheet"]}
        super().__init__(
            message=message,
            code=code,
            status_code=status_code,
            details=context,
            headers=headers,
            message_key=message_key,
            message_params=message_params,
            field=field,
        )


class SpreadsheetRowError(AppException, CommonSpreadsheetRowError):
    """One row of a workbook tab did not validate against the target model.

    ``details["row"]`` is the row number the spreadsheet shows (header = 1)
    and ``details["errors"]`` is Pydantic's error list without the ``url``
    and ``ctx`` keys. ``details["sheet"]`` names the tab.
    """

    message: str = "A row of the spreadsheet failed validation."
    code: str = "SPREADSHEET_ROW_INVALID"
    status_code: int = 422

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        message_key: str | None = None,
        message_params: dict[str, Any] | None = None,
        field: str | None = None,
    ) -> None:
        """Initialize the exception, deriving ``row``/``sheet`` i18n params.

        Args:
            message (str | None): Override the class-level message.
            code (str | None): Override the class-level error code.
            status_code (int | None): Override the HTTP status code.
            details (dict[str, Any] | None): Context dict carrying
                ``"row"``, ``"errors"`` and optionally ``"sheet"``.
            headers (dict[str, str] | None): Optional HTTP headers.
            message_key (str | None): Explicit catalog key override.
            message_params (dict[str, Any] | None): Explicit catalog params.
            field (str | None): Input field name, if any.
        """
        context: dict[str, Any] = dict(details or {})
        if message_params is None:
            derived: dict[str, Any] = {
                key: context[key] for key in ("row", "sheet") if key in context
            }
            if derived:
                message_params = derived
        super().__init__(
            message=message,
            code=code,
            status_code=status_code,
            details=context,
            headers=headers,
            message_key=message_key,
            message_params=message_params,
            field=field,
        )


class SpreadsheetTooLargeError(FileTooLargeException, CommonSpreadsheetTooLargeError):
    """The workbook is past one of the limits the readers enforce.

    Subclass of :class:`~tempest_fastapi_sdk.exceptions.FileTooLargeException`,
    so the status is ``413`` and ``except FileTooLargeException`` covers both.
    """

    message: str = "The spreadsheet is too large to read."
    code: str = "SPREADSHEET_TOO_LARGE"
    status_code: int = 413


class GoogleSheetAccessError(AppException, CommonGoogleSheetAccessError):
    """The export URL did not answer with the requested document.

    Status is ``502``: from the point of view of the API that calls the
    reader, an upstream refused to hand over the data.
    """

    message: str = (
        "The Google Sheet could not be downloaded. Check the link and share "
        "the sheet as 'Anyone with the link'."
    )
    code: str = "GOOGLE_SHEET_UNAVAILABLE"
    status_code: int = 502


class GoogleSheetRowError(SpreadsheetRowError, CommonGoogleSheetRowError):
    """One row of the Google Sheet did not validate against the target model.

    Subclass of :class:`SpreadsheetRowError`, so
    ``except SpreadsheetRowError`` covers the CSV and the ``.xlsx`` readers
    alike.
    """

    message: str = "A row of the Google Sheet failed validation."
    code: str = "GOOGLE_SHEET_ROW_INVALID"
    status_code: int = 422


__all__: list[str] = [
    "GoogleSheetAccessError",
    "GoogleSheetRowError",
    "InvalidSpreadsheetError",
    "SheetNotFoundError",
    "SpreadsheetRowError",
    "SpreadsheetTooLargeError",
]
