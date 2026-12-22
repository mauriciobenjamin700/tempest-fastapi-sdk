"""One ``sentry_sdk.init`` for the API and its workers.

``sentry-sdk`` is an optional dependency (the ``[sentry]`` extra): it is
imported inside :func:`init_sentry`, and only once a DSN is set, so importing
this module never needs it.
"""

from __future__ import annotations

import inspect
import logging
from typing import TYPE_CHECKING, Any, Final, Literal

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.core.redaction import SECRET_KEY_PATTERN, RedactionPolicy
from tempest_fastapi_sdk.core.sentry import SENTRY_FILTERED, make_sentry_before_send
from tempest_fastapi_sdk.core.url_redaction import OAUTH_CALLBACK_QUERY_PATTERN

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


def _logging_integration() -> Integration:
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

    Returns:
        Integration: The configured ``LoggingIntegration``.
    """
    from sentry_sdk.integrations.logging import LoggingIntegration

    accepted = inspect.signature(LoggingIntegration.__init__).parameters
    if "breadcrumb_level" in accepted:
        return LoggingIntegration(level=None, event_level=logging.ERROR)
    return LoggingIntegration(event_level=logging.ERROR)


def _component_integrations(component: SentryComponentEnum) -> list[Integration]:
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

    Returns:
        list[Integration]: The integrations to pass to ``sentry_sdk.init``.
    """
    integrations: list[Integration] = [_logging_integration()]
    if component is SentryComponentEnum.API:
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration

        integrations.extend([StarletteIntegration(), FastApiIntegration()])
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


_TRACING_HOOKS: Final[tuple[str, ...]] = (
    "before_send_transaction",
    "before_send_span",
)
"""``sentry_sdk.init`` options that see tracing payloads.

``before_send`` runs on error events only. ``sentry-sdk`` 2.x sends a
transaction through ``before_send_transaction``; 3.x streams every span
through ``before_send_span``. Both carry the request URL (``url.path``,
``http.query``, ``request.url``).
"""


def _default_policy() -> RedactionPolicy:
    """Build the policy :func:`init_sentry` redacts with when none is given.

    The default of :func:`make_sentry_before_send` (keys, the default text
    patterns, :data:`SECRET_KEY_PATTERN`, written as ``[Filtered]``) plus
    :data:`~tempest_fastapi_sdk.core.url_redaction.OAUTH_CALLBACK_QUERY_PATTERN`,
    so the OAuth callback's ``code`` and ``state`` are hidden too.

    Returns:
        RedactionPolicy: The policy.
    """
    return RedactionPolicy(
        extra_patterns=(SECRET_KEY_PATTERN, OAUTH_CALLBACK_QUERY_PATTERN),
        replacement=SENTRY_FILTERED,
    )


def _tracing_hook_options(hook: object) -> dict[str, object]:
    """Install ``hook`` on every tracing payload the installed SDK accepts.

    ``sentry_sdk.init`` raises on an unknown option, so each name is passed
    only when ``ClientConstructor`` declares it.

    Args:
        hook (object): The redacting callback.

    Returns:
        dict[str, object]: The options to merge into ``sentry_sdk.init``.
    """
    from sentry_sdk.consts import ClientConstructor

    accepted = inspect.signature(ClientConstructor.__init__).parameters
    return {name: hook for name in _TRACING_HOOKS if name in accepted}


def init_sentry(
    settings: SentrySettings,
    *,
    component: SentryComponentEnum | Literal["api", "worker"],
    policy: RedactionPolicy | None = None,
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
            default of :func:`make_sentry_before_send` plus
            :data:`~tempest_fastapi_sdk.core.url_redaction.OAUTH_CALLBACK_QUERY_PATTERN`.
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
    redact = make_sentry_before_send(policy or _default_policy())
    init_options: dict[str, Any] = {
        "dsn": settings.SENTRY_DSN,
        "before_send": redact,
        "integrations": _component_integrations(resolved),
        **_tracing_hook_options(redact),
    }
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
