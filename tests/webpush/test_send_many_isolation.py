"""One subscriber's bad data never aborts a Web Push fan-out (#1041).

Before the fix, a single subscription with an IPv6-literal endpoint (or
``user:password@`` credentials) made ``py_vapid`` refuse the ``aud`` claim,
and ``send_many`` raised ``WebPushConfigurationError`` for the whole batch;
a ``p256dh`` off the P-256 curve or an ``auth`` that is not base64 escaped
as a bare ``ValueError`` / ``binascii.Error``. Either way nobody else was
notified. These tests run the real ``pywebpush``/``py_vapid``/``http_ece``
stack; only ``requests.Session.request`` is replaced, so the subscription
that is valid gets a ``201`` without reaching the network. Endpoints are
public IP literals, so the egress check needs no DNS.
"""

from __future__ import annotations

import base64
from typing import Any

import pytest

pywebpush = pytest.importorskip("pywebpush")

import requests  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from py_vapid import Vapid01, VapidException  # noqa: E402

from tempest_fastapi_sdk.exceptions.validation import (  # noqa: E402
    PushEndpointNotPublicException,
)
from tempest_fastapi_sdk.push import (  # noqa: E402
    PushDevice,
    PushDeviceGoneError,
    PushPayloadSchema,
    PushPlatformEnum,
    WebPushTransport,
)
from tempest_fastapi_sdk.webpush.dispatcher import (  # noqa: E402
    WebPushDispatcher,
    WebPushEndpointRefusedError,
    WebPushGoneError,
    _vapid_can_sign_for,
)
from tempest_fastapi_sdk.webpush.schemas import (  # noqa: E402
    WebPushKeysSchema,
    WebPushSubscriptionSchema,
)
from tempest_fastapi_sdk.webpush.service import (  # noqa: E402
    _refuse_undeliverable_endpoint,
)

GOOD_ENDPOINT: str = "https://93.184.215.14/push/good"
"""A public IP-literal endpoint whose subscription is valid."""

IPV6_ENDPOINT: str = "https://[2001:4860:4860::8888]/push/x"
"""A public IPv6-literal endpoint: ``py_vapid`` cannot sign its ``aud``."""

CREDENTIALS_ENDPOINT: str = "https://user:secret@93.184.215.14/push/x"
"""An endpoint carrying ``user:password@``: same ``aud`` refusal."""


def _b64url(raw: bytes) -> str:
    """Encode bytes as unpadded base64url.

    Args:
        raw (bytes): The bytes to encode.

    Returns:
        str: The unpadded base64url text.
    """
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _client_point() -> bytes:
    """Return a real uncompressed P-256 public point, as a browser sends.

    Returns:
        bytes: The 65-byte X9.62 point.
    """
    return (
        ec.generate_private_key(ec.SECP256R1())
        .public_key()
        .public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
    )


def _subscription(
    endpoint: str, *, p256dh: str | None = None, auth: str | None = None
) -> WebPushSubscriptionSchema:
    """Build a subscription, valid unless a key is overridden.

    Args:
        endpoint (str): The push endpoint.
        p256dh (str | None): Override for the client public key.
        auth (str | None): Override for the auth secret.

    Returns:
        WebPushSubscriptionSchema: The subscription.
    """
    return WebPushSubscriptionSchema(
        endpoint=endpoint,
        keys=WebPushKeysSchema(
            p256dh=p256dh or _b64url(_client_point()),
            auth=auth or _b64url(b"0123456789abcdef"),
        ),
    )


