"""``OpenPixPixProvider`` over the wire: a signed webhook delivery end to end.

Split from :mod:`tests.integrations.payment.adapters.test_openpix_adapter_wire`,
whose docstring describes the suite; the shared wire lives in
:mod:`tests.integrations.payment.adapters._openpix_wire_support`.
"""

from __future__ import annotations

import base64
import json

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk.integrations.payment import (
    PixEventTypeEnum,
    PixPaymentEvent,
)
from tempest_fastapi_sdk.integrations.payment.openpix import (
    OpenPixWebhookEvent,
    make_openpix_webhook_dependency,
    webhook_verifier,
)
from tests.integrations.payment.adapters._openpix_wire_support import (
    COMPLETED_DELIVERY,
    offline_provider,
)


@pytest.fixture(scope="module")
def key_pair() -> tuple[rsa.RSAPrivateKey, str]:
    """Generate the signing pair the delivery tests sign with.

    Returns:
        tuple[rsa.RSAPrivateKey, str]: The private key and its PEM public
        half. Generated rather than OpenPix's published key because signing
        needs the private half, which only they hold.
    """
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private, public_pem


def sign(private: rsa.RSAPrivateKey, body: bytes) -> str:
    """Sign a body the way OpenPix documents.

    Args:
        private (rsa.RSAPrivateKey): The signing key.
        body (bytes): The exact bytes the header covers.

    Returns:
        str: The base64 signature, as the header carries it.
    """
    return base64.b64encode(
        private.sign(body, padding.PKCS1v15(), hashes.SHA256())
    ).decode()


def webhook_app(public_pem: str) -> FastAPI:
    """Build the route a service mounts, with the adapter behind it.

    Args:
        public_pem (str): The public key the dependency verifies against.

    Returns:
        FastAPI: An app whose ``POST /webhook`` runs the whole documented
        path — verify the signature, decode the body, resolve the event
        name, hand the result to ``parse_webhook`` — and answers with the
        canonical event.
    """
    app = FastAPI()
    verify = make_openpix_webhook_dependency(
        verifier=webhook_verifier(public_key_pem=public_pem)
    )
    adapter = offline_provider()

    @app.post("/webhook")
    async def receive(
        event: OpenPixWebhookEvent = Depends(verify),
    ) -> PixPaymentEvent:
        """Map a verified delivery into the canonical event.

        Args:
            event (OpenPixWebhookEvent): The verified delivery.

        Returns:
            PixPaymentEvent: The canonical event.
        """
        return adapter.parse_webhook(event)

    return app


