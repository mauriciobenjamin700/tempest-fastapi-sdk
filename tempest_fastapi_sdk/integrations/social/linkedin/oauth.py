"""Async OAuth 2.0 helper for LinkedIn member and organization publishing.

Separates personal publishing scopes (:data:`LINKEDIN_PERSONAL_SCOPES`)
from organization scopes (:data:`LINKEDIN_ORGANIZATION_SCOPES`) so
applications that only have LinkedIn's *Share on LinkedIn* + *Sign In with
LinkedIn using OpenID Connect* products enabled do not accidentally request
``w_organization_social`` and get rejected during consent.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import httpx
from pydantic import ValidationError

from tempest_fastapi_sdk.integrations.social.linkedin._errors import (
    raise_for_linkedin_response,
)
from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
    LINKEDIN_AUTH_URL,
    LINKEDIN_BASE_URL,
    LINKEDIN_PERSONAL_SCOPES,
    LINKEDIN_TOKEN_URL,
    LINKEDIN_USERINFO_PATH,
)
from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
    LinkedInTokenSchema,
    LinkedInUserInfoSchema,
)
from tempest_fastapi_sdk.utils.http_client import CircuitOpenError, HTTPClient

if TYPE_CHECKING:
    from tempest_fastapi_sdk.utils.retry import RetryPolicy


class LinkedInOAuthClient:
    """OAuth 2.0 client for LinkedIn authorization, token exchange and userinfo.

    Handles the three calls a service needs before constructing a per-user
    :class:`LinkedInClient`:

    1. :meth:`authorization_url` builds the LinkedIn consent URL without
       mixing organization scopes into personal defaults.
    2. :meth:`exchange_code` swaps the callback ``code`` for an access token
       via ``POST /oauth/v2/accessToken``.
    3. :meth:`get_userinfo` reads ``GET /v2/userinfo`` so the service can
       obtain ``userinfo.person_urn`` (``urn:li:person:<sub>``).

    Example:
        >>> oauth = LinkedInOAuthClient(
        ...     client_id="app-id",
        ...     client_secret="app-secret",
        ... )
        >>> url = oauth.authorization_url(
        ...     redirect_uri="https://app.example.com/linkedin/callback",
        ...     state="csrf-token",
        ... )
    """

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        auth_url: str = LINKEDIN_AUTH_URL,
        token_url: str = LINKEDIN_TOKEN_URL,
        api_base_url: str = LINKEDIN_BASE_URL,
        timeout: float = 30.0,
        retry_policy: RetryPolicy | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        enabled: bool = True,
    ) -> None:
        """Initialize the LinkedIn OAuth client.

        Args:
            client_id (str): LinkedIn OAuth application client id.
            client_secret (str): LinkedIn OAuth application client secret.
            auth_url (str): Authorization endpoint URL. Defaults to
                :data:`LINKEDIN_AUTH_URL`.
            token_url (str): Token exchange endpoint URL. Defaults to
                :data:`LINKEDIN_TOKEN_URL`.
            api_base_url (str): LinkedIn API host used for ``/v2/userinfo``.
                Defaults to :data:`LINKEDIN_BASE_URL`.
            timeout (float): Per-request timeout in seconds. Defaults to
                ``30.0``.
            retry_policy (RetryPolicy | None): Optional retry policy for
                outbound HTTP calls.
            transport (httpx.AsyncBaseTransport | None): Optional transport
                override (pass ``httpx.MockTransport`` in tests).
            enabled (bool): Kill-switch mirror of ``LINKEDIN_ENABLED``. When
                ``False``, every method raises
                :class:`~tempest_fastapi_sdk.exceptions.IntegrationDisabledException`.

        Raises:
            ValueError: When ``auth_url``, ``token_url`` or ``api_base_url``
                is empty, or ``timeout`` is not a finite positive number.
        """
        normalized_auth_url: str = auth_url.strip()
        normalized_token_url: str = token_url.strip()
        normalized_api_base: str = api_base_url.strip().rstrip("/")
        if not normalized_auth_url:
            raise ValueError("LinkedIn auth_url must be a non-empty URL")
        if not normalized_token_url:
            raise ValueError("LinkedIn token_url must be a non-empty URL")
        if not normalized_api_base:
            raise ValueError("LinkedIn api_base_url must be a non-empty URL")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("LinkedIn timeout must be a finite positive number")

        self._client_id: str = client_id.strip()
        self._client_secret: str = client_secret.strip()
        self._auth_url: str = normalized_auth_url
        self._token_url: str = normalized_token_url
        self._api_base_url: str = normalized_api_base
        self._enabled: bool = enabled
        self._http: HTTPClient = HTTPClient(
            timeout=timeout,
            retry_policy=retry_policy,
            default_headers={"Accept": "application/json"},
            transport=transport,
        )

    async def __aenter__(self) -> LinkedInOAuthClient:
        """Enter async context and return ``self``.

        Returns:
            LinkedInOAuthClient: This client instance.
        """
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the internal HTTP client on context exit."""
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool. Safe to call twice."""
        await self._http.aclose()

    def _ensure_enabled(self) -> None:
        """Refuse calls when the integration kill-switch is turned off.

        Raises:
            IntegrationDisabledException: Always raised when ``enabled`` is
                ``False``.
        """
        if not self._enabled:
            from tempest_fastapi_sdk.exceptions.integration import (
                IntegrationDisabledException,
            )

            raise IntegrationDisabledException("linkedin")

    def authorization_url(
        self,
        *,
        redirect_uri: str,
        state: str,
        scopes: Sequence[str] = LINKEDIN_PERSONAL_SCOPES,
    ) -> str:
        """Build the LinkedIn OAuth 2.0 consent URL.

        Defaults strictly to :data:`LINKEDIN_PERSONAL_SCOPES` so personal
        member flows never request organization scopes. Pass
        :data:`LINKEDIN_ORGANIZATION_SCOPES` explicitly when the LinkedIn app
        is approved for organization publishing.

        Args:
            redirect_uri (str): Exact callback URL registered in the LinkedIn
                Developer Portal.
            state (str): Opaque CSRF token generated per login attempt.
            scopes (Sequence[str]): OAuth scopes to request. Defaults to
                :data:`LINKEDIN_PERSONAL_SCOPES`.

        Returns:
            str: Fully encoded authorization URL to redirect the browser to.

        Raises:
            IntegrationDisabledException: When ``enabled`` is ``False``.
            ValueError: When ``client_id``, ``redirect_uri``, ``state`` or
                ``scopes`` is empty or contains blank entries.
        """
        self._ensure_enabled()
        if not self._client_id:
            raise ValueError("LinkedIn client_id must be non-empty")
        normalized_redirect: str = redirect_uri.strip()
        if not normalized_redirect:
            raise ValueError("LinkedIn redirect_uri must be a non-empty URL")
        normalized_state: str = state.strip()
        if not normalized_state:
            raise ValueError("LinkedIn OAuth state must be a non-empty string")

        cleaned_scopes: list[str] = []
        for scope in scopes:
            item: str = scope.strip()
            if not item:
                raise ValueError("LinkedIn OAuth scopes cannot contain empty values")
            if item not in cleaned_scopes:
                cleaned_scopes.append(item)
        if not cleaned_scopes:
            raise ValueError("LinkedIn OAuth requires at least one scope")

        query: str = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": normalized_redirect,
                "state": normalized_state,
                "scope": " ".join(cleaned_scopes),
            }
        )
        return f"{self._auth_url}?{query}"

    async def exchange_code(
        self,
        code: str,
        *,
        redirect_uri: str,
    ) -> LinkedInTokenSchema:
        """Exchange an authorization ``code`` for an OAuth access token.

        Sends an ``application/x-www-form-urlencoded`` ``POST`` to
        ``/oauth/v2/accessToken``.

        Args:
            code (str): Authorization code received on the OAuth callback.
            redirect_uri (str): Exact callback URL used in
                :meth:`authorization_url`.

        Returns:
            LinkedInTokenSchema: Parsed token payload including
            ``access_token`` and ``expires_in``.

        Raises:
            IntegrationDisabledException: When ``enabled`` is ``False``.
            ValueError: When ``client_id``, ``client_secret``, ``code`` or
                ``redirect_uri`` is empty.
            LinkedInApiException: When LinkedIn rejects the code or cannot
                be reached.
        """
        self._ensure_enabled()
        if not self._client_id:
            raise ValueError("LinkedIn client_id must be non-empty")
        if not self._client_secret:
            raise ValueError("LinkedIn client_secret must be non-empty")
        normalized_code: str = code.strip()
        if not normalized_code:
            raise ValueError("LinkedIn authorization code must be non-empty")
        normalized_redirect: str = redirect_uri.strip()
        if not normalized_redirect:
            raise ValueError("LinkedIn redirect_uri must be a non-empty URL")

        try:
            response = await self._http.post(
                self._token_url,
                data={
                    "grant_type": "authorization_code",
                    "code": normalized_code,
                    "redirect_uri": normalized_redirect,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                },
            )
        except (httpx.HTTPError, CircuitOpenError) as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=None,
                reason="network_error",
                message="Could not reach LinkedIn OAuth token endpoint",
            ) from exc

        if response.is_error:
            raise_for_linkedin_response(response)

        try:
            payload: object = response.json()
        except ValueError as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=response.status_code,
                reason="invalid_response",
                message="LinkedIn token endpoint returned invalid JSON",
            ) from exc
        if not isinstance(payload, Mapping):
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=response.status_code,
                reason="invalid_response",
                message="LinkedIn token endpoint returned an unexpected JSON payload",
            )
        try:
            return LinkedInTokenSchema.model_validate(payload)
        except ValidationError as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=response.status_code,
                reason="invalid_response",
                message="LinkedIn token response did not match the expected schema",
            ) from exc

    async def get_userinfo(self, access_token: str) -> LinkedInUserInfoSchema:
        """Fetch the authenticated member's OpenID Connect profile.

        Calls ``GET /v2/userinfo`` with ``Authorization: Bearer``. Read
        ``userinfo.person_urn`` on the returned schema to obtain the author
        URN (``urn:li:person:<sub>``) for personal posts.

        Args:
            access_token (str): OAuth 2.0 bearer token granted with
                ``openid`` and ``profile`` scopes.

        Returns:
            LinkedInUserInfoSchema: Member profile with ``person_urn``.

        Raises:
            IntegrationDisabledException: When ``enabled`` is ``False``.
            ValueError: When ``access_token`` is empty.
            LinkedInApiException: When LinkedIn rejects the token (``401``/
                ``403``/``429``) or cannot be reached.
        """
        self._ensure_enabled()
        token: str = access_token.strip()
        if not token:
            raise ValueError("LinkedIn access_token must be non-empty")

        url: str = f"{self._api_base_url}{LINKEDIN_USERINFO_PATH}"
        try:
            response = await self._http.get(
                url,
                headers={"Authorization": f"Bearer {token}"},
            )
        except (httpx.HTTPError, CircuitOpenError) as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=None,
                reason="network_error",
                message="Could not reach LinkedIn userinfo endpoint",
            ) from exc

        if response.is_error:
            raise_for_linkedin_response(response)

        try:
            payload: object = response.json()
        except ValueError as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=response.status_code,
                reason="invalid_response",
                message="LinkedIn userinfo endpoint returned invalid JSON",
            ) from exc
        if not isinstance(payload, Mapping):
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=response.status_code,
                reason="invalid_response",
                message=(
                    "LinkedIn userinfo endpoint returned an unexpected JSON payload"
                ),
            )
        try:
            return LinkedInUserInfoSchema.model_validate(payload)
        except ValidationError as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=response.status_code,
                reason="invalid_response",
                message="LinkedIn userinfo response did not match the expected schema",
            ) from exc


__all__: list[str] = ["LinkedInOAuthClient"]
