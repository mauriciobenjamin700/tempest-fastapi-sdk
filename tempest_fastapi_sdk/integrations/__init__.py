"""Ready-made clients for third-party services.

Everything under here talks to somebody else's API. The grouping is by
**what the third party does** (``payment``, ``messaging``, ``storage``,
``identity``, ``subscriptions``, and whatever follows), not by vendor name, so a service
that swaps providers changes one import segment instead of hunting through a
flat namespace.

The clients, the schemas and the webhook checks live in
``tempest-integrations``, which works without a web framework; the paths here
re-export the same objects. What this package adds is the edge: FastAPI
dependencies, routers, the simulator and SQLAlchemy tables. Importing it
registers the SDK's exceptions, so a client raises the class
``register_exception_handlers`` answers. Nothing here is imported by
``import tempest_fastapi_sdk``; reach for the provider you use.

.. code-block:: python

    from tempest_fastapi_sdk.integrations.messaging.zap import ZapClient
    from tempest_fastapi_sdk.integrations.payment.openpix import OpenPixClient
    from tempest_fastapi_sdk.integrations.payment.stripe import StripeClient

!!! info "Why not generate it in each service"
    `tempest openapi-client` still exists and is the right tool for an API
    the SDK does not ship. What lives here are the integrations common
    enough that every service was running the same generation and
    maintaining the same hand-written layer on top.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations import identity as identity
    from tempest_fastapi_sdk.integrations import messaging as messaging
    from tempest_fastapi_sdk.integrations import payment as payment
    from tempest_fastapi_sdk.integrations import places as places
    from tempest_fastapi_sdk.integrations import scraping as scraping
    from tempest_fastapi_sdk.integrations import social as social
    from tempest_fastapi_sdk.integrations import storage as storage
    from tempest_fastapi_sdk.integrations import subscriptions as subscriptions

register_extracted_errors("tempest_integrations", "tempest_common.storage")

__all__: list[str] = [
    "identity",
    "messaging",
    "payment",
    "places",
    "scraping",
    "social",
    "storage",
    "subscriptions",
]

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Resolve an integration subpackage on first access."""
        if name in __all__:
            from importlib import import_module

            module = import_module(f"{__name__}.{name}")
            globals()[name] = module
            return module
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List the exported integration subpackages."""
    return sorted({*globals(), *__all__})
