---
description: "Alertas por e-mail de falha crítica: 5xx da API, crash do app e task ou consumidor que falhou de vez, com deduplicação, teto por janela e redação."
---

# `tempest_fastapi_sdk.alerts`

Alertas por e-mail de falha crítica: 5xx da API, crash do app e task ou consumidor que falhou de vez, com deduplicação, teto por janela e redação.

[« Integrações e pagamentos](../integrations-payments.md)

---

::: tempest_fastapi_sdk.alerts.notifier.AlertNotifier
::: tempest_fastapi_sdk.alerts.notifier.SUPPRESSED_COUNT_TTL_SECONDS
::: tempest_fastapi_sdk.alerts.notifier.DEFAULT_ALERT_MAX_TRACKED_KEYS
::: tempest_fastapi_sdk.alerts.channels.EmailAlertChannel
::: tempest_fastapi_sdk.alerts.protocols.AdminMailer
::: tempest_fastapi_sdk.alerts.protocols.AlertChannel
::: tempest_fastapi_sdk.alerts.protocols.AlertRecipientsProvider
::: tempest_fastapi_sdk.alerts.recipients.static_recipients
::: tempest_fastapi_sdk.alerts.recipients.admin_recipients
::: tempest_fastapi_sdk.alerts.builders.make_server_error_alert
::: tempest_fastapi_sdk.alerts.builders.server_error_alert
::: tempest_fastapi_sdk.alerts.builders.app_error_alert
::: tempest_fastapi_sdk.alerts.builders.dead_letter_alert
::: tempest_fastapi_sdk.alerts.dead_letter.AlertingDeadLetterSink
::: tempest_fastapi_sdk.alerts.builders.make_dependency_alert
::: tempest_fastapi_sdk.alerts.builders.dependency_alert
::: tempest_fastapi_sdk.alerts.builders.fingerprint_of
::: tempest_fastapi_sdk.alerts.builders.frames_of
::: tempest_fastapi_sdk.alerts.builders.route_of
::: tempest_fastapi_sdk.alerts.builders.status_of
::: tempest_fastapi_sdk.alerts.builders.ALERT_SUMMARY_MAX_LENGTH
::: tempest_fastapi_sdk.alerts.builders.ALERT_TRACEBACK_MAX_FRAMES
::: tempest_fastapi_sdk.alerts.builders.UNMATCHED_ROUTE
::: tempest_fastapi_sdk.alerts.builders.UNNAMED_DEAD_LETTER
::: tempest_fastapi_sdk.alerts.builders.OMITTED_MESSAGE
::: tempest_fastapi_sdk.alerts.schemas.AlertSchema
::: tempest_fastapi_sdk.alerts.schemas.AlertSourceEnum
