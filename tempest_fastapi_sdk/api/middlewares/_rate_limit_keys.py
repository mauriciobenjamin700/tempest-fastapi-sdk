"""Key-building helpers for :class:`RateLimitMiddleware`."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from starlette.requests import Request

from tempest_fastapi_sdk.api.middlewares._shared_ip import rate_limit_client_ip

if TYPE_CHECKING:
    from tempest_fastapi_sdk.api.middlewares.rate_limit import _JWTDecoder


def _bearer_token(request: Request) -> str | None:
    """Extract the bearer token from the ``Authorization`` header.

    Args:
        request (Request): The inbound request.

    Returns:
        str | None: The token, or ``None`` when no bearer is present.
    """
    header = request.headers.get("authorization")
    if not header:
        return None
    parts = header.split(maxsplit=1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def key_by_ip(*, trusted_header: str | None = None) -> Callable[[Request], str]:
    """Build a key function that buckets by client IP.

    Args:
        trusted_header (str | None): Single edge-set header to resolve
            the real client IP from (e.g. ``"x-real-ip"``). ``None``
            uses the transport peer only.

    Returns:
        Callable[[Request], str]: A key function yielding ``"ip:<addr>"``.
    """

    def _key(request: Request) -> str:
        return f"ip:{rate_limit_client_ip(request, trusted_header)}"

    return _key


def key_by_header(
    header_name: str,
    *,
    is_known: Callable[[str], bool],
    scope: str = "key",
    fallback_to_ip: bool = True,
    trusted_ip_header: str | None = None,
) -> Callable[[Request], str]:
    """Build a key function that buckets by a **verified** header value.

    Useful for per-API-key limits (e.g. ``header_name="x-api-key"``). The
    middleware computes the key before any auth dependency runs, so the
    header value is still whatever the client sent. ``is_known`` is what
    turns it into an identity: only a value it accepts gets its own bucket.
    Any other value is treated like a missing header, so a client that sends
    a fresh made-up value on every request stays in its IP bucket instead of
    getting a fresh budget (and a fresh store entry) each time.

    Args:
        header_name (str): Header whose value is the bucket key.
        is_known (Callable[[str], bool]): Synchronous check that the value
            names a real principal (a lookup in the set of issued API keys,
            a checksum on the key format). Runs on every request, so keep it
            cheap; it receives the stripped header value.
        scope (str): Prefix for the key (keeps namespaces from
            colliding, e.g. ``"apikey:<value>"``).
        fallback_to_ip (bool): When the header is absent or not known, key
            by client IP instead of collapsing every such caller into one
            bucket.
        trusted_ip_header (str | None): Header to resolve the client IP
            from when falling back.

    Returns:
        Callable[[Request], str]: The key function.
    """

    def _key(request: Request) -> str:
        value = (request.headers.get(header_name) or "").strip()
        if value and is_known(value):
            return f"{scope}:{value}"
        if fallback_to_ip:
            return f"ip:{rate_limit_client_ip(request, trusted_ip_header)}"
        return f"{scope}:anonymous"

    return _key


def key_by_jwt_claim(
    jwt: _JWTDecoder,
    claim: str,
    *,
    scope: str | None = None,
    fallback_to_ip: bool = True,
    trusted_ip_header: str | None = None,
) -> Callable[[Request], str]:
    """Build a key function that buckets by a claim in the bearer token.

    The token is decoded opportunistically (no exception on a
    missing/invalid token) — anonymous traffic falls back to the client
    IP so it is still limited.

    Args:
        jwt (_JWTDecoder): A decoder exposing
            ``decode_or_none(token) -> dict | None`` (e.g.
            :class:`tempest_fastapi_sdk.utils.JWTUtils`).
        claim (str): Claim whose value is the bucket key (e.g.
            ``"tenant_id"``).
        scope (str | None): Prefix for the key. Defaults to ``claim``.
        fallback_to_ip (bool): Key by client IP when no valid token
            carries the claim.
        trusted_ip_header (str | None): Header to resolve the client IP
            from when falling back.

    Returns:
        Callable[[Request], str]: The key function.
    """
    label = scope or claim

    def _key(request: Request) -> str:
        token = _bearer_token(request)
        if token:
            claims = jwt.decode_or_none(token)
            if claims is not None:
                value = claims.get(claim)
                if value is not None:
                    return f"{label}:{value}"
        if fallback_to_ip:
            return f"ip:{rate_limit_client_ip(request, trusted_ip_header)}"
        return f"{label}:anonymous"

    return _key


def key_by_jwt_subject(
    jwt: _JWTDecoder,
    *,
    fallback_to_ip: bool = True,
    trusted_ip_header: str | None = None,
) -> Callable[[Request], str]:
    """Build a key function that buckets by the JWT ``sub`` claim.

    Convenience wrapper over :func:`key_by_jwt_claim` for per-user
    limits, yielding keys like ``"user:<sub>"``.

    Args:
        jwt (_JWTDecoder): A decoder exposing ``decode_or_none``.
        fallback_to_ip (bool): Key by client IP for anonymous traffic.
        trusted_ip_header (str | None): Header to resolve the client IP
            from when falling back.

    Returns:
        Callable[[Request], str]: The key function.
    """
    return key_by_jwt_claim(
        jwt,
        "sub",
        scope="user",
        fallback_to_ip=fallback_to_ip,
        trusted_ip_header=trusted_ip_header,
    )


__all__: list[str] = [
    "_bearer_token",
    "key_by_header",
    "key_by_ip",
    "key_by_jwt_claim",
    "key_by_jwt_subject",
]
