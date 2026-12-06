"""The client proxy's ``repr`` does not leak the Redis password (#997)."""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.cache.redis_manager import AsyncRedisManager


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "redis://:s3cret@cache.internal:6379/0",
            "<redis client proxy redis://:***@cache.internal:6379/0>",
        ),
        (
            "rediss://default:s3cret@cache.internal:6380/1",
            "<redis client proxy rediss://default:***@cache.internal:6380/1>",
        ),
        (
            "redis://user:p@s3cret@cache.internal:6379/0",
            "<redis client proxy redis://user:***@cache.internal:6379/0>",
        ),
        (
            "unix:///run/redis.sock?password=s3cret",
            "<redis client proxy unix:///run/redis.sock?password=***>",
        ),
    ],
)
def test_proxy_repr_masks_the_password(url: str, expected: str) -> None:
    proxy = AsyncRedisManager(url).client_proxy
    assert repr(proxy) == expected
    assert "s3cret" not in str(proxy)


def test_proxy_repr_keeps_a_url_without_password() -> None:
    proxy = AsyncRedisManager("redis://cache.internal:6379/0").client_proxy
    assert repr(proxy) == "<redis client proxy redis://cache.internal:6379/0>"
