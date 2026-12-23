"""The channel of a Redis message is read from ``raw_message["channel"]`` (#1141).

FastStream's Redis ``StreamMessage`` has no ``queue``/``channel``/``topic``
attribute and its ``raw_message`` is a ``dict``, so every consume used to be
reported as ``"unknown"``. Every test goes through ``TestRedisBroker``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from faststream.redis import ListSub, RedisBroker, StreamSub, TestRedisBroker
from pydantic import JsonValue

from tempest_fastapi_sdk.queue import QueueMetrics
from tempest_fastapi_sdk.queue.reliability import make_dead_letter_middleware
from tempest_fastapi_sdk.tasks import DeadLetter

CHANNEL: str = "tip_generation"


class _Sink:
    """Keeps every metric record in memory."""

    def __init__(self) -> None:
        """Start empty."""
        self.records: list[tuple[str, dict[str, str]]] = []

    def record(
        self,
        key: str,
        duration_ms: float,
        /,
        *,
        outcome: str = "ok",
        labels: Mapping[str, str] | None = None,
        exemplar: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Keep the record.

        Args:
            key (str): Metric key.
            duration_ms (float): Value.
            outcome (str): Outcome of the run.
            labels (Mapping[str, str] | None): Labels.
            exemplar (Mapping[str, JsonValue] | None): Ignored.
        """
        self.records.append((key, dict(labels or {})))


def _subscriber_kwargs(kind: str) -> dict[str, Any]:
    """Return the subscriber arguments of one Redis transport.

    Args:
        kind (str): ``"channel"``, ``"list"`` or ``"stream"``.

    Returns:
        dict[str, Any]: The keyword arguments of ``subscriber`` and ``publish``.
    """
    if kind == "channel":
        return {"channel": CHANNEL}
    if kind == "list":
        return {"list": ListSub(CHANNEL)}
    return {"stream": StreamSub(CHANNEL)}


@pytest.mark.parametrize("kind", ["channel", "list", "stream"])
async def test_metrics_name_the_redis_channel(kind: str) -> None:
    """``queue.<channel>`` and ``queue.lag_ms`` carry the channel."""
    sink = _Sink()
    metrics = QueueMetrics(sink=sink, prometheus=False, measure_lag=True)
    broker = RedisBroker(middlewares=[metrics.middleware()])

    @broker.subscriber(**_subscriber_kwargs(kind))
    async def handle(message: dict[str, int]) -> None:
        """Consume.

        Args:
            message (dict[str, int]): The payload.
        """

    async with TestRedisBroker(broker) as test_broker:
        await test_broker.publish(
            {"a": 1},
            headers={"x-published-at": "1.0"},
            **{kind: CHANNEL},
        )

    assert ("queue.lag_ms", {"channel": CHANNEL}) in sink.records
    assert [name for name, _ in sink.records if name != "queue.lag_ms"] == [
        f"queue.{CHANNEL}"
    ]


async def test_dead_letter_names_the_redis_channel() -> None:
    """The dead letter's ``task_name`` is the channel."""
    letters: list[DeadLetter] = []

    async def sink(dead_letter: DeadLetter, /) -> None:
        """Keep the dead letter.

        Args:
            dead_letter (DeadLetter): The failure.
        """
        letters.append(dead_letter)

    broker = RedisBroker(
        middlewares=[make_dead_letter_middleware(sink, max_attempts=1)]
    )

    @broker.subscriber(CHANNEL)
    async def handle(message: dict[str, int]) -> None:
        """Fail.

        Args:
            message (dict[str, int]): The payload.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("boom")

    async with TestRedisBroker(broker) as test_broker:
        with pytest.raises(RuntimeError):
            await test_broker.publish({"a": 1}, CHANNEL)

    assert [letter.task_name for letter in letters] == [CHANNEL]
