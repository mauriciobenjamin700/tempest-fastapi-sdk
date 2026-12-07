# `tempest_fastapi_sdk.alerts`

Alertas por e-mail de falha crítica: 5xx da API, crash do app e task ou consumidor que falhou de vez, com deduplicação, teto por janela e redação.

[« Integrações e pagamentos](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments.md)

---

- [`tempest_fastapi_sdk.alerts.notifier.AlertNotifier`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.notifier.AlertNotifier)
- [`tempest_fastapi_sdk.alerts.notifier.AlertNotifier.notify`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.notifier.AlertNotifier.notify)
- [`tempest_fastapi_sdk.alerts.notifier.AlertNotifier.dispatch`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.notifier.AlertNotifier.dispatch)
- [`tempest_fastapi_sdk.alerts.notifier.AlertNotifier.drain`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.notifier.AlertNotifier.drain)
- [`tempest_fastapi_sdk.alerts.notifier.SUPPRESSED_COUNT_TTL_SECONDS`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.notifier.SUPPRESSED_COUNT_TTL_SECONDS)
- [`tempest_fastapi_sdk.alerts.channels.EmailAlertChannel`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.channels.EmailAlertChannel)
- [`tempest_fastapi_sdk.alerts.channels.EmailAlertChannel.subject`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.channels.EmailAlertChannel.subject)
- [`tempest_fastapi_sdk.alerts.channels.EmailAlertChannel.body`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.channels.EmailAlertChannel.body)
- [`tempest_fastapi_sdk.alerts.channels.EmailAlertChannel.send`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.channels.EmailAlertChannel.send)
- [`tempest_fastapi_sdk.alerts.protocols.AdminMailer`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.protocols.AdminMailer)
- [`tempest_fastapi_sdk.alerts.protocols.AdminMailer.send`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.protocols.AdminMailer.send)
- [`tempest_fastapi_sdk.alerts.protocols.AlertChannel`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.protocols.AlertChannel)
- [`tempest_fastapi_sdk.alerts.protocols.AlertChannel.send`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.protocols.AlertChannel.send)
- [`tempest_fastapi_sdk.alerts.protocols.AlertRecipientsProvider`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.protocols.AlertRecipientsProvider)
- [`tempest_fastapi_sdk.alerts.recipients.static_recipients`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.recipients.static_recipients)
- [`tempest_fastapi_sdk.alerts.recipients.admin_recipients`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.recipients.admin_recipients)
- [`tempest_fastapi_sdk.alerts.builders.make_server_error_alert`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.make_server_error_alert)
- [`tempest_fastapi_sdk.alerts.builders.server_error_alert`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.server_error_alert)
- [`tempest_fastapi_sdk.alerts.builders.app_error_alert`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.app_error_alert)
- [`tempest_fastapi_sdk.alerts.builders.dead_letter_alert`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.dead_letter_alert)
- [`tempest_fastapi_sdk.alerts.dead_letter.AlertingDeadLetterSink`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.dead_letter.AlertingDeadLetterSink)
- [`tempest_fastapi_sdk.alerts.builders.fingerprint_of`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.fingerprint_of)
- [`tempest_fastapi_sdk.alerts.builders.frames_of`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.frames_of)
- [`tempest_fastapi_sdk.alerts.builders.route_of`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.route_of)
- [`tempest_fastapi_sdk.alerts.builders.status_of`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.status_of)
- [`tempest_fastapi_sdk.alerts.builders.ALERT_SUMMARY_MAX_LENGTH`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.ALERT_SUMMARY_MAX_LENGTH)
- [`tempest_fastapi_sdk.alerts.builders.ALERT_TRACEBACK_MAX_FRAMES`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.ALERT_TRACEBACK_MAX_FRAMES)
- [`tempest_fastapi_sdk.alerts.builders.UNMATCHED_ROUTE`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.UNMATCHED_ROUTE)
- [`tempest_fastapi_sdk.alerts.builders.UNNAMED_DEAD_LETTER`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.builders.UNNAMED_DEAD_LETTER)
- [`tempest_fastapi_sdk.alerts.schemas.AlertSchema`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.schemas.AlertSchema)
- [`tempest_fastapi_sdk.alerts.schemas.AlertSourceEnum`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/integrations-payments/alerts/#tempest_fastapi_sdk.alerts.schemas.AlertSourceEnum)
