"""Composable settings mixins covering common service dependencies.

Each mixin is a fully-typed Pydantic model with sensible defaults so
projects can opt in by listing the mixins they need alongside their
own concrete ``Settings`` class:

    class Settings(DatabaseSettings, RedisSettings, BaseAppSettings):
        ...

Every mixin inherits :class:`BaseAppSettings` (not raw
``pydantic_settings.BaseSettings``), so each one carries the canonical
``model_config`` — ``env_file=".env"``, ``extra="ignore"``,
``case_sensitive=True`` — materialized on its own class. This makes the
*value* of ``.env`` loading independent of mixin ordering: pydantic
materializes a *complete* ``model_config`` onto every settings class,
so a mixin listed before ``BaseAppSettings`` would otherwise overwrite
the whole config (resetting ``env_file`` to ``None``) even though it
never declared that key. Inheriting ``BaseAppSettings`` keeps ``.env``
in the materialized config no matter where the mixin sits.

Because the mixins now subclass ``BaseAppSettings``, ``BaseAppSettings``
**must be the last base** of the composed ``Settings``. Listing it
before any mixin violates Python's C3 linearization (a base cannot
precede its own subclass) and raises ``TypeError: Cannot create a
consistent method resolution order (MRO)`` at import — so keep
``BaseAppSettings`` at the end of the bases, as shown above.

Every field carries ``title``, ``description`` and ``examples`` so
JSON-Schema consumers (FastAPI ``/docs``, ``/redoc``, IDE tooling,
``pydantic.model_json_schema()``) render rich metadata out of the
box.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import logging
import re
import socket
import ssl
from collections.abc import Mapping
from datetime import timedelta
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Self, TypedDict
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from tempest_fastapi_sdk.core.deprecation import find_deprecation, warn_deprecated
from tempest_fastapi_sdk.core.docs_locale import (
    DEFAULT_DOCS_LOCALE,
    DocsLocale,
    normalize_docs_locale,
)
from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.core.logging import (
    DEFAULT_LOG_BACKUP_COUNT,
    DEFAULT_LOG_MAX_BYTES,
    validate_rotate_when,
)
from tempest_fastapi_sdk.settings.base import (
    BaseAppSettings,
    DeprecatedEnvAliasesSettingsSource,
)
from tempest_fastapi_sdk.settings.kwargs import (
    AnthropicKwargs,
    DatabaseKwargs,
    DeepSeekKwargs,
    EmailKwargs,
    FirebaseKwargs,
    GeminiKwargs,
    GitHubOAuthKwargs,
    GoogleOAuthKwargs,
    HostBridgeKwargs,
    HostedGenAIKwargs,
    HTTPClientKwargs,
    JWTKwargs,
    KafkaKwargs,
    LocalStorageKwargs,
    LoggingKwargs,
    OpenAIKwargs,
    OpenAISpeechKwargs,
    RedisKwargs,
    RemoteHostBridgeKwargs,
    StorageKwargs,
    UploadKwargs,
    WebPushKwargs,
)
from tempest_fastapi_sdk.settings.storage_credential import StorageBucketCredential
from tempest_fastapi_sdk.utils.vapid import check_vapid_subject

if TYPE_CHECKING:
    from faststream.security import BaseSecurity

    from tempest_fastapi_sdk.storage import (
        AsyncMinIOClient,
        LocalObjectStorageClient,
    )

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


class EnvironmentSettings(BaseAppSettings):
    """Deployment environment plus the production guard.

    Compose it like any mixin. With ``ENV=production`` the settings
    refuse to build while any composed mixin still holds a development
    value, listing every offending field at once; with ``development``
    or ``test`` nothing changes::

        class Settings(EnvironmentSettings, DatabaseSettings, BaseAppSettings):
            ...

    What counts as a development value is declared by each mixin in its
    :meth:`~BaseAppSettings.production_violations` override, so the
    guard only checks the mixins the service actually lists:

    * :class:`ServerSettings` — ``SERVER_DEBUG`` or ``SERVER_RELOAD`` on.
    * :class:`DatabaseSettings` — a SQLite ``DATABASE_URL``.
    * :class:`JWTSettings` — ``JWT_SECRET`` equal to the declared
      placeholder.
    * :class:`CORSSettings` — ``"*"`` in ``CORS_ORIGINS``.
    * :class:`TokenSettings` — an empty ``TOKEN_SECRET``.
    * :class:`TaskIQSettings` — an empty ``TASKIQ_BROKER_URL``.
    * :class:`StorageSettings` — the MinIO default access or secret key,
      ``STORAGE_SECURE`` off, or ``STORAGE_PUBLIC_SECURE`` explicitly
      off.
    * :class:`EmailSettings` — a Mailpit/MailHog host, loopback on port
      ``1025``, or a placeholder ``SMTP_FROM_ADDR`` domain.
    * :class:`RevenueCatSettings` — both webhook secrets empty.

    A third-party integration can be switched off instead of configured
    (``STORAGE_ENABLED``, ``EMAIL_ENABLED``, ``FIREBASE_ENABLED``,
    ``REVENUECAT_ENABLED`` set to ``false``): its checks are skipped, the
    boot succeeds, and :meth:`~BaseAppSettings.disabled_integrations`
    names it so the app can log the switch.

    The error message names fields and reasons, never values.

    ``ENV`` has no default. A missing value refuses to build: with a
    ``development`` default, a production host that forgot to set it
    booted with every development value and the guard never ran.

    Attributes:
        ENV (AppEnvironment): ``"development"``, ``"test"`` or
            ``"production"``. Required.
    """

    ENV: AppEnvironment = Field(
        title="Deployment environment",
        description=(
            "Required. ``production`` refuses to build while a composed "
            "mixin holds a development value (SQLite, placeholder secrets, "
            "CORS ``*``, debug/reload, in-memory broker, MinIO default keys)."
        ),
        examples=["development", "test", "production"],
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Drop the ``.env`` source when ``ENV=test`` comes from outside it.

        A test suite pins ``ENV=test`` in the process environment (or
        passes ``ENV="test"`` to the constructor) so it never inherits the
        developer's configuration. Without this hook the ``.env`` in the
        working directory was still read, and every value the suite did
        not pin itself -- a real ``DATABASE_URL``, an SMTP host, an API
        key -- leaked into the tests.

        The decision reads only the constructor keyword arguments and the
        process environment, never the ``.env`` itself: ``ENV=test``
        written **in** the ``.env`` sets the field like any other value
        and the file is read as usual, because a source cannot be the
        reason it is discarded. With ``ENV`` resolving to anything else,
        or absent from both, the sources are the ones
        :meth:`BaseAppSettings.settings_customise_sources` returns,
        including the deprecated-alias check.

        A ``Settings`` class that overrides this hook itself replaces the
        behaviour; call ``super().settings_customise_sources(...)`` from
        the override to keep it.

        Args:
            settings_cls (type[BaseSettings]): The class being built.
            init_settings (PydanticBaseSettingsSource): Keyword
                arguments passed to the constructor.
            env_settings (PydanticBaseSettingsSource): The process
                environment.
            dotenv_settings (PydanticBaseSettingsSource): The ``.env``
                file.
            file_secret_settings (PydanticBaseSettingsSource): The
                secrets directory.

        Returns:
            tuple[PydanticBaseSettingsSource, ...]: The sources in
            priority order, without ``dotenv_settings`` when the suite
            pinned ``ENV=test``.

        Raises:
            SettingsError: When a deprecated environment variable and
                its replacement are both set to different values.
        """
        explicit: Any = init_settings().get("ENV", env_settings().get("ENV"))
        if isinstance(explicit, str) and explicit.strip() == "test":
            deprecated_aliases = DeprecatedEnvAliasesSettingsSource(
                settings_cls,
                (env_settings,),
            )
            return (
                init_settings,
                env_settings,
                deprecated_aliases,
                file_secret_settings,
            )
        return super().settings_customise_sources(
            settings_cls,
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    @model_validator(mode="after")
    def _refuse_development_values_in_production(self) -> Self:
        """Collect every mixin's violations and refuse to build on any.

        Returns:
            Self: The validated settings, unchanged.

        Raises:
            ValueError: When ``ENV`` is ``"production"`` and
                :meth:`production_violations` returns entries. Pydantic
                wraps it in a ``ValidationError``.
        """
        if self.ENV != "production":
            return self
        violations: list[str] = self.production_violations()
        if violations:
            raise ValueError(
                "ENV=production refuses development values:\n- "
                + "\n- ".join(sorted(violations))
            )
        return self


class ServerSettings(BaseAppSettings):
    """HTTP server bind configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        SERVER_HOST (str): Interface to bind to. Default: ``"127.0.0.1"``.
        SERVER_PORT (int): TCP port the application listens on. Default: ``8000``.
        SERVER_RELOAD (bool): Hot-reload on file changes (dev only). Default: ``False``.
        SERVER_DEBUG (bool): Generic application debug flag. Default: ``False``.
        TRUSTED_IP_HEADER (str | None): The single header the edge proxy
            overwrites with the client address (``x-real-ip``,
            ``cf-connecting-ip``), lowercased. ``None`` uses the TCP peer.
            Pass it as ``trusted_ip_header=`` to ``RateLimitMiddleware``,
            ``AccessLogMiddleware`` and ``HoneypotBanMiddleware``, and as
            ``trusted_header=`` to ``get_client_ip``. ``X-Forwarded-For``
            and ``Forwarded`` are refused. Default: ``None``.
        SERVER_PUBLIC_SCHEME (Literal["http", "https", ""]): The scheme the
            browser uses to reach the service. Pass it as ``scheme=`` to
            ``PublicSchemeMiddleware`` so every absolute URL the server
            builds — the admin login form's ``action`` included — comes
            out in that scheme behind a TLS-terminating proxy. ``""``
            keeps the connection's scheme. Default: ``""``.
        API_DOCS_LOCALE (Literal["en-US", "pt-BR"]): The language the
            SDK's bundled routers (``make_auth_router``,
            ``make_sse_router``, ``make_health_router``, …) write their
            OpenAPI ``summary`` and ``description`` in, when the factory
            is not given ``docs_locale=``. Matched case-insensitively
            (``pt_br``, ``pt`` resolve to ``pt-BR``); any other language
            is refused. Default: ``"en-US"``.

    In ``ENV=production`` (see :class:`EnvironmentSettings`)
    ``SERVER_DEBUG`` and ``SERVER_RELOAD`` must be off.
    """

    SERVER_HOST: str = Field(
        default="127.0.0.1",
        title="Server bind host",
        description=(
            "Interface to bind to. ``127.0.0.1`` for internal services, "
            "``0.0.0.0`` only when consumed from a different origin "
            "(e.g. local frontend dev server)."
        ),
        examples=["127.0.0.1", "0.0.0.0"],
    )
    SERVER_PORT: int = Field(
        default=8000,
        ge=1,
        le=65535,
        title="Server listen port",
        description="TCP port the application listens on.",
        examples=[8000, 8080, 9000],
    )
    SERVER_RELOAD: bool = Field(
        default=False,
        title="Uvicorn auto-reload",
        description=(
            "Whether uvicorn should hot-reload on file changes — development only."
        ),
        examples=[False, True],
    )
    SERVER_DEBUG: bool = Field(
        default=False,
        title="Application debug mode",
        description=(
            "Generic debug flag for the application (verbose error "
            "responses, extra logging hooks)."
        ),
        examples=[False, True],
    )
    TRUSTED_IP_HEADER: str | None = Field(
        default=None,
        title="Trusted client-IP header",
        description=(
            "Single header the edge proxy overwrites with the client "
            "address on every request. ``None`` resolves the client from "
            "the TCP peer, which behind a proxy is the proxy itself. "
            "``X-Forwarded-For`` and ``Forwarded`` are refused: clients "
            "append to them, so their content is client-controlled."
        ),
        examples=[None, "x-real-ip", "cf-connecting-ip"],
    )
    SERVER_PUBLIC_SCHEME: Literal["http", "https", ""] = Field(
        default="",
        title="Public scheme",
        description=(
            "Scheme the browser uses to reach this service. Behind a proxy "
            "that terminates TLS the app sees ``http``, so every absolute "
            "URL it builds (``request.url_for``, the admin login form's "
            "``action``) comes out as ``http://`` and the browser flags "
            "the password form as not secure. Declared rather than read "
            "from ``X-Forwarded-Proto`` because a published port lets a "
            "request skip the proxy and forge forwarded headers. ``''`` "
            "keeps the connection's scheme (local development)."
        ),
        examples=["", "https"],
    )
    API_DOCS_LOCALE: DocsLocale = Field(
        default=DEFAULT_DOCS_LOCALE,
        title="OpenAPI language of the bundled routers",
        description=(
            "Language of the ``summary`` and ``description`` the SDK's "
            "bundled routers write into the OpenAPI document (``/docs``, "
            "``/redoc``, generated clients). ``en-US`` (default) or "
            "``pt-BR``; matched case-insensitively. Paths, field names, "
            "error codes and schema titles are the same in both, so a "
            "client generated from either document is the same client. "
            "A factory's ``docs_locale=`` argument wins over this value."
        ),
        examples=["en-US", "pt-BR"],
    )

    @field_validator("API_DOCS_LOCALE", mode="before")
    @classmethod
    def _normalize_api_docs_locale(cls, value: Any) -> Any:
        """Coerce ``API_DOCS_LOCALE`` into a supported canonical tag.

        Args:
            value (Any): The raw configured value.

        Returns:
            Any: ``"en-US"`` or ``"pt-BR"`` for a string; anything else
            unchanged, for the ``Literal`` check to refuse.

        Raises:
            ValueError: When the string names no supported language.
        """
        if isinstance(value, str):
            return normalize_docs_locale(value)
        return value

    @field_validator("TRUSTED_IP_HEADER")
    @classmethod
    def _refuse_spoofable_ip_header(cls, value: str | None) -> str | None:
        """Normalise the header name and refuse the spoofable ones.

        Header names are case-insensitive on the wire, so the value is
        lowercased; an empty string means "not configured" and becomes
        ``None``.

        ``X-Forwarded-For`` and ``Forwarded`` are refused because a
        proxy **appends** to them: whatever the client sent arrives
        intact in front of the proxy's entry, and every consumer of this
        setting reads the header whole. Trusting one lets a client pick
        the address it is rate limited, logged and banned under.

        Args:
            value (str | None): The configured header name.

        Returns:
            str | None: The lowercased name, or ``None`` when unset.

        Raises:
            ValueError: When the name is ``x-forwarded-for`` or
                ``forwarded``.
        """
        if value is None or not value.strip():
            return None
        name: str = value.strip().lower()
        if name in SPOOFABLE_IP_HEADERS:
            raise ValueError(
                f"TRUSTED_IP_HEADER={name!r} is refused: proxies append to "
                f"this header instead of overwriting it, so its content is "
                f"whatever the client sent. Configure the edge to overwrite "
                f"a single-hop header (e.g. nginx `proxy_set_header "
                f"X-Real-IP $remote_addr`) and name that one, or use the "
                f"CDN's verified header (cf-connecting-ip, true-client-ip)."
            )
        return name

    def production_violations(self) -> list[str]:
        """Refuse the debug and reload switches in production.

        Returns:
            list[str]: The parent's entries plus one per switch left on.
        """
        violations: list[str] = super().production_violations()
        if self.SERVER_DEBUG:
            violations.append(
                "SERVER_DEBUG: debug mode is on (verbose errors leak internals)"
            )
        if self.SERVER_RELOAD:
            violations.append(
                "SERVER_RELOAD: uvicorn auto-reload is a development feature"
            )
        return violations


class LogSettings(BaseAppSettings):
    """Structured logging configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        LOG_LEVEL (str): Default logger level for ``configure_logging``.
            Default: ``"INFO"``.
        LOG_JSON (bool): Emit stdout logs as JSON. Default: ``True``.
        LOG_DIR (str): Directory for per-level + ``500.log`` files; empty
            disables file logging. Default: ``"logs"``.
        LOG_MAX_BYTES (int): Size at which each log file rotates; ``0``
            disables rotation. Default: ``10_000_000``.
        LOG_BACKUP_COUNT (int): Rotated files kept per level.
            Default: ``5``.
        LOG_ROTATE_WHEN (str): Rotate by time instead of size —
            ``midnight``, ``H``, ``D``, ``W0``-``W6``, ``S`` or ``M``
            (case-insensitive). Empty keeps size-based rotation.
            Default: ``""``.
        LOG_ROTATE_INTERVAL (int): Units of ``LOG_ROTATE_WHEN`` per
            period. Default: ``1``.
        LOG_REDACT (bool): Redact e-mails, credentials and sensitive
            ``extra=`` keys from every record with the default
            :class:`~tempest_fastapi_sdk.RedactionPolicy`. Default:
            ``False``.
    """

    LOG_LEVEL: str = Field(
        default="INFO",
        title="Root log level",
        description=(
            "Default logger level passed to "
            ":func:`tempest_fastapi_sdk.configure_logging`."
        ),
        examples=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    LOG_JSON: bool = Field(
        default=True,
        title="JSON log output",
        description="Whether stdout logs are emitted as JSON.",
        examples=[True, False],
    )
    LOG_DIR: str = Field(
        default="logs",
        title="Log directory",
        description=(
            "Directory for per-level + ``500.log`` files, relative to "
            "the service root. Empty disables file logging (stdout only)."
        ),
        examples=["logs", "/var/log/myapp", ""],
    )
    LOG_MAX_BYTES: int = Field(
        default=DEFAULT_LOG_MAX_BYTES,
        ge=0,
        title="Log rotation size",
        description=(
            "Size in bytes at which each per-level file rotates. ``0`` "
            "turns rotation off, leaving plain ``FileHandler``s for a "
            "host where ``logrotate`` or a sidecar owns retention. "
            "Rotating by default is the safe end of that choice: the "
            "service that never thought about log growth is exactly the "
            "one that fills the disk."
        ),
        examples=[10_000_000, 5_000_000, 0],
    )
    LOG_BACKUP_COUNT: int = Field(
        default=DEFAULT_LOG_BACKUP_COUNT,
        ge=0,
        title="Rotated files kept per level",
        description=(
            "How many rotated files to keep for each level. The disk "
            "budget is ``LOG_MAX_BYTES * (LOG_BACKUP_COUNT + 1)`` per "
            "level, times the six files this SDK writes."
        ),
        examples=[5, 3, 0],
    )
    LOG_ROTATE_WHEN: str = Field(
        default="",
        title="Time-based log rotation",
        description=(
            "Rotate by time instead of size: ``midnight``, ``H``, ``D``, "
            "``W0``-``W6`` (``W0`` is Monday), ``S`` or ``M``, "
            "case-insensitive, always in UTC. When set, ``LOG_MAX_BYTES`` is "
            "ignored and ``LOG_BACKUP_COUNT`` counts past periods: "
            "``midnight`` with ``LOG_BACKUP_COUNT=7`` keeps one week. Empty "
            "keeps size-based rotation."
        ),
        examples=["", "midnight", "H", "W0"],
    )
    LOG_ROTATE_INTERVAL: int = Field(
        default=1,
        ge=1,
        title="Time-based rotation interval",
        description=(
            "How many ``LOG_ROTATE_WHEN`` units make one period — ``6`` "
            "with ``H`` rotates every six hours. Ignored when "
            "``LOG_ROTATE_WHEN`` is empty."
        ),
        examples=[1, 6],
    )
    LOG_REDACT: bool = Field(
        default=False,
        title="Redact log records",
        description=(
            "Whether every handler gets a ``RedactionFilter`` with the "
            "default ``RedactionPolicy`` (e-mails, ``Bearer`` "
            "credentials, JWTs, and sensitive keys such as ``password``, "
            "``token`` or ``email``). A policy with domain keys is passed "
            "to ``configure_logging(redact=...)`` directly."
        ),
        examples=[False, True],
    )

    @field_validator("LOG_ROTATE_WHEN")
    @classmethod
    def _check_rotate_when(cls, value: str) -> str:
        """Refuse an unknown rotation unit at boot, not at the first log.

        Args:
            value (str): The configured unit; empty means size-based.

        Returns:
            str: The value, stripped.

        Raises:
            ValueError: When the unit is not one
                :class:`~logging.handlers.TimedRotatingFileHandler` accepts.
        """
        stripped = value.strip()
        if stripped:
            validate_rotate_when(stripped)
        return stripped

    def logging_kwargs(self) -> LoggingKwargs:
        """Map these settings onto :func:`configure_logging` kwargs.

        Without this, a service wires the call by hand and the two
        rotation knobs are the ones that get left out — they are the
        newest, and a missing one degrades to a default rather than to
        an error.

        ``log_dir`` is passed through as-is, including the empty string,
        which :func:`configure_logging` reads as "no file logging". An
        empty ``LOG_ROTATE_WHEN`` becomes ``rotate_when=None``
        (size-based rotation).

        Returns:
            LoggingKwargs: Keyword arguments ready to splat into
            ``configure_logging(**settings.logging_kwargs())``.
        """
        return {
            "level": self.LOG_LEVEL,
            "json_output": self.LOG_JSON,
            "log_dir": self.LOG_DIR,
            "max_bytes": self.LOG_MAX_BYTES,
            "backup_count": self.LOG_BACKUP_COUNT,
            "rotate_when": self.LOG_ROTATE_WHEN or None,
            "rotate_interval": self.LOG_ROTATE_INTERVAL,
            "redact": self.LOG_REDACT,
        }


class DatabaseSettings(BaseAppSettings):
    """SQLAlchemy database connection configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        DATABASE_URL (str): Async SQLAlchemy connection URL.
            Default: ``"sqlite+aiosqlite:///./app.db"``.
        DATABASE_ECHO (bool): Print every SQL statement to the logger
            (dev only). Default: ``False``.
        DATABASE_POOL_SIZE (int): Number of persistent pool connections.
            Default: ``10``.
        DATABASE_MAX_OVERFLOW (int): Max extra connections opened past the
            pool size under load. Default: ``20``.
        DATABASE_POOL_RECYCLE (int): Seconds before a pooled connection is
            recycled. Default: ``3600``.
        DATABASE_SQLITE_WAL (bool): Put SQLite engines in WAL mode.
            Ignored on other backends. Default: ``True``.
        DATABASE_SQLITE_BUSY_TIMEOUT (float): Seconds a SQLite
            connection waits on a lock before failing. Ignored on other
            backends. Default: ``30.0``.
        DATABASE_SQLITE_FOREIGN_KEYS (bool): Make SQLite enforce
            ``FOREIGN KEY`` constraints and ``ON DELETE`` actions.
            Ignored on other backends. Default: ``True``.
    """

    DATABASE_URL: str = Field(
        default="sqlite+aiosqlite:///./app.db",
        title="Database URL",
        description="Async SQLAlchemy connection URL.",
        examples=[
            "sqlite+aiosqlite:///./app.db",
            "postgresql+asyncpg://app:app@localhost:5432/app",
        ],
    )
    DATABASE_ECHO: bool = Field(
        default=False,
        title="Echo SQL statements",
        description="Print every SQL statement to the logger (dev only).",
        examples=[False, True],
    )
    DATABASE_POOL_SIZE: int = Field(
        default=10,
        ge=1,
        title="Connection pool size",
        description="Number of persistent connections (ignored on SQLite).",
        examples=[10, 20, 50],
    )
    DATABASE_MAX_OVERFLOW: int = Field(
        default=20,
        ge=0,
        title="Pool overflow capacity",
        description=(
            "Maximum extra connections opened past ``DATABASE_POOL_SIZE`` "
            "when under load."
        ),
        examples=[0, 10, 20],
    )
    DATABASE_POOL_RECYCLE: int = Field(
        default=3600,
        ge=1,
        title="Pool recycle interval (seconds)",
        description=(
            "Seconds before a pooled connection is recycled. Lower this "
            "if the database server closes idle connections aggressively."
        ),
        examples=[300, 1800, 3600],
    )

    DATABASE_SQLITE_WAL: bool = Field(
        default=True,
        title="SQLite WAL mode",
        description=(
            "Put SQLite engines in WAL mode so a reader and a writer "
            "stop excluding each other (web process plus worker on one "
            "file). Ignored on other backends."
        ),
        examples=[True, False],
    )
    DATABASE_SQLITE_BUSY_TIMEOUT: float = Field(
        default=30.0,
        ge=0.0,
        title="SQLite busy timeout (seconds)",
        description=(
            "Seconds a SQLite connection waits for a lock another "
            "connection holds before failing with ``database is "
            "locked``. Ignored on other backends."
        ),
        examples=[5.0, 30.0, 60.0],
    )
    DATABASE_SQLITE_FOREIGN_KEYS: bool = Field(
        default=True,
        title="SQLite foreign key enforcement",
        description=(
            "Run ``PRAGMA foreign_keys=ON`` on every SQLite connection, so "
            "an orphan row raises and ``ON DELETE CASCADE`` deletes the "
            "children, as on PostgreSQL. Turn off only for a database that "
            "already holds orphan rows. Ignored on other backends."
        ),
        examples=[True, False],
    )

    def database_kwargs(self) -> DatabaseKwargs:
        """Map these settings onto :class:`AsyncDatabaseManager` kwargs.

        Returns:
            DatabaseKwargs: Keyword arguments ready to splat into
            ``AsyncDatabaseManager(**settings.database_kwargs())``.
        """
        return {
            "db_url": self.DATABASE_URL,
            "echo": self.DATABASE_ECHO,
            "pool_size": self.DATABASE_POOL_SIZE,
            "max_overflow": self.DATABASE_MAX_OVERFLOW,
            "pool_recycle": self.DATABASE_POOL_RECYCLE,
            "sqlite_wal": self.DATABASE_SQLITE_WAL,
            "sqlite_busy_timeout": self.DATABASE_SQLITE_BUSY_TIMEOUT,
            "sqlite_foreign_keys": self.DATABASE_SQLITE_FOREIGN_KEYS,
        }

    def production_violations(self) -> list[str]:
        """Refuse SQLite as the production database.

        Returns:
            list[str]: The parent's entries plus one when
            ``DATABASE_URL`` uses a ``sqlite`` dialect.
        """
        violations: list[str] = super().production_violations()
        if self.DATABASE_URL.strip().lower().startswith("sqlite"):
            violations.append(
                "DATABASE_URL: points at SQLite (the development default)"
            )
        return violations


class RedisSettings(BaseAppSettings):
    """Redis connection configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        REDIS_URL (str): ``redis://[user:pass@]host:port/db`` connection URL.
            Default: ``"redis://localhost:6379/0"``.
        REDIS_DECODE_RESPONSES (bool): Decode bytes to ``str`` automatically.
            Default: ``True``.
    """

    REDIS_URL: str = Field(
        default="redis://localhost:6379/0",
        title="Redis URL",
        description="``redis://[user:pass@]host:port/db`` connection URL.",
        examples=[
            "redis://localhost:6379/0",
            "rediss://:secret@redis.internal:6380/1",
        ],
    )
    REDIS_DECODE_RESPONSES: bool = Field(
        default=True,
        title="Decode responses to str",
        description=(
            "Whether the client decodes bytes to ``str`` automatically. "
            "Set ``False`` for binary payloads."
        ),
        examples=[True, False],
    )

    def redis_kwargs(self) -> RedisKwargs:
        """Map these settings onto :class:`AsyncRedisManager` kwargs.

        Returns:
            RedisKwargs: Keyword arguments ready to splat into
            ``AsyncRedisManager(**settings.redis_kwargs())``.
        """
        return {
            "url": self.REDIS_URL,
            "decode_responses": self.REDIS_DECODE_RESPONSES,
        }


class RabbitMQSettings(BaseAppSettings):
    """RabbitMQ / FastStream broker configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        RABBITMQ_URL (str): ``amqp://user:pass@host:port/vhost`` connection
            URL. Default: ``"amqp://guest:guest@localhost:5672/"``.
        RABBITMQ_PREFETCH_COUNT (int): Number of unacked messages a consumer
            can hold. Default: ``10``.
    """

    RABBITMQ_URL: str = Field(
        default="amqp://guest:guest@localhost:5672/",
        title="RabbitMQ AMQP URL",
        description="``amqp://user:pass@host:port/vhost`` connection URL.",
        examples=[
            "amqp://guest:guest@localhost:5672/",
            "amqps://app:secret@rabbit.internal:5671/prod",
        ],
    )
    RABBITMQ_PREFETCH_COUNT: int = Field(
        default=10,
        ge=1,
        title="Consumer prefetch count",
        description=(
            "Number of unacked messages a consumer can hold. Tune for "
            "throughput vs. fairness across consumers."
        ),
        examples=[1, 10, 50],
    )


class JWTSettings(BaseAppSettings):
    """JWT signing and verification configuration.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        JWT_SECRET (SecretStr): Shared secret used to sign JWTs (>= 32 bytes for
            HS256). Default: ``"change-me-change-me-change-me-32"``.
        JWT_ALGORITHM (str): JOSE algorithm used to sign and verify tokens.
            Default: ``"HS256"``.
        JWT_ACCESS_TTL_SECONDS (int): Lifetime of issued access tokens.
            Default: ``3600``.
        JWT_REFRESH_TTL_SECONDS (int): Lifetime of issued refresh tokens.
            Default: ``604800``.
        JWT_ISSUER (str | None): Value of the ``iss`` claim; ``None`` omits
            it. Default: ``None``.
    """

    JWT_SECRET: SecretStr = Field(
        default=SecretStr("change-me-change-me-change-me-32"),
        min_length=32,
        title="JWT signing secret",
        description=(
            "Shared secret used to sign JWTs. MUST be at least 32 bytes "
            "for ``HS256``; production deployments **MUST** override the "
            "default at deploy time."
        ),
        examples=["change-me-change-me-change-me-32"],
    )
    JWT_ALGORITHM: str = Field(
        default="HS256",
        title="JWT signing algorithm",
        description="JOSE algorithm identifier used to sign and verify tokens.",
        examples=["HS256", "HS512", "RS256"],
    )
    JWT_ACCESS_TTL_SECONDS: int = Field(
        default=3600,
        ge=1,
        title="Access-token TTL (seconds)",
        description="Lifetime of access tokens issued by the service.",
        examples=[900, 3600, 7200],
    )
    JWT_REFRESH_TTL_SECONDS: int = Field(
        default=86_400 * 7,
        ge=1,
        title="Refresh-token TTL (seconds)",
        description="Lifetime of refresh tokens issued by the service.",
        examples=[86_400, 86_400 * 7, 86_400 * 30],
    )
    JWT_ISSUER: str | None = Field(
        default=None,
        title="JWT issuer claim",
        description=("Value of the ``iss`` claim. ``None`` omits the claim entirely."),
        examples=[None, "tempest-api", "https://auth.example.com"],
    )

    def jwt_kwargs(self) -> JWTKwargs:
        """Map these settings onto :class:`JWTUtils` constructor kwargs.

        ``JWT_ACCESS_TTL_SECONDS`` becomes the ``default_ttl`` timedelta;
        the refresh TTL is not a ``JWTUtils`` parameter (it is consumed by
        the bundled auth flow) and is intentionally left out.

        Returns:
            JWTKwargs: Keyword arguments ready to splat into
            ``JWTUtils(**settings.jwt_kwargs())``.
        """
        return {
            "secret": self.JWT_SECRET.get_secret_value(),
            "algorithm": self.JWT_ALGORITHM,
            "default_ttl": timedelta(seconds=self.JWT_ACCESS_TTL_SECONDS),
            "issuer": self.JWT_ISSUER,
        }

    def production_violations(self) -> list[str]:
        """Refuse the placeholder signing secret in production.

        The placeholder is read from ``JWTSettings.model_fields`` — the
        default this mixin declares — rather than from a copied literal,
        so changing the default cannot leave the check comparing against
        a string the SDK stopped shipping.

        Returns:
            list[str]: The parent's entries plus one when ``JWT_SECRET``
            still equals the mixin's declared default.
        """
        violations: list[str] = super().production_violations()
        if JWTSettings.model_fields["JWT_SECRET"].default == self.JWT_SECRET:
            violations.append(
                "JWT_SECRET: still the public placeholder declared by JWTSettings"
            )
        return violations


class CORSSettings(BaseAppSettings):
    """CORS middleware configuration.

    .. warning::
        The default ``CORS_ORIGINS=["*"]`` is permissive on purpose
        so local development works out of the box. **Never** ship
        this default to production — set ``CORS_ORIGINS`` to the
        explicit list of trusted frontend origins. Do not combine
        ``"*"`` with ``CORS_ALLOW_CREDENTIALS=True``: Starlette's
        ``CORSMiddleware`` then answers every request with the caller's
        own ``Origin`` plus ``Access-Control-Allow-Credentials: true``,
        so every site may make credentialed reads. With ``ENV=production``
        (:class:`EnvironmentSettings`) the settings refuse to build in
        that case, and also when credentials are allowed together with a
        ``CORS_ORIGIN_REGEX`` that accepts arbitrary origins or with the
        ``"null"`` origin. Development and test builds keep accepting the
        pair.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        CORS_ORIGINS (list[str]): Allowed origins; override in production.
            Default: ``["*"]``.
        CORS_ORIGIN_REGEX (str): Regex matched against the request
            ``Origin`` for session-varying origins (dev tunnels, preview
            deploys). Empty disables it. Default: ``""``.
        CORS_ALLOW_CREDENTIALS (bool): Allow cookies / auth headers
            cross-origin. Default: ``False``.
        CORS_ALLOW_METHODS (list[str]): HTTP verbs accepted by the preflight
            check. Default: ``["*"]``.
        CORS_ALLOW_HEADERS (list[str]): Request headers accepted by the
            preflight check. Default: ``["*"]``.
        CORS_EXPOSE_HEADERS (list[str]): Headers exposed to browser
            JavaScript. Default: ``["X-Request-ID"]``.
        CORS_MAX_AGE (int): How long the browser may cache the preflight
            response (seconds). Default: ``600``.
    """

    CORS_ORIGINS: list[str] = Field(
        default_factory=lambda: ["*"],
        title="Allowed CORS origins",
        description=(
            "Allowed origins. **Override in production.** Defaults to "
            '``["*"]`` for development only.'
        ),
        examples=[
            ["*"],
            ["https://app.example.com", "https://admin.example.com"],
        ],
    )
    CORS_ORIGIN_REGEX: str = Field(
        default="",
        title="Allowed CORS origin regex",
        description=(
            "Regex matched against the request ``Origin`` for origins that "
            "vary per session (e.g. ngrok / Cloudflare dev tunnels, preview "
            "deployments). Empty disables it. Works alongside "
            '``CORS_ORIGINS`` and, unlike ``["*"]``, is compatible with '
            "``CORS_ALLOW_CREDENTIALS=True``."
        ),
        examples=["", r"https://.*\.ngrok-free\.app", r"https://.*\.vercel\.app"],
    )
    CORS_ALLOW_CREDENTIALS: bool = Field(
        default=False,
        title="Allow credentials cross-origin",
        description=(
            "Whether the browser may attach cookies / auth headers to "
            'cross-origin requests. With ``CORS_ORIGINS=["*"]`` Starlette '
            "echoes every request ``Origin`` with credentials allowed; "
            "``ENV=production`` refuses that pair."
        ),
        examples=[False, True],
    )
    CORS_ALLOW_METHODS: list[str] = Field(
        default_factory=lambda: ["*"],
        title="Allowed HTTP methods",
        description="HTTP verbs accepted by the CORS preflight check.",
        examples=[["*"], ["GET", "POST", "PUT", "DELETE", "PATCH"]],
    )
    CORS_ALLOW_HEADERS: list[str] = Field(
        default_factory=lambda: ["*"],
        title="Allowed request headers",
        description="Headers accepted by the CORS preflight check.",
        examples=[["*"], ["Content-Type", "Authorization", "X-Request-ID"]],
    )
    CORS_EXPOSE_HEADERS: list[str] = Field(
        default_factory=lambda: ["X-Request-ID"],
        title="Headers exposed to JavaScript",
        description=(
            "Headers exposed to browser JavaScript via "
            "``Access-Control-Expose-Headers``."
        ),
        examples=[["X-Request-ID"], ["X-Request-ID", "X-RateLimit-Remaining"]],
    )
    CORS_MAX_AGE: int = Field(
        default=600,
        ge=0,
        title="Preflight cache TTL (seconds)",
        description="How long the browser may cache the CORS preflight response.",
        examples=[0, 600, 3600],
    )

    def production_violations(self) -> list[str]:
        """Refuse wildcard and credential-reflecting origins in production.

        With ``CORS_ALLOW_CREDENTIALS=True``, Starlette's ``CORSMiddleware``
        answers an accepted origin with that exact ``Origin`` plus
        ``Access-Control-Allow-Credentials: true``. Any rule that accepts
        origins nobody listed therefore hands credentialed cross-origin
        reads to arbitrary sites: ``"*"`` in ``CORS_ORIGINS``, a
        ``CORS_ORIGIN_REGEX`` that fully matches an untrusted probe
        origin (:func:`_cors_regex_probe_origins`: reserved ``.invalid``
        hosts, ``https://evil.com`` and its subdomain, and look-alikes of
        each listed origin with a suffix appended, a prefix glued or the
        top-level label swapped), and the ``"null"`` origin that sandboxed
        iframes and ``data:`` documents send. The entry names the probe
        the regex accepted. A regex that does not compile is left to the
        middleware, which raises on it.

        No end anchor (``$``) is required: Starlette's ``CORSMiddleware``
        applies the regex with ``re.Pattern.fullmatch`` (starlette 1.6.0,
        the floor ``fastapi>=0.165.0`` admits, through 1.10.0), so
        ``https://([a-z]+\\.)?example\\.com`` already rejects
        ``https://example.com.evil.net``. What lets a look-alike through
        is an open-ended tail such as ``.*``, which the probes catch with
        or without the anchor.

        Returns:
            list[str]: The parent's entries plus one per offending rule.
        """
        violations: list[str] = super().production_violations()
        if "*" in self.CORS_ORIGINS:
            violations.append(
                'CORS_ORIGINS: contains "*" (list the trusted frontend origins)'
            )
        if not self.CORS_ALLOW_CREDENTIALS:
            return violations
        if "*" in self.CORS_ORIGINS:
            violations.append(
                'CORS_ALLOW_CREDENTIALS: true with "*" in CORS_ORIGINS '
                "(every origin is echoed back with credentials)"
            )
        if "null" in self.CORS_ORIGINS:
            violations.append(
                'CORS_ALLOW_CREDENTIALS: true with "null" in CORS_ORIGINS '
                "(any sandboxed document sends that origin)"
            )
        if self.CORS_ORIGIN_REGEX:
            try:
                pattern: re.Pattern[str] = re.compile(self.CORS_ORIGIN_REGEX)
            except re.error:
                return violations
            accepted: str | None = next(
                (
                    probe
                    for probe in _cors_regex_probe_origins(self.CORS_ORIGINS)
                    if pattern.fullmatch(probe)
                ),
                None,
            )
            if accepted is not None:
                violations.append(
                    "CORS_ALLOW_CREDENTIALS: true with a CORS_ORIGIN_REGEX "
                    f"that accepts arbitrary origins such as {accepted} "
                    "(anchor it to your domains)"
                )
        return violations


class EmailSettings(BaseAppSettings):
    """SMTP / transactional email configuration.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.EmailUtils` so a service can wire it up
    with ``EmailUtils(**settings.email_kwargs())``.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        SMTP_HOST (str): Hostname of the SMTP server. Default: ``"localhost"``.
        SMTP_PORT (int): TCP port for the SMTP connection. Default: ``587``.
        SMTP_USERNAME (str | None): Auth username; ``None`` disables SMTP
            auth. Default: ``None``.
        SMTP_PASSWORD (SecretStr | None): Auth password, paired with the
            username. ``email_kwargs()`` hands the plain text to ``EmailUtils``.
            Default: ``None``.
        SMTP_FROM_ADDR (str): Default ``From`` address when the caller omits
            one. Default: ``"noreply@example.com"``.
        SMTP_USE_TLS (bool): Negotiate STARTTLS after connect (port 587).
            Default: ``True``.
        SMTP_USE_SSL (bool): Wrap the connection in TLS from the start
            (SMTPS, port 465). Default: ``False``.
        SMTP_TIMEOUT_SECONDS (float): Network timeout for SMTP operations.
            Default: ``30.0``.
        EMAIL_REQUIRE_TLS (bool): Refuse to send when the server does not
            advertise STARTTLS, instead of going on in clear text. Maps to
            ``EmailUtils(require_tls=...)``. Default: ``False``, so a
            development catcher without TLS keeps working.
        EMAIL_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` skips the production checks below, lists
            ``"email"`` in :meth:`disabled_integrations` and makes
            :meth:`email_kwargs` build an :class:`EmailUtils` whose every
            send raises ``IntegrationDisabledException`` (``503``).
            Default: ``True``.

    In ``ENV=production`` (see :class:`EnvironmentSettings`), with
    ``EMAIL_ENABLED`` on, three values are refused because they can only
    be a development setup:

    * ``SMTP_HOST`` whose first DNS label is ``mailpit`` or ``mailhog``;
    * ``SMTP_PORT=1025`` together with a loopback ``SMTP_HOST``
      (``localhost``, ``127.0.0.1``, ``::1``) — the port Mailpit and
      MailHog publish;
    * ``SMTP_HOST`` still at its declared default (``localhost``) with no
      ``SMTP_USERNAME`` — an unauthenticated default is the development
      catcher, not a configured relay. A local relay keeps booting by
      setting ``SMTP_USERNAME`` or addressing it as ``127.0.0.1``;
    * ``SMTP_FROM_ADDR`` that is empty, has no ``@``, or whose domain is
      reserved and can never send real mail: ``example.com``,
      ``example.net``, ``example.org`` or ``localhost`` (and any
      subdomain of them), or anything under ``.example``, ``.invalid``,
      ``.localhost`` or ``.test``. The declared default
      (``noreply@example.com``) is refused by itself as well;
    * a TLS mode that contradicts itself or the port: ``SMTP_USE_SSL``
      and ``SMTP_USE_TLS`` both on; ``SMTP_USE_SSL=true`` on ``587``
      (implicit TLS against the STARTTLS port — the handshake fails with
      ``[SSL: WRONG_VERSION_NUMBER]`` on every send); ``SMTP_USE_TLS=true``
      on ``465`` (STARTTLS against a port that expects TLS from the first
      byte). Other ports are not judged: a custom relay picks its own;
    * a session that may go in clear text: neither ``SMTP_USE_SSL`` nor
      ``EMAIL_REQUIRE_TLS`` on, with a ``SMTP_HOST`` that is not loopback.
      Opportunistic STARTTLS lets anyone on the path strip the keyword from
      the ``EHLO`` reply and read the ``AUTH`` and the message.

    Gmail (``smtp.gmail.com:587``, ``SMTP_USE_TLS`` plus
    ``EMAIL_REQUIRE_TLS``, an app password in
    ``SMTP_USERNAME``/``SMTP_PASSWORD``, a real ``SMTP_FROM_ADDR``)
    produces no violation.
    """

    EMAIL_ENABLED: bool = Field(
        default=True,
        title="Email integration enabled",
        description=(
            "Kill-switch for outgoing e-mail. ``false`` skips the "
            "production checks of the SMTP fields and makes every send "
            "answer ``503 INTEGRATION_DISABLED`` — for a deployment that "
            "ships before SMTP is configured."
        ),
        examples=[True, False],
    )
    SMTP_HOST: str = Field(
        default="localhost",
        title="SMTP server host",
        description="Hostname of the SMTP server.",
        examples=["localhost", "smtp.gmail.com", "email-smtp.us-east-1.amazonaws.com"],
    )
    SMTP_PORT: int = Field(
        default=587,
        ge=1,
        le=65535,
        title="SMTP TCP port",
        description=(
            "TCP port for the SMTP connection. ``587`` for STARTTLS, "
            "``465`` for SMTPS, ``25`` for plain SMTP."
        ),
        examples=[25, 465, 587, 1025],
    )
    SMTP_USERNAME: str | None = Field(
        default=None,
        title="SMTP auth username",
        description=(
            "Authentication username. ``None`` disables SMTP auth (dev "
            "MailHog / local relay)."
        ),
        examples=[None, "apikey", "noreply@example.com"],
    )
    SMTP_PASSWORD: SecretStr | None = Field(
        default=None,
        title="SMTP auth password",
        description="Authentication password. Pair with ``SMTP_USERNAME``.",
        examples=[None, "smtp-app-password"],
    )
    SMTP_FROM_ADDR: str = Field(
        default="noreply@example.com",
        title="Default From address",
        description=(
            "Default ``From`` address used when the caller doesn't pass "
            "one to :meth:`EmailUtils.send`."
        ),
        examples=["noreply@example.com", "alerts@example.com"],
    )
    SMTP_USE_TLS: bool = Field(
        default=True,
        title="Use STARTTLS",
        description=(
            "Whether STARTTLS should be negotiated after connect. Pair "
            "with port ``587``."
        ),
        examples=[True, False],
    )
    SMTP_USE_SSL: bool = Field(
        default=False,
        title="Use SMTPS (SSL from start)",
        description=(
            "Whether the connection should be wrapped in TLS from the "
            "start (SMTPS). Pair with port ``465``."
        ),
        examples=[False, True],
    )
    SMTP_TIMEOUT_SECONDS: float = Field(
        default=30.0,
        gt=0.0,
        title="SMTP timeout (seconds)",
        description="Network timeout for SMTP operations.",
        examples=[5.0, 30.0, 60.0],
    )
    EMAIL_REQUIRE_TLS: bool = Field(
        default=False,
        title="Require TLS",
        description=(
            "Refuse to send when the server does not advertise STARTTLS, "
            "instead of falling back to clear text. Required in production "
            "unless ``SMTP_USE_SSL`` is on or ``SMTP_HOST`` is loopback."
        ),
        examples=[False, True],
    )

    def email_kwargs(self) -> EmailKwargs:
        """Map these settings onto :class:`EmailUtils` constructor kwargs.

        The setting names follow SMTP conventions while
        :class:`tempest_fastapi_sdk.EmailUtils` uses transport-oriented
        names, so this method bridges the two:

        * ``SMTP_USE_TLS`` (STARTTLS after connect, port 587) maps to
          ``use_starttls``.
        * ``SMTP_USE_SSL`` (implicit TLS from connect, port 465) maps to
          ``use_tls``.
        * ``EMAIL_REQUIRE_TLS`` maps to ``require_tls``.

        With ``EMAIL_ENABLED`` off the dictionary also carries
        ``enabled=False``, so the same construction line builds a mailer
        that refuses every send with ``IntegrationDisabledException``
        instead of connecting to the development default. The key is
        absent while the integration is on, so the dictionary of a
        deployment that never touches the flag is unchanged.

        Returns:
            EmailKwargs: Keyword arguments ready to splat into
            ``EmailUtils(**settings.email_kwargs())``.

        Example:

            >>> from tempest_fastapi_sdk import EmailUtils
            >>> mailer = EmailUtils(**settings.email_kwargs())
        """
        kwargs: EmailKwargs = {
            "host": self.SMTP_HOST,
            "port": self.SMTP_PORT,
            "from_addr": self.SMTP_FROM_ADDR,
            "username": self.SMTP_USERNAME,
            "password": (
                self.SMTP_PASSWORD.get_secret_value()
                if self.SMTP_PASSWORD is not None
                else None
            ),
            "use_tls": self.SMTP_USE_SSL,
            "use_starttls": self.SMTP_USE_TLS,
            "require_tls": self.EMAIL_REQUIRE_TLS,
            "timeout": self.SMTP_TIMEOUT_SECONDS,
        }
        if not self.EMAIL_ENABLED:
            kwargs["enabled"] = False
        return kwargs

    def production_violations(self) -> list[str]:
        """Refuse a dev catcher, a placeholder sender, or a weak or wrong TLS mode.

        Skipped entirely when ``EMAIL_ENABLED`` is off. The declared
        defaults compared against are read from
        ``EmailSettings.model_fields``, not copied literals. ``localhost``
        is refused only paired with port ``1025`` or as the untouched
        default without ``SMTP_USERNAME``, so an authenticated local relay
        (or one addressed as ``127.0.0.1``) keeps booting, and a loopback
        host is the one exemption from requiring TLS. The rule is listed in
        the class docstring.

        Returns:
            list[str]: The parent's entries plus one per offending field.
        """
        violations: list[str] = super().production_violations()
        if not self.EMAIL_ENABLED:
            return violations
        fields = EmailSettings.model_fields
        host: str = self.SMTP_HOST.strip().lower()
        if host.split(".", 1)[0] in _DEV_SMTP_HOSTS:
            violations.append("SMTP_HOST: a development mail catcher")
        elif host in _LOOPBACK_SMTP_HOSTS and self.SMTP_PORT == _DEV_SMTP_PORT:
            violations.append(
                "SMTP_PORT: loopback on 1025 is the Mailpit/MailHog development pair"
            )
        elif fields["SMTP_HOST"].default == self.SMTP_HOST and not self.SMTP_USERNAME:
            violations.append(
                "SMTP_HOST: still the declared default, with no SMTP_USERNAME"
            )
        sender: str = self.SMTP_FROM_ADDR.strip().lower()
        domain: str = sender.rpartition("@")[2] if "@" in sender else ""
        if (
            fields["SMTP_FROM_ADDR"].default == self.SMTP_FROM_ADDR
            or not domain
            or is_reserved_domain(domain)
        ):
            violations.append(
                "SMTP_FROM_ADDR: empty or a reserved placeholder domain that "
                "cannot send real mail"
            )
        violations.extend(self._tls_mode_violations())
        if not (
            self.SMTP_USE_SSL or self.EMAIL_REQUIRE_TLS or host in _LOOPBACK_SMTP_HOSTS
        ):
            violations.append(
                "EMAIL_REQUIRE_TLS: STARTTLS is opportunistic, so a man in the "
                "middle can strip it and read the AUTH in clear text; set "
                "EMAIL_REQUIRE_TLS=true (587) or SMTP_USE_SSL=true (465)"
            )
        return violations

    def _tls_mode_violations(self) -> list[str]:
        """Refuse a TLS mode that cannot work on the configured port.

        ``SMTP_USE_TLS`` is STARTTLS (``587``) and ``SMTP_USE_SSL`` is
        implicit TLS (``465``) — the names follow the SMTP settings
        convention, and the swap is easy to make. Each mismatch makes
        every send fail at connect time, which surfaces only on the first
        mail, so it is refused at boot. Only ``587`` and ``465`` are
        judged; any other port is a relay that documents its own mode.

        Returns:
            list[str]: At most one entry, naming the field to change and
            the value the port needs.
        """
        if self.SMTP_USE_SSL and self.SMTP_USE_TLS:
            return [
                "SMTP_USE_SSL: both SMTP_USE_SSL and SMTP_USE_TLS are true; "
                "turn one off — 587 needs SMTP_USE_TLS=true and "
                "SMTP_USE_SSL=false, 465 needs SMTP_USE_SSL=true and "
                "SMTP_USE_TLS=false"
            ]
        if self.SMTP_USE_SSL and self.SMTP_PORT == _STARTTLS_SMTP_PORT:
            return [
                "SMTP_USE_SSL: implicit TLS on 587, the STARTTLS port; 587 "
                "needs SMTP_USE_TLS=true and SMTP_USE_SSL=false (or move "
                "to SMTP_PORT=465)"
            ]
        if self.SMTP_USE_TLS and self.SMTP_PORT == _IMPLICIT_TLS_SMTP_PORT:
            return [
                "SMTP_USE_TLS: STARTTLS on 465, the implicit-TLS port; 465 "
                "needs SMTP_USE_SSL=true and SMTP_USE_TLS=false (or move "
                "to SMTP_PORT=587)"
            ]
        return []

    def disabled_integrations(self) -> list[str]:
        """Append ``"email"`` when ``EMAIL_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"email"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.EMAIL_ENABLED:
            disabled.append("email")
        return disabled


class UploadSettings(BaseAppSettings):
    """File upload constraints.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.UploadUtils`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        UPLOAD_DIR (str): Root directory where uploaded files are persisted.
            Default: ``"./var/uploads"``.
        UPLOAD_MAX_SIZE_BYTES (int): Hard limit per file; ``0`` disables the
            check. Default: ``10485760``.
        UPLOAD_ALLOWED_EXTENSIONS (set[str]): Allowed lowercase extensions;
            empty means any. Default: ``set()``.
        UPLOAD_ALLOWED_MIMETYPES (set[str]): Allowed MIME types; empty means
            any. Default: ``set()``.
    """

    UPLOAD_DIR: str = Field(
        default="./var/uploads",
        title="Upload root directory",
        description=(
            "Root directory where uploaded files are persisted (relative "
            "paths resolve from the process CWD)."
        ),
        examples=["./var/uploads", "/data/uploads"],
    )
    UPLOAD_MAX_SIZE_BYTES: int = Field(
        default=10 * 1024 * 1024,
        ge=0,
        title="Max upload size (bytes)",
        description="Hard limit per file. ``0`` disables the check.",
        examples=[0, 5 * 1024 * 1024, 10 * 1024 * 1024, 50 * 1024 * 1024],
    )
    UPLOAD_ALLOWED_EXTENSIONS: set[str] = Field(
        default_factory=set,
        title="Allowed file extensions",
        description=(
            "Lowercase file extensions (without the leading dot) allowed "
            'by default. Empty set means "any extension".'
        ),
        examples=[set(), {"png", "jpg", "pdf"}],
    )
    UPLOAD_ALLOWED_MIMETYPES: set[str] = Field(
        default_factory=set,
        title="Allowed MIME types",
        description=('MIME types allowed by default. Empty set means "any mime type".'),
        examples=[set(), {"image/png", "image/jpeg", "application/pdf"}],
    )

    def upload_kwargs(self) -> UploadKwargs:
        """Map these settings onto :class:`UploadUtils` constructor kwargs.

        Uses ``UPLOAD_DIR`` as the local-disk ``source``; pass an
        ``AsyncMinIOClient`` to ``UploadUtils`` directly when storing in a
        bucket instead.

        Returns:
            UploadKwargs: Keyword arguments ready to splat into
            ``UploadUtils(**settings.upload_kwargs())``.
        """
        return {
            "source": self.UPLOAD_DIR,
            "max_size_bytes": self.UPLOAD_MAX_SIZE_BYTES,
            "allowed_extensions": self.UPLOAD_ALLOWED_EXTENSIONS,
            "allowed_mimetypes": self.UPLOAD_ALLOWED_MIMETYPES,
        }


class TokenSettings(BaseAppSettings):
    """Shared-secret ``X-Token`` configuration.

    Used by :func:`tempest_fastapi_sdk.make_token_dependency` for
    internal service-to-service authentication. Validation is performed
    with :func:`hmac.compare_digest`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        TOKEN_SECRET (SecretStr): Expected ``X-Token`` header value. Empty
            makes :func:`~tempest_fastapi_sdk.make_token_dependency` raise
            unless the caller passes ``allow_unauthenticated=True``.
            Default: ``""``.
    """

    TOKEN_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Shared X-Token secret",
        description=(
            "The expected ``X-Token`` header value. Empty is refused by "
            "make_token_dependency unless allow_unauthenticated=True "
            "(local runs only)."
        ),
        examples=["", "internal-svc-secret-please-rotate"],
    )

    def production_violations(self) -> list[str]:
        """Refuse an empty shared secret in production.

        An empty ``TOKEN_SECRET`` passed with
        ``allow_unauthenticated=True`` turns
        :func:`~tempest_fastapi_sdk.make_token_dependency` into a gate
        that lets every request through; production refuses that pair.

        Returns:
            list[str]: The parent's entries plus one when
            ``TOKEN_SECRET`` is empty.
        """
        violations: list[str] = super().production_violations()
        if not self.TOKEN_SECRET.get_secret_value().strip():
            violations.append("TOKEN_SECRET: empty, which disables the X-Token check")
        return violations


class WebPushSettings(BaseAppSettings):
    """Web Push / VAPID configuration.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.WebPushDispatcher`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        VAPID_PUBLIC_KEY (str): URL-safe base64 VAPID public key.
            Default: ``""``.
        VAPID_PRIVATE_KEY (SecretStr): URL-safe base64 VAPID private key.
            Default: ``""``.
        VAPID_SUBJECT (str): ``mailto:`` / ``https://`` contact in the VAPID
            JWT. Default: ``"mailto:admin@example.com"``. Checked when
            ``VAPID_PRIVATE_KEY`` is set (see :meth:`_check_vapid_subject`).
        WEBPUSH_DEFAULT_TTL_SECONDS (int): Default TTL for outgoing
            notifications. Default: ``86400``.
    """

    VAPID_PUBLIC_KEY: str = Field(
        default="",
        title="VAPID public key",
        description="URL-safe base64 VAPID public key.",
        examples=["", "BNc8R7r2…"],
    )
    VAPID_PRIVATE_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="VAPID private key",
        description="URL-safe base64 VAPID private key.",
        examples=["", "kQ9p3F…"],
    )
    VAPID_SUBJECT: str = Field(
        default="mailto:admin@example.com",
        title="VAPID subject (`sub` claim)",
        description=(
            "``mailto:`` or ``https://`` contact URL advertised in the VAPID JWT."
        ),
        examples=["mailto:admin@example.com", "https://example.com/contact"],
    )
    WEBPUSH_DEFAULT_TTL_SECONDS: int = Field(
        default=86_400,
        ge=0,
        title="Default push TTL (seconds)",
        description=(
            "Default TTL applied to outgoing notifications when the "
            "caller doesn't override."
        ),
        examples=[3600, 86_400, 86_400 * 7],
    )

    @model_validator(mode="after")
    def _check_vapid_subject(self) -> Self:
        """Refuse a ``VAPID_SUBJECT`` the push signature would reject.

        Checked only when ``VAPID_PRIVATE_KEY`` is set, which is when push is
        on (:attr:`webpush_enabled`); with no key nothing is signed. Without
        this check an e-mail missing its ``mailto:`` prefix loads fine and
        every push fails later with ``py_vapid``'s ``Missing 'sub' from
        claims``, a message about an absent setting (#791).

        Returns:
            Self: The settings, unchanged.

        Raises:
            ValueError: When the subject is not ``mailto:<email>`` nor
                ``https://<host>``; the settings fail to load.
        """
        if self.VAPID_PRIVATE_KEY.get_secret_value():
            check_vapid_subject(self.VAPID_SUBJECT)
        return self

    def webpush_kwargs(self) -> WebPushKwargs:
        """Map these settings onto :class:`WebPushDispatcher` kwargs.

        The **public** key is advertised to browser clients, not passed
        to the dispatcher, so it is intentionally omitted here.

        Returns:
            WebPushKwargs: Keyword arguments ready to splat into
            ``WebPushDispatcher(**settings.webpush_kwargs())``.
        """
        return {
            "vapid_private_key": self.VAPID_PRIVATE_KEY.get_secret_value(),
            "vapid_subject": self.VAPID_SUBJECT,
            "ttl_seconds": self.WEBPUSH_DEFAULT_TTL_SECONDS,
        }

    @property
    def webpush_enabled(self) -> bool:
        """Whether Web Push dispatch is configured.

        Dispatch needs a signing key; with an empty ``VAPID_PRIVATE_KEY``
        (the dev default) subscribe/unsubscribe still work but sending is
        skipped. Use this to gate notify calls.

        Named for its channel: up to 0.352.0 it was ``enabled``, the same
        name :class:`FirebaseSettings` used for FCM, and a service composing
        both mixins without :class:`PushSettings` read whichever came first
        in the MRO (#742).

        Returns:
            bool: ``True`` when a VAPID private key is set.
        """
        return bool(self.VAPID_PRIVATE_KEY.get_secret_value())


class FirebaseSettings(BaseAppSettings):
    """Firebase Admin credentials for ID token verification.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.auth.FirebaseAuth`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    ``FIREBASE_CREDENTIALS_JSON`` and ``FIREBASE_CREDENTIALS_PATH``
    describe the same service account through different channels: the
    file is the usual local shape, the inline JSON is what a deployment
    without a mounted volume injects. When both are set the inline JSON
    wins, matching :class:`~tempest_fastapi_sdk.auth.FirebaseAuth`.
    Leaving both empty falls back to the environment's
    application-default credential.

    Attributes:
        FIREBASE_PROJECT_ID (str): Firebase project id. Optional when the
            service account already carries it. Default: ``""``.
        FIREBASE_CREDENTIALS_PATH (str): Path to a service-account JSON
            file. Default: ``""``.
        FIREBASE_CREDENTIALS_JSON (SecretStr): The service-account JSON inline.
            Default: ``""``.
        FIREBASE_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` makes :attr:`enabled` answer ``False`` whatever the
            credentials say (so push wiring gated on it builds no FCM
            transport), lists ``"firebase"`` in
            :meth:`disabled_integrations`, and makes
            :meth:`firebase_kwargs` build a ``FirebaseAuth`` that never
            initializes an app and refuses every verification with
            ``IntegrationDisabledException`` (``503``). Default: ``True``.
    """

    FIREBASE_ENABLED: bool = Field(
        default=True,
        title="Firebase integration enabled",
        description=(
            "Kill-switch for Firebase (ID token verification and FCM push). "
            "``false`` reports the integration as off even with credentials "
            "set: push is discarded and verification answers ``503 "
            "INTEGRATION_DISABLED``."
        ),
        examples=[True, False],
    )
    FIREBASE_PROJECT_ID: str = Field(
        default="",
        title="Firebase project id",
        description=(
            "Firebase project the ID tokens are issued for. Optional when "
            "the service account already carries it."
        ),
        examples=["", "my-app-3f21c"],
    )
    FIREBASE_CREDENTIALS_PATH: str = Field(
        default="",
        title="Service account file",
        description="Filesystem path to the service-account JSON file.",
        examples=["", "credentials.json", "/run/secrets/firebase.json"],
    )
    FIREBASE_CREDENTIALS_JSON: SecretStr = Field(
        default=SecretStr(""),
        title="Service account JSON (inline)",
        description=(
            "The service-account JSON itself, for deployments that inject "
            "it as an environment variable instead of mounting a file."
        ),
        examples=["", '{"type": "service_account", "project_id": "..."}'],
    )

    def firebase_kwargs(self) -> FirebaseKwargs:
        """Map these settings onto :class:`FirebaseAuth` kwargs.

        Empty strings are dropped rather than forwarded, so an unset
        variable leaves the corresponding constructor default in place
        instead of configuring an empty path.

        With ``FIREBASE_ENABLED`` off the result is ``{"enabled": False}``
        and nothing else: the credentials are not forwarded, so the
        ``FirebaseAuth`` it builds never initializes an app (nor falls
        back to an application-default credential) and refuses every
        verification with ``IntegrationDisabledException``.

        Returns:
            FirebaseKwargs: Keyword arguments ready to splat into
            ``FirebaseAuth(**settings.firebase_kwargs())``.
        """
        if not self.FIREBASE_ENABLED:
            return {"enabled": False}
        kwargs: FirebaseKwargs = {}
        credentials_json: str = self.FIREBASE_CREDENTIALS_JSON.get_secret_value()
        if credentials_json:
            kwargs["credentials_json"] = credentials_json
        if self.FIREBASE_CREDENTIALS_PATH:
            kwargs["credentials_path"] = self.FIREBASE_CREDENTIALS_PATH
        if self.FIREBASE_PROJECT_ID:
            kwargs["project_id"] = self.FIREBASE_PROJECT_ID
        return kwargs

    @property
    def firebase_enabled(self) -> bool:
        """Whether Firebase is switched on and has an explicit service account.

        ``False`` when ``FIREBASE_ENABLED`` is off, whatever the
        credentials say. With the flag on, ``False`` does **not** mean
        verification is impossible: an application-default credential
        (``GOOGLE_APPLICATION_CREDENTIALS`` or the metadata server on
        Google infrastructure) still works. Use this to gate wiring in
        projects that must run without Firebase at all.

        Named for its channel: up to 0.352.0 it was ``enabled``, shared with
        :class:`WebPushSettings` (#742).

        Returns:
            bool: ``True`` when ``FIREBASE_ENABLED`` is on and a
            credentials path or inline JSON is set.
        """
        return self.FIREBASE_ENABLED and bool(
            self.FIREBASE_CREDENTIALS_JSON.get_secret_value()
            or self.FIREBASE_CREDENTIALS_PATH
        )

    def disabled_integrations(self) -> list[str]:
        """Append ``"firebase"`` when ``FIREBASE_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"firebase"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.FIREBASE_ENABLED:
            disabled.append("firebase")
        return disabled


class PushSettings(WebPushSettings, FirebaseSettings):
    """Every variable a service delivering to browsers *and* phones needs.

    Composing :class:`WebPushSettings` and :class:`FirebaseSettings` by
    hand works too: each half answers through its own name
    (:attr:`~WebPushSettings.webpush_enabled`,
    :attr:`~FirebaseSettings.firebase_enabled`). This class adds the
    question neither half can answer — ``enabled``, "can this service push
    at all" — plus :attr:`web_enabled` / :attr:`mobile_enabled`, the
    platform names the push recipe uses.

    Attributes:
        VAPID_PUBLIC_KEY (str): Inherited from :class:`WebPushSettings`.
        VAPID_PRIVATE_KEY (SecretStr): Inherited from :class:`WebPushSettings`.
        VAPID_SUBJECT (str): Inherited from :class:`WebPushSettings`.
        WEBPUSH_DEFAULT_TTL_SECONDS (int): Inherited from
            :class:`WebPushSettings`.
        FIREBASE_PROJECT_ID (str): Inherited from
            :class:`FirebaseSettings`.
        FIREBASE_CREDENTIALS_PATH (str): Inherited from
            :class:`FirebaseSettings`.
        FIREBASE_CREDENTIALS_JSON (SecretStr): Inherited from
            :class:`FirebaseSettings`.
    """

    @property
    def web_enabled(self) -> bool:
        """Whether Web Push dispatch is configured.

        Returns:
            bool: ``True`` when a VAPID private key is set.
        """
        return self.webpush_enabled

    @property
    def mobile_enabled(self) -> bool:
        """Whether Firebase is switched on and has an explicit service account.

        ``False`` when ``FIREBASE_ENABLED`` is off. With the flag on,
        ``False`` does not mean FCM is impossible — an
        application-default credential still works. It means this process
        was not handed one explicitly.

        Returns:
            bool: ``True`` when ``FIREBASE_ENABLED`` is on and a
            credentials path or inline JSON is set.
        """
        return self.firebase_enabled

    @property
    def enabled(self) -> bool:
        """Whether the service can push to at least one platform.

        Returns:
            bool: ``True`` when either half is configured.
        """
        return self.web_enabled or self.mobile_enabled


class KafkaSecurityProtocolEnum(BaseStrEnum):
    """How a Kafka client reaches the brokers (Kafka's ``security.protocol``).

    Attributes:
        PLAINTEXT: No TLS, no authentication. The development default.
        SSL: TLS, optionally with a client certificate (mutual TLS).
        SASL_PLAINTEXT: SASL authentication over an unencrypted
            connection: the ``PLAIN`` mechanism sends the password in clear.
        SASL_SSL: SASL authentication over TLS.
    """

    PLAINTEXT = "PLAINTEXT"
    SSL = "SSL"
    SASL_PLAINTEXT = "SASL_PLAINTEXT"
    SASL_SSL = "SASL_SSL"


class KafkaSaslMechanismEnum(BaseStrEnum):
    """Which SASL mechanism authenticates the client (``sasl.mechanism``).

    Read only when :class:`KafkaSecurityProtocolEnum` is one of the
    ``SASL_*`` protocols.

    Attributes:
        PLAIN: Username and password, sent as they are; only safe over TLS.
        SCRAM_SHA_256: Salted challenge-response with SHA-256.
        SCRAM_SHA_512: Salted challenge-response with SHA-512.
    """

    PLAIN = "PLAIN"
    SCRAM_SHA_256 = "SCRAM-SHA-256"
    SCRAM_SHA_512 = "SCRAM-SHA-512"


_KAFKA_TLS_PROTOCOLS: frozenset[KafkaSecurityProtocolEnum] = frozenset(
    {KafkaSecurityProtocolEnum.SSL, KafkaSecurityProtocolEnum.SASL_SSL}
)
"""Protocols that wrap the connection in TLS, so they need an ``ssl_context``."""

_KAFKA_SASL_PROTOCOLS: frozenset[KafkaSecurityProtocolEnum] = frozenset(
    {
        KafkaSecurityProtocolEnum.SASL_PLAINTEXT,
        KafkaSecurityProtocolEnum.SASL_SSL,
    }
)
"""Protocols that authenticate with SASL, so they need a username."""


class KafkaSettings(BaseAppSettings):
    """Kafka connection configuration for :meth:`MessageBroker.kafka`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix). The defaults
    reach a local broker on ``localhost:9092`` with no TLS and no
    authentication.

    The transport security is chosen by ``KAFKA_SECURITY_PROTOCOL`` and
    translated by :meth:`kafka_kwargs` into the FastStream security
    object (``faststream.security``) the broker expects, so the service
    never builds an ``ssl.SSLContext`` or picks a SASL class by hand.

    Attributes:
        KAFKA_BOOTSTRAP_SERVERS (list[str]): ``host:port`` seeds, as a
            JSON list. Default: ``["localhost:9092"]``.
        KAFKA_CLIENT_ID (str | None): Name the client reports to the
            brokers (logs, quotas). ``None`` keeps FastStream's default.
            Default: ``None``.
        KAFKA_SECURITY_PROTOCOL (KafkaSecurityProtocolEnum): Transport
            security. Default: ``PLAINTEXT``.
        KAFKA_SASL_MECHANISM (KafkaSaslMechanismEnum): SASL mechanism,
            read under ``SASL_PLAINTEXT`` / ``SASL_SSL``. Default:
            ``PLAIN``.
        KAFKA_SASL_USERNAME (str): SASL username; required under a
            ``SASL_*`` protocol. Default: ``""``.
        KAFKA_SASL_PASSWORD (SecretStr): SASL password; masked in
            ``repr`` and ``str``. Default: empty.
        KAFKA_SSL_CAFILE (str | None): PEM bundle of the CAs that sign the
            broker certificate. ``None`` trusts the system store.
            Default: ``None``.
        KAFKA_SSL_CERTFILE (str | None): PEM client certificate, for
            mutual TLS. Default: ``None``.
        KAFKA_SSL_KEYFILE (str | None): PEM private key of the client
            certificate; ``None`` reads it from ``KAFKA_SSL_CERTFILE``.
            Default: ``None``.
        KAFKA_SSL_KEY_PASSWORD (SecretStr): Password of an encrypted
            ``KAFKA_SSL_KEYFILE``; empty for an unencrypted key.
            Default: empty.
    """

    KAFKA_BOOTSTRAP_SERVERS: list[str] = Field(
        default_factory=lambda: ["localhost:9092"],
        min_length=1,
        title="Kafka bootstrap servers",
        description=(
            "``host:port`` seeds the client contacts first, as a JSON list. "
            "One reachable seed is enough: the client learns the rest of "
            "the cluster from it."
        ),
        examples=[["localhost:9092"], ["kafka-1:9093", "kafka-2:9093"]],
    )
    KAFKA_CLIENT_ID: str | None = Field(
        default=None,
        title="Kafka client id",
        description=(
            "Name the client reports to the brokers, shown in their logs "
            "and used by client quotas. ``None`` keeps FastStream's "
            "default (``faststream-<version>``)."
        ),
        examples=[None, "billing-api"],
    )
    KAFKA_SECURITY_PROTOCOL: KafkaSecurityProtocolEnum = Field(
        default=KafkaSecurityProtocolEnum.PLAINTEXT,
        title="Kafka security protocol",
        description=(
            "``PLAINTEXT`` (no TLS, no auth), ``SSL`` (TLS, optional "
            "client certificate), ``SASL_PLAINTEXT`` (SASL without TLS) "
            "or ``SASL_SSL`` (SASL over TLS)."
        ),
        examples=["PLAINTEXT", "SASL_SSL"],
    )
    KAFKA_SASL_MECHANISM: KafkaSaslMechanismEnum = Field(
        default=KafkaSaslMechanismEnum.PLAIN,
        title="Kafka SASL mechanism",
        description=(
            "``PLAIN``, ``SCRAM-SHA-256`` or ``SCRAM-SHA-512``. Read only "
            "under a ``SASL_*`` security protocol."
        ),
        examples=["PLAIN", "SCRAM-SHA-512"],
    )
    KAFKA_SASL_USERNAME: str = Field(
        default="",
        title="Kafka SASL username",
        description="SASL username; required under a ``SASL_*`` protocol.",
        examples=["", "billing-api"],
    )
    KAFKA_SASL_PASSWORD: SecretStr = Field(
        default=SecretStr(""),
        title="Kafka SASL password",
        description=(
            "SASL password. Held as ``SecretStr``, so ``repr`` and ``str`` "
            "of the settings print ``**********``."
        ),
        examples=["change-me"],
    )
    KAFKA_SSL_CAFILE: str | None = Field(
        default=None,
        title="Kafka TLS CA bundle",
        description=(
            "PEM file with the CAs that sign the broker certificate. "
            "``None`` trusts the system store. Read under ``SSL`` / "
            "``SASL_SSL``."
        ),
        examples=[None, "/etc/kafka/ca.pem"],
    )
    KAFKA_SSL_CERTFILE: str | None = Field(
        default=None,
        title="Kafka TLS client certificate",
        description="PEM client certificate, for mutual TLS.",
        examples=[None, "/etc/kafka/client.pem"],
    )
    KAFKA_SSL_KEYFILE: str | None = Field(
        default=None,
        title="Kafka TLS client key",
        description=(
            "PEM private key of ``KAFKA_SSL_CERTFILE``. ``None`` reads the "
            "key from the certificate file."
        ),
        examples=[None, "/etc/kafka/client.key"],
    )
    KAFKA_SSL_KEY_PASSWORD: SecretStr = Field(
        default=SecretStr(""),
        title="Kafka TLS client key password",
        description="Password of an encrypted ``KAFKA_SSL_KEYFILE``.",
        examples=[""],
    )

    @model_validator(mode="after")
    def _refuse_inconsistent_kafka_security(self) -> Self:
        """Refuse a combination the selected protocol would silently ignore.

        A TLS file under a protocol without TLS, or a client key without
        its certificate, would be dropped by :meth:`kafka_kwargs`; a
        ``SASL_*`` protocol without a username fails only at connect.
        Both are configuration mistakes, so they fail at boot.

        Returns:
            Self: The validated settings, unchanged.

        Raises:
            ValueError: On a SASL protocol with an empty
                ``KAFKA_SASL_USERNAME``, a ``KAFKA_SSL_*`` file under a
                protocol without TLS, or ``KAFKA_SSL_KEYFILE`` without
                ``KAFKA_SSL_CERTFILE``. Pydantic wraps it in a
                ``ValidationError``.
        """
        protocol = self.KAFKA_SECURITY_PROTOCOL
        if protocol in _KAFKA_SASL_PROTOCOLS and not self.KAFKA_SASL_USERNAME:
            raise ValueError(
                f"KAFKA_SECURITY_PROTOCOL={protocol.value} authenticates with "
                "SASL; set KAFKA_SASL_USERNAME (and KAFKA_SASL_PASSWORD)."
            )
        tls_files: list[str] = [
            name
            for name, value in (
                ("KAFKA_SSL_CAFILE", self.KAFKA_SSL_CAFILE),
                ("KAFKA_SSL_CERTFILE", self.KAFKA_SSL_CERTFILE),
                ("KAFKA_SSL_KEYFILE", self.KAFKA_SSL_KEYFILE),
            )
            if value
        ]
        if tls_files and protocol not in _KAFKA_TLS_PROTOCOLS:
            raise ValueError(
                f"{', '.join(tls_files)} set, but "
                f"KAFKA_SECURITY_PROTOCOL={protocol.value} has no TLS; use "
                "SSL or SASL_SSL, or drop the file."
            )
        if self.KAFKA_SSL_KEYFILE and not self.KAFKA_SSL_CERTFILE:
            raise ValueError(
                "KAFKA_SSL_KEYFILE set without KAFKA_SSL_CERTFILE: the key "
                "belongs to a client certificate."
            )
        return self

    def kafka_ssl_context(self) -> ssl.SSLContext | None:
        """Build the TLS context the selected protocol needs.

        Starts from :func:`ssl.create_default_context`, so the broker
        certificate and host name are verified, trusting
        ``KAFKA_SSL_CAFILE`` when set and the system store otherwise.
        ``KAFKA_SSL_CERTFILE`` (with ``KAFKA_SSL_KEYFILE`` and
        ``KAFKA_SSL_KEY_PASSWORD``) adds the client certificate of mutual
        TLS.

        Returns:
            ssl.SSLContext | None: The context under ``SSL`` /
            ``SASL_SSL``; ``None`` under the protocols without TLS.

        Raises:
            FileNotFoundError: When a configured file does not exist.
            ssl.SSLError: When a file is not valid PEM, or the key does
                not match the certificate.
        """
        if self.KAFKA_SECURITY_PROTOCOL not in _KAFKA_TLS_PROTOCOLS:
            return None
        context = ssl.create_default_context(cafile=self.KAFKA_SSL_CAFILE)
        if self.KAFKA_SSL_CERTFILE:
            context.load_cert_chain(
                certfile=self.KAFKA_SSL_CERTFILE,
                keyfile=self.KAFKA_SSL_KEYFILE,
                password=self.KAFKA_SSL_KEY_PASSWORD.get_secret_value() or None,
            )
        return context

    def kafka_kwargs(self) -> KafkaKwargs:
        """Map these settings onto :meth:`MessageBroker.kafka` keyword arguments.

        The seeds are positional on :meth:`MessageBroker.kafka`, so they
        are not in the mapping:
        ``MessageBroker.kafka(*settings.KAFKA_BOOTSTRAP_SERVERS,
        **settings.kafka_kwargs())``, or
        :meth:`MessageBroker.kafka_from_settings`, which does exactly that.

        ``security`` is the FastStream object for the protocol and
        mechanism: ``None`` under ``PLAINTEXT``, ``BaseSecurity`` under
        ``SSL``, and ``SASLPlaintext`` / ``SASLScram256`` /
        ``SASLScram512`` under the ``SASL_*`` protocols, carrying the TLS
        context under ``SASL_SSL``. FastStream is imported here, not at
        module level, so the mixin imports without the ``[queue-kafka]``
        extra.

        Returns:
            KafkaKwargs: ``{"security": ...}``, plus ``"client_id"``
            when ``KAFKA_CLIENT_ID`` is set.

        Raises:
            ImportError: When ``faststream`` is not installed and the
                protocol needs a security object.
        """
        kwargs: KafkaKwargs = {"security": self._kafka_security()}
        if self.KAFKA_CLIENT_ID is not None:
            kwargs["client_id"] = self.KAFKA_CLIENT_ID
        return kwargs

    def _kafka_security(self) -> BaseSecurity | None:
        """Build the ``faststream.security`` object for the protocol.

        Returns:
            BaseSecurity | None: ``None`` under ``PLAINTEXT``; otherwise a
            ``faststream.security.BaseSecurity`` (or SASL subclass).
        """
        protocol = self.KAFKA_SECURITY_PROTOCOL
        if protocol is KafkaSecurityProtocolEnum.PLAINTEXT:
            return None
        from faststream.security import (
            BaseSecurity,
            SASLPlaintext,
            SASLScram256,
            SASLScram512,
        )

        context = self.kafka_ssl_context()
        if protocol is KafkaSecurityProtocolEnum.SSL:
            return BaseSecurity(ssl_context=context, use_ssl=True)
        sasl_classes: dict[
            KafkaSaslMechanismEnum,
            type[SASLPlaintext | SASLScram256 | SASLScram512],
        ] = {
            KafkaSaslMechanismEnum.PLAIN: SASLPlaintext,
            KafkaSaslMechanismEnum.SCRAM_SHA_256: SASLScram256,
            KafkaSaslMechanismEnum.SCRAM_SHA_512: SASLScram512,
        }
        sasl_class = sasl_classes[self.KAFKA_SASL_MECHANISM]
        return sasl_class(
            username=self.KAFKA_SASL_USERNAME,
            password=self.KAFKA_SASL_PASSWORD.get_secret_value(),
            ssl_context=context,
            use_ssl=context is not None,
        )

    def production_violations(self) -> list[str]:
        """Refuse a Kafka password that travels or is stored in clear.

        Returns:
            list[str]: The parent's entries plus one when the protocol is
            ``SASL_PLAINTEXT`` with the ``PLAIN`` mechanism (the password
            crosses the network unencrypted), and one when a ``SASL_*``
            protocol has an empty ``KAFKA_SASL_PASSWORD``.
        """
        violations: list[str] = super().production_violations()
        protocol = self.KAFKA_SECURITY_PROTOCOL
        if (
            protocol is KafkaSecurityProtocolEnum.SASL_PLAINTEXT
            and self.KAFKA_SASL_MECHANISM is KafkaSaslMechanismEnum.PLAIN
        ):
            violations.append(
                "KAFKA_SECURITY_PROTOCOL: SASL_PLAINTEXT with the PLAIN "
                "mechanism sends the password unencrypted; use SASL_SSL"
            )
        if (
            protocol in _KAFKA_SASL_PROTOCOLS
            and not self.KAFKA_SASL_PASSWORD.get_secret_value()
        ):
            violations.append(
                "KAFKA_SASL_PASSWORD: empty under a SASL security protocol"
            )
        return violations


class TaskIQSettings(BaseAppSettings):
    """TaskIQ broker / result backend configuration.

    Use this when the TaskIQ broker is **not** the same RabbitMQ /
    Redis instance covered by :class:`RabbitMQSettings` /
    :class:`RedisSettings`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        TASKIQ_BROKER_URL (str): URL of the TaskIQ broker (AMQP, Redis,
            in-memory). Default: ``"amqp://guest:guest@localhost:5672/"``.
        TASKIQ_RESULT_BACKEND_URL (str | None): Optional result backend URL;
            ``None`` keeps results in-memory. Default: ``None``.
        TASKIQ_STORE_RESULTS (bool): Whether task results are stored at
            all. Default: ``True``. ``False`` leaves TaskIQ's
            ``DummyResultBackend`` in place on both transports — the
            shape of a cron-only service, where no caller waits on a
            return value.
        TASKIQ_RESULT_TTL_SECONDS (int): Seconds a stored result
            survives. Default: ``86400`` (one day); ``0`` keeps results
            forever, which is what ``taskiq_redis`` does on its own.
        TASKIQ_WORKER_HEARTBEAT_FILE (str): File the worker rewrites each
            time it runs the heartbeat task; empty disables it.
            Default: ``""``.
        TASKIQ_SCHEDULER_HEARTBEAT_FILE (str): File the scheduler
            rewrites each time it sends the heartbeat task; empty
            disables it. Default: ``""``.
        TASKIQ_HEARTBEAT_SECONDS (int): Heartbeat period. Default: ``30``.
    """

    TASKIQ_BROKER_URL: str = Field(
        default="amqp://guest:guest@localhost:5672/",
        title="TaskIQ broker URL",
        description=("URL of the TaskIQ broker (AMQP, Redis, in-memory, etc.)."),
        examples=[
            "amqp://guest:guest@localhost:5672/",
            "redis://localhost:6379/2",
            "memory://",
        ],
    )
    TASKIQ_RESULT_BACKEND_URL: str | None = Field(
        default=None,
        title="TaskIQ result backend URL",
        description=(
            "Optional URL of the result backend; ``None`` keeps results "
            "in-memory (fine for fire-and-forget workloads)."
        ),
        examples=[None, "redis://localhost:6379/3"],
    )
    TASKIQ_STORE_RESULTS: bool = Field(
        default=True,
        title="Store task results",
        description=(
            "Whether task results are stored at all. ``False`` leaves "
            "TaskIQ's DummyResultBackend in place on both transports, "
            "which is what a cron-only service wants: no caller is "
            "waiting on a return value, so every stored result is cost "
            "with no reader."
        ),
        examples=[True, False],
    )
    TASKIQ_RESULT_TTL_SECONDS: int = Field(
        default=86_400,
        ge=0,
        title="Task result TTL (seconds)",
        description=(
            "How long a stored result survives. ``0`` keeps results "
            "forever, which is taskiq-redis' own default and leaves one "
            "permanent key per execution."
        ),
        examples=[86400, 3600, 0],
    )
    TASKIQ_WORKER_HEARTBEAT_FILE: str = Field(
        default="",
        title="Worker heartbeat file",
        description=(
            "File the worker rewrites with the current UTC time each time "
            "it runs the heartbeat task the scheduler sends every "
            "``TASKIQ_HEARTBEAT_SECONDS``. A container healthcheck reads it "
            "with ``python -m tempest_fastapi_sdk.tasks.heartbeat``. Empty "
            "turns the worker heartbeat off."
        ),
        examples=["", "/tmp/worker.heartbeat"],
    )
    TASKIQ_SCHEDULER_HEARTBEAT_FILE: str = Field(
        default="",
        title="Scheduler heartbeat file",
        description=(
            "File the scheduler rewrites each time it publishes the "
            "heartbeat task. Empty turns the scheduler heartbeat off; "
            "when both files are empty no heartbeat task is registered."
        ),
        examples=["", "/tmp/scheduler.heartbeat"],
    )
    TASKIQ_HEARTBEAT_SECONDS: int = Field(
        default=30,
        ge=1,
        title="Heartbeat period (seconds)",
        description=(
            "Seconds between two heartbeats. The healthcheck's ``--max-age`` "
            "should be about three times this value."
        ),
        examples=[30, 60],
    )

    def production_violations(self) -> list[str]:
        """Refuse an empty broker URL in production.

        :meth:`~tempest_fastapi_sdk.tasks.TaskQueue.from_settings` turns
        an empty ``TASKIQ_BROKER_URL`` into the in-memory broker, whose
        enqueue runs the task inside the web process instead of handing
        it to a worker.

        Returns:
            list[str]: The parent's entries plus one when
            ``TASKIQ_BROKER_URL`` is empty.
        """
        violations: list[str] = super().production_violations()
        if not self.TASKIQ_BROKER_URL.strip():
            violations.append(
                "TASKIQ_BROKER_URL: empty, which selects the in-memory broker"
            )
        return violations


class AuthSettings(BaseAppSettings):
    """Configuration for the bundled signup / activation / reset flows.

    Consumed by :class:`tempest_fastapi_sdk.auth.UserAuthService`
    and :func:`tempest_fastapi_sdk.make_auth_router`. Each flag
    has a sensible production default; flip ``AUTH_AUTO_ACTIVATE``
    or ``AUTH_RETURN_TOKEN_IN_RESPONSE`` only in dev / CI.

    Without :class:`EnvironmentSettings` composed, the service reads the
    ``ENV`` environment variable to decide whether a link may travel in
    the response body, and treats an unset ``ENV`` as production.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        AUTH_SIGNUP_ENABLED (bool): Kill-switch mounting
            ``POST /auth/signup``. Default: ``True``.
        AUTH_AUTO_ACTIVATE (bool): Mark users active on signup, skipping the
            activation email. Default: ``False``.
        AUTH_RETURN_TOKEN_IN_RESPONSE (bool): Include the activation / reset
            link in the JSON response. Default: ``False``.
        AUTH_ACTIVATION_TTL_SECONDS (int): How long an activation token stays
            valid. Default: ``604800``.
        AUTH_PASSWORD_RESET_TTL_SECONDS (int): How long a password-reset
            token stays valid. Default: ``3600``.
        AUTH_ACTIVATION_URL_TEMPLATE (str): Front-end activation URL;
            ``{token}`` is substituted.
            Default: ``"http://localhost:3000/activate?token={token}"``.
        AUTH_PASSWORD_RESET_URL_TEMPLATE (str): Front-end reset URL;
            ``{token}`` is substituted.
            Default: ``"http://localhost:3000/reset-password?token={token}"``.
        AUTH_ACTIVATION_TEMPLATE (str): Jinja2 activation email template
            filename. Default: ``"activation.html"``.
        AUTH_PASSWORD_RESET_TEMPLATE (str): Jinja2 password-reset email
            template filename. Default: ``"password_reset.html"``.
        AUTH_EMAIL_BRAND_NAME (str): Name in the header of the bundled
            emails. Empty (default) leaves the header out.
        AUTH_EMAIL_BRAND_COLOR (str): Hex color of the email button and
            accents. Default: ``"#2563eb"``.
        AUTH_EMAIL_BRAND_LOGO_URL (str): Absolute ``http(s)`` URL of a logo
            shown in the email header instead of the name. Empty
            (default) shows the name.
        AUTH_EMAIL_FOOTER_TEXT (str): Extra line in the email footer
            (company, address). Empty by default.
        AUTH_PASSWORD_MIN_LENGTH (int): Minimum accepted password length.
            Default: ``8``.
        AUTH_PASSWORD_MAX_BYTES (int): Maximum accepted password length in
            UTF-8 bytes. Default: ``72`` (the bcrypt limit).
        AUTH_PASSWORD_REQUIRE_COMPLEXITY (bool): Require character-class
            complexity (and >= 8 length). Default: ``False``.
        AUTH_BACKEND_LINKS (bool): Mount backend-rendered activation/reset
            HTML pages. Default: ``False``.
        AUTH_LOGIN_URL (str | None): Login URL shown on backend success
            pages; ``None`` hides the button. Default: ``None``.
        AUTH_ACTIVATION_SUCCESS_TEMPLATE (str): Backend activation success
            page template. Default: ``"activation_success.html"``.
        AUTH_ACTIVATION_ERROR_TEMPLATE (str): Backend activation error page
            template. Default: ``"activation_error.html"``.
        AUTH_PASSWORD_RESET_FORM_TEMPLATE (str): Backend reset form page
            template. Default: ``"password_reset_form.html"``.
        AUTH_PASSWORD_RESET_SUCCESS_TEMPLATE (str): Backend reset success
            page template. Default: ``"password_reset_success.html"``.
        AUTH_PASSWORD_RESET_ERROR_TEMPLATE (str): Backend reset error page
            template. Default: ``"password_reset_error.html"``.
        AUTH_PAGES_PREFIX (str): Mount prefix of
            ``make_auth_pages_router``. Default: ``""`` (site root).
        AUTH_PAGES_LOGIN_REDIRECT (str): Path the pages redirect to after a
            login without ``next``. Default: ``"/"``.
        AUTH_PAGES_LOGOUT_REDIRECT (str | None): Path after logout; ``None``
            goes to the login page. Default: ``None``.
        AUTH_LOGIN_PAGE_TEMPLATE (str): Login page template.
            Default: ``"login.html"``.
        AUTH_LOGIN_MFA_PAGE_TEMPLATE (str): Second-factor page template.
            Default: ``"login_mfa.html"``.
        AUTH_SIGNUP_PAGE_TEMPLATE (str): Signup page template.
            Default: ``"signup.html"``.
        AUTH_SIGNUP_DONE_TEMPLATE (str): "Check your e-mail" page template.
            Default: ``"signup_done.html"``.
        AUTH_ACTIVATION_REQUEST_PAGE_TEMPLATE (str): Resend-activation page
            template. Default: ``"activation_request.html"``.
        AUTH_ACTIVATION_REQUEST_DONE_TEMPLATE (str): Resend-activation
            confirmation template. Default: ``"activation_request_done.html"``.
        AUTH_MFA_ENABLED (bool): Kill-switch enabling the MFA endpoints and
            TOTP login flow. Default: ``False``.
        AUTH_MFA_ISSUER (str): Issuer label shown in the Authenticator app.
            Default: ``"Tempest"``.
        AUTH_MFA_RECOVERY_CODES_COUNT (int): Number of single-use recovery
            codes generated at enrollment. Default: ``10``.
        AUTH_MFA_TOKEN_TTL_SECONDS (int): Lifetime of the intermediate MFA
            login token. Default: ``300``.
        AUTH_MFA_VERIFY_WINDOW (int): TOTP clock-drift tolerance in 30s
            steps. Default: ``1``.
        AUTH_WEBAUTHN_ENABLED (bool): Kill-switch enabling the WebAuthn /
            passkey endpoints. Default: ``False``.
        AUTH_WEBAUTHN_RP_ID (str): Domain the credential is bound to.
            Default: ``""``.
        AUTH_WEBAUTHN_RP_NAME (str): Product name shown by the browser.
            Default: ``"Tempest"``.
        AUTH_WEBAUTHN_ALLOWED_ORIGINS (list[str]): Exact origins allowed
            to complete a ceremony. Default: ``[]`` (the ``fido2`` rule).
        AUTH_WEBAUTHN_USER_VERIFICATION (str): Whether the authenticator
            must verify the user. Default: ``"preferred"``.
        AUTH_WEBAUTHN_RESIDENT_KEY (str): Whether the credential must be
            discoverable. Default: ``"preferred"``.
        AUTH_WEBAUTHN_CHALLENGE_TTL_SECONDS (int): Lifetime of the
            between-request ceremony state. Default: ``300``.
        AUTH_SINGLE_ACTIVE_TOKEN (bool): Issuing an account token spends
            the user's other unused tokens of the same purpose, so only
            the newest link works. Default: ``True``.
        AUTH_OAUTH_ENABLED (bool): Kill-switch enabling the social-login
            (``/auth/oauth/*``) endpoints. Default: ``False``.
        AUTH_OAUTH_STATE_COOKIE_NAME (str): Cookie carrying the CSRF
            state between the redirect and the callback.
            Default: ``"oauth_state"``.
        AUTH_OAUTH_STATE_TTL_SECONDS (int): Lifetime of that state.
            Default: ``600``.
        AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL (bool): Attach a new provider
            identity to an existing account when the provider states the
            email is verified. Default: ``False``.
        AUTH_OAUTH_ALLOW_ACCOUNT_CREATION (bool | None): Whether the
            callback may create a user row. Default: ``None``
            (inherits ``AUTH_SIGNUP_ENABLED``).
        AUTH_REVEAL_INACTIVE_ACCOUNT (bool): Answer the right password on
            a deactivated account with ``403`` ``ACCOUNT_INACTIVE`` instead
            of the wrong-password ``401``. Default: ``False``.
        AUTH_SEND_EMAILS_IN_BACKGROUND (bool): Send the auth e-mails from
            the request's ``BackgroundTasks`` instead of inline.
            Default: ``False``.
        AUTH_DEFAULT_LOCALE (str): Last-resort language of the bundled
            e-mails and pages (``pt-BR`` or ``en-US``). Default: ``"pt-BR"``.
        AUTH_STAMP_LOCALE_IN_LINK (bool): Stamp the resolved locale onto
            the e-mailed links. Default: ``True``.
        AUTH_EMAIL_CHANGE_TTL_SECONDS (int): How long an e-mail change
            token stays valid. Default: ``3600``.
        AUTH_EMAIL_VERIFICATION_TTL_SECONDS (int): How long an e-mail
            verification token stays valid. Default: ``86400``.
        AUTH_EMAIL_CHANGE_URL_TEMPLATE (str): Front-end e-mail change
            confirmation URL; ``{token}`` is substituted.
            Default: ``"http://localhost:3000/confirm-email?token={token}"``.
        AUTH_EMAIL_VERIFICATION_URL_TEMPLATE (str): Front-end e-mail
            verification URL; ``{token}`` is substituted.
            Default: ``"http://localhost:3000/verify-email?token={token}"``.
        AUTH_EMAIL_CHANGE_TEMPLATE (str): E-mail change confirmation
            e-mail template. Default: ``"email_change.html"``.
        AUTH_EMAIL_VERIFICATION_TEMPLATE (str): E-mail verification
            e-mail template. Default: ``"email_verification.html"``.
        AUTH_EMAIL_CHANGED_NOTICE_TEMPLATE (str): Security notice sent to
            the old address. Default: ``"email_changed_notice.html"``.
        AUTH_EMAIL_CHANGE_NOTIFY_OLD (bool): Send that notice after a
            confirmed change. Default: ``True``.
        AUTH_EMAIL_RECOVERY_ENABLED (bool): Mount the unauthenticated
            ``POST /auth/email-recovery/request``. Default: ``False``.
        AUTH_EMAIL_CHANGE_SUCCESS_TEMPLATE (str): Backend e-mail change
            success page. Default: ``"email_change_success.html"``.
        AUTH_EMAIL_CHANGE_ERROR_TEMPLATE (str): Backend e-mail change
            error page. Default: ``"email_change_error.html"``.
        AUTH_EMAIL_VERIFICATION_SUCCESS_TEMPLATE (str): Backend e-mail
            verification success page.
            Default: ``"email_verification_success.html"``.
        AUTH_EMAIL_VERIFICATION_ERROR_TEMPLATE (str): Backend e-mail
            verification error page.
            Default: ``"email_verification_error.html"``.
        AUTH_TOKEN_DELIVERY (str): How the token pair is delivered
            (``bearer``, ``cookie`` or ``both``). Default: ``"bearer"``.
        AUTH_COOKIE_SECURE (bool): ``Secure`` flag on the auth cookies.
            Default: ``True``.
        AUTH_COOKIE_SAMESITE (str): ``SameSite`` policy of the auth
            cookies (``lax``/``strict``/``none``). Default: ``"lax"``.
        AUTH_COOKIE_DOMAIN (str | None): Explicit cookie ``Domain``;
            ``None`` binds to the issuing host. Default: ``None``.
        AUTH_ACCESS_COOKIE_NAME (str): Cookie carrying the access token.
            Default: ``"access_token"``.
        AUTH_REFRESH_COOKIE_NAME (str): Cookie carrying the refresh token.
            Default: ``"refresh_token"``.
    """

    AUTH_SIGNUP_ENABLED: bool = Field(
        default=True,
        title="Self-service signup kill-switch",
        description=(
            "When ``False``, ``make_auth_router`` does not mount "
            "``POST /auth/signup`` — the route is absent from the "
            "application and from the OpenAPI schema, so a closed "
            "system where accounts are created by an administrator "
            "does not expose a public registration door. Activation, "
            "password reset and every other endpoint are unaffected: "
            "an admin-created account still completes activation "
            "through ``/auth/activate/{token}``. The "
            "``allow_signup`` argument of ``make_auth_router`` "
            "overrides this per router."
        ),
        examples=[True, False],
    )
    AUTH_AUTO_ACTIVATE: bool = Field(
        default=False,
        title="Auto-activate on signup",
        description=(
            "When ``True``, signup immediately marks the user "
            "active and skips the activation email entirely. "
            "Useful for dev environments where users don't have "
            "real inboxes. Development only: ``ENV=production`` "
            "refuses to build with it on."
        ),
        examples=[False, True],
    )
    AUTH_REVEAL_INACTIVE_ACCOUNT: bool = Field(
        default=False,
        title="Reveal a deactivated account to its owner",
        description=(
            "When ``False`` (default), login on a deactivated account "
            "answers the same ``401`` as a wrong password, so the response "
            "does not reveal which emails have an account. When ``True``, "
            "the **right** password on a deactivated account answers "
            "``403`` ``ACCOUNT_INACTIVE`` instead; a wrong password is "
            "still the generic ``401``. Every branch pays one bcrypt "
            "verification either way."
        ),
        examples=[False, True],
    )
    AUTH_RETURN_TOKEN_IN_RESPONSE: bool = Field(
        default=False,
        title="Return token in HTTP response",
        description=(
            "When ``True``, signup / password-reset endpoints "
            "include the activation / reset link in the JSON "
            "response body instead of (or in addition to) "
            "sending the email. Useful when the SMTP host is "
            "MailHog and you don't want to round-trip through "
            "the inbox UI. Development only: ``ENV=production`` "
            "refuses to build with it on."
        ),
        examples=[False, True],
    )
    AUTH_SEND_EMAILS_IN_BACKGROUND: bool = Field(
        default=False,
        title="Send auth emails after the response",
        description=(
            "When ``True``, the emails the auth routes send (activation, "
            "password reset, email change and verification) go to the "
            "request's ``BackgroundTasks``: the response does not wait "
            "for SMTP, its time no longer reveals whether an email was "
            "sent, and an SMTP failure is logged instead of answering "
            "``503 EMAIL_UNAVAILABLE``. ``False`` (default) awaits the "
            "send inside the request, as before."
        ),
        examples=[False, True],
    )
    AUTH_ACTIVATION_TTL_SECONDS: int = Field(
        default=86_400 * 7,
        ge=60,
        title="Activation-token TTL (seconds)",
        description=(
            "How long an activation token stays valid after "
            "issuance. Defaults to 7 days."
        ),
        examples=[3600, 86_400, 86_400 * 7],
    )
    AUTH_PASSWORD_RESET_TTL_SECONDS: int = Field(
        default=3_600,
        ge=60,
        title="Password-reset token TTL (seconds)",
        description=(
            "How long a password-reset token stays valid. "
            "Defaults to 1 hour — shorter is safer; longer hurts "
            "UX."
        ),
        examples=[900, 3_600, 7_200],
    )
    AUTH_ACTIVATION_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/activate?token={token}",
        title="Activation URL template",
        description=(
            "Front-end URL where the user is redirected to "
            "complete activation. The literal ``{token}`` is "
            "replaced with the issued token."
        ),
        examples=[
            "http://localhost:3000/activate?token={token}",
            "https://app.example.com/activate/{token}",
        ],
    )
    AUTH_PASSWORD_RESET_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/reset-password?token={token}",
        title="Password-reset URL template",
        description=(
            "Front-end URL where the user completes the reset "
            "flow. ``{token}`` is replaced with the issued "
            "token."
        ),
        examples=[
            "http://localhost:3000/reset-password?token={token}",
            "https://app.example.com/reset?token={token}",
        ],
    )
    AUTH_EMAIL_BRAND_NAME: str = Field(
        default="",
        title="Email brand name",
        description=(
            "Name shown in the header of the bundled auth emails. Empty "
            "(default) leaves the header out."
        ),
        examples=["", "Acme"],
    )
    AUTH_EMAIL_BRAND_COLOR: str = Field(
        default="#2563eb",
        title="Email brand color",
        description=(
            "Hex color (``#rgb`` / ``#rrggbb``) of the button and accents "
            "of the bundled auth emails. The button text turns dark on a "
            "light color on its own."
        ),
        examples=["#2563eb", "#7c3aed"],
    )
    AUTH_EMAIL_BRAND_LOGO_URL: str = Field(
        default="",
        title="Email brand logo URL",
        description=(
            "Absolute ``http(s)`` URL of the logo shown in the email header "
            "instead of the name. An email client cannot reach a relative "
            "path. Empty (default) shows the name."
        ),
        examples=["", "https://acme.com/logo.png"],
    )
    AUTH_EMAIL_FOOTER_TEXT: str = Field(
        default="",
        title="Email footer text",
        description=(
            "Extra line in the footer of the bundled auth emails "
            "(company name, address). Empty by default."
        ),
        examples=["", "Acme Ltda · São Paulo, SP"],
    )
    AUTH_ACTIVATION_TEMPLATE: str = Field(
        default="activation.html",
        title="Activation email template name",
        description=(
            "Jinja2 template filename rendered by "
            "``EmailUtils.render_template``. Resolved against "
            "the ``template_dir`` configured on ``EmailUtils``; "
            "the SDK ships a default ``activation.html`` you can "
            "shadow by placing one with the same name in your "
            "project's template directory."
        ),
        examples=["activation.html", "auth/welcome.html"],
    )
    AUTH_PASSWORD_RESET_TEMPLATE: str = Field(
        default="password_reset.html",
        title="Password-reset email template name",
        description=(
            "Jinja2 template filename rendered by "
            "``EmailUtils.render_template``. Same resolution "
            "rules as ``AUTH_ACTIVATION_TEMPLATE``."
        ),
        examples=["password_reset.html"],
    )
    AUTH_PASSWORD_MIN_LENGTH: int = Field(
        default=8,
        ge=1,
        title="Minimum password length (chars)",
        description=(
            "Signup + reset reject passwords shorter than this. "
            "Fully configurable — the default of 8 is the minimum "
            "OWASP and NIST SP 800-63B accept for a password chosen by "
            "the user; raise it (12 or more) for accounts worth more, "
            "since length is the biggest brute-force deterrent. Any value "
            "from 1 up is accepted. This floor is the single source of "
            "truth: the request schemas do NOT impose their own length "
            "bound, so lowering it (e.g. to 4) takes effect on the "
            "router path too."
        ),
        examples=[4, 8, 12, 16],
    )
    AUTH_PASSWORD_MAX_BYTES: int = Field(
        default=72,
        ge=1,
        title="Maximum password length (UTF-8 bytes)",
        description=(
            "Signup + reset + change reject passwords longer than this, "
            "measured in **bytes** rather than characters because that is "
            "what the hash sees. The default of 72 is bcrypt's hard limit: "
            "``bcrypt.hashpw`` raises ``ValueError`` past it, which without "
            "this check surfaced as an HTTP 500 instead of a validation "
            "error. Note that 72 bytes is fewer than 72 characters for "
            "non-ASCII input — an emoji costs 4 bytes, an accented Latin "
            "letter 2. Raise it only if you swap the hasher for one without "
            "the limit."
        ),
        examples=[72, 128],
    )
    AUTH_PASSWORD_REQUIRE_COMPLEXITY: bool = Field(
        default=False,
        title="Require password character complexity",
        description=(
            "When ``False`` (default), any password meeting "
            "``AUTH_PASSWORD_MIN_LENGTH`` is accepted. When ``True``, "
            "signup + reset additionally require at least one lowercase "
            "letter, one uppercase letter, one digit, and one special "
            "character (any non-alphanumeric), AND the effective length "
            "floor is raised to at least 8 — a configured "
            "``AUTH_PASSWORD_MIN_LENGTH`` below 8 is ignored while this "
            "flag is on."
        ),
        examples=[False, True],
    )
    AUTH_BACKEND_LINKS: bool = Field(
        default=False,
        title="Backend-controlled activation/reset pages",
        description=(
            "When ``True``, ``make_auth_router`` mounts three extra "
            "endpoints — ``GET /auth/activate/{token}``, "
            "``GET /auth/password-reset/{token}`` and "
            "``POST /auth/password-reset/{token}`` (form-encoded) — "
            "that render HTML success/error pages directly from the "
            "backend. The email link points at the BACKEND, not the "
            "frontend, so the project does not need a SPA route to "
            "process tokens. Set ``AUTH_ACTIVATION_URL_TEMPLATE`` "
            "and ``AUTH_PASSWORD_RESET_URL_TEMPLATE`` to your "
            "backend's public URL when this is on."
        ),
        examples=[False, True],
    )
    AUTH_LOGIN_URL: str | None = Field(
        default=None,
        title="Login page URL (rendered in backend success pages)",
        description=(
            "When ``AUTH_BACKEND_LINKS=True``, the bundled HTML "
            "success pages render a 'go to login' button pointing "
            "at this URL. ``None`` hides the button — the user is "
            "told the action succeeded but no link is offered."
        ),
        examples=[None, "https://app.example.com/login"],
    )
    AUTH_DEFAULT_LOCALE: str = Field(
        default="pt-BR",
        title="Default language for bundled auth emails and pages",
        description=(
            "Language of the SDK-bundled activation / password-reset "
            "**emails** and the backend HTML **pages** when no other "
            "signal is available. Supported values: ``pt-BR`` (default) "
            "and ``en-US``. The value is normalized case-insensitively, "
            "so ``PT-BR``, ``pt_br`` and ``ptbr`` all resolve to "
            "``pt-BR``. This is the **last** resort: pages first "
            "honour the ``?lang=`` on the emailed link, then the user's "
            "stored ``locale``, then the browser's ``Accept-Language`` "
            "header; emails honour the stored ``locale`` (there is no "
            "link yet when the email is built)."
        ),
        examples=["pt-BR", "en-US"],
    )
    AUTH_STAMP_LOCALE_IN_LINK: bool = Field(
        default=True,
        title="Append ?lang= to the links inside bundled auth emails",
        description=(
            "Stamps the resolved locale onto the activation / password "
            "reset / email-change / verification link, so the page the "
            "link opens renders in the language of the email that "
            "carried it — the only signal available for an account that "
            "was just created and has no stored ``locale`` yet. Turn it "
            "off when the URL template points at a front-end route that "
            "rejects unknown query parameters; the language then falls "
            "back to ``Accept-Language``, which is what produced the "
            "bilingual flow this setting exists to fix."
        ),
        examples=[True, False],
    )

    def production_violations(self) -> list[str]:
        """Refuse e-mailed links that a real user could not open.

        Every field in :data:`AUTH_EMAIL_LINK_FIELDS` is checked with
        :func:`email_link_violation`: the host must be reachable from
        outside (not ``localhost``, loopback, ``0.0.0.0`` or a reserved
        name) and the scheme must be ``https``. The defaults
        (``http://localhost:3000/...``) fail both.

        Skipped when the e-mail integration cannot send — ``EMAIL_ENABLED``
        off on a composed :class:`EmailSettings` — because the link then
        never leaves the process. Without ``EmailSettings`` composed the
        attribute is absent and the check applies.

        ``AUTH_RETURN_TOKEN_IN_RESPONSE`` is refused regardless of
        ``EMAIL_ENABLED``: it hands the activation, reset, e-mail change
        and recovery links to whoever sent the request.
        ``AUTH_AUTO_ACTIVATE`` is refused the same way: it activates
        every signup without proof that the address belongs to whoever
        signed up.

        Returns:
            list[str]: The parent's entries, one for
            ``AUTH_AUTO_ACTIVATE`` and one for
            ``AUTH_RETURN_TOKEN_IN_RESPONSE`` when each is on, plus at most
            one per template.
        """
        violations: list[str] = super().production_violations()
        if self.AUTH_AUTO_ACTIVATE:
            violations.append(
                "AUTH_AUTO_ACTIVATE: activates every signup without proof "
                "that the e-mail address belongs to whoever signed up"
            )
        if self.AUTH_RETURN_TOKEN_IN_RESPONSE:
            violations.append(
                "AUTH_RETURN_TOKEN_IN_RESPONSE: hands the e-mailed links to "
                "the anonymous caller instead of the mailbox"
            )
        if getattr(self, "EMAIL_ENABLED", True) is False:
            return violations
        for field in AUTH_EMAIL_LINK_FIELDS:
            entry = email_link_violation(field, getattr(self, field))
            if entry is not None:
                violations.append(entry)
        return violations

    @field_validator("AUTH_EMAIL_BRAND_COLOR")
    @classmethod
    def _check_brand_color(cls, value: str) -> str:
        """Refuse a brand color that is not a hex color.

        The value lands inside the emails' ``style`` attributes, so only
        ``#rgb`` / ``#rrggbb`` is accepted.

        Args:
            value (str): The configured color.

        Returns:
            str: The color, stripped.

        Raises:
            ValueError: When it is not ``#rgb`` / ``#rrggbb``.
        """
        from tempest_fastapi_sdk.utils.color import HEX_COLOR_PATTERN

        color = value.strip()
        if not HEX_COLOR_PATTERN.fullmatch(color):
            raise ValueError(
                f"AUTH_EMAIL_BRAND_COLOR must be #rgb or #rrggbb, got {value!r}"
            )
        return color

    @field_validator("AUTH_EMAIL_BRAND_LOGO_URL")
    @classmethod
    def _check_brand_logo_url(cls, value: str) -> str:
        """Refuse a logo URL an email client cannot load.

        Args:
            value (str): The configured URL.

        Returns:
            str: The URL, stripped; empty stays empty.

        Raises:
            ValueError: When it is set and not an absolute ``http(s)`` URL.
        """
        url = value.strip()
        if url and not url.startswith(("https://", "http://")):
            raise ValueError(
                "AUTH_EMAIL_BRAND_LOGO_URL must be an absolute http(s) URL, "
                f"got {value!r}"
            )
        return url

    @field_validator("AUTH_DEFAULT_LOCALE")
    @classmethod
    def _normalize_default_locale(cls, value: str) -> str:
        """Coerce ``AUTH_DEFAULT_LOCALE`` into a canonical supported tag.

        Args:
            value (str): The raw configured value.

        Returns:
            str: One of the supported locales (``"pt-BR"`` / ``"en-US"``).
        """
        from tempest_fastapi_sdk.auth.locale import normalize_locale

        return normalize_locale(value)

    AUTH_ACTIVATION_SUCCESS_TEMPLATE: str = Field(
        default="activation_success.html",
        title="Backend activation success page template",
        description=(
            "Jinja2 template rendered by "
            "``GET /auth/activate/{token}`` on success. Resolved "
            "against the ``template_dir`` passed to "
            "``make_auth_router`` (per-locale folder first), then the "
            "SDK's bundled copy; ship a file of the same name to "
            "shadow it."
        ),
        examples=["activation_success.html"],
    )
    AUTH_ACTIVATION_ERROR_TEMPLATE: str = Field(
        default="activation_error.html",
        title="Backend activation error page template",
        description=(
            "Jinja2 template rendered when the activation token is "
            "expired, already used, or unknown. Same resolution "
            "rules as ``AUTH_ACTIVATION_SUCCESS_TEMPLATE``."
        ),
        examples=["activation_error.html"],
    )
    AUTH_PASSWORD_RESET_FORM_TEMPLATE: str = Field(
        default="password_reset_form.html",
        title="Backend password-reset form template",
        description=(
            "Jinja2 template rendered by "
            "``GET /auth/password-reset/{token}`` — the HTML form "
            "where the user types the new password."
        ),
        examples=["password_reset_form.html"],
    )
    AUTH_PASSWORD_RESET_SUCCESS_TEMPLATE: str = Field(
        default="password_reset_success.html",
        title="Backend password-reset success page template",
        description=(
            "Jinja2 template rendered after a successful "
            "``POST /auth/password-reset/{token}``."
        ),
        examples=["password_reset_success.html"],
    )
    AUTH_PASSWORD_RESET_ERROR_TEMPLATE: str = Field(
        default="password_reset_error.html",
        title="Backend password-reset error page template",
        description=(
            "Jinja2 template rendered when the reset token is "
            "expired, already used, or unknown."
        ),
        examples=["password_reset_error.html"],
    )
    AUTH_PAGES_PREFIX: str = Field(
        default="",
        title="Mount prefix of the server-side auth pages",
        description=(
            "Where ``make_auth_pages_router`` mounts ``/login``, "
            "``/signup``, ``/activate/{token}``, ``/logout`` and the rest. "
            "Empty (the default) mounts them at the site root. It must "
            "not be the JSON router's prefix (``/auth`` by default): both "
            "would answer ``POST {prefix}/login``. An empty string or a "
            "path starting with ``/`` and not ending with one."
        ),
        examples=["", "/account"],
    )
    AUTH_PAGES_LOGIN_REDIRECT: str = Field(
        default="/",
        title="Where the pages send the browser after signing in",
        description=(
            "Used when the login form carries no ``next``. Must be a "
            "path on this site (``/dashboard``); an absolute URL or a "
            "``//host`` path is refused at boot, so the redirect can "
            "never leave the site."
        ),
        examples=["/", "/dashboard"],
    )
    AUTH_PAGES_LOGOUT_REDIRECT: str | None = Field(
        default=None,
        title="Where the pages send the browser after signing out",
        description=(
            "A path on this site. ``None`` (the default) goes back to the login page."
        ),
        examples=[None, "/"],
    )
    AUTH_LOGIN_PAGE_TEMPLATE: str = Field(
        default="login.html",
        title="Server-side login page template",
        description=(
            "Rendered by ``GET {AUTH_PAGES_PREFIX}/login`` and by every "
            "refused submit. Resolved like the other auth pages: the "
            "router's ``template_dir`` (per-locale folder first), then "
            "the bundled copy."
        ),
        examples=["login.html"],
    )
    AUTH_LOGIN_MFA_PAGE_TEMPLATE: str = Field(
        default="login_mfa.html",
        title="Server-side second-factor page template",
        description=(
            "Rendered by ``GET {AUTH_PAGES_PREFIX}/login/mfa``: the TOTP "
            "or recovery-code step of an account with MFA enrolled."
        ),
        examples=["login_mfa.html"],
    )
    AUTH_SIGNUP_PAGE_TEMPLATE: str = Field(
        default="signup.html",
        title="Server-side signup page template",
        description=(
            "Rendered by ``GET {AUTH_PAGES_PREFIX}/signup``; the fields "
            "come from the router's ``signup_schema``."
        ),
        examples=["signup.html"],
    )
    AUTH_SIGNUP_DONE_TEMPLATE: str = Field(
        default="signup_done.html",
        title="Server-side 'check your e-mail' page template",
        description=(
            "Rendered after a signup that waits for activation. A signup "
            "with ``AUTH_AUTO_ACTIVATE`` opens the session instead."
        ),
        examples=["signup_done.html"],
    )
    AUTH_ACTIVATION_REQUEST_PAGE_TEMPLATE: str = Field(
        default="activation_request.html",
        title="Server-side 'resend the activation link' page template",
        description="Rendered by ``GET {AUTH_PAGES_PREFIX}/activation/request``.",
        examples=["activation_request.html"],
    )
    AUTH_ACTIVATION_REQUEST_DONE_TEMPLATE: str = Field(
        default="activation_request_done.html",
        title="Server-side 'link sent if the account exists' page template",
        description=(
            "Rendered after every resend request, with or without an "
            "account behind the e-mail, so the page does not tell them "
            "apart."
        ),
        examples=["activation_request_done.html"],
    )

    @field_validator("AUTH_PAGES_PREFIX")
    @classmethod
    def _check_pages_prefix(cls, value: str) -> str:
        """Refuse a prefix that would not compose into a path.

        Args:
            value (str): The configured prefix.

        Returns:
            str: The prefix, unchanged.

        Raises:
            ValueError: When it is neither empty nor ``/segment``.
        """
        if value and (not value.startswith("/") or value.endswith("/")):
            raise ValueError(
                "AUTH_PAGES_PREFIX must be empty or start with '/' and not "
                f"end with one, got {value!r}"
            )
        return value

    @field_validator("AUTH_PAGES_LOGIN_REDIRECT", "AUTH_PAGES_LOGOUT_REDIRECT")
    @classmethod
    def _check_pages_redirect(cls, value: str | None) -> str | None:
        """Refuse a redirect target that can leave the site.

        Args:
            value (str | None): The configured target.

        Returns:
            str | None: The target, unchanged.

        Raises:
            ValueError: When it is not a path on this site.
        """
        from tempest_fastapi_sdk.auth.form_csrf import is_local_path

        if value is not None and not is_local_path(value):
            raise ValueError(
                "auth page redirects must be a path on this site, such as "
                f"'/dashboard', got {value!r}"
            )
        return value

    AUTH_EMAIL_CHANGE_TTL_SECONDS: int = Field(
        default=3_600,
        ge=60,
        title="Email-change token TTL (seconds)",
        description=(
            "How long a pending email-change confirmation token stays "
            "valid. Defaults to 1 hour — the confirmation link is sent "
            "to the NEW address and this bounds the window an attacker "
            "who intercepts it could act in."
        ),
        examples=[900, 3_600, 7_200],
    )
    AUTH_EMAIL_VERIFICATION_TTL_SECONDS: int = Field(
        default=86_400,
        ge=60,
        title="Email-verification token TTL (seconds)",
        description=(
            "How long a re-verification token for the user's CURRENT "
            "email stays valid. Defaults to 1 day."
        ),
        examples=[3_600, 86_400],
    )
    AUTH_EMAIL_CHANGE_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/confirm-email?token={token}",
        title="Email-change confirmation URL template",
        description=(
            "Front-end URL where the user confirms a pending email "
            "change. ``{token}`` is replaced with the issued token. "
            "Point it at the backend when ``AUTH_BACKEND_LINKS=True``."
        ),
        examples=[
            "http://localhost:3000/confirm-email?token={token}",
            "https://app.example.com/confirm-email/{token}",
        ],
    )
    AUTH_EMAIL_VERIFICATION_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/verify-email?token={token}",
        title="Email re-verification URL template",
        description=(
            "Front-end URL where the user confirms their current email. "
            "``{token}`` is replaced with the issued token."
        ),
        examples=[
            "http://localhost:3000/verify-email?token={token}",
            "https://app.example.com/verify-email/{token}",
        ],
    )
    AUTH_EMAIL_CHANGE_TEMPLATE: str = Field(
        default="email_change.html",
        title="Email-change confirmation email template name",
        description=(
            "Jinja2 template rendered for the confirmation email sent to "
            "the NEW address. Same resolution rules as "
            "``AUTH_ACTIVATION_TEMPLATE``."
        ),
        examples=["email_change.html"],
    )
    AUTH_EMAIL_VERIFICATION_TEMPLATE: str = Field(
        default="email_verification.html",
        title="Email re-verification email template name",
        description=(
            "Jinja2 template rendered for the re-verification email sent "
            "to the user's current address."
        ),
        examples=["email_verification.html"],
    )
    AUTH_EMAIL_CHANGED_NOTICE_TEMPLATE: str = Field(
        default="email_changed_notice.html",
        title="Email-changed security notice template name",
        description=(
            "Jinja2 template rendered for the security alert sent to the "
            "user's OLD address after an email change is confirmed. Sent "
            "only when ``AUTH_EMAIL_CHANGE_NOTIFY_OLD=True``."
        ),
        examples=["email_changed_notice.html"],
    )
    AUTH_EMAIL_CHANGE_NOTIFY_OLD: bool = Field(
        default=True,
        title="Notify the old email on a confirmed change",
        description=(
            "When ``True`` (default), a security alert is sent to the "
            "PREVIOUS email address once an email change is confirmed — "
            "the pattern banks and Google use so a hijacked account "
            "still surfaces the change to the rightful owner. Set "
            "``False`` to skip it."
        ),
        examples=[True, False],
    )
    AUTH_EMAIL_RECOVERY_ENABLED: bool = Field(
        default=False,
        title="Enable the email-recovery endpoint",
        description=(
            "When ``True``, ``make_auth_router`` mounts "
            "``POST /auth/email-recovery/request`` — an UNAUTHENTICATED "
            "endpoint that lets a user who lost access to their mailbox "
            "move to a new email by proving identity with their password "
            "(and a valid MFA code when TOTP is enrolled). Off by default "
            "because it is security-sensitive: enable it deliberately, and "
            "always with ``AUTH_EMAIL_CHANGE_NOTIFY_OLD=True`` so the old "
            "address is alerted."
        ),
        examples=[False, True],
    )
    AUTH_EMAIL_CHANGE_SUCCESS_TEMPLATE: str = Field(
        default="email_change_success.html",
        title="Backend email-change success page template",
        description=(
            "Jinja2 template rendered by ``GET /auth/email-change/{token}`` on success."
        ),
        examples=["email_change_success.html"],
    )
    AUTH_EMAIL_CHANGE_ERROR_TEMPLATE: str = Field(
        default="email_change_error.html",
        title="Backend email-change error page template",
        description=(
            "Jinja2 template rendered when the email-change token is "
            "expired, already used, unknown, or the target email was "
            "taken in the meantime."
        ),
        examples=["email_change_error.html"],
    )
    AUTH_EMAIL_VERIFICATION_SUCCESS_TEMPLATE: str = Field(
        default="email_verification_success.html",
        title="Backend email-verification success page template",
        description=(
            "Jinja2 template rendered by ``GET /auth/email-verify/{token}`` on success."
        ),
        examples=["email_verification_success.html"],
    )
    AUTH_EMAIL_VERIFICATION_ERROR_TEMPLATE: str = Field(
        default="email_verification_error.html",
        title="Backend email-verification error page template",
        description=(
            "Jinja2 template rendered when the verification token is "
            "expired, already used, or unknown."
        ),
        examples=["email_verification_error.html"],
    )
    AUTH_MFA_ENABLED: bool = Field(
        default=False,
        title="MFA endpoints kill-switch",
        description=(
            "When ``True``, ``make_auth_router`` mounts the four "
            "``POST /auth/mfa/*`` endpoints and the login flow "
            "issues an ``mfa_token`` for users with TOTP enabled. "
            "When ``False`` (default), MFA endpoints respond ``404`` "
            "and the login flow ignores any persisted TOTP secret — "
            "useful as a global kill-switch in case of "
            "Authenticator outage."
        ),
        examples=[False, True],
    )
    AUTH_MFA_ISSUER: str = Field(
        default="Tempest",
        title="MFA issuer label",
        description=(
            "Issuer shown next to the user's email inside the "
            "Authenticator app (Google Authenticator, 1Password, "
            "Authy, etc.). Use your product's user-facing name."
        ),
        examples=["Tempest", "Acme Inc.", "MyApp Production"],
    )
    AUTH_MFA_RECOVERY_CODES_COUNT: int = Field(
        default=10,
        ge=2,
        le=50,
        title="Recovery codes per enrollment",
        description=(
            "Number of single-use recovery codes generated when the "
            "user enrolls in MFA. Shown ONCE during enrollment; the "
            "SDK stores only the SHA-256 hash of each code."
        ),
        examples=[6, 10, 20],
    )
    AUTH_MFA_TOKEN_TTL_SECONDS: int = Field(
        default=300,
        ge=30,
        le=900,
        title="Intermediate MFA token TTL (seconds)",
        description=(
            "Lifetime of the short-lived JWT issued after step 1 of "
            "login (password OK) and consumed by step 2 (TOTP code). "
            "Defaults to 5 minutes — long enough for the user to "
            "open their Authenticator, short enough to neutralize "
            "interception."
        ),
        examples=[120, 300, 600],
    )
    AUTH_MFA_VERIFY_WINDOW: int = Field(
        default=1,
        ge=0,
        le=4,
        title="TOTP verification window (30s steps)",
        description=(
            "Tolerance in 30-second steps for clock drift between "
            "the user's device and the server. ``1`` (default) "
            "accepts previous + current + next step (90s window). "
            "Higher values weaken security; ``0`` is strict."
        ),
        examples=[0, 1, 2],
    )
    AUTH_WEBAUTHN_ENABLED: bool = Field(
        default=False,
        title="WebAuthn / passkey endpoints kill-switch",
        description=(
            "When ``True``, ``make_auth_router`` mounts the "
            "``/auth/webauthn/*`` endpoints. Requires a "
            "``WebAuthnService`` passed as ``webauthn=`` and the "
            "``[webauthn]`` extra. When ``False`` (default) the "
            "endpoints do not exist."
        ),
        examples=[False, True],
    )
    AUTH_WEBAUTHN_RP_ID: str = Field(
        default="",
        title="Relying-party ID (the credential's domain)",
        description=(
            "Domain the credential is bound to — the whole phishing "
            "resistance rests on it. Must be the site's origin domain "
            "or a registrable suffix of it (``example.com`` covers "
            "``app.example.com``; the reverse is invalid and the "
            "browser refuses the ceremony). Use ``localhost`` in "
            "development."
        ),
        examples=["example.com", "app.example.com", "localhost"],
    )
    AUTH_WEBAUTHN_RP_NAME: str = Field(
        default="Tempest",
        title="Relying-party display name",
        description=(
            "Product name shown by the browser and stored on the "
            "authenticator next to the credential."
        ),
        examples=["Tempest", "Acme Inc."],
    )
    AUTH_WEBAUTHN_ALLOWED_ORIGINS: list[str] = Field(
        default_factory=list,
        title="Origins accepted during a ceremony",
        description=(
            "Exact origins allowed to complete a ceremony. Empty "
            "(default) applies the ``fido2`` rule: ``https://`` plus "
            "the relying-party ID and its subdomains. Set it when the "
            "frontend runs somewhere that rule does not cover — a Vite "
            "dev server on ``http://localhost:5173``, for instance. "
            "Every entry here is a page allowed to spend the "
            "credential, so keep the list exact."
        ),
        examples=[[], ["https://app.example.com", "http://localhost:5173"]],
    )
    AUTH_WEBAUTHN_USER_VERIFICATION: Literal[
        "required",
        "preferred",
        "discouraged",
    ] = Field(
        default="preferred",
        title="User-verification requirement",
        description=(
            "Whether the authenticator must verify the *user* (PIN, "
            "biometric) and not merely their presence. ``required`` "
            "makes a passkey a genuine two-factor login on its own; "
            "``preferred`` (default) asks for it and accepts a key "
            "that cannot do it; ``discouraged`` skips the prompt."
        ),
        examples=["preferred", "required", "discouraged"],
    )
    AUTH_WEBAUTHN_RESIDENT_KEY: Literal[
        "required",
        "preferred",
        "discouraged",
    ] = Field(
        default="preferred",
        title="Resident (discoverable) credential requirement",
        description=(
            "Whether the authenticator must store the credential so it "
            "can be offered without the site naming an account — what "
            "makes usernameless login possible. ``required`` consumes "
            "one of a security key's limited credential slots; "
            "``preferred`` (default) asks for it without failing when "
            "the key cannot."
        ),
        examples=["preferred", "required", "discouraged"],
    )
    AUTH_WEBAUTHN_CHALLENGE_TTL_SECONDS: int = Field(
        default=300,
        ge=30,
        le=900,
        title="WebAuthn challenge TTL (seconds)",
        description=(
            "Lifetime of the server-side state between the *begin* and "
            "*complete* halves of a ceremony. Defaults to 5 minutes — "
            "long enough to find a security key, short enough that a "
            "captured challenge goes stale. The state is single-use "
            "regardless."
        ),
        examples=[120, 300, 600],
    )
    AUTH_SINGLE_ACTIVE_TOKEN: bool = Field(
        default=True,
        title="Only the newest link of each flow works",
        description=(
            "When ``True`` (default), issuing an account token spends "
            "every unused token of the **same purpose** the user still "
            "has, so only the most recent activation / password-reset / "
            "email-change link opens the account.\n\n"
            "This is the property that makes the victim's own correct "
            "reaction effective. An attacker requests a password reset "
            "for someone else; that person gets a recovery email they "
            "did not ask for, gets suspicious and resets the password "
            "themselves — and without this, the attacker's link stays "
            "valid until ``AUTH_PASSWORD_RESET_TTL_SECONDS``, so a "
            "token leaked through any side channel still resets the "
            "password after the incident looked handled.\n\n"
            "Set ``False`` only for a flow that deliberately keeps "
            "several links alive at once — and note that the SDK "
            "behaved this way before v0.274.0, so this is the flag that "
            "restores it."
        ),
        examples=[True, False],
    )
    AUTH_OAUTH_ENABLED: bool = Field(
        default=False,
        title="Social-login endpoints kill-switch",
        description=(
            "When ``True``, ``make_auth_router`` mounts the "
            "``/auth/oauth/*`` endpoints. Requires at least one "
            "configured client passed as ``oauth_clients=``, a "
            "``UserAuthService`` wired with an ``oauth_account_model``, "
            "and a user model carrying ``NameMixin``; each missing "
            "piece is refused at router construction. When ``False`` "
            "(default) the endpoints do not exist."
        ),
        examples=[False, True],
    )
    AUTH_OAUTH_STATE_COOKIE_NAME: str = Field(
        default="oauth_state",
        title="CSRF state cookie name",
        description=(
            "Cookie the login redirect writes and the callback compares "
            "against the ``state`` query parameter. The comparison is "
            "what makes a forged callback unusable, so the cookie is "
            "``HttpOnly`` and scoped to the auth prefix. It carries the "
            "provider key alongside the random value, so a state minted "
            "for one provider cannot be replayed at another's callback."
        ),
        examples=["oauth_state"],
    )
    AUTH_OAUTH_STATE_TTL_SECONDS: int = Field(
        default=600,
        ge=30,
        le=3600,
        title="CSRF state lifetime (seconds)",
        description=(
            "How long the state cookie survives, and therefore how long "
            "the user has to finish consenting at the provider. Ten "
            "minutes by default — long enough to type a password and "
            "clear a second factor, short enough that an abandoned tab "
            "cannot complete a login an hour later."
        ),
        examples=[300, 600, 900],
    )
    AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL: bool = Field(
        default=False,
        title="Attach a new provider identity to an existing account by email",
        description=(
            "When ``True``, a first-time callback whose email already "
            "belongs to a local account links the two instead of "
            "failing on the unique-email constraint — and **only** when "
            "the provider explicitly states it verified that address "
            "(``email_verified is True``; an unstated flag is not a "
            "yes). Default ``False``, because this is the setting that "
            "turns a provider's word about an email into control of an "
            "existing account: an IdP that lets a user set any address "
            "without proving it hands over every account whose email "
            "was guessed. Turn it on only for providers you trust to "
            "verify, and read the recipe's warning first. The local "
            "account must have proven the address too: the link is "
            "refused unless its ``email_verified_at`` is set, which "
            "only a confirmed mailed link (or a verified social "
            "signup) does — never an admin or CLI activation, "
            "``AUTH_AUTO_ACTIVATE`` or a link returned in the response."
        ),
        examples=[False, True],
    )
    AUTH_OAUTH_ALLOW_ACCOUNT_CREATION: bool | None = Field(
        default=None,
        title="Whether the OAuth callback may create an account",
        description=(
            "The OAuth callback is a signup door too: the first time an "
            "unknown identity arrives, it either creates a user row or "
            "refuses. ``None`` (default) inherits "
            "``AUTH_SIGNUP_ENABLED``, so closing the front door closes "
            "this one with it. Set ``True`` on a closed system that "
            "still wants onboarding through the provider; set ``False`` "
            "to keep an open signup form while restricting social login "
            "to identities an administrator already linked. Either way "
            "an account is created only when the provider states it "
            "verified the email (``email_verified is True``)."
        ),
        examples=[None, True, False],
    )
    AUTH_TOKEN_DELIVERY: Literal["bearer", "cookie", "both"] = Field(
        default="bearer",
        title="How login/refresh return the JWT pair",
        description=(
            "Controls how ``make_auth_router`` delivers the "
            "``access_token`` / ``refresh_token`` pair.\n\n"
            "* ``bearer`` (default) — tokens returned in the JSON body "
            "only; the client stores them and sends "
            "``Authorization: Bearer <token>``. Backward-compatible "
            "behaviour.\n"
            "* ``cookie`` — tokens set as ``HttpOnly`` cookies on the "
            "same ``/auth/login`` / ``/auth/refresh`` / ``/auth/logout`` "
            "paths; the body omits the token values (they stay "
            "``null``). The auth dependency reads the access token from "
            "the cookie. Safer against XSS.\n"
            "* ``both`` — the bearer endpoints stay at ``/auth/*`` and a "
            "parallel set of cookie endpoints is mounted at "
            "``/auth/cookie/*``, so a project can serve web (cookie) and "
            "mobile/API (bearer) clients from one backend."
        ),
        examples=["bearer", "cookie", "both"],
    )
    AUTH_COOKIE_SECURE: bool = Field(
        default=True,
        title="Flag auth cookies as Secure",
        description=(
            "When ``True`` (default) the auth cookies carry the "
            "``Secure`` flag, so browsers only send them back over "
            "HTTPS. Set to ``False`` ONLY when the API is served over "
            "plain HTTP (no TLS terminator in front) — otherwise the "
            "browser drops the cookie and the session never persists. "
            "Only relevant when ``AUTH_TOKEN_DELIVERY`` is ``cookie`` or "
            "``both``."
        ),
        examples=[True, False],
    )
    AUTH_COOKIE_SAMESITE: Literal["lax", "strict", "none"] = Field(
        default="lax",
        title="SameSite attribute for auth cookies",
        description=(
            "``lax`` (default) suits a frontend served from the same "
            "site as the API. A cross-site SPA (different origin) needs "
            "``none`` — which the browser only accepts together with "
            "``AUTH_COOKIE_SECURE=True`` (HTTPS). ``strict`` blocks the "
            "cookie on all cross-site navigations."
        ),
        examples=["lax", "strict", "none"],
    )
    AUTH_COOKIE_DOMAIN: str | None = Field(
        default=None,
        title="Domain for auth cookies",
        description=(
            "Explicit cookie ``Domain``. ``None`` (default) binds the "
            "cookie to the exact host that served the response. Set it "
            "(e.g. ``.example.com``) to share the session across "
            "subdomains."
        ),
        examples=[None, ".example.com"],
    )
    AUTH_ACCESS_COOKIE_NAME: str = Field(
        default="access_token",
        title="Access-token cookie name",
        description="Cookie name that carries the short-lived access token.",
        examples=["access_token"],
    )
    AUTH_REFRESH_COOKIE_NAME: str = Field(
        default="refresh_token",
        title="Refresh-token cookie name",
        description=(
            "Cookie name that carries the long-lived refresh token. "
            "Scoped to the refresh endpoint path so it is not sent on "
            "ordinary requests."
        ),
        examples=["refresh_token"],
    )


class OAuthSettings(BaseAppSettings):
    """Credentials for the bundled social-login providers.

    Splits cleanly from :class:`AuthSettings` along one line: this
    mixin says **who you are at the provider**, and the ``AUTH_OAUTH_*``
    fields of ``AuthSettings`` say **what the bundled router does**. The
    router never reads this mixin — it receives clients the application
    already built — so a project that gets its credentials from a
    secret manager instead of the environment can skip it entirely and
    still use every ``/auth/oauth/*`` endpoint.

    The redirect URI is derived rather than declared. It has to match
    what is registered at the provider *byte for byte*, and it is fully
    determined by the public base URL, the router prefix and the
    provider key — so declaring it separately is one more string to
    keep in sync for no gained freedom. Give the base URL; take the
    callback from :meth:`oauth_redirect_uri`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        OAUTH_REDIRECT_BASE_URL (str): Public origin the provider will
            redirect back to, scheme included and no trailing path
            (e.g. ``"https://api.example.com"``). Default: ``""``.
        OAUTH_GOOGLE_CLIENT_ID (str): OAuth client id from the Google
            Cloud console. Default: ``""``.
        OAUTH_GOOGLE_CLIENT_SECRET (SecretStr): Matching client secret.
            Default: ``""``.
        OAUTH_GOOGLE_EXTRA_AUDIENCES (list[str]): The project's other
            Google client ids — the Android and iOS ones — whose tokens
            ``POST /auth/oauth/google/token`` accepts. Default: ``[]``.
        OAUTH_GITHUB_CLIENT_ID (str): Client id of the GitHub OAuth
            app. Default: ``""``.
        OAUTH_GITHUB_CLIENT_SECRET (SecretStr): Matching client secret.
            Default: ``""``.
    """

    OAUTH_REDIRECT_BASE_URL: str = Field(
        default="",
        title="Public base URL the provider redirects back to",
        description=(
            "Scheme and host this service is reachable at from a "
            "browser, with no trailing slash and no path — the callback "
            "path is appended by ``oauth_redirect_uri``. In "
            "development this is the tunnel or ``http://localhost:8000``, "
            "not the container's internal address: the provider "
            "redirects the *user agent*, not itself."
        ),
        examples=["", "https://api.example.com", "http://localhost:8000"],
    )
    OAUTH_GOOGLE_CLIENT_ID: str = Field(
        default="",
        title="Google OAuth client id",
        description=(
            "``Client ID`` of the OAuth 2.0 credential created under "
            "APIs & Services in the Google Cloud console. Public — it "
            "travels in the authorize URL."
        ),
        examples=["", "1234567890-abc123.apps.googleusercontent.com"],
    )
    OAUTH_GOOGLE_CLIENT_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Google OAuth client secret",
        description=(
            "``Client secret`` paired with the id above. Sent only "
            "server-to-server on the token exchange — never put it in a "
            "frontend bundle."
        ),
        examples=["", "GOCSPX-…"],
    )
    OAUTH_GOOGLE_EXTRA_AUDIENCES: list[str] = Field(
        default_factory=list,
        title="Google client ids of this project's other platforms",
        description=(
            "Google issues one client id per platform, so a token minted "
            "by the Android app carries the **Android** id in ``aud``, "
            "not the one above. List those ids here and the token-in-hand "
            "endpoint accepts them; leave them out and every mobile login "
            "is refused as issued to another application.\n\n"
            "Every value is an application allowed to log people into "
            "this service — put this project's ids here, and only those."
        ),
        examples=[[], ["1234567890-android.apps.googleusercontent.com"]],
    )
    OAUTH_GITHUB_CLIENT_ID: str = Field(
        default="",
        title="GitHub OAuth app client id",
        description=(
            "``Client ID`` of the OAuth app registered under Developer "
            "settings. Public — it travels in the authorize URL."
        ),
        examples=["", "Iv1.a1b2c3d4e5f6"],
    )
    OAUTH_GITHUB_CLIENT_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="GitHub OAuth app client secret",
        description=(
            "``Client secret`` paired with the id above. Sent only "
            "server-to-server on the token exchange."
        ),
        examples=["", "ghp_…"],
    )

    def oauth_redirect_uri(self, provider: str, *, prefix: str = "/auth") -> str:
        """Build the callback URL to register with ``provider``.

        The value must match the provider's registered redirect URI
        exactly — a trailing slash or an ``http`` where the console
        holds ``https`` is rejected at the *authorize* step, before the
        user ever sees a consent screen, which makes it look like a
        credential problem. Deriving it here keeps the string that
        reaches the provider and the string the router serves as one
        expression.

        Args:
            provider (str): Provider key as the router routes it
                (``"google"``, ``"github"``, or whatever key the
                application registered an ``OIDCProvider`` under).
            prefix (str): The ``make_auth_router`` prefix. Defaults to
                ``"/auth"``; pass the same value you passed the router
                if you changed it.

        Returns:
            str: The absolute callback URL.
        """
        return (
            f"{self.OAUTH_REDIRECT_BASE_URL.rstrip('/')}"
            f"{prefix}/oauth/{provider}/callback"
        )

    def google_kwargs(self, *, prefix: str = "/auth") -> GoogleOAuthKwargs:
        """Map these settings onto ``GoogleOAuthClient``.

        ```python
        from tempest_fastapi_sdk import GoogleOAuthClient

        client: GoogleOAuthClient = GoogleOAuthClient(**settings.google_kwargs())
        ```

        Args:
            prefix (str): The ``make_auth_router`` prefix, forwarded to
                :meth:`oauth_redirect_uri`. Defaults to ``"/auth"``.

        Returns:
            GoogleOAuthKwargs: ``client_id``, ``client_secret``, the derived
            ``redirect_uri`` and ``extra_audiences`` — the last one being
            what lets a token minted by this project's Android or iOS
            client pass the token-in-hand endpoint's audience check.
            Scopes are left to the client's own defaults
            (``openid email profile``).
        """
        return {
            "client_id": self.OAUTH_GOOGLE_CLIENT_ID,
            "client_secret": self.OAUTH_GOOGLE_CLIENT_SECRET.get_secret_value(),
            "redirect_uri": self.oauth_redirect_uri("google", prefix=prefix),
            "extra_audiences": list(self.OAUTH_GOOGLE_EXTRA_AUDIENCES),
        }

    def github_kwargs(self, *, prefix: str = "/auth") -> GitHubOAuthKwargs:
        """Map these settings onto ``GitHubOAuthClient``.

        Args:
            prefix (str): The ``make_auth_router`` prefix, forwarded to
                :meth:`oauth_redirect_uri`. Defaults to ``"/auth"``.

        Returns:
            GitHubOAuthKwargs: ``client_id``, ``client_secret`` and the
            derived ``redirect_uri``. Scopes are left to the client's
            own defaults (``read:user user:email``).
        """
        return {
            "client_id": self.OAUTH_GITHUB_CLIENT_ID,
            "client_secret": self.OAUTH_GITHUB_CLIENT_SECRET.get_secret_value(),
            "redirect_uri": self.oauth_redirect_uri("github", prefix=prefix),
        }


