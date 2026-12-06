"""Shared egress policy for outbound requests to untrusted destinations.

Several SDK components send a request to a URL that someone else chose: the
RAG :class:`~tempest_fastapi_sdk.genai.rag.ContentExtractor` fetches pages a
search engine or a user named, the
:class:`~tempest_fastapi_sdk.webpush.WebPushDispatcher` posts to the
endpoint a browser subscriber registered, and the
:class:`~tempest_fastapi_sdk.api.WebhookSender` posts to the URL a
subscriber registered. All must refuse destinations inside the server's own
network. This module is the single place that decides what "public" means
and which address a checked request connects to, so every caller agrees on
the answer.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx

Resolver = Callable[[str], Awaitable[Sequence[str]]]
"""Async callable mapping a hostname to the IP addresses it resolves to."""

NAT64_WELL_KNOWN_PREFIX: ipaddress.IPv6Network = ipaddress.IPv6Network("64:ff9b::/96")
"""RFC 6052 NAT64 prefix: the low 32 bits are the IPv4 the gateway reaches."""

IPV4_COMPATIBLE_PREFIX: ipaddress.IPv6Network = ipaddress.IPv6Network("::/96")
"""Deprecated IPv4-compatible IPv6 block (RFC 4291 section 2.5.5.1)."""

SITE_LOCAL_PREFIX: ipaddress.IPv6Network = ipaddress.IPv6Network("fec0::/10")
"""Deprecated IPv6 site-local block (RFC 3879), still routed inside some networks."""


class NonPublicAddressError(ValueError):
    """Raised when a destination resolves to an address that is not public.

    Attributes:
        host (str): The host that was refused.
        literal (bool): Whether ``host`` was an IP literal (a fixed
            refusal) rather than a name whose DNS answer was refused (which
            may change).
    """

    def __init__(self, host: str, *, literal: bool) -> None:
        """Initialize the error.

        Args:
            host (str): The host that was refused.
            literal (bool): Whether ``host`` was an IP literal.
        """
        super().__init__(f"non-public destination {host!r}")
        self.host: str = host
        self.literal: bool = literal


async def system_resolver(host: str) -> list[str]:
    """Resolve ``host`` through the event loop's ``getaddrinfo``.

    Args:
        host (str): The hostname to resolve.

    Returns:
        list[str]: Every address the system resolver returned.
    """
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def is_public_address(address: str) -> bool:
    """Return ``True`` when ``address`` is a globally routable unicast IP.

    Refuses loopback, private (RFC 1918 / ULA), link-local (including the
    ``169.254.169.254`` cloud metadata endpoint), shared (CGNAT), reserved,
    unspecified and multicast addresses, for IPv4 and IPv6. IPv6 forms that
    carry an IPv4 address are judged by the IPv4 they reach: IPv4-mapped
    (``::ffff:127.0.0.1``) and the NAT64 well-known prefix
    (``64:ff9b::a9fe:a9fe`` is ``169.254.169.254`` through the gateway).
    The deprecated IPv4-compatible block (``::127.0.0.1``) and site-local
    block (``fec0::/10``) are refused outright: neither has a legitimate
    public use, and :mod:`ipaddress` reports both as global.

    Args:
        address (str): The textual IP address (an IPv6 zone id is ignored).

    Returns:
        bool: Whether the address may be contacted.

    Raises:
        ValueError: When ``address`` is not an IP address.
    """
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(
        address.split("%", 1)[0]
    )
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in NAT64_WELL_KNOWN_PREFIX:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip in IPV4_COMPATIBLE_PREFIX or ip in SITE_LOCAL_PREFIX:
            return False
    return ip.is_global and not ip.is_multicast


async def pin_public_address(host: str, resolver: Resolver) -> str | None:
    """Check that ``host`` is public and return the address to connect to.

    A name is resolved **once**; the caller connects to the returned
    address (keeping the name for ``Host``, SNI and the certificate check),
    so a DNS answer that changes after the check never reaches the
    connection. Every address of the answer must be public, not just the
    first. Short and numeric IPv4 spellings that are not dotted quads
    (``127.1``, ``2130706433``, ``0x7f000001``) are not IP literals to
    :mod:`ipaddress`; they go through ``resolver``, whose ``getaddrinfo``
    turns them into the address they mean, and that address is judged.

    Args:
        host (str): The URL host (an IPv6 literal without brackets).
        resolver (Resolver): Hostname to addresses lookup.

    Returns:
        str | None: The validated IP to connect to, or ``None`` when
        ``host`` is already a public IP literal and needs no pinning.

    Raises:
        NonPublicAddressError: When the literal, or any resolved address,
            is not public, or the name resolves to nothing.
        OSError: When ``resolver`` fails to resolve the name.
    """
    try:
        literal: str | None = str(ipaddress.ip_address(host.split("%", 1)[0]))
    except ValueError:
        literal = None
    if literal is not None:
        if not is_public_address(literal):
            raise NonPublicAddressError(host, literal=True)
        return None
    addresses = list(await resolver(host))
    if not addresses or not all(is_public_address(a) for a in addresses):
        raise NonPublicAddressError(host, literal=False)
    return str(addresses[0]).split("%", 1)[0]


def tls_name_matches(response: httpx.Response, sni_hostname: str) -> bool:
    """Report whether ``response`` arrived over a TLS session for ``sni_hostname``.

    A request pinned to an IP shares the pool slot of every hostname on that
    IP, so the pool may hand it a connection opened, with another SNI name,
    for a different hostname. Only checked when the transport exposes the
    TLS object (httpcore does, through the ``network_stream`` extension); a
    transport without one, such as ``httpx.MockTransport``, matches.

    Args:
        response (httpx.Response): The response whose headers arrived.
        sni_hostname (str): The hostname the TLS session must be for.

    Returns:
        bool: ``False`` only when the session is known to be for another name.
    """
    stream = response.extensions.get("network_stream")
    if stream is None:
        return True
    ssl_object = stream.get_extra_info("ssl_object")
    if ssl_object is None:
        return True
    return bool(ssl_object.server_hostname == sni_hostname)


__all__: list[str] = [
    "IPV4_COMPATIBLE_PREFIX",
    "NAT64_WELL_KNOWN_PREFIX",
    "SITE_LOCAL_PREFIX",
    "NonPublicAddressError",
    "Resolver",
    "is_public_address",
    "pin_public_address",
    "system_resolver",
    "tls_name_matches",
]
