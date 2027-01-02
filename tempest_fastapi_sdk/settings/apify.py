"""Settings mixin for the Apify REST API v2 integration.

Kept in its own module rather than in :mod:`tempest_fastapi_sdk.settings.mixins`,
which is already several thousand lines long. Re-exported from
:mod:`tempest_fastapi_sdk.settings` like every other mixin.
"""

from __future__ import annotations

from pydantic import Field, SecretStr
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings


class ApifyHttpKwargs(TypedDict, closed=True):
    """Keyword arguments for ``apify_http_client``.

    Returned by :meth:`ApifySettings.apify_http_kwargs`, typed so the splat
    is checked against
    :func:`~tempest_fastapi_sdk.integrations.scraping.apify.apify_http_client`.

    Attributes:
        api_token (str): ``APIFY_API_TOKEN``.
        base_url (str): ``APIFY_BASE_URL``.
        timeout (float): ``APIFY_TIMEOUT``.
    """

    api_token: str
    base_url: str
    timeout: float


class ApifySettings(BaseAppSettings):
    """Credentials, endpoint and kill-switch for the Apify REST API v2 client.

    Mirrors the arguments of
    :func:`tempest_fastapi_sdk.integrations.scraping.apify.apify_http_client`.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        APIFY_ENABLED (bool): Kill-switch for the Apify integration. Setting
            it to ``False`` skips the production check below and appends
            ``"apify"`` to :meth:`disabled_integrations`. Default: ``True``.
        APIFY_API_TOKEN (SecretStr): Personal API token sent as
            ``Authorization: Bearer <token>``. Never placed in the URL query
            string. Default: ``""``.
        APIFY_BASE_URL (str): Base URL of the Apify REST API v2.
            Default: ``"https://api.apify.com/v2"``.
        APIFY_TIMEOUT (float): Per-request HTTP timeout in seconds for
            synchronous actor runs. Default: ``120.0``.
    """

    APIFY_ENABLED: bool = Field(
        default=True,
        title="Apify integration enabled",
        description=(
            "Kill-switch for Apify. Setting false skips the production check "
            "that refuses an empty API token and lists 'apify' in "
            "disabled_integrations()."
        ),
        examples=[True, False],
    )
    APIFY_API_TOKEN: SecretStr = Field(
        default=SecretStr(""),
        title="Apify API token",
        description=(
            "Apify personal API token sent in the Authorization Bearer header."
        ),
        examples=["", "apify_api_..."],
    )
    APIFY_BASE_URL: str = Field(
        default="https://api.apify.com/v2",
        title="Apify API base URL",
        description=(
            "Base URL of the Apify REST API v2. Override only for a proxy or "
            "a local fixture server."
        ),
        examples=["https://api.apify.com/v2"],
    )
    APIFY_TIMEOUT: float = Field(
        default=120.0,
        gt=0.0,
        title="Apify request timeout (seconds)",
        description=(
            "Per-request timeout in seconds for synchronous Apify actor runs."
        ),
        examples=[120.0, 60.0],
    )

    def apify_http_kwargs(self) -> ApifyHttpKwargs:
        """Map these settings onto :func:`apify_http_client`.

        Example::

            client = ApifyClient(apify_http_client(**settings.apify_http_kwargs()))

        Returns:
            ApifyHttpKwargs: ``api_token``, ``base_url`` and ``timeout``.
        """
        return {
            "api_token": self.APIFY_API_TOKEN.get_secret_value(),
            "base_url": self.APIFY_BASE_URL,
            "timeout": self.APIFY_TIMEOUT,
        }

    def production_violations(self) -> list[str]:
        """Refuse a production boot when Apify is enabled without a token.

        Skipped when ``APIFY_ENABLED`` is ``False``.

        Returns:
            list[str]: The parent's entries, plus one when
            ``APIFY_API_TOKEN`` is empty while ``APIFY_ENABLED`` is ``True``.
        """
        violations: list[str] = super().production_violations()
        if not self.APIFY_ENABLED:
            return violations
        if not self.APIFY_API_TOKEN.get_secret_value():
            violations.append("APIFY_API_TOKEN: empty while APIFY_ENABLED is true")
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"apify"`` when ``APIFY_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"apify"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.APIFY_ENABLED:
            disabled.append("apify")
        return disabled


__all__: list[str] = ["ApifyHttpKwargs", "ApifySettings"]
