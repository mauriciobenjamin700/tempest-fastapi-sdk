"""Tests for the OAuth2/OIDC provider clients."""

from __future__ import annotations

import httpx
import pytest

from tempest_fastapi_sdk.api import (
    GitHubOAuthClient,
    GoogleOAuthClient,
    OAuthError,
    OAuthTokens,
    OAuthUser,
    OIDCProvider,
    generate_oauth_state,
)
from tempest_fastapi_sdk.exceptions import (
    OAuthAudienceUnverifiableException,
    OAuthTokenAudienceMismatchException,
    OAuthTokenRejectedException,
)
from tempest_fastapi_sdk.utils import HTTPClient


def _client_with_handler(
    factory: type[GoogleOAuthClient | GitHubOAuthClient],
    handler: object,
    **kwargs: str,
) -> GoogleOAuthClient | GitHubOAuthClient:
    """Build a provider client backed by an httpx MockTransport."""
    http_client = HTTPClient(failure_threshold=0)
    http_client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
    )
    return factory(
        client_id=kwargs.get("client_id", "id"),
        client_secret=kwargs.get("client_secret", "secret"),
        redirect_uri=kwargs.get("redirect_uri", "https://app/cb"),
        http_client=http_client,
    )


class TestState:
    def test_state_unique(self) -> None:
        assert generate_oauth_state() != generate_oauth_state()


class TestAuthorizeUrl:
    def test_google_authorize_url_has_required_params(self) -> None:
        client = GoogleOAuthClient(
            client_id="cid",
            client_secret="sec",
            redirect_uri="https://app/cb",
        )
        url = client.build_authorize_url(state="st_xyz")
        assert "client_id=cid" in url
        assert "redirect_uri=https%3A%2F%2Fapp%2Fcb" in url
        assert "response_type=code" in url
        assert "scope=openid+email+profile" in url
        assert "state=st_xyz" in url

    def test_github_default_scopes(self) -> None:
        client = GitHubOAuthClient(
            client_id="cid",
            client_secret="sec",
            redirect_uri="https://app/cb",
        )
        url = client.build_authorize_url(state="st")
        assert "scope=read%3Auser+user%3Aemail" in url

    def test_authorize_url_passes_extra_params(self) -> None:
        client = GoogleOAuthClient(
            client_id="cid",
            client_secret="sec",
            redirect_uri="https://app/cb",
        )
        url = client.build_authorize_url(
            state="st",
            access_type="offline",
            prompt="consent",
        )
        assert "access_type=offline" in url
        assert "prompt=consent" in url


class TestExchangeCode:
    async def test_successful_exchange(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert "code=AUTHCODE" in request.content.decode()
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "id_token": "eyJ...",
                    "scope": "openid email profile",
                },
            )

        client = _client_with_handler(GoogleOAuthClient, handler)
        try:
            tokens = await client.exchange_code("AUTHCODE")
            assert tokens.access_token == "ya29.token"
            assert tokens.token_type == "Bearer"
            assert tokens.expires_in == 3600
            assert tokens.id_token == "eyJ..."
        finally:
            await client.aclose()

    async def test_failed_exchange_raises(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": "invalid_grant"})

        client = _client_with_handler(GoogleOAuthClient, handler)
        try:
            with pytest.raises(OAuthError):
                await client.exchange_code("bad")
        finally:
            await client.aclose()


class TestFetchUser:
    async def test_google_user_parsing(self) -> None:
        captured: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["auth"] = request.headers.get("authorization", "")
            return httpx.Response(
                200,
                json={
                    "sub": "1234567890",
                    "email": "ana@example.com",
                    "name": "Ana Souza",
                    "picture": "https://lh3.googleusercontent.com/...",
                },
            )

        client = _client_with_handler(GoogleOAuthClient, handler)
        from tempest_fastapi_sdk.api import OAuthTokens

        try:
            user = await client.fetch_user(
                OAuthTokens(access_token="token", token_type="Bearer"),
            )
            assert user.provider == "google"
            assert user.subject == "1234567890"
            assert user.email == "ana@example.com"
            assert user.name == "Ana Souza"
            assert captured["auth"] == "Bearer token"
        finally:
            await client.aclose()

    async def test_github_user_parsing(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": 42,
                    "login": "anasouza",
                    "name": "Ana Souza",
                    "email": "ana@example.com",
                    "avatar_url": "https://avatars.githubusercontent.com/u/42",
                },
            )

        client = _client_with_handler(GitHubOAuthClient, handler)
        from tempest_fastapi_sdk.api import OAuthTokens

        try:
            user = await client.fetch_user(
                OAuthTokens(access_token="gho_x", token_type="Bearer"),
            )
            assert user.provider == "github"
            assert user.subject == "42"
            assert user.name == "Ana Souza"
            assert user.picture is not None
        finally:
            await client.aclose()


