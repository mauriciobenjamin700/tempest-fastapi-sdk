"""Settings mixin for the LinkedIn OAuth and Posts API integration.

Kept in its own module rather than in :mod:`tempest_fastapi_sdk.settings.mixins`
so ``import tempest_fastapi_sdk.settings`` stays light and free of
``tempest_fastapi_sdk.integrations`` or ``httpx`` imports. Re-exported from
:mod:`tempest_fastapi_sdk.settings` like every other mixin.
"""

from __future__ import annotations

import re

from pydantic import Field, SecretStr, field_validator
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings

_DEFAULT_LINKEDIN_API_VERSION: str = "202505"
_API_VERSION_PATTERN: re.Pattern[str] = re.compile(r"^[0-9]{6}$")


class LinkedInOAuthKwargs(TypedDict, closed=True):
    """Keyword arguments for ``LinkedInOAuthClient.__init__``.

    Returned by :meth:`LinkedInSettings.linkedin_oauth_kwargs`, typed so the
    splat is checked against the client's signature.

    Attributes:
        client_id (str): ``LINKEDIN_CLIENT_ID``.
        client_secret (str): ``LINKEDIN_CLIENT_SECRET``.
        timeout (float): ``LINKEDIN_TIMEOUT``.
        enabled (bool): ``LINKEDIN_ENABLED``.
    """

    client_id: str
    client_secret: str
    timeout: float
    enabled: bool


class LinkedInHTTPKwargs(TypedDict, closed=True):
    """Keyword arguments for ``linkedin_http_client``.

    Returned by :meth:`LinkedInSettings.linkedin_http_kwargs`, typed so the
    splat is checked against the factory's signature.

    Attributes:
        access_token (str): Per-user OAuth 2.0 bearer token.
        api_version (str): ``LINKEDIN_API_VERSION``.
        timeout (float): ``LINKEDIN_TIMEOUT``.
    """

    access_token: str
    api_version: str
    timeout: float


