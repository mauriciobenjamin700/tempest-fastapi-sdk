---
description: "Primitivas transversais: tipagem estrita, logging, observabilidade por camada, redação de dados sensíveis e locale da documentação."
---

# `tempest_fastapi_sdk.core`

Primitivas transversais: tipagem estrita, logging, observabilidade por camada, redação de dados sensíveis e locale da documentação.

[« Admin, dados e API](../admin-data-api.md)

---

::: tempest_fastapi_sdk.core.typed.strict_types
::: tempest_fastapi_sdk.core.typed.typed
::: tempest_fastapi_sdk.core.typed.require_annotations
::: tempest_fastapi_sdk.core.docs_locale.normalize_docs_locale
::: tempest_fastapi_sdk.core.docs_locale.DocsLocale
::: tempest_fastapi_sdk.core.logging.configure_root_once
::: tempest_fastapi_sdk.core.logging.reinitialize_logging
::: tempest_fastapi_sdk.core.redaction.RedactionPolicy
::: tempest_fastapi_sdk.core.br_redaction.BrazilianRedactionPolicy
::: tempest_fastapi_sdk.core.redaction.RedactionFilter
::: tempest_fastapi_sdk.core.redaction.REDACTED
::: tempest_fastapi_sdk.core.redaction.DEFAULT_REDACT_KEYS
::: tempest_fastapi_sdk.core.redaction.DEFAULT_REDACT_PATTERNS
::: tempest_fastapi_sdk.core.redaction.EMAIL_PATTERN
::: tempest_fastapi_sdk.core.redaction.BEARER_PATTERN
::: tempest_fastapi_sdk.core.redaction.JWT_PATTERN
::: tempest_fastapi_sdk.core.redaction.CAPABILITY_PATH_PATTERN
::: tempest_fastapi_sdk.core.redaction.CAPABILITY_PATH_SEGMENTS
::: tempest_fastapi_sdk.core.redaction.CAPABILITY_QUERY_PATTERN
::: tempest_fastapi_sdk.core.redaction.redact_capability_url
::: tempest_fastapi_sdk.core.redaction.SECRET_KEY_PATTERN
::: tempest_fastapi_sdk.core.url_redaction.redact_request_url
::: tempest_fastapi_sdk.core.url_redaction.register_credential_query_keys
::: tempest_fastapi_sdk.core.url_redaction.credential_query_keys
::: tempest_fastapi_sdk.core.url_redaction.credential_query_pattern
::: tempest_fastapi_sdk.core.url_redaction.CREDENTIAL_QUERY_KEYS
::: tempest_fastapi_sdk.core.url_redaction.CREDENTIAL_QUERY_PATTERN
::: tempest_fastapi_sdk.core.sentry.make_sentry_before_send
::: tempest_fastapi_sdk.core.sentry.SentryBeforeSend
::: tempest_fastapi_sdk.core.sentry.SENTRY_FILTERED
::: tempest_fastapi_sdk.core.sentry.SENTRY_META_KEY
::: tempest_fastapi_sdk.core.sentry_init.init_sentry
::: tempest_fastapi_sdk.core.sentry_init.SentryComponentEnum
::: tempest_fastapi_sdk.core.sentry_init.SENTRY_COMPONENT_TAG
::: tempest_fastapi_sdk.core.sentry_init.SENTRY_INSTALL_HINT

::: tempest_fastapi_sdk.core.alerting.DEFAULT_ALERT_MAX_PER_WINDOW
::: tempest_fastapi_sdk.core.alerting.DEFAULT_ALERT_SUBJECT_PREFIX
::: tempest_fastapi_sdk.core.alerting.DEFAULT_ALERT_WINDOW_SECONDS

::: tempest_fastapi_sdk.core.context.clear_request_id
::: tempest_fastapi_sdk.core.context.get_request_id
::: tempest_fastapi_sdk.core.context.request_id_ctx
::: tempest_fastapi_sdk.core.context.set_request_id
::: tempest_fastapi_sdk.core.deprecation.TempestDeprecationWarning
::: tempest_fastapi_sdk.core.enums.BaseIntEnum
::: tempest_fastapi_sdk.core.enums.BaseStrEnum
::: tempest_fastapi_sdk.core.enums.LocaleEnum
::: tempest_fastapi_sdk.core.enums.normalize_locale_tag
::: tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin
::: tempest_fastapi_sdk.core.logging.configure_logging
::: tempest_fastapi_sdk.core.logging.DEFAULT_LOG_BACKUP_COUNT
::: tempest_fastapi_sdk.core.logging.DEFAULT_LOG_MAX_BYTES
::: tempest_fastapi_sdk.core.logging.HTTP_500_MARKER
::: tempest_fastapi_sdk.core.logging.JSONFormatter
::: tempest_fastapi_sdk.core.logging.LOG_ROTATE_WHEN_CHOICES
::: tempest_fastapi_sdk.core.logging.validate_rotate_when
::: tempest_fastapi_sdk.core.loop_lag.DEFAULT_LOOP_LAG_LOGGER
::: tempest_fastapi_sdk.core.loop_lag.DEFAULT_LOOP_LAG_KEY
::: tempest_fastapi_sdk.core.loop_lag.LoopLagMonitor
::: tempest_fastapi_sdk.core.dependency_monitor.DependencyMonitor
::: tempest_fastapi_sdk.core.dependency_monitor.DependencyChange
::: tempest_fastapi_sdk.core.dependency_monitor.DependencyCheck
::: tempest_fastapi_sdk.core.dependency_monitor.DependencyCallback
::: tempest_fastapi_sdk.core.dependency_monitor.DEFAULT_DEPENDENCY_MONITOR_LOGGER
::: tempest_fastapi_sdk.core.background.run_periodically
::: tempest_fastapi_sdk.core.background.spawn_background
::: tempest_fastapi_sdk.core.status.InvalidStatusTransitionError
::: tempest_fastapi_sdk.core.status.StatusTransitions
::: tempest_fastapi_sdk.core.timing.DEFAULT_TIMING_LOGGER
::: tempest_fastapi_sdk.core.timing.timed
::: tempest_fastapi_sdk.core.timing.TimedOperation
::: tempest_fastapi_sdk.core.timing.instrument_layer
::: tempest_fastapi_sdk.core.timing.layer_timings_ctx
::: tempest_fastapi_sdk.core.timing.start_layer_timings
::: tempest_fastapi_sdk.core.timing.record_layer_timing
::: tempest_fastapi_sdk.core.timing.get_layer_timings
::: tempest_fastapi_sdk.core.timing.clear_layer_timings