class TestOIDCProvider:
    async def test_oidc_provider_round_trip(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/token"):
                return httpx.Response(
                    200,
                    json={"access_token": "abc", "token_type": "Bearer"},
                )
            return httpx.Response(
                200,
                json={
                    "sub": "user-42",
                    "email": "ana@auth0",
                    "name": "Ana",
                },
            )

        http_client = HTTPClient(failure_threshold=0)
        http_client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
        )
        provider = OIDCProvider(
            client_id="cid",
            client_secret="sec",
            redirect_uri="https://app/cb",
            authorize_url="https://idp.test/authorize",
            token_url="https://idp.test/token",
            userinfo_url="https://idp.test/userinfo",
            provider_name="oidc:auth0",
            http_client=http_client,
        )
        try:
            tokens = await provider.exchange_code("CODE")
            user = await provider.fetch_user(tokens)
            assert user.provider == "oidc:auth0"
            assert user.subject == "user-42"
        finally:
            await provider.aclose()


class TestEmailVerification:
    """``email`` alone must not be treated as proof of ownership.

    Linking an account by a provider-supplied address is a takeover path when
    that address was never verified — GitHub's profile email is the classic
    case. ``email_verified`` carries the provider's own statement, and ``None``
    means it made none.
    """

    async def test_google_reports_the_verified_claim(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "sub": "1",
                    "email": "ana@example.com",
                    "email_verified": True,
                },
            )

        client = _client_with_handler(GoogleOAuthClient, handler)
        from tempest_fastapi_sdk.api import OAuthTokens

        try:
            user = await client.fetch_user(
                OAuthTokens(access_token="t", token_type="Bearer"),
            )
            assert user.email_verified is True
        finally:
            await client.aclose()

    async def test_google_reports_an_unverified_email(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "sub": "1",
                    "email": "ana@example.com",
                    "email_verified": False,
                },
            )

        client = _client_with_handler(GoogleOAuthClient, handler)
        from tempest_fastapi_sdk.api import OAuthTokens

        try:
            user = await client.fetch_user(
                OAuthTokens(access_token="t", token_type="Bearer"),
            )
            assert user.email_verified is False
        finally:
            await client.aclose()

    async def test_string_claim_is_normalized(self) -> None:
        """Some IdPs serialize the claim as ``"true"`` rather than a boolean."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"sub": "1", "email": "a@b.c", "email_verified": "true"},
            )

        client = _client_with_handler(GoogleOAuthClient, handler)
        from tempest_fastapi_sdk.api import OAuthTokens

        try:
            user = await client.fetch_user(
                OAuthTokens(access_token="t", token_type="Bearer"),
            )
            assert user.email_verified is True
        finally:
            await client.aclose()

    async def test_absent_claim_is_unknown_not_false(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"sub": "1", "email": "a@b.c"})

        client = _client_with_handler(GoogleOAuthClient, handler)
        from tempest_fastapi_sdk.api import OAuthTokens

        try:
            user = await client.fetch_user(
                OAuthTokens(access_token="t", token_type="Bearer"),
            )
            assert user.email_verified is None
        finally:
            await client.aclose()

    async def test_github_without_an_email_list_claims_nothing(self) -> None:
        """``GET /user`` has no verification field; an unreadable list adds none."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"id": 42, "login": "ana", "email": "ana@example.com"},
            )

        client = _client_with_handler(GitHubOAuthClient, handler)
        from tempest_fastapi_sdk.api import OAuthTokens

        try:
            user = await client.fetch_user(
                OAuthTokens(access_token="gho_x", token_type="Bearer"),
            )
            assert user.email == "ana@example.com"
            assert user.email_verified is None
        finally:
            await client.aclose()


