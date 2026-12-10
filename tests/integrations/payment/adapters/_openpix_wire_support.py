"""Shared wire, fixtures and providers for the ``OpenPixPixProvider`` wire tests.

Not a test module: the ``test_openpix_adapter_wire*.py`` files import from
here. See :mod:`tests.integrations.payment.adapters.test_openpix_adapter_wire`
for what the suite proves and where the payloads come from.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.integrations.payment import PixCharge
from tempest_fastapi_sdk.integrations.payment.adapters.openpix import OpenPixPixProvider
from tempest_fastapi_sdk.integrations.payment.openpix import (
    OpenPixClient,
    OpenPixEnvironmentEnum,
    OpenPixEventEnum,
    OpenPixWebhookEvent,
)
from tempest_fastapi_sdk.utils import HTTPClient

BASE_URL: str = OpenPixEnvironmentEnum.SANDBOX.base_url
"""The host every request in this module is addressed to."""

CHARGE_PATH: str = "/api/v1/charge"
"""``POST``/``GET``/``DELETE`` route the adapter uses, from the document."""

APP_ID: str = "Q2xpZW50X0lkX3Rlc3Q6Q2xpZW50X1NlY3JldF90ZXN0"
"""A stand-in AppID, shaped like the base64 blob OpenPix issues."""

CAPTURED_CHARGE: dict[str, Any] = {
    "value": 1190,
    "identifier": "5400e12faa5b4dd2a1b7f7f0e0a3a0c1",
    "correlationID": "f2dc576d-a6db-4677-9cb7-4de54964cc87",
    "status": "ACTIVE",
    "expiresIn": 3600,
    "fee": 50,
    "expiresDate": "2026-08-29T15:17:16.060Z",
    "brCode": "00020101021226980014br.gov.bcb.pix",
    "comment": "Purchase of 100 coins",
}
"""One charge as the sandbox returned it with HTTP 200, on 2026-08-29.

Kept byte-identical to the copy in
``tests/integrations/payment/openpix/test_real_payload_shapes.py``. That
module proves the **models** accept it; this one proves the **adapter**
does, which is a different claim — the models are reached through
``_validate``, and nothing before today's suite ran that call on the
adapter's behalf.
"""

COMPLETED_DELIVERY: dict[str, Any] = {
    "event": "OPENPIX:CHARGE_COMPLETED",
    "charge": {
        "value": 1,
        "comment": "",
        "identifier": "d983a07836cf48ed9a65764d3c184273",
        "transactionID": "d983a07836cf48ed9a65764d3c184273",
        "status": "COMPLETED",
        "additionalInfo": [],
        "fee": 85,
        "discount": 0,
        "valueWithDiscount": 1,
        "expiresDate": "2025-09-25T15:08:12.278Z",
        "type": "DYNAMIC",
        "correlationID": "3f2a2690-8224-4aae-a1ba-ed26d4d61f81",
        "paymentLinkID": "788c8d0d-182b-468e-942e-546be6a621c2",
        "createdAt": "2025-09-24T15:07:47.334Z",
        "updatedAt": "2025-09-24T15:08:13.578Z",
        "customer": {
            "name": "Cliente Teste",
            "taxID": {"taxID": "44720743000101", "type": "BR:CNPJ"},
            "correlationID": "ecd41c3b-487c-4719-b9f7-53b6dd6759cb",
        },
        "paidAt": "2025-09-24T15:07:50.891Z",
        "payer": None,
        "ensureSameTaxID": False,
        "brCode": "00020101021226980014br.gov.bcb.pix",
        "expiresIn": 86424,
        "pixKey": "67856db0-ac6e-4276-8309-503a22a896dc",
        "paymentLinkUrl": "https://woovi-sandbox.com/pay/788c8d0d-182b",
        "qrCodeImage": "https://api.woovi-sandbox.com/openpix/charge/x.png",
        "globalID": "Q2hhcmdlOjY4ZDQwOTQzMDY5YTI4ZjgzMTEzOTVkZA==",
    },
    "company": {"id": "6810ce3b892866f103d77ef2", "name": "Lucas Aprigio"},
    "account": {"environment": "TESTING"},
}
"""The settlement delivery, from the document's own webhook example.

