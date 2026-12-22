"""Tests for AlertNotifier — dedup, global ceiling, never raising."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from tempest_fastapi_sdk.alerts import (
    DEFAULT_ALERT_MAX_TRACKED_KEYS,
    AlertNotifier,
    AlertSchema,
    AlertSourceEnum,
    EmailAlertChannel,
    static_recipients,
)
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tempest_fastapi_sdk.utils.throttle import InMemoryThrottleBackend


def _alert(fingerprint: str = "fp-1", **overrides: object) -> AlertSchema:
    """Build an alert with sane defaults.

    Args:
        fingerprint (str): The deduplication key.
        **overrides (object): Fields to override.

    Returns:
        AlertSchema: The alert.
    """
    fields: dict[str, object] = {
        "source": AlertSourceEnum.API_SERVER_ERROR,
        "fingerprint": fingerprint,
        "title": "500 GET /items/{item_id}: builtins.RuntimeError",
        "summary": "boom",
    }
    fields.update(overrides)
    return AlertSchema(**fields)


def _notifier(
    mailer: FakeEmailUtils,
    *,
    emails: Sequence[str] = ("ops@example.test",),
    **kwargs: object,
) -> AlertNotifier:
    """Build a notifier over the fake mailer.

    Args:
        mailer (FakeEmailUtils): Collects the e-mails.
        emails (Sequence[str]): The recipients.
        **kwargs (object): Passed to :class:`AlertNotifier`.

    Returns:
        AlertNotifier: The notifier.
    """
    return AlertNotifier(
        EmailAlertChannel(mailer),
        static_recipients(emails),
        **kwargs,  # type: ignore[arg-type]
    )


class _BrokenBackend(InMemoryThrottleBackend):
    """A counter store that is down."""

    async def incr(self, name: str, /) -> int:
        """Fail like a Redis that went away.

        Args:
            name (str): Ignored.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("redis is down")


class _FailingChannel:
    """A channel that always raises."""

    async def send(self, alert: AlertSchema, recipients: Sequence[str], /) -> None:
        """Raise.

        Args:
            alert (AlertSchema): Ignored.
            recipients (Sequence[str]): Ignored.

        Raises:
            OSError: Always.
        """
        raise OSError("smtp refused")


class TestDeduplication:
    """One delivery per fingerprint per window."""

    async def test_repeated_fingerprint_is_delivered_once(self) -> None:
        """Ten identical failures inside the window are one e-mail."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer)

        results = [await notifier.notify(_alert()) for _ in range(10)]

        assert results == [True] + [False] * 9
        assert len(mailer.outbox) == 1
        assert mailer.outbox[0].to == ("ops@example.test",)

    async def test_distinct_fingerprints_are_each_delivered(self) -> None:
        """Two different failures are two e-mails."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer)

        await notifier.notify(_alert("a"))
        await notifier.notify(_alert("b"))

        assert len(mailer.outbox) == 2

    async def test_held_back_count_goes_out_with_the_next_delivery(self) -> None:
        """After the window, the next e-mail says how many were silenced."""
        now = [1000.0]
        backend = InMemoryThrottleBackend(clock=lambda: now[0])
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer, backend=backend, window_seconds=60)

        for _ in range(4):
            await notifier.notify(_alert())
        now[0] += 61
        delivered = await notifier.notify(_alert())

        assert delivered is True
        assert len(mailer.outbox) == 2
        assert "suppressed: 3 earlier occurrence(s)" in mailer.outbox[1].body
        assert "suppressed" not in mailer.outbox[0].body

    async def test_global_ceiling_caps_distinct_fingerprints(self) -> None:
        """An incident failing many routes cannot flood the inbox."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer, max_per_window=3)

        for index in range(10):
            await notifier.notify(_alert(f"fp-{index}"))

        assert len(mailer.outbox) == 3

    async def test_app_flood_cannot_silence_an_api_alert(self) -> None:
        """The public app endpoint has its own ceiling, not the API's."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer, max_per_window=3)

        for index in range(10):
            await notifier.notify(
                _alert(f"app-{index}", source=AlertSourceEnum.APP_ERROR)
            )
        delivered = await notifier.notify(_alert("api-500"))

        assert delivered is True
        assert len(mailer.outbox) == 4

    async def test_two_notifiers_share_a_redis_backend(self) -> None:
        """Two workers over one Redis deliver the fingerprint once."""
        fake_aioredis = pytest.importorskip("fakeredis.aioredis")
        redis = fake_aioredis.FakeRedis()
        mailer = FakeEmailUtils()
        first = _notifier(mailer, backend=redis)
        second = _notifier(mailer, backend=redis)

        await first.notify(_alert())
        await second.notify(_alert())

        assert len(mailer.outbox) == 1


