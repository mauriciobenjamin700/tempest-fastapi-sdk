"""Webhook signatures — inbound verification + outbound signed delivery."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import Header, Request

from tempest_fastapi_sdk.exceptions.unauthorized import UnauthorizedException
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal
from tempest_fastapi_sdk.utils._egress import (
    NonPublicAddressError,
    Resolver,
    pin_public_address,
    system_resolver,
    tls_name_matches,
)

if TYPE_CHECKING:
    import httpx

# The transient exceptions worth retrying — connection resets, timeouts.
# Guarded so importing this module never requires httpx (the sender takes
# an injected client; a project that uses it already has httpx installed).
try:
    import httpx as _httpx

    _TRANSIENT_ERRORS: tuple[type[Exception], ...] = (_httpx.TransportError,)
    _PERMANENT_TRANSPORT_ERRORS: tuple[type[Exception], ...] = (
        _httpx.LocalProtocolError,
        _httpx.UnsupportedProtocol,
    )
    _INVALID_URL_ERRORS: tuple[type[Exception], ...] = (_httpx.InvalidURL,)
except ImportError:  # pragma: no cover - httpx is an optional dependency
    _TRANSIENT_ERRORS = ()
    _PERMANENT_TRANSPORT_ERRORS = ()
    _INVALID_URL_ERRORS = ()


WEBHOOK_ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})
"""URL schemes :class:`WebhookSender` delivers to while the egress guard is on."""


class _WrongTLSNameError(Exception):
    """Raised internally when a response arrived on another host's TLS session."""


@dataclass(frozen=True, slots=True)
class _Destination:
    """Where one delivery attempt connects, after the egress check.

    Attributes:
        url (httpx.URL): The URL requested; carries the pinned IP when the
            host was a name.
        host_header (str | None): The original ``host[:port]``, sent as
            ``Host`` when the URL was pinned.
        sni_hostname (str | None): The original hostname, used for TLS SNI
            and the certificate check when the URL was pinned.
    """

    url: httpx.URL
    host_header: str | None = None
    sni_hostname: str | None = None


def _timestamp_is_fresh(raw: str, *, max_age_seconds: int) -> bool:
    """Return whether ``raw`` is a unix timestamp within the allowed window.

    A missing or unparseable value is not fresh: the caller asked for the
    check, so a delivery that cannot prove its age fails it. Future
    timestamps are bounded by the same window, which absorbs modest clock
    skew between sender and receiver without accepting an arbitrarily
    post-dated request.

    Args:
        raw (str): The header value, seconds since the epoch.
        max_age_seconds (int): Allowed distance from now, in either
            direction.

    Returns:
        bool: ``True`` when the delivery is recent enough to accept.
    """
    if not raw:
        return False
    try:
        sent_at = float(raw)
    except ValueError:
        return False
    return abs(time.time() - sent_at) <= max_age_seconds


