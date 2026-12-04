"""The vocabulary alerts, app error reports and settings share.

A leaf module on purpose: :mod:`tempest_fastapi_sdk.settings` reads these
defaults, and importing them from :mod:`tempest_fastapi_sdk.alerts` would
pull the API package — which imports the settings — into a cycle.
"""

from __future__ import annotations

from typing import Final

from tempest_fastapi_sdk.core.enums import BaseStrEnum

DEFAULT_ALERT_WINDOW_SECONDS: Final[int] = 900
"""How long one fingerprint stays silenced after a delivery: 15 minutes."""

DEFAULT_ALERT_MAX_PER_WINDOW: Final[int] = 20
"""Deliveries allowed per source (API, app) across its fingerprints in one window."""

DEFAULT_ALERT_SUBJECT_PREFIX: Final[str] = "[ALERT]"
"""What every alert subject starts with, so a mail filter can route it."""


class AppErrorSeverityEnum(BaseStrEnum):
    """How bad the client says an error is.

    Ordered: :meth:`at_least` compares by position, so ``FATAL`` is at
    least ``ERROR``. The value comes from the client and the write endpoint
    is public, so it is a hint for triage and for alerting, never a trust
    boundary — an attacker can send ``fatal`` as easily as ``info``, which
    is why every alert it drives goes through the notifier's throttle.

    Attributes:
        INFO (str): Diagnostic; nothing failed for the user.
        WARNING (str): Degraded, the user could go on.
        ERROR (str): An operation failed. The default.
        FATAL (str): The app crashed or became unusable.
    """

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    FATAL = "fatal"

    def at_least(self, minimum: AppErrorSeverityEnum) -> bool:
        """Return whether this severity is ``minimum`` or worse.

        Args:
            minimum (AppErrorSeverityEnum): The threshold.

        Returns:
            bool: ``True`` when this member is not below ``minimum``.
        """
        order = list(AppErrorSeverityEnum)
        return order.index(self) >= order.index(minimum)


__all__: list[str] = [
    "DEFAULT_ALERT_MAX_PER_WINDOW",
    "DEFAULT_ALERT_SUBJECT_PREFIX",
    "DEFAULT_ALERT_WINDOW_SECONDS",
    "AppErrorSeverityEnum",
]
