"""The generic OpenID Connect provider client.

Split out of ``tempest_fastapi_sdk/api/oauth.py`` (#1064); every public name
is re-exported from :mod:`tempest_fastapi_sdk.api.oauth`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.api._oauth_base import (
    OAuthError,
    OAuthProviderUnavailableException,
    OAuthTokens,
    OAuthUser,
    _as_bool,
    _assert_audience,
)
from tempest_fastapi_sdk.api._oauth_clients import (
    _BaseOAuthClient,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthTokenRejectedException,
)
from tempest_fastapi_sdk.utils.http_client import CircuitOpenError, HTTPClient

try:
    import httpx as _httpx
except ImportError:  # pragma: no cover - guarded by [http] extra
    _httpx: Any = None  # type: ignore[no-redef]


if TYPE_CHECKING:
    from tempest_fastapi_sdk.api.oidc_verifier import OIDCTokenVerifier


class OIDCProvider(_BaseOAuthClient):
    """Generic OIDC provider — works with any conformant IdP.

    Pass the authorize / token / userinfo endpoints explicitly,
    or fetch them once at boot from the IdP's discovery document
    at ``${issuer}/.well-known/openid-configuration`` and pass the
    URLs in. Default scopes: ``openid email profile``.

    With a ``token_verifier``, the access token is checked **offline**
    against the realm's published signing keys: the audience check and
    the identity both come from the verified claims, and neither
    ``tokeninfo_url`` nor ``userinfo_url`` is called. Without one, the
    provider asks the IdP, exactly as before.
    """

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        authorize_url: str,
        token_url: str,
        userinfo_url: str | None = None,
        tokeninfo_url: str | None = None,
        introspection_url: str | None = None,
        provider_name: str = "oidc",
        scopes: list[str] | None = None,
        http_client: HTTPClient | None = None,
        extra_audiences: Sequence[str] = (),
        token_verifier: OIDCTokenVerifier | None = None,
    ) -> None:
        """Initialize.

        Args:
            client_id (str): App client id at the IdP.
            client_secret (str): App client secret.
            redirect_uri (str): Registered callback URL.
            authorize_url (str): IdP's authorize endpoint.
            token_url (str): IdP's token endpoint.
            userinfo_url (str | None): IdP's userinfo endpoint.
                ``None`` requires you to override
                :meth:`_parse_user` to read claims from the
                ``id_token``.
            tokeninfo_url (str | None): A tokeninfo endpoint called as
                ``GET <url>?access_token=<token>`` (Google's shape), used
                to check which application a presented token was issued
                to. **Not** for RFC 7662 introspection: measured on
                Keycloak 26.3, that ``GET`` answers ``405`` and every
                token is refused — use ``introspection_url``.
            introspection_url (str | None): The IdP's RFC 7662
                introspection endpoint (Keycloak:
                ``<issuer>/protocol/openid-connect/token/introspect``).
                Called as ``POST token=<token>`` authenticated with
                ``client_id`` / ``client_secret`` in the form body, the
                same ``client_secret_post`` the code exchange uses.
                ``None`` of this, ``tokeninfo_url`` and
                ``token_verifier`` leaves
                ``POST /auth/oauth/{provider}/token`` refusing for this
                provider — the redirect flow is unaffected.
            provider_name (str): Key embedded in
                :attr:`OAuthUser.provider` (e.g. ``"oidc:auth0"``).
            scopes (list[str] | None): Scopes to request.
            http_client (HTTPClient | None): Shared client.
            extra_audiences (Sequence[str]): Other client ids of the
                same application whose tokens the token-in-hand route
                accepts.
            token_verifier (OIDCTokenVerifier | None): Offline verifier
                for the realm's signed access tokens. When set,
                :meth:`verify_token_audience` and :meth:`fetch_user`
                read the verified claims instead of calling
                ``tokeninfo_url`` / ``userinfo_url``. ``None`` keeps the
                round-trip behavior.

        Raises:
            ValueError: When both ``tokeninfo_url`` and
                ``introspection_url`` are given: they are two ways to
                ask the same question, and silently preferring one would
                hide a misconfiguration.
        """
        if tokeninfo_url is not None and introspection_url is not None:
            raise ValueError(
                "pass tokeninfo_url or introspection_url, not both",
            )
        self._introspection_url: str | None = introspection_url
        self._token_verifier: OIDCTokenVerifier | None = token_verifier
        self._authorize_url: str = authorize_url
        self._token_url: str = token_url
        self._userinfo_url: str | None = userinfo_url
        self._tokeninfo_url: str | None = tokeninfo_url
        self.provider_name = provider_name
        super().__init__(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            scopes=scopes,
            http_client=http_client,
            extra_audiences=extra_audiences,
        )

    def _default_scopes(self) -> list[str]:
        return ["openid", "email", "profile"]

    @property
    def authorize_url(self) -> str:
        """The provider's authorization endpoint, from discovery or config.

        Returns:
            str: The configured endpoint URL.
        """
        return self._authorize_url

    @property
    def token_url(self) -> str:
        """The provider's token endpoint, from discovery or config.

        Returns:
            str: The configured endpoint URL.
        """
        return self._token_url

    @property
    def userinfo_url(self) -> str | None:
        """The provider's userinfo endpoint, when it advertises one.

        Returns:
            str | None: The endpoint URL, or ``None`` when the provider
                advertises none.
        """
        return self._userinfo_url

    @property
    def tokeninfo_url(self) -> str | None:
        """The IdP's token-introspection endpoint, when one was wired.

        Returns:
            str | None: The endpoint URL, or ``None`` — which keeps
            ``POST /auth/oauth/{provider}/token`` refusing for this
            provider, since its audience cannot be checked.
        """
        return self._tokeninfo_url

    @property
    def introspection_url(self) -> str | None:
        """The IdP's RFC 7662 introspection endpoint, when one was wired.

        Returns:
            str | None: The endpoint URL, or ``None``.
        """
        return self._introspection_url

    def _unavailable(self, reason: str) -> OAuthProviderUnavailableException:
        """Build the 502 for an introspection endpoint that did not answer.

        Args:
            reason (str): Which part of the call failed.

        Returns:
            OAuthProviderUnavailableException: The exception to raise.
        """
        return OAuthProviderUnavailableException(
            details={"provider": self.provider_name, "reason": reason},
        )

    async def _introspect(self, tokens: OAuthTokens, url: str) -> None:
        """Ask the RFC 7662 introspection endpoint about the token.

        Measured against Keycloak 26.3: an unknown or garbage token
        answers ``200 {"active": false}``, a wrong client secret
        answers ``401``, and a live token answers ``active: true`` with
        ``aud: "account"`` and ``azp`` naming the client — so the
        audience check reads ``azp`` too.

        The status taxonomy follows whose fault the failure is:

        * ``active`` other than ``true`` →
          :class:`OAuthTokenRejectedException` (401). RFC 7662 makes
          ``active`` required, so a missing one is not trusted.
        * Transport error, open circuit, 5xx, or a body that is not a
          JSON object → :class:`OAuthProviderUnavailableException`
          (502); retrying later can work.
        * Any other 4xx → :class:`OAuthError` (502). The introspection
          endpoint refused **our** client credentials or request, and a
          401 to the caller would blame them for our configuration.

        Args:
            tokens (OAuthTokens): The bundle the caller presented.
            url (str): The introspection endpoint.

        Raises:
            OAuthTokenRejectedException: When the token is not active.
            OAuthTokenAudienceMismatchException: When the token was
                issued to another client.
            OAuthProviderUnavailableException: When the endpoint cannot
                be reached or answers 5xx / non-JSON.
            OAuthError: When the endpoint refuses our client.
        """
        assert _httpx is not None, "guarded by HTTPClient"
        try:
            response = await self._http.post(
                url,
                data={
                    "token": tokens.access_token,
                    "token_type_hint": "access_token",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                },
                headers={"Accept": "application/json"},
            )
        except (_httpx.HTTPError, CircuitOpenError) as error:
            raise self._unavailable("unreachable") from error
        if response.status_code >= 500:
            raise self._unavailable(f"status {response.status_code}")
        if response.status_code >= 400:
            raise OAuthError(
                message=(f"introspection refused the client ({response.status_code})"),
                details={
                    "provider": self.provider_name,
                    "status": response.status_code,
                },
            )
        try:
            payload: Any = response.json()
        except ValueError as error:
            raise self._unavailable("not json") from error
        if not isinstance(payload, dict):
            raise self._unavailable("not an introspection response")
        if payload.get("active") is not True:
            raise OAuthTokenRejectedException(
                details={"provider": self.provider_name, "reason": "inactive"},
            )
        _assert_audience(
            payload,
            accepted=(self.client_id, *self.extra_audiences),
            details={"provider": self.provider_name},
        )

    async def _verified_claims(
        self,
        tokens: OAuthTokens,
        verifier: OIDCTokenVerifier,
    ) -> dict[str, Any]:
        """Verify the access token offline and return its claims.

        Args:
            tokens (OAuthTokens): The bundle to verify.
            verifier (OIDCTokenVerifier): The configured verifier.

        Returns:
            dict[str, Any]: The verified claims.
        """
        return await verifier.verify(
            tokens.access_token,
            accepted_audiences=(self.client_id, *self.extra_audiences),
        )

    async def verify_token_audience(self, tokens: OAuthTokens) -> None:
        """Refuse a token minted for another application, or forged.

        With a ``token_verifier`` the token's signature, ``iss``,
        ``exp`` and audience are checked offline against the realm's
        signing keys. Without one, an ``introspection_url`` is asked by
        RFC 7662 ``POST`` (see :meth:`_introspect`), and without that the
        ``tokeninfo_url`` is asked by ``GET``, as in
        :meth:`_BaseOAuthClient.verify_token_audience`.

        Args:
            tokens (OAuthTokens): The bundle the caller presented.

        Raises:
            OAuthTokenRejectedException: When the token is malformed,
                signed by an unknown key, expired or from another
                issuer — or when the IdP refuses it.
            OAuthTokenAudienceMismatchException: When the token was
                issued to a different client.
            OAuthProviderUnavailableException: When the realm's signing
                keys or its introspection endpoint cannot be read.
            OAuthError: When the introspection endpoint refuses our
                client credentials.
            OAuthAudienceUnverifiableException: When no verifier,
                ``introspection_url`` or ``tokeninfo_url`` is configured.
        """
        if self._token_verifier is not None:
            await self._verified_claims(tokens, self._token_verifier)
            return
        if self._introspection_url is not None:
            await self._introspect(tokens, self._introspection_url)
            return
        await super().verify_token_audience(tokens)

    async def fetch_user(self, tokens: OAuthTokens) -> OAuthUser:
        """Resolve the access token to a normalized :class:`OAuthUser`.

        With a ``token_verifier`` the identity is read from the verified
        access-token claims with no round-trip to the IdP. The token is
        verified again here rather than trusted from an earlier call —
        the signing key is cached, so the second check costs no request.
        The claims only carry ``email`` / ``name`` when the realm puts
        them in the access token.

        Args:
            tokens (OAuthTokens): The bundle to resolve.

        Returns:
            OAuthUser: Normalized identity.

        Raises:
            OAuthTokenRejectedException: When offline verification
                refuses the token.
            OAuthTokenAudienceMismatchException: When the token was
                issued to a different client.
            OAuthProviderUnavailableException: When the realm's signing
                keys cannot be read.
            OAuthError: When the userinfo endpoint rejects the token
                (no verifier configured).
        """
        if self._token_verifier is None:
            return await super().fetch_user(tokens)
        return self._parse_user(
            await self._verified_claims(tokens, self._token_verifier)
        )

    def _parse_user(self, payload: dict[str, Any]) -> OAuthUser:
        return OAuthUser(
            provider=self.provider_name,
            subject=str(payload.get("sub") or payload["id"]),
            email=payload.get("email"),
            email_verified=_as_bool(payload.get("email_verified")),
            name=payload.get("name") or payload.get("preferred_username"),
            picture=payload.get("picture"),
            raw=payload,
        )
