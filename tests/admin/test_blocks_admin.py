"""Tests for the admin Blocks screen, key resolution, policies and audit trail."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import fakeredis.aioredis
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    ADMIN_BLOCK_RELEASE_FAILED_EVENT,
    ADMIN_BLOCK_RELEASED_EVENT,
    AdminSite,
    AdminSurfaceEnum,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseAuditLogModel, BaseUserModel
from tempest_fastapi_sdk.db.audit import AuditRequestMixin
from tempest_fastapi_sdk.testing import admin_csrf_token, admin_login
from tempest_fastapi_sdk.utils import (
    AttemptThrottle,
    BlockKeyKindEnum,
    BlockRegistry,
    InMemoryThrottleBackend,
    login_throttle_key,
)

SECRET = "b" * 48
NONCE_RE = re.compile(r'name="submission_nonce" value="([^"]+)"')
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
KEY_RE = re.compile(r'name="key" value="([^"]+)"')
SOURCE_RE = re.compile(r'name="source" value="([^"]+)"')


class BlocksUser(BaseUserModel):
    """Accounts used by the admin Blocks tests."""

    __tablename__ = "admin_blocks_users"


class BlocksAudit(AuditRequestMixin, BaseAuditLogModel):
    """Audit table capturing block-release events."""

    __tablename__ = "admin_blocks_audit"


@dataclass
class BlocksWorld:
    """Mounted admin app with database and block registry."""

    app: FastAPI
    db: AsyncDatabaseManager
    registry: BlockRegistry | None
    login_throttle: AttemptThrottle
    ip_throttle: AttemptThrottle
    mfa_throttle: AttemptThrottle


async def _make_world(
    *,
    use_registry: bool = True,
    locale: str = "en",
    trusted_ip_header: str | None = "x-real-ip",
    audit_model: type[BaseAuditLogModel] | None = None,
    access_policy: Any = None,
    surface_policy: Any = None,
    auth_backend: UserModelAuthBackend | None = None,
) -> AsyncIterator[BlocksWorld]:
    """Create a fresh SQLite database, seed admins and mount the admin router."""
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        for email in ("admin@example.com", "locked@example.com"):
            user = BlocksUser(email=email, hashed_password="", is_admin=True)
            user.set_password("secret-pass-123")
            session.add(user)
        await session.commit()
    login_throttle = AttemptThrottle(
        InMemoryThrottleBackend(), max_attempts=2, window_seconds=900
    )
    ip_throttle = AttemptThrottle(
        InMemoryThrottleBackend(), max_attempts=5, window_seconds=900
    )
    mfa_throttle = AttemptThrottle(
        InMemoryThrottleBackend(), max_attempts=3, window_seconds=900
    )
    registry = BlockRegistry() if use_registry else None
    site = AdminSite(title="Blocks Admin", locale=locale)  # type: ignore[arg-type]
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=auth_backend or UserModelAuthBackend(BlocksUser),
            secret_key=SECRET,
            cookie_secure=False,
            trusted_ip_header=trusted_ip_header,
            login_throttle=login_throttle,
            login_ip_throttle=ip_throttle,
            mfa_throttle=mfa_throttle,
            blocks=registry,
            blocks_audit_model=audit_model,
            access_policy=access_policy,
            surface_policy=surface_policy,
        )
    )
    try:
        yield BlocksWorld(
            app=app,
            db=db,
            registry=registry,
            login_throttle=login_throttle,
            ip_throttle=ip_throttle,
            mfa_throttle=mfa_throttle,
        )
    finally:
        await db.disconnect()


async def _sign_in(client: AsyncClient) -> None:
    """Sign into ``/admin`` as ``admin@example.com``."""
    await admin_login(client, "admin@example.com", "secret-pass-123")


def _extract_release_form(html: str) -> dict[str, str]:
    """Read the first release form's hidden inputs from ``blocks.html``."""
    csrf = CSRF_RE.findall(html)[-1]
    nonce = NONCE_RE.search(html)
    source = SOURCE_RE.search(html)
    key = KEY_RE.search(html)
    assert nonce and source and key
    return {
        "csrf_token": csrf,
        "submission_nonce": nonce.group(1),
        "source": source.group(1),
        "key": key.group(1),
    }


