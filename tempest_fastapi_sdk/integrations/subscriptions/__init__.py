"""Subscription providers — recurring access sold through someone else's store.

The grouping is by what the third party does, as in ``payment`` and
``messaging``: a service that moves from one subscription platform to another
changes one import segment.

Available:

- **`revenuecat`** — RevenueCat, the layer most Flutter and native apps use
  over App Store and Google Play billing. Webhook authentication, a router
  that records each event once in a
  :class:`~tempest_fastapi_sdk.db.WebhookInbox`, typed event models, a
  normalized subscription state, and ``GET /v1/subscribers`` for
  reconciliation. Hand-written: the OpenAPI document RevenueCat links for v1
  declares no paths.

.. code-block:: python

    from tempest_fastapi_sdk.integrations.subscriptions.revenuecat import (
        RevenueCatEvent,
        normalize,
    )
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.subscriptions import revenuecat as revenuecat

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


__all__: list[str] = ["revenuecat"]
