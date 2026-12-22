"""The OpenPix refund ``POST`` goes out once, whatever the transport retries.

``HTTPClient`` retries every method on a read timeout and on 429/5xx. Before
the fix a refund whose answer was lost reached the provider three times with
the same body, and the adapter's read-back then answered success — so the
duplicates were invisible, and whether they became a double refund rested on
an OpenPix deduplication its specification does not document.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.integrations.payment.adapters.openpix import (
    OpenPixPixProvider,
)
from tempest_fastapi_sdk.integrations.payment.openpix import OpenPixClient
from tempest_fastapi_sdk.utils import HTTPClient, RetryPolicy

FAST_RETRIES: RetryPolicy = RetryPolicy(
    backoff_initial_seconds=0.001,
    backoff_max_seconds=0.002,
)


class FakeOpenPix:
    """A provider that records every refund ``POST`` and never deduplicates."""

    def __init__(self, mode: str) -> None:
        """Choose how the refund ``POST`` is answered.

        Args:
            mode (str): ``"lost"`` (read timeout after landing),
                ``"bad_gateway"`` (502 after landing) or ``"ok"``.
        """
        self.mode: str = mode
        self.posts: list[dict[str, Any]] = []
        self.gets: int = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request.

        Args:
            request (httpx.Request): The request.

        Returns:
            httpx.Response: The scripted answer.

        Raises:
            httpx.ReadTimeout: When the refund answer is lost.
        """
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/charge/ch_1":
            self.gets += 1
            return httpx.Response(
                200,
                json={
                    "charge": {
                        "correlationID": "order-1",
                        "value": 1000,
                        "status": "COMPLETED",
                    },
                },
            )
        if request.method == "GET" and path == "/api/v1/charge/order-1/refund":
            return httpx.Response(
                200,
                json={
                    "refunds": [
                        {
                            "correlationID": body["correlationID"],
                            "value": body["value"],
                            "status": "IN_PROCESSING",
                            "refundId": f"r{index}",
                        }
                        for index, body in enumerate(self.posts)
                    ],
                },
            )
        if request.method == "POST" and path == "/api/v1/charge/order-1/refund":
            body = json.loads(request.content)
            self.posts.append(body)
            if self.mode == "lost":
                raise httpx.ReadTimeout("answer lost", request=request)
            if self.mode == "bad_gateway":
                return httpx.Response(502, json={"error": "bad gateway"})
            return httpx.Response(
                200,
                json={"refund": {**body, "status": "IN_PROCESSING", "refundId": "r0"}},
            )
        return httpx.Response(404, json={"error": path})


def _http(fake: FakeOpenPix) -> HTTPClient:
    return HTTPClient(
        base_url="https://api.openpix.invalid",
        default_headers={"Authorization": "dummy-appid"},
        transport=httpx.MockTransport(fake),
        retry_policy=FAST_RETRIES,
    )


@pytest.mark.parametrize("mode", ["lost", "bad_gateway"])
async def test_a_failed_refund_post_is_sent_once_and_read_back(mode: str) -> None:
    fake = FakeOpenPix(mode)
    async with _http(fake) as http:
        provider = OpenPixPixProvider(OpenPixClient(http))
        refund = await provider.refund_pix_charge(
            "ch_1",
            1000,
            refund_reference="ticket-42-refund",
        )
    assert len(fake.posts) == 1
    assert refund.amount_cents == 1000


async def test_the_reads_keep_the_transport_retries() -> None:
    """Only the refund write loses its retries; a read is safe to repeat."""
    attempts: list[str] = []
    fake = FakeOpenPix("ok")

    def flaky(request: httpx.Request) -> httpx.Response:
        attempts.append(request.method)
        if request.method == "GET" and attempts.count("GET") == 1:
            return httpx.Response(503)
        return fake(request)

    async with HTTPClient(
        base_url="https://api.openpix.invalid",
        transport=httpx.MockTransport(flaky),
        retry_policy=FAST_RETRIES,
    ) as http:
        provider = OpenPixPixProvider(OpenPixClient(http))
        await provider.refund_pix_charge("ch_1", 500, refund_reference="r-1")
        assert http.retry_policy.max_attempts == 3
    assert attempts.count("POST") == 1
    assert fake.gets == 1
