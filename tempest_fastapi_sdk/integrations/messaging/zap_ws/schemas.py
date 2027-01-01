"""Pydantic schemas generated from the zap-api WebSocket OpenAPI specification.

Re-exported from :mod:`tempest_integrations.messaging.zap_ws.schemas`
(``tempest-integrations``). Every name below is the object defined there, not a copy.

The code is generated from the provider's specification in the
``tempest-integrations`` repository, which is where it is regenerated.
"""

from tempest_integrations.messaging.zap_ws.schemas import AckFrame as AckFrame
from tempest_integrations.messaging.zap_ws.schemas import AckFrameEvent as AckFrameEvent
from tempest_integrations.messaging.zap_ws.schemas import AckFrameType as AckFrameType
from tempest_integrations.messaging.zap_ws.schemas import ErrorFrame as ErrorFrame
from tempest_integrations.messaging.zap_ws.schemas import (
    ErrorFrameType as ErrorFrameType,
)
from tempest_integrations.messaging.zap_ws.schemas import SendFrame as SendFrame
from tempest_integrations.messaging.zap_ws.schemas import (
    SendFrameAction as SendFrameAction,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    ServerMessageFrame as ServerMessageFrame,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    ServerMessageFramePayload as ServerMessageFramePayload,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    ServerMessageFramePayloadChatType as ServerMessageFramePayloadChatType,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    ServerMessageFramePayloadDirection as ServerMessageFramePayloadDirection,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    ServerMessageFramePayloadLocation as ServerMessageFramePayloadLocation,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    ServerMessageFrameType as ServerMessageFrameType,
)
from tempest_integrations.messaging.zap_ws.schemas import SocketHeaders as SocketHeaders
from tempest_integrations.messaging.zap_ws.schemas import (
    SubscribeFrame as SubscribeFrame,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    SubscribeFrameAction as SubscribeFrameAction,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    UnsubscribeFrame as UnsubscribeFrame,
)
from tempest_integrations.messaging.zap_ws.schemas import (
    UnsubscribeFrameAction as UnsubscribeFrameAction,
)

__all__: list[str] = [
    "AckFrame",
    "AckFrameEvent",
    "AckFrameType",
    "ErrorFrame",
    "ErrorFrameType",
    "SendFrame",
    "SendFrameAction",
    "ServerMessageFrame",
    "ServerMessageFramePayload",
    "ServerMessageFramePayloadChatType",
    "ServerMessageFramePayloadDirection",
    "ServerMessageFramePayloadLocation",
    "ServerMessageFrameType",
    "SocketHeaders",
    "SubscribeFrame",
    "SubscribeFrameAction",
    "UnsubscribeFrame",
    "UnsubscribeFrameAction",
]
