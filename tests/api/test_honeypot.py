"""Tests for :class:`HoneypotBanMiddleware` and its ban stores."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import Message, Scope

from tempest_fastapi_sdk.api import (
    DEFAULT_HONEYPOT_PATTERNS,
    BanStore,
    HoneypotBanMiddleware,
    MemoryBanStore,
    RedisBanStore,
)
from tempest_fastapi_sdk.storage import (
    LocalObjectStorageClient,
    make_local_storage_router,
)


class BrokenBanStore:
    """A :class:`BanStore` whose every call fails, to prove fail-open."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.ban_attempts: list[str] = []

    async def is_banned(self, ip: str) -> bool:
        """Fail the lookup.

        Args:
            ip (str): The resolved client IP.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError(f"redis is down (lookup for {ip})")

    async def ban(self, ip: str, *, ttl_seconds: int, reason: str) -> None:
        """Fail the write, after recording that it was attempted.

        Args:
            ip (str): The resolved client IP.
            ttl_seconds (int): Ignored.
            reason (str): Ignored.

        Raises:
            ConnectionError: Always.
        """
        del ttl_seconds, reason
        self.ban_attempts.append(ip)
        raise ConnectionError("redis is down (write)")


def build_app(store: BanStore, **options: object) -> FastAPI:
    """Build an app guarded by the honeypot middleware.

    Args:
        store (BanStore): Where bans are kept.
        **options (object): Forwarded to :class:`HoneypotBanMiddleware`.

    Returns:
        FastAPI: The configured application.
    """
    app: FastAPI = FastAPI()

    @app.get("/api/users")
    def users() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/.well-known/security.txt")
    def security_txt() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/wp-admin/")
    def wp_admin() -> dict[str, str]:
        return {"status": "ok"}

    app.add_middleware(HoneypotBanMiddleware, store=store, **options)
    return app


class TestHoneypotMatching:
    """The curated list is the deliverable; these fix its edges."""

    @pytest.mark.parametrize(
        "target",
        [
            "/.env",
            "/.env.local",
            "/.git/config",
            "/.aws/credentials",
            "/.ssh/id_rsa",
            "/wp-admin/",
            "/wp-login.php",
            "/xmlrpc.php",
            "/phpmyadmin/",
            "/cgi-bin/php?-d+allow_url_include%3d1",
            "/info.php",
            "/server-status",
            "/backup/db.sql",
            "/config.json",
            "/dump.tar.gz",
            "/index.php.bak",
            "/app.py~",
            "/phpinfo.php",
            "/_profiler/phpinfo",
            "/index.php?%ADd+allow_url_include%3d1",
            "/credentials",
        ],
    )
    def test_scanner_signature_matches(self, target: str) -> None:
        """Each of these is a path no honest client requests."""
        middleware = HoneypotBanMiddleware(
            app=lambda scope, receive, send: None,  # type: ignore[arg-type,return-value]
            store=MemoryBanStore(),
        )
        assert middleware.matches(target), target

    @pytest.mark.parametrize(
        "target",
        [
            "/",
            "/api/users",
            "/api/users?page=2",
            "/health/liveness",
            "/.well-known/security.txt",
            "/.well-known/acme-challenge/tokenvalue",
            "/docs",
            "/openapi.json",
            "/static/app.css",
            "/api/events/2026-08-30",
            "/storage/uploads/report.zip?expires=1&signature=abc",
            "/storage/uploads/export.sql?expires=1&signature=abc",
            "/api/search?q=phpinfo",
            "/api/search?q=server-status",
            "/api/search?q=photos.zip",
            "/api/search?q=abc~",
            "/api/search?q=-d+flag",
            "/auth/webauthn/credentials",
            "/api/files/notes.txt~",
        ],
    )
    def test_honest_target_does_not_match(self, target: str) -> None:
        """A false positive here bans a real user, so these are pinned."""
        middleware = HoneypotBanMiddleware(
            app=lambda scope, receive, send: None,  # type: ignore[arg-type,return-value]
            store=MemoryBanStore(),
        )
        assert not middleware.matches(target), target

    def test_the_shipped_set_is_not_empty(self) -> None:
        """A silently empty list would disable the middleware."""
        assert len(DEFAULT_HONEYPOT_PATTERNS) >= 30
        assert all(isinstance(p, re.Pattern) for p in DEFAULT_HONEYPOT_PATTERNS)


class TestHoneypotBanning:
    """One probe earns a ban; the ban is what the next request meets."""

    def test_probe_is_refused_and_bans_the_caller(self) -> None:
        """The offending request gets 403, and so does the next one."""
        store = MemoryBanStore()
        with TestClient(build_app(store)) as client:
            assert client.get("/.env").status_code == 403
            assert client.get("/api/users").status_code == 403

    def test_honest_traffic_passes_through(self) -> None:
        """Nothing changes for a client that never probes."""
        with TestClient(build_app(MemoryBanStore())) as client:
            assert client.get("/api/users").status_code == 200

    def test_the_response_discloses_nothing(self) -> None:
        """A scanner that learns it is banned learns to rotate."""
        with TestClient(build_app(MemoryBanStore())) as client:
            response = client.get("/.env")
        assert response.json() == {"detail": "Forbidden"}
        assert "ban" not in response.text.lower()

    def test_status_code_is_configurable(self) -> None:
        """A service that prefers 404 to 403 can say so."""
        app = build_app(MemoryBanStore(), status_code=404)
        with TestClient(app) as client:
            assert client.get("/.env").status_code == 404

    def test_exempt_prefix_wins_over_the_pattern(self) -> None:
        """The service that legitimately serves a flagged path opts out.

        Spelled ``exempt_prefixes`` since 0.286.0: ``exempt_paths`` is
        equality in every middleware now, and ``/wp-admin`` must cover
        ``/wp-admin/``.
        """
        app = build_app(MemoryBanStore(), exempt_prefixes=("/wp-admin",))
        with TestClient(app) as client:
            assert client.get("/wp-admin/").status_code == 200
            assert client.get("/api/users").status_code == 200

    def test_the_ban_is_logged_with_the_offending_target(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """An operator can see what earned the ban."""
        logger_name = "tempest_fastapi_sdk.api.middlewares.honeypot"
        with (
            caplog.at_level(logging.WARNING, logger=logger_name),
            TestClient(build_app(MemoryBanStore())) as client,
        ):
            client.get("/.git/config")

        record = next(r for r in caplog.records if r.name == logger_name)
        assert record.http_target == "/.git/config"
        assert record.ban_seconds == 86_400


class TestHoneypotFailsOpen:
    """A blocklist that cannot reach its store must not take the API down."""

    def test_lookup_failure_lets_honest_traffic_through(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A store outage is a warning, not a 500."""
        logger_name = "tempest_fastapi_sdk.api.middlewares.honeypot"
        with (
            caplog.at_level(logging.WARNING, logger=logger_name),
            TestClient(build_app(BrokenBanStore())) as client,
        ):
            assert client.get("/api/users").status_code == 200

        assert any(
            "letting request through" in r.getMessage()
            for r in caplog.records
            if r.name == logger_name
        )

    def test_write_failure_still_refuses_the_probe(self) -> None:
        """The ban is what is lost to an outage, not the rejection."""
        store = BrokenBanStore()
        with TestClient(build_app(store)) as client:
            assert client.get("/.env").status_code == 403
        assert store.ban_attempts


