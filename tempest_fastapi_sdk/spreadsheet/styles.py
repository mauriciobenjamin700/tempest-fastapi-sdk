"""Re-export of ``tempest_common.spreadsheet.styles`` (#1104)."""

from tempest_common.spreadsheet.styles import (
    DEFAULT_SHEET_STYLE as DEFAULT_SHEET_STYLE,
)
from tempest_common.spreadsheet.styles import SheetStyle as SheetStyle

__all__: list[str] = [
    "DEFAULT_SHEET_STYLE",
    "SheetStyle",
]
