"""One ``sentry_sdk.init`` for the API and its workers.

``sentry-sdk`` is an optional dependency (the ``[sentry]`` extra): it is
imported inside :func:`init_sentry`, and only once a DSN is set, so importing
this module never needs it.
"""

from __future__ import annotations

import inspect
import logging
import re
from collections.abc import Mapping
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, Literal

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.core.redaction import SECRET_KEY_PATTERN, RedactionPolicy
from tempest_fastapi_sdk.core.sentry import (
    SENTRY_FILTERED,
    SentryBeforeSend,
    make_sentry_before_send,
)
from tempest_fastapi_sdk.core.url_redaction import credential_query_pattern

if TYPE_CHECKING:
    from sentry_sdk.integrations import Integration

    from tempest_fastapi_sdk.settings.sentry import SentrySettings

SENTRY_COMPONENT_TAG: Final[str] = "component"
"""Name of the tag :func:`init_sentry` sets to the component on every event."""

SENTRY_INSTALL_HINT: Final[str] = (
    "init_sentry needs sentry-sdk. Install with "
    "`pip install tempest-fastapi-sdk[sentry]`."
)
"""Message of the ``ImportError`` raised when a DSN is set without ``sentry-sdk``."""


class SentryComponentEnum(BaseStrEnum):
    """Kind of process :func:`init_sentry` is configuring.

    The value selects the integrations and becomes the ``component`` tag, so
    the panel filters the API apart from the workers. It is a closed set on
    purpose: a free string would let a typo (``"wroker"``) fall silently into
    the wrong integration set, while an unknown value here raises
    ``ValueError``.

    Attributes:
        API (str): An ASGI process serving FastAPI. Adds the Starlette and
            FastAPI integrations to the logging one.
        WORKER (str): A TaskIQ worker or a FastStream consumer. Gets the
            logging integration only.
    """

    API = "api"
    WORKER = "worker"


def _logging_integration(*, structured_logs: bool = False) -> Integration:
    """Build a logging integration that behaves the same on 2.x and 3.x.

    The target on both majors: a log record at ``ERROR`` or above becomes an
    event, ``INFO`` and above become breadcrumbs, and nothing is shipped to
    the Sentry Logs product (log records do not pass through ``before_send``,
    so they would skip the redaction). ``sentry-sdk`` 2.x already does this
    by default. 3.x changed the meaning of the arguments: ``level`` ships
    records as Sentry Logs, ``event_level`` defaults to ``None`` (a logged
    error is no event at all) and breadcrumbs moved to ``breadcrumb_level``.
    The major is told apart by the ``breadcrumb_level`` parameter, not by the
    version string.

    With ``enable_logs`` on, 2.x would also ship every ``INFO`` record as a
    Sentry Log (``sentry_logs_level``), so ``structured_logs`` sets it to
    ``None``. 3.x already ships none with ``level=None``.

    Args:
        structured_logs (bool): Whether ``enable_logs`` is being turned on.

    Returns:
        Integration: The configured ``LoggingIntegration``.
    """
    from sentry_sdk.integrations.logging import LoggingIntegration

    accepted = inspect.signature(LoggingIntegration.__init__).parameters
    if "breadcrumb_level" in accepted:
        return LoggingIntegration(level=None, event_level=logging.ERROR)
    extra: dict[str, None] = {"sentry_logs_level": None} if structured_logs else {}
    return LoggingIntegration(event_level=logging.ERROR, **extra)


def _quiet_loguru_integrations() -> list[Integration]:
    """Keep Loguru out of Sentry Logs when 2.x turns ``enable_logs`` on.

    ``sentry-sdk`` 2.x enables its Loguru integration by itself when
    ``loguru`` is installed, and it ships ``INFO`` records as Sentry Logs.
    Passing it explicitly with ``sentry_logs_level=None`` keeps its events
    and breadcrumbs.

    Returns:
        list[Integration]: The integration, or ``[]`` without ``loguru`` or
        on ``sentry-sdk`` 3.x.
    """
    try:
        from sentry_sdk.integrations.loguru import LoguruIntegration
    except Exception:
        return []
    accepted = inspect.signature(LoguruIntegration.__init__).parameters
    if "sentry_logs_level" not in accepted:
        return []
    extra: dict[str, None] = {"sentry_logs_level": None}
    return [LoguruIntegration(**extra)]


