"""Tests for the alert of a dependency that went down, or came back.

The end-to-end case goes through a real ``DependencyMonitor``, because the
message is built from what it hands to a callback and that is the path a
service gets.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    AlertSourceEnum,
    EmailAlertChannel,
    dependency_alert,
    make_dependency_alert,
    static_recipients,
)
from tempest_fastapi_sdk.core import DependencyChange, DependencyMonitor
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils

NOTICED_AT: datetime = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)


def _went_down(*, minutes: int = 0) -> DependencyChange:
    """Build the change of a database that stopped answering.

    Args:
        minutes (int): How long after :data:`NOTICED_AT`.

    Returns:
        DependencyChange: The change.
    """
    return DependencyChange(
        name="database",
        is_up=False,
        reason="the check raised ConnectionRefusedError",
        occurred_at=NOTICED_AT + timedelta(minutes=minutes),
        down_for_s=None,
    )


def _came_back(*, minutes: int = 2) -> DependencyChange:
    """Build the change of a database that answers again.

    Args:
        minutes (int): How long after :data:`NOTICED_AT`.

    Returns:
        DependencyChange: The change.
    """
    return DependencyChange(
        name="database",
        is_up=True,
        reason=None,
        occurred_at=NOTICED_AT + timedelta(minutes=minutes),
        down_for_s=120.4,
    )


def _notifier(mailer: FakeEmailUtils) -> AlertNotifier:
    """Build a notifier that e-mails one address, with the default window.

    Args:
        mailer (FakeEmailUtils): Collects the messages.

    Returns:
        AlertNotifier: The notifier.
    """
    return AlertNotifier(
        EmailAlertChannel(mailer),
        static_recipients(["ops@example.test"]),
    )


class TestAlert:
    def test_it_names_the_dependency_and_how_it_failed(self) -> None:
        alert = dependency_alert(_went_down())
        assert alert.title == "Dependency database is down"
        assert alert.summary == "the check raised ConnectionRefusedError"
        assert alert.details == {"dependency": "database", "state": "down"}
        assert alert.occurred_at == NOTICED_AT

    def test_it_says_how_long_the_outage_was(self) -> None:
        alert = dependency_alert(_came_back())
        assert alert.title == "Dependency database is back"
        assert alert.summary == "It was down for 120.4s."
        assert alert.details == {"dependency": "database", "state": "up"}

    @pytest.mark.parametrize(
        ("given", "expected"),
        [
            (None, AlertSourceEnum.API_SERVER_ERROR),
            (AlertSourceEnum.TASK_FAILURE, AlertSourceEnum.TASK_FAILURE),
        ],
    )
    def test_the_source_follows_the_process(
        self,
        given: AlertSourceEnum | None,
        expected: AlertSourceEnum,
    ) -> None:
        alert = (
            dependency_alert(_went_down())
            if given is None
            else dependency_alert(_went_down(), source=given)
        )
        assert AlertSourceEnum(alert.source) is expected


class TestDelivery:
    async def test_a_second_outage_inside_the_window_is_not_held_back(self) -> None:
        """The window is for a failure that repeats, and each change is one.

        Held back, the last message about a database that went down, came back
        and went down for good would say that it is back.
        """
        mailer = FakeEmailUtils()
        alert = make_dependency_alert(_notifier(mailer))
        for change in (_went_down(), _came_back(minutes=2), _went_down(minutes=4)):
            await alert(change)
        assert [message.subject for message in mailer.outbox] == [
            "[ALERT] Dependency database is down",
            "[ALERT] Dependency database is back",
            "[ALERT] Dependency database is down",
        ]

    async def test_the_same_change_is_delivered_once(self) -> None:
        mailer = FakeEmailUtils()
        alert = make_dependency_alert(_notifier(mailer))
        assert await alert(_went_down()) is True
        assert await alert(_went_down()) is False
        assert len(mailer.outbox) == 1

    async def test_the_ceiling_still_holds(self) -> None:
        """A dependency that flaps all night does not fill the inbox."""
        mailer = FakeEmailUtils()
        alert = make_dependency_alert(_notifier(mailer))
        for minute in range(50):
            await alert(_went_down(minutes=minute))
        assert len(mailer.outbox) == 20

    async def test_a_monitor_e_mails_the_outage_and_its_end(self) -> None:
        mailer = FakeEmailUtils()
        healthy = False

        async def database() -> bool:
            if not healthy:
                raise ConnectionError(
                    "postgresql://billing:hunter2@db.internal/billing"
                )
            return True

        alert = make_dependency_alert(_notifier(mailer))
        async with DependencyMonitor(
            {"database": database},
            interval_s=0.01,
            on_down=alert,
            on_up=alert,
        ):
            async with asyncio.timeout(10):
                while len(mailer.outbox) < 1:
                    await asyncio.sleep(0.002)
                healthy = True
                while len(mailer.outbox) < 2:
                    await asyncio.sleep(0.002)
        assert [message.subject for message in mailer.outbox] == [
            "[ALERT] Dependency database is down",
            "[ALERT] Dependency database is back",
        ]
        assert "the check raised ConnectionError" in mailer.outbox[0].body
        assert "hunter2" not in repr(mailer.outbox)