class TestHoneypotClientIp:
    """Banning the wrong IP is worse than not banning at all."""

    def test_spoofed_forwarded_header_is_ignored_by_default(self) -> None:
        """With no trusted header, the transport peer is what counts."""
        store = MemoryBanStore()
        with TestClient(build_app(store)) as client:
            client.get("/.env", headers={"X-Forwarded-For": "8.8.8.8"})
        assert not (await_sync(store.is_banned("8.8.8.8")))
        assert await_sync(store.is_banned("testclient"))

    def test_trusted_header_selects_the_banned_address(self) -> None:
        """The edge-set header is the one the ban is keyed on."""
        store = MemoryBanStore()
        app = build_app(store, trusted_ip_header="x-real-ip")
        with TestClient(app) as client:
            client.get("/.env", headers={"X-Real-IP": "203.0.113.7"})
        assert await_sync(store.is_banned("203.0.113.7"))
        assert not (await_sync(store.is_banned("testclient")))


class TestMemoryBanStore:
    """The in-process store, including the expiry it owns."""

    async def test_ban_expires(self) -> None:
        """A ban whose TTL has passed reports as absent."""
        store = MemoryBanStore()
        await store.ban("1.2.3.4", ttl_seconds=0, reason="/.env")
        assert await store.is_banned("1.2.3.4") is False

    async def test_unknown_ip_is_not_banned(self) -> None:
        """An address never seen is free to call."""
        assert await MemoryBanStore().is_banned("1.2.3.4") is False


class TestRedisBanStore:
    """The store a real deployment uses, against a real client shape."""

    async def test_round_trip_against_fakeredis(self) -> None:
        """``fakeredis`` is one of the two clients the docs name."""
        fakeredis = pytest.importorskip("fakeredis")
        client = fakeredis.aioredis.FakeRedis()
        store = RedisBanStore(client)
        assert await store.is_banned("1.2.3.4") is False
        await store.ban("1.2.3.4", ttl_seconds=60, reason="/.env")
        assert await store.is_banned("1.2.3.4") is True
        assert await client.ttl("honeypot:ban:1.2.3.4") > 0

    async def test_prefix_is_configurable(self) -> None:
        """Ban keys stay out of the way of other cached data."""
        fakeredis = pytest.importorskip("fakeredis")
        client = fakeredis.aioredis.FakeRedis()
        store = RedisBanStore(client, prefix="abuse:")
        await store.ban("1.2.3.4", ttl_seconds=60, reason="/.env")
        assert await client.get("abuse:1.2.3.4") == b"/.env"