def _component_integrations(
    component: SentryComponentEnum,
    *,
    structured_logs: bool = False,
) -> list[Integration]:
    """Build the integrations explicitly enabled for ``component``.

    Every component gets :func:`_logging_integration`. That is what reports a
    worker's failures: ``sentry-sdk`` has no TaskIQ, FastStream or aio-pika
    integration, and TaskIQ and FastStream catch the exception of a task or
    a handler and log it at ``ERROR`` with the traceback. The API also gets
    the Starlette and FastAPI integrations.

    The worker does not get the asyncio integration: with FastStream over
    RabbitMQ it reported the ``ChannelClosed`` of aio-pika's own tasks as an
    error on every graceful shutdown.

    Args:
        component (SentryComponentEnum): The process kind.
        structured_logs (bool): Passed to :func:`_logging_integration`.

    Returns:
        list[Integration]: The integrations to pass to ``sentry_sdk.init``.
    """
    integrations: list[Integration] = [
        _logging_integration(structured_logs=structured_logs)
    ]
    if component is SentryComponentEnum.API:
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration

        integrations.extend([StarletteIntegration(), FastApiIntegration()])
    if structured_logs:
        integrations.extend(_quiet_loguru_integrations())
    return integrations


def _profiling_options(rate: float) -> dict[str, float | str]:
    """Map the profiling sample rate onto the installed ``sentry-sdk``.

    ``sentry-sdk`` 2.x takes ``profiles_sample_rate`` (a share of the traced
    transactions). 3.x dropped that option and raises ``TypeError: Unknown
    option 'profiles_sample_rate'``; its equivalent is
    ``profile_session_sample_rate`` with ``profile_lifecycle="trace"``, which
    profiles while a sampled transaction is running and decides the sampling
    once per process. The option is picked from the signature of
    ``ClientConstructor``, not from the version string.

    Args:
        rate (float): ``SENTRY_PROFILES_SAMPLE_RATE``.

    Returns:
        dict[str, float | str]: The options to merge into ``sentry_sdk.init``.
    """
    from sentry_sdk.consts import ClientConstructor

    accepted = inspect.signature(ClientConstructor.__init__).parameters
    if "profiles_sample_rate" in accepted:
        return {"profiles_sample_rate": rate}
    return {"profile_session_sample_rate": rate, "profile_lifecycle": "trace"}


_EXTRA_HOOKS: Final[tuple[str, ...]] = (
    "before_send_transaction",
    "before_send_span",
    "before_send_log",
)
"""``sentry_sdk.init`` options that see payloads ``before_send`` does not.

``before_send`` runs on error events only. ``sentry-sdk`` 2.x sends a
transaction through ``before_send_transaction``; 3.x streams every span
through ``before_send_span``. Both carry the request URL (``url.path``,
``http.query``, ``request.url``). ``before_send_log`` sees what
``sentry_sdk.logger`` writes, which 3.x ships with no option to turn on.
"""


@lru_cache(maxsize=1)
def _default_before_send(query_pattern: re.Pattern[str]) -> SentryBeforeSend:
    """Build the callback :func:`init_sentry` redacts with when no policy is given.

    The default of :func:`make_sentry_before_send` (keys, the default text
    patterns, :data:`SECRET_KEY_PATTERN`, written as ``[Filtered]``) plus
    ``query_pattern``, so the credentials the SDK's routes read from the query
    string are hidden too.

    Args:
        query_pattern (re.Pattern[str]): What
            :func:`~tempest_fastapi_sdk.core.url_redaction.credential_query_pattern`
            returns now. It is the cache key: the policy is rebuilt only when
            a route registered another credential parameter.

    Returns:
        SentryBeforeSend: The callback.
    """
    return make_sentry_before_send(
        RedactionPolicy(
            extra_patterns=(SECRET_KEY_PATTERN, query_pattern),
            replacement=SENTRY_FILTERED,
        )
    )


def _redact_event[E: Mapping[str, object]](event: E, hint: object, /) -> E:
    """Redact a Sentry payload with the credential names registered by now.

    ``init_sentry`` usually runs before the routers are built, so the names
    they register (:func:`register_credential_query_keys
    <tempest_fastapi_sdk.core.url_redaction.register_credential_query_keys>`)
    are read per event instead of at ``init``.

    Args:
        event (E): The event, transaction, span or log Sentry is about to send.
        hint (object): Sentry's hint dict. Not used by the callback.

    Returns:
        E: ``event`` itself, redacted.
    """
    return _default_before_send(credential_query_pattern())(event, hint)


def _extra_hook_options(hook: object) -> dict[str, object]:
    """Install ``hook`` on every tracing and log payload the SDK accepts.

    ``sentry_sdk.init`` raises on an unknown option, so each name is passed
    only when ``ClientConstructor`` declares it.

    Args:
        hook (object): The redacting callback.

    Returns:
        dict[str, object]: The options to merge into ``sentry_sdk.init``.
    """
    from sentry_sdk.consts import ClientConstructor

    accepted = inspect.signature(ClientConstructor.__init__).parameters
    return {name: hook for name in _EXTRA_HOOKS if name in accepted}