async def test_without_blocks_registry_route_and_link_are_absent() -> None:
    """When ``blocks=`` is omitted, ``/admin/blocks`` is 404 and unlinked."""
    async for world in _make_world(use_registry=False):
        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            index = await client.get("/admin/")
            blocks = await client.get("/admin/blocks")
            assert index.status_code == 200
            assert "/admin/blocks" not in index.text
            assert blocks.status_code == 404


async def test_admin_blocks_lists_resolves_email_and_releases_login(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unblocking a throttled account clears it and lets login succeed again."""
    async for world in _make_world(audit_model=BlocksAudit):
        assert world.registry is not None
        locked_key = login_throttle_key("locked@example.com")
        for _ in range(2):
            await world.login_throttle.hit(locked_key)

        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            page_login = await client.get("/admin/login")
            token = CSRF_RE.search(page_login.text)
            assert token
            blocked_login = await client.post(
                "/admin/login",
                data={
                    "identifier": "locked@example.com",
                    "password": "secret-pass-123",
                    "csrf_token": token.group(1),
                },
            )
            assert blocked_login.status_code == 429

            await _sign_in(client)
            caplog.set_level(logging.INFO)
            page = await client.get("/admin/blocks")
            assert page.status_code == 200
            assert page.headers["cache-control"] == "no-store"
            assert "locked@example.com" in page.text
            assert locked_key in page.text
            assert "process" in page.text.lower()

            form = _extract_release_form(page.text)
            assert form["source"] == "admin-login"
            assert form["key"] == locked_key

            bad_csrf = await client.post(
                "/admin/blocks/release",
                data={**form, "csrf_token": "wrong"},
                follow_redirects=False,
            )
            assert bad_csrf.status_code == 403

            released = await client.post(
                "/admin/blocks/release",
                data=form,
                follow_redirects=False,
            )
            assert released.status_code == 303
            assert "/admin/blocks?" in released.headers["location"]

            replayed = await client.post(
                "/admin/blocks/release",
                data=form,
                follow_redirects=False,
            )
            assert replayed.status_code == 303
            assert "flash_cat=warning" in replayed.headers["location"]

            await admin_login(client, "locked@example.com", "secret-pass-123")

        async with world.db.get_session_context() as session:
            entries = (await session.execute(select(BlocksAudit))).scalars().all()
        assert len(entries) == 1
        entry = entries[0]
        assert entry.event == ADMIN_BLOCK_RELEASED_EVENT
        assert entry.context is not None
        assert entry.context["source"] == "admin-login"
        assert entry.context["key"] == locked_key
        assert "locked@example.com" not in str(entry.context)

        release_logs = [
            record.getMessage()
            for record in caplog.records
            if "Admin block release:" in record.getMessage()
        ]
        assert len(release_logs) == 1
        assert locked_key in release_logs[0]
        assert "locked@example.com" not in release_logs[0]


async def test_unknown_identifier_and_pt_br_texts() -> None:
    """Unknown hashed keys display the localized label with hash prefix."""
    async for world in _make_world(locale="pt-BR"):
        unknown_key = login_throttle_key("ghost@example.com")
        await world.login_throttle.hit(unknown_key)
        await world.login_throttle.hit(unknown_key)
        prefix = unknown_key.removeprefix("login:")[:12]

        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            page = await client.get("/admin/blocks")
            assert page.status_code == 200
            assert "Bloqueios ativos" in page.text
            assert f"identificador sem conta ({prefix})" in page.text
            assert "Desbloquear" in page.text
            assert "mais de um worker" in page.text


async def test_resolve_login_keys_selects_only_email_and_skips() -> None:
    """Key resolution queries only ``email`` and is skipped when unnecessary."""
    async for world in _make_world():
        queries: list[str] = []

        def _capture(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
            *,
            bucket: list[str] = queries,
        ) -> None:
            bucket.append(statement)

        engine = world.db.engine
        assert engine is not None
        event.listen(engine.sync_engine, "before_cursor_execute", _capture)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=world.app), base_url="http://test"
            ) as client:
                await _sign_in(client)
                await world.ip_throttle.hit("admin-login-ip:10.0.0.9")
                for _ in range(4):
                    await world.ip_throttle.hit("admin-login-ip:10.0.0.9")
                queries.clear()
                page = await client.get("/admin/blocks")
                assert page.status_code == 200
                assert "admin-login-ip:10.0.0.9" in page.text
                assert not any(
                    "admin_blocks_users.email" in q and "LIMIT" in q for q in queries
                )

                target_key = login_throttle_key("locked@example.com")
                await world.login_throttle.hit(target_key)
                await world.login_throttle.hit(target_key)
                queries.clear()
                page_with_id = await client.get("/admin/blocks")
                assert "locked@example.com" in page_with_id.text
                email_queries = [
                    q
                    for q in queries
                    if "FROM admin_blocks_users" in q and "LIMIT" in q
                ]
                assert len(email_queries) == 1
                assert "SELECT admin_blocks_users.email" in email_queries[0]
                assert "hashed_password" not in email_queries[0]
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _capture)


async def test_resolve_login_keys_reads_past_the_first_batch() -> None:
    """Every batch is read once, and an unknown key does not loop forever."""
    async for world in _make_world():
        async with world.db.get_session_context() as session:
            session.add_all(
                BlocksUser(email=f"user{index:04d}@example.com", hashed_password="x")
                for index in range(1100)
            )
            await session.commit()
        queries: list[str] = []

        def _capture(*args: Any, bucket: list[str] = queries) -> None:
            bucket.append(args[2])

        engine = world.db.engine
        assert engine is not None
        first = login_throttle_key("admin@example.com")
        last = login_throttle_key("user1099@example.com")
        unknown = login_throttle_key("nobody@example.com")
        event.listen(engine.sync_engine, "before_cursor_execute", _capture)
        try:
            async with world.db.get_session_context() as session:
                resolved = await UserModelAuthBackend(BlocksUser).resolve_login_keys(
                    session, {first, last, unknown}
                )
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _capture)

        assert resolved == {
            first: "admin@example.com",
            last: "user1099@example.com",
        }
        selects = [q for q in queries if "FROM admin_blocks_users" in q]
        assert len(selects) == 3


async def test_surface_policy_gates_blocks_routes_and_nav() -> None:
    """``access_policy`` / ``surface_policy`` govern access and sidebar visibility."""

    def deny_models(user: Any, admin: Any, action: Any) -> bool:
        return True

    def deny_blocks(user: Any, surface: AdminSurfaceEnum) -> bool:
        return surface is not AdminSurfaceEnum.BLOCKS

    def allow_blocks(user: Any, surface: AdminSurfaceEnum) -> bool:
        return surface is AdminSurfaceEnum.BLOCKS

    async for world in _make_world(access_policy=deny_models, surface_policy=None):
        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            assert "/admin/blocks" not in (await client.get("/admin/")).text
            assert (await client.get("/admin/blocks")).status_code == 403

    async for world in _make_world(
        access_policy=deny_models, surface_policy=deny_blocks
    ):
        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            assert "/admin/blocks" not in (await client.get("/admin/")).text
            assert (await client.get("/admin/blocks")).status_code == 403
            csrf = admin_csrf_token((await client.get("/admin/")).text)
            res = await client.post(
                "/admin/blocks/release",
                data={
                    "source": "admin-login",
                    "key": "login:x",
                    "csrf_token": csrf,
                    "submission_nonce": "n",
                },
            )
            assert res.status_code == 403

    async for world in _make_world(
        access_policy=deny_models, surface_policy=allow_blocks
    ):
        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            assert "/admin/blocks" in (await client.get("/admin/")).text
            assert (await client.get("/admin/blocks")).status_code == 200


async def test_shared_only_sources_omit_process_local_warning_and_show_errors() -> None:
    """Shared Redis sources hide the local-process warning; errors stay visible."""
    redis = fakeredis.aioredis.FakeRedis()
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    try:
        async with db.get_session_context() as session:
            user = BlocksUser(
                email="admin@example.com", hashed_password="", is_admin=True
            )
            user.set_password("secret-pass-123")
            session.add(user)
            await session.commit()

        shared = AttemptThrottle(redis, max_attempts=1, window_seconds=900)
        registry = BlockRegistry()
        registry.add_rate_limit(
            "broken-src", object(), max_requests=5, window_seconds=60.0
        )
        site = AdminSite(title="Shared Blocks")
        app = FastAPI()
        app.include_router(
            make_admin_router(
                site,
                db=db,
                auth_backend=UserModelAuthBackend(BlocksUser),
                secret_key=SECRET,
                cookie_secure=False,
                login_throttle=shared,
                mfa_throttle=shared,
                blocks=registry,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            page = await client.get("/admin/blocks")
            assert page.status_code == 200
            assert "broken-src" in page.text
            assert "NotImplementedError" in page.text
            assert "inside this process" not in page.text
            assert "No blocked keys right now." not in page.text
    finally:
        await redis.aclose()
        await db.disconnect()


async def test_failed_audit_commit_prevents_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When recording the audit row fails, the blocked key is not released."""
    async for world in _make_world(audit_model=BlocksAudit):
        assert world.registry is not None
        locked_key = login_throttle_key("locked@example.com")
        await world.login_throttle.hit(locked_key)
        await world.login_throttle.hit(locked_key)

        async with AsyncClient(
            transport=ASGITransport(app=world.app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            await _sign_in(client)
            page = await client.get("/admin/blocks")
            form = _extract_release_form(page.text)

            from sqlalchemy.ext.asyncio import AsyncSession

            orig_commit = AsyncSession.commit

            async def _boom(
                self: AsyncSession,
                *,
                _orig: Any = orig_commit,
            ) -> None:
                if any(isinstance(obj, BlocksAudit) for obj in self.new):
                    raise RuntimeError("audit db down")
                await _orig(self)

            monkeypatch.setattr(AsyncSession, "commit", _boom)
            res = await client.post("/admin/blocks/release", data=form)
            assert res.status_code == 500

        reports = await world.registry.blocked()
        admin_login_report = next(r for r in reports if r.name == "admin-login")
        assert [item.key for item in admin_login_report.keys] == [locked_key]


async def test_release_of_missing_or_stale_key_records_nothing_and_warns() -> None:
    """Releasing a key that is no longer blocked skips deletion and audit."""
    async for world in _make_world(audit_model=BlocksAudit):
        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            page = await client.get("/admin/blocks")
            csrf = CSRF_RE.findall(page.text)[-1]
            res = await client.post(
                "/admin/blocks/release",
                data={
                    "source": "admin-login",
                    "key": login_throttle_key("never@example.com"),
                    "csrf_token": csrf,
                    "submission_nonce": "fresh-nonce-123",
                },
                follow_redirects=False,
            )
            assert res.status_code == 303
            assert "flash_cat=warning" in res.headers["location"]

        async with world.db.get_session_context() as session:
            entries = (await session.execute(select(BlocksAudit))).scalars().all()
        assert entries == []


async def test_release_failure_writes_failed_audit_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When ``blocks.release`` raises after the audit commit, failure is recorded."""
    async for world in _make_world(audit_model=BlocksAudit):
        assert world.registry is not None
        locked_key = login_throttle_key("locked@example.com")
        await world.login_throttle.hit(locked_key)
        await world.login_throttle.hit(locked_key)

        async def _fail_release(name: str, key: str, *, max_keys: int = 500) -> bool:
            raise RuntimeError("delete boom")

        async with AsyncClient(
            transport=ASGITransport(app=world.app), base_url="http://test"
        ) as client:
            await _sign_in(client)
            page = await client.get("/admin/blocks")
            form = _extract_release_form(page.text)
            monkeypatch.setattr(world.registry, "release", _fail_release)
            res = await client.post(
                "/admin/blocks/release", data=form, follow_redirects=False
            )
            assert res.status_code == 303
            assert "flash_cat=error" in res.headers["location"]

        async with world.db.get_session_context() as session:
            events = (await session.execute(select(BlocksAudit.event))).scalars().all()
        assert ADMIN_BLOCK_RELEASED_EVENT in events
        assert ADMIN_BLOCK_RELEASE_FAILED_EVENT in events


async def test_admin_router_registers_default_throttles_with_expected_kinds() -> None:
    """Default throttles created inside ``make_admin_router`` are registered."""
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    try:
        registry = BlockRegistry()
        make_admin_router(
            AdminSite(title="Defaults"),
            db=db,
            auth_backend=UserModelAuthBackend(BlocksUser),
            secret_key=SECRET,
            trusted_ip_header="x-real-ip",
            blocks=registry,
        )
        reports = {report.name: report for report in await registry.blocked()}
        assert set(reports) == {"admin-login", "admin-login-ip", "admin-mfa"}
        assert reports["admin-login"].kind is BlockKeyKindEnum.IDENTIFIER
        assert reports["admin-login-ip"].kind is BlockKeyKindEnum.IP
        assert reports["admin-mfa"].kind is BlockKeyKindEnum.ACCOUNT
    finally:
        await db.disconnect()
