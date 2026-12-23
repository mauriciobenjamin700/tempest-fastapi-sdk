"""Consumer cleanup and worker metrics against a real Redis and worker.

Both claims are about processes: consumers accumulate because each
``taskiq worker`` process joins the group under a new name, and the last
measurement has to survive the ``SIGTERM`` that stops the worker.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from redis.asyncio import Redis
from taskiq_redis import RedisStreamBroker

from tempest_fastapi_sdk.tasks import enqueue_by_name
from tempest_fastapi_sdk.tasks.consumer_cleanup import StaleConsumerCleaner
from tests.tasks.test_enqueue_by_name_live import free_port

pytestmark = pytest.mark.docker

CONTAINER: str = "tempest-worker-lifecycle-redis"
"""Name of the Redis container this module starts and removes."""

WORKER_MODULE: str = """
import os
from datetime import timedelta
from pathlib import Path

from redis.asyncio import Redis

from tempest_fastapi_sdk.metrics import RedisLatencyStore
from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue

url = os.environ["PROBE_REDIS_URL"]
client = Redis.from_url(url)


async def closed(*args: object) -> None:
    raise ConnectionError("the resource is disconnected")


class Resource:
    async def connect(self) -> None:
        await client.ping()

    async def disconnect(self) -> None:
        await client.aclose()
        client.eval = closed


tq = TaskQueue.redis(url, stale_consumer_idle=timedelta(seconds=1))
store = RedisLatencyStore(client, flush_interval_s=3600)
tq.enable_metrics(
    TaskMetrics(sink=store, prometheus=False), resources=[Resource()], manage_sink=True
)


@tq.task(name="probe:work")
async def work() -> None:
    with Path(os.environ["PROBE_LOG"]).open("a", encoding="utf-8") as handle:
        handle.write("done\\n")


broker = tq.broker
"""


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    """Start Redis in a container and yield its URL.

    Yields:
        str: ``redis://127.0.0.1:<port>/0``.
    """
    if shutil.which("docker") is None:
        pytest.skip("docker not installed")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    port = free_port()
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            CONTAINER,
            "-p",
            f"127.0.0.1:{port}:6379",
            "redis:7-alpine",
        ],
        check=True,
        capture_output=True,
    )
    try:
        for _ in range(60):
            ping = subprocess.run(
                ["docker", "exec", CONTAINER, "redis-cli", "ping"],
                capture_output=True,
                text=True,
            )
            if ping.stdout.strip() == "PONG":
                break
            time.sleep(0.5)
        else:
            pytest.fail("redis never answered PONG")
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)


async def consumer_names(redis: Redis, stream: str, group: str) -> set[str]:
    """Return the consumers of a group.

    Args:
        redis (Redis): The client.
        stream (str): The stream.
        group (str): The group.

    Returns:
        set[str]: Their names.
    """
    return {
        item["name"].decode() for item in await redis.xinfo_consumers(stream, group)
    }


async def test_removes_only_idle_consumers_without_pending(redis_url: str) -> None:
    redis: Redis = Redis.from_url(redis_url)
    broker = RedisStreamBroker(
        redis_url,
        queue_name="clean:main",
        consumer_group_name="g",
        additional_streams={"clean:extra": ">"},
    )
    await broker.startup()
    for stream in ("clean:main", "clean:extra"):
        for name in ("dead", "busy", "alive"):
            await redis.xgroup_createconsumer(stream, "g", name)
        await redis.xadd(stream, {b"data": b"x"})
        await redis.xreadgroup("g", "busy", {stream: ">"}, count=1)
    await asyncio.sleep(1.5)
    for stream in ("clean:main", "clean:extra"):
        await redis.xreadgroup("g", "alive", {stream: ">"}, count=1)

    removed = await StaleConsumerCleaner(broker, idle=timedelta(seconds=1)).clean()

    assert removed == 2
    for stream in ("clean:main", "clean:extra"):
        assert await consumer_names(redis, stream, "g") == {"busy", "alive"}
        pending = await redis.xpending(stream, "g")
        assert pending["pending"] == 1
    await broker.shutdown()
    await redis.aclose()


async def test_a_missing_group_is_not_an_error(redis_url: str) -> None:
    broker = RedisStreamBroker(redis_url, queue_name="clean:never-declared")

    assert await StaleConsumerCleaner(broker).clean() == 0


async def test_restarts_do_not_accumulate_and_sigterm_keeps_the_measure(
    redis_url: str,
    tmp_path: Path,
) -> None:
    (tmp_path / "probe_worker.py").write_text(textwrap.dedent(WORKER_MODULE))
    log = tmp_path / "done.log"
    env = {
        **os.environ,
        "PROBE_REDIS_URL": redis_url,
        "PROBE_LOG": str(log),
        "PYTHONPATH": str(tmp_path),
    }
    redis: Redis = Redis.from_url(redis_url)
    sender = RedisStreamBroker(redis_url)
    await sender.startup()
    taskiq = Path(sys.executable).with_name("taskiq")
    counts: list[int] = []
    for round_number in range(1, 4):
        with (tmp_path / f"worker{round_number}.log").open("w") as sink:
            worker = subprocess.Popen(
                [str(taskiq), "worker", "probe_worker:broker", "--workers", "1"],
                cwd=tmp_path,
                env=env,
                stdout=sink,
                stderr=subprocess.STDOUT,
            )
        try:
            await asyncio.sleep(5)
            await enqueue_by_name(sender, "probe:work")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if log.exists() and log.read_text().count("done") >= round_number:
                    break
                await asyncio.sleep(0.1)
            await asyncio.sleep(0.5)
            counts.append(len(await consumer_names(redis, "taskiq", "taskiq")))
        finally:
            worker.send_signal(signal.SIGTERM)
            worker.wait(timeout=30)

    measured = [key async for key in redis.scan_iter("latency:w:tasks.probe:work:*")]
    total = sum([int(await redis.hget(key, "count")) for key in measured])
    assert counts == [1, 1, 1]
    assert total == 3
    await sender.shutdown()
    await redis.aclose()