def _structured_logs_options() -> dict[str, bool]:
    """Turn Sentry Logs on where the installed ``sentry-sdk`` has a switch.

    2.x needs ``enable_logs=True``. 3.x has no such option (``init`` raises
    on it): ``sentry_sdk.logger`` ships whenever a client is active.

    Returns:
        dict[str, bool]: The options to merge into ``sentry_sdk.init``.
    """
    from sentry_sdk.consts import ClientConstructor

    accepted = inspect.signature(ClientConstructor.__init__).parameters
    return {"enable_logs": True} if "enable_logs" in accepted else {}


def init_sentry(
    settings: SentrySettings,
    *,
    component: SentryComponentEnum | Literal["api", "worker"],
    policy: RedactionPolicy | None = None,
    structured_logs: bool = False,
    **options: Any,
) -> bool:
    """Initialize Sentry the same way in the API and in every worker.

    Reads the DSN, environment and sample rates from ``settings``, installs
    the SDK's redacting ``before_send`` (:func:`make_sentry_before_send`) and
    the same callback on the tracing payloads (``before_send_transaction`` on
    ``sentry-sdk`` 2.x, ``before_send_span`` on 3.x), so a traced request to
    ``/auth/password-reset/{token}`` or a signed URL does not ship its token
    or ``signature`` in a span attribute. It also enables the integrations
    of ``component`` and tags every event with ``component``
    (:data:`SENTRY_COMPONENT_TAG`), on the global scope.

    It is safe to call more than once: when the process already has an
    active Sentry client — from an earlier call or from a direct
    ``sentry_sdk.init`` — it changes nothing and returns ``False``, keeping
    the first configuration and the first ``component`` tag.

    Args:
        settings (SentrySettings): The settings carrying ``SENTRY_DSN``,
            ``SENTRY_ENVIRONMENT``, ``SENTRY_TRACES_SAMPLE_RATE`` and
            ``SENTRY_PROFILES_SAMPLE_RATE``.
        component (SentryComponentEnum | Literal["api", "worker"]): The
            process kind; selects the integrations and becomes the tag.
        policy (RedactionPolicy | None): Redaction policy of the
            ``before_send`` and of the tracing hooks. ``None`` uses the
            default of :func:`make_sentry_before_send` plus the query
            parameters of
            :func:`~tempest_fastapi_sdk.core.url_redaction.credential_query_keys`,
            including the ones registered after this call.
        structured_logs (bool): ``True`` sends what the code writes with
            ``sentry_sdk.logger`` to Sentry Logs on ``sentry-sdk`` 2.x
            (``enable_logs=True``) and still ships no stdlib ``logging``
            record there. 3.x has no switch: ``sentry_sdk.logger`` ships
            with either value. On both, those records go through the
            redacting callback (``before_send_log``).
        **options (Any): Extra keyword arguments forwarded to
            ``sentry_sdk.init`` (``release``, ``send_default_pii``...). They
            win over the ones computed here, so ``before_send``,
            ``before_send_span``, ``before_send_transaction`` or
            ``integrations`` in them replace the SDK's.

    Returns:
        bool: ``True`` when this call initialized Sentry; ``False`` when the
        DSN is empty or a client was already active.

    Raises:
        ValueError: When ``component`` is not a :class:`SentryComponentEnum`
            value.
        ImportError: When a DSN is set and ``sentry-sdk`` is not installed.
    """
    resolved = SentryComponentEnum(component)
    if not settings.sentry_configured:
        return False
    try:
        import sentry_sdk
    except ImportError as exc:
        raise ImportError(SENTRY_INSTALL_HINT) from exc
    if sentry_sdk.get_client().is_active():
        return False
    redact: SentryBeforeSend = (
        make_sentry_before_send(policy) if policy is not None else _redact_event
    )
    init_options: dict[str, Any] = {
        "dsn": settings.SENTRY_DSN,
        "before_send": redact,
        "integrations": _component_integrations(
            resolved, structured_logs=structured_logs
        ),
        **_extra_hook_options(redact),
    }
    if structured_logs:
        init_options.update(_structured_logs_options())
    if settings.SENTRY_ENVIRONMENT:
        init_options["environment"] = settings.SENTRY_ENVIRONMENT
    if settings.SENTRY_TRACES_SAMPLE_RATE is not None:
        init_options["traces_sample_rate"] = settings.SENTRY_TRACES_SAMPLE_RATE
    if settings.SENTRY_PROFILES_SAMPLE_RATE is not None:
        init_options.update(_profiling_options(settings.SENTRY_PROFILES_SAMPLE_RATE))
    init_options.update(options)
    sentry_sdk.init(**init_options)
    sentry_sdk.Scope.get_global_scope().set_tag(SENTRY_COMPONENT_TAG, resolved.value)
    return True


__all__: list[str] = [
    "SENTRY_COMPONENT_TAG",
    "SENTRY_INSTALL_HINT",
    "SentryComponentEnum",
    "init_sentry",
]
