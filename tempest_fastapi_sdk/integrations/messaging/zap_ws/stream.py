"""Typed WebSocket client of the zap-api gateway.

Re-exported from :mod:`tempest_integrations.messaging.zap_ws.stream`
(``tempest-integrations``). Every name below is the object defined there, not a
copy. ``websockets`` is imported first so a service without the ``[websocket]``
extra keeps getting ``ModuleNotFoundError``: the package turns it into a plain
``ImportError``, which ``except ModuleNotFoundError`` does not catch.
"""

import websockets.asyncio.client  # noqa: F401
from tempest_integrations.messaging.zap_ws.stream import DEFAULT_URL as DEFAULT_URL
from tempest_integrations.messaging.zap_ws.stream import ZapStream as ZapStream
from tempest_integrations.messaging.zap_ws.stream import (
    ZapStreamClientFrame as ZapStreamClientFrame,
)
from tempest_integrations.messaging.zap_ws.stream import (
    ZapStreamFrameError as ZapStreamFrameError,
)
from tempest_integrations.messaging.zap_ws.stream import (
    ZapStreamServerFrame as ZapStreamServerFrame,
)

__all__: list[str] = [
    "DEFAULT_URL",
    "ZapStream",
    "ZapStreamClientFrame",
    "ZapStreamFrameError",
    "ZapStreamServerFrame",
]
