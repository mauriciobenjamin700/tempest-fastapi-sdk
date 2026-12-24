"""Ready-made clients for third-party services.

Everything under here talks to somebody else's API. The grouping is by
**what the third party does** (``payment``, ``messaging``, ``storage``,
``subscriptions``, and whatever follows), not by vendor name, so a service
that swaps providers changes one import segment instead of hunting through a
flat namespace.

Each integration is a subpackage that ships the provider's whole surface —
generated from their OpenAPI specification and checked in — next to the
hand-written pieces the specification does not describe. Nothing here is
imported by ``import tempest_fastapi_sdk``; reach for the provider you use.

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

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations import messaging as messaging
    from tempest_fastapi_sdk.integrations import payment as payment
    from tempest_fastapi_sdk.integrations import places as places
    from tempest_fastapi_sdk.integrations import scraping as scraping
    from tempest_fastapi_sdk.integrations import social as social
    from tempest_fastapi_sdk.integrations import storage as storage
    from tempest_fastapi_sdk.integrations import subscriptions as subscriptions

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load a re-exported name from its submodule on first access.

        Hidden from type checkers on purpose: a visible ``__getattr__``
        would make every unknown attribute type as ``Any`` instead of an
        error.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The re-exported object, or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, {}, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "messaging",
    "payment",
    "places",
    "scraping",
    "social",
    "storage",
    "subscriptions",
]
