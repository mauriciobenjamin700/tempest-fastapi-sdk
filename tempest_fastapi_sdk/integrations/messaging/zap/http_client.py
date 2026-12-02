"""Factory for the :class:`~tempest_fastapi_sdk.utils.HTTPClient` zap-api expects.

Authentication with the zap-api gateway is a single header — ``x-api-key`` —
sent on every request. Centralizing its construction here keeps consumers from
re-typing the header spelling, forgetting to reject empty credentials at boot,
or duplicating ``HTTPClient(...)`` wiring across services.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.utils.http_client import HTTPClient, RetryPolicy

if TYPE_CHECKING:
    import httpx

ZAP_API_KEY_HEADER: str = "x-api-key"
"""Authentication header expected by every protected zap-api route."""


def zap_http_client(
    base_url: str,
    api_key: str,
    *,
    timeout: float = 10.0,
    retry_policy: RetryPolicy | None = None,
    extra_headers: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HTTPClient:
    """Build an :class:`HTTPClient` configured for the zap-api gateway.

    Args:
        base_url (str): Gateway root URL (for example
            ``"http://127.0.0.1:3000"``). Leading and trailing whitespace is
            stripped; empty or blank values are rejected.
        api_key (str): Consumer API key issued by the gateway, attached as the
            ``x-api-key`` default header. Empty or blank values are rejected.
        timeout (float): Per-request timeout in seconds. Must be a positive
            finite number. Default: ``10.0``.
        retry_policy (RetryPolicy | None): Retry configuration. ``None`` keeps
            the :class:`HTTPClient` default.
        extra_headers (Mapping[str, str] | None): Additional default headers
            merged on top of the authentication header.
        transport (httpx.AsyncBaseTransport | None): Transport override — pass
            an ``httpx.MockTransport`` in tests to exercise the client without
            network calls.

    Returns:
        HTTPClient: A client pointed at ``base_url`` with ``x-api-key`` set in
        its default headers.

    Raises:
        ValueError: If ``base_url`` or ``api_key`` is empty/whitespace, or if
            ``timeout`` is not a positive finite number.
    """
    cleaned_base_url: str = base_url.strip()
    if not cleaned_base_url:
        raise ValueError("base_url must be a non-empty URL")
    cleaned_api_key: str = api_key.strip()
    if not cleaned_api_key:
        raise ValueError("api_key must be a non-empty string")
    if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be a positive finite number")

    headers: dict[str, str] = {
        ZAP_API_KEY_HEADER: cleaned_api_key,
    }
    if extra_headers:
        headers.update(extra_headers)
    return HTTPClient(
        base_url=cleaned_base_url,
        timeout=timeout,
        retry_policy=retry_policy,
        default_headers=headers,
        transport=transport,
    )


__all__: list[str] = [
    "ZAP_API_KEY_HEADER",
    "zap_http_client",
]
