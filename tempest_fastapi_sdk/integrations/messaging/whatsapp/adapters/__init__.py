"""Providers translated into the canonical WhatsApp contract.

One module per provider. An adapter knows its provider and the contract in
:mod:`tempest_fastapi_sdk.integrations.messaging.whatsapp.base`; the contract knows no
adapter.

Resolution is lazy, so that a service loads the surface of the one provider it
uses.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.cloud_api import (
        CLOUD_API_BASE_URL as CLOUD_API_BASE_URL,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.cloud_api import (
        CLOUD_API_OUTSIDE_WINDOW_CODES as CLOUD_API_OUTSIDE_WINDOW_CODES,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.cloud_api import (
        CLOUD_API_SIGNATURE_HEADER as CLOUD_API_SIGNATURE_HEADER,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.cloud_api import (
        DEFAULT_GRAPH_VERSION as DEFAULT_GRAPH_VERSION,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.cloud_api import (
        META_MEDIA_HOST_SUFFIXES as META_MEDIA_HOST_SUFFIXES,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.cloud_api import (
        CloudApiWhatsAppProvider as CloudApiWhatsAppProvider,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.evolution import (
        EVOLUTION_TOKEN_HEADER as EVOLUTION_TOKEN_HEADER,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.evolution import (
        EvolutionWhatsAppProvider as EvolutionWhatsAppProvider,
    )
    from tempest_fastapi_sdk.integrations.messaging.whatsapp.adapters.zap import (
        ZapWhatsAppProvider as ZapWhatsAppProvider,
    )

_EXPORTS: dict[str, str] = {
    "CLOUD_API_BASE_URL": "cloud_api",
    "CLOUD_API_OUTSIDE_WINDOW_CODES": "cloud_api",
    "CLOUD_API_SIGNATURE_HEADER": "cloud_api",
    "DEFAULT_GRAPH_VERSION": "cloud_api",
    "META_MEDIA_HOST_SUFFIXES": "cloud_api",
    "CloudApiWhatsAppProvider": "cloud_api",
    "EVOLUTION_TOKEN_HEADER": "evolution",
    "EvolutionWhatsAppProvider": "evolution",
    "ZapWhatsAppProvider": "zap",
}
"""Public name to the module that defines it."""


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Resolve an adapter name on first access.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object.

        Raises:
            AttributeError: For any other name.
        """
        from importlib import import_module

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
    "ZapWhatsAppProvider",
]
