"""``subscription_state`` through the SDK's paths, on what the client reads (#1194).

Every rule is tested in ``tempest-integrations``. These cases cover the
reconciliation the recipe shows: ``FakeRevenueCatClient.get_subscriber`` in,
one ``SubscriptionState`` out.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tempest_fastapi_sdk.integrations.subscriptions.revenuecat import (
    SubscriptionState,
    subscription_state,
)
from tempest_fastapi_sdk.testing.fakes import FakeRevenueCatClient

NOW: datetime = datetime(2026, 12, 25, tzinfo=UTC)
LATER: datetime = NOW + timedelta(days=10)
EARLIER: datetime = NOW - timedelta(days=10)


async def _state(
    entitlement: dict[str, Any] | None, subscription: dict[str, Any] | None = None
) -> SubscriptionState:
    """Read a customer with at most one entitlement and reduce it at ``NOW``.

    Args:
        entitlement (dict[str, Any] | None): The ``pro`` entitlement.
        subscription (dict[str, Any] | None): The subscription behind it.

    Returns:
        SubscriptionState: The state.
    """
    client = FakeRevenueCatClient()
    client.set_subscriber(
        "user-1",
        {
            "entitlements": {}
            if entitlement is None
            else {"pro": {"product_identifier": "monthly", **entitlement}},
            "subscriptions": {} if subscription is None else {"monthly": subscription},
        },
    )
    return subscription_state(await client.get_subscriber("user-1"), NOW)


async def test_no_entitlement() -> None:
    assert await _state(None) == SubscriptionState(is_active=False)


async def test_expired() -> None:
    state = await _state({"expires_date": EARLIER.isoformat()})
    assert (state.is_active, state.entitlement_id) == (False, "pro")


async def test_lifetime() -> None:
    state = await _state({"expires_date": None})
    assert (state.is_active, state.is_lifetime, state.will_renew) == (True, True, False)


async def test_cancelled_keeps_access_until_the_end() -> None:
    state = await _state(
        {"expires_date": LATER.isoformat()},
        {"unsubscribe_detected_at": EARLIER.isoformat(), "is_sandbox": True},
    )
    assert (state.is_active, state.will_renew, state.is_sandbox) == (True, False, True)


async def test_grace_period_extends_access() -> None:
    state = await _state(
        {"expires_date": EARLIER.isoformat()},
        {
            "billing_issues_detected_at": EARLIER.isoformat(),
            "grace_period_expires_date": LATER.isoformat(),
        },
    )
    assert (state.is_active, state.in_grace_period) == (True, True)
    assert state.expires_at == LATER


async def test_a_missing_subscription_does_not_raise() -> None:
    state = await _state({"expires_date": LATER.isoformat()})
    assert (state.is_active, state.will_renew, state.is_sandbox) == (True, None, None)


async def test_a_naive_instant_is_refused() -> None:
    client = FakeRevenueCatClient()
    client.set_subscriber("user-1", {"entitlements": {}})
    info = await client.get_subscriber("user-1")
    with pytest.raises(ValueError, match="timezone"):
        subscription_state(info, datetime(2026, 12, 25))
