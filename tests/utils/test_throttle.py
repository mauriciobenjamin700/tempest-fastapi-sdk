"""Tests for tempest_fastapi_sdk.utils.throttle."""

from typing import Any

import pytest

from tempest_fastapi_sdk.exceptions import TooManyRequestsException
from tempest_fastapi_sdk.utils import (
    AttemptThrottle,
    InMemoryThrottleBackend,
    ThrottleStatus,
)


class FakeRedis:
    """Minimal async fixed-window backend backed by a dict."""

    def __init__(self) -> None:
        self.values: dict[str, int] = {}
        self.ttls: dict[str, int] = {}

    async def incr(self, name: str) -> int:
        self.values[name] = self.values.get(name, 0) + 1
        return self.values[name]

    async def expire(self, name: str, seconds: int) -> None:
        self.ttls[name] = seconds

    async def ttl(self, name: str) -> int:
        return self.ttls.get(name, -2)

    async def get(self, name: str) -> Any:
        return self.values.get(name)

    async def delete(self, name: str) -> None:
        self.values.pop(name, None)
        self.ttls.pop(name, None)


def _throttle(backend: Any, **kw: Any) -> AttemptThrottle:
    return AttemptThrottle(
        backend,
        max_attempts=kw.pop("max_attempts", 3),
        window_seconds=kw.pop("window_seconds", 900),
        **kw,
    )


class TestRaiseIfBlocked:
    async def test_raises_when_blocked(self) -> None:
        t = _throttle(FakeRedis(), max_attempts=1)
        await t.hit("k")
        with pytest.raises(TooManyRequestsException) as exc:
            await t.raise_if_blocked("k")
        assert exc.value.status_code == 429
        assert "Retry-After" in (exc.value.headers or {})
        assert "retry_after_seconds" in exc.value.details


class TestTheClientsTheRecipeNames:
    """The recipe promises two concrete clients; run against the real one.

    The dict double above never exercises what actually broke: it is written
    to match the protocol, so it cannot disagree with it. ``fakeredis``
    implements the ``redis-py`` surface — including calling ``expire``'s
    second parameter ``time`` — which is the shape the protocol got wrong
    through v0.262.0.
    """

    async def test_fakeredis_drives_a_full_window(self) -> None:
        """Count, block, expire and reset over the client the docs name."""
        fake_aioredis = pytest.importorskip("fakeredis.aioredis")
        client = fake_aioredis.FakeRedis()
        throttle = AttemptThrottle(
            client,
            max_attempts=2,
            window_seconds=60,
            fail_open=False,
        )

        assert (await throttle.hit("k")).attempts == 1
        second = await throttle.hit("k")
        assert second.attempts == 2
        assert second.blocked is True
        assert second.retry_after_seconds == 60

        with pytest.raises(TooManyRequestsException):
            await throttle.raise_if_blocked("k")

        await throttle.reset("k")
        assert (await throttle.status("k")) == ThrottleStatus(0, False, 0)


class TestInMemoryThrottleBackend:
    """The bundled process-local backend honours the Redis contract."""

    async def test_delete_and_reset(self) -> None:
        """``reset`` clears the key whether or not it existed."""
        throttle = AttemptThrottle(
            InMemoryThrottleBackend(),
            max_attempts=1,
            window_seconds=60,
        )
        await throttle.reset("never-set")
        await throttle.hit("k")
        with pytest.raises(TooManyRequestsException):
            await throttle.raise_if_blocked("k")
        await throttle.reset("k")
        assert await throttle.status("k") == ThrottleStatus(0, False, 0)


class TestReserve:
    """``reserve`` counts before the check, so concurrency cannot overrun it."""

    async def test_concurrent_reservations_admit_only_the_budget(self) -> None:
        import asyncio

        throttle = AttemptThrottle(
            InMemoryThrottleBackend(), max_attempts=5, window_seconds=900
        )
        checks: list[int] = []

        async def attempt(index: int) -> None:
            await throttle.reserve("login-ip:1.2.3.4")
            await asyncio.sleep(0.01)
            checks.append(index)

        results = await asyncio.gather(
            *(attempt(i) for i in range(50)), return_exceptions=True
        )
        refused = [r for r in results if isinstance(r, TooManyRequestsException)]
        assert len(checks) == 5
        assert len(refused) == 45

    async def test_release_without_decr_keeps_the_slot_spent(self) -> None:
        throttle = AttemptThrottle(FakeRedis(), max_attempts=1, window_seconds=900)
        await throttle.reserve("k")
        await throttle.release("k")
        with pytest.raises(TooManyRequestsException):
            await throttle.reserve("k")


class OtpThrottledException(TooManyRequestsException):
    """A consumer subclass in the shape ``tempest-fastapi-sdk`` 1.3.3 accepted.

    Its ``__init__`` takes only ``message`` and ``retry_after_seconds``: no
    ``code=``/``details=``, so building it through ``make_error`` would raise
    ``TypeError``.
    """

    code: str = "OTP_THROTTLED"

    def __init__(
        self,
        message: str | None = None,
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        """Initialize the exception.

        Args:
            message (str | None): Override the class-level message.
            retry_after_seconds (int | None): Cooldown in seconds.
        """
        super().__init__(message, retry_after_seconds=retry_after_seconds)


class TestTheOldConsumerShapeKeepsWorking:
    """``exception=`` is called as the 1.3.3 throttle called it (common 0.4.1)."""

    async def test_both_methods_raise_the_consumer_class(self) -> None:
        throttle = _throttle(FakeRedis(), max_attempts=1)
        await throttle.hit("k")

        with pytest.raises(OtpThrottledException) as blocked:
            await throttle.raise_if_blocked(
                "k", message="wait", exception=OtpThrottledException
            )
        with pytest.raises(OtpThrottledException) as reserved:
            await throttle.reserve("k", exception=OtpThrottledException)

        assert blocked.value.message == "wait"
        assert blocked.value.code == "OTP_THROTTLED"
        assert (blocked.value.headers or {}).get("Retry-After") == "900"
        assert reserved.value.details["retry_after_seconds"] == 900

    def test_the_route_answers_429_with_retry_after(self) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from tempest_fastapi_sdk import register_exception_handlers

        throttle = AttemptThrottle(
            InMemoryThrottleBackend(), max_attempts=1, window_seconds=900
        )
        app = FastAPI()
        register_exception_handlers(app)

        @app.post("/otp")
        async def otp() -> dict[str, str]:
            await throttle.reserve("otp:u", exception=OtpThrottledException)
            return {"status": "sent"}

        with TestClient(app) as client:
            first = client.post("/otp")
            second = client.post("/otp")

        assert first.status_code == 200
        assert second.status_code == 429
        assert second.headers["Retry-After"] == "900"
        assert second.json()["code"] == "OTP_THROTTLED"
