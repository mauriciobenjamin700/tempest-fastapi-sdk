"""OpenPix, Mercado Pago and RevenueCat settings mixins."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr

from tempest_fastapi_sdk.settings.base import BaseAppSettings
from tempest_fastapi_sdk.settings.kwargs import HTTPClientKwargs


class OpenPixSettings(BaseAppSettings):
    """OpenPix / Woovi credentials and environment.

    Every other integration with a credential ships a mixin like this one;
    OpenPix did not, so a service repeated the AppID field and the base-URL
    lookup by hand. :meth:`openpix_kwargs` closes that, and it also hides the
    one thing about this API that is easy to get wrong: the AppID travels in
    ``Authorization`` **raw**, with no ``Bearer`` prefix.

    The environment is a string here rather than
    :class:`~tempest_fastapi_sdk.integrations.payment.openpix.OpenPixEnvironmentEnum`
    on purpose: settings must not pull the integrations namespace, which is
    lazy so ``import tempest_fastapi_sdk`` never pays for 373 generated names.
    :meth:`openpix_kwargs` imports the enum when it runs, so the base URL still
    has a single source of truth.

    Deliberately no ``enabled`` property, unlike the push mixins: three of them
    already define one, and a service that takes Pix **and** sends push would
    inherit a collision. Check
    ``bool(settings.OPENPIX_APP_ID.get_secret_value())`` instead.

    Each attribute below is also the name of the environment variable that sets
    it (matched case-sensitively, no prefix).

    Attributes:
        OPENPIX_APP_ID (SecretStr): The AppID issued by OpenPix/Woovi, sent raw in
            ``Authorization``. Default: ``""`` (calls will be rejected).
        OPENPIX_ENVIRONMENT (Literal["production", "sandbox"]): Which API to
            talk to. Default: ``"sandbox"`` — pointing at production by
            accident charges real money, while pointing at sandbox by accident
            fails loudly.
    """

    OPENPIX_APP_ID: SecretStr = Field(
        default=SecretStr(""),
        title="OpenPix AppID",
        description=(
            "AppID issued by OpenPix/Woovi. Sent raw in the ``Authorization`` "
            "header — no ``Bearer`` prefix."
        ),
        examples=["", "Q2xpZW50X0lkX2E1…"],
    )
    OPENPIX_ENVIRONMENT: Literal["production", "sandbox"] = Field(
        default="sandbox",
        title="OpenPix environment",
        description=(
            "Which API to talk to. Sandbox by default: charging real money by "
            "accident is worse than failing against the test host."
        ),
        examples=["sandbox", "production"],
    )

    def openpix_kwargs(self) -> HTTPClientKwargs:
        """Map these settings onto the ``HTTPClient`` the client wraps.

        :class:`~tempest_fastapi_sdk.integrations.payment.openpix.OpenPixClient`
        takes an already-configured ``HTTPClient`` and reads its credentials
        from ``default_headers``, so this returns what that client needs::

            client = OpenPixClient(HTTPClient(**settings.openpix_kwargs()))

        Returns:
            HTTPClientKwargs: ``base_url`` resolved from the environment, plus
            the ``Authorization`` header carrying the AppID.
        """
        from tempest_fastapi_sdk.integrations.payment.openpix.environment import (
            OpenPixEnvironmentEnum,
        )

        environment = OpenPixEnvironmentEnum(self.OPENPIX_ENVIRONMENT)
        return {
            "base_url": environment.base_url,
            "default_headers": {
                "Authorization": self.OPENPIX_APP_ID.get_secret_value()
            },
        }


class MercadoPagoSettings(BaseAppSettings):
    """Mercado Pago credentials.

    Two secrets with different jobs: the access token authenticates *you*
    to Mercado Pago, and the webhook secret authenticates *them* to you.
    Both are here because a service that charges needs both, and leaving
    the second one to be improvised is how an unverified webhook endpoint
    ships.

    Deliberately no environment field, unlike
    :class:`OpenPixSettings`. Measured on the pinned specification: Mercado
    Pago declares a **single** server, ``https://api.mercadopago.com``, so
    what separates a test charge from a real one is which token you hold.
    An environment enum here would suggest a safety net that does not
    exist — and would let someone believe a "sandbox" setting protects them
    while a production token moves real money.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        MERCADOPAGO_ACCESS_TOKEN (SecretStr): The access token, sent as
            ``Authorization: Bearer <token>``. Default: ``""`` (calls will
            be rejected).
        MERCADOPAGO_WEBHOOK_SECRET (SecretStr): The secret that signs incoming
            notifications. Default: ``""`` — and an empty secret makes
            ``verify_signature`` return ``False`` for everything, rather
            than accepting everything.
        MERCADOPAGO_BASE_URL (str): The host :meth:`mercado_pago_kwargs`
            points the client at. Default: ``DEFAULT_BASE_URL``
            (``https://api.mercadopago.com``). Change it only to aim a
            development service at the simulator
            (``tempest mercado-pago fake-api``); anything else in production
            is reported by :meth:`production_violations`, because the access
            token travels to whatever host this names.
    """

    MERCADOPAGO_ACCESS_TOKEN: SecretStr = Field(
        default=SecretStr(""),
        title="Mercado Pago access token",
        description=(
            "Access token issued by Mercado Pago. Sent as "
            "``Authorization: Bearer <token>``. A test token and a "
            "production token differ only in value — the host is the same."
        ),
        examples=["", "APP_USR-1234567890abcdef-…"],
    )
    MERCADOPAGO_WEBHOOK_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Mercado Pago webhook secret",
        description=(
            "Secret from the dashboard used to verify the ``x-signature`` "
            "header on incoming notifications. Empty rejects every "
            "delivery, which is the safe default."
        ),
        examples=[""],
    )
    MERCADOPAGO_BASE_URL: str = Field(
        default="https://api.mercadopago.com",
        title="Mercado Pago API base URL",
        description=(
            "Host the Mercado Pago client calls. Leave the default in "
            "production; point it at ``tempest mercado-pago fake-api`` "
            "(``http://127.0.0.1:8090``) to run a development service "
            "against the offline simulator."
        ),
        examples=["https://api.mercadopago.com", "http://127.0.0.1:8090"],
    )

    def production_violations(self) -> list[str]:
        """Refuse a Mercado Pago host other than the provider's in production.

        Returns:
            list[str]: The parent's entries plus one when
            ``MERCADOPAGO_BASE_URL`` is not ``DEFAULT_BASE_URL`` — the
            access token is sent to that host on every call. Empty is not
            a violation: :meth:`mercado_pago_kwargs` falls back to
            ``DEFAULT_BASE_URL`` for it, so the token goes to the provider.
        """
        from tempest_fastapi_sdk.integrations.payment.mercado_pago.environment import (
            DEFAULT_BASE_URL,
        )

        violations: list[str] = super().production_violations()
        configured: str = self.MERCADOPAGO_BASE_URL or DEFAULT_BASE_URL
        if configured.rstrip("/") != DEFAULT_BASE_URL.rstrip("/"):
            violations.append(
                "MERCADOPAGO_BASE_URL: not the Mercado Pago API host "
                "(the access token is sent there)"
            )
        return violations

    def mercado_pago_kwargs(self) -> HTTPClientKwargs:
        """Map these settings onto the ``HTTPClient`` the client wraps.

        Returns:
            HTTPClientKwargs: ``base_url`` and the ``Authorization`` header,
            ready for::

                client = MercadoPagoClient(
                    HTTPClient(**settings.mercado_pago_kwargs())
                )

        Note the ``Bearer`` prefix — the opposite of OpenPix, which takes
        its AppID raw. Getting that backwards is a 401 on every call, and
        it is exactly the kind of thing this method exists to settle once.

        An empty ``MERCADOPAGO_ACCESS_TOKEN`` sends no ``Authorization``
        header at all: ``Bearer `` with nothing after it is an illegal header
        value that ``httpx`` refuses before sending
        (``httpx.LocalProtocolError``), which made a development service
        pointed at ``tempest mercado-pago fake-api`` fail on every call until
        it set a placeholder token the fake-api never reads.
        """
        from tempest_fastapi_sdk.integrations.payment.mercado_pago.environment import (
            DEFAULT_BASE_URL,
        )

        token = self.MERCADOPAGO_ACCESS_TOKEN.get_secret_value()
        return {
            "base_url": self.MERCADOPAGO_BASE_URL or DEFAULT_BASE_URL,
            "default_headers": {"Authorization": f"Bearer {token}"} if token else {},
        }


class RevenueCatSettings(BaseAppSettings):
    """RevenueCat credentials: two webhook secrets and one API key.

    The webhook secrets authenticate *RevenueCat* to you; the API key
    authenticates *you* to RevenueCat, for the reconciliation read. All three
    are documented on https://www.revenuecat.com/docs/integrations/webhooks
    and https://www.revenuecat.com/docs/api-v1.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        REVENUECAT_WEBHOOK_SECRET (SecretStr): The ``Authorization`` header value
            typed in the dashboard's webhook integration. Default ``""``.
            Empty means the header is not checked; with the signing secret
            empty too, the webhook refuses every delivery rather than accept
            every one.
        REVENUECAT_WEBHOOK_SIGNING_SECRET (SecretStr): The HMAC signing secret,
            when "HMAC webhook signing" is enabled on the integration. Empty
            means signing is not checked; with ``REVENUECAT_WEBHOOK_SECRET``
            empty too, every delivery is refused.
        REVENUECAT_API_KEY (SecretStr): A **secret** API key (``sk_...``) for
            ``GET /v1/subscribers``. Empty disables reconciliation.
        REVENUECAT_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` skips the production check below and lists
            ``"revenuecat"`` in :meth:`disabled_integrations`. Nothing
            else changes: the webhook dependency reads its secrets, not
            this flag, so with both secrets empty it keeps refusing every
            delivery with ``401``. Default: ``True``.
    """

    REVENUECAT_ENABLED: bool = Field(
        default=True,
        title="RevenueCat integration enabled",
        description=(
            "Kill-switch for RevenueCat. ``false`` skips the production "
            "check that refuses empty webhook secrets, for a deployment that "
            "ships before the store integration is configured."
        ),
        examples=[True, False],
    )

    REVENUECAT_WEBHOOK_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="RevenueCat webhook authorization value",
        description=(
            "Value configured as the webhook's authorization header in the "
            "RevenueCat dashboard. Empty skips the header check; with the "
            "signing secret empty too, every delivery is rejected."
        ),
        examples=[""],
    )
    REVENUECAT_WEBHOOK_SIGNING_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="RevenueCat webhook HMAC signing secret",
        description=(
            "Signing secret shown once when HMAC webhook signing is enabled. "
            "Empty skips the signature check."
        ),
        examples=[""],
    )
    REVENUECAT_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="RevenueCat secret API key",
        description=(
            "Secret API key sent as ``Authorization: Bearer <key>`` to the "
            "REST API v1. Never ship it in the app."
        ),
        examples=["", "sk_…"],
    )

    def revenuecat_kwargs(self) -> HTTPClientKwargs:
        """Map these settings onto the ``HTTPClient`` the client wraps.

        Returns:
            HTTPClientKwargs: ``base_url`` and the ``Authorization`` header,
            ready for::

                client = RevenueCatClient(HTTPClient(**settings.revenuecat_kwargs()))
        """
        from tempest_fastapi_sdk.integrations.subscriptions.revenuecat.client import (
            REVENUECAT_API_BASE_URL,
        )

        return {
            "base_url": REVENUECAT_API_BASE_URL,
            "default_headers": {
                "Authorization": f"Bearer {self.REVENUECAT_API_KEY.get_secret_value()}",
                "Accept": "application/json",
            },
        }

    def production_violations(self) -> list[str]:
        """Refuse a production boot that would reject every webhook.

        With both webhook secrets empty the endpoint refuses everything —
        safe, but in production it means every purchase, renewal and
        expiration is answered ``401`` and dropped after RevenueCat's last
        retry. That is an outage, so it fails the boot. Either secret alone
        is a configured service: the webhook dependency checks each filled
        secret and skips an empty one, so HMAC alone (or the header alone)
        authenticates.

        Skipped entirely when ``REVENUECAT_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus one when neither webhook
            secret is set.
        """
        violations: list[str] = super().production_violations()
        if not self.REVENUECAT_ENABLED:
            return violations
        if (
            not self.REVENUECAT_WEBHOOK_SECRET.get_secret_value()
            and not self.REVENUECAT_WEBHOOK_SIGNING_SECRET.get_secret_value()
        ):
            violations.append(
                "REVENUECAT_WEBHOOK_SECRET: empty, so every RevenueCat webhook "
                "is refused"
            )
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"revenuecat"`` when ``REVENUECAT_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"revenuecat"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.REVENUECAT_ENABLED:
            disabled.append("revenuecat")
        return disabled
