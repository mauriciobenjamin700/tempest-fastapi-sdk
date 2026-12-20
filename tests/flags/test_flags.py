"""Tests for the feature-flags module."""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.flags import (
    FeatureFlags,
    MemoryFeatureFlagBackend,
    RedisFeatureFlagBackend,
    make_flag_dependency,
)

# --------------------------------------------------------------------------- #
# coerce_flag                                                                 #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# FeatureFlags over MemoryFeatureFlagBackend                                  #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# EnvFeatureFlagBackend                                                       #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# CompositeFeatureFlagBackend                                                 #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# RedisFeatureFlagBackend (against a fake hash client)                        #
# --------------------------------------------------------------------------- #


async def test_redis_backend_against_the_real_client() -> None:
    """A client without ``decode_responses`` hands back ``bytes``.

    The hand-rolled fake above returns ``str`` for every field, so it never
    reaches the ``bytes`` branch of ``_decode`` — the branch the protocol
    now declares in ``Awaitable[str | bytes | None]``.
    """
    fake_aioredis = pytest.importorskip("fakeredis.aioredis")
    backend = RedisFeatureFlagBackend(fake_aioredis.FakeRedis(), key="ff")

    assert await backend.get("x") is None
    await backend.set("x", True)
    await backend.set("y", False)

    assert await backend.get("x") is True
    assert await backend.get("y") is False
    assert await backend.all() == {"x": True, "y": False}


# --------------------------------------------------------------------------- #
# make_flag_dependency                                                        #
# --------------------------------------------------------------------------- #


def _make_app(flags: FeatureFlags) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/beta", dependencies=[Depends(make_flag_dependency(flags, "beta"))])
    async def beta() -> dict[str, bool]:
        return {"ok": True}

    @app.get(
        "/legacy",
        dependencies=[
            Depends(make_flag_dependency(flags, "legacy_off", enabled=False))
        ],
    )
    async def legacy() -> dict[str, bool]:
        return {"ok": True}

    return app


def test_flag_dependency_allows_when_enabled() -> None:
    """The route is reachable only when the flag is on."""
    flags = FeatureFlags(MemoryFeatureFlagBackend({"beta": True}))
    client = TestClient(_make_app(flags))
    assert client.get("/beta").status_code == 200


def test_flag_dependency_blocks_when_disabled() -> None:
    """A disabled flag returns 404 with the SDK envelope code."""
    flags = FeatureFlags(MemoryFeatureFlagBackend({"beta": False}))
    client = TestClient(_make_app(flags))
    response = client.get("/beta")
    assert response.status_code == 404
    assert response.json()["code"] == "FEATURE_DISABLED"


def test_flag_dependency_inverted_gate() -> None:
    """``enabled=False`` allows the route only while the flag is off."""
    flags = FeatureFlags(MemoryFeatureFlagBackend())
    client = TestClient(_make_app(flags))
    assert client.get("/legacy").status_code == 200  # flag unset → off → allowed
