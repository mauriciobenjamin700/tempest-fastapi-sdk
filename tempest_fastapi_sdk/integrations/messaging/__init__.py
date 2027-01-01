"""Messaging providers.

One subpackage per provider, carrying its full API plus whatever the
specification leaves out. The clients live in ``tempest-integrations``.

Available:

- **`whatsapp`** — one contract over Evolution API, the Cloud API and zap:
  :class:`~tempest_fastapi_sdk.integrations.messaging.whatsapp.WhatsAppProvider`.
- **`zap`** — the in-house WhatsApp gateway over HTTP. 42 schemas, 35
  operations, a typed client over
  :class:`~tempest_fastapi_sdk.utils.HTTPClient`.
- **`zap_ws`** — the same gateway's WebSocket, generated from its AsyncAPI
  document. Six frames in two tagged unions, over ``websockets``.

.. code-block:: python

    from tempest_fastapi_sdk.utils import HTTPClient
    from tempest_fastapi_sdk.integrations.messaging.zap import (
        SendTextRequest,
        ZapClient,
    )

    http: HTTPClient = HTTPClient(
        base_url="http://127.0.0.1:3000",
        default_headers={"x-api-key": "<your key>"},
    )
    client: ZapClient = ZapClient(http)
    accepted = await client.send_text(
        body=SendTextRequest(to="5511999999999", text="oi"),
        idempotency_key="4f1c…",
    )

!!! warning "A send is not a delivery"
    Every send answers ``202`` with the row it enqueued, not with a
    confirmation that WhatsApp has the message. What happened afterwards
    arrives on the gateway's status webhook, and **that webhook has no
    schema in the specification yet** — so this package does not model it.
    A service that needs delivery state reads it from the webhook itself
    for now.

Importing a provider costs almost nothing: its generated schemas load on
first use, not on import.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.messaging import whatsapp as whatsapp
    from tempest_fastapi_sdk.integrations.messaging import zap as zap
    from tempest_fastapi_sdk.integrations.messaging import zap_ws as zap_ws

_LAZY_SUBPACKAGES: frozenset[str] = frozenset({"whatsapp", "zap", "zap_ws"})
"""Provider subpackages, resolved on first access."""


if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Resolve a messaging subpackage on first access.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The requested subpackage.

        Raises:
            AttributeError: For any other name.
            ModuleNotFoundError: For ``zap_ws`` without the ``[websocket]``
                extra.
        """
        if name in _LAZY_SUBPACKAGES:
            from importlib import import_module

            module = import_module(f"{__name__}.{name}")
            globals()[name] = module
            return module
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List the exported names, loaded or not."""
    return sorted({*globals(), *_LAZY_SUBPACKAGES})


__all__: list[str] = ["whatsapp", "zap"]