def _dispatcher(private_key: str | None = None) -> WebPushDispatcher:
    """Build a dispatcher with a fresh VAPID key.

    Args:
        private_key (str | None): Override for the VAPID private key.

    Returns:
        WebPushDispatcher: The dispatcher.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    raw = key.private_numbers().private_value.to_bytes(32, "big")
    return WebPushDispatcher(
        private_key or _b64url(raw), vapid_subject="mailto:ops@example.com"
    )


@pytest.fixture
def posted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer every push POST with ``201`` and record its URL.

    Args:
        monkeypatch (pytest.MonkeyPatch): Swaps ``requests.Session.request``.

    Returns:
        list[str]: The URLs posted to, in order.
    """
    urls: list[str] = []

    def fake_request(
        self: requests.Session, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        """Record the URL and answer ``201 Created``.

        Args:
            self (requests.Session): The session.
            method (str): HTTP method.
            url (str): The URL.
            **kwargs (Any): Ignored request options.

        Returns:
            requests.Response: An empty ``201``.
        """
        urls.append(url)
        response = requests.Response()
        response.status_code = 201
        response._content = b""
        return response

    monkeypatch.setattr(requests.Session, "request", fake_request)
    return urls


class TestOneBadSubscriberIsIsolated:
    async def test_the_valid_subscriber_still_receives(self, posted: list[str]) -> None:
        """Every bad subscription is pruned and the good one is delivered."""
        off_curve = _b64url(b"\x04" + b"\x01" * 64)
        bad = [
            _subscription(IPV6_ENDPOINT),
            _subscription(CREDENTIALS_ENDPOINT),
            _subscription("https://93.184.215.14/push/curve", p256dh=off_curve),
            _subscription("https://93.184.215.14/push/auth", auth="a"),
        ]

        gone = await _dispatcher().send_many(
            [*bad, _subscription(GOOD_ENDPOINT)], {"title": "hi"}
        )

        assert sorted(gone) == sorted(sub.endpoint for sub in bad)
        assert posted == [GOOD_ENDPOINT]

    @pytest.mark.parametrize(
        ("p256dh", "auth", "key"),
        [
            (_b64url(b"\x04" + b"\x01" * 64), None, "p256dh"),
            (None, "a", "auth"),
        ],
    )
    async def test_unusable_keys_are_gone_without_a_request(
        self, posted: list[str], p256dh: str | None, auth: str | None, key: str
    ) -> None:
        """Keys that cannot be encrypted for fail the same on every send."""
        sub = _subscription(GOOD_ENDPOINT, p256dh=p256dh, auth=auth)

        with pytest.raises(WebPushGoneError) as error:
            await _dispatcher().send(sub, {"title": "hi"})

        assert error.value.status_code is None
        assert f"{key} key is unusable" in str(error.value)
        assert GOOD_ENDPOINT not in str(error.value)
        assert posted == []

    async def test_a_malformed_vapid_key_still_aborts_the_fan_out(
        self, posted: list[str]
    ) -> None:
        """The dispatcher's own broken key is not blamed on a subscriber."""
        dispatcher = _dispatcher(private_key="a")

        with pytest.raises(ValueError):
            await dispatcher.send_many([_subscription(GOOD_ENDPOINT)], {"t": "x"})

        assert posted == []

    async def test_the_unified_transport_prunes_unusable_keys(
        self, posted: list[str]
    ) -> None:
        """``DeviceService`` deletes a web device whose keys cannot work."""
        device = PushDevice(
            platform=PushPlatformEnum.WEB,
            token=GOOD_ENDPOINT,
            p256dh=_b64url(b"\x04" + b"\x01" * 64),
            auth=_b64url(b"0123456789abcdef"),
        )

        with pytest.raises(PushDeviceGoneError):
            await WebPushTransport(_dispatcher()).send(
                device, PushPayloadSchema(title="hi")
            )


class TestVapidUnsignableOrigins:
    @pytest.mark.parametrize("endpoint", [IPV6_ENDPOINT, CREDENTIALS_ENDPOINT])
    async def test_refused_permanently_before_any_request(self, endpoint: str) -> None:
        """The check ``/subscribe`` runs refuses what can never be signed."""
        with pytest.raises(WebPushEndpointRefusedError) as error:
            await _dispatcher().check_endpoint(endpoint)

        assert error.value.permanent is True

    async def test_refused_even_with_private_networks_allowed(self) -> None:
        """The refusal is about signing, not about the address."""
        dispatcher = WebPushDispatcher(
            _b64url(b"\x01" * 32),
            vapid_subject="mailto:ops@example.com",
            allow_private_networks=True,
        )

        with pytest.raises(WebPushEndpointRefusedError):
            await dispatcher.check_endpoint("https://[::1]:8443/push")

    async def test_registration_answers_422(self) -> None:
        """The subscribe path turns the refusal into the documented 422."""
        with pytest.raises(PushEndpointNotPublicException):
            await _refuse_undeliverable_endpoint(_dispatcher(), IPV6_ENDPOINT)

    @pytest.mark.parametrize(
        "netloc",
        [
            "fcm.googleapis.com",
            "push.example:8443",
            "93.184.215.14",
            "user@push.example",
            "user:secret@push.example",
            "[2001:db8::1]",
            "[2001:db8::1]:443",
        ],
    )
    def test_the_ported_pattern_agrees_with_py_vapid(self, netloc: str) -> None:
        """``_VAPID_AUDIENCE_PATTERN`` decides exactly what ``py_vapid`` signs.

        The pattern is ported, so this compares it with the installed
        ``py_vapid`` instead of pinning its text: a ``py_vapid`` that starts
        signing IPv6 audiences makes this fail, and the refusal can go.
        """
        vapid = Vapid01()
        vapid.generate_keys()
        try:
            vapid.sign({"sub": "mailto:ops@example.com", "aud": f"https://{netloc}"})
        except VapidException:
            signs = False
        else:
            signs = True

        assert _vapid_can_sign_for("https", netloc) is signs
