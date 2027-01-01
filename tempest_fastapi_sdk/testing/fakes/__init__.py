"""Stand-ins for the third parties a service talks to.

Every fake here implements one of the SDK's provider seams and talks to
nobody: no credential, no sandbox account, no network. Two uses, one object —
run the app locally without signing up for anything, and assert on a flow in
a test without a hand-written mock.

What separates these from a mock is that they are **steerable**. A mock
answers the call you set up; these hold state and let you move it: mark a Pix
charge paid, retire a push token, make the next send fail with the error the
real client raises. The branch worth testing is usually the failing one, and
against a real provider it is the branch you cannot reach on purpose.

Resolution is lazy, for the reason it is lazy in ``integrations``: a fake
imports its seam's module, so eager imports here would make
``import tempest_fastapi_sdk.testing`` pull genai, push and geo into a
process that asked for a database fixture.

Example:

    >>> from tempest_fastapi_sdk.testing.fakes import FakePixProvider
    >>> provider = FakePixProvider()
"""

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

if TYPE_CHECKING:
    from tempest_fastapi_sdk.testing.fakes.apify import (
        ApifyActorCall as ApifyActorCall,
    )
    from tempest_fastapi_sdk.testing.fakes.apify import (
        FakeApifyClient as FakeApifyClient,
    )
    from tempest_fastapi_sdk.testing.fakes.email import (
        FakeEmailUtils as FakeEmailUtils,
    )
    from tempest_fastapi_sdk.testing.fakes.email import SentEmail as SentEmail
    from tempest_fastapi_sdk.testing.fakes.genai import (
        FakeModerationBackend as FakeModerationBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.genai import (
        FakeStructuredBackend as FakeStructuredBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.genai import (
        FakeTextBackend as FakeTextBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.genai import (
        FakeToolStreamingBackend as FakeToolStreamingBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.genai import (
        StructuredRequest as StructuredRequest,
    )
    from tempest_fastapi_sdk.testing.fakes.geo import (
        FakeGeocodingBackend as FakeGeocodingBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.geo import (
        FakePlacesBackend as FakePlacesBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.geo import (
        FakeRoutingBackend as FakeRoutingBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.gmaps_scraper import (
        FakeGmapsScraperClient as FakeGmapsScraperClient,
    )
    from tempest_fastapi_sdk.testing.fakes.instagram import (
        FakeInstagramClient as FakeInstagramClient,
    )
    from tempest_fastapi_sdk.testing.fakes.instagram import (
        PublishedInstagramMedia as PublishedInstagramMedia,
    )
    from tempest_fastapi_sdk.testing.fakes.keycloak import (
        FakeKeycloakServer as FakeKeycloakServer,
    )
    from tempest_fastapi_sdk.testing.fakes.keycloak import (
        KeycloakActionsEmail as KeycloakActionsEmail,
    )
    from tempest_fastapi_sdk.testing.fakes.linkedin import (
        FakeLinkedInClient as FakeLinkedInClient,
    )
    from tempest_fastapi_sdk.testing.fakes.linkedin import (
        PublishedLinkedInPost as PublishedLinkedInPost,
    )
    from tempest_fastapi_sdk.testing.fakes.linkedin import (
        UploadedLinkedInImage as UploadedLinkedInImage,
    )
    from tempest_fastapi_sdk.testing.fakes.mercado_pago import (
        FakeMercadoPagoOrdersAPI as FakeMercadoPagoOrdersAPI,
    )
    from tempest_fastapi_sdk.testing.fakes.mercado_pago import (
        MercadoPagoDelivery as MercadoPagoDelivery,
    )
    from tempest_fastapi_sdk.testing.fakes.mercado_pago import (
        build_mercado_pago_delivery as build_mercado_pago_delivery,
    )
    from tempest_fastapi_sdk.testing.fakes.payment import (
        FakeCardProvider as FakeCardProvider,
    )
    from tempest_fastapi_sdk.testing.fakes.payment import (
        FakePayoutProvider as FakePayoutProvider,
    )
    from tempest_fastapi_sdk.testing.fakes.payment import (
        FakePixProvider as FakePixProvider,
    )
    from tempest_fastapi_sdk.testing.fakes.product_metrics import (
        FakeProductMetricsRedis as FakeProductMetricsRedis,
    )
    from tempest_fastapi_sdk.testing.fakes.product_metrics import (
        ProductMetricKind as ProductMetricKind,
    )
    from tempest_fastapi_sdk.testing.fakes.product_metrics import (
        ProductMetricSetKind as ProductMetricSetKind,
    )
    from tempest_fastapi_sdk.testing.fakes.push import (
        FakePushDispatcher as FakePushDispatcher,
    )
    from tempest_fastapi_sdk.testing.fakes.push import SentPush as SentPush
    from tempest_fastapi_sdk.testing.fakes.search import (
        FakeWebSearchBackend as FakeWebSearchBackend,
    )
    from tempest_fastapi_sdk.testing.fakes.storage import (
        FakeObjectStorageClient as FakeObjectStorageClient,
    )
    from tempest_fastapi_sdk.testing.fakes.subscriptions import (
        FakeRevenueCatClient as FakeRevenueCatClient,
    )
    from tempest_fastapi_sdk.testing.fakes.whatsapp import (
        FAKE_WEBHOOK_TOKEN_HEADER as FAKE_WEBHOOK_TOKEN_HEADER,
    )
    from tempest_fastapi_sdk.testing.fakes.whatsapp import (
        FakeSentMessage as FakeSentMessage,
    )
    from tempest_fastapi_sdk.testing.fakes.whatsapp import (
        FakeWhatsAppProvider as FakeWhatsAppProvider,
    )
    from tempest_fastapi_sdk.testing.fakes.whatsapp import (
        make_cloud_api_webhook as make_cloud_api_webhook,
    )
    from tempest_fastapi_sdk.testing.fakes.whatsapp import (
        make_evolution_webhook as make_evolution_webhook,
    )
    from tempest_fastapi_sdk.testing.fakes.whatsapp import (
        make_whatsapp_inbound as make_whatsapp_inbound,
    )
    from tempest_fastapi_sdk.testing.fakes.whatsapp import (
        sign_cloud_api_webhook as sign_cloud_api_webhook,
    )
    from tempest_fastapi_sdk.testing.fakes.zap import (
        FakeZapClient as FakeZapClient,
    )
    from tempest_fastapi_sdk.testing.fakes.zap import (
        ZapSentLocation as ZapSentLocation,
    )
    from tempest_fastapi_sdk.testing.fakes.zap import (
        ZapSentStatus as ZapSentStatus,
    )
    from tempest_fastapi_sdk.testing.fakes.zap import (
        ZapSentText as ZapSentText,
    )
    from tempest_fastapi_sdk.testing.fakes.zap import (
        make_zap_inbound as make_zap_inbound,
    )
    from tempest_fastapi_sdk.testing.fakes.zap import (
        make_zap_status as make_zap_status,
    )
    from tempest_fastapi_sdk.testing.fakes.zap import (
        sign_zap_webhook as sign_zap_webhook,
    )

register_extracted_errors(
    "tempest_integrations", "tempest_integrations.identity", "tempest_common.storage"
)

_EXPORTS: dict[str, str] = {
    "ApifyActorCall": "apify",
    "FakeApifyClient": "apify",
    "FakeCardProvider": "payment",
    "FakeEmailUtils": "email",
    "FakeGeocodingBackend": "geo",
    "FakeGmapsScraperClient": "gmaps_scraper",
    "FakeKeycloakServer": "keycloak",
    "FakeInstagramClient": "instagram",
    "FakeLinkedInClient": "linkedin",
    "FakeMercadoPagoOrdersAPI": "mercado_pago",
    "FakeModerationBackend": "genai",
    "FakeObjectStorageClient": "storage",
    "FakePayoutProvider": "payment",
    "FakePixProvider": "payment",
    "FakePlacesBackend": "geo",
    "FakeProductMetricsRedis": "product_metrics",
    "FakePushDispatcher": "push",
    "FakeRevenueCatClient": "subscriptions",
    "FakeRoutingBackend": "geo",
    "FakeStructuredBackend": "genai",
    "FakeTextBackend": "genai",
    "FakeToolStreamingBackend": "genai",
    "FakeWebSearchBackend": "search",
    "FakeZapClient": "zap",
    "KeycloakActionsEmail": "keycloak",
    "MercadoPagoDelivery": "mercado_pago",
    "ProductMetricKind": "product_metrics",
    "ProductMetricSetKind": "product_metrics",
    "PublishedInstagramMedia": "instagram",
    "PublishedLinkedInPost": "linkedin",
    "SentEmail": "email",
    "SentPush": "push",
    "StructuredRequest": "genai",
    "UploadedLinkedInImage": "linkedin",
    "FAKE_WEBHOOK_TOKEN_HEADER": "whatsapp",
    "FakeSentMessage": "whatsapp",
    "FakeWhatsAppProvider": "whatsapp",
    "make_cloud_api_webhook": "whatsapp",
    "make_evolution_webhook": "whatsapp",
    "make_whatsapp_inbound": "whatsapp",
    "sign_cloud_api_webhook": "whatsapp",
    "ZapSentLocation": "zap",
    "ZapSentStatus": "zap",
    "ZapSentText": "zap",
    "build_mercado_pago_delivery": "mercado_pago",
    "make_zap_inbound": "zap",
    "make_zap_status": "zap",
    "sign_zap_webhook": "zap",
}


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import a fake's module the first time the fake is asked for.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The requested fake.

        Raises:
            AttributeError: When this package exports no such name.
        """
        module_name = _EXPORTS.get(name)
        if module_name is None:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        from importlib import import_module

        module = import_module(f"{__name__}.{module_name}")
        return getattr(module, name)


def __dir__() -> list[str]:
    """List what this package exports.

    Returns:
        list[str]: Every fake name, sorted.
    """
    return sorted(_EXPORTS)


__all__: list[str] = sorted(_EXPORTS)
