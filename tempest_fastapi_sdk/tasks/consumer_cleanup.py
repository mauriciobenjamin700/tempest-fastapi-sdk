"""Remove dead consumers from the Redis Streams group of a task queue.

``taskiq_redis.RedisStreamBroker`` names each worker process with a new
UUID unless ``consumer_name`` is given, and Redis only drops a consumer
on ``XGROUP DELCONSUMER``, so the group grows with every restart.
:class:`StaleConsumerCleaner` removes the consumers that have nothing
pending and have been idle for longer than a threshold.

A consumer with pending messages is never removed: ``DELCONSUMER``
discards its pending entries, and no ``XAUTOCLAIM`` finds them again.
The check and the removal run in one Lua script, so no message can be
delivered to the consumer between the two. Removing a consumer that turns
out to be alive loses nothing: its next ``XREADGROUP`` creates it again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from taskiq_redis import RedisStreamBroker

logger = logging.getLogger("tempest_fastapi_sdk.tasks.consumer_cleanup")

DEFAULT_STALE_CONSUMER_IDLE: Final[timedelta] = timedelta(hours=1)
"""Idle time after which a consumer with nothing pending is removed."""

DEFAULT_CONSUMER_CLEANUP_INTERVAL: Final[timedelta] = timedelta(minutes=10)
"""Time between two cleanup rounds in a running worker."""

_REMOVE_STALE_LUA: Final[str] = """
local removed = 0
for _, fields in ipairs(redis.call("XINFO", "CONSUMERS", KEYS[1], ARGV[1])) do
    local consumer = {}
    for index = 1, #fields, 2 do
        consumer[fields[index]] = fields[index + 1]
    end
    if consumer["pending"] == 0
        and consumer["idle"] > tonumber(ARGV[2])
        and consumer["name"] ~= ARGV[3]
    then
        redis.call("XGROUP", "DELCONSUMER", KEYS[1], ARGV[1], consumer["name"])
        removed = removed + 1
    end
end
return removed
"""


class StaleConsumerCleaner:
    """Remove a stream broker's idle, empty-handed consumers on a timer.

    :meth:`~tempest_fastapi_sdk.tasks.TaskQueue.redis` installs one on the
    worker's startup and shutdown; it is not part of the public surface of
    the queue.

    Attributes:
        broker (RedisStreamBroker): The broker whose groups are cleaned.
        idle (timedelta): Idle time a consumer must exceed to be removed.
        interval (timedelta): Time between two rounds.
    """

    def __init__(
        self,
        broker: RedisStreamBroker,
        *,
        idle: timedelta = DEFAULT_STALE_CONSUMER_IDLE,
        interval: timedelta = DEFAULT_CONSUMER_CLEANUP_INTERVAL,
    ) -> None:
        """Bind the cleaner to ``broker``.

        Args:
            broker (RedisStreamBroker): The stream broker.
            idle (timedelta): Idle time a consumer must exceed.
            interval (timedelta): Time between two rounds; capped at
                ``idle``.

        Raises:
            ValueError: When ``idle`` or ``interval`` is not positive.
        """
        if idle <= timedelta() or interval <= timedelta():
            raise ValueError("consumer cleanup idle and interval must be positive")
        self.broker: RedisStreamBroker = broker
        self.idle: timedelta = idle
        self.interval: timedelta = min(interval, idle)
        self._task: asyncio.Task[None] | None = None

    async def clean(self) -> int:
        """Run one round over ``queue_name`` and every additional stream.

        A stream or group that does not exist yet is skipped; any other
        Redis error is logged and the remaining streams are still cleaned.

        Returns:
            int: Consumers removed.
        """
        from redis.asyncio import Redis
        from redis.exceptions import ResponseError

        removed = 0
        streams = [self.broker.queue_name, *self.broker.additional_streams]
        idle_ms = int(self.idle.total_seconds() * 1000)
        async with Redis(connection_pool=self.broker.connection_pool) as conn:
            for stream in streams:
                try:
                    removed += int(
                        await conn.eval(
                            _REMOVE_STALE_LUA,
                            1,
                            stream,
                            self.broker.consumer_group_name,
                            str(idle_ms),
                            self.broker.consumer_name,
                        )
                    )
                except ResponseError as exc:
                    if "NOGROUP" in str(exc) or "no such key" in str(exc):
                        continue
                    logger.warning(
                        "Stale consumer cleanup failed on stream %r.",
                        stream,
                        exc_info=True,
                    )
        if removed:
            logger.info("Removed %d stale stream consumer(s).", removed)
        return removed

    def start(self) -> None:
        """Start cleaning now and then every ``interval``; idempotent."""
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        """Stop the loop and wait for it to end; idempotent."""
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _loop(self) -> None:
        """Clean, sleep, repeat, until cancelled."""
        while True:
            try:
                await self.clean()
            except Exception:
                logger.warning("Stale consumer cleanup failed.", exc_info=True)
            await asyncio.sleep(self.interval.total_seconds())


__all__: list[str] = [
    "DEFAULT_CONSUMER_CLEANUP_INTERVAL",
    "DEFAULT_STALE_CONSUMER_IDLE",
    "StaleConsumerCleaner",
]