class StorageSettings(BaseAppSettings):
    """S3-compatible object storage configuration.

    Consumed by :class:`tempest_fastapi_sdk.AsyncMinIOClient`, which
    speaks the S3 API to any compatible target (AWS S3, MinIO, Backblaze
    B2, Cloudflare R2, Wasabi, DigitalOcean Spaces) — the ``MinIO`` in
    the client's name is the library it uses, not a requirement on the
    server.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix). Every field that
    used to be ``MINIO_*`` (when this mixin was ``MinIOSettings``) still
    reads the old name as a fallback through :attr:`DEPRECATED_ENV_ALIASES`
    and :class:`~tempest_fastapi_sdk.settings.DeprecatedEnvAliasesSettingsSource`.
    Setting both names of a pair to different values refuses to build — see
    :func:`~tempest_fastapi_sdk.settings.reject_conflicting_env_aliases` —
    and reading from a ``MINIO_*`` variable emits a ``DeprecationWarning``
    and a structured boot log naming the replacement.

    The defaults are a local MinIO's (``minioadmin``/``minioadmin`` over
    plain HTTP). In ``ENV=production`` (see :class:`EnvironmentSettings`)
    those keys, ``STORAGE_SECURE=False`` and an explicit
    ``STORAGE_PUBLIC_SECURE=False`` are refused — except that
    ``STORAGE_SECURE=False`` is accepted for the split-endpoint shape
    described in :meth:`private_plain_http_allowed` (a private bucket
    behind an HTTPS public endpoint).

    Attributes:
        STORAGE_ENDPOINT (str): ``host[:port]`` without scheme. Old name
            ``MINIO_ENDPOINT``. Default: ``"localhost:9000"``.
        STORAGE_ACCESS_KEY (str): S3 access key / IAM user. Old name
            ``MINIO_ACCESS_KEY``. Default: ``"minioadmin"``.
        STORAGE_SECRET_KEY (SecretStr): S3 secret key. Old name
            ``MINIO_SECRET_KEY``. Default: ``"minioadmin"``.
        STORAGE_SECURE (bool): Use HTTPS when ``True``. Old name
            ``MINIO_SECURE``. Default: ``False``.
        STORAGE_REGION (str): S3 region. Old name ``MINIO_REGION``.
            Default: ``"us-east-1"``.
        STORAGE_DEFAULT_BUCKET (str): Bucket ensured and used as the
            implicit target. Old name ``MINIO_DEFAULT_BUCKET``.
            Default: ``"uploads"``.
        STORAGE_PUBLIC_ENDPOINT (str | None): Public host presigned URLs
            are signed against, when the browser can't reach
            ``STORAGE_ENDPOINT`` directly. ``None`` reuses
            ``STORAGE_ENDPOINT``. Old name ``MINIO_PUBLIC_ENDPOINT``.
            Default: ``None``.
        STORAGE_PUBLIC_SECURE (bool | None): HTTPS for the public
            endpoint; ``None`` falls back to ``STORAGE_SECURE``. Old name
            ``MINIO_PUBLIC_SECURE``. Default: ``None``.
        STORAGE_ACCEL_REDIRECT (bool): ``True`` makes
            ``AsyncMinIOClient.serve_object`` answer with
            ``X-Accel-Redirect`` for nginx instead of proxying the bytes.
            Default: ``False``.
        STORAGE_ACCEL_PREFIX (str): nginx ``internal`` location the
            ``X-Accel-Redirect`` points into. Default: ``"/_bucket/"``.
        STORAGE_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` skips the production checks above, lists
            ``"storage"`` in :meth:`disabled_integrations` and makes
            :meth:`storage_kwargs` build an ``AsyncMinIOClient`` whose
            every operation raises ``IntegrationDisabledException``
            (``503``). Default: ``True``.
        STORAGE_BACKEND (Literal["s3", "local"]): Where objects live.
            ``"s3"`` (default) is an S3-compatible store through
            :class:`AsyncMinIOClient`; ``"local"`` is a directory of the
            server through :class:`LocalObjectStorageClient`, with links
            signed to the app's own routes. :meth:`build_storage_client`
            picks the client from it.
        STORAGE_LOCAL_DIR (str): Root directory of the local store.
            Default: ``"var/storage"`` (relative to the working directory;
            production requires an absolute path).
        STORAGE_LOCAL_PUBLIC_URL (str): Scheme and host the browser reaches
            the app at; local links start with it. Default:
            ``"http://127.0.0.1:8000"``.
        STORAGE_LOCAL_ROUTE_PREFIX (str): Path the signed local routes are
            mounted at, as the app sees it. Default: ``"/storage"``.
        STORAGE_LOCAL_SIGNING_SECRET (SecretStr): Secret the local links are
            signed with. Default: a development placeholder, refused in
            production.
        STORAGE_LOCAL_MAX_UPLOAD_BYTES (int): Largest body the signed local
            ``PUT`` accepts. Default: 25 MiB.
        STORAGE_LOCAL_ENCRYPTION_KEYS (dict[str, SecretStr]): Key id to base64 of
            a 32-byte AES-256 key, as JSON. Set, the local store encrypts
            every object at rest with the **first** key and reads with any.
            Default: ``{}`` (plaintext). Needs the ``[storage-encryption]``
            extra.
        STORAGE_LOCAL_ALLOW_PLAINTEXT_READ (bool): With keys, serve a file
            written before encryption as plaintext until it is migrated.
            Default: ``False``.
        STORAGE_BUCKET_CREDENTIALS (dict[str, StorageBucketCredential]):
            Bucket name to ``{"access_key": ..., "secret_key": ...}``, as
            JSON, for a store that binds each key to one bucket. Set,
            :meth:`build_storage_client` returns a
            :class:`~tempest_fastapi_sdk.storage.BucketRoutedMinIOClient`
            that signs each call with the credential of the bucket it
            names, and ``STORAGE_ACCESS_KEY`` / ``STORAGE_SECRET_KEY``
            answer every other bucket. A credential missing either key, or
            with an empty one, refuses to build. The secrets are
            ``SecretStr``. Default: ``{}``.
    """

    DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
        "MINIO_ENDPOINT": "STORAGE_ENDPOINT",
        "MINIO_ACCESS_KEY": "STORAGE_ACCESS_KEY",
        "MINIO_SECRET_KEY": "STORAGE_SECRET_KEY",
        "MINIO_SECURE": "STORAGE_SECURE",
        "MINIO_REGION": "STORAGE_REGION",
        "MINIO_DEFAULT_BUCKET": "STORAGE_DEFAULT_BUCKET",
        "MINIO_PUBLIC_ENDPOINT": "STORAGE_PUBLIC_ENDPOINT",
        "MINIO_PUBLIC_SECURE": "STORAGE_PUBLIC_SECURE",
    }

    STORAGE_ENABLED: bool = Field(
        default=True,
        title="Storage integration enabled",
        description=(
            "Kill-switch for object storage. ``false`` skips the production "
            "checks of the ``STORAGE_*`` fields and makes every storage "
            "operation answer ``503 INTEGRATION_DISABLED`` — for a deployment "
            "that ships before the bucket exists."
        ),
        examples=[True, False],
    )
    STORAGE_ENDPOINT: str = Field(
        default="localhost:9000",
        title="Storage endpoint",
        description="``host[:port]`` without scheme.",
        examples=[
            "localhost:9000",
            "minio.internal:9000",
            "s3.amazonaws.com",
        ],
    )
    STORAGE_ACCESS_KEY: str = Field(
        default="minioadmin",
        title="Access key",
        description="S3 access key / IAM user.",
        examples=["minioadmin", "AKIAIOSFODNN7EXAMPLE"],
    )
    STORAGE_SECRET_KEY: SecretStr = Field(
        default=SecretStr("minioadmin"),
        title="Secret key",
        description="S3 secret key — keep out of source.",
        examples=["minioadmin", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"],
    )
    STORAGE_SECURE: bool = Field(
        default=False,
        title="Use HTTPS",
        description=(
            "Use HTTPS when ``True``. Default ``False`` because local "
            "MinIO ships plain HTTP; **always** enable in production."
        ),
        examples=[False, True],
    )
    STORAGE_REGION: str = Field(
        default="us-east-1",
        title="S3 region",
        description=(
            "S3 region. MinIO defaults to ``us-east-1``; AWS deployments "
            "should override."
        ),
        examples=["us-east-1", "us-west-2", "eu-west-1", "sa-east-1"],
    )
    STORAGE_DEFAULT_BUCKET: str = Field(
        default="uploads",
        title="Default bucket name",
        description=(
            "Bucket created by :meth:`AsyncMinIOClient.ensure_bucket` "
            "and used as the implicit target for object operations."
        ),
        examples=["uploads", "media", "user-content"],
    )
    STORAGE_PUBLIC_ENDPOINT: str | None = Field(
        default=None,
        title="Public endpoint for presigned URLs",
        description=(
            "Split-endpoint mode: when set, presigned upload/download "
            "URLs are signed against **this** host while every "
            "server-side operation keeps using ``STORAGE_ENDPOINT``. Use "
            "it when the backend reaches the storage over a fast private "
            "network (e.g. ``servus-storage:9000``) but the browser must "
            "hit a public, TLS-terminated host (e.g. "
            "``storage.example.com``). ``None`` (default) signs presigned "
            "URLs with ``STORAGE_ENDPOINT`` — unchanged single-endpoint "
            "behaviour."
        ),
        examples=[None, "storage.example.com", "https://storage.example.com"],
    )
    STORAGE_PUBLIC_SECURE: bool | None = Field(
        default=None,
        title="Use HTTPS for the public endpoint",
        description=(
            "Whether the public endpoint uses HTTPS. ``None`` (default) "
            "falls back to ``STORAGE_SECURE``. Set explicitly when the "
            "private endpoint is plain HTTP but the public one is HTTPS. "
            "A ``https://`` scheme on ``STORAGE_PUBLIC_ENDPOINT`` also "
            "implies HTTPS."
        ),
        examples=[None, True, False],
    )
    STORAGE_ACCEL_REDIRECT: bool = Field(
        default=False,
        title="Deliver objects through nginx X-Accel-Redirect",
        description=(
            "Delivery mode of ``AsyncMinIOClient.serve_object``. ``False`` "
            "(default) streams the bytes through the app "
            "(``download_response``); ``True`` answers with an empty "
            "response carrying ``X-Accel-Redirect`` so nginx fetches the "
            "object from the bucket over the internal network "
            "(``accel_redirect_response``). Only turn it on behind an nginx "
            "that has the matching ``internal`` location."
        ),
        examples=[False, True],
    )
    STORAGE_ACCEL_PREFIX: str = Field(
        default="/_bucket/",
        title="nginx internal location for X-Accel-Redirect",
        description=(
            "Prefix of the ``X-Accel-Redirect`` value — the nginx "
            "``location`` marked ``internal`` that proxies to "
            "``STORAGE_ENDPOINT``. Must start with ``/``."
        ),
        examples=["/_bucket/", "/_media/"],
    )
    STORAGE_BACKEND: Literal["s3", "local"] = Field(
        default="s3",
        title="Storage backend",
        description=(
            "``s3`` (default) stores objects in an S3-compatible service; "
            "``local`` stores them in ``STORAGE_LOCAL_DIR`` on this server "
            "and signs links to the app's own routes. Use ``local`` only for "
            "a single host: another machine never sees the files."
        ),
        examples=["s3", "local"],
    )
    STORAGE_LOCAL_DIR: str = Field(
        default="var/storage",
        title="Local storage directory",
        description=(
            "Root directory of the local store. Mount it on a persistent "
            "volume shared by every process that reads or writes objects "
            "(the API and the worker), and back it up."
        ),
        examples=["var/storage", "/var/lib/app/storage"],
    )
    STORAGE_LOCAL_PUBLIC_URL: str = Field(
        default="http://127.0.0.1:8000",
        title="Public URL of the app, for local links",
        description=(
            "Scheme and host the browser reaches the app at. Local download "
            "and upload links start with it; production requires https."
        ),
        examples=["http://127.0.0.1:8000", "https://api.example.com"],
    )
    STORAGE_LOCAL_ROUTE_PREFIX: str = Field(
        default=DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
        title="Route prefix of the local links",
        description=(
            "Path the signed local routes are mounted at, as the app sees it "
            "in ``request.scope['path']`` — include a parent prefix such as "
            "``/api``. Must start with ``/``."
        ),
        examples=["/storage", "/api/storage"],
    )
    STORAGE_LOCAL_SIGNING_SECRET: SecretStr = Field(
        default=SecretStr(DEV_LOCAL_STORAGE_SIGNING_SECRET),
        title="Signing secret of the local links",
        description=(
            "Secret the local download and upload links are signed with. The "
            "default is a public development placeholder, refused in "
            "production; reusing ``JWT_SECRET`` is safe (the signature is "
            "domain-separated)."
        ),
        examples=["change-me-to-a-long-random-string"],
    )
    STORAGE_LOCAL_MAX_UPLOAD_BYTES: int = Field(
        default=DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
        ge=1,
        title="Largest local upload, in bytes",
        description=(
            "Largest body the signed local ``PUT`` accepts; a bigger one is "
            "cut while it streams and answered ``413``."
        ),
        examples=[DEFAULT_LOCAL_MAX_UPLOAD_BYTES, 5 * 1024 * 1024],
    )
    STORAGE_LOCAL_ENCRYPTION_KEYS: dict[str, SecretStr] = Field(
        default_factory=dict,
        title="Encryption keys of the local store",
        description=(
            "JSON object of key id to the base64 of a 32-byte key. Set, every "
            "object the local store writes is encrypted at rest (AES-256-GCM) "
            "with the **first** key, and read with whichever key its header "
            "names. To rotate, put the new key first and keep the old one "
            "until ``tempest storage reencrypt-local`` ran. Keep it out of the "
            "volume and out of its backups."
        ),
        examples=[{}, {"k1": "C8MnsQiqOFRJoZgg4kT0gvXzknnci8XsEHs3+emnLJ4="}],
    )
    STORAGE_LOCAL_ALLOW_PLAINTEXT_READ: bool = Field(
        default=False,
        title="Read plaintext files of an encrypted local store",
        description=(
            "With ``STORAGE_LOCAL_ENCRYPTION_KEYS``, serve a file that has no "
            "encrypted header as plaintext — for the files written before "
            "encryption was switched on, until ``tempest storage "
            "encrypt-local`` converted them. Off, such a file is refused."
        ),
        examples=[False, True],
    )

    STORAGE_BUCKET_CREDENTIALS: dict[str, StorageBucketCredential] = Field(
        default_factory=dict,
        title="Credential of each bucket",
        description=(
            'JSON object of bucket name to ``{"access_key": ..., '
            '"secret_key": ...}``, for an S3-compatible store whose keys '
            "each reach one bucket only. A listed bucket is signed with its "
            "own credential; every other bucket keeps ``STORAGE_ACCESS_KEY`` "
            "/ ``STORAGE_SECRET_KEY``. Both keys are required and non-empty. "
            "The secret is held as ``SecretStr``, masked in ``repr``."
        ),
        examples=[
            {},
            {"documents": {"access_key": "DOCSKEY", "secret_key": "docs-secret"}},
        ],
    )

    @field_validator("STORAGE_BUCKET_CREDENTIALS")
    @classmethod
    def _check_bucket_credentials(
        cls, value: dict[str, StorageBucketCredential]
    ) -> dict[str, StorageBucketCredential]:
        """Refuse an empty bucket name.

        Each credential already refuses a missing or empty key on its own
        (:class:`~tempest_fastapi_sdk.storage.StorageBucketCredential`).

        Args:
            value (dict[str, StorageBucketCredential]): Bucket to credential.

        Returns:
            dict[str, StorageBucketCredential]: ``value`` unchanged.

        Raises:
            ValueError: When a bucket name is empty.
        """
        if any(not bucket.strip() for bucket in value):
            raise ValueError("STORAGE_BUCKET_CREDENTIALS has an empty bucket name")
        return value

    @field_validator("STORAGE_LOCAL_ENCRYPTION_KEYS")
    @classmethod
    def _check_local_encryption_keys(
        cls, value: dict[str, SecretStr]
    ) -> dict[str, SecretStr]:
        """Refuse a key that is not the base64 of 32 bytes.

        The message names the key id, never the key.

        Args:
            value (dict[str, SecretStr]): Key id to base64 key.

        Returns:
            dict[str, SecretStr]: ``value`` unchanged.

        Raises:
            ValueError: When a value is not base64, does not decode to 32
                bytes, or a key id is empty or too long.
        """
        from tempest_fastapi_sdk.storage.local_crypto import check_encryption_keys

        check_encryption_keys(cls.decode_local_encryption_keys(value))
        return value

    @staticmethod
    def decode_local_encryption_keys(
        value: Mapping[str, SecretStr] | Mapping[str, str],
    ) -> dict[str, bytes]:
        """Decode the base64 keys of ``STORAGE_LOCAL_ENCRYPTION_KEYS``.

        Args:
            value (Mapping[str, SecretStr] | Mapping[str, str]): Key id to
                base64 key, masked (as the field holds it) or plain.

        Returns:
            dict[str, bytes]: Key id to raw key, in the same order.

        Raises:
            ValueError: When a value is not valid base64; the message names
                the key id only.
        """
        decoded: dict[str, bytes] = {}
        for key_id, held in value.items():
            encoded: str = (
                held.get_secret_value() if isinstance(held, SecretStr) else held
            )
            try:
                decoded[key_id] = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError(
                    f"STORAGE_LOCAL_ENCRYPTION_KEYS[{key_id!r}] is not valid base64"
                ) from None
        return decoded

    def local_storage_kwargs(self) -> LocalStorageKwargs:
        """Map these settings onto :class:`LocalObjectStorageClient` kwargs.

        With ``STORAGE_ENABLED`` off the dictionary carries
        ``enabled=False``, as :meth:`storage_kwargs` does for S3. With
        ``STORAGE_LOCAL_ENCRYPTION_KEYS`` set it carries the decoded
        ``encryption_keys`` and ``allow_plaintext_read``; without keys
        neither key is present, so the dictionary is the one it always was.

        Returns:
            LocalStorageKwargs: Keyword arguments ready to splat into
            ``LocalObjectStorageClient(**settings.local_storage_kwargs())``.
        """
        kwargs: LocalStorageKwargs = {
            "base_dir": self.STORAGE_LOCAL_DIR,
            "public_url": self.STORAGE_LOCAL_PUBLIC_URL,
            "signing_secret": self.STORAGE_LOCAL_SIGNING_SECRET.get_secret_value(),
            "default_bucket": self.STORAGE_DEFAULT_BUCKET,
            "route_prefix": self.STORAGE_LOCAL_ROUTE_PREFIX,
            "max_upload_bytes": self.STORAGE_LOCAL_MAX_UPLOAD_BYTES,
        }
        if self.STORAGE_LOCAL_ENCRYPTION_KEYS:
            kwargs["encryption_keys"] = self.decode_local_encryption_keys(
                self.STORAGE_LOCAL_ENCRYPTION_KEYS
            )
            kwargs["allow_plaintext_read"] = self.STORAGE_LOCAL_ALLOW_PLAINTEXT_READ
        if not self.STORAGE_ENABLED:
            kwargs["enabled"] = False
        return kwargs

    def build_storage_client(self) -> AsyncMinIOClient | LocalObjectStorageClient:
        """Build the object-storage client ``STORAGE_BACKEND`` names.

        Both clients satisfy
        :class:`~tempest_fastapi_sdk.privacy.SubjectStorageClient`, so the
        rest of the service does not care which one it got. With ``local``,
        mount :func:`~tempest_fastapi_sdk.storage.make_local_storage_router`
        so the links it signs have a route to land on.

        With ``s3`` and ``STORAGE_BUCKET_CREDENTIALS`` set, the client is a
        :class:`~tempest_fastapi_sdk.storage.BucketRoutedMinIOClient` — a
        subclass of :class:`AsyncMinIOClient`, so the annotation and every
        call site stay the same — that signs each bucket with its own key.

        Returns:
            AsyncMinIOClient | LocalObjectStorageClient: The client, built
            from :meth:`storage_kwargs` or :meth:`local_storage_kwargs`.

        Raises:
            ImportError: For ``s3`` without the ``[minio]`` extra.
        """
        from tempest_fastapi_sdk.storage import (
            AsyncMinIOClient,
            BucketRoutedMinIOClient,
            LocalObjectStorageClient,
        )

        if self.STORAGE_BACKEND == "local":
            return LocalObjectStorageClient(**self.local_storage_kwargs())
        if self.STORAGE_BUCKET_CREDENTIALS:
            return BucketRoutedMinIOClient(
                **self.storage_kwargs(),
                bucket_credentials=self.STORAGE_BUCKET_CREDENTIALS,
            )
        return AsyncMinIOClient(**self.storage_kwargs())

    def storage_kwargs(self) -> StorageKwargs:
        """Map these settings onto :class:`AsyncMinIOClient` kwargs.

        With ``STORAGE_ENABLED`` off the dictionary also carries
        ``enabled=False``, so the same construction line builds a client
        that refuses every operation with ``IntegrationDisabledException``
        instead of reaching the development endpoint. The key is absent
        while the integration is on, so the dictionary of a deployment
        that never touches the flag is unchanged.

        Returns:
            StorageKwargs: Keyword arguments ready to splat into
            ``AsyncMinIOClient(**settings.storage_kwargs())``.
        """
        kwargs: StorageKwargs = {
            "endpoint": self.STORAGE_ENDPOINT,
            "access_key": self.STORAGE_ACCESS_KEY,
            "secret_key": self.STORAGE_SECRET_KEY.get_secret_value(),
            "default_bucket": self.STORAGE_DEFAULT_BUCKET,
            "secure": self.STORAGE_SECURE,
            "region": self.STORAGE_REGION,
            "public_endpoint": self.STORAGE_PUBLIC_ENDPOINT,
            "public_secure": self.STORAGE_PUBLIC_SECURE,
            "accel_redirect": self.STORAGE_ACCEL_REDIRECT,
            "accel_prefix": self.STORAGE_ACCEL_PREFIX,
        }
        if not self.STORAGE_ENABLED:
            kwargs["enabled"] = False
        return kwargs

    def minio_kwargs(self) -> StorageKwargs:
        """Return :meth:`storage_kwargs` under its pre-rename name.

        Kept so code written against ``MinIOSettings`` keeps working
        after composing :class:`StorageSettings`; the output is the same
        dictionary.

        Returns:
            StorageKwargs: Same as :meth:`storage_kwargs`.
        """
        return self.storage_kwargs()

    def production_violations(self) -> list[str]:
        """Refuse the local MinIO credentials and plain HTTP in production.

        The defaults compared against are read from
        ``StorageSettings.model_fields``, so they follow the declared
        default instead of a copied literal. ``STORAGE_PUBLIC_SECURE``
        is only refused when explicitly ``False``: ``None`` inherits
        ``STORAGE_SECURE``, which is checked on its own.

        Skipped entirely when ``STORAGE_ENABLED`` is off. With
        ``STORAGE_BACKEND=local`` the S3 fields are not checked — nothing
        reads them — and :meth:`local_storage_violations` runs instead.

        Each ``STORAGE_BUCKET_CREDENTIALS`` entry whose secret is still the
        MinIO default is refused like ``STORAGE_SECRET_KEY``; with
        ``STORAGE_BACKEND=local`` a non-empty ``STORAGE_BUCKET_CREDENTIALS``
        is refused, because nothing would read it.

        A local store without ``STORAGE_LOCAL_ENCRYPTION_KEYS`` is **not** a
        violation: refusing it would stop, on upgrade and without notice,
        every service that already runs the local backend in production. It
        logs a ``WARNING`` on the ``tempest_fastapi_sdk.settings`` logger
        instead, each time the production guard runs.

        Returns:
            list[str]: The parent's entries plus one per offending field.
        """
        violations: list[str] = super().production_violations()
        if not self.STORAGE_ENABLED:
            return violations
        if self.STORAGE_BACKEND == "local":
            violations.extend(self.local_storage_violations())
            if self.STORAGE_BUCKET_CREDENTIALS:
                violations.append(
                    "STORAGE_BUCKET_CREDENTIALS: set, but STORAGE_BACKEND=local "
                    "never reads it"
                )
            if not self.STORAGE_LOCAL_ENCRYPTION_KEYS:
                _settings_logger.warning(
                    "STORAGE_BACKEND=local in production without "
                    "STORAGE_LOCAL_ENCRYPTION_KEYS: stored files stay in "
                    "plaintext on the disk, its snapshots and its backups"
                )
            return violations
        fields = StorageSettings.model_fields
        if fields["STORAGE_ACCESS_KEY"].default == self.STORAGE_ACCESS_KEY:
            violations.append("STORAGE_ACCESS_KEY: still the MinIO default credential")
        if fields["STORAGE_SECRET_KEY"].default == self.STORAGE_SECRET_KEY:
            violations.append("STORAGE_SECRET_KEY: still the MinIO default credential")
        for bucket, credential in self.STORAGE_BUCKET_CREDENTIALS.items():
            if credential.secret_key == fields["STORAGE_SECRET_KEY"].default:
                violations.append(
                    f"STORAGE_BUCKET_CREDENTIALS[{bucket!r}]: still the MinIO "
                    "default credential"
                )
        if not self.STORAGE_SECURE and not self.private_plain_http_allowed():
            violations.append(
                "STORAGE_SECURE: storage traffic over plain HTTP (allowed only "
                "for a private STORAGE_ENDPOINT behind an HTTPS "
                "STORAGE_PUBLIC_ENDPOINT)"
            )
        if self.STORAGE_PUBLIC_SECURE is False:
            violations.append("STORAGE_PUBLIC_SECURE: presigned URLs over plain HTTP")
        return violations

    def local_storage_violations(self) -> list[str]:
        """List what the local backend cannot ship to production with.

        * ``STORAGE_LOCAL_SIGNING_SECRET`` still the development placeholder
          (anyone could forge a link) or empty;
        * ``STORAGE_LOCAL_PUBLIC_URL`` not ``https`` (the signed link travels
          in the clear);
        * ``STORAGE_LOCAL_DIR`` relative (it would follow the working
          directory, which differs between the API and the worker).

        Returns:
            list[str]: One entry per offending field; empty when none.
        """
        violations: list[str] = []
        if self.STORAGE_LOCAL_SIGNING_SECRET.get_secret_value() in {
            "",
            DEV_LOCAL_STORAGE_SIGNING_SECRET,
        }:
            violations.append(
                "STORAGE_LOCAL_SIGNING_SECRET: empty or still the development "
                "placeholder"
            )
        if urlsplit(self.STORAGE_LOCAL_PUBLIC_URL).scheme != "https":
            violations.append("STORAGE_LOCAL_PUBLIC_URL: local links over plain HTTP")
        if not self.STORAGE_LOCAL_DIR.startswith("/"):
            violations.append("STORAGE_LOCAL_DIR: relative path (use an absolute one)")
        return violations

    @staticmethod
    def is_private_endpoint(endpoint: str) -> bool:
        """Tell whether a ``host[:port]`` endpoint is reachable only privately.

        Private means a single-label hostname (a Docker service name such
        as ``bucket``, or ``localhost``), or an IP in
        :data:`_PRIVATE_STORAGE_NETWORKS` (RFC 1918, loopback, link-local,
        IPv6 ULA), including the shorthand IPv4 forms
        :func:`_parse_ip_host` reads (``10.1``, ``127.1``). A scheme and a
        path, if present, are ignored; an IPv6 address may come bracketed
        (``[fd00::1]:9000``). More than one ``:`` outside brackets is read
        as a bare IPv6 address, and anything that is not one
        (``bucket:9000:1``) is not private.

        Args:
            endpoint (str): The endpoint, as ``STORAGE_ENDPOINT`` holds it.

        Returns:
            bool: ``True`` for a private host, ``False`` for anything with
            a dot that is not a private IP (a public DNS name).
        """
        value = endpoint.strip().lower().split("://", 1)[-1].split("/", 1)[0]
        bare_ipv6: bool = False
        if value.startswith("["):
            host = value[1:].split("]", 1)[0]
        elif value.count(":") == 1:
            host = value.split(":", 1)[0]
        else:
            host = value
            bare_ipv6 = ":" in value
        address = _parse_ip_host(host)
        if address is None:
            return not bare_ipv6 and bool(host) and "." not in host
        return any(address in network for network in _PRIVATE_STORAGE_NETWORKS)

    def private_plain_http_allowed(self) -> bool:
        """Whether ``STORAGE_SECURE=False`` is the split-endpoint shape.

        Plain HTTP between the app and the bucket is a legitimate
        production setup when the bucket is only reachable on a private
        network (``STORAGE_ENDPOINT=bucket:9000`` inside a compose
        network) and clients only ever see presigned URLs signed for an
        HTTPS public host. All three must hold:

        * ``STORAGE_ENDPOINT`` is private (:meth:`is_private_endpoint`);
        * ``STORAGE_PUBLIC_ENDPOINT`` is set;
        * the public scheme is HTTPS — ``STORAGE_PUBLIC_SECURE=True``, or
          ``None`` with an ``https://`` public endpoint (what
          ``AsyncMinIOClient`` resolves the same way).

        Returns:
            bool: ``True`` when plain HTTP is confined to the private hop.
        """
        public = self.STORAGE_PUBLIC_ENDPOINT
        if not public or not self.is_private_endpoint(self.STORAGE_ENDPOINT):
            return False
        if self.STORAGE_PUBLIC_SECURE is not None:
            return self.STORAGE_PUBLIC_SECURE
        return public.strip().lower().startswith("https://")

    def disabled_integrations(self) -> list[str]:
        """Append ``"storage"`` when ``STORAGE_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"storage"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.STORAGE_ENABLED:
            disabled.append("storage")
        return disabled


class MinIOSettings(StorageSettings):
    """Deprecated name of :class:`StorageSettings`.

    Composing it (or instantiating it directly) emits a
    :class:`~tempest_fastapi_sdk.core.deprecation.TempestDeprecationWarning`
    naming the release that removes it; switch the base to
    :class:`StorageSettings`.
    The environment variables need no change — ``MINIO_*`` keeps working
    on both classes — and the ``MINIO_*`` attributes below keep code that
    reads ``settings.MINIO_ENDPOINT`` working until it moves to the
    ``STORAGE_*`` attributes.
    """

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Warn when a class lists ``MinIOSettings`` as a direct base.

        Only direct bases warn, so a subclass of an already-composed
        ``Settings`` does not repeat the warning.

        Args:
            **kwargs (Any): Class-creation keyword arguments, forwarded
                to the parent hook.
        """
        super().__init_subclass__(**kwargs)
        if MinIOSettings in cls.__bases__:
            warn_deprecated(
                find_deprecation("tempest_fastapi_sdk.settings", "MinIOSettings"),
                stacklevel=_MINIO_SUBCLASS_STACKLEVEL,
                detail=(
                    f"{cls.__name__}: compose StorageSettings instead. "
                    f"MINIO_* environment variables keep working."
                ),
            )

    def model_post_init(self, context: object, /) -> None:
        """Warn when ``MinIOSettings`` itself is instantiated.

        Args:
            context (object): Pydantic's post-init context, forwarded.
        """
        super().model_post_init(context)
        if type(self) is MinIOSettings:
            warn_deprecated(
                find_deprecation("tempest_fastapi_sdk.settings", "MinIOSettings"),
                stacklevel=_MINIO_INSTANCE_STACKLEVEL,
                detail="MINIO_* environment variables keep working.",
            )

    @property
    def MINIO_ENDPOINT(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_ENDPOINT`.

        Returns:
            str: The storage endpoint.
        """
        return self.STORAGE_ENDPOINT

    @property
    def MINIO_ACCESS_KEY(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_ACCESS_KEY`.

        Returns:
            str: The access key.
        """
        return self.STORAGE_ACCESS_KEY

    @property
    def MINIO_SECRET_KEY(self) -> SecretStr:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_SECRET_KEY`.

        Returns:
            SecretStr: The secret key, masked like the field it reads.
        """
        return self.STORAGE_SECRET_KEY

    @property
    def MINIO_SECURE(self) -> bool:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_SECURE`.

        Returns:
            bool: Whether the endpoint uses HTTPS.
        """
        return self.STORAGE_SECURE

    @property
    def MINIO_REGION(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_REGION`.

        Returns:
            str: The S3 region.
        """
        return self.STORAGE_REGION

    @property
    def MINIO_DEFAULT_BUCKET(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_DEFAULT_BUCKET`.

        Returns:
            str: The default bucket.
        """
        return self.STORAGE_DEFAULT_BUCKET

    @property
    def MINIO_PUBLIC_ENDPOINT(self) -> str | None:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_PUBLIC_ENDPOINT`.

        Returns:
            str | None: The public endpoint, or ``None``.
        """
        return self.STORAGE_PUBLIC_ENDPOINT

    @property
    def MINIO_PUBLIC_SECURE(self) -> bool | None:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_PUBLIC_SECURE`.

        Returns:
            bool | None: HTTPS for the public endpoint, or ``None``.
        """
        return self.STORAGE_PUBLIC_SECURE


SessionCookieSameSite = Literal["lax", "strict", "none"]
"""The ``SameSite`` values Starlette's ``Response.set_cookie`` accepts."""


class SessionCookieDeleteKwargs(TypedDict):
    """Keyword arguments for ``Response.delete_cookie`` on the session cookie.

    Returned by :meth:`SessionSettings.session_cookie_delete_kwargs`.

    Attributes:
        key (str): Cookie name (``SESSION_COOKIE_NAME``).
        path (str): Cookie ``Path`` (``SESSION_COOKIE_PATH``).
        domain (str | None): Cookie ``Domain`` (``SESSION_COOKIE_DOMAIN``).
        secure (bool): ``Secure`` flag (``SESSION_COOKIE_SECURE``).
        httponly (bool): ``HttpOnly`` flag (``SESSION_COOKIE_HTTPONLY``).
        samesite (SessionCookieSameSite): ``SameSite`` policy
            (``SESSION_COOKIE_SAMESITE``).
    """

    key: str
    path: str
    domain: str | None
    secure: bool
    httponly: bool
    samesite: SessionCookieSameSite


class SessionCookieKwargs(SessionCookieDeleteKwargs):
    """Keyword arguments for ``Response.set_cookie`` on the session cookie.

    Returned by :meth:`SessionSettings.session_cookie_kwargs`: every key
    of :class:`SessionCookieDeleteKwargs` plus the lifetime.

    Attributes:
        max_age (int): Cookie ``Max-Age`` in seconds
            (``SESSION_TTL_SECONDS``).
    """

    max_age: int


class SessionSettings(BaseAppSettings):
    """Server-side session cookie + storage configuration.

    Consumed by :class:`tempest_fastapi_sdk.SessionAuth`,
    :class:`tempest_fastapi_sdk.SessionMiddleware`, and
    :func:`tempest_fastapi_sdk.make_session_router`. Defaults assume
    HTTPS in production (``SESSION_COOKIE_SECURE=True``) and a
    same-site SaaS topology (``SESSION_COOKIE_SAMESITE="lax"``) —
    relax both only for local HTTP development.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        SESSION_TTL_SECONDS (int): Lifetime of a server-side session.
            Default: ``86400``.
        SESSION_SLIDING (bool): Refresh ``expires_at`` on every request.
            Default: ``True``.
        SESSION_COOKIE_NAME (str): Name of the session cookie.
            Default: ``"tempest_session"``.
        SESSION_COOKIE_DOMAIN (str | None): Cookie ``Domain`` attribute;
            ``None`` scopes to the issuing host. Default: ``None``.
        SESSION_COOKIE_PATH (str): Cookie ``Path`` attribute. Default: ``"/"``.
        SESSION_COOKIE_SECURE (bool): Send the cookie only over HTTPS.
            Default: ``True``.
        SESSION_COOKIE_HTTPONLY (bool): Hide the cookie from page JavaScript.
            Default: ``True``.
        SESSION_COOKIE_SAMESITE (SessionCookieSameSite): Cookie
            ``SameSite`` policy (``lax``/``strict``/``none``, lowercase;
            surrounding whitespace is trimmed, anything else fails at
            construction). Default: ``"lax"``.
        SESSION_ROTATE_ON_LOGIN (bool): Issue a new session id on login.
            Default: ``True``.

    Examples:
        Write and clear the cookie with the two mappers instead of
        repeating the settings at each call site::

            response.set_cookie(value=token, **settings.session_cookie_kwargs())
            response.delete_cookie(**settings.session_cookie_delete_kwargs())
    """

    SESSION_TTL_SECONDS: int = Field(
        default=86_400,
        ge=60,
        title="Session TTL (seconds)",
        description=(
            "Lifetime of a server-side session, in seconds. The cookie's "
            "``Max-Age`` and the store's TTL both track this value. "
            "Defaults to 24 hours."
        ),
        examples=[3600, 86_400, 86_400 * 7],
    )
    SESSION_SLIDING: bool = Field(
        default=True,
        title="Slide TTL on activity",
        description=(
            "When ``True``, every resolved request refreshes "
            "``expires_at`` to ``now + SESSION_TTL_SECONDS`` so an "
            "active user is never logged out. When ``False``, the "
            "session expires exactly at ``created_at + TTL`` even if "
            "the user is online."
        ),
        examples=[True, False],
    )
    SESSION_COOKIE_NAME: str = Field(
        default="tempest_session",
        title="Cookie name",
        description=(
            "Name of the ``Set-Cookie`` header value carrying the "
            "plaintext session id. Pick something app-specific in "
            "production so it does not collide with sibling services "
            "on the same domain."
        ),
        examples=["tempest_session", "myapp_sid"],
    )
    SESSION_COOKIE_DOMAIN: str | None = Field(
        default=None,
        title="Cookie domain",
        description=(
            "``Domain`` attribute on the cookie. ``None`` (default) "
            "scopes the cookie to the exact host that issued it; set "
            "to ``.example.com`` to share across subdomains."
        ),
        examples=[None, ".example.com"],
    )
    SESSION_COOKIE_PATH: str = Field(
        default="/",
        title="Cookie path",
        description="``Path`` attribute on the cookie.",
        examples=["/", "/app"],
    )
    SESSION_COOKIE_SECURE: bool = Field(
        default=True,
        title="Cookie Secure flag",
        description=(
            "When ``True`` (default), browsers only send the cookie "
            "over HTTPS. Set to ``False`` ONLY for local plain-HTTP "
            "development."
        ),
        examples=[True, False],
    )
    SESSION_COOKIE_HTTPONLY: bool = Field(
        default=True,
        title="Cookie HttpOnly flag",
        description=(
            "When ``True`` (default), JavaScript on the page cannot "
            "read the cookie value — defense against XSS-driven "
            "session theft. There is essentially no reason to set "
            "this to ``False``."
        ),
        examples=[True, False],
    )
    SESSION_COOKIE_SAMESITE: SessionCookieSameSite = Field(
        default="lax",
        title="Cookie SameSite policy",
        description=(
            "``lax`` (default) — sent on top-level cross-site GETs but "
            "not on cross-site POSTs. ``strict`` — never sent on "
            "cross-site requests. ``none`` — sent everywhere, **requires** "
            "``SESSION_COOKIE_SECURE=True``."
        ),
        examples=["lax", "strict", "none"],
    )
    SESSION_ROTATE_ON_LOGIN: bool = Field(
        default=True,
        title="Rotate session id on login",
        description=(
            "When ``True`` (default), :meth:`SessionAuth.login` "
            "issues a brand-new session id even when the same "
            "browser already had one — closes session-fixation "
            "vectors where an attacker plants a known id before login."
        ),
        examples=[True, False],
    )

    @field_validator("SESSION_COOKIE_SAMESITE", mode="before")
    @classmethod
    def _strip_samesite(cls, value: object) -> object:
        """Trim whitespace around ``SESSION_COOKIE_SAMESITE`` before the literal check.

        ``str_strip_whitespace`` only applies to ``str`` fields, and the
        field became a ``Literal`` in this release. Up to v0.300.0 it was
        a ``str`` with a ``pattern``, so ``"lax "`` from a ``.env`` was
        trimmed and accepted; this keeps that value working. Case is
        not folded: ``"Lax"`` was rejected before and still is.

        Args:
            value (object): The raw configured value.

        Returns:
            object: ``value`` stripped when it is a string, unchanged
            otherwise (the literal check then decides).
        """
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def _check_samesite_none_needs_secure(self) -> Self:
        """Refuse ``SameSite=none`` on a cookie without ``Secure``, in any environment.

        Browsers drop such a cookie on arrival: Chromium 156 stored the
        ``SameSite=lax`` and the ``SameSite=none; Secure`` session cookies
        and discarded the ``SameSite=none`` one without ``Secure``, so the
        login appears to work and the next request has no session.
        ``TestClient`` keeps the cookie anyway (httpx does not apply the
        rule), which is why the mistake passes a test suite. It is not a
        production-only rule because the cookie is lost in development
        too.

        Returns:
            Self: The settings, unchanged.

        Raises:
            ValueError: When ``SESSION_COOKIE_SAMESITE="none"`` and
                ``SESSION_COOKIE_SECURE=False``; the settings fail to load.
        """
        if self.SESSION_COOKIE_SAMESITE == "none" and not self.SESSION_COOKIE_SECURE:
            raise ValueError(
                "SESSION_COOKIE_SAMESITE=none requires SESSION_COOKIE_SECURE=true: "
                "browsers drop a SameSite=None cookie without Secure"
            )
        return self

    def production_violations(self) -> list[str]:
        """Refuse a session cookie without ``Secure`` or ``HttpOnly`` in production.

        * ``SESSION_COOKIE_SECURE=False`` lets the browser send the session
          id over plain HTTP, where anyone on the path reads it;
        * ``SESSION_COOKIE_HTTPONLY=False`` hands the session id to every
          script on the page, so one XSS steals the session.

        ``SameSite=none`` without ``Secure`` is refused at construction in
        every environment (see ``_check_samesite_none_needs_secure``), so
        it never reaches this list.

        Returns:
            list[str]: The parent's entries plus one per flag turned off.
        """
        violations: list[str] = super().production_violations()
        if not self.SESSION_COOKIE_SECURE:
            violations.append(
                "SESSION_COOKIE_SECURE: off, so the session cookie travels over "
                "plain HTTP"
            )
        if not self.SESSION_COOKIE_HTTPONLY:
            violations.append(
                "SESSION_COOKIE_HTTPONLY: off, so page scripts (and any XSS) can "
                "read the session cookie"
            )
        return violations

    def session_cookie_kwargs(self) -> SessionCookieKwargs:
        """Map these settings onto ``Response.set_cookie`` keyword arguments.

        Carries the cookie name as ``key``, so the call site passes only
        the session id::

            response.set_cookie(value=plaintext, **settings.session_cookie_kwargs())

        ``max_age`` tracks ``SESSION_TTL_SECONDS``, the same lifetime the
        store gives the session.

        Returns:
            SessionCookieKwargs: ``key``, ``max_age``, ``path``,
            ``domain``, ``secure``, ``httponly`` and ``samesite``, typed
            so mypy checks the splat against Starlette's signature.
        """
        return {
            "key": self.SESSION_COOKIE_NAME,
            "max_age": self.SESSION_TTL_SECONDS,
            "path": self.SESSION_COOKIE_PATH,
            "domain": self.SESSION_COOKIE_DOMAIN,
            "secure": self.SESSION_COOKIE_SECURE,
            "httponly": self.SESSION_COOKIE_HTTPONLY,
            "samesite": self.SESSION_COOKIE_SAMESITE,
        }

    def session_cookie_delete_kwargs(self) -> SessionCookieDeleteKwargs:
        """Map these settings onto ``Response.delete_cookie`` keyword arguments.

        A browser only drops a cookie when the deleting ``Set-Cookie``
        names the same ``path`` and ``domain`` it was set with, so both
        come from the same fields :meth:`session_cookie_kwargs` reads,
        together with the ``Secure`` / ``HttpOnly`` / ``SameSite``
        attributes::

            response.delete_cookie(**settings.session_cookie_delete_kwargs())

        Returns:
            SessionCookieDeleteKwargs: ``key``, ``path``, ``domain``,
            ``secure``, ``httponly`` and ``samesite``.
        """
        return {
            "key": self.SESSION_COOKIE_NAME,
            "path": self.SESSION_COOKIE_PATH,
            "domain": self.SESSION_COOKIE_DOMAIN,
            "secure": self.SESSION_COOKIE_SECURE,
            "httponly": self.SESSION_COOKIE_HTTPONLY,
            "samesite": self.SESSION_COOKIE_SAMESITE,
        }


class WebSocketSettings(BaseAppSettings):
    """WebSocket router configuration.

    Consumed by :func:`tempest_fastapi_sdk.make_websocket_router` and
    :class:`tempest_fastapi_sdk.WebSocketHub`. Defaults are tuned for
    typical browser ↔ FastAPI deployments — heartbeats every 30s,
    drop after 60s without pong, five concurrent connections per
    user.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        WS_HEARTBEAT_SECONDS (int): How often the server sends a ping frame.
            Default: ``30``.
        WS_HEARTBEAT_TIMEOUT_SECONDS (int): Max ping-to-pong delay before
            force-close. Default: ``60``.
        WS_MAX_CONNECTIONS_PER_USER (int): Cap on concurrent connections per
            user. Default: ``5``.
        WS_MAX_MESSAGE_BYTES (int): Reject inbound frames larger than this.
            Default: ``65536``.
    """

    WS_HEARTBEAT_SECONDS: int = Field(
        default=30,
        ge=1,
        title="Heartbeat interval (seconds)",
        description=(
            'How often the server sends a ``{"type": "ping"}`` frame '
            "to keep the connection alive through HTTP proxies that "
            "close idle sockets. Pair with "
            "``WS_HEARTBEAT_TIMEOUT_SECONDS`` so a stuck peer is "
            "evicted instead of held open forever."
        ),
        examples=[15, 30, 60],
    )
    WS_HEARTBEAT_TIMEOUT_SECONDS: int = Field(
        default=60,
        ge=1,
        title="Heartbeat timeout (seconds)",
        description=(
            "Maximum delay between the server's ``ping`` and the "
            "matching client ``pong`` before the connection is "
            "force-closed with WebSocket code ``4408``."
        ),
        examples=[30, 60, 120],
    )
    WS_MAX_CONNECTIONS_PER_USER: int = Field(
        default=5,
        ge=1,
        title="Max concurrent connections per user",
        description=(
            "Cap on how many WebSocket connections the same authenticated "
            "user may hold open at once. The oldest connection is closed "
            "with code ``4429`` when the cap is exceeded."
        ),
        examples=[3, 5, 20],
    )
    WS_MAX_MESSAGE_BYTES: int = Field(
        default=64 * 1024,
        ge=1,
        title="Max incoming frame size (bytes)",
        description=(
            "Reject inbound frames larger than this — protects the "
            "process from memory-exhaustion attacks via oversized "
            "messages. The connection is closed with code ``1009`` "
            "(message too big)."
        ),
        examples=[4 * 1024, 64 * 1024, 1024 * 1024],
    )


class GenAISettings(BaseAppSettings):
    """Where model weights live, and whether loads may use the network.

    The genai loaders read these three variables **as defaults**: an
    argument passed to a loader always wins, so a service pins the cache
    and the offline switch once — compose, chart, systemd unit — and a
    call that needs something different still says so per model.

    ```python
    from tempest_fastapi_sdk import BaseAppSettings, GenAISettings


    class Settings(GenAISettings, BaseAppSettings):
        pass
    ```

    ```bash
    # .env — read by the loaders even without the class above
    GENAI_CACHE_DIR=/models      # survives a container restart
    GENAI_OFFLINE=true           # never reach the Hub at load time
    GENAI_HF_TOKEN=hf_xxx        # gated repos, and no anonymous rate limit
    ```

    Declaring the class is what makes the values typed, documented and
    visible in `tempest check-config`; the loaders themselves read the
    environment directly, so a service that never declares it still gets
    the same behaviour.

    Attributes:
        GENAI_CACHE_DIR (str | None): Weight cache directory. ``None``
            keeps the ``huggingface_hub`` default (``$HF_HOME/hub``, else
            ``~/.cache/huggingface/hub``). Default: ``None``.
        GENAI_OFFLINE (bool): Load from that cache without touching the
            network. Default: ``False``.
        GENAI_HF_TOKEN (SecretStr | None): Hub token for gated or private
            repositories. Default: ``None``.
    """

    GENAI_CACHE_DIR: str | None = Field(
        default=None,
        title="Model weight cache directory",
        description=(
            "Where downloaded weights are written and read back from. "
            "``None`` uses the ``huggingface_hub`` default. Point it at a "
            "mounted volume in a container, or every restart re-downloads "
            "the model."
        ),
        examples=["/models", "/var/lib/models"],
    )
    GENAI_OFFLINE: bool = Field(
        default=False,
        title="Offline model loading",
        description=(
            "Load weights from the cache and never reach the Hub — what an "
            "air-gapped or deploy-frozen host wants. It also silences the "
            "Hub's anonymous rate-limit warning, which is printed by the "
            "revision check, not by a download."
        ),
        examples=[True, False],
    )
    GENAI_HF_TOKEN: SecretStr | None = Field(
        default=None,
        title="HuggingFace Hub token",
        description=(
            "Token for gated or private repositories. Without it downloads "
            "are anonymous and rate-limited."
        ),
        examples=["hf_xxx"],
    )


class HostedGenAISettings(BaseAppSettings):
    """Keys, endpoints and models of the hosted generation providers.

    Kept apart from :class:`GenAISettings`, which is about local weights: a
    service that only calls a hosted API has no cache directory to declare,
    and one that runs both composes the two.

    Each ``*_kwargs()`` returns what the matching backend's constructor
    takes, so building it is a splat::

        AnthropicGenerator(**settings.anthropic_kwargs())
        OpenAICompatGenerator(**settings.openai_kwargs())
        OpenAICompatGenerator(**settings.deepseek_kwargs())
        OpenAICompatGenerator(**settings.gemini_kwargs())
        OpenAICompatSpeech(**settings.openai_speech_kwargs())

    And :meth:`hosted_kwargs` picks the provider from the model id, for a
    service that should change provider by changing one model variable::

        hosted_generator(**settings.hosted_kwargs("claude-haiku-5-5"))

    A service that wants the provider, the key and the API root stated
    explicitly — one provider for every model it calls, chosen in ``.env``
    rather than inferred from a model id — sets ``GENAI_PROVIDER``,
    ``GENAI_API_KEY`` and, optionally, ``GENAI_BASE_URL``. With
    ``GENAI_PROVIDER`` set, :meth:`hosted_kwargs` uses that provider for every
    model, takes ``GENAI_API_KEY`` (falling back to the provider's own
    ``*_API_KEY``) and ``GENAI_BASE_URL`` (falling back to the provider's own
    ``*_BASE_URL``), and refuses a model id whose prefix names a different
    provider instead of switching silently. Unset, nothing changes: the
    provider still comes from the model id.

    The mapping is also where the per-provider wire differences live: the
    OpenAI kwargs send ``max_new_tokens`` as ``max_completion_tokens`` (the
    OpenAI spec marks ``max_tokens`` deprecated) and ask for JSON with
    ``json_schema``; the DeepSeek kwargs keep ``max_tokens`` and use
    ``json_object``, the only JSON mode DeepSeek documents
    (https://api-docs.deepseek.com/guides/json_mode).

    An empty key is not rejected here — a service may configure one provider
    and not the others — but the backend constructor raises ``ValueError``
    on it, and :meth:`openai_kwargs` raises when ``OPENAI_MODEL`` is unset
    (:meth:`openai_speech_kwargs` when ``OPENAI_STT_MODEL`` is).

    Each attribute is also the name of the environment variable that sets it
    (case-sensitive, no prefix).

    Attributes:
        ANTHROPIC_API_KEY (SecretStr): Anthropic API key. Default: ``""``.
        ANTHROPIC_BASE_URL (str): API root; ``/v1/messages`` is appended.
            Default: ``"https://api.anthropic.com"``.
        ANTHROPIC_MODEL (str): Model id. Default: ``"claude-opus-5-5"``.
        OPENAI_API_KEY (SecretStr): OpenAI API key. Default: ``""``.
        OPENAI_BASE_URL (str): API root; ``/chat/completions`` is appended.
            Default: ``"https://api.openai.com/v1"``.
        OPENAI_MODEL (str): Model id. No default: OpenAI model ids are not
            hard-coded in this SDK. Default: ``""``.
        OPENAI_STT_MODEL (str): Transcription model id for
            ``OpenAICompatSpeech``, sent to the same ``OPENAI_BASE_URL`` with
            the same ``OPENAI_API_KEY``. No default. Default: ``""``.
        DEEPSEEK_API_KEY (SecretStr): DeepSeek API key. Default: ``""``.
        DEEPSEEK_BASE_URL (str): API root. Default:
            ``"https://api.deepseek.com"``.
        DEEPSEEK_MODEL (str): Model id. Default: ``"deepseek-flash"``.
        GOOGLE_API_KEY (SecretStr): Gemini API key. Default: ``""``.
        GOOGLE_BASE_URL (str): Gemini's OpenAI-compatible API root;
            ``/chat/completions`` is appended. Default:
            ``"https://generativelanguage.googleapis.com/v1beta/openai"``.
        GOOGLE_MODEL (str): Model id. No default: Gemini model ids are not
            hard-coded in this SDK. Default: ``""``.
        GENAI_PROVIDER (Literal["anthropic", "openai", "google", "deepseek"] | None):
            The one provider every model goes to. ``None`` (or empty in
            ``.env``) keeps resolving the provider from each model id.
            Default: ``None``.
        GENAI_API_KEY (SecretStr): Key for ``GENAI_PROVIDER``; empty falls back to
            that provider's ``*_API_KEY``. Default: ``""``.
        GENAI_BASE_URL (str): API root for ``GENAI_PROVIDER``; empty falls
            back to that provider's ``*_BASE_URL``. Default: ``""``.
    """

    GENAI_PROVIDER: Literal["anthropic", "openai", "google", "deepseek"] | None = Field(
        default=None,
        title="Hosted provider",
        description=(
            "The single provider every model is sent to. Unset keeps "
            "resolving the provider from the model id. The same values as "
            "``genai.HOSTED_PROVIDERS``, written out so settings never "
            "import ``genai``."
        ),
        examples=[None, "anthropic", "openai", "google", "deepseek"],
    )
    GENAI_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="Hosted provider API key",
        description=(
            "Key sent to ``GENAI_PROVIDER``. Empty falls back to that "
            "provider's own ``*_API_KEY``."
        ),
        examples=["", "sk-..."],
    )
    GENAI_BASE_URL: str = Field(
        default="",
        title="Hosted provider API root",
        description=(
            "API root of ``GENAI_PROVIDER``. Empty falls back to that "
            "provider's own ``*_BASE_URL``."
        ),
        examples=["", "https://api.openai.com/v1"],
    )
    ANTHROPIC_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="Anthropic API key",
        description="Sent as the ``x-api-key`` header of the Messages API.",
        examples=["", "sk-ant-..."],
    )
    ANTHROPIC_BASE_URL: str = Field(
        default="https://api.anthropic.com",
        title="Anthropic API root",
        description="Requests go to ``{ANTHROPIC_BASE_URL}/v1/messages``.",
        examples=["https://api.anthropic.com"],
    )
    ANTHROPIC_MODEL: str = Field(
        default="claude-opus-5-5",
        title="Anthropic model",
        description="Model id passed to ``AnthropicGenerator``.",
        examples=["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
    )
    OPENAI_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="OpenAI API key",
        description="Sent as ``Authorization: Bearer``.",
        examples=["", "sk-..."],
    )
    OPENAI_BASE_URL: str = Field(
        default="https://api.openai.com/v1",
        title="OpenAI API root",
        description="Requests go to ``{OPENAI_BASE_URL}/chat/completions``.",
        examples=["https://api.openai.com/v1"],
    )
    OPENAI_MODEL: str = Field(
        default="",
        title="OpenAI model",
        description=(
            "Model id passed to ``OpenAICompatGenerator``. Required by "
            "``openai_kwargs()``; there is no default."
        ),
        examples=[""],
    )
    OPENAI_STT_MODEL: str = Field(
        default="",
        title="OpenAI transcription model",
        description=(
            "Model id passed to ``OpenAICompatSpeech``, called at "
            "``{OPENAI_BASE_URL}/audio/transcriptions``. Required by "
            "``openai_speech_kwargs()``; there is no default."
        ),
        examples=["", "base"],
    )
    DEEPSEEK_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="DeepSeek API key",
        description="Sent as ``Authorization: Bearer``.",
        examples=["", "sk-..."],
    )
    DEEPSEEK_BASE_URL: str = Field(
        default="https://api.deepseek.com",
        title="DeepSeek API root",
        description="Requests go to ``{DEEPSEEK_BASE_URL}/chat/completions``.",
        examples=["https://api.deepseek.com"],
    )
    DEEPSEEK_MODEL: str = Field(
        default="deepseek-flash",
        title="DeepSeek model",
        description="Model id passed to ``OpenAICompatGenerator``.",
        examples=["deepseek-flash", "deepseek-v4-pro"],
    )
    GOOGLE_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="Gemini API key",
        description=(
            "Sent as ``Authorization: Bearer`` to the OpenAI-compatible endpoint."
        ),
        examples=["", "AIza..."],
    )
    GOOGLE_BASE_URL: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta/openai",
        title="Gemini OpenAI-compatible API root",
        description=(
            "Requests go to ``{GOOGLE_BASE_URL}/chat/completions``. The same "
            "value as ``genai.DEFAULT_GOOGLE_OPENAI_URL``, written out so "
            "settings never import ``genai``."
        ),
        examples=["https://generativelanguage.googleapis.com/v1beta/openai"],
    )
    GOOGLE_MODEL: str = Field(
        default="",
        title="Gemini model",
        description=(
            "Model id passed to ``OpenAICompatGenerator``. Required by "
            "``gemini_kwargs()``; there is no default."
        ),
        examples=[""],
    )

    @field_validator("GENAI_PROVIDER", mode="before")
    @classmethod
    def _blank_provider_is_unset(cls, value: object) -> object:
        """Read an empty or blank ``GENAI_PROVIDER`` as unset.

        ``GENAI_PROVIDER=`` in a ``.env`` arrives as ``""``, which the
        literal would reject; documenting the key empty must mean "resolve
        from the model id", as it does when the key is absent.

        Args:
            value (object): The raw configured value.

        Returns:
            object: ``None`` for an empty or blank string, the stripped
            string otherwise (the literal check then decides).
        """
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    def _provider_credentials(
        self,
    ) -> dict[Literal["anthropic", "openai", "google", "deepseek"], tuple[str, str]]:
        """Map each provider to its own key and API root.

        Returns:
            dict[Literal["anthropic", "openai", "google", "deepseek"], tuple[str, str]]:
            ``(api_key, base_url)`` by provider.
        """
        return {
            "anthropic": (
                self.ANTHROPIC_API_KEY.get_secret_value(),
                self.ANTHROPIC_BASE_URL,
            ),
            "openai": (self.OPENAI_API_KEY.get_secret_value(), self.OPENAI_BASE_URL),
            "google": (self.GOOGLE_API_KEY.get_secret_value(), self.GOOGLE_BASE_URL),
            "deepseek": (
                self.DEEPSEEK_API_KEY.get_secret_value(),
                self.DEEPSEEK_BASE_URL,
            ),
        }

    def genai_effective_api_key(self) -> str:
        """The key ``GENAI_PROVIDER`` will be called with.

        Returns:
            str: ``GENAI_API_KEY``, or the provider's own ``*_API_KEY`` when
            it is empty; ``""`` when ``GENAI_PROVIDER`` is unset.
        """
        if self.GENAI_PROVIDER is None:
            return ""
        return (
            self.GENAI_API_KEY.get_secret_value()
            or self._provider_credentials()[self.GENAI_PROVIDER][0]
        )

    def production_violations(self) -> list[str]:
        """Refuse a chosen provider with no key to call it.

        A service that never sets ``GENAI_PROVIDER`` is not affected: the
        per-provider keys may stay empty for the providers it does not use.

        Returns:
            list[str]: The parent's entries plus one when ``GENAI_PROVIDER``
            is set and neither ``GENAI_API_KEY`` nor the provider's own
            ``*_API_KEY`` holds a key.
        """
        violations: list[str] = super().production_violations()
        if self.GENAI_PROVIDER is not None and not self.genai_effective_api_key():
            own = f"{self.GENAI_PROVIDER.upper()}_API_KEY"
            violations.append(
                f"GENAI_API_KEY: empty with GENAI_PROVIDER={self.GENAI_PROVIDER} "
                f"(and {own} empty too)"
            )
        return violations

    def anthropic_kwargs(self) -> AnthropicKwargs:
        """Map these settings onto ``AnthropicGenerator``.

        Returns:
            AnthropicKwargs: ``model``, ``api_key`` and ``base_url``.
        """
        return {
            "model": self.ANTHROPIC_MODEL,
            "api_key": self.ANTHROPIC_API_KEY.get_secret_value(),
            "base_url": self.ANTHROPIC_BASE_URL,
        }

    def openai_kwargs(self) -> OpenAIKwargs:
        """Map these settings onto ``OpenAICompatGenerator`` for OpenAI.

        Returns:
            OpenAIKwargs: ``model``, ``api_key``, ``base_url``,
            ``provider="openai"``, ``max_tokens_field="max_completion_tokens"``
            and ``structured_output="json_schema"``.

        Raises:
            ValueError: When ``OPENAI_MODEL`` is empty.
        """
        if not self.OPENAI_MODEL:
            raise ValueError(
                "OPENAI_MODEL is empty; set it to the OpenAI model id to call.",
            )
        return {
            "model": self.OPENAI_MODEL,
            "api_key": self.OPENAI_API_KEY.get_secret_value(),
            "base_url": self.OPENAI_BASE_URL,
            "provider": "openai",
            "max_tokens_field": "max_completion_tokens",
            "structured_output": "json_schema",
        }

    def openai_speech_kwargs(self) -> OpenAISpeechKwargs:
        """Map these settings onto ``OpenAICompatSpeech``.

        The key and the API root are the ones :meth:`openai_kwargs` uses
        (``OPENAI_API_KEY``, ``OPENAI_BASE_URL``); only the model differs,
        because a server serves one transcription model and one chat model
        under different ids.

        Returns:
            OpenAISpeechKwargs: ``model`` (``OPENAI_STT_MODEL``), ``api_key``,
            ``base_url`` and ``provider="openai"``.

        Raises:
            ValueError: When ``OPENAI_STT_MODEL`` is empty.
        """
        if not self.OPENAI_STT_MODEL:
            raise ValueError(
                "OPENAI_STT_MODEL is empty; set it to the transcription model "
                "id the server serves.",
            )
        return {
            "model": self.OPENAI_STT_MODEL,
            "api_key": self.OPENAI_API_KEY.get_secret_value(),
            "base_url": self.OPENAI_BASE_URL,
            "provider": "openai",
        }

    def deepseek_kwargs(self) -> DeepSeekKwargs:
        """Map these settings onto ``OpenAICompatGenerator`` for DeepSeek.

        Returns:
            DeepSeekKwargs: ``model``, ``api_key``, ``base_url``,
            ``provider="deepseek"``, ``structured_output="json_object"`` and
            ``effort_field=None`` (DeepSeek does not document
            ``reasoning_effort``, so ``effort`` is not sent, as with
            ``hosted_generator``) and ``accepts_documents=False`` (no PDF
            input documented, see ``genai.supports_documents``).
        """
        return {
            "model": self.DEEPSEEK_MODEL,
            "api_key": self.DEEPSEEK_API_KEY.get_secret_value(),
            "base_url": self.DEEPSEEK_BASE_URL,
            "provider": "deepseek",
            "structured_output": "json_object",
            "effort_field": None,
            "accepts_documents": False,
        }

    def gemini_kwargs(self) -> GeminiKwargs:
        """Map these settings onto ``OpenAICompatGenerator`` for Gemini.

        Returns:
            GeminiKwargs: ``model``, ``api_key``, ``base_url``,
            ``provider="google"``, ``structured_output="json_schema"``,
            ``effort_values=GOOGLE_EFFORT_VALUES`` and
            ``accepts_documents=False`` (no PDF input documented on the
            OpenAI-compatible endpoint, see ``genai.supports_documents``).

        Raises:
            ValueError: When ``GOOGLE_MODEL`` is empty.
        """
        from tempest_fastapi_sdk.genai.providers import GOOGLE_EFFORT_VALUES

        if not self.GOOGLE_MODEL:
            raise ValueError(
                "GOOGLE_MODEL is empty; set it to the Gemini model id to call.",
            )
        return {
            "model": self.GOOGLE_MODEL,
            "api_key": self.GOOGLE_API_KEY.get_secret_value(),
            "base_url": self.GOOGLE_BASE_URL,
            "provider": "google",
            "structured_output": "json_schema",
            "effort_values": GOOGLE_EFFORT_VALUES,
            "accepts_documents": False,
        }

    def hosted_kwargs(
        self,
        model: str,
        *,
        provider: str | None = None,
    ) -> HostedGenAIKwargs:
        """Map these settings onto ``hosted_generator`` for ``model``.

        Without ``GENAI_PROVIDER``, the provider comes from ``provider`` or,
        when ``None``, from the model id (``genai.resolve_provider``); the
        key and the API root are that provider's fields here.

        With ``GENAI_PROVIDER`` set, that provider takes every model: the
        key is ``GENAI_API_KEY`` (or the provider's own ``*_API_KEY`` when
        empty) and the API root is ``GENAI_BASE_URL`` (or the provider's own
        ``*_BASE_URL``). A model id whose prefix names another provider, or a
        ``provider`` argument that disagrees, raises instead of switching
        silently; an id with no known prefix (a fine-tune, a model behind an
        OpenAI-compatible server) goes to ``GENAI_PROVIDER``.

        An empty key is returned as is — the generator constructor raises on
        it, as with the other ``*_kwargs``.

        Args:
            model (str): The model id to call.
            provider (str | None): The provider, when the model id does not
                say it (``"anthropic"``, ``"openai"``, ``"google"``,
                ``"deepseek"``).

        Returns:
            HostedGenAIKwargs: ``model``, ``api_key``, ``base_url`` and
            ``provider`` — the keyword arguments of ``hosted_generator``.

        Raises:
            ValueError: When the provider cannot be resolved from ``model``,
                ``provider`` names one this mixin has no fields for, or
                ``model``/``provider`` disagree with ``GENAI_PROVIDER``.
        """
        from tempest_fastapi_sdk.genai.providers import resolve_provider

        credentials = self._provider_credentials()
        chosen = self.GENAI_PROVIDER
        if chosen is not None:
            if provider is not None and provider != chosen:
                raise ValueError(
                    f"provider={provider!r} disagrees with GENAI_PROVIDER={chosen!r}; "
                    "one service calls one hosted provider.",
                )
            try:
                inferred: str | None = resolve_provider(model)
            except ValueError:
                inferred = None
            if inferred is not None and inferred != chosen:
                raise ValueError(
                    f"model {model!r} belongs to {inferred!r} but "
                    f"GENAI_PROVIDER={chosen!r}; set a {chosen} model id or "
                    "change GENAI_PROVIDER.",
                )
            own_key, own_url = credentials[chosen]
            return {
                "model": model,
                "api_key": self.GENAI_API_KEY.get_secret_value() or own_key,
                "base_url": self.GENAI_BASE_URL or own_url,
                "provider": chosen,
            }
        resolved = provider or resolve_provider(model)
        resolved_provider: Literal["anthropic", "openai", "google", "deepseek"]
        match resolved:
            case "anthropic" | "openai" | "google" | "deepseek":
                resolved_provider = resolved
            case _:
                raise ValueError(
                    f"unknown hosted provider {resolved!r}; expected one of "
                    f"{sorted(credentials)}.",
                )
        api_key, base_url = credentials[resolved_provider]
        return {
            "model": model,
            "api_key": api_key,
            "base_url": base_url,
            "provider": resolved_provider,
        }


