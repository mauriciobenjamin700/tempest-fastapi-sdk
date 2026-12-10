"""Tests for ``CSRFMiddleware`` + ``make_csrf_token_dependency``."""

from __future__ import annotations

from fastapi import Depends, FastAPI, Request
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk.api import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    CSRFMiddleware,
    generate_csrf_token,
    make_csrf_token_dependency,
)


def _build_app(*, exclude: tuple[str, ...] = ()) -> FastAPI:
    app = FastAPI()
    app.add_middleware(CSRFMiddleware, exclude_paths=exclude)

    @app.get("/page")
    async def page(
        token: str = Depends(make_csrf_token_dependency()),
    ) -> dict[str, str]:
        return {"csrf": token}

    @app.post("/submit")
    async def submit(_: Request) -> dict[str, str]:
        return {"ok": "ok"}

    return app


class TestCSRFGuard:
    async def test_safe_methods_pass(self) -> None:
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.get("/page")
        assert r.status_code == 200
        assert "csrf" in r.json()

    async def test_post_without_token_rejected(self) -> None:
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/submit")
        assert r.status_code == 403
        assert r.json()["code"] == "CSRF_VALIDATION_FAILED"

    async def test_post_with_matching_token_passes(self) -> None:
        app = _build_app()
        token = generate_csrf_token()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/submit",
                cookies={CSRF_COOKIE_NAME: token},
                headers={CSRF_HEADER_NAME: token},
            )
        assert r.status_code == 200

    async def test_post_with_mismatched_token_rejected(self) -> None:
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/submit",
                cookies={CSRF_COOKIE_NAME: "cookie-value"},
                headers={CSRF_HEADER_NAME: "header-value"},
            )
        assert r.status_code == 403

    async def test_exclude_paths_bypass(self) -> None:
        app = _build_app(exclude=("/submit",))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/submit")
        assert r.status_code == 200


class TestCSRFToken:
    def test_generate_token_unique_per_call(self) -> None:
        assert generate_csrf_token() != generate_csrf_token()

    def test_generate_token_url_safe(self) -> None:
        token = generate_csrf_token()
        # base64url: only A-Z a-z 0-9 - _
        assert all(c.isalnum() or c in "-_" for c in token)


class TestTokenDependencySetsCookie:
    """The dependency has to set the cookie, not just return the value.

    Double-submit needs both halves. When the dependency only returned the
    token, the cookie stayed absent, so the very next ``POST`` — the one the
    page was rendered to make — was rejected with a 403.
    """

    async def test_cookie_is_set_when_absent(self) -> None:
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.get("/page")
        assert response.cookies[CSRF_COOKIE_NAME] == response.json()["csrf"]

    async def test_the_issued_cookie_authorizes_the_next_post(self) -> None:
        """Over TLS, because the cookie is ``Secure`` — as it should be."""
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://t"
        ) as c:
            page = await c.get("/page")
            token = page.json()["csrf"]
            submitted = await c.post(
                "/submit",
                headers={CSRF_HEADER_NAME: token},
            )
        assert submitted.status_code == 200

    async def test_existing_cookie_is_reused_not_rotated(self) -> None:
        app = _build_app()
        token = generate_csrf_token()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.get("/page", cookies={CSRF_COOKIE_NAME: token})
        assert response.json()["csrf"] == token
        assert CSRF_COOKIE_NAME not in response.cookies

    async def test_cookie_is_readable_by_scripts(self) -> None:
        """The client must read it to echo the header — HttpOnly would break that."""
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.get("/page")
        header = response.headers["set-cookie"].lower()
        assert "httponly" not in header
        assert "secure" in header
        assert "samesite=lax" in header

    async def test_secure_flag_can_be_disabled_for_http_dev(self) -> None:
        app = FastAPI()

        @app.get("/page")
        async def page(
            token: str = Depends(make_csrf_token_dependency(secure=False)),
        ) -> dict[str, str]:
            return {"csrf": token}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.get("/page")
        assert "secure" not in response.headers["set-cookie"].lower()


class TestEmptyCookie:
    """An empty ``csrf_token=`` cookie counts as absent (#983)."""

    async def test_dependency_mints_a_new_token(self) -> None:
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.get("/page", headers={"Cookie": "csrf_token="})
        token = response.json()["csrf"]
        assert token
        assert response.cookies[CSRF_COOKIE_NAME] == token

    async def test_the_renewed_cookie_authorizes_the_next_post(self) -> None:
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="https://t"
        ) as c:
            page = await c.get("/page", headers={"Cookie": "csrf_token="})
            submitted = await c.post(
                "/submit", headers={CSRF_HEADER_NAME: page.json()["csrf"]}
            )
        assert submitted.status_code == 200

    async def test_middleware_treats_empty_cookie_as_missing(self) -> None:
        app = _build_app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            response = await c.post(
                "/submit",
                headers={"Cookie": "csrf_token=", CSRF_HEADER_NAME: ""},
            )
        assert response.status_code == 403
        assert response.json()["detail"] == "CSRF token missing."
