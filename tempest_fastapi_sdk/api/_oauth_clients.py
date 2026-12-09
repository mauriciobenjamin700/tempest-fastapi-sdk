"""The shared OAuth2 client base and the Google and GitHub clients.

Split out of ``tempest_fastapi_sdk/api/oauth.py`` (#1064); every public name
is re-exported from :mod:`tempest_fastapi_sdk.api.oauth`.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import urlencode

from tempest_fastapi_sdk.api._oauth_base import (
    OAuthError,
    OAuthTokens,
    OAuthUser,
    _as_bool,
    _assert_audience,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthAudienceUnverifiableException,
    OAuthTokenAudienceMismatchException,
    OAuthTokenRejectedException,
)
from tempest_fastapi_sdk.utils.http_client import HTTPClient


class _BaseOAuthClient:
    """Shared scaffolding for every provider client.

    Subclasses fill in the four endpoints and the user-info
    parsing. Connection pooling is reused via a shared
    ``HTTPClient`` so callers don't pay TCP/TLS handshake per
    login.
    """

    provider_name: str = "oauth"

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        scopes: list[str] | None = None,
        http_client: HTTPClient | None = None,
        extra_audiences: Sequence[str] = (),
    ) -> None:
        """Initialize.

        Args:
            client_id (str): App client id issued by the provider.
            client_secret (str): App client secret.
            redirect_uri (str): Callback URL registered with the
                provider; must match exactly.
            scopes (list[str] | None): Scopes to request. Provider
                subclasses ship sensible defaults.
            http_client (HTTPClient | None): Shared client to
                reuse. ``None`` builds a dedicated one with sane
                defaults.
            extra_audiences (Sequence[str]): Other client ids of the
                **same** application that may mint tokens presented to
                ``POST /auth/oauth/{provider}/token``. A mobile app is
                the reason this exists: Google issues one client id per
                platform, so a token minted by the Android app carries
                the Android client id in ``aud``, not the backend's.
                List those ids here and nowhere else — every value
                added is an application allowed to log people into this
                service.
        """
        self.client_id: str = client_id
        self.extra_audiences: tuple[str, ...] = tuple(extra_audiences)
        self.client_secret: str = client_secret
        self.redirect_uri: str = redirect_uri
        self.scopes: list[str] = scopes or self._default_scopes()
        self._http: HTTPClient = http_client or HTTPClient(
            timeout=10.0,
            failure_threshold=0,
        )
        self._owns_http: bool = http_client is None

    def _default_scopes(self) -> list[str]:
        """Provider-specific default scope list."""
        return []

    async def aclose(self) -> None:
        """Close the underlying HTTP client when we own it."""
        if self._owns_http:
            await self._http.aclose()

    # ------------------------------------------------------------------
    # Provider-specific hooks (override).
    # ------------------------------------------------------------------

    @property
    def authorize_url(self) -> str:
        """Provider's authorize endpoint.

        Returns:
            str: The configured endpoint URL.
        """
        raise NotImplementedError

    @property
    def token_url(self) -> str:
        """Provider's token-exchange endpoint.

        Returns:
            str: The configured endpoint URL.
        """
        raise NotImplementedError

    @property
    def userinfo_url(self) -> str | None:
        """Provider's user-info endpoint (``None`` for ID-token-only flows).

        Returns:
            str | None: The endpoint URL, or ``None`` when the provider
                advertises none.
        """
        return None

    def _parse_user(self, payload: dict[str, Any]) -> OAuthUser:
        """Map the provider's user payload to :class:`OAuthUser`."""
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Public API.
    # ------------------------------------------------------------------

    def build_authorize_url(self, *, state: str, **extra: str) -> str:
        """Render the URL the browser must redirect to.

        Args:
            state (str): CSRF state — produced by
                :func:`generate_oauth_state` and saved server-side
                before the redirect.
            **extra (str): Extra params merged into the query (e.g.
                ``access_type="offline"``, ``prompt="consent"``).

        Returns:
            str: Fully-formed authorize URL.
        """
        params: dict[str, str] = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.scopes),
            "state": state,
            **extra,
        }
        return f"{self.authorize_url}?{urlencode(params)}"

    async def exchange_code(self, code: str) -> OAuthTokens:
        """Swap an authorization code for an access token.

        Args:
            code (str): The ``code`` query param from the callback.

        Returns:
            OAuthTokens: Parsed token bundle.

        Raises:
            OAuthError: When the provider rejects the exchange.
        """
        response = await self._http.post(
            self.token_url,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            headers={"Accept": "application/json"},
        )
        if response.status_code >= 400:
            raise OAuthError(
                message=f"token exchange failed ({response.status_code})",
                details={"body": response.text},
            )
        payload: dict[str, Any] = response.json()
        return OAuthTokens(
            access_token=payload["access_token"],
            token_type=payload.get("token_type", "Bearer"),
            refresh_token=payload.get("refresh_token"),
            id_token=payload.get("id_token"),
            expires_in=payload.get("expires_in"),
            scope=payload.get("scope"),
            raw=payload,
        )

    @property
    def tokeninfo_url(self) -> str | None:
        """Endpoint that reports which application a token belongs to.

        ``None`` — the default — means this client cannot answer the
        question, and the token-in-hand route refuses rather than
        guessing. It is called as ``GET <url>?access_token=<token>``,
        the shape of Google's tokeninfo — **not** RFC 7662
        introspection, which is a ``POST`` that authenticates the
        client; :class:`OIDCProvider` takes that one as
        ``introspection_url``.

        Returns:
            str | None: The configured endpoint, or ``None``.
        """
        return None

    async def verify_token_audience(self, tokens: OAuthTokens) -> None:
        """Refuse a token that was minted for a different application.

        The check the userinfo endpoint cannot make: userinfo answers
        *whose* token this is, which is exactly what an attacker's own
        app can obtain about a victim. Comparing the audience the
        provider reports against :attr:`client_id` is what separates
        "this user consented to us" from "this user consented to
        somebody, and somebody is replaying it here".

        Reads ``aud``, ``azp`` and ``client_id`` — the three spellings
        Google's tokeninfo and RFC 7662 introspection use between them —
        and accepts when any of them is ours. RFC 7662's
        ``active: false`` is treated as a rejection, since an inactive
        token has no audience to compare.

        Args:
            tokens (OAuthTokens): The bundle the caller presented.

        Raises:
            OAuthAudienceUnverifiableException: When this client has no
                :attr:`tokeninfo_url` to ask.
            OAuthTokenRejectedException: When the provider refuses the
                token, or answers with something that is not JSON.
            OAuthTokenAudienceMismatchException: When the audience the
                provider reports is not :attr:`client_id`.
        """
        url = self.tokeninfo_url
        if url is None:
            raise OAuthAudienceUnverifiableException(
                details={"provider": self.provider_name},
            )
        response = await self._http.get(
            url,
            params={"access_token": tokens.access_token},
            headers={"Accept": "application/json"},
        )
        if response.status_code >= 400:
            raise OAuthTokenRejectedException(
                details={
                    "provider": self.provider_name,
                    "status": response.status_code,
                },
            )
        try:
            payload: dict[str, Any] = response.json()
        except ValueError as error:
            raise OAuthTokenRejectedException(
                details={"provider": self.provider_name},
            ) from error
        if payload.get("active") is False:
            raise OAuthTokenRejectedException(
                details={"provider": self.provider_name},
            )
        _assert_audience(
            payload,
            accepted=(self.client_id, *self.extra_audiences),
            details={"provider": self.provider_name},
        )

    async def fetch_user(self, tokens: OAuthTokens) -> OAuthUser:
        """Resolve the access token to a normalized :class:`OAuthUser`.

        Args:
            tokens (OAuthTokens): Bundle returned by
                :meth:`exchange_code`.

        Returns:
            OAuthUser: Normalized identity.

        Raises:
            OAuthError: When the userinfo endpoint rejects the
                token or returns malformed data.
        """
        url = self.userinfo_url
        if url is None:
            raise NotImplementedError(
                f"{self.provider_name}: userinfo endpoint not configured. "
                f"Override _parse_user to read claims from the id_token."
            )
        response = await self._http.get(
            url,
            headers={
                "Authorization": f"{tokens.token_type} {tokens.access_token}",
                "Accept": "application/json",
            },
        )
        if response.status_code >= 400:
            raise OAuthError(
                message=f"userinfo failed ({response.status_code})",
                details={"body": response.text},
            )
        return self._parse_user(response.json())


