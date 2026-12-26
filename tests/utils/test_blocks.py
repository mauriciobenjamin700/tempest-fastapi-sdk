"""Tests for :mod:`tempest_fastapi_sdk.utils.blocks`."""

from __future__ import annotations

import subprocess
import sys

import pytest

from tempest_fastapi_sdk.utils import (
    AttemptThrottle,
    BlockedKey,
    BlockKeyKindEnum,
    BlockRegistry,
    InMemoryThrottleBackend,
)


class _FailingBackend:
    """Throttle backend whose scan fails while writes succeed."""

    async def incr(self, name: str, /) -> int:
        """Increment stub."""
        return 1

    async def expire(self, name: str, seconds: int, /) -> None:
        """Expire stub."""

    async def ttl(self, name: str, /) -> int:
        """TTL stub."""
        return 60

    async def get(self, name: str, /) -> str | bytes | None:
        """Get stub."""
        return "5"

    async def delete(self, name: str, /) -> None:
        """Delete stub."""

    async def scan_iter(self, match: str | None = None) -> object:
        """Raise during scan."""
        raise RuntimeError("backend unavailable")
        yield ""


class _NoScanBackend:
    """Throttle backend lacking ``scan_iter``."""

    async def incr(self, name: str, /) -> int:
        """Increment stub."""
        return 1

    async def expire(self, name: str, seconds: int, /) -> None:
        """Expire stub."""

    async def ttl(self, name: str, /) -> int:
        """TTL stub."""
        return 60

    async def get(self, name: str, /) -> str | bytes | None:
        """Get stub."""
        return None

    async def delete(self, name: str, /) -> None:
        """Delete stub."""


class _StubbornStore:
    """Rate-limit store whose ``reset`` is a no-op so the key stays blocked."""

    def __init__(self, keys: list[BlockedKey]) -> None:
        """Store static blocked keys."""
        self._keys: list[BlockedKey] = keys

    async def blocked(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        prefix: str = "",
        max_keys: int = 500,
    ) -> list[BlockedKey]:
        """Return the configured keys filtered by ``prefix``."""
        return [item for item in self._keys if item.key.startswith(prefix)][:max_keys]

    async def reset(self, key: str) -> None:
        """Ignore the reset request."""


def test_blocks_module_does_not_import_fastapi() -> None:
    """Importing ``utils.blocks`` must not pull in FastAPI or Starlette."""
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import tempest_fastapi_sdk.utils.blocks; "
                "assert 'fastapi' not in sys.modules; "
                "assert 'starlette' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


async def test_registry_isolates_errors_and_missing_listing() -> None:
    """A failing or non-listing source reports its error without hiding others."""
    registry = BlockRegistry()
    good_backend = InMemoryThrottleBackend()
    good = AttemptThrottle(good_backend, max_attempts=1, window_seconds=60)
    await good.hit("login:alice")
    await good.hit("mfa:123")

    failing = AttemptThrottle(_FailingBackend(), max_attempts=1, window_seconds=60)
    no_scan = AttemptThrottle(_NoScanBackend(), max_attempts=1, window_seconds=60)

    registry.add_throttle(
        "good-login", good, kind=BlockKeyKindEnum.IDENTIFIER, prefix="login:"
    )
    registry.add_throttle("broken", failing, label="Broken source")
    registry.add_throttle("no-scan", no_scan, label="No scan source")
    registry.add_rate_limit(
        "plain-store", object(), max_requests=5, window_seconds=60.0
    )

    reports = {report.name: report for report in await registry.blocked()}
    assert set(reports) == {"good-login", "broken", "no-scan", "plain-store"}
    assert reports["good-login"].error is None
    assert [item.key for item in reports["good-login"].keys] == ["login:alice"]
    assert reports["good-login"].process_local is True
    assert reports["broken"].error is not None
    assert "RuntimeError" in reports["broken"].error
    assert reports["no-scan"].error is not None
    assert "NotImplementedError" in reports["no-scan"].error
    assert reports["plain-store"].error is not None
    assert "NotImplementedError" in reports["plain-store"].error


async def test_registry_replaces_same_name_and_validates_empty_name() -> None:
    """Registering the same source name again replaces the prior entry."""
    registry = BlockRegistry()
    first = AttemptThrottle(
        InMemoryThrottleBackend(), max_attempts=1, window_seconds=60
    )
    second = AttemptThrottle(
        InMemoryThrottleBackend(), max_attempts=1, window_seconds=60
    )
    await first.hit("k:old")
    await second.hit("k:new")

    with pytest.raises(ValueError, match="empty"):
        registry.add_throttle("", first)
    with pytest.raises(ValueError, match="empty"):
        registry.add_rate_limit("", object(), max_requests=1, window_seconds=60.0)

    registry.add_throttle("src", first, prefix="k:")
    registry.add_throttle("src", second, prefix="k:")
    reports = await registry.blocked()
    assert len(reports) == 1
    assert [item.key for item in reports[0].keys] == ["k:new"]


async def test_registry_release_checks_membership_prefix_and_confirmation() -> None:
    """``release`` ignores unknown names/keys and confirms removal."""
    registry = BlockRegistry()
    backend = InMemoryThrottleBackend()
    throttle = AttemptThrottle(backend, max_attempts=1, window_seconds=60)
    await throttle.hit("login:one")
    await throttle.hit("mfa:two")

    registry.add_throttle(
        "login", throttle, kind=BlockKeyKindEnum.IDENTIFIER, prefix="login:"
    )
    assert await registry.release("missing", "login:one") is False
    assert await registry.release("login", "mfa:two") is False
    assert await backend.get("throttle:mfa:two") == "1"
    assert await registry.release("login", "login:one") is True
    assert await registry.release("login", "login:one") is False

    stubborn = _StubbornStore(
        [BlockedKey(key="api:stuck", attempts=5, limit=5, retry_after_seconds=30)]
    )
    registry.add_rate_limit(
        "api", stubborn, max_requests=5, window_seconds=60.0, prefix="api:"
    )
    assert await registry.release("api", "api:stuck") is False
