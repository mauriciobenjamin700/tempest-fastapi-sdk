"""Three routing keys through one ``topic`` binding are one series, on a real broker.

``tests/queue/test_rabbit_channel.py`` pins the label under ``TestRabbitBroker``.
This module sends the same three keys through a real RabbitMQ, so the
``raw_message`` is the ``aio_pika.IncomingMessage`` the broker delivered and
the subscriber is the one FastStream put in the context (#1182). Runs on
``make test-docker``.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from collections.abc import Iterator, Mapping
from uuid import uuid4

import pytest
from faststream.rabbit import ExchangeType, RabbitBroker, RabbitExchange, RabbitQueue
from prometheus_client import CollectorRegistry
from pydantic import JsonValue

from tempest_fastapi_sdk.queue import QueueMetrics

pytestmark = pytest.mark.docker

IMAGE: str = "rabbitmq:4-alpine"
"""The broker under test."""

PORT: int = 56733
"""Host port the container's AMQP listener is published on."""

READY_LINE: str = "Server startup complete"
"""What the broker logs once it accepts connections."""

DEADLINE_SECONDS: float = 10.0
"""Upper bound on waiting for the deliveries; bounds the failure, not the pass."""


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


@pytest.fixture(scope="module")
def amqp_url() -> Iterator[str]:
    """Start a RabbitMQ container and yield its AMQP URL.

    Waits for :data:`READY_LINE`.

    Yields:
        str: The URL of the broker, on ``127.0.0.1``.
    """
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    name = f"tempest-queue-channel-{PORT}"
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    started = subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-p", f"{PORT}:5672", IMAGE],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"could not start {IMAGE}: {started.stderr.strip()}")
    try:
        for _ in range(90):
            logs = subprocess.run(
                ["docker", "logs", name],
                capture_output=True,
                text=True,
            )
            if READY_LINE in logs.stdout + logs.stderr:
                break
            time.sleep(1)
        else:
            pytest.skip(f"{IMAGE} never became ready")
        yield f"amqp://guest:guest@127.0.0.1:{PORT}/"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


async def test_three_routing_keys_are_one_series(amqp_url: str) -> None:
    """Keys ``orders.created.{0,1,2}`` through one binding are one series."""
    suffix = uuid4().hex[:8]
    queue_name = f"orders-created-{suffix}"
    exchange = RabbitExchange(
        f"orders-{suffix}", type=ExchangeType.TOPIC, auto_delete=True
    )
    queue = RabbitQueue(queue_name, routing_key="orders.created.*", auto_delete=True)
    sink = _Sink()
    registry = CollectorRegistry()
    metrics = QueueMetrics(sink=sink, registry=registry)
    broker = RabbitBroker(amqp_url, middlewares=[metrics.middleware()])
    received: list[int] = []
    done = asyncio.Event()

    @broker.subscriber(queue, exchange)
    async def handle(message: dict[str, int]) -> None:
        """Count the delivery.

        Args:
            message (dict[str, int]): The payload.
        """
        received.append(message["n"])
        if len(received) == 3:
            done.set()

    async with broker:
        await broker.start()
        for n in range(3):
            await broker.publish(
                {"n": n}, routing_key=f"orders.created.{n}", exchange=exchange
            )
        await asyncio.wait_for(done.wait(), DEADLINE_SECONDS)

    assert sorted(received) == [0, 1, 2]
    assert [name for name, _ in sink.records] == [f"queue.{queue_name}"] * 3
    channels = {
        sample.labels["channel"]
        for family in registry.collect()
        for sample in family.samples
        if "channel" in sample.labels
    }
    assert channels == {queue_name}
