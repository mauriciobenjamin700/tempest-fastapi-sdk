"""A forged or mangled webhook is refused; it never answers 500.

The header and, for Mercado Pago, the body reach the verifier before anything
proves who sent them, so every shape a stranger can write has to end in a
refusal.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.exceptions import ValidationException
from tempest_fastapi_sdk.integrations.messaging import zap
from tempest_fastapi_sdk.integrations.payment import mercado_pago, openpix, stripe
from tempest_fastapi_sdk.integrations.subscriptions.revenuecat import (
    webhooks as revenuecat,
)

SECRET: str = "whsec_test_secret"
NESTED: bytes = b"[" * 100_000
"""Not JSON, and deep enough for the parser to give up with RecursionError."""

VERIFIERS: dict[str, Callable[[bytes, str, str], bool]] = {
    "stripe": stripe.verify_signature,
    "revenuecat": revenuecat.verify_signature,
}


def _post(
    dependency: Callable[..., object],
    *,
    headers: dict[str, str],
    content: bytes = b"{}",
    query: str = "",
) -> int:
    """Send one delivery to a route guarded by ``dependency``.

    Args:
        dependency (Callable[..., object]): The webhook dependency.
        headers (dict[str, str]): Headers of the delivery.
        content (bytes): The raw body.
        query (str): The query string, with its ``?``.

    Returns:
        int: The status the service answered.
    """
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/webhook")
    async def receive(delivery: object = Depends(dependency)) -> dict[str, bool]:
        """Accept a delivery the dependency let through."""
        return {"ok": True}

    with TestClient(app, raise_server_exceptions=False) as client:
        return client.post(
            f"/webhook{query}", content=content, headers=headers
        ).status_code


class TestTimestamp:
    """``t=`` is text a stranger writes, as long as the server's header limit."""

    @pytest.mark.parametrize("digits", [309, 4300, 4301])
    @pytest.mark.parametrize("provider", sorted(VERIFIERS))
    def test_a_huge_number_is_outside_the_window(
        self, provider: str, digits: int
    ) -> None:
        """309 digits overflowed the float subtraction; 4301 are not an int."""
        header = f"t={'9' * digits},v1=a"
        assert VERIFIERS[provider](b"{}", header, SECRET) is False

    def test_the_stripe_route_answers_401(self) -> None:
        """It answered 500 to anyone, without the secret."""
        status = _post(
            stripe.make_stripe_webhook_dependency(SECRET),
            headers={stripe.STRIPE_SIGNATURE_HEADER: f"t={'9' * 400},v1=a"},
        )
        assert status == 401

    def test_the_revenuecat_route_answers_401(self) -> None:
        """Same header, same answer."""
        status = _post(
            revenuecat.make_revenuecat_webhook_dependency(None, signing_secret=SECRET),
            headers={revenuecat.REVENUECAT_SIGNATURE_HEADER: f"t={'9' * 400},v1=a"},
        )
        assert status == 401

    @pytest.mark.parametrize("provider", sorted(VERIFIERS))
    def test_the_window_keeps_its_two_edges(self, provider: str) -> None:
        """Exactly at the tolerance passes, one second past it does not."""
        signers = {"stripe": stripe.sign_payload, "revenuecat": revenuecat.sign_payload}
        now = 1_770_000_000
        verdicts = {
            drift: {
                "stripe": stripe.verify_signature,
                "revenuecat": revenuecat.verify_signature,
            }[provider](
                b"{}",
                signers[provider](b"{}", SECRET, timestamp=now + drift),
                SECRET,
                tolerance_seconds=300,
                now=float(now),
            )
            for drift in (-301, -300, 0, 300, 301)
        }
        assert verdicts == {-301: False, -300: True, 0: True, 300: True, 301: False}


