"""Runs the handler ``docs/recipes/revenuecat`` tells consumers to copy.

The ``# src/billing.py`` block of each locale is executed as written, in a
subprocess (both locales declare the same tables), over SQLite, behind the
SDK's real webhook route and ``WebhookInbox``. Each scenario is one the
first version of the handler got wrong: a sandbox purchase granted
production state, a ``TRANSFER`` left the source account active for good,
an older event delivered late undid a refund or an expiration, and a
``NO_CHANGE`` event wiped an active row.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

DOCS: Path = Path(__file__).resolve().parents[4] / "docs" / "recipes"

DRIVER: str = textwrap.dedent(
    """
    import asyncio
    import json
    import sys

    import httpx

    namespace: dict = {"__name__": "billing"}
    exec(compile(sys.argv[1], "billing.py", "exec"), namespace)
    app = namespace["app"]
    db = namespace["db"]
    inbox = namespace["inbox"]
    apply_event = namespace["apply_event"]
    model = namespace["SubscriptionModel"]
    base = namespace["BaseModel"]

    T0 = 1_900_000_000_000
    counter = iter(range(1, 1000))


    def event(kind, user=None, at=0, **extra):
        body = {
            "id": f"evt-{next(counter)}",
            "type": kind,
            "event_timestamp_ms": T0 + at,
            "environment": "PRODUCTION",
            "product_id": "pro_monthly",
            "period_type": "NORMAL",
            "expiration_at_ms": T0 + 86_400_000,
            **extra,
        }
        if user is not None:
            body["app_user_id"] = user
        return {"api_version": "1.0", "event": body}


    async def main():
        await db.connect()
        async with db.engine.begin() as conn:
            await conn.run_sync(base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url="http://t")
        async with client:

            async def deliver(*bodies):
                for body in bodies:
                    response = await client.post(
                        "/webhooks/revenuecat",
                        json=body,
                        headers={"Authorization": "recipe-secret"},
                    )
                    assert response.status_code == 200, response.text

            async def drain():
                await inbox.drain_once(apply_event)

            await deliver(event("INITIAL_PURCHASE", "user-sbx", environment="SANDBOX"))
            await drain()
            await deliver(event("INITIAL_PURCHASE", "user-a", at=1000))
            await drain()
            await deliver(
                event(
                    "TRANSFER",
                    at=2000,
                    transferred_from=["user-a"],
                    transferred_to=["user-b"],
                )
            )
            await drain()
            await deliver(event("RENEWAL", "user-b", at=3000))
            await drain()
            await deliver(event("EXPIRATION", "user-b", at=4000))
            await drain()
            await deliver(
                event(
                    "CANCELLATION",
                    "user-c",
                    at=2000,
                    cancel_reason="CUSTOMER_SUPPORT",
                )
            )
            await drain()
            await deliver(event("RENEWAL", "user-c", at=1000))
            await drain()
            await deliver(
                event("EXPIRATION", "user-e", at=2000),
                event("RENEWAL", "user-e", at=1000),
            )
            await drain()
            await deliver(event("INITIAL_PURCHASE", "user-d", at=1000))
            await drain()
            await deliver(event("EXPERIMENT_ENROLLMENT", "user-d", at=2000))
            await drain()
        from sqlalchemy import select

        async with db.get_session_context() as session:
            rows = (await session.execute(select(model))).scalars().all()
            print(json.dumps({r.app_user_id: [r.status, r.product_id] for r in rows}))
        await db.disconnect()


    asyncio.run(main())
    """
)


def _billing_block(page: str) -> str:
    text = (DOCS / page).read_text(encoding="utf-8")
    match = re.search(r"```python\n(# src/billing\.py\n.*?)```", text, re.S)
    assert match is not None, f"{page} has no src/billing.py block"
    return match.group(1)


@pytest.mark.parametrize("page", ["revenuecat.md", "revenuecat.en.md"])
def test_the_recipe_handler_keeps_the_right_state(page: str, tmp_path: Path) -> None:
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path / 'billing.db'}",
        "REVENUECAT_WEBHOOK_SECRET": "recipe-secret",
    }
    completed = subprocess.run(
        [sys.executable, "-c", DRIVER, _billing_block(page)],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    rows: dict[str, Any] = json.loads(completed.stdout.strip().splitlines()[-1])
    assert "user-sbx" not in rows
    assert rows["user-a"][0] == "transferred"
    assert rows["user-b"][0] == "expired"
    assert rows["user-c"][0] == "refunded"
    assert rows["user-e"][0] == "expired"
    assert rows["user-d"] == ["active", "pro_monthly"]
