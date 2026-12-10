"""Shared fixtures, recorder and request builders for the Mercado Pago adapter tests.

Not a test module: the ``test_mercado_pago_adapter*.py`` files import from
here. See :mod:`tests.integrations.payment.adapters.test_mercado_pago_adapter`
for what the suite proves.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from tempest_fastapi_sdk.integrations.payment import (
    CardChargeRequest,
    PixPayer,
)
from tempest_fastapi_sdk.integrations.payment.mercado_pago import DEFAULT_BASE_URL
from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.utils.retry import RetryPolicy

FIXTURES: Path = Path(__file__).parent / "fixtures" / "mercado_pago_orders"

SECRET: str = "webhook-secret"

BUYER: PixPayer = PixPayer(email="buyer@example.com")


def fixture(name: str) -> tuple[int, Any]:
    """Load one redacted sandbox response.

    Args:
        name (str): The fixture's stem.

    Returns:
        tuple[int, Any]: The HTTP status and the body.
    """
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return int(data["status"]), data["body"]


def response(name: str) -> httpx.Response:
    """Build the response the sandbox gave.

    Args:
        name (str): The fixture's stem.

    Returns:
        httpx.Response: Same status, same body.
    """
    status, body = fixture(name)
    return httpx.Response(status, json=body)


class Recorder:
    """A scripted transport that keeps every request.

    Attributes:
        requests (list[httpx.Request]): Requests in arrival order.
        responses (list[httpx.Response]): Answers in order; the last repeats.
    """

    def __init__(self, *responses: httpx.Response) -> None:
        """Script the answers.

        Args:
            *responses (httpx.Response): Answers in order.
        """
        self.requests: list[httpx.Request] = []
        self.responses: list[httpx.Response] = list(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Record and answer.

        Args:
            request (httpx.Request): The request.

        Returns:
            httpx.Response: The next scripted answer.
        """
        self.requests.append(request)
        if len(self.responses) > 1:
            return self.responses.pop(0)
        return self.responses[0]


def _http(recorder: Recorder, retry_policy: RetryPolicy | None = None) -> HTTPClient:
    """Build a client over the scripted transport.

    Args:
        recorder (Recorder): The transport.
        retry_policy (RetryPolicy | None): Retry policy.

    Returns:
        HTTPClient: The client.
    """
    return HTTPClient(
        base_url=DEFAULT_BASE_URL,
        default_headers={"Authorization": "Bearer APP_USR-fake"},
        transport=httpx.MockTransport(recorder),
        retry_policy=retry_policy,
    )


def _body(request: httpx.Request) -> Any:
    """Decode a request body.

    Args:
        request (httpx.Request): The request.

    Returns:
        Any: The JSON body.
    """
    return json.loads(request.content)


def _card(**overrides: Any) -> CardChargeRequest:
    """Build a card request.

    Args:
        **overrides (Any): Fields to replace.

    Returns:
        CardChargeRequest: A R$ 100,00 Visa charge.
    """
    fields: dict[str, Any] = {
        "amount_cents": 10000,
        "reference": "r",
        "card_token": "tok_123",
        "payment_method_id": "visa",
        "payer": BUYER,
    }
    fields.update(overrides)
    return CardChargeRequest(**fields)
