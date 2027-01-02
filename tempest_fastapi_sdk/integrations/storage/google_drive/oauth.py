"""User OAuth 2.0 consent flow for connecting a personal Gmail Google Drive.

Google's web-server OAuth 2.0 guide
(https://developers.google.com/identity/protocols/oauth2/web-server) documents
that requesting ``access_type=offline`` and ``prompt=consent`` yields a
refresh token for background access, and that PKCE (``code_challenge`` /
``code_challenge_method=S256`` + ``code_verifier``) protects the
authorization-code exchange.

This module reuses :class:`~tempest_fastapi_sdk.api.oauth.GoogleOAuthClient`,
:func:`~tempest_fastapi_sdk.api.oauth.generate_oauth_state` and
:class:`~tempest_fastapi_sdk.api.oauth.OAuthTokens` from
:mod:`tempest_fastapi_sdk.api.oauth`, plus the hardened cookie helpers from
:mod:`tempest_fastapi_sdk.api.cookies` and
:func:`~tempest_fastapi_sdk.utils._constant_time.constant_time_equal`. The
code exchange itself uses ``httpx.AsyncClient`` directly because
:meth:`GoogleOAuthClient.exchange_code` does not accept a PKCE
``code_verifier`` and puts the unredacted response body in ``OAuthError``.

The SDK never persists the refresh token: :func:`make_google_drive_connect_router`
hands the returned :class:`OAuthTokens` to the service's ``on_tokens``
callback so the application can store it encrypted wherever it chooses.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

import httpx
from fastapi import APIRouter, Request, Response, status
from fastapi.responses import RedirectResponse
from tempest_integrations.storage.google_drive.auth import (
    DRIVE_FILE_SCOPE,
    GOOGLE_TOKEN_URI,
    _parse_token_error,
)

from tempest_fastapi_sdk.api.cookies import clear_cookie, set_cookie
from tempest_fastapi_sdk.api.dependencies._refuse_head import NO_HEAD
from tempest_fastapi_sdk.api.oauth import (
    GoogleOAuthClient,
    OAuthTokens,
    generate_oauth_state,
)
from tempest_fastapi_sdk.exceptions.integration import (
    GoogleDriveAuthRevokedException,
    GoogleDriveException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthCodeMissingException,
    OAuthProviderDeniedException,
    OAuthStateMismatchException,
)
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal

DEFAULT_CONNECT_TIMEOUT_SECONDS: float = 30.0
"""Timeout of the per-request ``httpx.AsyncClient`` when the caller passes none."""

DEFAULT_STATE_COOKIE_NAME: str = "google_drive_oauth_state"
"""Default HttpOnly cookie holding the CSRF ``state`` and PKCE verifier."""

DEFAULT_STATE_TTL_SECONDS: int = 600
"""Lifetime of the OAuth consent state cookie (10 minutes)."""

GOOGLE_DRIVE_PROVIDER_KEY: str = "google_drive"
"""Provider identifier placed in ``details["provider"]`` of OAuth exceptions."""

_NON_SECRET_TOKEN_KEYS: frozenset[str] = frozenset(
    {"token_type", "expires_in", "scope"}
)
"""Keys kept in :attr:`OAuthTokens.raw` so secrets are never duplicated there."""

_logger: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PKCEPair:
    """RFC 7636 S256 PKCE verifier and derived challenge.

    ``verifier`` is excluded from ``repr`` so it never leaks into tracebacks
    or logs.

    Attributes:
        verifier (str): High-entropy secret kept in the HttpOnly cookie until
            the callback exchanges the authorization code.
        challenge (str): Base64url-encoded SHA-256 digest of ``verifier``
            (without ``=`` padding), sent on the authorize URL.
    """

    verifier: str = field(repr=False)
    challenge: str


def generate_pkce_pair(n_bytes: int = 48) -> PKCEPair:
    """Generate a random RFC 7636 ``S256`` PKCE verifier/challenge pair.

    Args:
        n_bytes (int): Entropy bytes for the verifier. 48 bytes yields a
            64-character URL-safe string (within RFC 7636's 43-128 range).

    Returns:
        PKCEPair: The secret verifier and public ``S256`` challenge.

    Raises:
        ValueError: When ``n_bytes`` produces a verifier outside 43-128 chars.
    """
    verifier = secrets.token_urlsafe(n_bytes)
    if not 43 <= len(verifier) <= 128:
        raise ValueError(
            "PKCE verifier length must be between 43 and 128 characters "
            f"(got {len(verifier)})."
        )
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return PKCEPair(verifier=verifier, challenge=challenge)


def build_google_drive_authorize_url(
    *,
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str | None = None,
    scopes: Sequence[str] = (DRIVE_FILE_SCOPE,),
    include_granted_scopes: bool = False,
) -> str:
    """Build Google's OAuth 2.0 consent URL for offline Drive access.

    Reuses :class:`~tempest_fastapi_sdk.api.oauth.GoogleOAuthClient` with
    ``access_type="offline"`` and ``prompt="consent"`` so Google returns a
    ``refresh_token`` on the code exchange. Defaults to the minimal
    :data:`DRIVE_FILE_SCOPE`; broader scopes must be passed explicitly.

    Args:
        client_id (str): OAuth 2.0 client ID from Google Cloud.
        redirect_uri (str): Callback URL registered on the OAuth client.
        state (str): CSRF token produced by :func:`generate_oauth_state`.
        code_challenge (str | None): Optional RFC 7636 ``S256`` PKCE
            challenge. When given, ``code_challenge_method="S256"`` is sent.
        scopes (Sequence[str]): OAuth scopes requested. Defaults to
            ``(DRIVE_FILE_SCOPE,)``.
        include_granted_scopes (bool): Send ``include_granted_scopes=true``
            for incremental authorization. Defaults to ``False``.

    Returns:
        str: The Google authorization URL to redirect the browser to.

    Raises:
        ValueError: When ``client_id``, ``redirect_uri``, ``state`` or
            ``scopes`` is empty.
    """
    if not client_id:
        raise ValueError("client_id must not be empty.")
    if not redirect_uri:
        raise ValueError("redirect_uri must not be empty.")
    if not state:
        raise ValueError("state must not be empty.")
    if not scopes:
        raise ValueError("At least one OAuth scope is required.")
    client = GoogleOAuthClient(
        client_id=client_id,
        client_secret="",
        redirect_uri=redirect_uri,
        scopes=list(scopes),
    )
    extra: dict[str, str] = {
        "access_type": "offline",
        "prompt": "consent",
    }
    if code_challenge is not None:
        extra["code_challenge"] = code_challenge
        extra["code_challenge_method"] = "S256"
    if include_granted_scopes:
        extra["include_granted_scopes"] = "true"
    return client.build_authorize_url(state=state, **extra)


async def exchange_google_drive_code(
    *,
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    http_client: httpx.AsyncClient,
    code_verifier: str | None = None,
    token_uri: str = GOOGLE_TOKEN_URI,
) -> OAuthTokens:
    """Exchange an authorization ``code`` for Google OAuth tokens.

    Uses ``httpx.AsyncClient`` directly so PKCE ``code_verifier`` is sent
    and upstream errors are redacted and mapped onto the Google Drive
    exception hierarchy (``invalid_grant`` becomes
    :class:`GoogleDriveAuthRevokedException`).

    Args:
        code (str): Authorization code from Google's callback query string.
        client_id (str): OAuth 2.0 client ID.
        client_secret (str): OAuth 2.0 client secret.
        redirect_uri (str): Exact redirect URI used on the authorize request.
        http_client (httpx.AsyncClient): Caller-owned HTTP client.
        code_verifier (str | None): RFC 7636 PKCE verifier matching the
            ``code_challenge`` sent on the authorize URL.
        token_uri (str): Google's OAuth 2.0 token endpoint.

    Returns:
        OAuthTokens: The parsed tokens. ``raw`` keeps only non-secret fields
        (``token_type``, ``expires_in``, ``scope``) so secret values are not
        duplicated outside their dedicated attributes.

    Raises:
        ValueError: When ``code``, ``client_id``, ``client_secret`` or
            ``redirect_uri`` is empty.
        GoogleDriveAuthRevokedException: When Google answers
            ``invalid_grant``.
        GoogleDriveException: On any other non-200 response, missing
            ``access_token``, or transport failure.
    """
    if not code:
        raise ValueError("Authorization code must not be empty.")
    if not client_id:
        raise ValueError("client_id must not be empty.")
    if not client_secret:
        raise ValueError("client_secret must not be empty.")
    if not redirect_uri:
        raise ValueError("redirect_uri must not be empty.")
    data: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    if code_verifier is not None:
        data["code_verifier"] = code_verifier
    try:
        response = await http_client.post(
            token_uri,
            data=data,
            headers={"Accept": "application/json"},
        )
    except httpx.TransportError as exc:
        _logger.warning("Google token endpoint unreachable: %s", type(exc).__name__)
        raise GoogleDriveException(
            upstream_status=None,
            reason="token_endpoint_unreachable",
            message="Could not reach Google's token endpoint.",
        ) from exc
    if response.status_code != 200:
        reason, message = _parse_token_error(
            response,
            summary_prefix="Google refused the authorization code",
            secrets=(client_secret, code, code_verifier or ""),
        )
        if reason == "invalid_grant":
            raise GoogleDriveAuthRevokedException(
                upstream_status=response.status_code,
                reason=reason,
                message=(
                    f"{message} Reconnect Google Drive to start a fresh "
                    "consent flow (reconecte o Drive)."
                ),
            )
        raise GoogleDriveException(
            upstream_status=response.status_code,
            reason=reason,
            message=message,
        )
    body: object
    try:
        body = response.json()
    except ValueError:
        body = None
    access_token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(access_token, str) or not access_token:
        raise GoogleDriveException(
            upstream_status=response.status_code,
            reason="no_access_token",
            message="Google's token endpoint answered without an access_token.",
        )
    assert isinstance(body, dict)
    raw_token_type = body.get("token_type")
    raw_refresh = body.get("refresh_token")
    raw_id_token = body.get("id_token")
    raw_expires = body.get("expires_in")
    raw_scope = body.get("scope")
    safe_raw = {k: v for k, v in body.items() if k in _NON_SECRET_TOKEN_KEYS}
    return OAuthTokens(
        access_token=access_token,
        token_type=raw_token_type if isinstance(raw_token_type, str) else "Bearer",
        refresh_token=raw_refresh if isinstance(raw_refresh, str) else None,
        id_token=raw_id_token if isinstance(raw_id_token, str) else None,
        expires_in=int(raw_expires)
        if isinstance(raw_expires, int) and not isinstance(raw_expires, bool)
        else None,
        scope=raw_scope if isinstance(raw_scope, str) else None,
        raw=safe_raw,
    )


class GoogleDriveConnectResponseSchema(BaseSchema):
    """JSON body returned by ``GET /callback`` when no redirect URL is set.

    Never carries ``access_token`` or ``refresh_token``: tokens are handed
    only to the server-side ``on_tokens`` callback.

    Attributes:
        connected (bool): Always ``True`` when the callback succeeds.
        scope (str | None): Space-separated scopes Google reported granting.
    """

    connected: bool
    scope: str | None = None


def make_google_drive_connect_router(
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    on_tokens: Callable[[OAuthTokens], Awaitable[object]],
    scopes: Sequence[str] = (DRIVE_FILE_SCOPE,),
    prefix: str = "",
    state_cookie_name: str = DEFAULT_STATE_COOKIE_NAME,
    state_ttl_seconds: int = DEFAULT_STATE_TTL_SECONDS,
    cookie_path: str = "/",
    cookie_domain: str | None = None,
    cookie_secure: bool = True,
    success_redirect_url: str | None = None,
    require_refresh_token: bool = True,
    include_granted_scopes: bool = False,
    http_client: httpx.AsyncClient | None = None,
    token_uri: str = GOOGLE_TOKEN_URI,
) -> APIRouter:
    """Build an optional FastAPI router with ``GET /connect`` and ``GET /callback``.

    The router owns the CSRF ``state`` cookie (constant-time verification)
    and RFC 7636 ``S256`` PKCE verifier/challenge, reusing
    :func:`generate_oauth_state`, :func:`set_cookie` / :func:`clear_cookie`
    and :func:`constant_time_equal`. On success it calls ``on_tokens(tokens)``
    and never returns tokens in the HTTP response.

    Mount it behind your own admin/operator authentication dependency when
    exposing it in a service (``app.include_router(router, dependencies=...)``).

    Args:
        client_id (str): OAuth 2.0 client ID.
        client_secret (str): OAuth 2.0 client secret.
        redirect_uri (str): Registered callback URL pointing to ``/callback``.
        on_tokens (Callable[[OAuthTokens], Awaitable[object]]): Async
            callback invoked with the exchanged tokens so the service can
            persist the refresh token (encrypted).
        scopes (Sequence[str]): OAuth scopes requested. Defaults to
            ``(DRIVE_FILE_SCOPE,)``.
        prefix (str): Router prefix (e.g. ``"/api/drive"``).
        state_cookie_name (str): HttpOnly cookie storing ``state.verifier``.
        state_ttl_seconds (int): Max age of the state cookie in seconds.
        cookie_path (str): Path attribute of the state cookie.
        cookie_domain (str | None): Optional domain attribute of the cookie.
        cookie_secure (bool): Require HTTPS for the cookie (default ``True``;
            set ``False`` only on plain HTTP localhost during development).
        success_redirect_url (str | None): Optional URL to redirect to
            (``303``) after ``on_tokens`` returns. When ``None``, responds
            ``200`` with :class:`GoogleDriveConnectResponseSchema`.
        require_refresh_token (bool): When ``True`` (default), refuse a
            callback response that omitted ``refresh_token`` instead of
            calling ``on_tokens`` without one.
        include_granted_scopes (bool): Passed to
            :func:`build_google_drive_authorize_url`.
        http_client (httpx.AsyncClient | None): Optional shared client for
            the code exchange; when ``None`` a temporary client is opened
            and closed per callback.
        token_uri (str): Google's OAuth 2.0 token endpoint.

    Returns:
        APIRouter: Router exposing ``GET /connect`` and ``GET /callback``.

    Raises:
        ValueError: When ``client_id``, ``client_secret``, ``redirect_uri``
            or ``scopes`` is empty.
    """
    if not client_id:
        raise ValueError("client_id must not be empty.")
    if not client_secret:
        raise ValueError("client_secret must not be empty.")
    if not redirect_uri:
        raise ValueError("redirect_uri must not be empty.")
    if not scopes:
        raise ValueError("At least one OAuth scope is required.")

    configured_scopes: tuple[str, ...] = tuple(scopes)
    router = APIRouter(prefix=prefix)

    @router.get("/connect", status_code=status.HTTP_302_FOUND)
    async def connect_google_drive() -> RedirectResponse:
        """Redirect the browser to Google's consent screen with state and PKCE."""
        state = generate_oauth_state()
        pkce = generate_pkce_pair()
        authorize_url = build_google_drive_authorize_url(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=state,
            code_challenge=pkce.challenge,
            scopes=configured_scopes,
            include_granted_scopes=include_granted_scopes,
        )
        redirect = RedirectResponse(
            authorize_url,
            status_code=status.HTTP_302_FOUND,
        )
        set_cookie(
            redirect,
            state_cookie_name,
            f"{state}.{pkce.verifier}",
            max_age=state_ttl_seconds,
            path=cookie_path,
            domain=cookie_domain,
            http_only=True,
            secure=cookie_secure,
            samesite="lax",
        )
        return redirect

    @router.get(
        "/callback",
        response_model=GoogleDriveConnectResponseSchema,
        dependencies=NO_HEAD,
    )
    async def google_drive_callback(
        request: Request,
        response: Response,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> GoogleDriveConnectResponseSchema | RedirectResponse:
        """Validate ``state``, exchange ``code`` with PKCE and invoke ``on_tokens``."""
        clear_cookie(
            response,
            state_cookie_name,
            path=cookie_path,
            domain=cookie_domain,
            http_only=True,
            secure=cookie_secure,
            samesite="lax",
        )
        if error:
            raise OAuthProviderDeniedException(
                details={"provider": GOOGLE_DRIVE_PROVIDER_KEY, "error": error},
            )
        cookie_value = request.cookies.get(state_cookie_name, "")
        expected_state, separator, code_verifier = cookie_value.partition(".")
        if (
            not state
            or not separator
            or not expected_state
            or not code_verifier
            or not constant_time_equal(expected_state, state)
        ):
            raise OAuthStateMismatchException(
                details={"provider": GOOGLE_DRIVE_PROVIDER_KEY},
            )
        if not code:
            raise OAuthCodeMissingException(
                details={"provider": GOOGLE_DRIVE_PROVIDER_KEY},
            )
        if http_client is not None:
            tokens = await exchange_google_drive_code(
                code=code,
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
                http_client=http_client,
                code_verifier=code_verifier,
                token_uri=token_uri,
            )
        else:
            async with httpx.AsyncClient(
                timeout=DEFAULT_CONNECT_TIMEOUT_SECONDS
            ) as temp_http:
                tokens = await exchange_google_drive_code(
                    code=code,
                    client_id=client_id,
                    client_secret=client_secret,
                    redirect_uri=redirect_uri,
                    http_client=temp_http,
                    code_verifier=code_verifier,
                    token_uri=token_uri,
                )
        if require_refresh_token and not tokens.refresh_token:
            raise GoogleDriveException(
                upstream_status=200,
                reason="missing_refresh_token",
                message=(
                    "Google did not return a refresh_token. Revoke the app's "
                    "previous access in the Google account permissions and "
                    "reconnect Google Drive (reconecte o Drive)."
                ),
            )
        await on_tokens(tokens)
        if success_redirect_url is not None:
            redirect = RedirectResponse(
                success_redirect_url,
                status_code=status.HTTP_303_SEE_OTHER,
            )
            clear_cookie(
                redirect,
                state_cookie_name,
                path=cookie_path,
                domain=cookie_domain,
                http_only=True,
                secure=cookie_secure,
                samesite="lax",
            )
            return redirect
        return GoogleDriveConnectResponseSchema(
            connected=True,
            scope=tokens.scope,
        )

    return router


__all__: list[str] = [
    "DEFAULT_CONNECT_TIMEOUT_SECONDS",
    "DEFAULT_STATE_COOKIE_NAME",
    "DEFAULT_STATE_TTL_SECONDS",
    "GOOGLE_DRIVE_PROVIDER_KEY",
    "GoogleDriveConnectResponseSchema",
    "PKCEPair",
    "build_google_drive_authorize_url",
    "exchange_google_drive_code",
    "generate_pkce_pair",
    "make_google_drive_connect_router",
]
