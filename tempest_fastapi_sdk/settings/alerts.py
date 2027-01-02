"""Settings mixin for critical-failure alerts (API ``5xx``, app crashes).

Kept in its own module rather than in :mod:`tempest_fastapi_sdk.settings.mixins`,
which is already several thousand lines long. Re-exported from
:mod:`tempest_fastapi_sdk.settings` like every other mixin.
"""

from __future__ import annotations

from pydantic import Field
from typing_extensions import TypedDict

from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_MAX_PER_WINDOW,
    DEFAULT_ALERT_SUBJECT_PREFIX,
    DEFAULT_ALERT_WINDOW_SECONDS,
    AppErrorSeverityEnum,
)
from tempest_fastapi_sdk.settings.base import BaseAppSettings


class AlertKwargs(TypedDict, closed=True):
    """Keyword arguments for :class:`~tempest_fastapi_sdk.alerts.AlertNotifier`.

    Returned by :meth:`AlertSettings.alert_kwargs`. The channel and the
    recipients are positional and stay with the caller: they are objects,
    not settings.

    Attributes:
        enabled (bool): ``ALERT_ENABLED``.
        window_seconds (int): ``ALERT_WINDOW_SECONDS``.
        max_per_window (int): ``ALERT_MAX_PER_WINDOW``.
    """

    enabled: bool
    window_seconds: int
    max_per_window: int


class EmailAlertKwargs(TypedDict, closed=True):
    """Keyword arguments for :class:`~tempest_fastapi_sdk.alerts.EmailAlertChannel`.

    Returned by :meth:`AlertSettings.email_alert_kwargs`.

    Attributes:
        subject_prefix (str): ``ALERT_SUBJECT_PREFIX``.
    """

    subject_prefix: str


class AlertSettings(BaseAppSettings):
    """Who is told, and how often, when the API or the app fails badly.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        ALERT_ENABLED (bool): Master switch. Default: ``False``.
        ALERT_EMAILS (list[str]): Recipients, as a JSON list in the
            environment (``ALERT_EMAILS='["ops@example.com"]'``), the same
            shape as ``CORS_ORIGINS``. Default: ``[]``.
        ALERT_WINDOW_SECONDS (int): Silence window per fingerprint.
            Default: ``900`` (15 minutes).
        ALERT_MAX_PER_WINDOW (int): Deliveries allowed per window across
            every fingerprint of one source (API, app). Default: ``20``.
        ALERT_SUBJECT_PREFIX (str): Prepended to every subject.
            Default: ``"[ALERT]"``.
        ALERT_APP_MIN_SEVERITY (AppErrorSeverityEnum): Lowest app-report
            severity that alerts. Default: ``fatal``.
    """

    ALERT_ENABLED: bool = Field(
        default=False,
        title="Critical-failure alerts enabled",
        description=(
            "Master switch for the e-mail alerts on API 5xx responses and "
            "app crash reports."
        ),
        examples=[False, True],
    )
    ALERT_EMAILS: list[str] = Field(
        default_factory=list,
        title="Alert recipients",
        description=(
            "E-mail addresses that receive the alerts, as a JSON list. "
            "admin_recipients() adds the active admins of the user table."
        ),
        examples=[[], ["ops@example.com", "oncall@example.com"]],
    )
    ALERT_WINDOW_SECONDS: int = Field(
        default=DEFAULT_ALERT_WINDOW_SECONDS,
        gt=0,
        title="Alert deduplication window (seconds)",
        description=(
            "After one alert, the same failure stays silent for this long; "
            "the held-back count goes out with the next alert."
        ),
        examples=[900, 3600],
    )
    ALERT_MAX_PER_WINDOW: int = Field(
        default=DEFAULT_ALERT_MAX_PER_WINDOW,
        ge=1,
        title="Alerts per window, per source",
        description=(
            "Ceiling per window for each source (API, app), so an incident "
            "cannot flood the inbox and an app flood cannot silence the API."
        ),
        examples=[20, 50],
    )
    ALERT_SUBJECT_PREFIX: str = Field(
        default=DEFAULT_ALERT_SUBJECT_PREFIX,
        title="Alert subject prefix",
        description="Prepended to every alert subject, for mail filters.",
        examples=["[ALERT]", "[ALERTA]"],
    )
    ALERT_APP_MIN_SEVERITY: AppErrorSeverityEnum = Field(
        default=AppErrorSeverityEnum.FATAL,
        title="Lowest app-report severity that alerts",
        description=(
            "App error reports at or above this severity alert. The value "
            "comes from the client, so the throttle still applies."
        ),
        examples=["fatal", "error"],
    )

    def alert_kwargs(self) -> AlertKwargs:
        """Map these settings onto :class:`AlertNotifier`.

        Example::

            notifier = AlertNotifier(
                EmailAlertChannel(email, **settings.email_alert_kwargs()),
                static_recipients(settings.ALERT_EMAILS),
                **settings.alert_kwargs(),
            )

        Returns:
            AlertKwargs: ``enabled``, ``window_seconds`` and
            ``max_per_window``.
        """
        return {
            "enabled": self.ALERT_ENABLED,
            "window_seconds": self.ALERT_WINDOW_SECONDS,
            "max_per_window": self.ALERT_MAX_PER_WINDOW,
        }

    def email_alert_kwargs(self) -> EmailAlertKwargs:
        """Map these settings onto :class:`EmailAlertChannel`.

        Returns:
            EmailAlertKwargs: ``subject_prefix``.
        """
        return {"subject_prefix": self.ALERT_SUBJECT_PREFIX}

    def disabled_integrations(self) -> list[str]:
        """Append ``"alerts"`` when ``ALERT_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"alerts"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.ALERT_ENABLED:
            disabled.append("alerts")
        return disabled


__all__: list[str] = ["AlertKwargs", "AlertSettings", "EmailAlertKwargs"]
