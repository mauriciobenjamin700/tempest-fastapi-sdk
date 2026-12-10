"""Tests for the recipient providers — ``.env`` and the user table."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.alerts import admin_recipients, static_recipients
from tempest_fastapi_sdk.db import BaseUserModel


class _AlertUser(BaseUserModel):
    __tablename__ = "alert_recipient_users"


@pytest.fixture
async def sessionmaker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield a session factory over a seeded in-memory database.

    Returns:
        AsyncIterator[async_sessionmaker[AsyncSession]]: The factory.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all(
            [
                _AlertUser(
                    email="boss@example.test", hashed_password="x", is_admin=True
                ),
                _AlertUser(
                    email="ana@example.test", hashed_password="x", is_admin=True
                ),
                _AlertUser(
                    email="gone@example.test",
                    hashed_password="x",
                    is_admin=True,
                    is_active=False,
                ),
                _AlertUser(email="user@example.test", hashed_password="x"),
            ]
        )
        await session.commit()
    yield factory
    await engine.dispose()


class TestStaticRecipients:
    """``ALERT_EMAILS``."""

    async def test_blank_and_duplicate_entries_are_dropped(self) -> None:
        """A trailing comma or a repeat costs nothing."""
        provide = static_recipients(["a@x.test", " ", "b@x.test", "a@x.test", ""])

        assert list(await provide()) == ["a@x.test", "b@x.test"]


class TestAdminRecipients:
    """Active admins read from the user table."""

    async def test_only_active_admins_are_returned(
        self, sessionmaker: async_sessionmaker[AsyncSession]
    ) -> None:
        """An inactive admin and a plain user are not told."""
        provide = admin_recipients(sessionmaker, _AlertUser)

        assert list(await provide()) == ["ana@example.test", "boss@example.test"]

    async def test_extra_addresses_join_without_duplicates(
        self, sessionmaker: async_sessionmaker[AsyncSession]
    ) -> None:
        """``ALERT_EMAILS`` is added, and an admin listed twice is told once."""
        provide = admin_recipients(
            sessionmaker,
            _AlertUser,
            extra=["oncall@example.test", "ana@example.test"],
        )

        assert list(await provide()) == [
            "ana@example.test",
            "boss@example.test",
            "oncall@example.test",
        ]