class TestAVerifiedDeliveryReachesTheAdapter:
    """The delivery path a service really runs, from bytes to event.

    The stub suite constructs ``OpenPixWebhookEvent`` by hand, so the JSON
    decode and the event-name lookup between the socket and the adapter are
    never exercised. Here the body is signed, posted, verified and decoded
    first — the same order production runs in.
    """

    async def test_the_published_delivery_becomes_a_paid_event(
        self, key_pair: tuple[rsa.RSAPrivateKey, str]
    ) -> None:
        """The document's own settlement example, carried end to end.

        Args:
            key_pair (tuple[rsa.RSAPrivateKey, str]): The signing pair.
        """
        private, public_pem = key_pair
        body = json.dumps(COMPLETED_DELIVERY).encode()
        transport = httpx.ASGITransport(app=webhook_app(public_pem))

        async with httpx.AsyncClient(
            transport=transport, base_url="http://service"
        ) as client:
            response = await client.post(
                "/webhook",
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-webhook-signature": sign(private, body),
                },
            )

        assert response.status_code == 200
        parsed = response.json()
        assert parsed["type"] == "charge_paid"
        assert parsed["provider_event_name"] == "OPENPIX:CHARGE_COMPLETED"
        assert parsed["charge"]["status"] == "paid"
        assert parsed["charge"]["amount_cents"] == 1
        assert parsed["charge"]["provider_charge_id"] == (
            "Q2hhcmdlOjY4ZDQwOTQzMDY5YTI4ZjgzMTEzOTVkZA=="
        )
        assert parsed["charge"]["reference"] == ("3f2a2690-8224-4aae-a1ba-ed26d4d61f81")
        assert parsed["charge"]["paid_at"] == "2025-09-24T15:07:50.891000Z"

    async def test_the_undeclared_fields_of_a_delivery_survive_in_raw(
        self, key_pair: tuple[rsa.RSAPrivateKey, str]
    ) -> None:
        """``raw`` on this path is the delivery, in the provider's spelling.

        Args:
            key_pair (tuple[rsa.RSAPrivateKey, str]): The signing pair.
        """
        private, public_pem = key_pair
        body = json.dumps(COMPLETED_DELIVERY).encode()
        transport = httpx.ASGITransport(app=webhook_app(public_pem))

        async with httpx.AsyncClient(
            transport=transport, base_url="http://service"
        ) as client:
            response = await client.post(
                "/webhook",
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-webhook-signature": sign(private, body),
                },
            )

        raw = response.json()["charge"]["raw"]
        assert raw["paidAt"] == "2025-09-24T15:07:50.891Z"
        assert raw["fee"] == 85
        assert raw["customer"]["taxID"]["taxID"] == "44720743000101"

    async def test_an_unsigned_delivery_never_reaches_the_adapter(
        self, key_pair: tuple[rsa.RSAPrivateKey, str]
    ) -> None:
        """The forged settlement notice, refused before any mapping.

        Args:
            key_pair (tuple[rsa.RSAPrivateKey, str]): The signing pair; only
                the public half is used, so nothing signs the body.
        """
        _private, public_pem = key_pair
        body = json.dumps(COMPLETED_DELIVERY).encode()
        transport = httpx.ASGITransport(app=webhook_app(public_pem))

        async with httpx.AsyncClient(
            transport=transport, base_url="http://service"
        ) as client:
            response = await client.post(
                "/webhook",
                content=body,
                headers={"content-type": "application/json"},
            )

        assert response.status_code == 401

    async def test_an_event_outside_the_charge_lifecycle_keeps_its_name(
        self, key_pair: tuple[rsa.RSAPrivateKey, str]
    ) -> None:
        """A dispute delivery is visible as unknown, not swallowed.

        Args:
            key_pair (tuple[rsa.RSAPrivateKey, str]): The signing pair.
        """
        private, public_pem = key_pair
        body = json.dumps({"event": "OPENPIX:DISPUTE_CREATED"}).encode()
        transport = httpx.ASGITransport(app=webhook_app(public_pem))

        async with httpx.AsyncClient(
            transport=transport, base_url="http://service"
        ) as client:
            response = await client.post(
                "/webhook",
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-webhook-signature": sign(private, body),
                },
            )

        parsed = response.json()
        assert parsed["type"] == PixEventTypeEnum.UNKNOWN.value
        assert parsed["provider_event_name"] == "OPENPIX:DISPUTE_CREATED"
        assert parsed["charge"] is None

    async def test_an_event_name_this_version_does_not_know_is_unknown(
        self, key_pair: tuple[rsa.RSAPrivateKey, str]
    ) -> None:
        """A name OpenPix adds tomorrow must not 500 the route today.

        The dependency leaves ``event`` as ``None`` for a name it cannot
        resolve, and that ``None`` reaches ``parse_webhook``. Only a real
        delivery exercises it: the stub suite always sets the member.

        Args:
            key_pair (tuple[rsa.RSAPrivateKey, str]): The signing pair.
        """
        private, public_pem = key_pair
        body = json.dumps({"event": "OPENPIX:SOMETHING_NEW"}).encode()
        transport = httpx.ASGITransport(app=webhook_app(public_pem))

        async with httpx.AsyncClient(
            transport=transport, base_url="http://service"
        ) as client:
            response = await client.post(
                "/webhook",
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-webhook-signature": sign(private, body),
                },
            )

        assert response.status_code == 200
        assert response.json()["type"] == PixEventTypeEnum.UNKNOWN.value
        assert response.json()["provider_event_name"] == "OPENPIX:SOMETHING_NEW"