class WebhookSignatureVerifier:
    """Validate HMAC-signed webhook payloads (Stripe/GitHub-style).

    Providers usually compute ``hmac(secret, body)`` with a fixed
    algorithm and ship the digest in a request header (hex or base64).
    This helper centralizes the verification using
    :func:`hmac.compare_digest` (constant time) and exposes a FastAPI
    dependency that reads the raw body without consuming it for the
    route handler.

    Attributes:
        secret (bytes): The shared secret as bytes.
        algorithm (str): The hashlib algorithm name.
        header_name (str): The request header carrying the signature.
        encoding (str): How the signature is encoded — ``"hex"`` or
            ``"base64"``.
        prefix (str): Optional fixed prefix (e.g. ``"sha256="``).
    """

    def __init__(
        self,
        secret: str | bytes,
        *,
        algorithm: str = "sha256",
        header_name: str = "X-Signature",
        encoding: str = "hex",
        prefix: str = "",
    ) -> None:
        """Initialize the verifier.

        Args:
            secret (str | bytes): The shared secret. Strings are
                encoded as UTF-8.
            algorithm (str): hashlib algorithm name (``"sha256"``,
                ``"sha512"``, ...).
            header_name (str): Header carrying the signature.
            encoding (str): ``"hex"`` (default) or ``"base64"``.
            prefix (str): Optional fixed prefix on the header value
                (e.g. ``"sha256="``). Stripped before comparison.

        Raises:
            ValueError: When ``secret`` is empty or only whitespace. An
                HMAC under an empty key is a digest anyone can compute, so
                a verifier built from an unset setting would accept every
                forged delivery; refusing at construction surfaces the
                missing configuration at boot instead.
        """
        if encoding not in {"hex", "base64"}:
            raise ValueError("encoding must be 'hex' or 'base64'")
        if algorithm not in hashlib.algorithms_guaranteed:
            raise ValueError(f"unsupported hashlib algorithm: {algorithm}")
        self.secret: bytes = secret.encode() if isinstance(secret, str) else secret
        if not self.secret.strip():
            raise ValueError("webhook signing secret must not be empty")
        self.algorithm: str = algorithm
        self.header_name: str = header_name
        self.encoding: str = encoding
        self.prefix: str = prefix

    def expected(self, body: bytes) -> str:
        """Return the expected signature for ``body``.

        Args:
            body (bytes): The raw request body to sign.

        Returns:
            str: The signature encoded per :attr:`encoding`.
        """
        mac = hmac.new(self.secret, body, getattr(hashlib, self.algorithm))
        if self.encoding == "hex":
            return mac.hexdigest()
        return base64.b64encode(mac.digest()).decode("ascii")

    def verify(self, body: bytes, signature: str) -> bool:
        """Check ``signature`` against ``body`` in constant time.

        Args:
            body (bytes): The raw request body.
            signature (str): The provider-supplied signature
                (including any configured :attr:`prefix`).

        Returns:
            bool: ``True`` when the signature matches.
        """
        if self.prefix and signature.startswith(self.prefix):
            signature = signature[len(self.prefix) :]
        return constant_time_equal(self.expected(body), signature)

    def dependency(
        self,
        *,
        error_message: str = "Invalid webhook signature",
        timestamp_header: str | None = None,
        max_age_seconds: int = 300,
    ) -> Callable[..., Coroutine[Any, Any, bytes]]:
        """Build a FastAPI dependency that validates the inbound webhook.

        The returned coroutine reads the raw body, verifies the header
        signature, and returns the body bytes so the route handler can
        re-parse it without re-reading the stream.

        **Replay.** The signature covers the body and nothing else, so a
        captured request stays valid forever — anyone who can observe one
        delivery can resend it indefinitely. Pass ``timestamp_header=`` to
        additionally require a fresh unix-timestamp header and reject
        anything older than ``max_age_seconds``, which bounds the window a
        captured delivery can be replayed in. It is opt-in because not every
        provider sends such a header, and turning it on unilaterally would
        reject their legitimate traffic. The SDK's own
        :class:`WebhookSender` sends ``X-Webhook-Timestamp``.

        !!! warning "The timestamp is not covered by the signature"
            Only the body is signed, so an attacker replaying a capture can
            also rewrite the timestamp to a current one. The check therefore
            bounds *accidental* and *opportunistic* replay, not an active
            attacker who reads and rewrites the request. Closing that needs
            the provider to sign ``timestamp.body`` — the shape Stripe uses;
            when yours does, verify it with
            ``verifier.verify(f"{ts}.".encode() + body, signature)``.

        Args:
            error_message (str): Message attached to the raised
                :class:`UnauthorizedException` when verification fails.
            timestamp_header (str | None): Header carrying a unix timestamp
                (seconds). ``None`` (default) skips the freshness check.
            max_age_seconds (int): How old a timestamped delivery may be.
                Ignored unless ``timestamp_header`` is set.

        Returns:
            Callable[..., Coroutine[Any, Any, bytes]]: An async
            FastAPI dependency that yields the raw body on success
            and raises :class:`UnauthorizedException` on mismatch.
        """
        header_alias = self.header_name
        verifier = self
        timestamp_alias = timestamp_header or "X-Unused-Timestamp"

        async def _verify(
            request: Request,
            signature: str = Header(default="", alias=header_alias),
            timestamp: str = Header(default="", alias=timestamp_alias),
        ) -> bytes:
            body = await request.body()
            if not signature or not verifier.verify(body, signature):
                raise UnauthorizedException(message=error_message)
            if timestamp_header is not None and not _timestamp_is_fresh(
                timestamp, max_age_seconds=max_age_seconds
            ):
                raise UnauthorizedException(message=error_message)
            return body

        _verify.__doc__ = (
            f"Validate the {header_alias} HMAC signature and return the body."
        )
        return _verify


