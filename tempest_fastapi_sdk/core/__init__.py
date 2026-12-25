"""Core cross-cutting primitives: logging, context, configuration."""

from typing import TYPE_CHECKING

from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_MAX_PER_WINDOW as DEFAULT_ALERT_MAX_PER_WINDOW,
)
from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_SUBJECT_PREFIX as DEFAULT_ALERT_SUBJECT_PREFIX,
)
from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_WINDOW_SECONDS as DEFAULT_ALERT_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.core.alerting import (
    AppErrorSeverityEnum as AppErrorSeverityEnum,
)
from tempest_fastapi_sdk.core.background import run_periodically as run_periodically
from tempest_fastapi_sdk.core.background import spawn_background as spawn_background
from tempest_fastapi_sdk.core.br_redaction import (
    BrazilianRedactionPolicy as BrazilianRedactionPolicy,
)
from tempest_fastapi_sdk.core.context import (
    clear_request_id as clear_request_id,
)
from tempest_fastapi_sdk.core.context import (
    get_request_id as get_request_id,
)
from tempest_fastapi_sdk.core.context import (
    request_id_ctx as request_id_ctx,
)
from tempest_fastapi_sdk.core.context import (
    set_request_id as set_request_id,
)
from tempest_fastapi_sdk.core.dependency_monitor import (
    DEFAULT_DEPENDENCY_MONITOR_LOGGER as DEFAULT_DEPENDENCY_MONITOR_LOGGER,
)
from tempest_fastapi_sdk.core.dependency_monitor import (
    DependencyCallback as DependencyCallback,
)
from tempest_fastapi_sdk.core.dependency_monitor import (
    DependencyChange as DependencyChange,
)
from tempest_fastapi_sdk.core.dependency_monitor import (
    DependencyCheck as DependencyCheck,
)
from tempest_fastapi_sdk.core.dependency_monitor import (
    DependencyMonitor as DependencyMonitor,
)
from tempest_fastapi_sdk.core.deprecation import (
    TempestDeprecationWarning as TempestDeprecationWarning,
)
from tempest_fastapi_sdk.core.deprecation import deprecated_module_getattr
from tempest_fastapi_sdk.core.docs_locale import (
    DEFAULT_DOCS_LOCALE as DEFAULT_DOCS_LOCALE,
)
from tempest_fastapi_sdk.core.docs_locale import (
    SUPPORTED_DOCS_LOCALES as SUPPORTED_DOCS_LOCALES,
)
from tempest_fastapi_sdk.core.docs_locale import (
    DocsLocale as DocsLocale,
)
from tempest_fastapi_sdk.core.docs_locale import (
    normalize_docs_locale as normalize_docs_locale,
)
from tempest_fastapi_sdk.core.enums import (
    BaseIntEnum as BaseIntEnum,
)
from tempest_fastapi_sdk.core.enums import (
    BaseStrEnum as BaseStrEnum,
)
from tempest_fastapi_sdk.core.enums import (
    LocaleEnum as LocaleEnum,
)
from tempest_fastapi_sdk.core.enums import (
    normalize_locale_tag as normalize_locale_tag,
)
from tempest_fastapi_sdk.core.lifespan import (
    LifespanDependencyMixin as LifespanDependencyMixin,
)
from tempest_fastapi_sdk.core.logging import (
    DEFAULT_LOG_BACKUP_COUNT as DEFAULT_LOG_BACKUP_COUNT,
)
from tempest_fastapi_sdk.core.logging import (
    DEFAULT_LOG_MAX_BYTES as DEFAULT_LOG_MAX_BYTES,
)
from tempest_fastapi_sdk.core.logging import (
    HTTP_500_MARKER as HTTP_500_MARKER,
)
from tempest_fastapi_sdk.core.logging import (
    LOG_ROTATE_WHEN_CHOICES as LOG_ROTATE_WHEN_CHOICES,
)
from tempest_fastapi_sdk.core.logging import (
    JSONFormatter as JSONFormatter,
)
from tempest_fastapi_sdk.core.logging import (
    configure_logging as configure_logging,
)
from tempest_fastapi_sdk.core.logging import (
    configure_root_once as configure_root_once,
)
from tempest_fastapi_sdk.core.logging import (
    reinitialize_logging as reinitialize_logging,
)
from tempest_fastapi_sdk.core.logging import (
    validate_rotate_when as validate_rotate_when,
)
from tempest_fastapi_sdk.core.loop_lag import (
    DEFAULT_LOOP_LAG_KEY as DEFAULT_LOOP_LAG_KEY,
)
from tempest_fastapi_sdk.core.loop_lag import (
    DEFAULT_LOOP_LAG_LOGGER as DEFAULT_LOOP_LAG_LOGGER,
)
from tempest_fastapi_sdk.core.loop_lag import (
    LoopLagMonitor as LoopLagMonitor,
)
from tempest_fastapi_sdk.core.redaction import (
    BEARER_PATTERN as BEARER_PATTERN,
)
from tempest_fastapi_sdk.core.redaction import (
    CAPABILITY_PATH_PATTERN as CAPABILITY_PATH_PATTERN,
)
from tempest_fastapi_sdk.core.redaction import (
    CAPABILITY_PATH_SEGMENTS as CAPABILITY_PATH_SEGMENTS,
)
from tempest_fastapi_sdk.core.redaction import (
    CAPABILITY_QUERY_PATTERN as CAPABILITY_QUERY_PATTERN,
)
from tempest_fastapi_sdk.core.redaction import (
    DEFAULT_REDACT_KEYS as DEFAULT_REDACT_KEYS,
)
from tempest_fastapi_sdk.core.redaction import (
    DEFAULT_REDACT_PATTERNS as DEFAULT_REDACT_PATTERNS,
)
from tempest_fastapi_sdk.core.redaction import (
    EMAIL_PATTERN as EMAIL_PATTERN,
)
from tempest_fastapi_sdk.core.redaction import (
    JWT_PATTERN as JWT_PATTERN,
)
from tempest_fastapi_sdk.core.redaction import (
    REDACTED as REDACTED,
)
from tempest_fastapi_sdk.core.redaction import (
    SECRET_KEY_PATTERN as SECRET_KEY_PATTERN,
)
from tempest_fastapi_sdk.core.redaction import (
    RedactedValue as RedactedValue,
)
from tempest_fastapi_sdk.core.redaction import (
    RedactionFilter as RedactionFilter,
)
from tempest_fastapi_sdk.core.redaction import (
    RedactionPolicy as RedactionPolicy,
)
from tempest_fastapi_sdk.core.redaction import (
    redact_capability_url as redact_capability_url,
)
from tempest_fastapi_sdk.core.sentry import (
    SENTRY_FILTERED as SENTRY_FILTERED,
)
from tempest_fastapi_sdk.core.sentry import (
    SENTRY_META_KEY as SENTRY_META_KEY,
)
from tempest_fastapi_sdk.core.sentry import (
    SentryBeforeSend as SentryBeforeSend,
)
from tempest_fastapi_sdk.core.sentry import (
    make_sentry_before_send as make_sentry_before_send,
)
from tempest_fastapi_sdk.core.sentry_init import (
    SENTRY_COMPONENT_TAG as SENTRY_COMPONENT_TAG,
)
from tempest_fastapi_sdk.core.sentry_init import (
    SENTRY_INSTALL_HINT as SENTRY_INSTALL_HINT,
)
from tempest_fastapi_sdk.core.sentry_init import (
    SentryComponentEnum as SentryComponentEnum,
)
from tempest_fastapi_sdk.core.sentry_init import init_sentry as init_sentry
from tempest_fastapi_sdk.core.status import (
    InvalidStatusTransitionError as InvalidStatusTransitionError,
)
from tempest_fastapi_sdk.core.status import StatusTransitions as StatusTransitions
from tempest_fastapi_sdk.core.timing import (
    DEFAULT_TIMING_LOGGER as DEFAULT_TIMING_LOGGER,
)
from tempest_fastapi_sdk.core.timing import (
    TimedOperation as TimedOperation,
)
from tempest_fastapi_sdk.core.timing import (
    clear_layer_timings as clear_layer_timings,
)
from tempest_fastapi_sdk.core.timing import (
    get_layer_timings as get_layer_timings,
)
from tempest_fastapi_sdk.core.timing import (
    instrument_layer as instrument_layer,
)
from tempest_fastapi_sdk.core.timing import (
    layer_timings_ctx as layer_timings_ctx,
)
from tempest_fastapi_sdk.core.timing import (
    record_layer_timing as record_layer_timing,
)
from tempest_fastapi_sdk.core.timing import (
    start_layer_timings as start_layer_timings,
)
from tempest_fastapi_sdk.core.timing import (
    timed as timed,
)
from tempest_fastapi_sdk.core.typed import (
    require_annotations as require_annotations,
)
from tempest_fastapi_sdk.core.typed import (
    strict_types as strict_types,
)
from tempest_fastapi_sdk.core.typed import (
    typed as typed,
)
from tempest_fastapi_sdk.core.url_redaction import (
    CREDENTIAL_QUERY_KEYS as CREDENTIAL_QUERY_KEYS,
)
from tempest_fastapi_sdk.core.url_redaction import (
    CREDENTIAL_QUERY_PATTERN as CREDENTIAL_QUERY_PATTERN,
)
from tempest_fastapi_sdk.core.url_redaction import (
    credential_query_keys as credential_query_keys,
)
from tempest_fastapi_sdk.core.url_redaction import (
    credential_query_pattern as credential_query_pattern,
)
from tempest_fastapi_sdk.core.url_redaction import (
    redact_request_url as redact_request_url,
)
from tempest_fastapi_sdk.core.url_redaction import (
    register_credential_query_keys as register_credential_query_keys,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.core.url_redaction import (
        OAUTH_CALLBACK_QUERY_KEYS as OAUTH_CALLBACK_QUERY_KEYS,
    )
    from tempest_fastapi_sdk.core.url_redaction import (
        OAUTH_CALLBACK_QUERY_PATTERN as OAUTH_CALLBACK_QUERY_PATTERN,
    )
else:
    __getattr__ = deprecated_module_getattr(__name__, globals())

__all__: list[str] = [
    "BEARER_PATTERN",
    "CAPABILITY_PATH_PATTERN",
    "CAPABILITY_PATH_SEGMENTS",
    "CAPABILITY_QUERY_PATTERN",
    "CREDENTIAL_QUERY_KEYS",
    "CREDENTIAL_QUERY_PATTERN",
    "DEFAULT_ALERT_MAX_PER_WINDOW",
    "DEFAULT_ALERT_SUBJECT_PREFIX",
    "DEFAULT_ALERT_WINDOW_SECONDS",
    "DEFAULT_DEPENDENCY_MONITOR_LOGGER",
    "DEFAULT_DOCS_LOCALE",
    "DEFAULT_LOG_BACKUP_COUNT",
    "DEFAULT_LOG_MAX_BYTES",
    "DEFAULT_LOOP_LAG_KEY",
    "DEFAULT_LOOP_LAG_LOGGER",
    "DEFAULT_REDACT_KEYS",
    "DEFAULT_REDACT_PATTERNS",
    "DEFAULT_TIMING_LOGGER",
    "EMAIL_PATTERN",
    "HTTP_500_MARKER",
    "JWT_PATTERN",
    "LOG_ROTATE_WHEN_CHOICES",
    "REDACTED",
    "SECRET_KEY_PATTERN",
    "SENTRY_COMPONENT_TAG",
    "SENTRY_FILTERED",
    "SENTRY_INSTALL_HINT",
    "SENTRY_META_KEY",
    "SUPPORTED_DOCS_LOCALES",
    "AppErrorSeverityEnum",
    "BaseIntEnum",
    "BaseStrEnum",
    "BrazilianRedactionPolicy",
    "DependencyCallback",
    "DependencyChange",
    "DependencyCheck",
    "DependencyMonitor",
    "DocsLocale",
    "InvalidStatusTransitionError",
    "JSONFormatter",
    "LifespanDependencyMixin",
    "LocaleEnum",
    "LoopLagMonitor",
    "RedactedValue",
    "RedactionFilter",
    "RedactionPolicy",
    "SentryBeforeSend",
    "SentryComponentEnum",
    "StatusTransitions",
    "TempestDeprecationWarning",
    "TimedOperation",
    "clear_layer_timings",
    "clear_request_id",
    "configure_logging",
    "configure_root_once",
    "credential_query_keys",
    "credential_query_pattern",
    "get_layer_timings",
    "get_request_id",
    "init_sentry",
    "instrument_layer",
    "layer_timings_ctx",
    "make_sentry_before_send",
    "normalize_docs_locale",
    "normalize_locale_tag",
    "record_layer_timing",
    "redact_capability_url",
    "redact_request_url",
    "register_credential_query_keys",
    "reinitialize_logging",
    "request_id_ctx",
    "require_annotations",
    "run_periodically",
    "set_request_id",
    "spawn_background",
    "start_layer_timings",
    "strict_types",
    "timed",
    "typed",
    "validate_rotate_when",
]
