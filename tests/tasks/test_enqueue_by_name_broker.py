"""``enqueue_by_name`` as a free function over a raw TaskIQ broker."""

from __future__ import annotations

import pytest
from taskiq import InMemoryBroker, SendTaskError

from tempest_fastapi_sdk.tasks import enqueue_by_name


async def test_sends_to_a_task_registered_on_the_raw_broker() -> None:
    broker = InMemoryBroker()

    @broker.task(task_name="math:add")
    async def add(left: int, right: int = 0) -> int:
        return left + right

    await broker.startup()
    handle = await enqueue_by_name(broker, "math:add", 2, right=3)
    result = await handle.wait_result(timeout=5)
    await broker.shutdown()

    assert result.return_value == 5


async def test_a_name_argument_of_the_task_does_not_collide() -> None:
    broker = InMemoryBroker()

    @broker.task(task_name="greet")
    async def greet(name: str, broker: str) -> str:
        return f"{name}/{broker}"

    await broker.startup()
    handle = await enqueue_by_name(broker, "greet", name="a", broker="b")
    result = await handle.wait_result(timeout=5)
    await broker.shutdown()

    assert result.return_value == "a/b"


async def test_unknown_name_raises_on_the_in_memory_broker() -> None:
    broker = InMemoryBroker()
    await broker.startup()
    with pytest.raises(SendTaskError):
        await enqueue_by_name(broker, "nope")
    await broker.shutdown()
