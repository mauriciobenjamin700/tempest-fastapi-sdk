"""Tests for honeypot bans and custom/default labels in admin Blocks (#1307, #1308)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fakeredis import FakeAsyncRedis
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminSite,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.api import (
    BanListingStore,
    HoneypotBanMiddleware,
    MemoryBanStore,
    RateLimitMiddleware,
    RedisBanStore,
)
from tempest_fastapi_sdk.db import BaseAuditLogModel, BaseUserModel
from tempest_fastapi_sdk.testing import admin_login
from tempest_fastapi_sdk.utils import BlockKeyKindEnum, BlockRegistry

SECRET: str = "x" * 48


class HoneypotAdminUser(BaseUserModel):
    __tablename__ = "honeypot_blocks_users"


class HoneypotAuditLog(BaseAuditLogModel):
    __tablename__ = "honeypot_blocks_audit"


class _MinimalBanStore:
    """Custom ``BanStore`` without ``banned`` or ``unban``."""

    def __init__(self) -> None:
        self.items: set[str] = set()

    async def is_banned(self, ip: str) -> bool:
        return ip in self.items

    async def ban(self, ip: str, *, ttl_seconds: int, reason: str) -> None:
        del ttl_seconds, reason
        self.items.add(ip)


class _BrokenRedis:
    """Redis double whose ``scan_iter`` always raises."""

    def scan_iter(self, match: str) -> AsyncIterator[str]:
        del match

        async def _boom() -> AsyncIterator[str]:
            raise ConnectionError("redis down")
            yield ""

        return _boom()

    async def get(self, key: str) -> str | None:
        del key
        return None

    async def set(self, key: str, value: str, *, ex: int) -> object:
        del key, value, ex
        return True

    async def ttl(self, key: str) -> int:
        del key
        return 60


class TestBlockLabels:
    def test_set_label_applies_before_and_after_registration(self) -> None:
        blocks = BlockRegistry(labels={"early": "Antes"})
        blocks.add_ban_list("early", MemoryBanStore())
        blocks.add_ban_list("late", MemoryBanStore())
        blocks.set_label("late", "Depois")

        reports = asyncio.run(blocks.blocked())
        by_name = {r.name: r.label for r in reports}
        assert by_name == {"early": "Antes", "late": "Depois"}

    def test_rate_limit_middleware_accepts_blocks_label(self) -> None:
        blocks = BlockRegistry()
        app = FastAPI()
        app.add_middleware(
            RateLimitMiddleware,
            name="api-public",
            blocks=blocks,
            blocks_label="API pública",
        )
        app.build_middleware_stack()
        reports = asyncio.run(blocks.blocked())
        assert reports[0].name == "api-public"
        assert reports[0].label == "API pública"


class TestBanListingStores:
    def test_both_sdk_stores_implement_ban_listing_protocol(self) -> None:
        assert isinstance(MemoryBanStore(), BanListingStore)
        assert isinstance(RedisBanStore(FakeAsyncRedis()), BanListingStore)
        assert not isinstance(_MinimalBanStore(), BanListingStore)

    async def test_memory_ban_store_orders_newest_first_redacts_and_unbans(
        self,
    ) -> None:
        store = MemoryBanStore()
        await store.ban("203.0.113.1", ttl_seconds=600, reason="/.env?token=secret1")
        await asyncio.sleep(0.01)
        await store.ban(
            "203.0.113.2", ttl_seconds=600, reason="/wp-admin?token=secret2"
        )

        entries = await store.banned(max_keys=1)
        assert len(entries) == 1
        assert entries[0].ip == "203.0.113.2"
        assert "secret2" not in entries[0].reason
        assert entries[0].retry_after_seconds > 0

        await store.unban("203.0.113.2")
        assert not await store.is_banned("203.0.113.2")

    async def test_redis_ban_store_lists_redacts_and_unbans(self) -> None:
        redis = FakeAsyncRedis()
        store = RedisBanStore(redis, prefix="hp:ban:")
        await store.ban("203.0.113.10", ttl_seconds=120, reason="/.env")
        await store.ban("203.0.113.11", ttl_seconds=300, reason="/wp-login?token=abc")

        entries = await store.banned(max_keys=10)
        assert [e.ip for e in entries] == ["203.0.113.11", "203.0.113.10"]
        assert "abc" not in entries[0].reason
        assert entries[0].retry_after_seconds >= entries[1].retry_after_seconds

        await store.unban("203.0.113.11")
        assert not await store.is_banned("203.0.113.11")

    async def test_custom_ban_store_without_listing_reports_error(self) -> None:
        blocks = BlockRegistry()
        blocks.add_ban_list("custom", _MinimalBanStore())
        (report,) = await blocks.blocked()
        assert report.kind is BlockKeyKindEnum.IP
        assert report.error is not None
        assert "NotImplementedError" in report.error

    async def test_redis_error_surfaces_in_report_instead_of_empty_list(self) -> None:
        blocks = BlockRegistry()
        blocks.add_ban_list("honeypot", RedisBanStore(_BrokenRedis()))
        (report,) = await blocks.blocked()
        assert report.error is not None
        assert "ConnectionError" in report.error


class TestHoneypotInAdminBlocks:
    async def test_probed_ip_appears_escaped_and_unblocks_end_to_end(self) -> None:
        db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
        await db.connect()
        await db.create_tables()
        async with db.get_session_context() as session:
            user = HoneypotAdminUser(
                email="sec@example.com", hashed_password="", is_admin=True
            )
            user.set_password("hunter2")
            session.add(user)
            await session.commit()

        blocks = BlockRegistry()
        store = MemoryBanStore()
        app = FastAPI()

        @app.get("/ok")
        async def ok() -> dict[str, str]:
            return {"status": "ok"}

        app.add_middleware(
            HoneypotBanMiddleware,
            store=store,
            trusted_ip_header="x-real-ip",
            blocks=blocks,
        )
        app.include_router(
            make_admin_router(
                AdminSite(title="Ops", locale="pt-BR"),
                db=db,
                auth_backend=UserModelAuthBackend(HoneypotAdminUser),
                secret_key=SECRET,
                trusted_ip_header="x-real-ip",
                cookie_secure=False,
                blocks=blocks,
                blocks_audit_model=HoneypotAuditLog,
            )
        )

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                probe = await client.get(
                    "/.env?token=supersecret",
                    headers={"x-real-ip": "203.0.113.77"},
                )
                assert probe.status_code == 403
                blocked = await client.get("/ok", headers={"x-real-ip": "203.0.113.77"})
                assert blocked.status_code == 403
                await store.ban(
                    "203.0.113.88",
                    ttl_seconds=600,
                    reason="/x?token=anothersecret&q=<script>alert(1)</script>",
                )

                await admin_login(
                    client,
                    "sec@example.com",
                    "hunter2",
                    headers={"x-real-ip": "198.51.100.5"},
                )
                page = await client.get(
                    "/admin/blocks",
                    headers={"x-real-ip": "198.51.100.5"},
                )
                assert page.status_code == 200
                assert "Login do painel (por conta)" in page.text
                assert "Honeypot (IPs banidos)" in page.text
                assert "203.0.113.77" in page.text
                assert "supersecret" not in page.text
                assert "anothersecret" not in page.text
                assert "<script>alert(1)</script>" not in page.text
                assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text

                import re

                def _field(name: str, ip: str) -> str:
                    for block in page.text.split("<form ")[1:]:
                        if f'value="{ip}"' in block:
                            match = re.search(rf'name="{name}" value="([^"]+)"', block)
                            assert match is not None, name
                            return match.group(1)
                    raise AssertionError(f"form for {ip} not found")

                release = await client.post(
                    "/admin/blocks/release",
                    data={
                        "csrf_token": _field("csrf_token", "203.0.113.77"),
                        "submission_nonce": _field("submission_nonce", "203.0.113.77"),
                        "source": _field("source", "203.0.113.77"),
                        "key": _field("key", "203.0.113.77"),
                    },
                    headers={"x-real-ip": "198.51.100.5"},
                    follow_redirects=False,
                )
                assert release.status_code == 303

                after = await client.get("/ok", headers={"x-real-ip": "203.0.113.77"})
                assert after.status_code == 200

            async with db.get_session_context() as session:
                assert isinstance(session, AsyncSession)
        finally:
            await db.drop_tables()
            await db.disconnect()