class OpenPixSettings(BaseAppSettings):
    """OpenPix / Woovi credentials and environment.

    Every other integration with a credential ships a mixin like this one;
    OpenPix did not, so a service repeated the AppID field and the base-URL
    lookup by hand. :meth:`openpix_kwargs` closes that, and it also hides the
    one thing about this API that is easy to get wrong: the AppID travels in
    ``Authorization`` **raw**, with no ``Bearer`` prefix.

    The environment is a string here rather than
    :class:`~tempest_fastapi_sdk.integrations.payment.openpix.OpenPixEnvironmentEnum`
    on purpose: settings must not pull the integrations namespace, which is
    lazy so ``import tempest_fastapi_sdk`` never pays for 373 generated names.
    :meth:`openpix_kwargs` imports the enum when it runs, so the base URL still
    has a single source of truth.

    Deliberately no ``enabled`` property, unlike the push mixins: three of them
    already define one, and a service that takes Pix **and** sends push would
    inherit a collision. Check
    ``bool(settings.OPENPIX_APP_ID.get_secret_value())`` instead.

    Each attribute below is also the name of the environment variable that sets
    it (matched case-sensitively, no prefix).

    Attributes:
        OPENPIX_APP_ID (SecretStr): The AppID issued by OpenPix/Woovi, sent raw in
            ``Authorization``. Default: ``""`` (calls will be rejected).
        OPENPIX_ENVIRONMENT (Literal["production", "sandbox"]): Which API to
            talk to. Default: ``"sandbox"`` — pointing at production by
            accident charges real money, while pointing at sandbox by accident
            fails loudly.
    """

    OPENPIX_APP_ID: SecretStr = Field(
        default=SecretStr(""),
        title="OpenPix AppID",
        description=(
            "AppID issued by OpenPix/Woovi. Sent raw in the ``Authorization`` "
            "header — no ``Bearer`` prefix."
        ),
        examples=["", "Q2xpZW50X0lkX2E1…"],
    )
    OPENPIX_ENVIRONMENT: Literal["production", "sandbox"] = Field(
        default="sandbox",
        title="OpenPix environment",
        description=(
            "Which API to talk to. Sandbox by default: charging real money by "
            "accident is worse than failing against the test host."
        ),
        examples=["sandbox", "production"],
    )

    def openpix_kwargs(self) -> HTTPClientKwargs:
        """Map these settings onto the ``HTTPClient`` the client wraps.

        :class:`~tempest_fastapi_sdk.integrations.payment.openpix.OpenPixClient`
        takes an already-configured ``HTTPClient`` and reads its credentials
        from ``default_headers``, so this returns what that client needs::

            client = OpenPixClient(HTTPClient(**settings.openpix_kwargs()))

        Returns:
            HTTPClientKwargs: ``base_url`` resolved from the environment, plus
            the ``Authorization`` header carrying the AppID.
        """
        from tempest_fastapi_sdk.integrations.payment.openpix.environment import (
            OpenPixEnvironmentEnum,
        )

        environment = OpenPixEnvironmentEnum(self.OPENPIX_ENVIRONMENT)
        return {
            "base_url": environment.base_url,
            "default_headers": {
                "Authorization": self.OPENPIX_APP_ID.get_secret_value()
            },
        }


