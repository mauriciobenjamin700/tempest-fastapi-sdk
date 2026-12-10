"""The bearer dependencies answer RFC 6750 and read empty sources as absent.

Two defects found while porting the dependencies to the Rust SDK:

* every ``401`` left without ``WWW-Authenticate`` (#970), which RFC 6750
  §3 and RFC 9110 §15.5.2 require — a generic client cannot discover the
  scheme;
* an empty cookie or query value stopped the header → cookie → query
  lookup with ``INVALID_TOKEN`` (#971), so an emptied ``access_token=``
  cookie hid a valid ticket in the query string.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import (
    make_bearer_token_dependency,
    make_jwt_user_dependency,
    make_mfa_required_dependency,
)
from tempest_fastapi_sdk.utils import ACCESS_TOKEN_TYPE, MFA_AMR, PASSWORD_AMR, JWTUtils

_SECRET: str = "a-32-character-secret-for-tests!"
_INVALID: str = 'Bearer error="invalid_token"'


def _tokens() -> JWTUtils:
    """Build the JWT helper the app and the tests share.

    Returns:
        JWTUtils: Helper bound to the test secret.
    """
    return JWTUtils(secret=_SECRET)


async def _decline(subject: str) -> None:
    """Loader that resolves no subject to an account.

    Args:
        subject (str): The token's subject.

    Returns:
        None: Always, so the dependency refuses the request.
    """
    return None


def _client() -> TestClient:
    """Mount one route per bearer dependency under the SDK handlers.

    Returns:
        TestClient: Client for the application.
    """
    tokens = _tokens()
    app = FastAPI()
    register_exception_handlers(app)
    bearer = make_bearer_token_dependency(
        tokens, cookie_name="access_token", query_param="access_token"
    )
    mfa = make_mfa_required_dependency(tokens)
    declined = make_jwt_user_dependency(tokens, _decline)

    @app.get("/bearer")
    async def bearer_route(
        claims: dict[str, Any] | None = Depends(bearer),
    ) -> dict[str, bool]:
        """Report that the bearer dependency let the request in.

        Args:
            claims (dict[str, Any] | None): The decoded claims.

        Returns:
            dict[str, bool]: Always ``{"ok": True}``.
        """
        return {"ok": True}

    @app.get("/mfa")
    async def mfa_route(claims: dict[str, Any] = Depends(mfa)) -> dict[str, bool]:
        """Report that the MFA dependency let the request in.

        Args:
            claims (dict[str, Any]): The decoded claims.

        Returns:
            dict[str, bool]: Always ``{"ok": True}``.
        """
        return {"ok": True}

    @app.get("/declined")
    async def declined_route(user: object = Depends(declined)) -> dict[str, bool]:
        """Never reached: the loader declines every subject.

        Args:
            user (object): The loaded user.

        Returns:
            dict[str, bool]: Always ``{"ok": True}``.
        """
        return {"ok": True}

    return TestClient(app, raise_server_exceptions=False)


def _access(
    *, amr: tuple[str, ...] = PASSWORD_AMR, ttl: timedelta | None = None
) -> str:
    """Sign an access token.

    Args:
        amr (tuple[str, ...]): Authentication methods to stamp.
        ttl (timedelta | None): Lifetime; ``None`` uses the default.

    Returns:
        str: The signed token.
    """
    return _tokens().encode(
        {"sub": "u1", "typ": ACCESS_TOKEN_TYPE, "amr": list(amr)}, ttl=ttl
    )


class TestWWWAuthenticateChallenge:
    """Every ``401`` carries the RFC 6750 §3 challenge (#970)."""

    @pytest.mark.parametrize("path", ["/bearer", "/mfa"])
    def test_missing_token_challenges_with_bare_bearer(self, path: str) -> None:
        response = _client().get(path)
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHORIZED"
        assert response.headers["www-authenticate"] == "Bearer"

    @pytest.mark.parametrize("path", ["/bearer", "/mfa"])
    def test_malformed_token_is_invalid_token(self, path: str) -> None:
        response = _client().get(path, headers={"Authorization": "Bearer garbage"})
        assert response.status_code == 401
        assert response.json()["code"] == "INVALID_TOKEN"
        assert response.headers["www-authenticate"] == _INVALID

    @pytest.mark.parametrize("path", ["/bearer", "/mfa"])
    def test_expired_token_is_invalid_token(self, path: str) -> None:
        token = _access(amr=MFA_AMR, ttl=timedelta(seconds=-1))
        response = _client().get(path, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.json()["code"] == "TOKEN_EXPIRED"
        assert response.headers["www-authenticate"] == _INVALID

    @pytest.mark.parametrize("path", ["/bearer", "/mfa"])
    def test_wrong_token_type_is_invalid_token(self, path: str) -> None:
        token = _tokens().encode({"sub": "u1", "typ": "refresh"})
        response = _client().get(path, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == _INVALID

    def test_declined_subject_is_invalid_token(self) -> None:
        response = _client().get(
            "/declined", headers={"Authorization": f"Bearer {_access()}"}
        )
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == _INVALID

    def test_mfa_forbidden_carries_no_challenge(self) -> None:
        """The ``403`` of a valid session without a second factor is not a 401."""
        response = _client().get(
            "/mfa", headers={"Authorization": f"Bearer {_access()}"}
        )
        assert response.status_code == 403
        assert "www-authenticate" not in response.headers

    def test_valid_token_passes(self) -> None:
        response = _client().get(
            "/bearer", headers={"Authorization": f"Bearer {_access()}"}
        )
        assert response.status_code == 200


class TestEmptySourcesAreAbsent:
    """An empty cookie or query value does not stop the lookup (#971)."""

    def test_empty_cookie_answers_like_an_empty_header(self) -> None:
        client = _client()
        empty_cookie = client.get("/bearer", headers={"Cookie": "access_token="})
        empty_header = client.get("/bearer", headers={"Authorization": "Bearer "})
        assert empty_cookie.status_code == empty_header.status_code == 401
        assert empty_cookie.json()["code"] == empty_header.json()["code"]
        assert empty_cookie.json()["code"] == "UNAUTHORIZED"
        assert empty_cookie.headers["www-authenticate"] == "Bearer"

    @pytest.mark.parametrize("value", ["", "%20%20"])
    def test_empty_query_is_unauthorized(self, value: str) -> None:
        response = _client().get(f"/bearer?access_token={value}")
        assert response.status_code == 401
        assert response.json()["code"] == "UNAUTHORIZED"

    def test_empty_cookie_falls_back_to_the_query(self) -> None:
        response = _client().get(
            f"/bearer?access_token={_access()}",
            headers={"Cookie": "access_token="},
        )
        assert response.status_code == 200

    def test_whitespace_cookie_falls_back_to_the_query(self) -> None:
        response = _client().get(
            f"/bearer?access_token={_access()}",
            headers={"Cookie": 'access_token="  "'},
        )
        assert response.status_code == 200