class RSAWebhookSignatureVerifier:
    """Validate RSA-signed webhook payloads (OpenPix/Woovi-style).

    Some providers sign each webhook with their PRIVATE key and publish
    a well-known PUBLIC key; the receiver verifies the asymmetric
    signature over the raw body. This complements
    :class:`WebhookSignatureVerifier` (symmetric HMAC) for those
    gateways. Uses ``RSASSA-PKCS1-v1_5`` over a configurable hash.

    Requires ``cryptography`` (ships with the ``[webpush]`` extra, or
    ``pip install cryptography``); the import is deferred to first use.

    Attributes:
        public_key_pem (bytes): The PEM-encoded provider public key.
        algorithm (str): Hash algorithm name (``"sha256"`` default).
        header_name (str): Header carrying the base64 signature.
    """

    def __init__(
        self,
        public_key_pem: str | bytes,
        *,
        algorithm: str = "sha256",
        header_name: str = "x-webhook-signature",
    ) -> None:
        """Initialize the verifier.

        Args:
            public_key_pem (str | bytes): PEM-encoded RSA public key.
                Strings are encoded as UTF-8.
            algorithm (str): Hash algorithm — ``"sha256"`` (default),
                ``"sha384"`` or ``"sha512"``.
            header_name (str): Header carrying the base64 signature.

        Raises:
            ValueError: If ``algorithm`` is not a supported SHA-2 hash.
        """
        if algorithm not in {"sha256", "sha384", "sha512"}:
            raise ValueError(
                "algorithm must be one of sha256/sha384/sha512",
            )
        self.public_key_pem: bytes = (
            public_key_pem.encode("utf-8")
            if isinstance(public_key_pem, str)
            else public_key_pem
        )
        self.algorithm: str = algorithm
        self.header_name: str = header_name

    def verify(self, body: bytes, signature: str) -> bool:
        """Verify a base64 RSA signature over ``body`` in one shot.

        Args:
            body (bytes): The raw request body, exactly as received
                (never re-serialized — re-encoding changes the bytes
                and breaks the signature).
            signature (str): The base64-encoded signature header value.

        Returns:
            bool: ``True`` when the signature verifies against the
                configured public key, ``False`` on any failure
                (bad signature, malformed base64, unparseable key).

        Raises:
            ImportError: If ``cryptography`` is not installed.
        """
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding
            from cryptography.hazmat.primitives.asymmetric.rsa import (
                RSAPublicKey,
            )
        except ImportError as exc:  # pragma: no cover - guarded by extras
            raise ImportError(
                "RSAWebhookSignatureVerifier requires `cryptography`. "
                "Install with `pip install tempest-fastapi-sdk[webpush]` "
                "or `pip install cryptography`."
            ) from exc

        if not signature:
            return False

        hash_algorithm: hashes.HashAlgorithm = {
            "sha256": hashes.SHA256(),
            "sha384": hashes.SHA384(),
            "sha512": hashes.SHA512(),
        }[self.algorithm]

        try:
            public_key = serialization.load_pem_public_key(
                self.public_key_pem,
            )
            if not isinstance(public_key, RSAPublicKey):
                return False
            public_key.verify(
                base64.b64decode(signature),
                body,
                padding.PKCS1v15(),
                hash_algorithm,
            )
        except (InvalidSignature, ValueError, TypeError):
            return False
        return True

    def dependency(
        self,
        *,
        error_message: str = "Invalid webhook signature",
    ) -> Callable[..., Coroutine[Any, Any, bytes]]:
        """Build a FastAPI dependency that validates the inbound webhook.

        Reads the raw body, verifies the RSA signature header, and
        returns the body bytes so the route handler can re-parse it
        without re-reading the stream.

        Args:
            error_message (str): Message attached to the raised
                :class:`UnauthorizedException` when verification fails.

        Returns:
            Callable[..., Coroutine[Any, Any, bytes]]: An async FastAPI
            dependency yielding the raw body on success and raising
            :class:`UnauthorizedException` on mismatch.
        """
        header_alias = self.header_name
        verifier = self

        async def _verify(
            request: Request,
            signature: str = Header(default="", alias=header_alias),
        ) -> bytes:
            body = await request.body()
            if not verifier.verify(body, signature):
                raise UnauthorizedException(message=error_message)
            return body

        _verify.__doc__ = (
            f"Validate the {header_alias} RSA signature and return the body."
        )
        return _verify