``vendor/openpix-openapi.json``, ``webhooks["OPENPIX:CHARGE_COMPLETED"]``.
Two long values — ``brCode`` and ``paymentLinkUrl`` — are truncated to fit
the line budget; nothing here reads their length, and every field an
assertion touches is verbatim.
"""


class Wire:
    """An ``httpx`` handler that answers a fixed body and records the calls.

    Attributes:
        body (Any): The JSON body every answer carries.
        status (int): The status code every answer carries.
        requests (list[httpx.Request]): Every request that reached it, in
            order, kept so a test can read the bytes that left the process.
    """

    def __init__(self, body: Any, *, status: int = 200) -> None:
        """Script the answer.

        Args:
            body (Any): The JSON body to return.
            status (int): The status code to return.
        """
        self.body: Any = body
        self.status: int = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Record the request and answer with the scripted body.

        Args:
            request (httpx.Request): The outbound request.

        Returns:
            httpx.Response: The scripted answer.
        """
        self.requests.append(request)
        return httpx.Response(self.status, json=self.body)

    @property
    def sent(self) -> httpx.Request:
        """Return the single request that was made.

        Returns:
            httpx.Request: The first recorded request.

        Raises:
            AssertionError: If no request was made, which would otherwise
                surface as an ``IndexError`` far from the cause.
        """
        assert self.requests, "no request reached the transport"
        return self.requests[0]

    @property
    def sent_body(self) -> dict[str, Any]:
        """Return the decoded JSON body of the single request.

        Returns:
            dict[str, Any]: The body as OpenPix would parse it.
        """
        decoded: dict[str, Any] = json.loads(self.sent.content)
        return decoded


def provider_over(wire: Wire) -> OpenPixPixProvider:
    """Build the adapter the recipe tells a consumer to build.

    Args:
        wire (Wire): The handler standing in for OpenPix.

    Returns:
        OpenPixPixProvider: The adapter, over the generated client, over an
        ``HTTPClient`` whose transport is the handler. Nothing between the
        adapter and the socket is replaced, which is the whole point: the
        generated client's ``_dump`` and ``_validate`` both run.
    """
    return OpenPixPixProvider(
        OpenPixClient(
            HTTPClient(
                base_url=BASE_URL,
                default_headers={"Authorization": APP_ID},
                transport=httpx.MockTransport(wire),
            )
        )
    )


def refuse_network(request: httpx.Request) -> httpx.Response:
    """Fail rather than answer, so an unasked round trip is visible.

    Args:
        request (httpx.Request): The request that should not exist.

    Returns:
        httpx.Response: Never returns.

    Raises:
        AssertionError: Always. ``parse_webhook`` must decide from the
            delivery alone, and a hidden refetch would otherwise cost
            latency on every event without failing anything.
    """
    raise AssertionError(f"an HTTP call was made: {request.url}")


def offline_provider() -> OpenPixPixProvider:
    """Build an adapter whose transport fails if anything calls it.

    Returns:
        OpenPixPixProvider: An adapter for the delivery tests, wired to a
        transport that raises on any request.
    """
    return OpenPixPixProvider(
        OpenPixClient(
            HTTPClient(
                base_url=BASE_URL,
                default_headers={"Authorization": APP_ID},
                transport=httpx.MockTransport(refuse_network),
            )
        )
    )


def charge_read_app(wire: Wire) -> FastAPI:
    """Mount ``get_pix_charge`` behind a route, with the SDK's handlers.

    Args:
        wire (Wire): The handler standing in for OpenPix.

    Returns:
        FastAPI: An app whose ``GET /charges/{charge_id}`` returns the
        canonical charge. ``register_exception_handlers`` is installed
        because the status code a consumer sees is decided there, and an
        exception the adapter lets escape is only visible as a status code
        once something is listening for it.
    """
    app = FastAPI()
    register_exception_handlers(app)
    adapter = provider_over(wire)

    @app.get("/charges/{charge_id}")
    async def read(charge_id: str) -> PixCharge:
        """Read one charge back from OpenPix.

        Args:
            charge_id (str): The charge's identifier.

        Returns:
            PixCharge: The charge as OpenPix currently reports it.
        """
        return await adapter.get_pix_charge(charge_id)

    return app


def delivery_event(charge: dict[str, Any]) -> OpenPixWebhookEvent:
    """Build a verified settlement delivery around a charge object.

    Args:
        charge (dict[str, Any]): The ``charge`` object to deliver.

    Returns:
        OpenPixWebhookEvent: What ``make_openpix_webhook_dependency`` hands a
        route for that body, built the same way the dependency builds it —
        the payload is the decoded JSON, and ``body`` the bytes it came from.
    """
    payload: dict[str, Any] = {
        "event": "OPENPIX:CHARGE_COMPLETED",
        "charge": charge,
    }
    return OpenPixWebhookEvent(
        event_name="OPENPIX:CHARGE_COMPLETED",
        event=OpenPixEventEnum.CHARGE_COMPLETED,
        payload=payload,
        body=json.dumps(payload).encode(),
    )
