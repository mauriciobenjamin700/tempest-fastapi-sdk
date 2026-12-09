"""Errors, value objects and protocols of the OAuth2 / OIDC clients.

Split out of ``tempest_fastapi_sdk/api/oauth.py`` (#1064); every public name
is re-exported from :mod:`tempest_fastapi_sdk.api.oauth`.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthAudienceUnverifiableException,
    OAuthTokenAudienceMismatchException,
)


class OAuthError(AppException):
    """Raised when an OAuth exchange fails — wraps the IdP message."""

    code: str = "OAUTH_ERROR"
    status_code: int = 502


class OAuthProviderUnavailableException(OAuthError):  # noqa: N818
    """Raised when the IdP cannot answer whether a token is valid.

    The failure of token verification that is **not** the caller's
    fault: the realm is unreachable, answered with an error status, or
    served something that is not a usable JWK Set or introspection
    response. ``details["reason"]`` names which call failed. It answers
    502 because retrying later can succeed — unlike a token signed by a
    key nobody published, which is refused with
    :class:`~tempest_fastapi_sdk.exceptions.oauth.OAuthTokenRejectedException`
    (401) since retrying the same value can never work.

    Subclasses :class:`OAuthError`, so ``except OAuthError`` keeps
    catching every provider-side failure.
    """

    code: str = "OAUTH_PROVIDER_UNAVAILABLE"
    message: str = "The identity provider could not be reached"


def _assert_audience(
    payload: Mapping[str, Any],
    *,
    accepted: Iterable[str],
    details: dict[str, Any],
) -> None:
    """Compare the audience claims in ``payload`` with our client ids.

    Reads ``aud``, ``azp`` and ``client_id`` together and accepts when
    any of them is one of ``accepted``. The three spellings cover
    Google's tokeninfo, RFC 7662 introspection and a Keycloak access
    token between them — the last one puts the resource it addresses in
    ``aud`` (usually ``"account"``) and names the client in ``azp``, so
    comparing ``aud`` alone would refuse every legitimate token.

    Shared by the tokeninfo path of the provider clients and by
    :class:`~tempest_fastapi_sdk.api.oidc_verifier.OIDCTokenVerifier`,
    so both refuse under exactly the same rule.

    Args:
        payload (Mapping[str, Any]): The introspection response or the
            verified token claims.
        accepted (Iterable[str]): The client ids this application
            answers to. Empty strings are ignored.
        details (dict[str, Any]): Context attached to the raised
            exception.

    Raises:
        OAuthAudienceUnverifiableException: When no client id is
            configured at all. There is nothing to compare against,
            and comparing against the empty string would refuse every
            token — or, worse, match a provider that echoes an empty
            claim. A client built for ``fetch_user`` alone lands here,
            which is the correct answer: wire the ids before opening
            the token-in-hand route.
        OAuthTokenAudienceMismatchException: When none of the audience
            claims is one of ours.
    """
    accepted_ids = {value for value in accepted if value}
    if not accepted_ids:
        raise OAuthAudienceUnverifiableException(
            details={**details, "reason": "no client id"},
        )
    audiences: set[str] = set()
    for key in ("aud", "azp", "client_id"):
        value = payload.get(key)
        if isinstance(value, list):
            audiences.update(str(item) for item in value)
        elif value:
            audiences.add(str(value))
    if not audiences & accepted_ids:
        raise OAuthTokenAudienceMismatchException(details=details)


def _as_bool(value: Any) -> bool | None:
    """Normalize an OIDC boolean claim that may arrive as a string.

    Some IdPs serialize ``email_verified`` as ``"true"`` / ``"false"``
    rather than a JSON boolean. An unrecognized value returns ``None``
    (unknown) rather than ``False``, so a caller cannot mistake "the
    provider did not say" for "the provider said no".

    Args:
        value (Any): The raw claim value.

    Returns:
        bool | None: The parsed flag, or ``None`` when absent/unparseable.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no"}:
            return False
    return None


