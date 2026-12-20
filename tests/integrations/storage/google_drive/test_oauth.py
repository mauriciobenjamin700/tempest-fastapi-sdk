"""User OAuth 2.0 refresh-token provider, consent helpers and connect router."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api.oauth import OAuthTokens
from tempest_fastapi_sdk.exceptions import (
    GoogleDriveAuthRevokedException,
    GoogleDriveException,
    OAuthCodeMissingException,
    OAuthProviderDeniedException,
    OAuthStateMismatchException,
)
from tempest_fastapi_sdk.integrations.storage.google_drive import (
    DEFAULT_STATE_COOKIE_NAME,
    DRIVE_FILE_SCOPE,
    DRIVE_SCOPE,
    OAUTH_REFRESH_GRANT_TYPE,
    AccessTokenProvider,
    GoogleDriveUploadStorage,
    OAuthRefreshTokenProvider,
    build_google_drive_authorize_url,
    build_token_provider,
    exchange_google_drive_code,
    generate_pkce_pair,
    make_google_drive_connect_router,
)
from tests.integrations.storage.google_drive.conftest import (
    FOLDER_ID,
    TOKEN_URL,
    FakeDrive,
    stream,
)

CLIENT_ID: str = "1234567890-drive.apps.googleusercontent.com"
CLIENT_SECRET: str = "GOCSPX-super-secret-value-998877"
REFRESH_TOKEN: str = "1//0g-super-refresh-token-112233"
REDIRECT_URI: str = "https://backups.example.com/api/drive/callback"


class Clock:
    """A settable wall clock."""

    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


class TestOAuthRefreshTokenProvider:
    async def test_exchanges_refresh_token_on_the_wire(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.oauth-access-1",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            provider = OAuthRefreshTokenProvider(
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                refresh_token=REFRESH_TOKEN,
                http_client=http,
            )
            assert isinstance(provider, AccessTokenProvider)
            token = await provider.access_token()

        assert token == "ya29.oauth-access-1"
        (request,) = seen
        assert request.method == "POST"
        assert str(request.url) == TOKEN_URL
        assert _form(request) == {
            "grant_type": OAUTH_REFRESH_GRANT_TYPE,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "refresh_token": REFRESH_TOKEN,
        }

    async def test_caches_token_until_refresh_margin(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                200,
                json={"access_token": f"ya29.tok-{calls}", "expires_in": 3600},
            )

        clock = Clock(10_000.0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            provider = OAuthRefreshTokenProvider(
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                refresh_token=REFRESH_TOKEN,
                http_client=http,
                clock=clock,
                refresh_margin_seconds=300.0,
            )
            assert await provider.access_token() == "ya29.tok-1"
            clock.now = 10_000.0 + 3600 - 301
            assert await provider.access_token() == "ya29.tok-1"
            assert calls == 1
            clock.now = 10_000.0 + 3600 - 299
            assert await provider.access_token() == "ya29.tok-2"
            assert calls == 2

    async def test_concurrent_callers_share_one_exchange(self) -> None:
        calls = 0

        async def slow_handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return httpx.Response(
                200,
                json={"access_token": f"ya29.concurrent-{calls}", "expires_in": 3600},
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(slow_handler)
        ) as http:
            provider = OAuthRefreshTokenProvider(
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                refresh_token=REFRESH_TOKEN,
                http_client=http,
            )
            tokens = await asyncio.gather(*(provider.access_token() for _ in range(20)))

        assert calls == 1
        assert set(tokens) == {"ya29.concurrent-1"}

    async def test_invalid_grant_raises_auth_revoked_and_hides_secrets(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400,
                json={
                    "error": "invalid_grant",
                    "error_description": (
                        f"Token expired or revoked for {REFRESH_TOKEN} "
                        f"and secret {CLIENT_SECRET}."
                    ),
                },
            )

        with caplog.at_level(logging.DEBUG):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http:
                provider = OAuthRefreshTokenProvider(
                    client_id=CLIENT_ID,
                    client_secret=CLIENT_SECRET,
                    refresh_token=REFRESH_TOKEN,
                    http_client=http,
                )
                provider_repr = repr(provider)
                with pytest.raises(GoogleDriveAuthRevokedException) as raised:
                    await provider.access_token()

        error = raised.value
        assert isinstance(error, GoogleDriveException)
        assert error.status_code == 502
        assert error.code == "GOOGLE_DRIVE_AUTH_REVOKED"
        assert error.upstream_status == 400
        assert error.reason == "invalid_grant"
        assert "reconecte o Drive" in error.message
        rendered = (
            f"{provider_repr} {error.message} {error.details} {error!r} {caplog.text}"
        )
        assert CLIENT_SECRET not in rendered
        assert REFRESH_TOKEN not in rendered

    async def test_other_error_and_transport_error_hide_secrets(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def bad_client(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={
                    "error": "invalid_client",
                    "error_description": f"Bad secret {CLIENT_SECRET}",
                },
            )

        def down(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"failed with {REFRESH_TOKEN}", request=request)

        with caplog.at_level(logging.DEBUG):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(bad_client)
            ) as http:
                provider = OAuthRefreshTokenProvider(
                    client_id=CLIENT_ID,
                    client_secret=CLIENT_SECRET,
                    refresh_token=REFRESH_TOKEN,
                    http_client=http,
                )
                with pytest.raises(GoogleDriveException) as raised:
                    await provider.access_token()
                assert not isinstance(raised.value, GoogleDriveAuthRevokedException)
                assert raised.value.reason == "invalid_client"
                assert CLIENT_SECRET not in raised.value.message

            async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as http:
                provider = OAuthRefreshTokenProvider(
                    client_id=CLIENT_ID,
                    client_secret=CLIENT_SECRET,
                    refresh_token=REFRESH_TOKEN,
                    http_client=http,
                )
                with pytest.raises(GoogleDriveException) as raised:
                    await provider.access_token()
                assert raised.value.upstream_status is None
                assert raised.value.reason == "token_endpoint_unreachable"

        assert REFRESH_TOKEN not in caplog.text
        assert CLIENT_SECRET not in caplog.text

    def test_repr_and_validation(self) -> None:
        http = httpx.AsyncClient()
        provider = OAuthRefreshTokenProvider(
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            refresh_token=REFRESH_TOKEN,
            http_client=http,
        )
        assert CLIENT_SECRET not in repr(provider)
        assert REFRESH_TOKEN not in repr(provider)
        assert CLIENT_ID in repr(provider)

        with pytest.raises(ValueError, match="GOOGLE_DRIVE_OAUTH_CLIENT_ID"):
            OAuthRefreshTokenProvider(
                client_id="",
                client_secret=CLIENT_SECRET,
                refresh_token=REFRESH_TOKEN,
                http_client=http,
            )
        with pytest.raises(ValueError, match="GOOGLE_DRIVE_OAUTH_CLIENT_SECRET"):
            OAuthRefreshTokenProvider(
                client_id=CLIENT_ID,
                client_secret="",
                refresh_token=REFRESH_TOKEN,
                http_client=http,
            )
        with pytest.raises(ValueError, match="GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN"):
            OAuthRefreshTokenProvider(
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                refresh_token="",
                http_client=http,
            )

    async def test_upload_works_with_oauth_provider(self, fake: FakeDrive) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake.handler)
        ) as http:
            storage = GoogleDriveUploadStorage.from_oauth(
                folder_id=FOLDER_ID,
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                refresh_token=REFRESH_TOKEN,
                http_client=http,
            )
            result = await storage.write_stream(
                "backup/db.tar.gz",
                stream(b"hello-gmail-backup"),
                content_type="application/gzip",
            )

        assert result.size == len(b"hello-gmail-backup")
        assert fake.token_calls == 1
        token_req = fake.requests[0]
        assert _form(token_req)["grant_type"] == "refresh_token"
        assert _form(token_req)["refresh_token"] == REFRESH_TOKEN
        assert list(fake.contents.values()) == [b"hello-gmail-backup"]

    async def test_build_token_provider_factory(
        self, http: httpx.AsyncClient, credentials_json: str
    ) -> None:
        oauth = build_token_provider(
            auth_mode="oauth",
            http_client=http,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            refresh_token=REFRESH_TOKEN,
        )
        assert isinstance(oauth, OAuthRefreshTokenProvider)

        sa = build_token_provider(
            auth_mode="service_account",
            http_client=http,
            credentials_json=credentials_json,
        )
        assert isinstance(sa, AccessTokenProvider)

        with pytest.raises(ValueError, match="Unsupported Google Drive auth mode"):
            build_token_provider(
                auth_mode="invalid",  # type: ignore[arg-type]
                http_client=http,
            )


class TestConsentHelpers:
    def test_pkce_pair_matches_s256_and_hides_verifier(self) -> None:
        pair = generate_pkce_pair()
        assert 43 <= len(pair.verifier) <= 128
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(pair.verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        assert pair.challenge == expected
        assert pair.verifier not in repr(pair)
        assert pair.challenge in repr(pair)

    def test_authorize_url_uses_drive_file_scope_offline_and_consent(self) -> None:
        pkce = generate_pkce_pair()
        url = build_google_drive_authorize_url(
            client_id=CLIENT_ID,
            redirect_uri=REDIRECT_URI,
            state="state-xyz",
            code_challenge=pkce.challenge,
        )
        parsed = urlparse(url)
        assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == (
            "https://accounts.google.com/o/oauth2/v2/auth"
        )
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        assert query["client_id"] == CLIENT_ID
        assert query["redirect_uri"] == REDIRECT_URI
        assert query["response_type"] == "code"
        assert query["scope"] == DRIVE_FILE_SCOPE
        assert query["access_type"] == "offline"
        assert query["prompt"] == "consent"
        assert query["state"] == "state-xyz"
        assert query["code_challenge"] == pkce.challenge
        assert query["code_challenge_method"] == "S256"

    def test_authorize_url_allows_explicit_broader_scope(self) -> None:
        url = build_google_drive_authorize_url(
            client_id=CLIENT_ID,
            redirect_uri=REDIRECT_URI,
            state="state-xyz",
            scopes=(DRIVE_SCOPE,),
        )
        query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        assert query["scope"] == DRIVE_SCOPE

    async def test_exchange_code_sends_pkce_and_scrubs_raw(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.code-access",
                    "refresh_token": REFRESH_TOKEN,
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": DRIVE_FILE_SCOPE,
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            tokens = await exchange_google_drive_code(
                code="auth-code-123",
                client_id=CLIENT_ID,
                client_secret=CLIENT_SECRET,
                redirect_uri=REDIRECT_URI,
                http_client=http,
                code_verifier="verifier-abc",
            )

        assert tokens.access_token == "ya29.code-access"
        assert tokens.refresh_token == REFRESH_TOKEN
        assert tokens.scope == DRIVE_FILE_SCOPE
        assert "access_token" not in tokens.raw
        assert "refresh_token" not in tokens.raw
        assert _form(seen[0]) == {
            "grant_type": "authorization_code",
            "code": "auth-code-123",
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "code_verifier": "verifier-abc",
        }

    async def test_exchange_code_invalid_grant_raises_auth_revoked(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400,
                json={
                    "error": "invalid_grant",
                    "error_description": (
                        f"Code auth-code-123 invalid ({CLIENT_SECRET})"
                    ),
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            with pytest.raises(GoogleDriveAuthRevokedException) as raised:
                await exchange_google_drive_code(
                    code="auth-code-123",
                    client_id=CLIENT_ID,
                    client_secret=CLIENT_SECRET,
                    redirect_uri=REDIRECT_URI,
                    http_client=http,
                )

        assert "auth-code-123" not in raised.value.message
        assert CLIENT_SECRET not in raised.value.message


class TestConnectRouter:
    def _build_app(
        self,
        *,
        http_client: httpx.AsyncClient,
        captured: list[OAuthTokens],
        success_redirect_url: str | None = None,
        require_refresh_token: bool = True,
    ) -> FastAPI:
        app = FastAPI()
        register_exception_handlers(app)

        async def on_tokens(tokens: OAuthTokens) -> None:
            captured.append(tokens)

        router = make_google_drive_connect_router(
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            redirect_uri=REDIRECT_URI,
            on_tokens=on_tokens,
            prefix="/api/drive",
            cookie_secure=False,
            success_redirect_url=success_redirect_url,
            require_refresh_token=require_refresh_token,
            http_client=http_client,
        )
        app.include_router(router)
        return app

    async def test_connect_and_callback_roundtrip_with_state_and_pkce(self) -> None:
        seen_forms: list[dict[str, str]] = []
        captured: list[OAuthTokens] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_forms.append(_form(request))
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.cb-access",
                    "refresh_token": REFRESH_TOKEN,
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": DRIVE_FILE_SCOPE,
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            app = self._build_app(http_client=http, captured=captured)
            with TestClient(app) as client:
                connect_resp = client.get("/api/drive/connect", follow_redirects=False)
                assert connect_resp.status_code == 302
                location = connect_resp.headers["location"]
                query = {k: v[0] for k, v in parse_qs(urlparse(location).query).items()}
                assert query["scope"] == DRIVE_FILE_SCOPE
                assert query["access_type"] == "offline"
                assert query["prompt"] == "consent"
                assert query["code_challenge_method"] == "S256"
                assert DEFAULT_STATE_COOKIE_NAME in connect_resp.cookies

                cb_resp = client.get(
                    "/api/drive/callback",
                    params={"code": "google-code", "state": query["state"]},
                )
                assert cb_resp.status_code == 200
                body = cb_resp.json()
                assert body == {"connected": True, "scope": DRIVE_FILE_SCOPE}
                assert REFRESH_TOKEN not in cb_resp.text
                assert "ya29.cb-access" not in cb_resp.text

        assert len(captured) == 1
        assert captured[0].refresh_token == REFRESH_TOKEN
        expected_challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(seen_forms[0]["code_verifier"].encode()).digest()
            )
            .decode()
            .rstrip("=")
        )
        assert expected_challenge == query["code_challenge"]

    async def test_callback_rejects_mismatched_state(self) -> None:
        captured: list[OAuthTokens] = []

        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("token endpoint must not be called")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            app = self._build_app(http_client=http, captured=captured)
            with TestClient(app, raise_server_exceptions=False) as client:
                client.get("/api/drive/connect", follow_redirects=False)
                cb_resp = client.get(
                    "/api/drive/callback",
                    params={"code": "google-code", "state": "forged-state"},
                )
        assert cb_resp.status_code == OAuthStateMismatchException.status_code
        assert captured == []

    async def test_callback_handles_provider_error_and_missing_code(self) -> None:
        captured: list[OAuthTokens] = []

        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("token endpoint must not be called")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            app = self._build_app(http_client=http, captured=captured)
            with TestClient(app, raise_server_exceptions=False) as client:
                denied = client.get(
                    "/api/drive/callback", params={"error": "access_denied"}
                )
                assert denied.status_code == OAuthProviderDeniedException.status_code

                connect_resp = client.get("/api/drive/connect", follow_redirects=False)
                query = {
                    k: v[0]
                    for k, v in parse_qs(
                        urlparse(connect_resp.headers["location"]).query
                    ).items()
                }
                missing = client.get(
                    "/api/drive/callback", params={"state": query["state"]}
                )
                assert missing.status_code == OAuthCodeMissingException.status_code

        assert captured == []

    async def test_callback_refuses_missing_refresh_token_when_required(self) -> None:
        captured: list[OAuthTokens] = []

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.no-refresh",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            app = self._build_app(
                http_client=http,
                captured=captured,
                require_refresh_token=True,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                connect_resp = client.get("/api/drive/connect", follow_redirects=False)
                query = {
                    k: v[0]
                    for k, v in parse_qs(
                        urlparse(connect_resp.headers["location"]).query
                    ).items()
                }
                cb_resp = client.get(
                    "/api/drive/callback",
                    params={"code": "google-code", "state": query["state"]},
                )
        assert cb_resp.status_code == 502
        assert captured == []

    async def test_callback_redirects_when_success_url_is_set(self) -> None:
        captured: list[OAuthTokens] = []

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.redir",
                    "refresh_token": REFRESH_TOKEN,
                    "expires_in": 3600,
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            app = self._build_app(
                http_client=http,
                captured=captured,
                success_redirect_url="https://panel.example.com/drive?ok=1",
            )
            with TestClient(app) as client:
                connect_resp = client.get("/api/drive/connect", follow_redirects=False)
                query = {
                    k: v[0]
                    for k, v in parse_qs(
                        urlparse(connect_resp.headers["location"]).query
                    ).items()
                }
                cb_resp = client.get(
                    "/api/drive/callback",
                    params={"code": "google-code", "state": query["state"]},
                    follow_redirects=False,
                )
        assert cb_resp.status_code == 303
        assert cb_resp.headers["location"] == "https://panel.example.com/drive?ok=1"
        assert len(captured) == 1
