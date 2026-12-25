"""Turn a failure (request, crash, dead letter, dependency) into an alert.

What goes in is decided here, and so is what stays out. Never in an
alert: request headers, query string, body, client address, ``user_id``,
device identifier, a task's arguments, a message's body, source lines and
frame locals. The exception message is
passed through :func:`~tempest_fastapi_sdk.api.redact_rejected_values` and a
:class:`~tempest_fastapi_sdk.core.redaction.RedactionPolicy`. The default
policy is a :class:`~tempest_fastapi_sdk.core.BrazilianRedactionPolicy`, so
CPF, CNPJ and phone numbers are hidden too, and ``include_message=False``
leaves the message out altogether.
"""

from __future__ import annotations

import hashlib
import traceback as traceback_module
from collections.abc import Awaitable, Callable, Collection
from enum import Enum
from typing import TYPE_CHECKING, Final

from tempest_fastapi_sdk.alerts.schemas import AlertSchema, AlertSourceEnum
from tempest_fastapi_sdk.api.redaction import redact_rejected_values
from tempest_fastapi_sdk.api.routing import route_template
from tempest_fastapi_sdk.core.br_redaction import BrazilianRedactionPolicy
from tempest_fastapi_sdk.core.context import get_request_id
from tempest_fastapi_sdk.core.redaction import RedactionPolicy
from tempest_fastapi_sdk.db.integrity import dotted_type_name

if TYPE_CHECKING:
    from starlette.requests import Request

    from tempest_fastapi_sdk.alerts.notifier import AlertNotifier
    from tempest_fastapi_sdk.api.handlers import ServerErrorCallback
    from tempest_fastapi_sdk.app_errors.schemas import AppErrorResponseSchema
    from tempest_fastapi_sdk.core.dependency_monitor import DependencyChange
    from tempest_fastapi_sdk.tasks.observability import DeadLetter

ALERT_SUMMARY_MAX_LENGTH: Final[int] = 2000
"""Longest summary an alert carries; a stack trace sent as message is cut."""

ALERT_TRACEBACK_MAX_FRAMES: Final[int] = 20
"""Frames kept from the innermost end of a traceback."""

UNMATCHED_ROUTE: Final[str] = "<unmatched>"
"""Route label when the request matched no route (a middleware failed)."""

UNNAMED_DEAD_LETTER: Final[str] = "<unknown>"
"""Name label when a dead letter carries no task name (an undecodable message)."""

OMITTED_MESSAGE: Final[str] = "Message omitted from this alert; read it in the log."
"""Summary of an alert built with ``include_message=False``."""

_DEFAULT_POLICY: Final[RedactionPolicy] = BrazilianRedactionPolicy()

_DEAD_LETTER_LABELS: Final[dict[AlertSourceEnum, tuple[str, str, str, str]]] = {
    AlertSourceEnum.TASK_FAILURE: ("task", "Task", "task_name", "task_id"),
    AlertSourceEnum.CONSUMER_FAILURE: ("consumer", "Consumer", "channel", "message_id"),
}


def fingerprint_of(*parts: str) -> str:
    """Hash ``parts`` into a short, stable deduplication key.

    Args:
        *parts (str): What identifies "the same failure".

    Returns:
        str: The first 16 hex digits of the parts' SHA-256.
    """
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


def _label(value: object) -> str:
    """Write an enum member or a plain value as text.

    ``BaseSchema`` stores enum fields by value (``use_enum_values``), and a
    schema built by hand may still hold the member; both read the same.

    Args:
        value (object): An enum member or a value.

    Returns:
        str: The member's value, or ``str(value)``.
    """
    return str(value.value) if isinstance(value, Enum) else str(value)


def _cut(text: str, limit: int = ALERT_SUMMARY_MAX_LENGTH) -> str:
    """Shorten ``text`` to ``limit`` characters, marking the cut.

    Args:
        text (str): The text.
        limit (int): Maximum length.

    Returns:
        str: ``text``, or its head followed by ``...[truncated]``.
    """
    if len(text) <= limit:
        return text
    return f"{text[:limit]}...[truncated]"


def status_of(exc: Exception) -> int:
    """Read the HTTP status an exception was answered with.

    Args:
        exc (Exception): What the 5xx handler received.

    Returns:
        int: ``exc.status_code`` when it is an ``int`` (``HTTPException``,
        ``AppException``), otherwise ``500``.
    """
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) else 500


