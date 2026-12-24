"""A dead-letter sink that alerts, composed with the one that stores."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.alerts.builders import dead_letter_alert
from tempest_fastapi_sdk.alerts.schemas import AlertSourceEnum
from tempest_fastapi_sdk.api.redaction import redact_rejected_values

if TYPE_CHECKING:
    from tempest_fastapi_sdk.alerts.notifier import AlertNotifier
    from tempest_fastapi_sdk.core.redaction import RedactionPolicy
    from tempest_fastapi_sdk.tasks.observability import DeadLetter, DeadLetterSink

logger = logging.getLogger("tempest_fastapi_sdk.alerts")


class AlertingDeadLetterSink:
    """A :class:`~tempest_fastapi_sdk.tasks.DeadLetterSink` that e-mails the admins.

    Hands each dead letter to ``inner`` first (a
    :class:`~tempest_fastapi_sdk.tasks.DbDeadLetterSink`, for instance), then
    builds the alert with :func:`dead_letter_alert` and gives it to the
    notifier. Neither step stops the other:

    * the alert goes out even when ``inner`` raised, and ``inner``'s
      exception is re-raised afterwards, so the caller still logs it the way
      it did without alerting;
    * a failure building or delivering the alert is logged on
      ``tempest_fastapi_sdk.alerts`` and never raised — the row is already
      written.

    Example:

        >>> tq.dead_letter(
        ...     AlertingDeadLetterSink(
        ...         notifier,
        ...         source=AlertSourceEnum.TASK_FAILURE,
        ...         inner=DbDeadLetterSink(db, DeadLetterModel),
        ...     )
        ... )
    """

    def __init__(
        self,
        notifier: AlertNotifier,
        *,
        source: AlertSourceEnum = AlertSourceEnum.TASK_FAILURE,
        inner: DeadLetterSink | None = None,
        policy: RedactionPolicy | None = None,
        redact_exception: Callable[[BaseException], BaseException] = (
            redact_rejected_values
        ),
        include_message: bool = True,
    ) -> None:
        """Configure the sink.

        Args:
            notifier (AlertNotifier): Deduplicates and delivers.
            source (AlertSourceEnum): :attr:`AlertSourceEnum.TASK_FAILURE`
                on :meth:`TaskQueue.dead_letter
                <tempest_fastapi_sdk.tasks.TaskQueue.dead_letter>`,
                :attr:`AlertSourceEnum.CONSUMER_FAILURE` on
                :meth:`MessageBroker.dead_letter
                <tempest_fastapi_sdk.queue.MessageBroker.dead_letter>`.
            inner (DeadLetterSink | None): The sink that keeps the record;
                ``None`` only alerts.
            policy (RedactionPolicy | None): Scrubs the message; ``None``
                uses the SDK defaults.
            redact_exception (Callable[[BaseException], BaseException]):
                Replaces the text of a database or validation error
                before it is read.

        Raises:
            ValueError: When ``source`` is not one of the two worker sources.
            include_message (bool): ``False`` leaves the exception message
                out of the alert, which then says to read it in the log.
        """
        dead_letter_alert_sources = (
            AlertSourceEnum.TASK_FAILURE,
            AlertSourceEnum.CONSUMER_FAILURE,
        )
        if AlertSourceEnum(source) not in dead_letter_alert_sources:
            raise ValueError(
                "AlertingDeadLetterSink source must be TASK_FAILURE or CONSUMER_FAILURE"
            )
        self._notifier: AlertNotifier = notifier
        self._source: AlertSourceEnum = AlertSourceEnum(source)
        self._inner: DeadLetterSink | None = inner
        self._policy: RedactionPolicy | None = policy
        self._redact_exception: Callable[[BaseException], BaseException] = (
            redact_exception
        )
        self._include_message: bool = include_message

    async def _alert(self, dead_letter: DeadLetter) -> None:
        """Build and deliver the alert, logging instead of raising.

        Args:
            dead_letter (DeadLetter): The terminal failure.
        """
        try:
            alert = dead_letter_alert(
                dead_letter,
                source=self._source,
                policy=self._policy,
                redact_exception=self._redact_exception,
                include_message=self._include_message,
            )
            await self._notifier.notify(alert)
        except Exception:
            logger.exception(
                "dead-letter alert for %r could not be built", dead_letter.task_name
            )

    async def __call__(self, dead_letter: DeadLetter, /) -> None:
        """Store ``dead_letter`` through ``inner``, then alert.

        Args:
            dead_letter (DeadLetter): The terminal failure.

        Raises:
            Exception: Whatever ``inner`` raised, after the alert was sent.
        """
        if self._inner is None:
            await self._alert(dead_letter)
            return
        try:
            await self._inner(dead_letter)
        except Exception:
            await self._alert(dead_letter)
            raise
        await self._alert(dead_letter)


__all__: list[str] = ["AlertingDeadLetterSink"]
