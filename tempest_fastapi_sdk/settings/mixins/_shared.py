"""Constants and helpers the settings mixins share.

Holds the defaults, the SMTP / CORS probe tables, the e-mailed link
checks and the private-network table several mixins read, so each
mixin module imports them from one place.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from typing import Literal
from urllib.parse import urlsplit

DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX: str = "/storage"
"""Path the signed local-storage routes live under by default."""

DEFAULT_LOCAL_MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024
"""Largest body the signed local-storage ``PUT`` accepts by default (25 MiB)."""

_settings_logger: logging.Logger = logging.getLogger("tempest_fastapi_sdk.settings")
"""Logger of the production notices that warn instead of refusing the boot."""

DEV_LOCAL_STORAGE_SIGNING_SECRET: str = "tempest-local-storage-dev-only"
"""Development placeholder of ``STORAGE_LOCAL_SIGNING_SECRET``.

Public on purpose: the production guard refuses it, so a deployment that
forgot to set the secret fails to boot instead of signing forgeable links.
"""

_MINIO_SUBCLASS_STACKLEVEL: int = 5
"""``stacklevel`` (as :func:`warn_deprecated` counts it) pointing
:class:`MinIOSettings`' subclass warning at the ``class`` statement that
composes it."""

_MINIO_INSTANCE_STACKLEVEL: int = 4
"""``stacklevel`` (as :func:`warn_deprecated` counts it) pointing
:class:`MinIOSettings`' instance warning at the line that calls
``MinIOSettings(...)``."""

SPOOFABLE_IP_HEADERS: frozenset[str] = frozenset({"x-forwarded-for", "forwarded"})
"""Header names :class:`ServerSettings` refuses as ``TRUSTED_IP_HEADER``.

Both are appended to hop by hop rather than overwritten, so their
leftmost content is whatever the client sent.
"""


_DEV_SMTP_HOSTS: frozenset[str] = frozenset({"mailpit", "mailhog"})
"""First DNS labels of the development mail catchers ``EmailSettings`` refuses.

Matched against the first label of ``SMTP_HOST``, so ``mailpit`` (the
compose service name) and ``mailpit.internal`` both count.
"""

_LOOPBACK_SMTP_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
"""Loopback hosts. Refused only together with :data:`_DEV_SMTP_PORT`.

``localhost`` alone is a legitimate production shape (a local relay such
as Postfix forwarding to the provider), so it is never refused by itself.
For the same reason a loopback host is exempt from the TLS requirement:
the session never leaves the machine, so there is no path for an attacker
to strip ``STARTTLS`` from.
"""

_DEV_SMTP_PORT: int = 1025
"""SMTP port Mailpit and MailHog publish, and the one ``tempest new`` writes."""

_STARTTLS_SMTP_PORT: int = 587
"""Submission port (RFC 6409): plain connect, then STARTTLS — ``SMTP_USE_TLS``."""

_IMPLICIT_TLS_SMTP_PORT: int = 465
"""Submissions port (RFC 8314): TLS from the first byte — ``SMTP_USE_SSL``."""

_PLACEHOLDER_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {"example.com", "example.net", "example.org", "localhost"}
)
"""Sender domains that can never be a real ``From``: RFC 2606 / RFC 6761.

The first three are reserved for documentation, ``localhost`` resolves
to the machine itself. ``SMTP_FROM_ADDR`` defaults to
``noreply@example.com`` and the ``tempest new`` ``.env`` writes
``noreply@localhost``.
"""

_PLACEHOLDER_EMAIL_SUFFIXES: tuple[str, ...] = (
    ".example",
    ".invalid",
    ".localhost",
    ".test",
)
"""Reserved top-level domains (RFC 2606 / RFC 6761) refused as sender domain."""

_CORS_PROBE_ORIGINS: tuple[str, ...] = (
    "https://tempest-cors-probe.invalid",
    "http://tempest-cors-probe.invalid",
    "https://evil.com",
    "https://tempest-cors-probe.evil.com",
)
"""Origins no deployment trusts, used to test ``CORS_ORIGIN_REGEX``.

