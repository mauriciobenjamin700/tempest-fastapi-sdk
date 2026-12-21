"""Reliability + observability for :class:`~tempest_fastapi_sdk.tasks.TaskQueue`.

Three opt-in layers a background-task system always ends up needing, wired onto
TaskIQ so application code never touches the broker middleware API:

* :class:`RetryPolicy` — typed retry config (max attempts + toggle) that a task
  carries as labels; :meth:`TaskQueue.enable_retries` installs TaskIQ's
  ``SimpleRetryMiddleware`` that reads them.
* Dead-letter — :class:`DeadLetter` + :class:`DeadLetterSink` protocol +
  :meth:`TaskQueue.dead_letter`: when a task fails **terminally** (no retry
  configured, or retries exhausted) the failed call is handed to your sink
  (publish to a channel, write a row, page someone). The sink target is yours —
  the SDK never assumes a backend.
* :class:`TaskMetrics` — Prometheus run count (by status) + duration histogram,
  labelled by task, recorded from a middleware; composes with the SDK's
  existing ``/metrics`` endpoint via an explicit ``registry``, and can also
  (or only) record into a :class:`~tempest_fastapi_sdk.metrics.MetricSink`.
  Opt-in, it also measures how long a call waited in the queue and how late
  the scheduler enqueued a periodic task.

Everything imports without the ``[tasks]`` extra: TaskIQ is only touched inside
the middleware factories (called at wiring time, when the extra is present) and
Prometheus only inside :class:`TaskMetrics`.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Protocol, TypedDict, runtime_checkable

from tempest_fastapi_sdk.metrics.sink import (
    MetricOutcomeEnum,
    MetricSink,
    outcome_for_exception,
    report_sink_failure,
)

if TYPE_CHECKING:
    from taskiq import TaskiqMessage, TaskiqMiddleware, TaskiqResult

ENQUEUED_AT_LABEL: Final[str] = "tempest_enqueued_at"
"""Message label holding the epoch second a call was sent to the broker.

Written by the :class:`TaskMetrics` middleware on every send when
``measure_wait=True``, and read by the same middleware in the worker.
"""

SCHEDULED_FOR_LABEL: Final[str] = "tempest_scheduled_for"
"""Message label holding the epoch second a schedule was due to fire.

