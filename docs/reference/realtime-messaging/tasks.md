---
description: "Tarefas em background sobre o TaskIQ: fila, agendador com lock e jobs persistidos."
---

# `tempest_fastapi_sdk.tasks`

Tarefas em background sobre o TaskIQ: fila, agendador com lock e jobs persistidos.

[« Tempo real e mensageria](../realtime-messaging.md)

---

::: tempest_fastapi_sdk.tasks
    options:
      show_root_toc_entry: false
      inherited_members:
        - reclaim_stale
        - redispatch_queued
        - watch
      show_submodules: false
      members_order: source
      filters:
        - "!^_"
      inherited_members:
        - dead_letter
        - enable_heartbeat
        - enable_metrics
        - enable_retries
        - from_settings
        - memory
        - on_shutdown
        - on_startup
        - rabbitmq
        - redis
        - scheduler
        - start_scheduler
        - stop_scheduler
        - use

::: tempest_fastapi_sdk.tasks.lock.SchedulerLock
::: tempest_fastapi_sdk.tasks.lock.RedisSchedulerLock
::: tempest_fastapi_sdk.tasks.queue.TaskIQSettingsLike
::: tempest_fastapi_sdk.tasks.queue.LifecycleResource
::: tempest_fastapi_sdk.tasks.queue.LifecycleScope
::: tempest_fastapi_sdk.tasks.queue.ResultSerializer
::: tempest_fastapi_sdk.tasks.queue.Hook
::: tempest_fastapi_sdk.tasks.jobs.TERMINAL_JOB_STATUSES
::: tempest_fastapi_sdk.tasks.jobs.STALE_JOB_ERROR
::: tempest_fastapi_sdk.tasks.jobs.STORE_OWNED_JOB_COLUMNS
::: tempest_fastapi_sdk.tasks.jobs.make_job_admin_model
