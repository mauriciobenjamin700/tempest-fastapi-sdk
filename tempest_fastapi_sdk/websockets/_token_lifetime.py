"""Bound a socket's lifetime to the ``exp`` of the token that opened it.

The handshake is a WebSocket's only authentication step. Without a bound,
a socket opened with a short-lived access token stays authenticated for as
long as its heartbeat is answered — hours after the token expired, and
after the account's sessions were revoked. The routers read the ``exp``
claim of the bearer their resolver already **accepted** and close the
socket with ``4401`` at that instant, which is the moment a fresh
handshake with the same token would be refused.

The claim is read without checking the signature on purpose: the resolver
has just verified it, and this module must not need the ``[auth]`` extra
or know the key. A bearer that is not a JWT (an opaque token checked
against a store) has no ``exp`` to read, and its socket keeps the
handshake-only behaviour.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import time

_JWT_SEGMENTS: int = 3
"""Number of dot-separated segments in a compact JWS."""


def unverified_jwt_expiry(token: str) -> float | None:
    """Return the ``exp`` claim of ``token`` as a Unix timestamp.

    Args:
        token (str): A bearer the resolver already accepted.

    Returns:
        float | None: The expiry, or ``None`` when ``token`` is not a
        compact JWT or carries no numeric ``exp``.
    """
    segments = token.split(".")
    if len(segments) != _JWT_SEGMENTS:
        return None
    body = segments[1]
    try:
        decoded = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        payload = json.loads(decoded)
    except (ValueError, binascii.Error):
        return None
    if not isinstance(payload, dict):
        return None
    expiry = payload.get("exp")
    if isinstance(expiry, bool) or not isinstance(expiry, int | float):
        return None
    return float(expiry)


def token_deadline(token: str | None) -> float | None:
    """Return the event-loop time at which ``token`` expires.

    Args:
        token (str | None): The accepted bearer, or ``None`` for a guest.

    Returns:
        float | None: A deadline for :func:`asyncio.timeout_at`, or
        ``None`` when the token carries no ``exp``.
    """
    if token is None:
        return None
    expiry = unverified_jwt_expiry(token)
    if expiry is None:
        return None
    return asyncio.get_running_loop().time() + (expiry - time.time())


__all__: list[str] = ["token_deadline", "unverified_jwt_expiry"]
