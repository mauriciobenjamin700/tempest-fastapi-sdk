"""Tests for ``zap_http_client`` and ``ZAP_API_KEY_HEADER``."""

from __future__ import annotations

import math

import httpx
import pytest

from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_API_KEY_HEADER,
    SendTextRequest,
    ZapClient,
    zap_http_client,
)
from tempest_fastapi_sdk.utils.retry import RetryPolicy


class TestZapHttpClientValidation:
    """Construction rejects missing credentials or invalid timeouts up front."""

    @pytest.mark.parametrize("bad_url", ["", "   ", "\t\n"])
    def test_rejects_empty_or_whitespace_base_url(self, bad_url: str) -> None:
        """Blank ``base_url`` raises ``ValueError`` before creating the client."""
        with pytest.raises(ValueError, match="base_url"):
            zap_http_client(bad_url, "zap_key")

    @pytest.mark.parametrize("bad_key", ["", "   ", "\t\n"])
    def test_rejects_empty_or_whitespace_api_key(self, bad_key: str) -> None:
        """Blank ``api_key`` raises ``ValueError`` before creating the client."""
        with pytest.raises(ValueError, match="api_key"):
            zap_http_client("http://127.0.0.1:3000", bad_key)

    @pytest.mark.parametrize(
        "bad_timeout",
        [0.0, -1.0, math.nan, math.inf, -math.inf, True, False],
    )
    def test_rejects_invalid_timeout(self, bad_timeout: float) -> None:
        """Non-positive, non-finite or boolean ``timeout`` raises ``ValueError``."""
        with pytest.raises(ValueError, match="timeout"):
            zap_http_client(
                "http://127.0.0.1:3000",
                "zap_key",
                timeout=bad_timeout,
            )


class TestZapHttpClientRequests:
    """Outgoing requests carry ``x-api-key``, extra headers and configured options."""

    def test_header_constant_value(self) -> None:
        """``ZAP_API_KEY_HEADER`` matches the gateway's authentication header."""
        assert ZAP_API_KEY_HEADER == "x-api-key"

    async def test_sends_x_api_key_and_strips_surrounding_whitespace(self) -> None:
        """Auth header is attached on every request through ``ZapClient``."""
        recorded: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the request and answer with a synthetic 202.

            Args:
                request (httpx.Request): Outgoing HTTP request.

            Returns:
                httpx.Response: Accepted send response.
            """
            recorded.append(request)
            return httpx.Response(
                202,
                json={"id": "out-42", "status": "queued", "deduped": False},
            )

        async with zap_http_client(
            "  http://127.0.0.1:3000  ",
            "  zap_secret_key  ",
            transport=httpx.MockTransport(handler),
        ) as http:
            client: ZapClient = ZapClient(http)
            accepted = await client.send_text(
                body=SendTextRequest(to="5511999999999", text="ola"),
            )

        assert accepted.id == "out-42"
        assert len(recorded) == 1
        assert str(recorded[0].url) == "http://127.0.0.1:3000/message/send-text"
        assert recorded[0].headers[ZAP_API_KEY_HEADER] == "zap_secret_key"

    async def test_merges_extra_headers_and_forwards_retry_policy_and_timeout(
        self,
    ) -> None:
        """``extra_headers``, ``timeout`` and ``retry_policy`` reach ``HTTPClient``."""
        recorded: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the request and return 200 JSON.

            Args:
                request (httpx.Request): Outgoing HTTP request.

            Returns:
                httpx.Response: Minimal JSON response.
            """
            recorded.append(request)
            return httpx.Response(200, json={"status": "connected"})

        policy: RetryPolicy = RetryPolicy(max_attempts=2)
        async with zap_http_client(
            "http://127.0.0.1:3000",
            "zap_secret_key",
            timeout=25.0,
            retry_policy=policy,
            extra_headers={"X-Tenant": "acme"},
            transport=httpx.MockTransport(handler),
        ) as http:
            assert http.timeout == 25.0
            assert http.retry_policy is policy
            response = await http.get("/session/status")
            assert response.status_code == 200

        assert len(recorded) == 1
        assert recorded[0].headers[ZAP_API_KEY_HEADER] == "zap_secret_key"
        assert recorded[0].headers["X-Tenant"] == "acme"