class GoogleOAuthClient(_BaseOAuthClient):
    """Google identity client (OIDC-compatible).

    Default scopes: ``openid email profile``.
    """

    provider_name: str = "google"

    @property
    def authorize_url(self) -> str:
        """Google's authorize endpoint.

        Returns:
            str: The configured endpoint URL.
        """
        return "https://accounts.google.com/o/oauth2/v2/auth"

    @property
    def token_url(self) -> str:
        """Google's token endpoint.

        Returns:
            str: The configured endpoint URL.
        """
        return "https://oauth2.googleapis.com/token"

    @property
    def userinfo_url(self) -> str | None:
        """OIDC-flavored userinfo endpoint.

        Returns:
            str | None: The endpoint URL, or ``None`` when the provider
                advertises none.
        """
        return "https://openidconnect.googleapis.com/v1/userinfo"

    @property
    def tokeninfo_url(self) -> str | None:
        """Google's tokeninfo endpoint, which reports ``aud`` and ``azp``.

        Returns:
            str | None: The endpoint the audience check queries.
        """
        return "https://oauth2.googleapis.com/tokeninfo"

    def _default_scopes(self) -> list[str]:
        return ["openid", "email", "profile"]

    def _parse_user(self, payload: dict[str, Any]) -> OAuthUser:
        return OAuthUser(
            provider=self.provider_name,
            subject=str(payload["sub"]),
            email=payload.get("email"),
            email_verified=_as_bool(payload.get("email_verified")),
            name=payload.get("name"),
            picture=payload.get("picture"),
            raw=payload,
        )