class MercadoPagoSettings(BaseAppSettings):
    """Mercado Pago credentials.

    Two secrets with different jobs: the access token authenticates *you*
    to Mercado Pago, and the webhook secret authenticates *them* to you.
    Both are here because a service that charges needs both, and leaving
    the second one to be improvised is how an unverified webhook endpoint
    ships.

    Deliberately no environment field, unlike
    :class:`OpenPixSettings`. Measured on the pinned specification: Mercado
    Pago declares a **single** server, ``https://api.mercadopago.com``, so
    what separates a test charge from a real one is which token you hold.
    An environment enum here would suggest a safety net that does not
    exist — and would let someone believe a "sandbox" setting protects them
    while a production token moves real money.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        MERCADOPAGO_ACCESS_TOKEN (SecretStr): The access token, sent as
            ``Authorization: Bearer <token>``. Default: ``""`` (calls will
            be rejected).
        MERCADOPAGO_WEBHOOK_SECRET (SecretStr): The secret that signs incoming
            notifications. Default: ``""`` — and an empty secret makes
            ``verify_signature`` return ``False`` for everything, rather
            than accepting everything.
        MERCADOPAGO_BASE_URL (str): The host :meth:`mercado_pago_kwargs`
            points the client at. Default: ``DEFAULT_BASE_URL``
            (``https://api.mercadopago.com``). Change it only to aim a
            development service at the simulator
            (``tempest mercado-pago fake-api``); anything else in production
            is reported by :meth:`production_violations`, because the access
            token travels to whatever host this names.
    """

    MERCADOPAGO_ACCESS_TOKEN: SecretStr = Field(
        default=SecretStr(""),
        title="Mercado Pago access token",
        description=(
            "Access token issued by Mercado Pago. Sent as "
            "``Authorization: Bearer <token>``. A test token and a "
            "production token differ only in value — the host is the same."
        ),
        examples=["", "APP_USR-1234567890abcdef-…"],
    )
    MERCADOPAGO_WEBHOOK_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Mercado Pago webhook secret",
        description=(
            "Secret from the dashboard used to verify the ``x-signature`` "
            "header on incoming notifications. Empty rejects every "
            "delivery, which is the safe default."
        ),
        examples=[""],
    )
    MERCADOPAGO_BASE_URL: str = Field(
        default="https://api.mercadopago.com",
        title="Mercado Pago API base URL",
        description=(
            "Host the Mercado Pago client calls. Leave the default in "
            "production; point it at ``tempest mercado-pago fake-api`` "
            "(``http://127.0.0.1:8090``) to run a development service "
            "against the offline simulator."
        ),
        examples=["https://api.mercadopago.com", "http://127.0.0.1:8090"],
    )

    def production_violations(self) -> list[str]:
        """Refuse a Mercado Pago host other than the provider's in production.

        Returns:
            list[str]: The parent's entries plus one when
            ``MERCADOPAGO_BASE_URL`` is not ``DEFAULT_BASE_URL`` — the
            access token is sent to that host on every call. Empty is not
            a violation: :meth:`mercado_pago_kwargs` falls back to
            ``DEFAULT_BASE_URL`` for it, so the token goes to the provider.
        """
        from tempest_fastapi_sdk.integrations.payment.mercado_pago.environment import (
            DEFAULT_BASE_URL,
        )

        violations: list[str] = super().production_violations()
        configured: str = self.MERCADOPAGO_BASE_URL or DEFAULT_BASE_URL
        if configured.rstrip("/") != DEFAULT_BASE_URL.rstrip("/"):
            violations.append(
                "MERCADOPAGO_BASE_URL: not the Mercado Pago API host "
                "(the access token is sent there)"
            )
        return violations

    def mercado_pago_kwargs(self) -> HTTPClientKwargs:
        """Map these settings onto the ``HTTPClient`` the client wraps.

        Returns:
            HTTPClientKwargs: ``base_url`` and the ``Authorization`` header,
            ready for::

                client = MercadoPagoClient(
                    HTTPClient(**settings.mercado_pago_kwargs())
                )

        Note the ``Bearer`` prefix — the opposite of OpenPix, which takes
        its AppID raw. Getting that backwards is a 401 on every call, and
        it is exactly the kind of thing this method exists to settle once.

        An empty ``MERCADOPAGO_ACCESS_TOKEN`` sends no ``Authorization``
        header at all: ``Bearer `` with nothing after it is an illegal header
        value that ``httpx`` refuses before sending
        (``httpx.LocalProtocolError``), which made a development service
        pointed at ``tempest mercado-pago fake-api`` fail on every call until
        it set a placeholder token the fake-api never reads.
        """
        from tempest_fastapi_sdk.integrations.payment.mercado_pago.environment import (
            DEFAULT_BASE_URL,
        )

        token = self.MERCADOPAGO_ACCESS_TOKEN.get_secret_value()
        return {
            "base_url": self.MERCADOPAGO_BASE_URL or DEFAULT_BASE_URL,
            "default_headers": {"Authorization": f"Bearer {token}"} if token else {},
        }


