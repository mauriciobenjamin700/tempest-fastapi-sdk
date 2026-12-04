---
description: "Alertas por e-mail de falha crítica: 5xx da API e crash do app, com deduplicação, teto por janela e redação."
---

# `tempest_fastapi_sdk.alerts`

Alertas por e-mail de falha crítica: 5xx da API e crash do app, com deduplicação, teto por janela e redação.

[« Integrações e pagamentos](../integrations-payments.md)

---

::: tempest_fastapi_sdk.alerts.notifier.AlertNotifier
::: tempest_fastapi_sdk.alerts.notifier.SUPPRESSED_COUNT_TTL_SECONDS
::: tempest_fastapi_sdk.alerts.channels.EmailAlertChannel
::: tempest_fastapi_sdk.alerts.protocols.AdminMailer
::: tempest_fastapi_sdk.alerts.protocols.AlertChannel
::: tempest_fastapi_sdk.alerts.protocols.AlertRecipientsProvider
::: tempest_fastapi_sdk.alerts.recipients.static_recipients
::: tempest_fastapi_sdk.alerts.recipients.admin_recipients
::: tempest_fastapi_sdk.alerts.builders.make_server_error_alert
::: tempest_fastapi_sdk.alerts.builders.server_error_alert
::: tempest_fastapi_sdk.alerts.builders.app_error_alert
::: tempest_fastapi_sdk.alerts.builders.fingerprint_of
::: tempest_fastapi_sdk.alerts.builders.frames_of
::: tempest_fastapi_sdk.alerts.builders.route_of
::: tempest_fastapi_sdk.alerts.builders.status_of
::: tempest_fastapi_sdk.alerts.builders.ALERT_SUMMARY_MAX_LENGTH
::: tempest_fastapi_sdk.alerts.builders.ALERT_TRACEBACK_MAX_FRAMES
::: tempest_fastapi_sdk.alerts.builders.UNMATCHED_ROUTE
::: tempest_fastapi_sdk.alerts.schemas.AlertSchema
::: tempest_fastapi_sdk.alerts.schemas.AlertSourceEnum
