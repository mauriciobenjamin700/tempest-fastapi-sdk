"""Endpoints, protocol headers and HTTP client factory for LinkedIn APIs.

LinkedIn's versioned REST APIs (``/rest/posts``, ``/rest/images``) require
two headers on every call:

* ``LinkedIn-Version`` in ``YYYYMM`` format, pinning the monthly API
  release this client was written against;
* ``X-Restli-Protocol-Version: 2.0.0``, selecting Rest.li 2.0 encoding for
  URNs and query parameters.

The OAuth 2.0 endpoints and scope profiles live here as well so personal
member publishing (``LINKEDIN_PERSONAL_SCOPES``) and organization page
publishing (``LINKEDIN_ORGANIZATION_SCOPES``) stay cleanly separated.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.utils.http_client import HTTPClient, RetryPolicy

if TYPE_CHECKING:
    import httpx

LINKEDIN_BASE_URL: str = "https://api.linkedin.com"
"""Base URL of LinkedIn's REST API host, without trailing slash."""

LINKEDIN_API_VERSION: str = "202505"
"""Default ``LinkedIn-Version`` header value (``YYYYMM``) pinned by the SDK.

Override per client via :func:`linkedin_http_client` or per deployment via
``LINKEDIN_API_VERSION`` on
:class:`~tempest_fastapi_sdk.settings.LinkedInSettings`.
"""

LINKEDIN_RESTLI_PROTOCOL_VERSION: str = "2.0.0"
"""Rest.li protocol version sent in ``X-Restli-Protocol-Version``."""

LINKEDIN_VERSION_HEADER: str = "LinkedIn-Version"
"""Header carrying the ``YYYYMM`` LinkedIn API version."""

LINKEDIN_RESTLI_PROTOCOL_HEADER: str = "X-Restli-Protocol-Version"
"""Header declaring Rest.li 2.0 protocol semantics."""

LINKEDIN_RESTLI_ID_HEADER: str = "x-restli-id"
"""Response header carrying the created post URN on ``201`` from ``/rest/posts``."""

LINKEDIN_AUTH_URL: str = "https://www.linkedin.com/oauth/v2/authorization"
"""LinkedIn OAuth 2.0 authorization endpoint."""

LINKEDIN_TOKEN_URL: str = "https://www.linkedin.com/oauth/v2/accessToken"
"""LinkedIn OAuth 2.0 token exchange endpoint."""

LINKEDIN_USERINFO_PATH: str = "/v2/userinfo"
"""OpenID Connect userinfo endpoint returning ``sub`` for ``urn:li:person:<sub>``."""

LINKEDIN_PERSONAL_SCOPES: tuple[str, ...] = (
    "openid",
    "profile",
    "w_member_social",
)
"""Default OAuth scopes for personal profile publishing.

Intentionally excludes organization scopes so apps without LinkedIn's
Community Management API approval are not rejected during consent.
"""

LINKEDIN_ORGANIZATION_SCOPES: tuple[str, ...] = (
    "openid",
    "profile",
    "w_organization_social",
    "r_organization_social",
)
"""OAuth scopes for publishing and reading on behalf of organization pages.

Requires LinkedIn's Community Management API product approval on the app;
pass explicitly to :meth:`LinkedInOAuthClient.authorization_url` only when
the app has those scopes enabled.
"""

_API_VERSION_PATTERN: re.Pattern[str] = re.compile(r"^\d{6}$")


def validate_linkedin_api_version(api_version: str) -> str:
    """Validate a ``YYYYMM`` value for the ``LinkedIn-Version`` header.

    Args:
        api_version (str): Candidate version string (for example ``"202505"``).

    Returns:
        str: Stripped, validated ``YYYYMM`` version string.

    Raises:
        ValueError: When ``api_version`` does not match ``YYYYMM`` or its
            month component is outside ``01``-``12``.
    """
    normalized: str = api_version.strip()
    if not _API_VERSION_PATTERN.fullmatch(normalized):
        raise ValueError(
            f"invalid LinkedIn api_version {api_version!r}: expected YYYYMM format"
        )
    month: int = int(normalized[4:6])
    if month < 1 or month > 12:
        raise ValueError(
            f"invalid LinkedIn api_version {api_version!r}: month must be 01..12"
        )
    return normalized


def linkedin_http_client(
    access_token: str,
    *,
    api_version: str = LINKEDIN_API_VERSION,
    base_url: str = LINKEDIN_BASE_URL,
    timeout: float = 30.0,
    retry_policy: RetryPolicy | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HTTPClient:
    """Build an :class:`HTTPClient` configured for LinkedIn's versioned REST APIs.

    Attaches ``Authorization: Bearer <access_token>``, ``LinkedIn-Version``,
    ``X-Restli-Protocol-Version: 2.0.0``, ``Content-Type: application/json``,
    and ``Accept: application/json`` as default headers on every request.

    Args:
        access_token (str): OAuth 2.0 bearer token for the member or
            organization administrator.
        api_version (str): ``YYYYMM`` string sent in ``LinkedIn-Version``.
            Defaults to :data:`LINKEDIN_API_VERSION`.
        base_url (str): API host without trailing slash. Override only for
            a proxy or local fixture server.
        timeout (float): Per-request timeout in seconds. Must be positive
            and finite. Defaults to ``30.0``.
        retry_policy (RetryPolicy | None): Optional retry policy; ``None``
            keeps the SDK default.
        transport (httpx.AsyncBaseTransport | None): Optional transport
            override (pass ``httpx.MockTransport`` in offline tests).

    Returns:
        HTTPClient: Ready-to-use HTTP client for :class:`LinkedInClient`.

    Raises:
        ValueError: When ``access_token`` is empty, ``api_version`` is not a
            valid ``YYYYMM`` string, ``base_url`` is empty, or ``timeout``
            is not a finite positive number.
    """
    token: str = access_token.strip()
    if not token:
        raise ValueError("LinkedIn access_token must be a non-empty string")
    version: str = validate_linkedin_api_version(api_version)
    normalized_base_url: str = base_url.strip().rstrip("/")
    if not normalized_base_url:
        raise ValueError("LinkedIn base_url must be a non-empty URL")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("LinkedIn timeout must be a finite positive number")

    headers: dict[str, str] = {
        "Authorization": f"Bearer {token}",
        LINKEDIN_VERSION_HEADER: version,
        LINKEDIN_RESTLI_PROTOCOL_HEADER: LINKEDIN_RESTLI_PROTOCOL_VERSION,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    return HTTPClient(
        base_url=normalized_base_url,
        timeout=timeout,
        retry_policy=retry_policy,
        default_headers=headers,
        transport=transport,
    )


__all__: list[str] = [
    "LINKEDIN_API_VERSION",
    "LINKEDIN_AUTH_URL",
    "LINKEDIN_BASE_URL",
    "LINKEDIN_ORGANIZATION_SCOPES",
    "LINKEDIN_PERSONAL_SCOPES",
    "LINKEDIN_RESTLI_ID_HEADER",
    "LINKEDIN_RESTLI_PROTOCOL_HEADER",
    "LINKEDIN_RESTLI_PROTOCOL_VERSION",
    "LINKEDIN_TOKEN_URL",
    "LINKEDIN_USERINFO_PATH",
    "LINKEDIN_VERSION_HEADER",
    "linkedin_http_client",
    "validate_linkedin_api_version",
]