@dataclass(frozen=True, slots=True)
class WebhookDelivery:
    """The outcome of one outbound webhook delivery attempt sequence.

    Attributes:
        url (str): The destination URL.
        event (str): The event type sent.
        delivered (bool): Whether a 2xx was received.
        status_code (int | None): The last HTTP status, or ``None`` when
            every attempt failed before a response (network error).
        attempts (int): How many POSTs were made.
        error (str | None): The last error message when not delivered.
        delivery_id (str): The unique id sent in the id header.
    """

    url: str
    event: str
    delivered: bool
    status_code: int | None
    attempts: int
    delivery_id: str
    error: str | None = None


class WebhookSender:
    """Sign and deliver outbound webhooks with bounded retries.

    The counterpart to :class:`WebhookSignatureVerifier`: it POSTs a JSON
    event to a subscriber URL, signs the exact body with the **same**
    verifier instance (so the receiver validates it with that verifier),
    and retries transient failures (connection errors, 5xx, 429) with
    exponential backoff. Client errors (other 4xx) are not retried — they
    won't succeed on repeat.

    The HTTP client is injected (an ``httpx.AsyncClient``), matching the
    SDK's other outbound helpers — the caller owns its lifecycle, pooling
    and base config.

    **Egress guard (on by default).** The subscriber URL is usually typed in
    by the subscriber, so the sender refuses any destination that is not a
    public address — loopback, RFC 1918, link-local (the
    ``169.254.169.254`` cloud metadata endpoint), CGNAT, ULA, and the IPv6
    spellings of those (IPv4-mapped, NAT64, IPv4-compatible, site-local).
    A hostname is resolved once per attempt and the POST connects to the
    validated IP, with the hostname kept for ``Host``, SNI and the
    certificate check, so a DNS answer that changes between the check and
    the connection (DNS rebinding) never reaches the socket. Redirects are
    not followed: a ``3xx`` is an undelivered attempt, not a hop to wherever
    ``Location`` points. A refused destination is reported as an
    undelivered :class:`WebhookDelivery` with no POST made. Pass
    ``allow_private_networks=True`` for a sender whose URLs come from your
    own configuration and point inside your network.

    Example:
        ```python
        verifier = WebhookSignatureVerifier(secret, prefix="sha256=")
        sender = WebhookSender(http_client, signer=verifier)
        result = await sender.send(
            "https://sub.example.com/hooks",
            event="order.paid",
            payload={"id": str(order.id), "total": 4200},
        )
        if not result.delivered:
            ...  # enqueue for later / alert
        ```
    """

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        signer: WebhookSignatureVerifier | None = None,
        max_attempts: int = 3,
        backoff_base: float = 0.5,
        timeout: float = 10.0,
        event_header: str = "X-Webhook-Event",
        id_header: str = "X-Webhook-Id",
        timestamp_header: str = "X-Webhook-Timestamp",
        allow_private_networks: bool = False,
        resolver: Resolver | None = None,
    ) -> None:
        """Initialize the sender.

        Args:
            http_client (httpx.AsyncClient): The injected async client
                used for every POST.
            signer (WebhookSignatureVerifier | None): When given, its
                ``expected(body)`` HMAC (with its ``prefix``) is written
                to its ``header_name`` so the receiver can verify with
                the same instance. ``None`` sends unsigned.
            max_attempts (int): Total POST attempts before giving up
                (``>= 1``). Defaults to 3.
            backoff_base (float): Base seconds for exponential backoff
                (``backoff_base * 2**(attempt-1)``). Defaults to 0.5.
            timeout (float): Per-request timeout in seconds.
            event_header (str): Header carrying the event type.
            id_header (str): Header carrying the unique delivery id.
            timestamp_header (str): Header carrying the unix timestamp.
            allow_private_networks (bool): Skip the egress guard: no address
                check, no pinning, and the client's own ``follow_redirects``
                applies. For a sender whose URLs are your own configuration
                (an internal service); never for subscriber-supplied URLs.
            resolver (Resolver | None): Async hostname to addresses lookup
                used by the egress guard; the first address it returns is
                the one the attempt connects to. ``None`` uses the event
                loop's ``getaddrinfo``.
        """
        self._allow_private_networks: bool = allow_private_networks
        self._resolver: Resolver = resolver or system_resolver
        self._client: httpx.AsyncClient = http_client
        self._signer: WebhookSignatureVerifier | None = signer
        self._max_attempts: int = max(1, max_attempts)
        self._backoff_base: float = backoff_base
        self._timeout: float = timeout
        self._event_header: str = event_header
        self._id_header: str = id_header
        self._timestamp_header: str = timestamp_header

    def _headers(self, event: str, body: bytes, delivery_id: str) -> dict[str, str]:
        """Build the request headers (content type, metadata, signature).

        Args:
            event (str): The event type.
            body (bytes): The exact serialized body being signed.
            delivery_id (str): The unique delivery id.

        Returns:
            dict[str, str]: The headers to send.
        """
        headers = {
            "content-type": "application/json",
            self._event_header: event,
            self._id_header: delivery_id,
            self._timestamp_header: str(int(time.time())),
        }
        if self._signer is not None:
            headers[self._signer.header_name] = (
                self._signer.prefix + self._signer.expected(body)
            )
        return headers

    async def _destination(self, url: str) -> _Destination:
        """Apply the egress guard and decide where the attempt connects.

        Args:
            url (str): The subscriber URL.

        Returns:
            _Destination: The URL to request, plus the ``Host`` header and
            SNI name when it was pinned to an IP.

        Raises:
            NonPublicAddressError: When the scheme is not ``http``/``https``
                or the destination is not a public address.
            OSError: When the hostname cannot be resolved.
        """
        import httpx

        parsed = httpx.URL(url)
        if self._allow_private_networks:
            return _Destination(url=parsed)
        if parsed.scheme not in WEBHOOK_ALLOWED_SCHEMES or not parsed.host:
            raise NonPublicAddressError(parsed.host, literal=True)
        hostname = parsed.raw_host.decode("ascii")
        address = await pin_public_address(hostname, self._resolver)
        if address is None:
            return _Destination(url=parsed)
        return _Destination(
            url=parsed.copy_with(host=address),
            host_header=parsed.netloc.decode("ascii"),
            sni_hostname=hostname,
        )

    async def _post(
        self,
        destination: _Destination,
        body: bytes,
        headers: dict[str, str],
    ) -> int:
        """Send one POST and return its status code.

        The response is opened as a stream so a pinned HTTPS request that
        the pool served over another hostname's TLS session is dropped
        unread, which closes that connection instead of returning it to the
        pool.

        Args:
            destination (_Destination): Where to connect.
            body (bytes): The signed body.
            headers (dict[str, str]): The request headers.

        Returns:
            int: The HTTP status code.

        Raises:
            _WrongTLSNameError: When the response arrived on a TLS session
                for another hostname.
            httpx.TransportError: On network failure.
        """
        request_headers = dict(headers)
        extensions: dict[str, str] = {}
        if destination.host_header is not None:
            request_headers["Host"] = destination.host_header
        if destination.sni_hostname is not None:
            extensions["sni_hostname"] = destination.sni_hostname
        follow_redirects = (
            self._client.follow_redirects if self._allow_private_networks else False
        )
        async with self._client.stream(
            "POST",
            destination.url,
            content=body,
            headers=request_headers,
            timeout=self._timeout,
            follow_redirects=follow_redirects,
            extensions=extensions,
        ) as response:
            if destination.sni_hostname is not None and not tls_name_matches(
                response, destination.sni_hostname
            ):
                raise _WrongTLSNameError(destination.sni_hostname)
            await response.aread()
            return response.status_code

    async def send(
        self,
        url: str,
        *,
        event: str,
        payload: object,
        headers: Mapping[str, str] | None = None,
    ) -> WebhookDelivery:
        """Deliver one signed webhook, retrying transient failures.

        Only ``5xx`` and ``429`` are retried. Another ``4xx`` describes a
        request the endpoint will reject identically next time, so retrying
        it only delays the failure. A network-level error — no response at
        all — is transient and retried, except a request ``httpx`` refuses
        to send (``LocalProtocolError``, such as a header value with a
        newline, or ``UnsupportedProtocol`` for a non-HTTP URL): it fails
        the same way every time, so the delivery stops after one attempt.

        Args:
            url (str): The subscriber URL.
            event (str): The event type (sent in the event header).
            payload (object): JSON-serializable body (``default=str`` covers
                UUID/Decimal/datetime).
            headers (Mapping[str, str] | None): Extra headers merged in.
                Names compare case-insensitively: an extra header with the
                name of a content-type, event, id, timestamp or signature
                header the sender writes (in any casing), or ``Host``, is
                dropped, so it can neither replace nor precede the real one.

        Returns:
            WebhookDelivery: The outcome — ``delivered`` plus the last
            status, the number of POSTs made and the error. A destination
            the egress guard refuses ends the delivery with
            ``error="refused: non-public destination ..."`` and no further
            attempt. A URL ``httpx`` cannot parse (``https://[::1``, a
            control character) ends it the same way with
            ``error="refused: invalid URL (InvalidURL)"``, instead of
            raising out of :meth:`send_many` and losing every other
            delivery of the batch.
        """
        body = json.dumps(payload, default=str, separators=(",", ":")).encode()
        delivery_id = uuid.uuid4().hex
        sender_headers = self._headers(event, body, delivery_id)
        reserved = {name.lower() for name in sender_headers} | {"host"}
        request_headers = {
            name: value
            for name, value in (headers or {}).items()
            if name.lower() not in reserved
        }
        request_headers.update(sender_headers)

        status_code: int | None = None
        error: str | None = None
        attempts = 0
        for attempt in range(1, self._max_attempts + 1):
            try:
                destination = await self._destination(url)
            except NonPublicAddressError as exc:
                return WebhookDelivery(
                    url=url,
                    event=event,
                    delivered=False,
                    status_code=None,
                    attempts=attempts,
                    delivery_id=delivery_id,
                    error=f"refused: {exc}",
                )
            except _INVALID_URL_ERRORS as exc:
                return WebhookDelivery(
                    url=url,
                    event=event,
                    delivered=False,
                    status_code=None,
                    attempts=attempts,
                    delivery_id=delivery_id,
                    error=f"refused: invalid URL ({type(exc).__name__})",
                )
            except OSError as exc:
                status_code = None
                error = f"{type(exc).__name__}: {exc}"
                if attempt < self._max_attempts:
                    await asyncio.sleep(self._backoff_base * 2 ** (attempt - 1))
                continue
            attempts += 1
            try:
                status_code = await self._post(destination, body, request_headers)
            except _WrongTLSNameError as exc:
                status_code = None
                error = f"TLS session not negotiated for {exc}"
            except _TRANSIENT_ERRORS as exc:
                status_code = None
                error = f"{type(exc).__name__}: {exc}"
                if isinstance(exc, _PERMANENT_TRANSPORT_ERRORS):
                    break
            else:
                if 200 <= status_code < 300:
                    return WebhookDelivery(
                        url=url,
                        event=event,
                        delivered=True,
                        status_code=status_code,
                        attempts=attempts,
                        delivery_id=delivery_id,
                    )
                error = f"HTTP {status_code}"
                if not (status_code >= 500 or status_code == 429):
                    break
            if attempt < self._max_attempts:
                await asyncio.sleep(self._backoff_base * 2 ** (attempt - 1))

        return WebhookDelivery(
            url=url,
            event=event,
            delivered=False,
            status_code=status_code,
            attempts=attempts,
            delivery_id=delivery_id,
            error=error,
        )

    async def send_many(
        self,
        deliveries: list[tuple[str, Any]],
        *,
        event: str,
    ) -> list[WebhookDelivery]:
        """Deliver the same event to many URLs concurrently.

        Args:
            deliveries (list[tuple[str, Any]]): ``(url, payload)`` pairs.
            event (str): The event type applied to every delivery.

        Returns:
            list[WebhookDelivery]: One result per input, in order.
        """
        return await asyncio.gather(
            *(
                self.send(url, event=event, payload=payload)
                for url, payload in deliveries
            )
        )


__all__: list[str] = [
    "RSAWebhookSignatureVerifier",
    "WebhookDelivery",
    "WebhookSender",
    "WebhookSignatureVerifier",
]