@dataclass(slots=True)
class OAuthUser:
    """Normalized user identity returned by every provider.

    Different IdPs use different field names (``sub`` vs ``id``,
    ``picture`` vs ``avatar_url``, ``name`` vs ``login``). This
    dataclass is the single shape the rest of the application sees.

    Attributes:
        provider (str): Provider key (``"google"``, ``"github"``,
            ``"oidc:auth0"`` …). Useful when multiple providers
            feed the same user table.
        subject (str): Stable per-provider user id. Combine with
            ``provider`` for a globally-unique key.
        email (str | None): The email the provider returned, if any.
            Some IdPs gate this behind extra scopes. **Not necessarily
            verified** — check ``email_verified`` before trusting it.
        email_verified (bool | None): Whether the provider states it has
            verified ``email``. ``None`` means the provider said nothing
            either way, which is not the same as ``True``.
        name (str | None): Human-readable display name.
        picture (str | None): Avatar / profile picture URL.
        raw (dict[str, Any]): Full provider payload for advanced
            cases (custom claims, role mappings).
    """

    provider: str
    subject: str
    email: str | None = None
    email_verified: bool | None = None
    name: str | None = None
    picture: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class OAuthTokens:
    """Tokens returned by the IdP after the authorization-code exchange.

    Attributes:
        access_token (str): Bearer token to call provider APIs.
        token_type (str): Usually ``"Bearer"``.
        refresh_token (str | None): Refresh token when offline
            access was requested.
        id_token (str | None): OIDC id token (JWT). Present on
            OIDC flows, absent on plain OAuth2.
        expires_in (int | None): Lifetime of ``access_token`` in
            seconds.
        scope (str | None): Space-separated scopes granted.
        raw (dict[str, Any]): Full token-endpoint response.
    """

    access_token: str
    token_type: str
    refresh_token: str | None = None
    id_token: str | None = None
    expires_in: int | None = None
    scope: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def generate_oauth_state(n_bytes: int = 32) -> str:
    """Mint a CSRF-grade ``state`` for the authorize URL.

    The state ties the inbound callback to the originating
    session — store it server-side (or in a signed cookie) before
    redirecting, then compare on callback. Any mismatch means a
    forged redirect; reject with 400.

    Args:
        n_bytes (int): Entropy bytes. Default 32.

    Returns:
        str: URL-safe random token.
    """
    return secrets.token_urlsafe(n_bytes)


@runtime_checkable
class OAuthClient(Protocol):
    """The three calls the bundled auth router makes on a provider.

    Every client in this module satisfies it, and so does anything else
    that speaks the same three moves — which is the point: the router
    resolves ``/auth/oauth/{provider}/…`` against a mapping the
    application registered, so a provider the SDK does not ship, or a
    stub that never touches the network in tests, is wired the same way
    Google is. Naming the shape as a protocol keeps
    ``_BaseOAuthClient`` private without forcing consumers to subclass
    it.

    Attributes:
        provider_name (str): Key this client answers to. Stored on
            every linked-identity row, so changing it after accounts
            exist orphans them.
    """

    provider_name: str

    def build_authorize_url(self, *, state: str, **extra: str) -> str:
        """Render the URL the browser must be redirected to.

        Args:
            state (str): CSRF state to echo back on the callback.
            **extra (str): Extra query parameters.

        Returns:
            str: The provider's authorize URL.
        """
        ...

    async def exchange_code(self, code: str, /) -> OAuthTokens:
        """Swap an authorization code for tokens.

        Args:
            code (str): The ``code`` query parameter from the callback.

        Returns:
            OAuthTokens: The provider's token bundle.
        """
        ...

    async def fetch_user(self, tokens: OAuthTokens, /) -> OAuthUser:
        """Resolve tokens to a normalized identity.

        Args:
            tokens (OAuthTokens): The bundle from
                :meth:`exchange_code`.

        Returns:
            OAuthUser: The normalized identity.
        """
        ...


@runtime_checkable
class OAuthAudienceVerifier(Protocol):
    """The extra call the token-in-hand endpoint makes on a provider.

    Deliberately **not** part of :class:`OAuthClient`: the redirect flow
    exchanges a code this service asked for, so it already knows the
    token is its own and needs none of this. Only
    ``POST /auth/oauth/{provider}/token`` — where the token is handed to
    us by whoever is calling — has to ask who the token was minted for.

    Keeping it separate also means a client written against an older
    SDK still satisfies :class:`OAuthClient`; it just cannot be used
    with the token-in-hand route, which refuses with
    :class:`~tempest_fastapi_sdk.exceptions.oauth.OAuthAudienceUnverifiableException`
    instead of trusting it.
    """

    async def verify_token_audience(self, tokens: OAuthTokens, /) -> None:
        """Assert the token was issued to *this* application.

        Args:
            tokens (OAuthTokens): The bundle the caller presented.

        Raises:
            OAuthTokenAudienceMismatchException: When the provider says
                the token belongs to another ``client_id``.
            OAuthTokenRejectedException: When the provider rejects the
                token outright.
        """
        ...
