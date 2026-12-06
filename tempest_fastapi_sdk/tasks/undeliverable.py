"""Settle broker messages the worker cannot run, instead of leaving them pending.

TaskIQ's ``Receiver.callback`` returns early, without acknowledging, when a
message body does not parse or names a task this worker never registered
(measured on taskiq 0.12.6). On ``AioPikaBroker`` the delivery then stays
unacknowledged until the channel closes and comes back; on
``RedisStreamBroker`` it stays in the pending entries list and
``XAUTOCLAIM`` hands it back. Either way it never reaches a dead-letter
sink, because the dead-letter middleware only sees tasks that ran.

:func:`install_undeliverable_guard` wraps the broker's ``listen`` so those
messages are handed to the dead-letter sinks and acknowledged before the
receiver sees them. :class:`~tempest_fastapi_sdk.tasks.TaskQueue` installs
it on its broker, so the CLI worker and an in-process receiver both get it.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.tasks.observability import DeadLetter, DeadLetterSink

if TYPE_CHECKING:
    from taskiq import AsyncBroker
    from taskiq.acks import AckableMessage

logger: logging.Logger = logging.getLogger("tempest_fastapi_sdk.tasks")


class UnknownTaskError(LookupError):
    """A message named a task this worker has not registered.

    Handed to the dead-letter sinks as :attr:`DeadLetter.exception`, so the
    persisted row reads ``UnknownTaskError`` and names the task. The usual
    causes are a task renamed or removed in a deploy while old messages were
    still queued, or a producer on a newer version than the worker.

    Attributes:
        task_name (str): The task name the message carried.
    """

    def __init__(self, task_name: str) -> None:
        """Build the error for ``task_name``.

        Args:
            task_name (str): The task name the message carried.
        """
        super().__init__(
            f"task {task_name!r} is not registered on this worker; was it "
            f"renamed, removed, or not imported by the worker module?"
        )
        self.task_name: str = task_name


def _undeliverable(
    broker: AsyncBroker,
    message: bytes | AckableMessage,
) -> DeadLetter | None:
    """Return the dead letter for ``message``, or ``None`` when it can run.

    Mirrors the two early returns in ``Receiver.callback``: the formatter
    failing to load the body (or its labels), and ``find_task`` returning
    ``None``.

    Args:
        broker (AsyncBroker): The broker whose formatter and registry the
            receiver uses.
        message (bytes | AckableMessage): The message ``listen`` yielded.

    Returns:
        DeadLetter | None: The dead letter, with ``retries=0`` because the
        task never ran, or ``None`` for a message the receiver can execute.
    """
    data: bytes = message if isinstance(message, bytes) else message.data
    try:
        parsed = broker.formatter.loads(message=data)
        parsed.parse_labels()
    except Exception as exc:
        return DeadLetter(task_name="", task_id="", exception=exc, retries=0)
    if broker.find_task(parsed.task_name) is not None:
        return None
    return DeadLetter(
        task_name=parsed.task_name,
        task_id=parsed.task_id,
        exception=UnknownTaskError(parsed.task_name),
        retries=0,
        args=list(parsed.args),
        kwargs=dict(parsed.kwargs),
    )


async def _settle(
    message: bytes | AckableMessage,
    letter: DeadLetter,
    sinks: Sequence[DeadLetterSink],
) -> None:
    """Hand ``letter`` to every sink, then acknowledge ``message``.

    The sinks run first so a crash between the two repeats the dead letter
    rather than losing it. A failing sink is logged and does not stop the
    acknowledgement: leaving the message pending is the defect this exists
    to remove.

    Args:
        message (bytes | AckableMessage): The message to acknowledge; a
            plain ``bytes`` message has nothing to acknowledge.
        letter (DeadLetter): What the sinks receive.
        sinks (Sequence[DeadLetterSink]): The sinks registered so far.
    """
    logger.warning(
        "Undeliverable task message settled without running (task %r): %s: %s",
        letter.task_name,
        type(letter.exception).__name__,
        letter.exception,
    )
    for sink in sinks:
        try:
            await sink(letter)
        except Exception:
            logger.exception(
                "Dead-letter sink failed for undeliverable task %r.",
                letter.task_name,
            )
    if isinstance(message, bytes):
        return
    outcome: object = message.ack()
    if inspect.isawaitable(outcome):
        await outcome


def install_undeliverable_guard(
    broker: AsyncBroker,
    sinks: Sequence[DeadLetterSink],
) -> None:
    """Make ``broker.listen`` settle messages the receiver would skip.

    Every message ``listen`` yields is checked the way ``Receiver.callback``
    checks it. One whose body does not load, or whose task is not
    registered on ``broker``, goes to each sink in ``sinks`` as a
    :class:`DeadLetter` (``exception`` is the formatter's error or an
    :class:`UnknownTaskError`, ``retries`` is ``0``) and is acknowledged;
    the receiver never sees it. Every other message passes through
    unchanged. ``sinks`` is read on every message, so a sink appended after
    installation is used.

    Each passing message is decoded twice, once here and once by the
    receiver.

    Args:
        broker (AsyncBroker): The broker to guard; its ``listen`` is
            replaced on the instance.
        sinks (Sequence[DeadLetterSink]): The dead-letter sinks. Empty
            means the message is only logged and acknowledged.
    """
    listen = broker.listen

    async def guarded() -> AsyncGenerator[bytes | AckableMessage, None]:
        """Yield what ``listen`` yields, minus the undeliverable messages.

        Yields:
            bytes | AckableMessage: Each message the receiver can run.
        """
        async with aclosing(listen()) as stream:
            async for message in stream:
                letter: DeadLetter | None = _undeliverable(broker, message)
                if letter is None:
                    yield message
                    continue
                await _settle(message, letter, sinks)

    broker.listen = guarded  # type: ignore[method-assign]


__all__: list[str] = [
    "UnknownTaskError",
    "install_undeliverable_guard",
]
