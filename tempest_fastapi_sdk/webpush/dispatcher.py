"""VAPID-authenticated Web Push dispatcher built on ``pywebpush``.

The endpoint a dispatch targets was chosen by a browser subscriber, so the
request is treated as untrusted egress: the endpoint host must resolve only
to public addresses (the same policy as
:class:`~tempest_fastapi_sdk.genai.rag.ContentExtractor`), the connection
goes to the address that passed the check rather than to a second lookup,
redirects are never followed, and every request carries a timeout.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit, urlunsplit

from tempest_fastapi_sdk.utils._egress import (
    NonPublicAddressError,
    Resolver,
    pin_public_address,
    system_resolver,
)
from tempest_fastapi_sdk.utils.vapid import check_vapid_subject
from tempest_fastapi_sdk.webpush.schemas import (
    WebPushPayloadSchema,
    WebPushSubscriptionSchema,
)

if TYPE_CHECKING:
    import requests
    from urllib3 import ProxyManager

logger = logging.getLogger(__name__)

_GONE_STATUSES: Final[frozenset[int]] = frozenset({404, 410})
"""Statuses every push service uses to say a subscription is dead."""

_WNS_HOST_SUFFIX: Final[str] = "notify.windows.com"
"""Host suffix of WNS, Microsoft's push service — the one Edge subscribes to."""

DEFAULT_WEBPUSH_TIMEOUT: Final[float] = 10.0
"""Seconds a dispatch waits to connect and, separately, for each read."""

DEFAULT_PRUNE_AFTER_DNS_REFUSALS: Final[int] = 3
"""Consecutive DNS-decided refusals after which ``send_many`` prunes."""

DEFAULT_DNS_REFUSAL_WINDOW_SECONDS: Final[float] = 3600.0
"""Least time between the first and the pruning DNS refusal of an endpoint."""

MAX_TRACKED_DNS_REFUSALS: Final[int] = 10_000
"""Most endpoints whose DNS refusals one dispatcher counts at once."""

KNOWN_PUSH_SERVICE_HOSTS: Final[tuple[str, ...]] = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "push.services.mozilla.com",
    "web.push.apple.com",
    _WNS_HOST_SUFFIX,
)
"""Hosts (and their subdomains) of the browsers' push services.

Chrome subscribes on ``fcm.googleapis.com`` (``android.googleapis.com`` for
old GCM subscriptions), Firefox on ``updates.push.services.mozilla.com``,
Safari on ``web.push.apple.com`` and Edge on ``*.notify.windows.com``. A DNS
refusal of one of these is a resolver problem of the deployment, never a
subscription that went away, so it is never pruned.
"""

_VAPID_AUDIENCE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^https?://[^/:]+(:\d+)?$", re.IGNORECASE
)
"""Shape of the ``aud`` claim ``py_vapid`` agrees to sign.

Ported from py_vapid's ``Vapid01._base_sign``. ``pywebpush`` builds ``aud``
as ``<scheme>://<netloc>`` of the endpoint, so an endpoint whose ``netloc``
holds a colon outside the port (an IPv6 literal such as
``[2001:db8::1]``, or ``user:password@`` credentials) can never be signed:
``py_vapid`` raises ``Missing 'aud' from claims`` for it on every send.
"""


def _vapid_can_sign_for(scheme: str, netloc: str) -> bool:
    """Say whether ``py_vapid`` would sign the ``aud`` of an endpoint.

    Args:
        scheme (str): The endpoint URL scheme.
        netloc (str): The endpoint URL ``netloc``, as ``pywebpush`` reads it.

    Returns:
        bool: Whether the ``<scheme>://<netloc>`` audience is accepted by
        :data:`_VAPID_AUDIENCE_PATTERN`.
    """
    return _VAPID_AUDIENCE_PATTERN.match(f"{scheme}://{netloc}") is not None