class TestUndecodableHeader:
    """A server that decodes headers with ``surrogateescape`` hands over halves."""

    def test_revenuecat_authorization(self) -> None:
        """The comparison refuses it instead of failing to encode it."""
        assert revenuecat.verify_authorization("Bearer \udcff", SECRET) is False

    @pytest.mark.parametrize(
        ("data_id", "request_id"), [("\udcff", "r"), ("1", "\udcff")]
    )
    def test_mercado_pago_manifest(self, data_id: str, request_id: str) -> None:
        """Both values are signed text, so both are encoded."""
        assert not mercado_pago.verify_signature(
            secret=SECRET,
            signature_header=f"ts={int(time.time())},v1=a",
            data_id=data_id,
            request_id=request_id,
        )


class TestUnconfiguredSecret:
    """An empty secret file read with its newline is not a secret."""

    @pytest.mark.parametrize("secret", ["", " ", "\n", "\t \n"])
    def test_mercado_pago_refuses_a_signature_made_with_it(self, secret: str) -> None:
        """Whoever guesses the blank key could sign any notification."""
        timestamp = str(int(time.time()))
        digest = mercado_pago.sign_manifest(
            secret=secret, data_id="1", request_id="r", timestamp=timestamp
        )
        assert not mercado_pago.verify_signature(
            secret=secret,
            signature_header=f"ts={timestamp},v1={digest}",
            data_id="1",
            request_id="r",
        )


class TestTruncatedKey:
    """A key cut by the copy fails where it is pasted, not on every delivery."""

    @pytest.mark.parametrize("kept", [40, 60, 200, 360])
    def test_openpix_refuses_it(self, kept: int) -> None:
        """Each of these was accepted, and then no signature ever matched."""
        encoded = base64.b64encode(openpix.OPENPIX_WEBHOOK_PUBLIC_KEY.encode()).decode()
        with pytest.raises(ValueError, match="PEM public key"):
            openpix.decode_public_key(encoded[:kept])


class TestNestedBody:
    """Brackets nested past the parser's limit are read as "not JSON"."""

    def test_stripe_yields_an_empty_event(self) -> None:
        """Like any other body that is not JSON."""
        assert stripe.parse_event(NESTED).payload == {}

    def test_revenuecat_is_a_422(self) -> None:
        """Like any other body that is not an event."""
        with pytest.raises(ValidationException):
            revenuecat.parse_webhook(NESTED)

    def test_mercado_pago_answers_200(self) -> None:
        """The body is not signed there: whoever holds a header picks it."""
        timestamp = str(int(time.time()))
        digest = mercado_pago.sign_manifest(
            secret=SECRET, data_id="1", request_id="r", timestamp=timestamp
        )
        status = _post(
            mercado_pago.make_mercado_pago_webhook_dependency(SECRET),
            headers={
                mercado_pago.MERCADO_PAGO_SIGNATURE_HEADER: (
                    f"ts={timestamp},v1={digest}"
                ),
                mercado_pago.MERCADO_PAGO_REQUEST_ID_HEADER: "r",
            },
            content=NESTED,
            query="?data.id=1",
        )
        assert status == 200

    def test_zap_answers_200(self) -> None:
        """Signed by the gateway, unknown to this release: accepted."""
        verifier = zap.webhook_verifier(SECRET)
        status = _post(
            zap.make_zap_webhook_dependency(secret=SECRET),
            headers={
                verifier.header_name: f"{verifier.prefix}{verifier.expected(NESTED)}"
            },
            content=NESTED,
        )
        assert status == 200

    def test_openpix_answers_200(self) -> None:
        """Same rule, with the provider's RSA signature."""
        private = rsa.generate_private_key(public_exponent=65_537, key_size=2048)
        pem = private.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        verifier = openpix.webhook_verifier(public_key_pem=pem)
        signature = private.sign(NESTED, padding.PKCS1v15(), hashes.SHA256())
        status = _post(
            openpix.make_openpix_webhook_dependency(verifier=verifier),
            headers={verifier.header_name: base64.b64encode(signature).decode()},
            content=NESTED,
        )
        assert status == 200