def route_of(request: Request) -> str:
    """Return the matched route's **template**, never the concrete path.

    ``/users/{user_id}`` rather than ``/users/42``: the concrete path holds
    identifiers (and sometimes a token), and it would split one defect
    into one fingerprint per id.

    Args:
        request (Request): The failed request.

    Returns:
        str: The template, or :data:`UNMATCHED_ROUTE`.
    """
    return route_template(request.scope) or UNMATCHED_ROUTE


def frames_of(exc: BaseException, limit: int = ALERT_TRACEBACK_MAX_FRAMES) -> list[str]:
    """Summarize a traceback as ``file:line in function`` frames.

    Args:
        exc (BaseException): The exception.
        limit (int): Frames kept, counted from the innermost.

    Returns:
        list[str]: The frames, innermost last. No source line, no locals.
    """
    extracted = traceback_module.extract_tb(exc.__traceback__)
    return [
        f"{frame.filename}:{frame.lineno} in {frame.name}"
        for frame in extracted[-limit:]
    ]


def server_error_alert(
    request: Request,
    exc: Exception,
    *,
    policy: RedactionPolicy | None = None,
    redact_exception: Callable[[BaseException], BaseException] = (
        redact_rejected_values
    ),
    include_message: bool = True,
) -> AlertSchema:
    """Build the alert for a ``5xx`` the API answered.

    The fingerprint is exception type + method + route template, so the
    same bug on the same route deduplicates, while the same exception on a
    different route is a different alert.

    Args:
        request (Request): The failed request.
        exc (Exception): What the handler received.
        policy (RedactionPolicy | None): Scrubs the message; ``None`` uses
            :class:`~tempest_fastapi_sdk.core.BrazilianRedactionPolicy`
            (e-mail, bearer, JWT, ``key=value`` secrets, CPF, CNPJ, phone).
        redact_exception (Callable[[BaseException], BaseException]):
            Replaces the text of a database or validation error before
            it is read. Defaults to
            :func:`~tempest_fastapi_sdk.api.redact_rejected_values`.
        include_message (bool): ``False`` leaves the exception message out
            of the alert, which then says to read it in the log.

    Returns:
        AlertSchema: The alert.
    """
    scrub = policy if policy is not None else _DEFAULT_POLICY
    status = status_of(exc)
    route = route_of(request)
    method = request.method
    kind = dotted_type_name(exc)
    message = (
        scrub.redact_text(str(redact_exception(exc)))
        if include_message
        else OMITTED_MESSAGE
    )
    details: dict[str, str] = {
        "status": str(status),
        "method": method,
        "route": route,
        "exception": kind,
    }
    request_id = get_request_id()
    if request_id:
        details["request_id"] = request_id
    return AlertSchema(
        source=AlertSourceEnum.API_SERVER_ERROR,
        fingerprint=fingerprint_of("api", kind, method, route),
        title=f"{status} {method} {route}: {kind}",
        summary=_cut(message or kind),
        details=details,
        traceback=frames_of(exc),
    )


def make_server_error_alert(
    notifier: AlertNotifier,
    *,
    statuses: Collection[int] | None = None,
    policy: RedactionPolicy | None = None,
    redact_exception: Callable[[BaseException], BaseException] = (
        redact_rejected_values
    ),
    include_message: bool = True,
) -> ServerErrorCallback:
    """Build the ``on_server_error`` callback that alerts on a ``5xx``.

    Pass the result to
    :func:`~tempest_fastapi_sdk.register_exception_handlers` as
    ``on_server_error``. It runs after the response was sent, and a
    failure inside it is logged, never raised — the client's ``500`` is
    already on the wire.

    Args:
        notifier (AlertNotifier): Deduplicates and delivers.
        statuses (Collection[int] | None): Statuses that alert; ``None``
            (default) alerts on every ``5xx`` the handlers report.
        policy (RedactionPolicy | None): Scrubs the message.
        redact_exception (Callable[[BaseException], BaseException]):
            Replaces the text of a database or validation error before
            it is read.
        include_message (bool): ``False`` leaves the exception message out
            of the alert, which then says to read it in the log.

    Returns:
        ServerErrorCallback: The callback.
    """
    allowed = frozenset(statuses) if statuses is not None else None

    async def _on_server_error(request: Request, exc: Exception) -> None:
        """Alert on ``exc`` unless its status is filtered out.

        Args:
            request (Request): The failed request.
            exc (Exception): What the handler received.
        """
        if allowed is not None and status_of(exc) not in allowed:
            return
        alert = server_error_alert(
            request,
            exc,
            policy=policy,
            redact_exception=redact_exception,
            include_message=include_message,
        )
        await notifier.notify(alert)

    return _on_server_error


