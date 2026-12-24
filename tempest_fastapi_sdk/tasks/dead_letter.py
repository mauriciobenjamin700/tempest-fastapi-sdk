"""Persistent dead-letter store + admin visibility for background tasks.

The in-memory :class:`~tempest_fastapi_sdk.tasks.DeadLetterSink` protocol
(v0.157.0) says *what* to do with a terminally-failed task; this module ships
the batteries so you can **see and re-run** those failures:

* :class:`BaseDeadLetterModel` + :func:`make_dead_letter_model` — a SQLAlchemy
  table (one row per terminal failure) over the SDK's ``BaseModel``.
* :class:`DbDeadLetterSink` — a ready :class:`DeadLetterSink` that writes each
  dead letter to that table, with the exception message redacted, the
  traceback as ``file:line in function`` frames, and the call's arguments
  kept, cut down or left out. Pass it to
  :meth:`~tempest_fastapi_sdk.tasks.TaskQueue.dead_letter`.
* :func:`make_dead_letter_admin_model` — a preconfigured
  :class:`~tempest_fastapi_sdk.admin.AdminModel` so the failures show up in the
  admin (filter by task, search the error, export), with an optional
  **requeue** bulk action that re-enqueues the selected calls.
* :func:`task_inventory` — the registered-task inventory (name / schedule /
  retry policy) read straight off the broker, for a "what tasks exist" view.

TaskIQ exposes no universal live queue introspection (Flower is Celery-specific
and leans on the broker's own API), so this deliberately does **not** try to
show pending/in-flight jobs. What it shows is real: persisted failures and the
declared task set.

Everything imports without the ``[tasks]`` extra; TaskIQ and the admin are only
touched inside the functions that need them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import JSON, Boolean, Integer, String, Text, true
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk.alerts.builders import frames_of
from tempest_fastapi_sdk.api.redaction import redact_rejected_values
from tempest_fastapi_sdk.core.redaction import RedactionPolicy
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.tasks.observability import DeadLetter

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from tempest_fastapi_sdk.admin import (
        AdminActionContext,
        AdminActionResult,
        AdminModel,
    )
    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
    from tempest_fastapi_sdk.tasks.queue import TaskQueue


class BaseDeadLetterModel(BaseModel):
    """A terminally-failed task call, persisted for inspection + requeue.

    Abstract — subclass it (setting ``__tablename__``) in the project, or build
    a concrete class with :func:`make_dead_letter_model`. Inherits the SDK base
    columns (``id`` / ``is_active`` / ``created_at`` / ``updated_at``);
    ``created_at`` is when the failure was recorded.
    """

    __abstract__ = True

    task_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
        doc="The registered task name that failed.",
    )
    task_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        doc="The failed invocation's id.",
    )
    error: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        doc="String form of the exception that ended the last attempt.",
    )
    error_type: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
        doc="The exception class name (e.g. 'ValueError').",
    )
    retries: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        doc="Attempts made before the task was given up on.",
    )
    args: Mapped[list[Any]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
        doc="Positional arguments of the failed call (JSON).",
    )
    kwargs: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        doc="Keyword arguments of the failed call (JSON).",
    )
    traceback: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
        doc="Frames of the failure, one 'file:line in function' per line.",
    )
    requeueable: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true(),
        doc="Whether args/kwargs are the whole call, so requeue can rerun it.",
    )

    @classmethod
    def from_dead_letter(
        cls,
        dead_letter: DeadLetter,
        *,
        error: str | None = None,
        arguments: tuple[list[Any], dict[str, Any]] | None = None,
    ) -> BaseDeadLetterModel:
        """Build a row from a :class:`DeadLetter`.

        Without the keyword arguments the row holds the exception's raw text
        and the call's whole ``args`` / ``kwargs``; :class:`DbDeadLetterSink`
        passes both to store a redacted message and the arguments its
        ``store_arguments`` kept.

        Args:
            dead_letter (DeadLetter): The terminal failure to persist.
            error (str | None): The message to store; ``None`` stores
                ``str(dead_letter.exception)``.
            arguments (tuple[list[Any], dict[str, Any]] | None): The
                ``(args, kwargs)`` to store; ``None`` stores the call's own,
                and anything else marks the row as not ``requeueable``.

        Returns:
            BaseDeadLetterModel: An unsaved row instance.
        """
        exc = dead_letter.exception
        if arguments is None:
            args, kwargs = list(dead_letter.args), dict(dead_letter.kwargs)
        else:
            args, kwargs = list(arguments[0]), dict(arguments[1])
        frames = frames_of(exc)
        return cls(
            task_name=dead_letter.task_name,
            task_id=dead_letter.task_id,
            error=error if error is not None else str(exc),
            error_type=type(exc).__name__,
            retries=dead_letter.retries,
            args=args,
            kwargs=kwargs,
            traceback="\n".join(frames) if frames else None,
            requeueable=arguments is None,
        )


def make_dead_letter_model(
    *,
    tablename: str = "dead_letters",
    class_name: str = "DeadLetterModel",
) -> type[BaseDeadLetterModel]:
    """Build a concrete dead-letter model bound to ``tablename``.

    For tests and lightweight scripts; production code should subclass
    :class:`BaseDeadLetterModel` by hand so migrations pick it up statically.

    Args:
        tablename (str): The table name.
        class_name (str): The generated class name.

    Returns:
        type[BaseDeadLetterModel]: The concrete model class.
    """
    return type(
        class_name,
        (BaseDeadLetterModel,),
        {
            "__tablename__": tablename,
            "__module__": __name__,
            "__qualname__": class_name,
        },
    )


DEFAULT_DEAD_LETTER_POLICY: Final[RedactionPolicy] = RedactionPolicy()
"""Scrubs the stored message by default: e-mail, bearer, JWT, ``key=value``."""

DeadLetterArgumentsSelector = Callable[[DeadLetter], tuple[list[Any], dict[str, Any]]]
"""Pick the ``(args, kwargs)`` a dead-letter row keeps from the failed call."""


class DbDeadLetterSink:
    """A :class:`DeadLetterSink` that persists dead letters to the database.

    Example:

        >>> model = make_dead_letter_model()
        >>> tq.dead_letter(DbDeadLetterSink(db, model))

    What a row holds, by default:

    * ``error`` — the exception's message after
      :func:`~tempest_fastapi_sdk.api.redact_rejected_values` (a database
      error's ``DETAIL``, with the row's values, and a validation error's
      ``input_value`` are replaced) and the
      :class:`~tempest_fastapi_sdk.core.redaction.RedactionPolicy` (e-mail,
      bearer, JWT and ``key=value`` secrets become ``[REDACTED]``);
    * ``traceback`` — ``file:line in function`` frames, innermost last,
      never a source line nor a local variable;
    * ``args`` / ``kwargs`` — the whole call, so the admin's requeue can
      run it again.

    For a service whose task arguments are personal data,
    ``store_arguments=False`` keeps ``[]`` / ``{}``, and a callable keeps
    what it returns (only ids, for instance). Either way the row is marked
    not ``requeueable`` and the requeue action skips it: rerunning a task
    with arguments it was not called with is a different call.

    Runs inside TaskIQ's ``on_error`` middleware, which swallows and logs any
    sink exception — so a DB hiccup never crashes the worker.
    """

    def __init__(
        self,
        db: AsyncDatabaseManager,
        model: type[BaseDeadLetterModel],
        *,
        policy: RedactionPolicy | None = DEFAULT_DEAD_LETTER_POLICY,
        redact_exception: Callable[[BaseException], BaseException] | None = (
            redact_rejected_values
        ),
        store_arguments: bool | DeadLetterArgumentsSelector = True,
    ) -> None:
        """Configure the sink.

        Args:
            db (AsyncDatabaseManager): The database manager (opens its own
                short transaction per dead letter).
            model (type[BaseDeadLetterModel]): The concrete dead-letter table.
            policy (RedactionPolicy | None): Scrubs the stored message;
                ``None`` stores it without scrubbing.
            redact_exception (Callable[[BaseException], BaseException] | None):
                Replaces the text of a database or validation error
                before it is read; ``None`` reads the exception as raised.
            store_arguments (bool | DeadLetterArgumentsSelector): ``True`` keeps the
                call's ``args`` / ``kwargs``; ``False`` keeps ``[]`` / ``{}``;
                a callable receives the dead letter and returns the
                ``(args, kwargs)`` to keep.
        """
        self._db: AsyncDatabaseManager = db
        self._model: type[BaseDeadLetterModel] = model
        self._policy: RedactionPolicy | None = policy
        self._redact_exception: Callable[[BaseException], BaseException] | None = (
            redact_exception
        )
        self._store_arguments: bool | DeadLetterArgumentsSelector = store_arguments

    def _error_of(self, exc: BaseException) -> str:
        """Write the message a row stores for ``exc``.

        Args:
            exc (BaseException): The exception that ended the last attempt.

        Returns:
            str: The message, redacted as configured.
        """
        read = self._redact_exception(exc) if self._redact_exception else exc
        text = str(read)
        return self._policy.redact_text(text) if self._policy is not None else text

    def _arguments_of(
        self, dead_letter: DeadLetter
    ) -> tuple[list[Any], dict[str, Any]] | None:
        """Pick the arguments a row stores, ``None`` meaning the whole call.

        Args:
            dead_letter (DeadLetter): The terminal failure.

        Returns:
            tuple[list[Any], dict[str, Any]] | None: The kept ``(args,
            kwargs)``, or ``None`` when the call is kept as is.
        """
        if self._store_arguments is True:
            return None
        if self._store_arguments is False:
            return [], {}
        return self._store_arguments(dead_letter)

    async def __call__(self, dead_letter: DeadLetter, /) -> None:
        """Insert one dead letter as a row (commits on clean exit).

        Args:
            dead_letter (DeadLetter): The terminal failure to persist.
        """
        row = self._model.from_dead_letter(
            dead_letter,
            error=self._error_of(dead_letter.exception),
            arguments=self._arguments_of(dead_letter),
        )
        async with self._db.get_session_context() as session:
            session.add(row)


@dataclass(frozen=True)
class TaskInfo:
    """One registered task's declared shape (for the inventory view).

    Attributes:
        name (str): The registered task name.
        schedule (list[dict[str, Any]]): The cron/interval schedule labels, or
            an empty list for an on-demand task.
        retry_on_error (bool): Whether the task opts into retries.
        max_retries (int | None): The attempt cap, when the task set one.
    """

    name: str
    schedule: list[dict[str, Any]]
    retry_on_error: bool
    max_retries: int | None


def task_inventory(tq: TaskQueue) -> list[TaskInfo]:
    """List every task registered on ``tq``'s broker, sorted by name.

    Reads the declared task set (name + schedule + retry labels) off the
    broker — no live queue state is involved.

    Args:
        tq (TaskQueue): The task queue whose broker to inspect.

    Returns:
        list[TaskInfo]: One entry per registered task, sorted by name.
    """
    infos: list[TaskInfo] = []
    for name, task in tq.broker.get_all_tasks().items():
        labels: dict[str, Any] = dict(getattr(task, "labels", {}) or {})
        max_retries = labels.get("max_retries")
        infos.append(
            TaskInfo(
                name=name,
                schedule=list(labels.get("schedule", []) or []),
                retry_on_error=bool(labels.get("retry_on_error", False)),
                max_retries=int(max_retries) if max_retries is not None else None,
            )
        )
    return sorted(infos, key=lambda info: info.name)


def make_requeue_action(
    tq: TaskQueue,
    *,
    label: str = "Requeue task",
    delete_after: bool = True,
) -> Callable[[AdminActionContext], Awaitable[AdminActionResult | None]]:
    """Build an admin bulk action that re-enqueues selected dead letters.

    Each selected row is re-enqueued on ``tq``'s broker with its stored
    ``args`` / ``kwargs``; rows whose task is no longer registered are skipped,
    and so are rows not ``requeueable`` (their arguments were left out or cut
    down by ``DbDeadLetterSink(store_arguments=...)``).
    Successfully requeued rows are deleted when ``delete_after`` is set.

    Args:
        tq (TaskQueue): The queue to re-enqueue onto.
        label (str): The action label shown in the admin dropdown.
        delete_after (bool): Delete a row once its call is re-enqueued.

    Returns:
        Callable[[AdminActionContext], Awaitable[AdminActionResult | None]]:
        An ``@admin_action``-decorated handler, ready for
        ``AdminModel(actions=[...])`` (needs the admin module).
    """
    from tempest_fastapi_sdk.admin import (
        AdminActionResult,
        admin_action,
    )

    @admin_action(label=label)
    async def requeue(ctx: AdminActionContext) -> AdminActionResult:
        rows = await ctx.repository.list(filters={"id": ctx.ids})
        requeued_ids: list[Any] = []
        unregistered = 0
        partial = 0
        for row in rows:
            if not row.requeueable:
                partial += 1
                continue
            task = tq.broker.find_task(row.task_name)
            if task is None:
                unregistered += 1
                continue
            await task.kiq(*(row.args or []), **(row.kwargs or {}))
            requeued_ids.append(row.id)
        if delete_after and requeued_ids:
            await ctx.repository.delete_batch(requeued_ids)
        message = f"Requeued {len(requeued_ids)} task(s)."
        if unregistered:
            message += f" Skipped {unregistered} (task no longer registered)."
        if partial:
            message += f" Skipped {partial} (arguments not stored)."
        category = "success" if requeued_ids else "warning"
        return AdminActionResult(message, category=category)

    return requeue


def make_dead_letter_admin_model(
    model: type[BaseDeadLetterModel],
    *,
    tq: TaskQueue | None = None,
    requeue_label: str = "Requeue task",
    delete_after: bool = True,
) -> AdminModel[Any]:
    """Build a read-mostly :class:`AdminModel` over a dead-letter table.

    Register the result on your :class:`~tempest_fastapi_sdk.admin.AdminSite` to
    get the dead-letter panel: a filterable, searchable list of terminal
    failures. Pass ``tq`` to add the requeue bulk action.

    Args:
        model (type[BaseDeadLetterModel]): The concrete dead-letter table.
        tq (TaskQueue | None): When given, adds a requeue bulk action wired to
            this queue.
        requeue_label (str): Label for the requeue action.
        delete_after (bool): Delete a row once requeued.

    Returns:
        AdminModel[Any]: A preconfigured admin registration (no create/edit).
    """
    from sqlalchemy import desc

    from tempest_fastapi_sdk.admin import AdminModel

    actions = []
    if tq is not None:
        actions.append(
            make_requeue_action(tq, label=requeue_label, delete_after=delete_after)
        )
    return AdminModel(
        model=model,
        list_display=[
            model.task_name,
            model.error_type,
            model.retries,
            model.created_at,
        ],
        list_filter=[model.task_name, model.error_type],
        search_fields=[model.task_name, model.task_id, model.error],
        ordering=desc(model.created_at),
        can_create=False,
        can_edit=False,
        can_delete=True,
        actions=actions,
    )


__all__: list[str] = [
    "DEFAULT_DEAD_LETTER_POLICY",
    "BaseDeadLetterModel",
    "DbDeadLetterSink",
    "DeadLetterArgumentsSelector",
    "TaskInfo",
    "make_dead_letter_admin_model",
    "make_dead_letter_model",
    "make_requeue_action",
    "task_inventory",
]
