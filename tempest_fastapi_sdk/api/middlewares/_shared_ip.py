"""Recognize a client IP that several visitors share, and say it once.

A middleware keyed on the client IP trusts the proxy to name the visitor.
When a proxy names itself instead (an inner nginx that sets ``X-Real-IP`` to
the address of the outer one), every visitor arrives with the same private
address, and that one key stands for all of them.
"""

from __future__ import annotations

import logging
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)
from typing import Final

from starlette.requests import Request

from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.utils.client_ip import get_client_ip, parse_client_ip

logger = logging.getLogger(__name__)

SHARED_NETWORKS: Final[tuple[IPv4Network | IPv6Network, ...]] = tuple(
    ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "100.64.0.0/10",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)
"""Networks whose addresses do not name one visitor of a public service.

Private, loopback, link-local and ``100.64.0.0/10``, the shared range of
carrier NAT, which overlay networks and cloud pods also use. Written out
instead of read from ``ipaddress.is_global``, which also refuses the ranges
reserved for documentation, benchmarks and future use: no visitor arrives
from those, so they are treated like a public address.
"""


class OnceKeys:
    """Remember which keys were already seen, up to a fixed number.

    Past the limit every new key counts as seen. The keys come from a header
    the client may control, so the alternative (dropping the oldest) would let
    a client that rotates addresses write one line per request.

    Attributes:
        limit (int): How many keys are remembered.
    """

    def __init__(self, limit: int) -> None:
        """Start with nothing seen.

        Args:
            limit (int): How many keys to remember.
        """
        self.limit: int = limit
        self._seen: set[str] = set()

    def first(self, key: str) -> bool:
        """Report whether ``key`` is new, and remember it.

        Args:
            key (str): What identifies the event.

        Returns:
            bool: ``True`` the first time a key is given, while there is room.
        """
        if key in self._seen or len(self._seen) >= self.limit:
            return False
        self._seen.add(key)
        return True


def is_shared_ip(host: str) -> bool:
    """Report whether ``host`` is in :data:`SHARED_NETWORKS`.

    An IPv4-mapped IPv6 address (``::ffff:172.18.0.1``) is judged by the IPv4
    address inside it.

    Args:
        host (str): The resolved client, usually an IP address.

    Returns:
        bool: ``True`` for an address of those networks. ``False`` for any
        other address and for a text that is not one, such as the name a test
        client uses.
    """
    try:
        address: IPv4Address | IPv6Address = ip_address(host)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return any(address in network for network in SHARED_NETWORKS)


def loggable_target(target: str) -> str:
    """Return a request target that is safe to write on one log line.

    The path reaches ASGI already decoded, so ``%0A`` in it is a real line
    break that would forge a second log line.

    Args:
        target (str): The decoded path, with or without its query.

    Returns:
        str: The target with the credentials of the SDK's routes redacted and
        every non-printable character escaped.
    """
    return "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        for char in redact_request_url(target)
    )


_RATE_LIMIT_NOTICES: OnceKeys = OnceKeys(limit=2)
"""The two notices of :func:`rate_limit_client_ip`, once per process each."""


def rate_limit_client_ip(request: Request, trusted_header: str | None) -> str:
    """Resolve the client IP of a rate-limit key, warning when it is shared.

    The limit itself does not change. Without ``trusted_header`` nothing is
    said: the service declared no proxy, so a private peer may be a client.

    The notice for a header that carries a private address and the one for a
    header that did not arrive are independent. A health check from inside
    the container has no header, and must not use up the other notice.

    Args:
        request (Request): The inbound request.
        trusted_header (str | None): The edge-set header naming the client.

    Returns:
        str: What :func:`~tempest_fastapi_sdk.utils.client_ip.get_client_ip`
        resolved.
    """
    ip = get_client_ip(request, trusted_header=trusted_header)
    if not trusted_header or not is_shared_ip(ip):
        return ip
    if parse_client_ip(request.headers.get(trusted_header, "")) is not None:
        if _RATE_LIMIT_NOTICES.first("header"):
            logger.warning(
                "rate limit: %s names ip=%s, which is not public. The proxy is "
                "probably sending its own address instead of the visitor's, and "
                "then every visitor shares one limit",
                trusted_header,
                ip,
            )
    elif _RATE_LIMIT_NOTICES.first("peer"):
        logger.warning(
            "rate limit: request without a valid %s, counted against the "
            "connection's own ip=%s, which is not public. Either it did not go "
            "through the proxy, or the proxy does not set the header and every "
            "visitor shares one limit",
            trusted_header,
            ip,
        )
    return ip


__all__: list[str] = [
    "SHARED_NETWORKS",
    "OnceKeys",
    "is_shared_ip",
    "loggable_target",
    "rate_limit_client_ip",
]
