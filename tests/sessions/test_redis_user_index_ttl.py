"""The Redis user index never outlives less than its longest session (#1006).

``RedisSessionStore.set`` and ``touch`` ran a plain ``EXPIRE`` on the user
index with the TTL of the session being written. Rewriting an older session
(the next request after a login, with no sliding) therefore *shrank* the
index to that session's remaining seconds while a newer session still had
far longer to live. Once the index expired, ``delete_by_user`` (global
logout, password change) and ``list_by_user`` no longer saw the newer
session, which kept authenticating.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from tempest_fastapi_sdk.sessions import RedisSessionStore, Session
from tempest_fastapi_sdk.utils.datetime import utcnow

fake_aioredis = pytest.importorskip("fakeredis.aioredis")


def _session(user_id: UUID, *, session_id: str, ttl: int) -> Session:
    """Build a session for ``user_id`` expiring ``ttl`` seconds from now.

    Args:
        user_id (UUID): Owner of the session.
        session_id (str): Hash identifying the session.
        ttl (int): Seconds until it expires.

    Returns:
        Session: The session.
    """
    now = utcnow()
    return Session(
        session_id=session_id,
        user_id=user_id,
        created_at=now,
        expires_at=now + timedelta(seconds=ttl),
        last_seen_at=now,
        ip="127.0.0.1",
        user_agent="pytest",
        data={},
    )


class TestUserIndexTtlOnlyGrows:
    """Writing a shorter-lived session leaves the index TTL where it was."""

    async def test_set_of_a_shorter_session_keeps_the_index_ttl(self) -> None:
        client = fake_aioredis.FakeRedis()
        store = RedisSessionStore(client)
        user_id = uuid4()
        await store.set(_session(user_id, session_id="b" * 64, ttl=2600))
        await store.set(_session(user_id, session_id="a" * 64, ttl=1))
        assert await client.ttl(f"tempest:user:{user_id}") > 2500

    async def test_touch_of_a_shorter_session_keeps_the_index_ttl(self) -> None:
        client = fake_aioredis.FakeRedis()
        store = RedisSessionStore(client)
        user_id = uuid4()
        short = _session(user_id, session_id="a" * 64, ttl=60)
        await store.set(short)
        await store.set(_session(user_id, session_id="b" * 64, ttl=2600))
        short.expires_at = utcnow() + timedelta(seconds=1)
        assert await store.touch(short) is True
        assert await client.ttl(f"tempest:user:{user_id}") > 2500

    async def test_a_longer_session_still_extends_the_index(self) -> None:
        client = fake_aioredis.FakeRedis()
        store = RedisSessionStore(client)
        user_id = uuid4()
        await store.set(_session(user_id, session_id="a" * 64, ttl=60))
        await store.set(_session(user_id, session_id="b" * 64, ttl=2600))
        assert await client.ttl(f"tempest:user:{user_id}") > 2500

    async def test_revoke_all_still_sees_the_longer_session(self) -> None:
        client = fake_aioredis.FakeRedis()
        store = RedisSessionStore(client)
        user_id = uuid4()
        await store.set(_session(user_id, session_id="b" * 64, ttl=60))
        await store.set(_session(user_id, session_id="a" * 64, ttl=1))
        await asyncio.sleep(2.1)
        listed = await store.list_by_user(user_id)
        assert [s.session_id for s in listed] == ["b" * 64]
        assert await store.delete_by_user(user_id) == 1
        assert await store.get("b" * 64) is None
