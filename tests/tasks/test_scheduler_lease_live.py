"""One schedule for two replicas, across an outage of a real Redis.

``test_scheduler_resilience.py`` scripts the failures of the lease. Here the
server really goes away, in the two ways a client can tell apart: stopped, it
refuses the connection; paused, it accepts it and never answers.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from collections.abc import Iterator

import pytest
from redis.asyncio import Redis

from tempest_fastapi_sdk.tasks import TaskQueue
from tests.tasks.test_enqueue_by_name_live import free_port
from tests.tasks.test_scheduler_lease import wait_until

pytestmark = pytest.mark.docker

CONTAINER: str = "tempest-sdk-test-scheduler-lease"
"""Name of the Redis container this module starts and removes."""

TTL_SECONDS: float = 3.0
"""Lease duration; the replicas ask for it at a third of this."""

STREAM: str = "ticks"
"""Where the scheduled task is sent. No worker reads it."""


def _docker(*arguments: str) -> subprocess.CompletedProcess[str]:
    """Run one docker command.

    Args:
        *arguments (str): What follows ``docker``.

    Returns:
        subprocess.CompletedProcess[str]: The finished command.
    """
    return subprocess.run(["docker", *arguments], capture_output=True, text=True)


def _answers() -> bool:
    """Return whether the server answers a ``PING`` from inside.

    Returns:
        bool: ``True`` once it is up.
    """
    return _docker("exec", CONTAINER, "redis-cli", "ping").stdout.strip() == "PONG"


@pytest.fixture
def redis_url() -> Iterator[str]:
    """Run a Redis on a port that survives its restart.

    Yields:
        str: Its URL.
    """
    if shutil.which("docker") is None:
        pytest.skip("docker not installed")
    if _docker("info").returncode != 0:
        pytest.skip("docker daemon not reachable")
    port = free_port()
    _docker("rm", "-f", CONTAINER)
    publish = f"127.0.0.1:{port}:6379"
    started = _docker("run", "-d", "--name", CONTAINER, "-p", publish, "redis:7-alpine")
    try:
        assert started.returncode == 0, started.stderr
        assert asyncio.run(wait_until(_answers, timeout=30, interval=0.2))
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        _docker("rm", "-f", CONTAINER)


def _loops() -> int:
    """Return how many scheduler loops run in this process.

    Returns:
        int: Pending tasks with the scheduler loop's name.
    """
    return sum(
        task.get_name() == "tempest-fastapi-sdk.tasks.scheduler" and not task.done()
        for task in asyncio.all_tasks()
    )


def _replica(url: str) -> TaskQueue:
    """Build one replica of a service with a task due every second.

    Args:
        url (str): The Redis URL.

    Returns:
        TaskQueue: The replica, not yet connected.
    """
    queue = TaskQueue.redis(url, queue_name=STREAM, results=False)

    @queue.interval(seconds=1, name="tick")
    async def tick() -> None:
        """Never runs here: this case starts no worker."""

    return queue


async def _sent(url: str) -> int:
    """Return how many ticks reached the stream.

    Args:
        url (str): The Redis URL.

    Returns:
        int: The length of the stream.
    """
    async with Redis.from_url(url) as client:
        return int(await client.xlen(STREAM))


@pytest.mark.parametrize(("down", "up"), [("stop", "start"), ("pause", "unpause")])
async def test_one_replica_schedules_again_after_the_outage(
    redis_url: str, down: str, up: str
) -> None:
    """Nobody schedules without the lease, and one replica does once it is back."""
    first, second = _replica(redis_url), _replica(redis_url)
    async with (
        first.lifespan(scheduler=True, lease_ttl_seconds=TTL_SECONDS),
        second.lifespan(scheduler=True, lease_ttl_seconds=TTL_SECONDS),
    ):
        assert await wait_until(lambda: _loops() == 1)
        assert (await asyncio.to_thread(_docker, down, CONTAINER)).returncode == 0
        try:
            assert await wait_until(lambda: _loops() == 0, timeout=TTL_SECONDS)
            await asyncio.sleep(TTL_SECONDS)
            assert _loops() == 0
        finally:
            await asyncio.to_thread(_docker, up, CONTAINER)

        assert await wait_until(lambda: _loops() == 1, timeout=20)
        before = await _sent(redis_url)
        await asyncio.sleep(3)
        assert _loops() == 1
        assert await _sent(redis_url) > before