Written by :class:`~tempest_fastapi_sdk.tasks.scheduler.AsyncTaskScheduler`
(and so by every :class:`TaskQueue` scheduler) on each scheduled send.
"""


def _label_epoch(value: object) -> float | None:
    """Read an epoch-seconds label back, whatever the broker turned it into.

    A broker may hand the label back as the float that was written or as
    its string form; anything unreadable counts as absent, so a foreign or
    corrupted label never fails the task.

    Args:
        value (object): The raw label value, or ``None`` when absent.

    Returns:
        float | None: The epoch seconds, or ``None`` when missing or not a
        finite number.
    """
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, (int, float, str, bytes)):
        return None
    try:
        parsed = float(value)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def _require_prometheus() -> Any:
    """Import ``prometheus_client`` or raise a helpful error.

    Returns:
        Any: The imported ``prometheus_client`` module.

    Raises:
        ImportError: When the ``[prometheus]`` extra is not installed.
    """
    try:
        import prometheus_client
    except ImportError as exc:
        raise ImportError(
            "Task metrics require the optional [prometheus] extra. "
            "Install with: pip install tempest-fastapi-sdk[prometheus]",
        ) from exc
    return prometheus_client


def _require_taskiq() -> Any:
    """Import ``taskiq`` or raise a helpful error.

    Returns:
        Any: The ``taskiq`` module.

    Raises:
        ImportError: When the ``[tasks]`` extra is not installed.
    """
    try:
        import taskiq
    except ImportError as exc:
        raise ImportError(
            "Background tasks require the optional [tasks] extra. "
            "Install with: pip install tempest-fastapi-sdk[tasks]",
        ) from exc
    return taskiq


class RetryLabelsDict(TypedDict):
    """TaskIQ retry labels, from :meth:`RetryPolicy.as_labels`.

    Attributes:
        retry_on_error (bool): Whether the retry middleware retries at all.
        max_retries (int): Total attempts before giving up.
    """

    retry_on_error: bool
    max_retries: int


@dataclass(frozen=True)
class RetryPolicy:
    """Typed retry configuration for a background task.

    Attributes:
        max_retries (int): Total attempts before the task is given up on
            (matches TaskIQ's ``max_retries`` label semantics).
        on_error (bool): Whether the task is retried on failure at all.
    """

    max_retries: int = 3
    on_error: bool = True

    def as_labels(self) -> RetryLabelsDict:
        """Render this policy as the TaskIQ labels the retry middleware reads.

        Returns:
            RetryLabelsDict: ``{"retry_on_error": ..., "max_retries": ...}``.
        """
        return {"retry_on_error": self.on_error, "max_retries": self.max_retries}


@dataclass(frozen=True)
class DeadLetter:
    """A task call that failed terminally, handed to a :class:`DeadLetterSink`.

    Attributes:
        task_name (str): The registered task name.
        task_id (str): The failed invocation's id.
        args (list[Any]): Positional arguments of the failed call.
        kwargs (dict[str, Any]): Keyword arguments of the failed call.
        exception (BaseException): The exception that ended the last attempt.
        retries (int): Number of attempts made before giving up.
    """

    task_name: str
    task_id: str
    exception: BaseException
    retries: int
    args: list[Any] = field(default_factory=list)
    kwargs: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class DeadLetterSink(Protocol):
    """Where terminally-failed tasks go.

    Implement this to route dead letters wherever you want — a
    :class:`~tempest_fastapi_sdk.queue.MessageBroker` channel, a database
    table, a log line, an alert. The sink is called at most once per task
    invocation, only after retries (if any) are exhausted.

    The parameter is positional-only, so a plain function works whatever
    it names it — ``async def sink(letter: DeadLetter) -> None`` is a
    ``DeadLetterSink``. Both checkers compare parameter names when matching
    a function against a callback protocol; with a named parameter mypy and
    basedpyright rejected every sink not spelled ``dead_letter``.
    """

    async def __call__(self, dead_letter: DeadLetter, /) -> None:
        """Handle one terminally-failed task call.

        Args:
            dead_letter (DeadLetter): The failed call and its exception.
        """
        ...


def _is_terminal_failure(labels: dict[str, Any], default_max_retries: int) -> bool:
    """Return whether a failing task will NOT be retried again.

    Mirrors ``SimpleRetryMiddleware``'s decision: a task with retries disabled
    is terminal on its first failure; a retrying task is terminal once the
    attempt count reaches ``max_retries``.

    Args:
        labels (dict[str, Any]): The task message labels.
        default_max_retries (int): Fallback when the task sets no
            ``max_retries`` label.

    Returns:
        bool: ``True`` when this failure is final (dead-letter it).
    """
    retry_on_error = labels.get("retry_on_error")
    if isinstance(retry_on_error, str):
        retry_on_error = retry_on_error.lower() == "true"
    if not retry_on_error:
        return True
    retries = int(labels.get("_retries", 0)) + 1
    max_retries = int(labels.get("max_retries", default_max_retries))
    return retries >= max_retries


class TaskMetrics:
    """Run count + duration for background tasks, to Prometheus and/or a sink.

    By default it registers ``<namespace>_runs_total{task,status}`` and
    ``<namespace>_duration_seconds{task}`` with ``prometheus-client``. Pass
    ``sink`` to also record every run into a
    :class:`~tempest_fastapi_sdk.metrics.MetricSink` under the key
    ``"<namespace>.<task>"`` (the same destination
    :func:`~tempest_fastapi_sdk.core.timing.timed` writes to), and
    ``prometheus=False`` to record into the sink only, without the
    ``[prometheus]`` extra.

    Two opt-in measurements answer "is the queue keeping up?", which the
    execution time alone cannot: a 200 ms task that waited four minutes
    looks healthy on a duration graph.

    * ``measure_wait=True`` — the middleware stamps
      :data:`ENQUEUED_AT_LABEL` on every send (``Task.enqueue``,
      ``enqueue_by_name``, a raw ``.kiq``, a retry, a scheduled send) and the
      worker records ``now - enqueued_at`` before running the task:
      ``<namespace>_wait_seconds{task}`` and the sink key
      ``"<namespace>.wait_ms"`` with label ``task``. A retry is stamped
      again, so its wait counts from the retry, not from the first send.
    * ``measure_schedule_delay=True`` — after a scheduled send reaches the
      broker, records how late it is against the time the schedule was due
      (:data:`SCHEDULED_FOR_LABEL`, written by the SDK's scheduler):
      ``<namespace>_schedule_delay_seconds{task}`` and the sink key
      ``"<namespace>.schedule_delay_ms"`` with label ``task``. Recorded in
      the process that runs the scheduler, once per firing (retries are
      skipped).

    Both clocks are wall clock (epoch seconds), because the two ends run in
    different processes and usually different machines. Clock skew between
    the sender and the worker goes straight into the wait; a negative
    difference is recorded as ``0``. The sender must have the same
    ``enable_metrics`` call as the worker, or its messages carry no stamp
    and the worker records no wait for them.

    Example:

        >>> from tempest_fastapi_sdk.api import make_prometheus_registry
        >>> from tempest_fastapi_sdk.tasks import TaskMetrics, TaskQueue
        >>> tq = TaskQueue.rabbitmq("amqp://guest:guest@localhost/")
        >>> tq.enable_metrics(TaskMetrics(registry=make_prometheus_registry()))

    Attributes:
        namespace (str): Metric name prefix, and the sink key's family.
        sink (MetricSink | None): Where each run is also recorded.
        measure_wait (bool): Whether queue wait is measured.
        measure_schedule_delay (bool): Whether scheduler lateness is
            measured.
        clock (Callable[[], float]): Wall clock, in epoch seconds.
    """

    def __init__(
        self,
        *,
        namespace: str = "tasks",
        registry: Any = None,
        sink: MetricSink | None = None,
        prometheus: bool = True,
        measure_wait: bool = False,
        measure_schedule_delay: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Build the metric objects.

        Args:
            namespace (str): Prefix for every metric name, and the part of
                the sink key before the dot.
            registry (Any): A ``prometheus_client.CollectorRegistry`` to
                register on. ``None`` uses ``prometheus_client``'s global
                default registry, which the SDK's ``/metrics`` router does
                **not** scrape unless you pass it that same registry: pass
                the one :func:`~tempest_fastapi_sdk.api.make_prometheus_registry`
                built.
            sink (MetricSink | None): Also record each run here: key
                ``"<namespace>.<task>"``, duration in milliseconds, outcome
                ``"ok"``, ``"error"``, ``"timeout"``, or ``"cancelled"``.
            prometheus (bool): Register the Prometheus collectors. ``False``
                records into ``sink`` only and does not need the
                ``[prometheus]`` extra.
            measure_wait (bool): Stamp every send and record the time each
                call spent in the queue before a worker started it.
            measure_schedule_delay (bool): Record how late each scheduled
                send reached the broker against the time it was due.
            clock (Callable[[], float]): Wall clock returning epoch seconds;
                swap it in tests. Must be an epoch clock on every process,
                since the stamp crosses processes.

        Raises:
            ValueError: When ``prometheus=False`` and no ``sink`` is given,
                so nothing would be recorded.
            ImportError: When ``prometheus=True`` and the ``[prometheus]``
                extra is not installed.
        """
        if not prometheus and sink is None:
            raise ValueError("TaskMetrics(prometheus=False) needs a sink")
        self.namespace = namespace
        self.sink: MetricSink | None = sink
        self.measure_wait: bool = measure_wait
        self.measure_schedule_delay: bool = measure_schedule_delay
        self.clock: Callable[[], float] = clock
        self._runs: Any = None
        self._duration: Any = None
        self._wait: Any = None
        self._schedule_delay: Any = None
        if not prometheus:
            return
        prometheus_client = _require_prometheus()
        kwargs: dict[str, Any] = {} if registry is None else {"registry": registry}
        self._runs = prometheus_client.Counter(
            f"{namespace}_runs_total",
            "Total background task executions.",
            ["task", "status"],
            **kwargs,
        )
        self._duration = prometheus_client.Histogram(
            f"{namespace}_duration_seconds",
            "Background task execution time in seconds.",
            ["task"],
            **kwargs,
        )
        if measure_wait:
            self._wait = prometheus_client.Histogram(
                f"{namespace}_wait_seconds",
                "Time a background task call waited in the queue, in seconds.",
                ["task"],
                **kwargs,
            )
        if measure_schedule_delay:
            self._schedule_delay = prometheus_client.Histogram(
                f"{namespace}_schedule_delay_seconds",
                "How late the scheduler enqueued a periodic task, in seconds.",
                ["task"],
                **kwargs,
            )

    def record(
        self,
        task: str,
        *,
        status: str,
        duration_seconds: float,
        error: BaseException | None = None,
    ) -> None:
        """Record one completed task execution.

        A sink that raises is logged by
        :func:`~tempest_fastapi_sdk.metrics.report_sink_failure`, never
        propagated into the worker.

        Args:
            task (str): The task name label.
            status (str): ``"success"`` or ``"error"``.
            duration_seconds (float): Wall-clock execution time.
            error (BaseException | None): What the task raised, used to tell
                a timeout or a cancellation from an error in the sink's
                outcome. Without it the outcome follows ``status``.
        """
        if self._runs is not None:
            self._runs.labels(task=task, status=status).inc()
            self._duration.labels(task=task).observe(duration_seconds)
        sink = self.sink
        if sink is None:
            return
        if error is not None:
            outcome = outcome_for_exception(error)
        elif status == "success":
            outcome = MetricOutcomeEnum.OK
        else:
            outcome = MetricOutcomeEnum.ERROR
        try:
            sink.record(
                f"{self.namespace}.{task}",
                duration_seconds * 1000.0,
                outcome=outcome.value,
            )
        except Exception:
            report_sink_failure(sink)

    def record_wait(self, task: str, *, wait_seconds: float) -> None:
        """Record how long one call waited in the queue.

        Args:
            task (str): The task name label.
            wait_seconds (float): Seconds between the send and the start of
                the execution. Negative values (clock skew) become ``0``.
        """
        self._record_lag(self._wait, "wait_ms", task, wait_seconds)

    def record_schedule_delay(self, task: str, *, delay_seconds: float) -> None:
        """Record how late one scheduled send reached the broker.

        Args:
            task (str): The task name label.
            delay_seconds (float): Seconds between the time the schedule was
                due and the send. Negative values become ``0``.
        """
        self._record_lag(self._schedule_delay, "schedule_delay_ms", task, delay_seconds)

    def _record_lag(
        self,
        histogram: Any,
        name: str,
        task: str,
        seconds: float,
    ) -> None:
        """Feed one lag observation to Prometheus and the sink.

        Args:
            histogram (Any): The Prometheus histogram, or ``None`` when
                Prometheus is off.
            name (str): The sink key's name after the namespace.
            task (str): The task name label.
            seconds (float): The observed lag; clamped at ``0``.
        """
        seconds = max(0.0, seconds)
        if histogram is not None:
            histogram.labels(task=task).observe(seconds)
        sink = self.sink
        if sink is None:
            return
        try:
            sink.record(
                f"{self.namespace}.{name}",
                seconds * 1000.0,
                labels={"task": task},
            )
        except Exception:
            report_sink_failure(sink)

    def middleware(self) -> TaskiqMiddleware:
        """Build the TaskIQ middleware that records this bundle.

        Returns:
            TaskiqMiddleware: The middleware instance (needs the ``[tasks]``
            extra).
        """
        _require_taskiq()
        from taskiq import TaskiqMiddleware

        metrics = self

        class _TaskMetricsMiddleware(TaskiqMiddleware):
            """Stamps sends, records wait and schedule delay, and each run."""

            def pre_send(self, message: TaskiqMessage) -> TaskiqMessage:
                if metrics.measure_wait:
                    message.labels[ENQUEUED_AT_LABEL] = metrics.clock()
                return message

            def post_send(self, message: TaskiqMessage) -> None:
                if not metrics.measure_schedule_delay:
                    return
                if "_retries" in message.labels:
                    return
                due = _label_epoch(message.labels.get(SCHEDULED_FOR_LABEL))
                if due is None:
                    return
                metrics.record_schedule_delay(
                    message.task_name,
                    delay_seconds=metrics.clock() - due,
                )

            def pre_execute(self, message: TaskiqMessage) -> TaskiqMessage:
                if not metrics.measure_wait:
                    return message
                sent = _label_epoch(message.labels.get(ENQUEUED_AT_LABEL))
                if sent is not None:
                    metrics.record_wait(
                        message.task_name,
                        wait_seconds=metrics.clock() - sent,
                    )
                return message

            async def post_execute(
                self,
                message: TaskiqMessage,
                result: TaskiqResult[Any],
            ) -> None:
                status = "error" if result.is_err else "success"
                metrics.record(
                    message.task_name,
                    status=status,
                    duration_seconds=float(result.execution_time),
                    error=result.error if result.is_err else None,
                )

        return _TaskMetricsMiddleware()


def make_dead_letter_middleware(
    sink: DeadLetterSink,
    *,
    default_max_retries: int = 3,
) -> TaskiqMiddleware:
    """Build a TaskIQ middleware routing terminally-failed tasks to ``sink``.

    Args:
        sink (DeadLetterSink): Where dead letters go. Its own failures are
            swallowed (logged) so a broken sink never crashes the worker.
        default_max_retries (int): Fallback attempt cap for tasks that enable
            retries without setting their own ``max_retries``.

    Returns:
        TaskiqMiddleware: The middleware instance (needs the ``[tasks]``
        extra).
    """
    _require_taskiq()
    from taskiq import TaskiqMiddleware

    class _DeadLetterMiddleware(TaskiqMiddleware):
        """Calls ``sink`` once, on a task's final (non-retried) failure."""

        async def on_error(
            self,
            message: TaskiqMessage,
            result: TaskiqResult[Any],
            exception: BaseException,
        ) -> None:
            if not _is_terminal_failure(message.labels, default_max_retries):
                return
            dead_letter = DeadLetter(
                task_name=message.task_name,
                task_id=message.task_id,
                exception=exception,
                retries=int(message.labels.get("_retries", 0)) + 1,
                args=list(message.args),
                kwargs=dict(message.kwargs),
            )
            try:
                await sink(dead_letter)
            except Exception:
                import logging

                logging.getLogger("tempest_fastapi_sdk.tasks").exception(
                    "Dead-letter sink failed for task '%s'.", message.task_name
                )

    return _DeadLetterMiddleware()


def make_registered_labels_middleware() -> TaskiqMiddleware:
    """Build the worker middleware that restores a task's registered labels.

    A call sent by name (:meth:`TaskQueue.enqueue_by_name`) comes from a
    process that never imported the task, so the message carries none of
    the labels the task was registered with — ``retry_on_error`` /
    ``max_retries`` from a :class:`RetryPolicy`, ``timeout``,
    ``ack_type``. TaskIQ's worker reads only the message labels, so
    without this the retry policy silently stops applying. Before any
    other middleware runs, it merges the labels of the task as the worker
    registered it under the message's own, which still win.

    Returns:
        TaskiqMiddleware: The middleware instance (needs the ``[tasks]``
        extra).
    """
    _require_taskiq()
    from taskiq import TaskiqMiddleware

    class _RegisteredLabelsMiddleware(TaskiqMiddleware):
        """Fills in the labels a by-name message was sent without."""

        def pre_execute(self, message: TaskiqMessage) -> TaskiqMessage:
            task = self.broker.find_task(message.task_name)
            if task is not None:
                message.labels = {**task.labels, **message.labels}
            return message

    return _RegisteredLabelsMiddleware()


__all__: list[str] = [
    "ENQUEUED_AT_LABEL",
    "SCHEDULED_FOR_LABEL",
    "DeadLetter",
    "DeadLetterSink",
    "RetryLabelsDict",
    "RetryPolicy",
    "TaskMetrics",
    "make_dead_letter_middleware",
    "make_registered_labels_middleware",
]
