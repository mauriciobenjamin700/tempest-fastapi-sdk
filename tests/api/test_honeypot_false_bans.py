"""A browser-issued or honest request is refused, never banned.

Security audit (run-2): ``HoneypotBanMiddleware`` banned the client IP for
24 hours on its first matching request. A third-party page with
``<img src="https://api.example/.env">`` made a visitor's browser earn the
ban (and every user behind the same NAT), and honest REST routes such as
``/api/roles/administrator`` or ``/api/settings/config.json`` matched the
unanchored CMS and config rules. Requests carrying ``Sec-Fetch-Site`` come
from a browser and are refused without a ban; the CMS/admin words and the
config rule match only at the site root.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.api import HoneypotBanMiddleware, MemoryBanStore

BROWSER_IMAGE: dict[str, str] = {
    "sec-fetch-site": "cross-site",
    "sec-fetch-mode": "no-cors",
    "sec-fetch-dest": "image",
    "referer": "https://attacker.example/",
}


def build_app(store: MemoryBanStore, **options: object) -> FastAPI:
    """Build an app with honest routes that collide with old signatures."""
    app: FastAPI = FastAPI()

    @app.get("/api/me")
    def me() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/roles/{name}")
    def role(name: str) -> dict[str, str]:
        return {"role": name}

    @app.get("/api/settings/config.json")
    def settings() -> dict[str, str]:
        return {"status": "ok"}

    app.add_middleware(HoneypotBanMiddleware, store=store, **options)
    return app


class TestBrowserRequestsAreNotBanned:
    @pytest.mark.parametrize("site", ["cross-site", "same-site", "same-origin", "none"])
    def test_browser_probe_is_refused_without_a_ban(self, site: str) -> None:
        store = MemoryBanStore()
        with TestClient(build_app(store)) as client:
            assert client.get("/api/me").status_code == 200
            headers = {**BROWSER_IMAGE, "sec-fetch-site": site}
            assert client.get("/.env", headers=headers).status_code == 403
            assert client.get("/api/me").status_code == 200

    def test_scanner_without_fetch_metadata_is_still_banned(self) -> None:
        store = MemoryBanStore()
        with TestClient(build_app(store)) as client:
            assert client.get("/.env").status_code == 403
            assert client.get("/api/me").status_code == 403

    def test_opt_in_restores_banning_browser_requests(self) -> None:
        store = MemoryBanStore()
        with TestClient(build_app(store, ban_browser_requests=True)) as client:
            assert client.get("/.env", headers=BROWSER_IMAGE).status_code == 403
            assert client.get("/api/me").status_code == 403


class TestHonestNestedSegments:
    @pytest.mark.parametrize(
        "path",
        [
            "/api/roles/administrator",
            "/api/roles/mysql",
            "/api/roles/pma",
            "/api/roles/drupal",
            "/api/roles/joomla",
            "/api/roles/magento",
            "/api/roles/prestashop",
            "/api/settings/config.json",
        ],
    )
    def test_nested_segment_reaches_the_route(self, path: str) -> None:
        store = MemoryBanStore()
        with TestClient(build_app(store)) as client:
            assert client.get(path).status_code == 200
            assert client.get("/api/me").status_code == 200

    @pytest.mark.parametrize(
        "path",
        [
            "/administrator/",
            "/mysql/",
            "/mysqladmin",
            "/pma/",
            "/drupal/",
            "/joomla/",
            "/magento/",
            "/prestashop/",
            "/config.json",
            "/config.php",
        ],
    )
    def test_root_probe_still_matches(self, path: str) -> None:
        middleware = HoneypotBanMiddleware(
            app=lambda scope, receive, send: None,  # type: ignore[arg-type,return-value]
            store=MemoryBanStore(),
        )
        assert middleware.matches(path), path