def app_error_alert(
    report: AppErrorResponseSchema,
    *,
    policy: RedactionPolicy | None = None,
    include_message: bool = True,
) -> AlertSchema:
    """Build the alert for a crash report the client application sent.

    The fingerprint is platform + code + app version: one defect in one
    build. ``user_id`` and ``device_id`` stay out — the report's id is in
    the alert, and the admin listing has the rest behind its own gate.

    Args:
        report (AppErrorResponseSchema): The stored report.
        policy (RedactionPolicy | None): Scrubs the message.
        include_message (bool): ``False`` leaves the report's message out
            of the alert, which then says to read it in the log.

    Returns:
        AlertSchema: The alert.
    """
    scrub = policy if policy is not None else _DEFAULT_POLICY
    platform = _label(report.platform)
    version = report.app_version or "-"
    severity = _label(report.severity) if report.severity is not None else "-"
    details: dict[str, str] = {
        "report_id": str(report.id),
        "code": report.code,
        "severity": severity,
        "platform": platform,
        "app_version": version,
    }
    if report.os_version:
        details["os_version"] = report.os_version
    if report.device_model:
        details["device_model"] = report.device_model
    return AlertSchema(
        source=AlertSourceEnum.APP_ERROR,
        fingerprint=fingerprint_of("app", platform, report.code, version),
        title=f"App {severity} on {platform} {version}: {report.code}",
        summary=_cut(
            scrub.redact_text(report.message) if include_message else OMITTED_MESSAGE
        ),
        details=details,
    )


def dead_letter_alert(
    dead_letter: DeadLetter,
    *,
    source: AlertSourceEnum = AlertSourceEnum.TASK_FAILURE,
    policy: RedactionPolicy | None = None,
    redact_exception: Callable[[BaseException], BaseException] = (
        redact_rejected_values
    ),
    include_message: bool = True,
) -> AlertSchema:
    """Build the alert for a task or a consumer that failed terminally.

    The fingerprint is source + task name (the channel, for a consumer) +
    exception type: one defect in one task. The task's ``args`` and
    ``kwargs`` and the message's body never go in, for the same reason a
    request's headers, query string and body stay out of the API alert —
    they are the user's data, not the failure's.

    The record is the one a
    :class:`~tempest_fastapi_sdk.tasks.DeadLetterSink` receives. For a
    consumer, :meth:`MessageBroker.dead_letter
    <tempest_fastapi_sdk.queue.MessageBroker.dead_letter>` puts the channel
    in ``task_name`` and the broker's message id in ``task_id``; the alert
    labels them ``channel`` and ``message_id``.

    Args:
        dead_letter (DeadLetter): The terminal failure.
        source (AlertSourceEnum): :attr:`AlertSourceEnum.TASK_FAILURE`
            (default) or :attr:`AlertSourceEnum.CONSUMER_FAILURE`. Each has
            its own ceiling in the :class:`AlertNotifier`.
        policy (RedactionPolicy | None): Scrubs the message; ``None`` uses
            :class:`~tempest_fastapi_sdk.core.BrazilianRedactionPolicy`
            (e-mail, bearer, JWT, ``key=value`` secrets, CPF, CNPJ, phone).
        redact_exception (Callable[[BaseException], BaseException]):
            Replaces the text of a database or validation error before
            it is read. Defaults to
            :func:`~tempest_fastapi_sdk.api.redact_rejected_values`.
        include_message (bool): ``False`` leaves the exception message out
            of the alert, which then says to read it in the log.

    Returns:
        AlertSchema: The alert.

    Raises:
        ValueError: When ``source`` is not one of the two worker sources.
    """
    labels = _DEAD_LETTER_LABELS.get(AlertSourceEnum(source))
    if labels is None:
        raise ValueError(
            "dead_letter_alert source must be TASK_FAILURE or CONSUMER_FAILURE"
        )
    prefix, noun, name_key, id_key = labels
    scrub = policy if policy is not None else _DEFAULT_POLICY
    exc = dead_letter.exception
    kind = dotted_type_name(exc)
    name = dead_letter.task_name or UNNAMED_DEAD_LETTER
    message = (
        scrub.redact_text(str(redact_exception(exc)))
        if include_message
        else OMITTED_MESSAGE
    )
    details: dict[str, str] = {
        name_key: name,
        id_key: dead_letter.task_id or "-",
        "retries": str(dead_letter.retries),
        "exception": kind,
    }
    return AlertSchema(
        source=AlertSourceEnum(source),
        fingerprint=fingerprint_of(prefix, name, kind),
        title=f"{noun} {name} failed: {kind}",
        summary=_cut(message or kind),
        details=details,
        traceback=frames_of(exc),
    )


