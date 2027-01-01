"""WhatsApp behind one contract, whichever provider is configured.

A service depends on
:class:`~tempest_fastapi_sdk.integrations.messaging.whatsapp.base.WhatsAppProvider`
and gets normalized messages back. The translations live in
:mod:`tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters`.

Names resolve on first access, so importing this package loads no provider's
generated schemas.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.messaging.whatsapp import adapters as adapters
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        CLOUD_API_BASE_URL as CLOUD_API_BASE_URL,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        CLOUD_API_OUTSIDE_WINDOW_CODES as CLOUD_API_OUTSIDE_WINDOW_CODES,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        CLOUD_API_SIGNATURE_HEADER as CLOUD_API_SIGNATURE_HEADER,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        DEFAULT_GRAPH_VERSION as DEFAULT_GRAPH_VERSION,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        EVOLUTION_TOKEN_HEADER as EVOLUTION_TOKEN_HEADER,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        META_MEDIA_HOST_SUFFIXES as META_MEDIA_HOST_SUFFIXES,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        CloudApiWhatsAppProvider as CloudApiWhatsAppProvider,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        EvolutionWhatsAppProvider as EvolutionWhatsAppProvider,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters import (
        ZapWhatsAppProvider as ZapWhatsAppProvider,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppCapabilityEnum as WhatsAppCapabilityEnum,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppConnectionStatus as WhatsAppConnectionStatus,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppInboundMessage as WhatsAppInboundMessage,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppLocation as WhatsAppLocation,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppMedia as WhatsAppMedia,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppMessageTypeEnum as WhatsAppMessageTypeEnum,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppProvider as WhatsAppProvider,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppProviderNameEnum as WhatsAppProviderNameEnum,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.base import (
        WhatsAppSendResult as WhatsAppSendResult,
    )

_EXPORTS: dict[str, str] = {
    "CLOUD_API_BASE_URL": "adapters",
    "CLOUD_API_OUTSIDE_WINDOW_CODES": "adapters",
    "CLOUD_API_SIGNATURE_HEADER": "adapters",
    "DEFAULT_GRAPH_VERSION": "adapters",
    "META_MEDIA_HOST_SUFFIXES": "adapters",
    "CloudApiWhatsAppProvider": "adapters",
    "EVOLUTION_TOKEN_HEADER": "adapters",
    "EvolutionWhatsAppProvider": "adapters",
    "ZapWhatsAppProvider": "adapters",
    "WhatsAppCapabilityEnum": "base",
    "WhatsAppConnectionStatus": "base",
    "WhatsAppInboundMessage": "base",
    "WhatsAppLocation": "base",
    "WhatsAppMedia": "base",
    "WhatsAppMessageTypeEnum": "base",
    "WhatsAppProvider": "base",
    "WhatsAppProviderNameEnum": "base",
    "WhatsAppSendResult": "base",
}
"""Public name to the module that defines it."""


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Resolve a contract name, or the adapters, on first access.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object or subpackage.

        Raises:
            AttributeError: For any other name.
        """
        from importlib import import_module

        if name == "adapters":
            return import_module(f"{__name__}.{name}")
        module_name = _EXPORTS.get(name)
        if module_name is None:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return getattr(import_module(f"{__name__}.{module_name}"), name)


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: The public names, sorted.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "CLOUD_API_BASE_URL",
    "CLOUD_API_OUTSIDE_WINDOW_CODES",
    "CLOUD_API_SIGNATURE_HEADER",
    "DEFAULT_GRAPH_VERSION",
    "EVOLUTION_TOKEN_HEADER",
    "META_MEDIA_HOST_SUFFIXES",
    "CloudApiWhatsAppProvider",
    "EvolutionWhatsAppProvider",
    "WhatsAppCapabilityEnum",
    "WhatsAppConnectionStatus",
    "WhatsAppInboundMessage",
    "WhatsAppLocation",
    "WhatsAppMedia",
    "WhatsAppMessageTypeEnum",
    "WhatsAppProvider",
    "WhatsAppProviderNameEnum",
    "WhatsAppSendResult",
    "ZapWhatsAppProvider",
    "adapters",
]