class TestNeverRaises:
    """The alert is the side effect of an error, never a second one."""

    async def test_disabled_sends_nothing(self) -> None:
        """``enabled=False`` is a no-op."""
        mailer = FakeEmailUtils()

        assert await _notifier(mailer, enabled=False).notify(_alert()) is False
        assert mailer.outbox == []

    async def test_no_recipients_drops_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Nobody configured is logged, not raised."""
        mailer = FakeEmailUtils()

        with caplog.at_level("WARNING", logger="tempest_fastapi_sdk.alerts"):
            delivered = await _notifier(mailer, emails=[" ", ""]).notify(_alert())

        assert delivered is False
        assert mailer.outbox == []
        assert "no recipients configured" in caplog.text

    async def test_channel_failure_is_logged_and_swallowed(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An SMTP refusal does not escape."""
        notifier = AlertNotifier(_FailingChannel(), static_recipients(["a@b.test"]))

        with caplog.at_level("ERROR", logger="tempest_fastapi_sdk.alerts"):
            delivered = await notifier.notify(_alert())

        assert delivered is False
        assert "could not be delivered" in caplog.text
        assert "smtp refused" in caplog.text

    async def test_backend_failure_falls_back_to_memory(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Redis down still delivers, and still deduplicates."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer, backend=_BrokenBackend())

        with caplog.at_level("WARNING", logger="tempest_fastapi_sdk.alerts"):
            for _ in range(5):
                await notifier.notify(_alert())

        assert len(mailer.outbox) == 1
        assert "counting in memory" in caplog.text

    async def test_dispatch_runs_in_the_background(self) -> None:
        """``dispatch`` returns at once; ``drain`` waits for the e-mail."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer)

        notifier.dispatch(_alert())
        await notifier.drain()

        assert len(mailer.outbox) == 1

    def test_dispatch_outside_a_loop_raises(self) -> None:
        """Scheduling needs a running loop; saying so beats losing it."""
        with pytest.raises(RuntimeError):
            _notifier(FakeEmailUtils()).dispatch(_alert())

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"window_seconds": 0}, "window_seconds"),
            ({"max_per_window": 0}, "max_per_window"),
        ],
    )
    def test_invalid_limits_are_refused(
        self, kwargs: dict[str, int], message: str
    ) -> None:
        """A zero window or ceiling is a configuration error."""
        with pytest.raises(ValueError, match=message):
            _notifier(FakeEmailUtils(), **kwargs)


class TestEnvironment:
    """The deployment shows in subject and body."""

    async def test_notifier_environment_fills_a_blank_alert(self) -> None:
        """The alert without environment takes the notifier's."""
        mailer = FakeEmailUtils()

        await _notifier(mailer, environment="production").notify(_alert())

        assert mailer.outbox[0].subject.startswith("[ALERT] [production] 500 GET")
        assert "environment: production" in mailer.outbox[0].body


class TestDefaultStoreIsBounded:
    """Client-chosen fingerprints cannot grow the default store without end."""

    async def test_distinct_fingerprints_keep_a_bounded_number_of_keys(self) -> None:
        """Each fingerprint used to leave keys for 24 h, scanned on every alert.

        The app-error endpoint is public and its fingerprint carries the
        client's ``code``: 16 000 distinct codes left about 32 000 keys in
        the in-memory store, and every alert walked all of them.
        """
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer, max_per_window=5)

        for index in range(3 * DEFAULT_ALERT_MAX_TRACKED_KEYS):
            await notifier.notify(
                _alert(f"code-{index}", source=AlertSourceEnum.APP_ERROR),
            )

        assert len(mailer.outbox) == 5
        assert len(notifier._fallback._counters) <= DEFAULT_ALERT_MAX_TRACKED_KEYS

    async def test_the_source_ceiling_survives_eviction(self) -> None:
        """Evicting old fingerprints never reopens the per-source ceiling."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer, max_per_window=2)

        for index in range(2 * DEFAULT_ALERT_MAX_TRACKED_KEYS):
            await notifier.notify(
                _alert(f"code-{index}", source=AlertSourceEnum.APP_ERROR),
            )

        assert len(mailer.outbox) == 2

    async def test_counters_expire_without_scanning_every_key(self) -> None:
        """A key past its TTL is gone, and the store never outgrows its cap."""
        from tempest_fastapi_sdk.alerts._counters import BoundedMemoryCounters

        now = [0.0]
        store = BoundedMemoryCounters(max_keys=4, clock=lambda: now[0])
        for name in ("a", "b", "c", "d", "e"):
            await store.incr(name)
            await store.expire(name, 10)
        assert list(store._counters) == ["b", "c", "d", "e"]
        now[0] = 11.0
        assert await store.incr("f") == 1
        assert list(store._counters) == ["f"]
        assert await store.ttl("b") == -2
        assert await store.get("f") == "1"
        await store.delete("f")
        assert await store.ttl("f") == -2

    def test_a_tiny_cap_is_refused(self) -> None:
        with pytest.raises(ValueError, match="max_tracked_keys"):
            _notifier(FakeEmailUtils(), max_tracked_keys=1)
