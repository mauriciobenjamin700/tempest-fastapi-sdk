"""Settings mixin for the zap-api WhatsApp gateway.

Kept in its own module rather than in :mod:`tempest_fastapi_sdk.settings.mixins`,
which is already several thousand lines long. Re-exported from
:mod:`tempest_fastapi_sdk.settings` and from the package root like every other
mixin.
"""

from __future__ import annotations

from pydantic import Field, SecretStr
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings


class ZapHttpKwargs(TypedDict, closed=True):
    """Keyword arguments for ``zap_http_client``.

    Returned by :meth:`ZapSettings.zap_http_kwargs`, typed so the splat is
    checked against the factory's signature.

    Attributes:
        base_url (str): Gateway root URL (``ZAP_BASE_URL``).
        api_key (str): Consumer API key sent in ``x-api-key``
            (``ZAP_API_KEY``).
        timeout (float): Per-request timeout in seconds (``ZAP_TIMEOUT``).
    """

    base_url: str
    api_key: str
    timeout: float


class ZapSettings(BaseAppSettings):
    """Configuration for the zap-api WhatsApp gateway.

    Groups the gateway URL, outbound API key, inbound webhook signing secret,
    request timeout and kill-switch into a single mixin that composes with
    :class:`~tempest_fastapi_sdk.settings.EnvironmentSettings` and splats
    directly into
    :func:`~tempest_fastapi_sdk.integrations.messaging.zap.zap_http_client`.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        ZAP_ENABLED (bool): Kill-switch for the whole integration. ``False``
            skips the production checks below and lists ``"zap"`` in
            :meth:`disabled_integrations`. Default: ``True``.
        ZAP_BASE_URL (str): Root URL of the zap-api gateway (for example
            ``"http://127.0.0.1:3000"``). Default: ``""``.
        ZAP_API_KEY (SecretStr): Consumer API key sent in the ``x-api-key`` header.
            Default: ``""``.
        ZAP_WEBHOOK_SECRET (SecretStr): HMAC-SHA256 secret used to verify incoming
            ``x-zap-signature`` headers. Empty rejects webhook construction
            via ``make_zap_webhook_dependency`` and
            ``make_zap_webhook_router``. Default: ``""``.
        ZAP_TIMEOUT (float): Per-request timeout in seconds for outbound
            gateway calls. Default: ``10.0``.
    """

    ZAP_ENABLED: bool = Field(
        default=True,
        title="zap-api integration enabled",
        description=(
            "Kill-switch for zap-api. ``false`` skips the production checks "
            "that refuse an empty base URL or API key, for deployments that "
            "ship before WhatsApp messaging is configured."
        ),
        examples=[True, False],
    )
    ZAP_BASE_URL: str = Field(
        default="",
        title="zap-api base URL",
        description="Root URL of the zap-api gateway.",
        examples=["", "http://127.0.0.1:3000", "https://zap.internal.example.com"],
    )
    ZAP_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="zap-api key",
        description="Consumer API key sent in the ``x-api-key`` header.",
        examples=["", "zap_live_..."],
    )
    ZAP_WEBHOOK_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="zap-api webhook secret",
        description=(
            "HMAC-SHA256 secret configured on the gateway webhook to verify "
            "the ``x-zap-signature`` header."
        ),
        examples=[""],
    )
    ZAP_TIMEOUT: float = Field(
        default=10.0,
        gt=0.0,
        allow_inf_nan=False,
        title="zap-api request timeout",
        description="Per-request timeout in seconds for outbound zap-api calls.",
        examples=[10.0, 30.0],
    )

    @property
    def zap_webhook_secret(self) -> str | None:
        """Return ``ZAP_WEBHOOK_SECRET`` when configured, or ``None`` when empty.

        Returns:
            str | None: The webhook signing secret, or ``None`` when
            ``ZAP_WEBHOOK_SECRET`` is empty.
        """
        return self.ZAP_WEBHOOK_SECRET.get_secret_value() or None

    def zap_http_kwargs(self) -> ZapHttpKwargs:
        """Map these settings onto ``zap_http_client``.

        Intended to be splatted directly inside the application ``lifespan``::

            async with zap_http_client(**settings.zap_http_kwargs()) as http:
                app.state.zap = ZapClient(http)
                yield

        Returns:
            ZapHttpKwargs: ``base_url``, ``api_key`` and ``timeout``.
        """
        return {
            "base_url": self.ZAP_BASE_URL,
            "api_key": self.ZAP_API_KEY.get_secret_value(),
            "timeout": self.ZAP_TIMEOUT,
        }

    def production_violations(self) -> list[str]:
        """Refuse a production boot when zap-api is enabled without credentials.

        Skipped entirely when ``ZAP_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus entries when ``ZAP_BASE_URL``
            or ``ZAP_API_KEY`` is empty.
        """
        violations: list[str] = super().production_violations()
        if not self.ZAP_ENABLED:
            return violations
        if not self.ZAP_BASE_URL:
            violations.append(
                "ZAP_BASE_URL: empty, so zap-api calls cannot target a gateway"
            )
        if not self.ZAP_API_KEY.get_secret_value():
            violations.append(
                "ZAP_API_KEY: empty, so every zap-api call would be rejected"
            )
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"zap"`` when ``ZAP_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"zap"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.ZAP_ENABLED:
            disabled.append("zap")
        return disabled


__all__: list[str] = ["ZapHttpKwargs", "ZapSettings"]
