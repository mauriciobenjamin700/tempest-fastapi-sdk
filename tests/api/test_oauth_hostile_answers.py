"""What a provider answers, and the tokens it hands over, cannot hurt the service.

The OAuth clients live in ``tempest_common.security.oauth`` and the SDK
re-exports them. These tests go through the SDK's names and its exception
envelope, so they fail if the re-export ever points back at a client that puts
the token in a logged URL, prints it in a ``repr``, or turns a malformed answer
into a shared account or an unhandled ``500``.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk import AppException, register_exception_handlers
from tempest_fastapi_sdk.api import (
    GitHubOAuthClient,
    GoogleOAuthClient,
    OAuthError,
    OAuthTokens,
    OIDCProvider,
)
from tempest_fastapi_sdk.utils import HTTPClient

SECRET_TOKEN: str = "ya29.do-not-print-me"
"""The access token no log line, URL or ``repr`` may carry."""


def _http(answer: httpx.Response, seen: list[httpx.Request]) -> HTTPClient:
    """Build an HTTP client that answers every request with ``answer``.

    Args:
        answer (httpx.Response): The provider's answer.
        seen (list[httpx.Request]): Filled with each request sent.

    Returns:
        HTTPClient: The client, with the network replaced.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        """Record the request and answer it.

        Args:
            request (httpx.Request): What the OAuth client sent.

        Returns:
            httpx.Response: The canned answer.
        """
        seen.append(request)
        return answer

    http_client = HTTPClient(failure_threshold=0)
    http_client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return http_client


def _google(
    answer: httpx.Response, seen: list[httpx.Request] | None = None
) -> GoogleOAuthClient:
    """Build a Google client over a canned answer.

    Args:
        answer (httpx.Response): The provider's answer.
        seen (list[httpx.Request] | None): Filled with each request sent.

    Returns:
        GoogleOAuthClient: The client.
    """
    return GoogleOAuthClient(
        client_id="id",
        client_secret="secret",
        redirect_uri="https://app/cb",
        http_client=_http(answer, seen if seen is not None else []),
    )


def _github(answer: httpx.Response) -> GitHubOAuthClient:
    """Build a GitHub client over a canned answer.

    Args:
        answer (httpx.Response): The provider's answer.

    Returns:
        GitHubOAuthClient: The client.
    """
    return GitHubOAuthClient(
        client_id="id",
        client_secret="secret",
        redirect_uri="https://app/cb",
        http_client=_http(answer, []),
    )


def _oidc(answer: httpx.Response) -> OIDCProvider:
    """Build a generic OIDC client over a canned answer.

    Args:
        answer (httpx.Response): The provider's answer.

    Returns:
        OIDCProvider: The client.
    """
    return OIDCProvider(
        client_id="id",
        client_secret="secret",
        redirect_uri="https://app/cb",
        authorize_url="https://idp.test/authorize",
        token_url="https://idp.test/token",
        userinfo_url="https://idp.test/userinfo",
        http_client=_http(answer, []),
    )


def _tokens() -> OAuthTokens:
    """Build a bundle holding only the access token.

    Returns:
        OAuthTokens: The bundle a client presents.
    """
    return OAuthTokens(access_token=SECRET_TOKEN, token_type="Bearer")


class TestTheTokenStaysOutOfTheLogs:
    """Neither ``httpx``'s request line nor a ``repr`` shows a token."""

    async def test_google_audience_check_keeps_the_token_out_of_the_url_log(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        seen: list[httpx.Request] = []
        client = _google(httpx.Response(200, json={"aud": "id", "azp": "id"}), seen)
        with caplog.at_level(logging.INFO, logger="httpx"):
            await client.verify_token_audience(_tokens())

        assert "oauth2.googleapis.com/tokeninfo" in caplog.text
        assert SECRET_TOKEN not in caplog.text
        assert SECRET_TOKEN not in str(seen[0].url)
        assert SECRET_TOKEN in seen[0].content.decode()

    def test_the_repr_of_the_bundle_shows_no_token(self) -> None:
        tokens = OAuthTokens(
            access_token=SECRET_TOKEN,
            token_type="Bearer",
            refresh_token="refresh-secret",
            id_token="id-secret",
            raw={"access_token": SECRET_TOKEN},
        )
        for text in (repr(tokens), str(tokens), f"{[tokens]}"):
            assert SECRET_TOKEN not in text
            assert "refresh-secret" not in text
            assert "id-secret" not in text
        assert tokens.access_token == SECRET_TOKEN


class TestAProfileWithoutAnId:
    """``str(None)`` would sign every such answer in to one account."""

    @pytest.mark.parametrize(
        "payload",
        [{"sub": None}, {"sub": ""}, {"sub": True}, {"email": "a@b.c"}],
    )
    async def test_google_refuses_it(self, payload: dict[str, Any]) -> None:
        with pytest.raises(OAuthError) as caught:
            await _google(httpx.Response(200, json=payload)).fetch_user(_tokens())
        assert caught.value.status_code == 502

    async def test_github_refuses_it(self) -> None:
        with pytest.raises(OAuthError):
            await _github(httpx.Response(200, json={"id": None})).fetch_user(_tokens())

    async def test_a_generic_provider_refuses_it(self) -> None:
        with pytest.raises(OAuthError):
            await _oidc(httpx.Response(200, json={"sub": None, "id": None})).fetch_user(
                _tokens()
            )


MALFORMED: list[httpx.Response] = [
    httpx.Response(200, text="<html>maintenance</html>"),
    httpx.Response(200, json=["not", "an", "object"]),
    httpx.Response(200, json={"error": "invalid_grant"}),
]
"""``2xx`` answers that are not the document the call expects."""


class TestAMalformedAnswer:
    """A ``2xx`` that is not the expected document is the SDK's ``502``."""

    @pytest.mark.parametrize("answer", MALFORMED)
    async def test_exchange_code_raises_the_sdk_error(
        self, answer: httpx.Response
    ) -> None:
        with pytest.raises(OAuthError) as caught:
            await _google(answer).exchange_code("code")
        assert isinstance(caught.value, AppException)
        assert caught.value.status_code == 502
        assert caught.value.code == "OAUTH_ERROR"

    @pytest.mark.parametrize("answer", MALFORMED)
    async def test_fetch_user_raises_the_sdk_error(
        self, answer: httpx.Response
    ) -> None:
        with pytest.raises(OAuthError):
            await _google(answer).fetch_user(_tokens())

    async def test_the_route_answers_the_envelope(self) -> None:
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/callback")
        async def callback() -> dict[str, str]:
            """Exchange a code against a provider that answers HTML.

            Returns:
                dict[str, str]: Never reached.
            """
            await _google(httpx.Response(200, text="<html>")).exchange_code("c")
            return {}

        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            response = await http.get("/callback")
        assert response.status_code == 502
        assert response.json()["code"] == "OAUTH_ERROR"