class TestGitHubReadsTheVerifiedAddress:
    """GitHub states verification only in ``GET /user/emails``.

    Account creation requires ``email_verified is True``, so the client
    reads the list instead of leaving the flag ``None`` forever.
    """

    @staticmethod
    def _handler(emails: httpx.Response) -> object:
        """Answer ``/user`` with a profile and ``/user/emails`` with ``emails``.

        Args:
            emails (httpx.Response): The ``/user/emails`` response.

        Returns:
            object: The MockTransport handler.
        """

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/user/emails":
                return emails
            return httpx.Response(
                200,
                json={"id": 42, "login": "ana", "email": "public@example.com"},
            )

        return handler

    async def _fetch(self, emails: httpx.Response) -> OAuthUser:
        """Fetch the user through a client answering ``emails``.

        Args:
            emails (httpx.Response): The ``/user/emails`` response.

        Returns:
            OAuthUser: The parsed identity.
        """
        client = _client_with_handler(GitHubOAuthClient, self._handler(emails))
        try:
            return await client.fetch_user(
                OAuthTokens(access_token="gho_x", token_type="Bearer"),
            )
        finally:
            await client.aclose()

    async def test_the_primary_verified_address_wins(self) -> None:
        user = await self._fetch(
            httpx.Response(
                200,
                json=[
                    {
                        "email": "public@example.com",
                        "primary": False,
                        "verified": False,
                    },
                    {"email": "ana@example.com", "primary": True, "verified": True},
                ],
            )
        )
        assert user.email == "ana@example.com"
        assert user.email_verified is True

    async def test_an_unverified_profile_address_is_reported_false(self) -> None:
        user = await self._fetch(
            httpx.Response(
                200,
                json=[
                    {"email": "public@example.com", "primary": True, "verified": False},
                ],
            )
        )
        assert user.email == "public@example.com"
        assert user.email_verified is False

    async def test_a_refused_list_leaves_the_flag_unknown(self) -> None:
        user = await self._fetch(httpx.Response(403, json={"message": "scope"}))
        assert user.email == "public@example.com"
        assert user.email_verified is None


