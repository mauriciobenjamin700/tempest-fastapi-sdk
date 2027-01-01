"""The e-mail channel that skips an address nobody confirmed (#1332)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from tempest_fastapi_sdk.auth import UserMailer
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.notifications import (
    NotificationMessage,
    UserEmailNotificationChannel,
)
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tempest_fastapi_sdk.utils.datetime import utcnow


class _UecUser(BaseUserModel):
    __tablename__ = "uec_test_users"


@pytest.mark.parametrize(
    ("user", "verified_only", "expected", "sent"),
    [
        (None, True, ("skipped", "NO_ADDRESS"), 0),
        ({}, True, ("skipped", "EMAIL_UNVERIFIED"), 0),
        ({}, False, ("delivered", None), 1),
        ({"email_verified_at": utcnow()}, True, ("delivered", None), 1),
    ],
)
async def test_the_rule_reaches_the_channel(
    user: dict[str, Any] | None,
    verified_only: bool,
    expected: tuple[str, str | None],
    sent: int,
) -> None:
    """Each skip says its own reason, and only an allowed address is mailed."""
    row = None if user is None else _UecUser(email="ana@example.com", **user)

    async def user_of(_user_id: Any) -> BaseUserModel | None:
        return row

    mail = FakeEmailUtils()
    channel = UserEmailNotificationChannel(
        UserMailer(mail, verified_only=verified_only),
        user_of,
        base_url="https://app.test",
    )
    (result,) = await channel.deliver(
        NotificationMessage(
            id=uuid4(),
            user_id=uuid4(),
            kind="order",
            title="Pedido",
            message="Saiu para entrega.",
            url="/orders/1",
        )
    )
    assert (result.outcome, result.error_code) == expected
    assert len(mail.outbox) == sent
    if sent:
        assert mail.outbox[0].body.endswith("https://app.test/orders/1\n")
