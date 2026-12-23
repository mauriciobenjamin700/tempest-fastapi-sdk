"""Send a task call by its registered name over a raw TaskIQ broker."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.tasks._queue_support import _require_taskiq

if TYPE_CHECKING:
    from taskiq import AsyncBroker, AsyncTaskiqTask


async def enqueue_by_name(
    broker: AsyncBroker,
    name: str,
    /,
    *args: Any,
    **kwargs: Any,
) -> AsyncTaskiqTask[Any]:
    """Send a call to the task registered under ``name``, without importing it.

    The free-function form of
    :meth:`~tempest_fastapi_sdk.tasks.TaskQueue.enqueue_by_name`, for a
    service that builds its own TaskIQ broker instead of a
    :class:`~tempest_fastapi_sdk.tasks.TaskQueue`. ``broker`` and ``name``
    are positional-only, so a task may have arguments with those names.

    The message carries no labels. A worker whose broker belongs to a
    :class:`~tempest_fastapi_sdk.tasks.TaskQueue` restores the ones the
    task was registered with; a worker on a raw broker needs
    :func:`~tempest_fastapi_sdk.tasks.make_registered_labels_middleware`
    for that, or a retry policy and a ``timeout`` label do not apply to
    calls sent this way. Nothing checks ``name`` on the sending side: over
    Redis or RabbitMQ an unknown name is logged by the worker as
    ``task "..." is not found``, while the in-memory broker raises.

    Args:
        broker (AsyncBroker): The broker to send through, already started.
        name (str): The registered task name.
        *args (Any): Positional arguments for the task.
        **kwargs (Any): Keyword arguments for the task.

    Returns:
        AsyncTaskiqTask[Any]: The TaskIQ task handle; untyped, since the
        sender never sees the task's signature.

    Raises:
        ImportError: When the ``[tasks]`` extra is not installed.
        taskiq.exceptions.SendTaskError: When the broker refuses the
            message — with the in-memory broker, for a name no task is
            registered under.
    """
    _require_taskiq()
    from taskiq.kicker import AsyncKicker

    kicker: AsyncKicker[Any, Any] = AsyncKicker(
        task_name=name, broker=broker, labels={}
    )
    handle: AsyncTaskiqTask[Any] = await kicker.kiq(*args, **kwargs)
    return handle


__all__: list[str] = ["enqueue_by_name"]
