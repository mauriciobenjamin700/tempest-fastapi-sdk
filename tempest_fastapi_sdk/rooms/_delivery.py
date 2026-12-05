"""Bounded writes from a room to its peers.

Every write the registry makes to a peer goes through here, so a peer that
stops reading costs the sender at most ``send_timeout`` instead of holding
it until the TCP window opens again, which may be never.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

if TYPE_CHECKING:
    from tempest_fastapi_sdk.rooms.registry import RoomPeer

logger: logging.Logger = logging.getLogger("tempest_fastapi_sdk.rooms.registry")

CLOSE_TIMEOUT_SECONDS: Final[float] = 1.0
"""How long closing a peer may take before it is abandoned.

A close goes out behind the same full buffer that got the peer evicted, so
it may never leave. Same bound as the ``WebSocketHub`` eviction close.
"""


@runtime_checkable
class TextRoomPeer(Protocol):
    """A peer that takes a control message already encoded as JSON text.

    Both shipped peers implement it, so a fan-out encodes the message once
    instead of once per player. A custom :class:`RoomPeer` without it keeps
    receiving the ``dict`` through ``send_json``.
    """

    async def send_text(self, text: str, /) -> None:
        """Send one control message already encoded.

        Args:
            text (str): The JSON text of the message.
        """
        ...


def encode_message(message: dict[str, Any]) -> str:
    """Encode a control message the way both shipped peers do.

    Args:
        message (dict[str, Any]): The message.

    Returns:
        str: Compact JSON text.
    """
    return json.dumps(message, separators=(",", ":"))


async def send_message(
    peer: RoomPeer,
    message: dict[str, Any],
    text: str,
    timeout: float | None,
) -> bool:
    """Send a control message within ``timeout``.

    A write that raises means the connection already died: its own read loop
    (or the heartbeat) reports the drop, so the error is only logged and one
    dead player does not stop a broadcast to the others.

    Args:
        peer (RoomPeer): The connection.
        message (dict[str, Any]): The message, for a peer without
            ``send_text``.
        text (str): The same message, encoded once by the caller.
        timeout (float | None): Seconds the write may take; ``None`` waits.

    Returns:
        bool: ``False`` only when the write exceeded ``timeout``.
    """
    try:
        async with asyncio.timeout(timeout):
            if isinstance(peer, TextRoomPeer):
                await peer.send_text(text)
            else:
                await peer.send_json(message)
    except TimeoutError:
        return False
    except Exception:
        logger.debug("room send failed", exc_info=True)
    return True


async def send_frame(peer: RoomPeer, data: bytes, timeout: float | None) -> bool:
    """Send a binary frame within ``timeout``.

    Args:
        peer (RoomPeer): The connection.
        data (bytes): The frame.
        timeout (float | None): Seconds the write may take; ``None`` waits.

    Returns:
        bool: ``False`` only when the write exceeded ``timeout``.
    """
    try:
        async with asyncio.timeout(timeout):
            await peer.send_bytes(data)
    except TimeoutError:
        return False
    except Exception:
        logger.debug("room send failed", exc_info=True)
    return True


async def close_quietly(peer: RoomPeer, code: int, reason: str) -> None:
    """Close a connection, ignoring one that already died or never answers.

    Args:
        peer (RoomPeer): The connection.
        code (int): Close code.
        reason (str): Short reason.
    """
    with contextlib.suppress(Exception):
        await asyncio.wait_for(peer.close(code, reason), CLOSE_TIMEOUT_SECONDS)


__all__: list[str] = [
    "CLOSE_TIMEOUT_SECONDS",
    "TextRoomPeer",
    "close_quietly",
    "encode_message",
    "send_frame",
    "send_message",
]
