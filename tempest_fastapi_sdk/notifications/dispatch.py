"""How a notification leaves the sender: a task of this process, or a broker.

The default needs nothing else running. A service that already has a broker,
or that cannot lose a notification when the process dies, swaps the
dispatcher and keeps the same ``notify`` calls.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Final, Protocol

from tempest_fastapi_sdk.api.redaction import redact_database_errors
from tempest_fastapi_sdk.notifications.schemas import NotificationJobSchema

if TYPE_CHECKING:
    from pydantic import JsonValue

    from tempest_fastapi_sdk.notifications.processor import NotificationProcessor

logger = logging.getLogger("tempest_fastapi_sdk.notifications")

DEFAULT_MAX_CONCURRENCY: Final[int] = 10
"""Notifications delivered at once by one process.

Each takes at least one database connection, so a burst without a ceiling
would empty the pool the requests also use."""

DEFAULT_QUEUE_CHANNEL: Final[str] = "notifications"
"""Queue the broker dispatcher publishes to."""


class NotificationDispatcher(Protocol):
    """Hands a job to whoever will process it."""

    def dispatch(self, job: NotificationJobSchema, /) -> Awaitable[None]:
        """Accept one job for delivery.

        Args:
            job (NotificationJobSchema): The job.

        Returns:
            Awaitable[None]: Completes when the job is accepted, not when it
            is delivered.
        """
        ...


class InProcessNotificationDispatcher:
    """Process each job in a background task of this process.

    A job that was not finished when the process dies is lost. Call
    :meth:`drain` on shutdown so a normal deploy does not lose any.
    """

    def __init__(
        self,
        processor: NotificationProcessor,
        *,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    ) -> None:
        """Initialize the dispatcher.

        Args:
            processor (NotificationProcessor): Stores and delivers.
            max_concurrency (int): Jobs processed at once. Must be ``>= 1``.

        Raises:
            ValueError: When ``max_concurrency`` is below 1.
        """
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        self._processor: NotificationProcessor = processor
        self._slots: asyncio.Semaphore = asyncio.Semaphore(max_concurrency)
        self._pending: set[asyncio.Task[None]] = set()

    async def _run(self, job: NotificationJobSchema) -> None:
        """Process one job, logging what escapes without the text it carried.

        Args:
            job (NotificationJobSchema): The job.
        """
        async with self._slots:
            try:
                await self._processor.process(job)
            except Exception as error:
                logger.error(
                    "Notification %s was not processed",
                    job.id,
                    exc_info=redact_database_errors(error),
                )

    async def dispatch(self, job: NotificationJobSchema, /) -> None:
        """Schedule the job and return.

        The task stays referenced until it finishes, so the event loop
        cannot collect it half-way.

        Args:
            job (NotificationJobSchema): The job.
        """
        task = asyncio.get_running_loop().create_task(self._run(job))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def drain(self) -> None:
        """Wait for every scheduled job and its delivery records.

        Includes the ones added meanwhile.
        """
        while self._pending:
            await asyncio.gather(*self._pending)
        if self._processor.delivery_log is not None:
            await self._processor.delivery_log.drain()


class NotificationPublisher(Protocol):
    """The one broker method the dispatcher needs.

    :class:`~tempest_fastapi_sdk.queue.MessageBroker` satisfies it as is.
    """

    def publish(
        self, channel: str, message: dict[str, JsonValue], /
    ) -> Awaitable[object]:
        """Publish one message.

        Args:
            channel (str): The queue.
            message (dict[str, JsonValue]): A JSON object.

        Returns:
            Awaitable[object]: Completes when the broker has it. The result
            is ignored.
        """
        ...


class BrokerNotificationDispatcher:
    """Publish each job, for a worker to process.

    The worker rebuilds the job with
    ``NotificationJobSchema.model_validate(message)`` and hands it to
    :meth:`~tempest_fastapi_sdk.notifications.NotificationProcessor.process`.
    On RabbitMQ it should subscribe to a
    :func:`~tempest_fastapi_sdk.queue.retry_queues` topology: a plain
    subscription rejects a message that fails, and the broker discards it.

    Attributes:
        channel (str): The queue.
    """

    def __init__(
        self,
        publisher: NotificationPublisher,
        *,
        channel: str = DEFAULT_QUEUE_CHANNEL,
    ) -> None:
        """Initialize the dispatcher.

        Args:
            publisher (NotificationPublisher): The service's broker.
            channel (str): The queue the worker consumes.
        """
        self._publisher: NotificationPublisher = publisher
        self.channel: str = channel

    async def dispatch(self, job: NotificationJobSchema, /) -> None:
        """Publish the job as JSON.

        Args:
            job (NotificationJobSchema): The job.
        """
        await self._publisher.publish(self.channel, job.model_dump(mode="json"))


__all__: list[str] = [
    "DEFAULT_MAX_CONCURRENCY",
    "DEFAULT_QUEUE_CHANNEL",
    "BrokerNotificationDispatcher",
    "InProcessNotificationDispatcher",
    "NotificationDispatcher",
    "NotificationPublisher",
]
