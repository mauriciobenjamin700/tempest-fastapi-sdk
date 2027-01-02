"""Settings mixin for the Instagram OAuth and publishing integration.

Kept in its own module so ``import tempest_fastapi_sdk.settings`` stays free of
``tempest_fastapi_sdk.integrations`` and ``httpx``. Re-exported from
:mod:`tempest_fastapi_sdk.settings` like every other mixin.
"""

from __future__ import annotations

import re

from pydantic import Field, SecretStr, field_validator
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings

_DEFAULT_GRAPH_VERSION: str = "v27.0"
_GRAPH_VERSION_PATTERN: re.Pattern[str] = re.compile(r"^v[0-9]{1,3}\.[0-9]$")


class InstagramOAuthKwargs(TypedDict, closed=True):
    """Keyword arguments for ``InstagramOAuthClient.__init__``.

    Attributes:
        client_id (str): ``INSTAGRAM_CLIENT_ID``.
        client_secret (str): ``INSTAGRAM_CLIENT_SECRET``.
        graph_version (str): ``INSTAGRAM_GRAPH_VERSION``.
        timeout (float): ``INSTAGRAM_TIMEOUT``.
        enabled (bool): ``INSTAGRAM_ENABLED``.
    """

    client_id: str
    client_secret: str
    graph_version: str
    timeout: float
    enabled: bool


class InstagramHTTPKwargs(TypedDict, closed=True):
    """Keyword arguments for ``instagram_http_client``.

    Attributes:
        access_token (str): Token of the professional account.
        graph_version (str): ``INSTAGRAM_GRAPH_VERSION``.
        timeout (float): ``INSTAGRAM_TIMEOUT``.
    """

    access_token: str
    graph_version: str
    timeout: float


class InstagramSettings(BaseAppSettings):
    """Instagram app credentials, Graph API version and kill-switch.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        INSTAGRAM_ENABLED (bool): Kill-switch for the integration. ``False``
            skips :meth:`production_violations`, appends ``"instagram"`` to
            :meth:`disabled_integrations`, and forwards ``enabled=False`` in
            :meth:`instagram_oauth_kwargs`. Default: ``True``.
        INSTAGRAM_CLIENT_ID (str): Instagram App ID from the Meta app
            dashboard. Default: ``""``.
        INSTAGRAM_CLIENT_SECRET (SecretStr): Instagram App Secret. Default:
            ``""``.
        INSTAGRAM_GRAPH_VERSION (str): Graph API version. Default: ``"v27.0"``.
        INSTAGRAM_TIMEOUT (float): Per-request HTTP timeout in seconds. Must
            be greater than zero. Default: ``30.0``.
    """

    INSTAGRAM_ENABLED: bool = Field(
        default=True,
        title="Instagram integration enabled",
        description=(
            "Kill-switch for Instagram publishing. Setting it to false skips "
            "the production guard and lists 'instagram' in "
            "disabled_integrations()."
        ),
        examples=[True, False],
    )
    INSTAGRAM_CLIENT_ID: str = Field(
        default="",
        title="Instagram App ID",
        description="Instagram App ID from the Meta app dashboard.",
        examples=["", "990602627938098"],
    )
    INSTAGRAM_CLIENT_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Instagram App Secret",
        description="Instagram App Secret from the Meta app dashboard.",
        examples=[""],
    )
    INSTAGRAM_GRAPH_VERSION: str = Field(
        default=_DEFAULT_GRAPH_VERSION,
        title="Graph API version",
        description="Graph API version used by every Instagram call.",
        examples=["v27.0", "v26.0"],
    )
    INSTAGRAM_TIMEOUT: float = Field(
        default=30.0,
        gt=0.0,
        title="Instagram HTTP timeout",
        description="Per-request timeout in seconds for Instagram HTTP calls.",
        examples=[30.0, 15.0],
    )

    @field_validator("INSTAGRAM_GRAPH_VERSION")
    @classmethod
    def _validate_graph_version(cls, value: str) -> str:
        """Ensure ``INSTAGRAM_GRAPH_VERSION`` looks like ``v27.0``.

        Args:
            value (str): Candidate version string.

        Returns:
            str: The version without surrounding spaces.

        Raises:
            ValueError: When ``value`` has any other format.
        """
        normalized: str = value.strip()
        if not _GRAPH_VERSION_PATTERN.fullmatch(normalized):
            raise ValueError(
                f"INSTAGRAM_GRAPH_VERSION must look like 'v27.0', got {value!r}"
            )
        return normalized

    def instagram_oauth_kwargs(self) -> InstagramOAuthKwargs:
        """Map these settings onto ``InstagramOAuthClient``.

        Example::

            oauth = InstagramOAuthClient(**settings.instagram_oauth_kwargs())

        Returns:
            InstagramOAuthKwargs: ``client_id``, ``client_secret``,
            ``graph_version``, ``timeout`` and ``enabled``.
        """
        return {
            "client_id": self.INSTAGRAM_CLIENT_ID,
            "client_secret": self.INSTAGRAM_CLIENT_SECRET.get_secret_value(),
            "graph_version": self.INSTAGRAM_GRAPH_VERSION,
            "timeout": self.INSTAGRAM_TIMEOUT,
            "enabled": self.INSTAGRAM_ENABLED,
        }

    def instagram_http_kwargs(self, access_token: str) -> InstagramHTTPKwargs:
        """Map these settings plus an account token onto ``instagram_http_client``.

        Example::

            http = instagram_http_client(**settings.instagram_http_kwargs(token))
            client = InstagramClient(http, enabled=settings.INSTAGRAM_ENABLED)

        Args:
            access_token (str): Token of the professional account.

        Returns:
            InstagramHTTPKwargs: ``access_token``, ``graph_version`` and
            ``timeout``.
        """
        return {
            "access_token": access_token,
            "graph_version": self.INSTAGRAM_GRAPH_VERSION,
            "timeout": self.INSTAGRAM_TIMEOUT,
        }

    def production_violations(self) -> list[str]:
        """Refuse a production boot when the app credentials are missing.

        Skipped entirely when ``INSTAGRAM_ENABLED`` is ``False``.

        Returns:
            list[str]: Parent violations plus missing ``INSTAGRAM_CLIENT_ID``
            or ``INSTAGRAM_CLIENT_SECRET`` entries.
        """
        violations: list[str] = super().production_violations()
        if not self.INSTAGRAM_ENABLED:
            return violations
        if not self.INSTAGRAM_CLIENT_ID:
            violations.append(
                "INSTAGRAM_CLIENT_ID: empty, so Instagram sign-in cannot run"
            )
        if not self.INSTAGRAM_CLIENT_SECRET.get_secret_value():
            violations.append(
                "INSTAGRAM_CLIENT_SECRET: empty, so Instagram sign-in cannot "
                "exchange authorization codes"
            )
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"instagram"`` when ``INSTAGRAM_ENABLED`` is off.

        Returns:
            list[str]: Parent entries plus ``"instagram"`` when disabled.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.INSTAGRAM_ENABLED:
            disabled.append("instagram")
        return disabled


__all__: list[str] = [
    "InstagramHTTPKwargs",
    "InstagramOAuthKwargs",
    "InstagramSettings",
]