class TestVerifyTokenAudience:
    """The check that separates "consented to us" from "consented to someone".

    Only the token-in-hand endpoint needs it, and it is the entire
    reason that endpoint is safe: a provider's userinfo answers *whose*
    token this is, which any app that got the victim through a consent
    screen can also obtain. Comparing the audience the provider reports
    against our own ``client_id`` is what stops that token from becoming
    a session here.
    """

    async def test_google_accepts_a_token_minted_for_us(self) -> None:
        captured: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = request.content.decode()
            return httpx.Response(200, json={"aud": "id", "azp": "id"})

        client = _client_with_handler(GoogleOAuthClient, handler)
        try:
            await client.verify_token_audience(
                OAuthTokens(access_token="ya29.x", token_type="Bearer"),
            )
        finally:
            await client.aclose()

        assert "oauth2.googleapis.com/tokeninfo" in captured["url"]
        assert "ya29.x" not in captured["url"]
        assert captured["body"] == "access_token=ya29.x"

    async def test_google_accepts_when_only_azp_is_ours(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"aud": "other-web-client", "azp": "id"},
            )

        client = _client_with_handler(GoogleOAuthClient, handler)
        try:
            await client.verify_token_audience(
                OAuthTokens(access_token="ya29.x", token_type="Bearer"),
            )
        finally:
            await client.aclose()

    async def test_a_token_minted_for_another_app_is_refused(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"aud": "attacker-app", "azp": "attacker-app"},
            )

        client = _client_with_handler(GoogleOAuthClient, handler)
        try:
            with pytest.raises(OAuthTokenAudienceMismatchException) as caught:
                await client.verify_token_audience(
                    OAuthTokens(access_token="ya29.x", token_type="Bearer"),
                )
        finally:
            await client.aclose()

        assert caught.value.code == "OAUTH_TOKEN_AUDIENCE_MISMATCH"
        assert caught.value.status_code == 401

    async def test_a_list_valued_aud_still_matches(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"aud": ["other", "id"]})

        client = _client_with_handler(GoogleOAuthClient, handler)
        try:
            await client.verify_token_audience(
                OAuthTokens(access_token="ya29.x", token_type="Bearer"),
            )
        finally:
            await client.aclose()

    async def test_a_rejected_token_is_not_an_audience_question(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": "invalid_token"})

        client = _client_with_handler(GoogleOAuthClient, handler)
        try:
            with pytest.raises(OAuthTokenRejectedException) as caught:
                await client.verify_token_audience(
                    OAuthTokens(access_token="expired", token_type="Bearer"),
                )
        finally:
            await client.aclose()

        assert caught.value.code == "OAUTH_TOKEN_REJECTED"

    async def test_rfc7662_inactive_is_a_rejection(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"active": False, "client_id": "id"})

        http_client = HTTPClient(failure_threshold=0)
        http_client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
        )
        client = OIDCProvider(
            client_id="id",
            client_secret="secret",
            redirect_uri="https://app/cb",
            authorize_url="https://idp/authorize",
            token_url="https://idp/token",
            userinfo_url="https://idp/userinfo",
            tokeninfo_url="https://idp/introspect",
            http_client=http_client,
        )
        try:
            with pytest.raises(OAuthTokenRejectedException):
                await client.verify_token_audience(
                    OAuthTokens(access_token="revoked", token_type="Bearer"),
                )
        finally:
            await client.aclose()

    async def test_a_provider_with_no_introspection_refuses_instead(
        self,
    ) -> None:
        client = OIDCProvider(
            client_id="id",
            client_secret="secret",
            redirect_uri="https://app/cb",
            authorize_url="https://idp/authorize",
            token_url="https://idp/token",
            userinfo_url="https://idp/userinfo",
        )
        try:
            with pytest.raises(OAuthAudienceUnverifiableException) as caught:
                await client.verify_token_audience(
                    OAuthTokens(access_token="x", token_type="Bearer"),
                )
        finally:
            await client.aclose()

        assert caught.value.status_code == 501

    async def test_github_asks_the_app_token_endpoint(self) -> None:
        captured: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["auth"] = request.headers.get("authorization", "")
            return httpx.Response(200, json={"app": {"client_id": "id"}})

        client = _client_with_handler(GitHubOAuthClient, handler)
        try:
            await client.verify_token_audience(
                OAuthTokens(access_token="gho_x", token_type="Bearer"),
            )
        finally:
            await client.aclose()

        assert captured["url"] == "https://api.github.com/applications/id/token"
        assert captured["auth"].startswith("Basic ")

    async def test_github_404_means_another_app_minted_it(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, json={"message": "Not Found"})

        client = _client_with_handler(GitHubOAuthClient, handler)
        try:
            with pytest.raises(OAuthTokenAudienceMismatchException):
                await client.verify_token_audience(
                    OAuthTokens(access_token="gho_x", token_type="Bearer"),
                )
        finally:
            await client.aclose()

    async def test_a_platform_client_id_is_accepted(self) -> None:
        """The Android app's token carries the Android client id."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"aud": "android-id", "azp": "android-id"},
            )

        http_client = HTTPClient(failure_threshold=0)
        http_client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
        )
        client = GoogleOAuthClient(
            client_id="web-id",
            client_secret="secret",
            redirect_uri="https://app/cb",
            http_client=http_client,
            extra_audiences=["android-id", "ios-id"],
        )
        try:
            await client.verify_token_audience(
                OAuthTokens(access_token="ya29.x", token_type="Bearer"),
            )
        finally:
            await client.aclose()

    async def test_a_client_with_no_ids_configured_cannot_verify(self) -> None:
        """A client built for `fetch_user` alone must not pass tokens.

        Comparing against an empty client id would either refuse every
        token or — if the provider echoes an empty claim — accept
        everyone's. Refusing to answer is the honest outcome.
        """

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"aud": "whoever", "azp": ""})

        http_client = HTTPClient(failure_threshold=0)
        http_client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
        )
        client = GoogleOAuthClient(
            client_id="",
            client_secret="",
            redirect_uri="",
            http_client=http_client,
        )
        try:
            with pytest.raises(OAuthAudienceUnverifiableException) as caught:
                await client.verify_token_audience(
                    OAuthTokens(access_token="ya29.x", token_type="Bearer"),
                )
        finally:
            await client.aclose()

        assert caught.value.details["reason"] == "no client id"