class RevenueCatSettings(BaseAppSettings):
    """RevenueCat credentials: two webhook secrets and one API key.

    The webhook secrets authenticate *RevenueCat* to you; the API key
    authenticates *you* to RevenueCat, for the reconciliation read. All three
    are documented on https://www.revenuecat.com/docs/integrations/webhooks
    and https://www.revenuecat.com/docs/api-v1.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        REVENUECAT_WEBHOOK_SECRET (SecretStr): The ``Authorization`` header value
            typed in the dashboard's webhook integration. Default ``""``.
            Empty means the header is not checked; with the signing secret
            empty too, the webhook refuses every delivery rather than accept
            every one.
        REVENUECAT_WEBHOOK_SIGNING_SECRET (SecretStr): The HMAC signing secret,
            when "HMAC webhook signing" is enabled on the integration. Empty
            means signing is not checked; with ``REVENUECAT_WEBHOOK_SECRET``
            empty too, every delivery is refused.
        REVENUECAT_API_KEY (SecretStr): A **secret** API key (``sk_...``) for
            ``GET /v1/subscribers``. Empty disables reconciliation.
        REVENUECAT_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` skips the production check below and lists
            ``"revenuecat"`` in :meth:`disabled_integrations`. Nothing
            else changes: the webhook dependency reads its secrets, not
            this flag, so with both secrets empty it keeps refusing every
            delivery with ``401``. Default: ``True``.
    """

    REVENUECAT_ENABLED: bool = Field(
        default=True,
        title="RevenueCat integration enabled",
        description=(
            "Kill-switch for RevenueCat. ``false`` skips the production "
            "check that refuses empty webhook secrets, for a deployment that "
            "ships before the store integration is configured."
        ),
        examples=[True, False],
    )

    REVENUECAT_WEBHOOK_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="RevenueCat webhook authorization value",
        description=(
            "Value configured as the webhook's authorization header in the "
            "RevenueCat dashboard. Empty skips the header check; with the "
            "signing secret empty too, every delivery is rejected."
        ),
        examples=[""],
    )
    REVENUECAT_WEBHOOK_SIGNING_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="RevenueCat webhook HMAC signing secret",
        description=(
            "Signing secret shown once when HMAC webhook signing is enabled. "
            "Empty skips the signature check."
        ),
        examples=[""],
    )
    REVENUECAT_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="RevenueCat secret API key",
        description=(
            "Secret API key sent as ``Authorization: Bearer <key>`` to the "
            "REST API v1. Never ship it in the app."
        ),
        examples=["", "sk_…"],
    )

    def revenuecat_kwargs(self) -> HTTPClientKwargs:
        """Map these settings onto the ``HTTPClient`` the client wraps.

        Returns:
            HTTPClientKwargs: ``base_url`` and the ``Authorization`` header,
            ready for::

                client = RevenueCatClient(HTTPClient(**settings.revenuecat_kwargs()))
        """
        from tempest_fastapi_sdk.integrations.subscriptions.revenuecat.client import (
            REVENUECAT_API_BASE_URL,
        )

        return {
            "base_url": REVENUECAT_API_BASE_URL,
            "default_headers": {
                "Authorization": f"Bearer {self.REVENUECAT_API_KEY.get_secret_value()}",
                "Accept": "application/json",
            },
        }

    def production_violations(self) -> list[str]:
        """Refuse a production boot that would reject every webhook.

        With both webhook secrets empty the endpoint refuses everything —
        safe, but in production it means every purchase, renewal and
        expiration is answered ``401`` and dropped after RevenueCat's last
        retry. That is an outage, so it fails the boot. Either secret alone
        is a configured service: the webhook dependency checks each filled
        secret and skips an empty one, so HMAC alone (or the header alone)
        authenticates.

        Skipped entirely when ``REVENUECAT_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus one when neither webhook
            secret is set.
        """
        violations: list[str] = super().production_violations()
        if not self.REVENUECAT_ENABLED:
            return violations
        if (
            not self.REVENUECAT_WEBHOOK_SECRET.get_secret_value()
            and not self.REVENUECAT_WEBHOOK_SIGNING_SECRET.get_secret_value()
        ):
            violations.append(
                "REVENUECAT_WEBHOOK_SECRET: empty, so every RevenueCat webhook "
                "is refused"
            )
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"revenuecat"`` when ``REVENUECAT_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"revenuecat"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.REVENUECAT_ENABLED:
            disabled.append("revenuecat")
        return disabled


