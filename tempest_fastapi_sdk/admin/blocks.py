"""Constants for the admin Blocks screen audit and log trail."""

from __future__ import annotations

from typing import Final

ADMIN_BLOCK_RELEASED_EVENT: Final[str] = "admin.block_released"
"""Audit event recorded before releasing a blocked key in the admin."""

ADMIN_BLOCK_RELEASE_FAILED_EVENT: Final[str] = "admin.block_release_failed"
"""Audit event recorded when releasing a blocked key did not succeed."""

__all__: list[str] = [
    "ADMIN_BLOCK_RELEASED_EVENT",
    "ADMIN_BLOCK_RELEASE_FAILED_EVENT",
]