``.invalid`` is reserved by RFC 2606, so a regex that fully matches one of
these accepts origins its author never listed (``.*``, ``https://.*``).
``https://evil.com`` and its subdomain catch a regex that pins the
top-level domain but not the name (``https://.*\\.com``). Starlette's
``CORSMiddleware`` matches the regex with ``fullmatch`` and, with
credentials allowed, echoes the matched ``Origin`` back.
:func:`_cors_regex_probe_origins` adds probes derived from
``CORS_ORIGINS``.
"""

_CORS_PROBE_SUFFIX: str = ".evil.net"
"""Domain appended to a trusted host to build a look-alike probe origin.

``https://app.example.com.evil.net`` is a host under ``evil.net``; a regex
such as ``https://app\\.example\\.com.*`` accepts it.
"""

_CORS_PROBE_PREFIX: str = "evil"
"""Label glued in front of a trusted domain to build a look-alike probe.

``https://evilexample.com`` is a different registrable domain; a regex
that forgets the dot (``https://.*example\\.com``) accepts it.
"""

_CORS_PROBE_TLD: str = "evil"
"""Top-level label swapped into a trusted host to build a probe origin.

``https://app.example.evil`` keeps the name and drops the owner's TLD;
a regex such as ``https://app\\.example\\.[a-z]+`` accepts it.
"""


def _cors_regex_probe_origins(origins: list[str]) -> tuple[str, ...]:
    """Build the untrusted origins ``CORS_ORIGIN_REGEX`` must reject.

    Starts from :data:`_CORS_PROBE_ORIGINS` and, for each trusted
    ``scheme://host[:port]`` origin in ``origins``, adds three look-alikes
    a loose regex tends to accept:

    * suffix appended — ``https://app.example.com.evil.net``;
    * prefix glued to the last two labels —
      ``https://evilexample.com``;
    * top-level label swapped — ``https://app.example.evil``.

    The last two need a host with at least two labels and skip IP
    literals. The glued probe uses the last two labels as the
    registrable domain, so an origin under a multi-label public suffix
    (``app.example.co.uk``) gets ``evilco.uk`` rather than
    ``evilexample.co.uk``. Entries that are not an origin (``"*"``,
    ``"null"``, anything without scheme and host) contribute nothing.

    Args:
        origins (list[str]): The configured ``CORS_ORIGINS``.

    Returns:
        tuple[str, ...]: The static probes followed by the derived
        ones, without duplicates.
    """
    probes: list[str] = list(_CORS_PROBE_ORIGINS)
    for origin in origins:
        parts = urlsplit(origin)
        host: str | None = parts.hostname
        try:
            port_number: int | None = parts.port
        except ValueError:
            continue
        if not parts.scheme or not host:
            continue
        port: str = f":{port_number}" if port_number is not None else ""
        probes.append(f"{parts.scheme}://{host}{_CORS_PROBE_SUFFIX}{port}")
        labels: list[str] = host.split(".")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            is_ip: bool = False
        else:
            is_ip = True
        if is_ip or len(labels) < 2:
            continue
        registrable: str = ".".join(labels[-2:])
        probes.append(f"{parts.scheme}://{_CORS_PROBE_PREFIX}{registrable}{port}")
        swapped: str = ".".join([*labels[:-1], _CORS_PROBE_TLD])
        probes.append(f"{parts.scheme}://{swapped}{port}")
    return tuple(dict.fromkeys(probes))


AUTH_EMAIL_LINK_FIELDS: tuple[str, ...] = (
    "AUTH_ACTIVATION_URL_TEMPLATE",
    "AUTH_PASSWORD_RESET_URL_TEMPLATE",
    "AUTH_EMAIL_CHANGE_URL_TEMPLATE",
    "AUTH_EMAIL_VERIFICATION_URL_TEMPLATE",
)
"""``AuthSettings`` fields whose rendered URL travels inside an auth e-mail.

These are every ``url_template`` the ``UserAuthService`` passes when it
issues a mailed token. ``AUTH_LOGIN_URL`` is not here: it is a button on
a backend-rendered page, never part of an e-mail.
"""


def is_reserved_domain(domain: str) -> bool:
    """Tell whether a DNS name can never be a real public host.

    True for ``example.com``, ``example.net``, ``example.org`` and
    ``localhost`` (and their subdomains), and for anything under the
    reserved top-level domains ``.example``, ``.invalid``, ``.localhost``
    and ``.test`` (RFC 2606 / RFC 6761). Shared by the
    ``SMTP_FROM_ADDR`` rule of :class:`EmailSettings` and the e-mail link
    rule of :class:`AuthSettings`.

    Args:
        domain (str): The host name, any case; a trailing dot is ignored.

    Returns:
        bool: ``True`` for a reserved name.
    """
    name = domain.strip().lower().rstrip(".")
    return any(
        name == reserved or name.endswith(f".{reserved}")
        for reserved in _PLACEHOLDER_EMAIL_DOMAINS
    ) or name.endswith(_PLACEHOLDER_EMAIL_SUFFIXES)


_IPV4_SHORTHAND_PATTERN: re.Pattern[str] = re.compile(r"[0-9a-fx.]+")
"""Characters an IPv4 shorthand (``127.1``, ``2130706433``, ``0x7f.1``) uses.

Gate in front of ``socket.inet_aton``, which on glibc also accepts trailing
garbage after a valid address (``"127.0.0.1 x"``) that a browser reads as
a host name instead.
"""


def _parse_ip_host(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Read a URL host as the IP address a browser or resolver would use.

    ``ipaddress.ip_address`` only accepts the dotted-quad form, but
    ``getaddrinfo`` and the WHATWG URL parser also take the shorthand
    IPv4 forms: ``127.1``, ``2130706433``, ``0177.0.0.1`` (octal) and
    ``0x7f.1`` (hex) all reach ``127.0.0.1``. Those fall back to
    ``socket.inet_aton``, which parses the same forms (measured against
    Chromium 156's ``new URL(...).hostname`` for each of them; note that
    ``017.0.0.1`` is octal ``15.0.0.1``, not loopback, in both). One
    trailing dot is dropped first, and an IPv4-mapped IPv6 address
    (``::ffff:127.0.0.1``) is unwrapped to its IPv4 address.

    Args:
        host (str): The host part of a URL or endpoint, without brackets
            or port.

    Returns:
        ipaddress.IPv4Address | ipaddress.IPv6Address | None: The address,
        or ``None`` when ``host`` is a name rather than an IP.
    """
    candidate: str = host.strip().lower().removesuffix(".")
    address: ipaddress.IPv4Address | ipaddress.IPv6Address
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        if not _IPV4_SHORTHAND_PATTERN.fullmatch(candidate):
            return None
        try:
            packed: bytes = socket.inet_aton(candidate)
        except OSError:
            return None
        address = ipaddress.IPv4Address(packed)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def email_link_violation(field: str, template: str) -> str | None:
    """Judge one e-mail link template for a production deployment.

    The link is read by a real person on another machine, and the token
    travels in the URL, so two things are refused: a scheme other than
    ``https`` (``http://`` exposes the token on the wire), and a host
    nobody else can reach — empty, ``localhost``, a loopback or
    unspecified IP (``127.0.0.1``, ``::1``, ``0.0.0.0``, and the shorthand
    forms :func:`_parse_ip_host` reads, such as ``127.1`` or
    ``2130706433``), or a reserved name (:func:`is_reserved_domain`). The
    ``{token}`` placeholder is replaced before parsing. A template
    ``urlsplit`` cannot parse (``https://[::1``) is reported as a
    violation instead of raising, so it does not hide the other entries
    of the boot error.

    Args:
        field (str): The settings field name, used in the message.
        template (str): The configured URL template.

    Returns:
        str | None: A ``"FIELD: reason"`` entry naming the field and never
        the value, or ``None`` when the template is acceptable.
    """
    try:
        parts = urlsplit(template.strip().replace("{token}", "token"))
        raw_host: str | None = parts.hostname
    except ValueError:
        return f"{field}: e-mailed link is not a parseable URL"
    host: str = (raw_host or "").lower()
    unreachable = not host or is_reserved_domain(host)
    if not unreachable:
        address = _parse_ip_host(host)
        if address is not None:
            unreachable = address.is_loopback or address.is_unspecified
    if unreachable:
        return f"{field}: e-mailed link points at a local or reserved host"
    if parts.scheme.lower() != "https":
        return f"{field}: e-mailed link is not https (the token travels in the URL)"
    return None


_PRIVATE_STORAGE_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)
"""Networks ``StorageSettings`` treats as a private ``STORAGE_ENDPOINT``.

RFC 1918, loopback, link-local and IPv6 ULA. Narrower than
``ipaddress``' own ``is_private``, which also counts documentation and
benchmarking ranges.
"""


AppEnvironment = Literal["development", "test", "production"]
"""The deployment environments :class:`EnvironmentSettings` recognises."""