def dependency_alert(
    change: DependencyChange,
    *,
    source: AlertSourceEnum = AlertSourceEnum.API_SERVER_ERROR,
) -> AlertSchema:
    """Build the alert for a dependency that went down, or that is back.

    The fingerprint holds the moment of the change, so the notifier's window
    never holds one back. A
    :class:`~tempest_fastapi_sdk.core.DependencyMonitor` already reports each
    outage once; deduplicating by dependency would drop the second outage of
    a window, and the last message about a database that is down would say
    that it is back. The ceiling of ``source`` still applies.

    Args:
        change (DependencyChange): What the monitor reported. It carries no
            exception message, so there is nothing to redact.
        source (AlertSourceEnum): Where the monitor runs, which decides the
            ceiling the alert counts on. No member stands for a dependency:
            keep the default in the API, and pass
            :attr:`AlertSourceEnum.TASK_FAILURE` or
            :attr:`AlertSourceEnum.CONSUMER_FAILURE` in a worker.

    Returns:
        AlertSchema: The alert.
    """
    state = "up" if change.is_up else "down"
    summary = (
        f"It was down for {change.down_for_s or 0.0:.1f}s."
        if change.is_up
        else change.reason or "The check failed."
    )
    return AlertSchema(
        source=AlertSourceEnum(source),
        fingerprint=fingerprint_of(
            "dependency", change.name, state, change.occurred_at.isoformat()
        ),
        title=f"Dependency {change.name} is {'back' if change.is_up else 'down'}",
        summary=summary,
        details={"dependency": change.name, "state": state},
        occurred_at=change.occurred_at,
    )


def make_dependency_alert(
    notifier: AlertNotifier,
    *,
    source: AlertSourceEnum = AlertSourceEnum.API_SERVER_ERROR,
) -> Callable[[DependencyChange], Awaitable[bool]]:
    """Build the callback that alerts when a dependency goes down, or is back.

    Pass the same one as ``on_down`` and ``on_up`` of a
    :class:`~tempest_fastapi_sdk.core.DependencyMonitor`::

        alert = make_dependency_alert(notifier)
        monitor = DependencyMonitor(checks, on_down=alert, on_up=alert)

    Give it a notifier of its own. A database that is down fails many routes at
    once, and their alerts would spend the ceiling this one needs. Its
    recipients cannot come from that database either: use
    :func:`static_recipients`, not :func:`admin_recipients`.

    Args:
        notifier (AlertNotifier): Applies the ceiling and delivers.
        source (AlertSourceEnum): Passed to :func:`dependency_alert`.

    Returns:
        Callable[[DependencyChange], Awaitable[bool]]: The callback. It
        returns whether the channel accepted the alert, and never raises.
    """

    async def _on_change(change: DependencyChange) -> bool:
        """Alert on ``change``.

        Args:
            change (DependencyChange): What the monitor reported.

        Returns:
            bool: Whether the channel accepted it.
        """
        return await notifier.notify(dependency_alert(change, source=source))

    return _on_change


__all__: list[str] = [
    "ALERT_SUMMARY_MAX_LENGTH",
    "ALERT_TRACEBACK_MAX_FRAMES",
    "OMITTED_MESSAGE",
    "UNMATCHED_ROUTE",
    "UNNAMED_DEAD_LETTER",
    "app_error_alert",
    "dead_letter_alert",
    "dependency_alert",
    "fingerprint_of",
    "frames_of",
    "make_dependency_alert",
    "make_server_error_alert",
    "route_of",
    "server_error_alert",
    "status_of",
]