def await_sync(awaitable: object) -> bool:
    """Run a store coroutine from a synchronous test.

    The HTTP assertions above drive :class:`TestClient`, which owns its own
    loop, so the store has to be inspected outside it.

    Args:
        awaitable (object): The coroutine returned by a store method.

    Returns:
        bool: Whatever the coroutine resolved to.
    """
    import asyncio
    import typing

    coro = typing.cast(typing.Coroutine[object, object, bool], awaitable)
    return asyncio.run(coro)


class TestSdkStorageDownloads:
    """A signed download from the SDK's own storage router never bans."""

    async def test_signed_archive_downloads_are_served(self, tmp_path: Path) -> None:
        storage = LocalObjectStorageClient(
            tmp_path,
            public_url="http://testserver",
            signing_secret="storage-secret",
        )
        await storage.put_object("report.zip", b"zip-bytes")
        await storage.put_object("export.sql", b"sql-bytes")
        zip_url = await storage.presigned_get_url("report.zip")
        sql_url = await storage.presigned_get_url("export.sql")

        app = build_app(MemoryBanStore())
        app.include_router(make_local_storage_router(storage))
        with TestClient(app) as client:
            zip_response = client.get(zip_url)
            sql_response = client.get(sql_url)
            after = client.get("/api/users")
        assert zip_response.status_code == 200
        assert zip_response.content == b"zip-bytes"
        assert sql_response.status_code == 200
        assert after.status_code == 200


def build_catch_all_app(store: BanStore) -> FastAPI:
    """Build a guarded app whose catch-all route serves any path.

    Args:
        store (BanStore): Where bans are kept.

    Returns:
        FastAPI: The configured application.
    """
    app: FastAPI = FastAPI()

    @app.get("/{rest:path}")
    def anything(rest: str) -> dict[str, str]:
        return {"rest": rest}

    app.add_middleware(HoneypotBanMiddleware, store=store)
    return app


class TestEncodedQuestionMarkInPath:
    """A ``%3F`` decodes to ``?`` in ``scope["path"]`` and must stay path (#979)."""

    def test_encoded_question_mark_does_not_hide_the_probe(self) -> None:
        """``/a%3F/.env`` is a ``.env`` probe, not path ``/a`` plus a query."""
        store = MemoryBanStore()
        with TestClient(build_catch_all_app(store)) as client:
            assert client.get("/a%3F/.env").status_code == 403
            assert client.get("/api/users").status_code == 403
        assert list(store._bans) == ["testclient"]

    def test_encoded_question_mark_is_not_read_as_a_query(self) -> None:
        """``/foo%3F-d+x`` has no query, so the PHP-CGI query rule cannot fire."""
        store = MemoryBanStore()
        with TestClient(build_catch_all_app(store)) as client:
            assert client.get("/foo%3F-d+x").status_code == 200
        assert store._bans == {}

    def test_matches_request_keeps_the_two_parts_apart(self) -> None:
        """A ``?`` inside the decoded path is part of the path."""
        middleware = HoneypotBanMiddleware(
            app=lambda scope, receive, send: None,  # type: ignore[arg-type,return-value]
            store=MemoryBanStore(),
        )
        assert middleware.matches_request("/a?/.env")
        assert not middleware.matches_request("/foo?-d+x")
        assert middleware.matches_request("/cgi-bin/php", "-d+allow_url_include=1")


async def _call_without_client(middleware: HoneypotBanMiddleware, path: str) -> int:
    """Drive the middleware with a scope that carries no transport peer.

    Args:
        middleware (HoneypotBanMiddleware): The middleware under test.
        path (str): The request path.

    Returns:
        int: The response status.
    """
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "client": None,
    }
    await middleware(scope, receive, send)
    return int(sent[0]["status"])


def _unresolved_app(store: BanStore) -> HoneypotBanMiddleware:
    """Wrap a catch-all app whose clients have no resolvable IP.

    Args:
        store (BanStore): Where bans are kept.

    Returns:
        HoneypotBanMiddleware: The middleware around the app.
    """
    inner: FastAPI = FastAPI()

    @inner.get("/{rest:path}")
    def anything(rest: str) -> dict[str, str]:
        return {"rest": rest}

    return HoneypotBanMiddleware(inner, store=store)


class TestUnresolvedClientIp:
    """``"unknown"`` is every unresolved client at once: never banned (#980)."""

    async def test_probe_is_refused_without_a_ban(self) -> None:
        """The probe gets 403; the next unresolved client is still served."""
        store = MemoryBanStore()
        middleware = _unresolved_app(store)
        assert await _call_without_client(middleware, "/.env") == 403
        assert store._bans == {}
        assert await _call_without_client(middleware, "/api/users") == 200

    async def test_an_old_ban_on_unknown_is_not_enforced(self) -> None:
        """A ban an older release wrote for ``"unknown"`` refuses nobody."""
        store = MemoryBanStore()
        await store.ban("unknown", ttl_seconds=3600, reason="/.env")
        middleware = _unresolved_app(store)
        assert await _call_without_client(middleware, "/api/users") == 200