def _decode_browser_key(value: str) -> bytes:
    """Decode one browser key the way ``pywebpush`` does.

    ``pywebpush.WebPusher`` pads with ``b"===="[: len(data) % 4]`` and
    calls :func:`base64.urlsafe_b64decode`; mirroring it exactly keeps
    :func:`_unusable_keys_reason` from disagreeing with the library about
    which keys fail.

    Args:
        value (str): The URL-safe base64 key.

    Returns:
        bytes: The decoded key.

    Raises:
        ValueError: When ``value`` is not decodable (``binascii.Error``).
    """
    data = value.encode("utf-8")
    return base64.urlsafe_b64decode(data + b"===="[: len(data) % 4])


def _unusable_keys_reason(subscription: WebPushSubscriptionSchema) -> str | None:
    """Say why a subscription's keys cannot be encrypted for, if they cannot.

    Called only after ``pywebpush`` raised ``ValueError``, to tell a
    subscriber's broken keys (that subscription's fault, the same on every
    send) from a malformed VAPID private key (the dispatcher's fault, the
    same for every subscription).

    Args:
        subscription (WebPushSubscriptionSchema): The subscription whose
            send failed.

    Returns:
        str | None: ``"p256dh"`` or ``"auth"`` naming the key that cannot
        be used, or ``None`` when both decode and ``p256dh`` is a point on
        P-256.
    """
    from cryptography.hazmat.primitives.asymmetric import ec

    try:
        ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), _decode_browser_key(subscription.keys.p256dh)
        )
    except ValueError:
        return "p256dh"
    try:
        _decode_browser_key(subscription.keys.auth)
    except ValueError:
        return "auth"
    return None


def _is_gone(status: int | None, endpoint: str) -> bool:
    """Decide whether a failed dispatch means the subscription is dead.

    ``404`` and ``410`` are the answers the Web Push standard reserves for
    it, and every other bundled service uses them. WNS does not: when the
    browser was uninstalled, the user signed out of their Microsoft
    account, or the subscription was evicted internally, it answers
    ``400 Bad Request`` with an empty body. Reading that as a transient
    failure leaves the row in the store forever, failing on every send.

    The ``400`` rule is scoped to the WNS host on purpose. A bare
    ``status == 400`` would swallow a legitimate bad request — malformed
    payload, invalid header — from any other service and silently delete a
    live subscription, which is the worse mistake of the two.

    Args:
        status (int | None): HTTP status from the push service, or
            ``None`` when the request never got an answer.
        endpoint (str): The subscription endpoint the dispatch targeted.

    Returns:
        bool: Whether the caller should prune this subscription.
    """
    if status in _GONE_STATUSES:
        return True
    if status != 400:
        return False
    try:
        host = urlsplit(endpoint).netloc
    except ValueError:
        return False
    return host.endswith(_WNS_HOST_SUFFIX)


def _mask_endpoint(endpoint: str) -> str:
    """Return a stable but non-sensitive identifier for an endpoint.

    Keeps the host (useful for routing errors to the right push
    service) and replaces the full path + query with a short SHA-256
    prefix so subscription tokens never reach logs or API responses.

    Args:
        endpoint (str): The full push service URL.

    Returns:
        str: ``<host>/<sha256-prefix>`` or the original string when it
        cannot be parsed.
    """
    try:
        parsed = urlsplit(endpoint)
    except ValueError:
        return "<unparsable-endpoint>"
    host = parsed.netloc or "<unknown-host>"
    digest = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:12]
    return f"{host}/{digest}"