class LinkedInSettings(BaseAppSettings):
    """LinkedIn OAuth credentials, API version pin and kill-switch.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        LINKEDIN_ENABLED (bool): Kill-switch for the integration. ``False``
            skips :meth:`production_violations`, appends ``"linkedin"`` to
            :meth:`disabled_integrations`, and forwards ``enabled=False`` in
            :meth:`linkedin_oauth_kwargs`. Default: ``True``.
        LINKEDIN_CLIENT_ID (str): OAuth 2.0 application client id from the
            LinkedIn Developer Portal. Default: ``""``.
        LINKEDIN_CLIENT_SECRET (SecretStr): OAuth 2.0 application client secret.
            Default: ``""``.
        LINKEDIN_API_VERSION (str): ``YYYYMM`` value sent in the
            ``LinkedIn-Version`` header. Default: ``"202505"``.
        LINKEDIN_TIMEOUT (float): Per-request HTTP timeout in seconds. Must
            be greater than zero. Default: ``30.0``.
    """

    LINKEDIN_ENABLED: bool = Field(
        default=True,
        title="LinkedIn integration enabled",
        description=(
            "Kill-switch for LinkedIn publishing. Setting it to false skips "
            "the production guard and lists 'linkedin' in "
            "disabled_integrations()."
        ),
        examples=[True, False],
    )
    LINKEDIN_CLIENT_ID: str = Field(
        default="",
        title="LinkedIn OAuth client id",
        description="OAuth 2.0 Client ID from the LinkedIn Developer Portal.",
        examples=["", "78abc123def456"],
    )
    LINKEDIN_CLIENT_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="LinkedIn OAuth client secret",
        description="OAuth 2.0 Client Secret from the LinkedIn Developer Portal.",
        examples=[""],
    )
    LINKEDIN_API_VERSION: str = Field(
        default=_DEFAULT_LINKEDIN_API_VERSION,
        title="LinkedIn API version",
        description=(
            "Monthly YYYYMM version sent in the LinkedIn-Version header on "
            "every REST call."
        ),
        examples=["202505", "202506"],
    )
    LINKEDIN_TIMEOUT: float = Field(
        default=30.0,
        gt=0.0,
        title="LinkedIn HTTP timeout",
        description="Per-request timeout in seconds for LinkedIn HTTP calls.",
        examples=[30.0, 15.0],
    )

    @field_validator("LINKEDIN_API_VERSION")
    @classmethod
    def _validate_api_version(cls, value: str) -> str:
        """Ensure ``LINKEDIN_API_VERSION`` follows LinkedIn's ``YYYYMM`` format.

        Args:
            value (str): Candidate version string.

        Returns:
            str: Validated ``YYYYMM`` string.

        Raises:
            ValueError: When ``value`` is not six ASCII digits (the
                ``LinkedIn-Version`` header only carries ASCII, so
                full-width (U+FF10..U+FF19) digits are refused here rather than at the
                first request) or the month is outside ``01``-``12``.
        """
        normalized: str = value.strip()
        if not normalized.isascii() or not _API_VERSION_PATTERN.fullmatch(normalized):
            raise ValueError(
                f"LINKEDIN_API_VERSION must be in YYYYMM format, got {value!r}"
            )
        month: int = int(normalized[4:6])
        if month < 1 or month > 12:
            raise ValueError(
                f"LINKEDIN_API_VERSION month must be between 01 and 12, got {value!r}"
            )
        return normalized

    def linkedin_oauth_kwargs(self) -> LinkedInOAuthKwargs:
        """Map these settings onto ``LinkedInOAuthClient``.

        Example::

            oauth = LinkedInOAuthClient(**settings.linkedin_oauth_kwargs())

        Returns:
            LinkedInOAuthKwargs: ``client_id``, ``client_secret``,
            ``timeout`` and ``enabled``.
        """
        return {
            "client_id": self.LINKEDIN_CLIENT_ID,
            "client_secret": self.LINKEDIN_CLIENT_SECRET.get_secret_value(),
            "timeout": self.LINKEDIN_TIMEOUT,
            "enabled": self.LINKEDIN_ENABLED,
        }

    def linkedin_http_kwargs(self, access_token: str) -> LinkedInHTTPKwargs:
        """Map these settings plus a per-user token onto ``linkedin_http_client``.

        Example::

            http = linkedin_http_client(**settings.linkedin_http_kwargs(token))
            client = LinkedInClient(http, enabled=settings.LINKEDIN_ENABLED)

        Args:
            access_token (str): OAuth 2.0 bearer token for the target member
                or organization administrator.

        Returns:
            LinkedInHTTPKwargs: ``access_token``, ``api_version`` and
            ``timeout``.
        """
        return {
            "access_token": access_token,
            "api_version": self.LINKEDIN_API_VERSION,
            "timeout": self.LINKEDIN_TIMEOUT,
        }

    def production_violations(self) -> list[str]:
        """Refuse a production boot when LinkedIn OAuth credentials are missing.

        Skipped entirely when ``LINKEDIN_ENABLED`` is ``False``.

        Returns:
            list[str]: Parent violations plus missing ``LINKEDIN_CLIENT_ID``
            or ``LINKEDIN_CLIENT_SECRET`` entries.
        """
        violations: list[str] = super().production_violations()
        if not self.LINKEDIN_ENABLED:
            return violations
        if not self.LINKEDIN_CLIENT_ID:
            violations.append("LINKEDIN_CLIENT_ID: empty, so LinkedIn OAuth cannot run")
        if not self.LINKEDIN_CLIENT_SECRET.get_secret_value():
            violations.append(
                "LINKEDIN_CLIENT_SECRET: empty, so LinkedIn OAuth cannot exchange "
                "authorization codes"
            )
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"linkedin"`` when ``LINKEDIN_ENABLED`` is off.

        Returns:
            list[str]: Parent entries plus ``"linkedin"`` when disabled.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.LINKEDIN_ENABLED:
            disabled.append("linkedin")
        return disabled


__all__: list[str] = [
    "LinkedInHTTPKwargs",
    "LinkedInOAuthKwargs",
    "LinkedInSettings",
]