class GitHubOAuthClient(_BaseOAuthClient):
    """GitHub OAuth client.

    GitHub doesn't issue an ``id_token`` — the user identity comes
    from ``GET /user``. Default scopes: ``read:user user:email``.
    """

    provider_name: str = "github"

    @property
    def authorize_url(self) -> str:
        """GitHub's authorize endpoint.

        Returns:
            str: The configured endpoint URL.
        """
        return "https://github.com/login/oauth/authorize"

    @property
    def token_url(self) -> str:
        """GitHub's token endpoint.

        Returns:
            str: The configured endpoint URL.
        """
        return "https://github.com/login/oauth/access_token"

    @property
    def userinfo_url(self) -> str | None:
        """GitHub's user-info endpoint.

        Returns:
            str | None: The endpoint URL, or ``None`` when the provider
                advertises none.
        """
        return "https://api.github.com/user"

    async def verify_token_audience(self, tokens: OAuthTokens) -> None:
        """Ask GitHub whether the token belongs to *this* OAuth app.

        GitHub publishes no tokeninfo endpoint. What it does publish is
        ``POST /applications/{client_id}/token``, authenticated with the
        app's own ``client_id:client_secret`` — it answers 200 only for
        a token that app issued, and 404 for anybody else's. That is the
        same question :meth:`_BaseOAuthClient.verify_token_audience`
        asks, so the refusals it raises are the same ones.

        Args:
            tokens (OAuthTokens): The bundle the caller presented.

        Raises:
            OAuthTokenAudienceMismatchException: When GitHub does not
                recognize the token as this application's (404).
            OAuthTokenRejectedException: When GitHub refuses the check
                for any other reason.
        """
        credentials = base64.b64encode(
            f"{self.client_id}:{self.client_secret}".encode(),
        ).decode()
        response = await self._http.post(
            f"https://api.github.com/applications/{self.client_id}/token",
            json={"access_token": tokens.access_token},
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Basic {credentials}",
            },
        )
        if response.status_code == 404:
            raise OAuthTokenAudienceMismatchException(
                details={"provider": self.provider_name},
            )
        if response.status_code >= 400:
            raise OAuthTokenRejectedException(
                details={
                    "provider": self.provider_name,
                    "status": response.status_code,
                },
            )

    def _default_scopes(self) -> list[str]:
        return ["read:user", "user:email"]

    @property
    def emails_url(self) -> str:
        """GitHub's endpoint listing the account's addresses and their status.

        Returns:
            str: The endpoint URL.
        """
        return "https://api.github.com/user/emails"

    async def fetch_user(self, tokens: OAuthTokens) -> OAuthUser:
        """Resolve the token to an identity whose email GitHub verified.

        ``GET /user`` returns the *public* profile email, which GitHub does
        not require to be verified, and no verification flag at all. The
        account will only sign in or be created on an address the provider
        states it verified, so this also reads ``GET /user/emails`` (scope
        ``user:email``, in the default scopes) and picks, in order: the
        primary address when verified; otherwise the profile address,
        carrying the ``verified`` flag GitHub reports for it. When the list
        cannot be read — the scope was not granted, or GitHub answers an
        error — the profile is returned as ``GET /user`` gave it, with
        ``email_verified`` left ``None``, which the service treats as "not
        verified".

        Args:
            tokens (OAuthTokens): Bundle returned by :meth:`exchange_code`.

        Returns:
            OAuthUser: Normalized identity.

        Raises:
            OAuthError: When ``GET /user`` rejects the token.
        """
        profile = await super().fetch_user(tokens)
        response = await self._http.get(
            self.emails_url,
            headers={
                "Authorization": f"{tokens.token_type} {tokens.access_token}",
                "Accept": "application/vnd.github+json",
            },
        )
        if response.status_code >= 400:
            return profile
        try:
            entries: Any = response.json()
        except ValueError:
            return profile
        return _with_verified_github_email(profile, entries)

    def _parse_user(self, payload: dict[str, Any]) -> OAuthUser:
        """Map ``GET /user`` onto :class:`OAuthUser`.

        ``email_verified`` is left ``None`` here: the ``GET /user`` payload
        carries no verification flag. :meth:`fetch_user` fills it from
        ``GET /user/emails``.
        """
        return OAuthUser(
            provider=self.provider_name,
            subject=str(payload["id"]),
            email=payload.get("email"),
            name=payload.get("name") or payload.get("login"),
            picture=payload.get("avatar_url"),
            raw=payload,
        )


def _with_verified_github_email(profile: OAuthUser, entries: Any) -> OAuthUser:
    """Apply GitHub's ``GET /user/emails`` answer to a ``GET /user`` profile.

    Args:
        profile (OAuthUser): The identity parsed from ``GET /user``.
        entries (Any): The decoded ``GET /user/emails`` body — a list of
            ``{"email", "primary", "verified"}`` objects when GitHub
            answered normally. Anything else leaves ``profile`` as is.

    Returns:
        OAuthUser: ``profile`` with the primary verified address and
        ``email_verified=True`` when GitHub has one; otherwise ``profile``
        with ``email_verified`` set from GitHub's flag for the profile
        address (``None`` when that address is not in the list).
    """
    if not isinstance(entries, list):
        return profile
    statuses: dict[str, bool] = {}
    primary: str | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        address = entry.get("email")
        if not isinstance(address, str) or not address:
            continue
        verified = entry.get("verified") is True
        statuses[address.strip().lower()] = verified
        if entry.get("primary") is True and verified:
            primary = address
    if primary is not None:
        return replace(profile, email=primary, email_verified=True)
    if profile.email is None:
        return profile
    return replace(
        profile,
        email_verified=statuses.get(profile.email.strip().lower()),
    )