class WebPushError(RuntimeError):
    """Raised when a push delivery attempt fails irrecoverably.

    Attributes:
        status_code (int | None): HTTP status returned by the push
            service, or ``None`` when the failure happened before the
            request was made.
        endpoint (str | None): The subscription endpoint, when known.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        endpoint: str | None = None,
    ) -> None:
        """Initialize the error.

        Args:
            message (str): Human-readable description.
            status_code (int | None): HTTP status, when known.
            endpoint (str | None): Subscription endpoint, when known.
        """
        super().__init__(message)
        self.status_code: int | None = status_code
        self.endpoint: str | None = endpoint


class WebPushGoneError(WebPushError):
    """Raised when a subscription can never be delivered to again.

    Maps to HTTP 404/410 from the push service (and WNS's ``400``). Also
    raised, with ``status_code`` ``None`` and no request sent, when the
    subscription's own ``p256dh`` is not a point on P-256 or its ``auth``
    is not base64url: the payload cannot be encrypted for those keys on any
    attempt (#1041). Receivers should delete the subscription from their
    store and stop attempting delivery.
    """


class WebPushConfigurationError(WebPushError):
    """Raised when the dispatcher's own VAPID configuration cannot sign.

    A configuration fault, not a delivery one: it fails the same way for
    every subscription, so :meth:`WebPushDispatcher.send_many` raises it
    rather than logging it per subscriber. The dispatcher checks the ``sub``
    claim on construction; this covers what that check cannot see, a claim
    changed afterwards, by turning ``py_vapid``'s ``VapidException`` into a
    typed error. A malformed private key is not covered: ``pywebpush``
    raises ``binascii.Error`` (a ``ValueError``) for it, before ``py_vapid``
    signs anything.
    """


class WebPushEndpointRefusedError(WebPushError):
    """Raised when the egress policy refuses a subscription endpoint.

    The endpoint is not an ``https`` URL, or (unless the dispatcher allows
    private networks) it names or resolves to a loopback, private,
    link-local or otherwise non-public address. No request was sent.

    Attributes:
        permanent (bool): ``True`` when the refusal follows from the URL
            itself — the scheme, or a host that is an IP literal — so no
            later attempt can succeed. ``False`` when it follows from a DNS
            answer, which can change: a resolver that maps a real push
            service to an internal proxy refuses every endpoint at once,
            and the store must not lose them all over a configuration slip.
    """

    def __init__(
        self,
        message: str,
        *,
        endpoint: str | None = None,
        permanent: bool,
    ) -> None:
        """Initialize the refusal.

        Args:
            message (str): Human-readable description.
            endpoint (str | None): Subscription endpoint, when known.
            permanent (bool): Whether the URL alone decided the refusal.
        """
        super().__init__(message, endpoint=endpoint)
        self.permanent: bool = permanent


def _require_pywebpush() -> Any:
    """Import :mod:`pywebpush` lazily.

    Returns:
        Any: The ``pywebpush`` module.

    Raises:
        ImportError: When the optional ``[webpush]`` extra is missing.
    """
    try:
        import pywebpush
    except ImportError as exc:
        raise ImportError(
            "Web Push support requires the optional [webpush] extra. "
            "Install with: pip install tempest-fastapi-sdk[webpush]",
        ) from exc
    return pywebpush


def _egress_session(host: str, address: str | None) -> Any:
    """Build the ``requests`` session a single dispatch goes through.

    The session never follows redirects: a push service answers the
    ``POST`` itself, so a ``3xx`` is reported as a failed delivery instead
    of being chased to wherever ``Location`` points. When ``address`` is
    given the request URL carries that validated IP, while the ``Host``
    header, the TLS SNI name and the certificate check keep ``host`` — so a
    DNS answer that changes after the check never reaches the connection.

    Args:
        host (str): The endpoint hostname, used for ``Host``, SNI and the
            certificate match.
        address (str | None): The validated IP to connect to, or ``None``
            to connect to the URL as given.

    Returns:
        Any: A ``requests.Session`` configured as described.
    """
    import requests
    from requests.adapters import HTTPAdapter

    class _PinnedAdapter(HTTPAdapter):
        """Adapter that presents ``host`` for SNI and the certificate match."""

        def init_poolmanager(
            self,
            connections: int,
            maxsize: int,
            block: bool = False,
            **pool_kwargs: Any,
        ) -> None:
            """Create the pool manager with the original hostname pinned.

            Args:
                connections (int): Number of pools to cache.
                maxsize (int): Connections kept per pool.
                block (bool): Whether the pool blocks when exhausted.
                **pool_kwargs (Any): Forwarded to the ``urllib3`` pool manager.
            """
            super().init_poolmanager(
                connections,
                maxsize,
                block,
                server_hostname=host,
                assert_hostname=host,
                **pool_kwargs,
            )

        def proxy_manager_for(self, proxy: str, **proxy_kwargs: Any) -> ProxyManager:
            """Create a proxy manager with the original hostname pinned.

            Args:
                proxy (str): The proxy URL.
                **proxy_kwargs (Any): Forwarded to ``requests``.

            Returns:
                ProxyManager: The ``urllib3`` proxy manager.
            """
            manager: ProxyManager = super().proxy_manager_for(
                proxy,
                server_hostname=host,
                assert_hostname=host,
                **proxy_kwargs,
            )
            return manager

    class _EgressSession(requests.Session):
        """Session that refuses redirects and connects to the pinned IP."""

        def request(  # type: ignore[override]
            self,
            method: str,
            url: str,
            *,
            headers: dict[str, str] | None = None,
            allow_redirects: bool = False,
            **kwargs: Any,
        ) -> requests.Response:
            """Send the request with redirects off and the IP pinned.

            Args:
                method (str): HTTP method.
                url (str): The endpoint URL.
                headers (dict[str, str] | None): Request headers; ``Host``
                    is set to the original hostname when pinning.
                allow_redirects (bool): Ignored — redirects are never
                    followed.
                **kwargs (Any): Forwarded to ``requests.Session.request``.

            Returns:
                requests.Response: The HTTP response.
            """
            merged: dict[str, str] = dict(headers or {})
            if address is not None:
                parts = urlsplit(url)
                literal = f"[{address}]" if ":" in address else address
                netloc = f"{literal}:{parts.port}" if parts.port else literal
                merged["Host"] = parts.netloc.rpartition("@")[2]
                url = urlunsplit(parts._replace(netloc=netloc))
            response: requests.Response = super().request(
                method,
                url,
                headers=merged,
                allow_redirects=False,
                **kwargs,
            )
            return response

    session = _EgressSession()
    if address is not None:
        session.mount("https://", _PinnedAdapter())
    return session


class WebPushDispatcher:
    """Send VAPID-signed Web Push notifications to browser subscribers.

    Wraps the synchronous ``pywebpush`` library in
    :func:`asyncio.to_thread` so dispatch fits the SDK's async-first
    convention. Subscriptions that respond with ``404``/``410`` raise
    :class:`WebPushGoneError` so the caller can prune their store;
    every other failure raises :class:`WebPushError`.

    Attributes:
        vapid_private_key (str): VAPID private key (PEM or base64url
            encoded). MUST match the public key advertised to clients.
        vapid_claims (dict[str, str]): Mandatory JWT claims attached
            to every push. ``sub`` is required (typically
            ``mailto:ops@example.com``).
        ttl_seconds (int): Default time-to-live applied to each push
            (the push service buffers the payload for at most this
            long when the device is offline).
        timeout (float): Seconds each dispatch waits to connect and for
            each read before it fails with :class:`WebPushError`.
        allow_private_networks (bool): Whether endpoints resolving to
            loopback, private, link-local or otherwise non-public
            addresses are dispatched to.
    """

    def __init__(
        self,
        vapid_private_key: str,
        *,
        vapid_subject: str,
        ttl_seconds: int = 60,
        extra_vapid_claims: dict[str, str] | None = None,
        timeout: float = DEFAULT_WEBPUSH_TIMEOUT,
        allow_private_networks: bool = False,
        resolver: Resolver | None = None,
        prune_after_dns_refusals: int | None = DEFAULT_PRUNE_AFTER_DNS_REFUSALS,
        dns_refusal_window_seconds: float = DEFAULT_DNS_REFUSAL_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize the dispatcher.

        Args:
            vapid_private_key (str): VAPID private key.
            vapid_subject (str): The ``sub`` JWT claim. Browsers
                expect either a ``mailto:`` or ``https:`` URI.
            ttl_seconds (int): Default TTL for delivered messages.
            extra_vapid_claims (dict[str, str] | None): Additional
                claims merged into the JWT.
            timeout (float): Connect and read timeout, in seconds, of
                every dispatch.
            allow_private_networks (bool): Skip the public-address check,
                for a self-hosted push service on the internal network.
                Redirects stay disabled and the timeout still applies.
                Only turn this on when subscribers are trusted.
            resolver (Resolver | None): Async hostname → addresses lookup
                used by the public-address check; the first address it
                returns is the one the dispatch connects to. ``None`` uses
                the event loop's ``getaddrinfo``.
            prune_after_dns_refusals (int | None): How many consecutive
                :meth:`send_many` refusals decided by a DNS answer turn an
                endpoint into one :meth:`prune` removes. One such refusal is
                kept, because the answer can change; an endpoint whose host
                keeps resolving to a non-public address (a rebinding
                subscription) is otherwise never removed and costs a lookup
                and a log line on every fan-out. The refusals must also span
                ``dns_refusal_window_seconds``, so three fan-outs in a row
                during a passing resolver problem prune nothing. A delivery
                that goes through resets the count; any other failure (a
                timeout, a lookup error) neither counts nor resets. An
                endpoint listed twice in one call counts once. A host of a
                browser push service (:data:`KNOWN_PUSH_SERVICE_HOSTS`) is
                never pruned this way, since its refusal means the
                deployment's resolver is wrong; a self-hosted push service on
                the internal network is not in that list, so serve it with
                ``allow_private_networks=True`` (nothing is refused then) or
                pass ``None`` here. The counts live in this instance, bounded
                to :data:`MAX_TRACKED_DNS_REFUSALS` endpoints. ``None``
                disables pruning on DNS refusals.
            dns_refusal_window_seconds (float): Least time, in seconds,
                between the first counted refusal and the one that prunes.
            clock (Callable[[], float]): Monotonic time source for the
                window (tests).

        Raises:
            ValueError: When ``prune_after_dns_refusals`` is below 1,
                ``dns_refusal_window_seconds`` is negative, or the ``sub``
                claim (``vapid_subject``, or a ``"sub"`` in
                ``extra_vapid_claims``) is not ``mailto:<email>`` nor
                ``https://<host>`` — the format ``py_vapid`` signs with, so
                the fault surfaces here instead of on the first push (#791).
        """
        if prune_after_dns_refusals is not None and prune_after_dns_refusals < 1:
            raise ValueError("prune_after_dns_refusals must be at least 1")
        if dns_refusal_window_seconds < 0:
            raise ValueError("dns_refusal_window_seconds must not be negative")
        claims: dict[str, str] = {"sub": vapid_subject}
        if extra_vapid_claims:
            claims.update(extra_vapid_claims)
        check_vapid_subject(claims["sub"], name="vapid_subject")
        self.vapid_private_key: str = vapid_private_key
        self.vapid_claims: dict[str, str] = claims
        self.ttl_seconds: int = ttl_seconds
        self.timeout: float = timeout
        self.allow_private_networks: bool = allow_private_networks
        self._resolver: Resolver = resolver or system_resolver
        self.prune_after_dns_refusals: int | None = prune_after_dns_refusals
        self.dns_refusal_window_seconds: float = dns_refusal_window_seconds
        self._clock: Callable[[], float] = clock
        self._dns_refusals: OrderedDict[str, tuple[int, float]] = OrderedDict()

    def _count_dns_refusal(self, endpoint: str) -> bool:
        """Count one DNS-decided refusal and say whether to prune now.

        A host in :data:`KNOWN_PUSH_SERVICE_HOSTS` is never counted: a
        resolver that maps a real push service to an internal address
        refuses every subscription at once, and pruning them would delete
        the whole store over a deployment mistake.

        Args:
            endpoint (str): The refused endpoint.

        Returns:
            bool: ``True`` when the consecutive count reached
            ``prune_after_dns_refusals`` and the refusals span
            ``dns_refusal_window_seconds`` (the entry is then forgotten).
        """
        if self.prune_after_dns_refusals is None:
            return False
        host = (urlsplit(endpoint).hostname or "").lower()
        if any(
            host == known or host.endswith(f".{known}")
            for known in KNOWN_PUSH_SERVICE_HOSTS
        ):
            return False
        now = self._clock()
        count, first = self._dns_refusals.pop(endpoint, (0, now))
        count += 1
        if (
            count >= self.prune_after_dns_refusals
            and now - first >= self.dns_refusal_window_seconds
        ):
            return True
        self._dns_refusals[endpoint] = (count, first)
        while len(self._dns_refusals) > MAX_TRACKED_DNS_REFUSALS:
            self._dns_refusals.popitem(last=False)
        return False

    async def _pin_destination(self, endpoint: str) -> tuple[str, str | None]:
        """Refuse a non-public endpoint and return where to connect.

        Args:
            endpoint (str): The subscription endpoint.

        Returns:
            tuple[str, str | None]: The endpoint hostname and the validated
            IP the dispatch must connect to — ``None`` when the URL is sent
            unchanged (private networks are allowed, or the host is already
            an IP literal).

        Raises:
            WebPushEndpointRefusedError: When the endpoint is not ``https``
                with a host, its origin is one ``py_vapid`` cannot sign an
                ``aud`` claim for (an IPv6 literal, or ``user:password@``
                credentials — see :data:`_VAPID_AUDIENCE_PATTERN`; refused
                permanently even with private networks allowed), or (unless
                private networks are allowed) its IP literal or any resolved
                address is not public.
            WebPushError: When the endpoint host cannot be resolved.
        """
        masked = _mask_endpoint(endpoint)
        try:
            parts = urlsplit(endpoint)
            scheme: str = parts.scheme
            netloc: str = parts.netloc
            host: str | None = parts.hostname
        except ValueError:
            scheme, netloc, host = "", "", None
        if scheme != "https" or not host:
            raise WebPushEndpointRefusedError(
                f"Refused Web Push endpoint {masked}: not an https URL",
                endpoint=endpoint,
                permanent=True,
            )
        address: str | None = None
        if not self.allow_private_networks:
            try:
                address = await pin_public_address(host, self._resolver)
            except NonPublicAddressError as exc:
                raise WebPushEndpointRefusedError(
                    f"Refused Web Push endpoint {masked}: non-public address",
                    endpoint=endpoint,
                    permanent=exc.literal,
                ) from exc
            except OSError as exc:
                raise WebPushError(
                    f"Could not resolve Web Push endpoint {masked}",
                    endpoint=endpoint,
                ) from exc
        if not _vapid_can_sign_for(scheme, netloc):
            raise WebPushEndpointRefusedError(
                f"Refused Web Push endpoint {masked}: VAPID cannot sign for "
                "its origin (an IPv6 literal or credentials in the URL)",
                endpoint=endpoint,
                permanent=True,
            )
        return host, address

    async def check_endpoint(self, endpoint: str) -> None:
        """Apply the egress check a dispatch applies, without sending.

        The same scheme, public-address and ``allow_private_networks``
        rules as :meth:`send`, through the same ``resolver``, so a
        subscription refused here is exactly one :meth:`send` would refuse.
        :func:`~tempest_fastapi_sdk.webpush.make_web_push_router` calls it
        before storing an endpoint; the switch that lets a self-hosted push
        service through stays one switch, on the dispatcher.

        Args:
            endpoint (str): The subscription endpoint to judge.

        Raises:
            WebPushEndpointRefusedError: When the endpoint is refused.
            WebPushError: When the endpoint host cannot be resolved.
        """
        await self._pin_destination(endpoint)

    async def send(
        self,
        subscription: WebPushSubscriptionSchema,
        payload: WebPushPayloadSchema | dict[str, Any] | str | bytes,
        *,
        ttl_seconds: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Send a single push notification.

        Args:
            subscription (WebPushSubscriptionSchema): The recipient.
            payload (WebPushPayloadSchema | dict | str | bytes): The
                notification body. Pydantic models and dicts are
                JSON-encoded; strings/bytes are sent as-is.
            ttl_seconds (int | None): Override
                :attr:`ttl_seconds` for this dispatch.
            headers (dict[str, str] | None): Extra HTTP headers to
                attach to the push request (forwarded to pywebpush).

        Raises:
            WebPushGoneError: When the push service reports the
                subscription as dead — ``404``/``410`` anywhere, plus
                ``400`` from WNS, which is how Edge's push service spells
                it (see :func:`_is_gone`) — or when the subscription's
                ``p256dh``/``auth`` cannot be used to encrypt; no request
                is sent in that case.
            WebPushEndpointRefusedError: When the egress check refuses the
                endpoint (non-public address, not ``https``, or an origin
                ``py_vapid`` cannot sign for, such as an IPv6 literal); no
                request is sent.
            WebPushConfigurationError: When ``py_vapid`` refuses to sign
                the dispatcher's claims (``VapidException``, a ``sub`` it
                does not accept); no request is sent.
            WebPushError: For any other delivery failure, including an
                unresolvable host, a redirect answer, a timeout and a
                connection error.
        """
        pywebpush = _require_pywebpush()
        import requests
        from py_vapid import VapidException

        host, address = await self._pin_destination(subscription.endpoint)

        if isinstance(payload, WebPushPayloadSchema):
            data: str | bytes = payload.to_json()
        elif isinstance(payload, dict):
            data = json.dumps(payload, default=str)
        else:
            data = payload

        sub_info = {
            "endpoint": subscription.endpoint,
            "keys": {
                "p256dh": subscription.keys.p256dh,
                "auth": subscription.keys.auth,
            },
        }
        effective_ttl = ttl_seconds if ttl_seconds is not None else self.ttl_seconds

        def _dispatch() -> None:
            session = _egress_session(host, address)
            try:
                pywebpush.webpush(
                    subscription_info=sub_info,
                    data=data,
                    vapid_private_key=self.vapid_private_key,
                    vapid_claims=dict(self.vapid_claims),
                    ttl=effective_ttl,
                    headers=headers,
                    timeout=self.timeout,
                    requests_session=session,
                )
            except VapidException as exc:
                raise WebPushConfigurationError(
                    f"Web Push cannot sign the VAPID claims: {exc}",
                    endpoint=subscription.endpoint,
                ) from exc
            except requests.RequestException as exc:
                raise WebPushError(
                    f"Web Push delivery failed for "
                    f"{_mask_endpoint(subscription.endpoint)} "
                    f"({type(exc).__name__})",
                    endpoint=subscription.endpoint,
                ) from exc
            except pywebpush.WebPushException as exc:
                status = exc.response.status_code if exc.response is not None else None
                masked = _mask_endpoint(subscription.endpoint)
                if _is_gone(status, subscription.endpoint):
                    raise WebPushGoneError(
                        f"Subscription gone (HTTP {status}) for {masked}",
                        status_code=status,
                        endpoint=subscription.endpoint,
                    ) from exc
                raise WebPushError(
                    f"Web Push delivery failed for {masked} (HTTP {status})",
                    status_code=status,
                    endpoint=subscription.endpoint,
                ) from exc
            except ValueError as exc:
                reason = _unusable_keys_reason(subscription)
                if reason is None:
                    raise
                raise WebPushGoneError(
                    f"Web Push cannot encrypt for "
                    f"{_mask_endpoint(subscription.endpoint)}: the "
                    f"subscription's {reason} key is unusable",
                    endpoint=subscription.endpoint,
                ) from exc
            finally:
                session.close()

        await asyncio.to_thread(_dispatch)

    async def send_many(
        self,
        subscriptions: list[WebPushSubscriptionSchema],
        payload: WebPushPayloadSchema | dict[str, Any] | str | bytes,
        *,
        ttl_seconds: int | None = None,
        headers: dict[str, str] | None = None,
        max_concurrency: int | None = None,
    ) -> list[str]:
        """Fan out a single payload to many subscriptions.

        Dispatches run concurrently via :func:`asyncio.gather`, and a
        failure that belongs to one subscription never stops the others
        (#1041): it is either returned or logged. Only subscriptions that
        can never be delivered are returned — the ones the push service
        reports as dead, the ones whose ``p256dh``/``auth`` keys cannot be
        encrypted for, and the ones the egress check refuses permanently
        (see :attr:`WebPushEndpointRefusedError.permanent`: not ``https``,
        an IP-literal host that is not public, or an origin ``py_vapid``
        cannot sign for, such as an IPv6 literal). The list is what
        :meth:`prune` consumes, so an endpoint that failed for a transient
        reason must not be in it: a refusal decided by a DNS answer is
        logged and kept, because the answer can change -- until it repeats
        ``prune_after_dns_refusals`` times in a row across calls, when the
        endpoint is returned too.

        Args:
            subscriptions (list[WebPushSubscriptionSchema]): Recipients.
            payload: The notification body (same shapes as :meth:`send`).
            ttl_seconds (int | None): Override TTL.
            headers (dict[str, str] | None): Extra HTTP headers.
            max_concurrency (int | None): Cap on dispatches in flight at
                once. ``None`` (the default) keeps the historical
                behaviour of starting every dispatch immediately, which is
                right for one user's handful of devices. A global fan-out
                should pass a bound — every dispatch is a TLS request to a
                push service, and thousands at once earn a rate limit
                rather than a faster send. Values below ``1`` are treated
                as unbounded.

        Returns:
            list[str]: Endpoints whose subscription is gone and should
            be removed from the application's store.

        Raises:
            WebPushConfigurationError: When ``py_vapid`` refuses to sign the
                dispatcher's claims. It fails the same way for every
                subscription, so it is raised rather than logged per
                subscriber like a delivery failure. Before #791 the raw
                ``VapidException`` escaped instead, untyped.
        """
        gone: list[str] = []
        limiter: asyncio.Semaphore | None = (
            asyncio.Semaphore(max_concurrency)
            if max_concurrency is not None and max_concurrency >= 1
            else None
        )

        counted: set[str] = set()

        def _dns_prunes(endpoint: str) -> bool:
            """Count a DNS refusal once per endpoint per call.

            Args:
                endpoint (str): The refused endpoint.

            Returns:
                bool: Whether the endpoint should be pruned now.
            """
            if endpoint in counted:
                return False
            counted.add(endpoint)
            return self._count_dns_refusal(endpoint)

        async def _dispatch(sub: WebPushSubscriptionSchema) -> None:
            try:
                await self.send(sub, payload, ttl_seconds=ttl_seconds, headers=headers)
            except WebPushGoneError:
                gone.append(sub.endpoint)
            except WebPushConfigurationError:
                raise
            except WebPushEndpointRefusedError as exc:
                if exc.permanent or _dns_prunes(sub.endpoint):
                    if sub.endpoint not in gone:
                        gone.append(sub.endpoint)
                    return
                logger.warning(
                    "Web Push send failed for %s: %s",
                    _mask_endpoint(sub.endpoint),
                    exc,
                )
            except WebPushError as exc:
                logger.warning(
                    "Web Push send failed for %s: %s",
                    _mask_endpoint(sub.endpoint),
                    exc,
                )
            else:
                self._dns_refusals.pop(sub.endpoint, None)

        async def _one(sub: WebPushSubscriptionSchema) -> None:
            if limiter is None:
                await _dispatch(sub)
                return
            async with limiter:
                await _dispatch(sub)

        await asyncio.gather(*(_one(sub) for sub in subscriptions))
        return gone


__all__: list[str] = [
    "DEFAULT_DNS_REFUSAL_WINDOW_SECONDS",
    "DEFAULT_PRUNE_AFTER_DNS_REFUSALS",
    "KNOWN_PUSH_SERVICE_HOSTS",
    "MAX_TRACKED_DNS_REFUSALS",
    "WebPushConfigurationError",
    "WebPushDispatcher",
    "WebPushEndpointRefusedError",
    "WebPushError",
    "WebPushGoneError",
]