class HostBridgeSettings(BaseAppSettings):
    """Host control configuration, consumed by ``HostBridge``.

    Compose it into a service's settings and splat
    :meth:`hostbridge_kwargs` into
    :class:`~tempest_fastapi_sdk.hostbridge.HostBridgeConfig`.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    ``HOST_ALLOWED_BASE_PATHS`` has no permissive default on purpose. The
    surface it guards reads the host's disk and, with the write side
    enabled, runs commands as the host user — a bridge that allows
    everything because nobody configured it is the failure worth designing
    against. Empty denies every path.

    Attributes:
        HOST_ALLOWED_BASE_PATHS (list[str]): Directories the file surface may
            reach. Default: ``[]``, which denies everything.
        HOST_POWERSHELL_BINARY (str): PowerShell executable.
            Default: ``"powershell.exe"``.
        HOST_CMD_BINARY (str): ``cmd`` executable. Default: ``"cmd.exe"``.
        HOST_COMMAND_TIMEOUT (int): Seconds a command may run when the caller
            names no timeout. Default: ``30``.
        HOST_MAX_FILE_READ_BYTES (int): Ceiling for a single read.
            Default: ``10485760`` (10 MiB).
        HOST_BRIDGE_URL (str): Origin of a host agent
            (``tempest hostbridge serve``) to forward every call to.
            Default: ``""`` — act on this machine instead.
        HOST_BRIDGE_TOKEN (SecretStr): Shared secret the agent checks. The
            agent reads the same variable, so one value configures both
            sides. Required when ``HOST_BRIDGE_URL`` is set.
    """

    HOST_ALLOWED_BASE_PATHS: list[str] = Field(
        default_factory=list,
        title="Allowed base paths",
        description=(
            "Directories the host file surface may reach. A resolved path "
            "outside every one of them is refused. Empty denies everything."
        ),
        examples=[[], ["/mnt/c/Users/me/Documents"], ["/mnt/c", "/mnt/d"]],
    )
    HOST_POWERSHELL_BINARY: str = Field(
        default="powershell.exe",
        title="PowerShell binary",
        description=(
            "Executable used for PowerShell commands. ``powershell.exe`` "
            "reaches the Windows host from WSL; ``pwsh`` is PowerShell Core."
        ),
        examples=["powershell.exe", "pwsh"],
    )
    HOST_CMD_BINARY: str = Field(
        default="cmd.exe",
        title="cmd binary",
        description="Executable used for ``cmd`` commands.",
        examples=["cmd.exe"],
    )
    HOST_COMMAND_TIMEOUT: int = Field(
        default=30,
        ge=1,
        title="Default command timeout",
        description=(
            "Seconds a host command may run when the caller names no "
            "timeout of its own. The process is killed when it is reached."
        ),
        examples=[30, 120],
    )
    HOST_MAX_FILE_READ_BYTES: int = Field(
        default=10 * 1024 * 1024,
        ge=1,
        title="Maximum file read size",
        description=(
            "Ceiling for a single text or PDF read, in bytes. This is a "
            "text reader — the cap is what keeps one request from pinning "
            "the process's memory."
        ),
        examples=[10 * 1024 * 1024, 1024 * 1024],
    )
    HOST_BRIDGE_URL: str = Field(
        default="",
        title="Host agent URL",
        description=(
            "Origin of the host agent (``tempest hostbridge serve``) a "
            "service inside a container forwards every host call to. Empty "
            "acts on the machine this process runs on."
        ),
        examples=["", "http://host.docker.internal:8765"],
    )
    HOST_BRIDGE_TOKEN: SecretStr = Field(
        default=SecretStr(""),
        title="Host agent token",
        description=(
            "Shared secret sent to the host agent in ``X-Token``. The agent "
            "reads the same variable. Required when ``HOST_BRIDGE_URL`` is "
            "set; held as ``SecretStr`` so it never prints."
        ),
        examples=["<output of tempest secrets generate>"],
    )

    @model_validator(mode="after")
    def _require_host_bridge_token(self) -> Self:
        """Refuse an agent URL configured without the token it needs.

        Returns:
            Self: The validated settings, unchanged.

        Raises:
            ValueError: When ``HOST_BRIDGE_URL`` is set and
                ``HOST_BRIDGE_TOKEN`` is empty — every call would answer
                ``HOST_BRIDGE_UNAUTHORIZED``, so the boot is the place to say so.
        """
        if self.HOST_BRIDGE_URL.strip() and not (
            self.HOST_BRIDGE_TOKEN.get_secret_value().strip()
        ):
            raise ValueError(
                "HOST_BRIDGE_URL is set but HOST_BRIDGE_TOKEN is empty: the "
                "host agent refuses every request without its shared secret."
            )
        return self

    def hostbridge_kwargs(self) -> HostBridgeKwargs:
        """Map these settings onto :class:`HostBridgeConfig` kwargs.

        Returns:
            HostBridgeKwargs: Keyword arguments ready to splat into
            ``HostBridgeConfig(**settings.hostbridge_kwargs())``.
        """
        return {
            "allowed_base_paths": tuple(self.HOST_ALLOWED_BASE_PATHS),
            "powershell_binary": self.HOST_POWERSHELL_BINARY,
            "cmd_binary": self.HOST_CMD_BINARY,
            "default_command_timeout": self.HOST_COMMAND_TIMEOUT,
            "max_file_read_bytes": self.HOST_MAX_FILE_READ_BYTES,
        }

    def remote_hostbridge_kwargs(self) -> RemoteHostBridgeKwargs:
        """Map these settings onto :class:`RemoteHostBridge` kwargs.

        Returns:
            RemoteHostBridgeKwargs: Keyword arguments ready to splat into
            ``RemoteHostBridge(**settings.remote_hostbridge_kwargs())``.
        """
        return {
            "base_url": self.HOST_BRIDGE_URL,
            "token": self.HOST_BRIDGE_TOKEN.get_secret_value(),
            "default_command_timeout": self.HOST_COMMAND_TIMEOUT,
        }


__all__: list[str] = [
    "SPOOFABLE_IP_HEADERS",
    "AppEnvironment",
    "AuthSettings",
    "CORSSettings",
    "DatabaseSettings",
    "EmailSettings",
    "EnvironmentSettings",
    "FirebaseSettings",
    "GenAISettings",
    "HostBridgeSettings",
    "HostedGenAISettings",
    "JWTSettings",
    "LogSettings",
    "MercadoPagoSettings",
    "MinIOSettings",
    "OAuthSettings",
    "OpenPixSettings",
    "PushSettings",
    "RabbitMQSettings",
    "RedisSettings",
    "ServerSettings",
    "SessionSettings",
    "StorageSettings",
    "TaskIQSettings",
    "TokenSettings",
    "UploadSettings",
    "WebPushSettings",
    "WebSocketSettings",
]
