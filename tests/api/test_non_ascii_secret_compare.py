"""Secret comparisons refuse non-ASCII client input instead of raising (#977).

``hmac.compare_digest`` raises ``TypeError`` on a non-ASCII ``str``, and
Starlette decodes headers and cookies as latin-1, so one byte above
``0x7f`` used to turn a refused token into a ``500``.

The HTTP cases go through ``httpx.ASGITransport``, which hands the header
bytes to the app as given. ``TestClient`` does not: it re-encodes a
``bytes`` header value as UTF-8, so ``b"caf\\xe9"`` reaches the app as
``b"caf\\xc3\\xa9"``.
"""

from __future__ import annotations

import time

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, Response
from starlette.requests import Request
from starlette.types import Receive, Scope, Send

from tempest_fastapi_sdk import UnauthorizedException
from tempest_fastapi_sdk.api import (
    CSRFMiddleware,
    WebhookSignatureVerifier,
    make_token_dependency,
    require_x_token,
)
from tempest_fastapi_sdk.auth import FormCSRF
from tempest_fastapi_sdk.integrations.payment.mercado_pago.webhooks import (
    verify_signature as verify_mercado_pago,
)
from tempest_fastapi_sdk.integrations.payment.stripe.webhooks import (
    verify_signature as verify_stripe,
)
from tempest_fastapi_sdk.integrations.subscriptions.revenuecat.webhooks import (
    verify_signature as verify_revenuecat,
)
from tempest_fastapi_sdk.ssr.flashes import FlashMiddleware
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal

LATIN1_E_ACUTE: bytes = "\xe9".encode("latin-1")
"""One byte above ``0x7f``, decoded by Starlette as ``"é"``."""


def _csrf_app() -> FastAPI:
    """Return an app guarded by ``CSRFMiddleware``.

    Returns:
        FastAPI: The app, with one ``POST /form`` route.
    """
    app = FastAPI()
    app.add_middleware(CSRFMiddleware)

    @app.post("/form")
    def form() -> dict[str, bool]:
        return {"ok": True}

    return app


def _token_app(secret: str) -> FastAPI:
    """Return an app with one route behind ``make_token_dependency(secret)``.

    Args:
        secret (str): The shared secret.

    Returns:
        FastAPI: The app, with one ``GET /gated`` route.
    """
    app = FastAPI()

    @app.get("/gated", dependencies=[Depends(make_token_dependency(secret))])
    def gated() -> dict[str, bool]:
        return {"ok": True}

    return app


async def _send(
    app: FastAPI, method: str, path: str, headers: dict[str, str | bytes]
) -> Response:
    """Send one request with the header bytes untouched.

    Args:
        app (FastAPI): The app under test.
        method (str): HTTP method.
        path (str): Request path.
        headers (dict[str, str | bytes]): Headers, sent byte for byte.

    Returns:
        Response: The app's answer.
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        return await c.request(method, path, headers=headers)


class TestConstantTimeEqual:
    @pytest.mark.parametrize(
        ("left", "right", "expected"),
        [
            ("abc", "abc", True),
            ("abc", "abd", False),
            ("café", "café", True),
            ("café", "cafe", False),
            ("é", "b", False),
            ("\ud800", "\ud800", True),
            ("\ud800", "x", False),
        ],
    )
    def test_matches_string_equality(
        self, left: str, right: str, expected: bool
    ) -> None:
        assert constant_time_equal(left, right) is expected


class TestCSRFMiddleware:
    async def test_non_ascii_header_is_a_403(self) -> None:
        response = await _send(
            _csrf_app(),
            "POST",
            "/form",
            {"Cookie": "csrf_token=b", "X-CSRF-Token": LATIN1_E_ACUTE},
        )
        assert response.status_code == 403
        assert response.json()["code"] == "CSRF_VALIDATION_FAILED"

    async def test_non_ascii_cookie_is_a_403(self) -> None:
        response = await _send(
            _csrf_app(),
            "POST",
            "/form",
            {"Cookie": b"csrf_token=" + LATIN1_E_ACUTE, "X-CSRF-Token": "b"},
        )
        assert response.status_code == 403

    async def test_matching_non_ascii_pair_passes(self) -> None:
        response = await _send(
            _csrf_app(),
            "POST",
            "/form",
            {"Cookie": b"csrf_token=" + LATIN1_E_ACUTE, "X-CSRF-Token": LATIN1_E_ACUTE},
        )
        assert response.status_code == 200


class TestTokenDependency:
    async def test_non_ascii_token_is_a_401(self) -> None:
        response = await _send(
            _token_app("s"), "GET", "/gated", {"X-Token": "café".encode("latin-1")}
        )
        assert response.status_code == 401

    async def test_accented_secret_refuses_a_wrong_token(self) -> None:
        response = await _send(_token_app("café"), "GET", "/gated", {"X-Token": "x"})
        assert response.status_code == 401

    async def test_accented_secret_accepts_its_latin1_bytes(self) -> None:
        response = await _send(
            _token_app("café"), "GET", "/gated", {"X-Token": "café".encode("latin-1")}
        )
        assert response.status_code == 200

    async def test_accented_secret_sent_as_utf8_is_a_401(self) -> None:
        response = await _send(
            _token_app("café"), "GET", "/gated", {"X-Token": "café".encode()}
        )
        assert response.status_code == 401

    async def test_require_x_token_refuses_non_ascii(self) -> None:
        with pytest.raises(UnauthorizedException):
            await require_x_token("s", "é")

    async def test_require_x_token_accepts_accented_secret(self) -> None:
        await require_x_token("café", "café")


class TestOtherClientFacingComparisons:
    def test_webhook_verifier(self) -> None:
        assert WebhookSignatureVerifier("s").verify(b"body", "é" * 64) is False

    def test_stripe(self) -> None:
        now = time.time()
        header = f"t={int(now)},v1={'é' * 64}"
        assert verify_stripe(b"{}", header, "whsec_x", now=now) is False

    def test_revenuecat(self) -> None:
        now = time.time()
        header = f"t={int(now)},v1={'é' * 64}"
        assert verify_revenuecat(b"{}", header, "secret", now=now) is False

    def test_mercado_pago(self) -> None:
        assert (
            verify_mercado_pago(
                secret="s",
                signature_header=f"ts=1700000000,v1={'é' * 64}",
                tolerance_seconds=None,
            )
            is False
        )

    def test_form_csrf(self) -> None:
        guard = FormCSRF()
        scope: Scope = {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [(b"cookie", guard.cookie_name.encode() + b"=b")],
            "query_string": b"",
        }
        assert guard.verify(Request(scope), "é") is False

    def test_flash_cookie(self) -> None:
        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            return None

        middleware = FlashMiddleware(app, secret="s" * 16)
        assert middleware.decode("payload.é") == []
