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
        - broker_dependency
        - connect
        - cron
        - dead_letter
        - disconnect
        - enable_heartbeat
        - enable_metrics
        - enable_retries
        - enqueue_by_name
        - from_settings
        - health_check
        - interval
        - is_connected
        - lifespan
        - lifespan_dependency
        - memory
        - on_shutdown
        - on_startup
        - rabbitmq
        - reclaim_stale
        - redis
        - redispatch_queued
        - register
        - register_task
        - run_in_background
        - schedule
        - schedule_rollup
        - scheduler
        - start_scheduler
        - stop_scheduler
        - task
        - use
        - watch

::: tempest_fastapi_sdk.tasks.slots.OwnerSlotLimiter
::: tempest_fastapi_sdk.tasks.slots.SlotLimiter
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
::: tempest_fastapi_sdk.tasks.jobs.JobSlotMixin
::: tempest_fastapi_sdk.tasks.jobs.make_job_admin_model
