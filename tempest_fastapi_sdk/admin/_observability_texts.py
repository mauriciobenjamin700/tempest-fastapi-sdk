"""Titles of the ready-made observability pages, in every admin locale.

Shared by :mod:`~tempest_fastapi_sdk.admin.observability_areas` and
:mod:`~tempest_fastapi_sdk.admin.observability_tasks`, so each page keeps its
texts in one catalog and both locales stay side by side.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from tempest_fastapi_sdk.admin.i18n import AdminLocale

OBSERVABILITY_TEXTS: Final[Mapping[AdminLocale, Mapping[str, str]]] = {
    "en": {
        "no_data": "No data",
        "last_hours": "Last {hours} h",
        "period": "In the period",
        "api_performance": "API performance",
        "runtime": "Database and event loop",
        "api_history": "API over time",
        "resource_history": "Resources over time",
        "requests": "Requests",
        "error_rate": "Error rate",
        "p50_ms": "Latency, p50",
        "p95_ms": "Latency, p95",
        "p99_ms": "Latency, p99",
        "requests_per_hour": "Requests per hour",
        "p95_per_hour": "Latency per hour, p95",
        "requests_per_day": "Requests per day",
        "error_rate_per_day": "Error rate per day",
        "p95_per_day": "Latency per day, p95",
        "slowest_routes": "Slowest routes (p95, ms)",
        "busiest_routes": "Busiest routes (requests)",
        "pool_wait_p95_ms": "Pool wait, p95",
        "pool_hold_p95_ms": "Connection held, p95",
        "pool_timeouts": "Pool timeouts",
        "loop_lag_p95_ms": "Event loop lag, p95",
        "loop_lag_max_ms": "Event loop lag, worst",
        "pool_wait_per_hour": "Pool wait per hour, p95",
        "loop_lag_per_hour": "Event loop lag per hour, p95",
        "pool_wait_p95_per_day": "Pool wait per day, p95",
        "pool_hold_p95_per_day": "Connection held per day, p95",
        "pool_timeouts_per_day": "Pool timeouts per day",
        "loop_lag_p95_per_day": "Event loop lag per day, p95",
        "dep_p95_ms": "{name}: latency, p95",
        "dep_error_rate": "{name}: error rate",
        "dep_p95_per_day": "{name}: latency per day, p95",
        "task_performance": "Background tasks",
        "runs": "Runs",
        "runs_per_hour": "Runs per hour",
        "slowest_tasks": "Slowest tasks (p95, ms)",
        "busiest_tasks": "Busiest tasks (runs)",
        "failing_tasks": "Tasks with most failures (runs)",
        "longest_waits": "Longest queue waits (p95, ms)",
        "no_failures": "No failures",
    },
    "pt-BR": {
        "no_data": "Sem dados",
        "last_hours": "Últimas {hours} h",
        "period": "No período",
        "api_performance": "Desempenho da API",
        "runtime": "Banco e event loop",
        "api_history": "API ao longo do tempo",
        "resource_history": "Recursos ao longo do tempo",
        "requests": "Requisições",
        "error_rate": "Taxa de erro",
        "p50_ms": "Latência, p50",
        "p95_ms": "Latência, p95",
        "p99_ms": "Latência, p99",
        "requests_per_hour": "Requisições por hora",
        "p95_per_hour": "Latência por hora, p95",
        "requests_per_day": "Requisições por dia",
        "error_rate_per_day": "Taxa de erro por dia",
        "p95_per_day": "Latência por dia, p95",
        "slowest_routes": "Rotas mais lentas (p95, ms)",
        "busiest_routes": "Rotas mais usadas (requisições)",
        "pool_wait_p95_ms": "Espera no pool, p95",
        "pool_hold_p95_ms": "Conexão retida, p95",
        "pool_timeouts": "Timeouts do pool",
        "loop_lag_p95_ms": "Atraso do event loop, p95",
        "loop_lag_max_ms": "Atraso do event loop, pior",
        "pool_wait_per_hour": "Espera no pool por hora, p95",
        "loop_lag_per_hour": "Atraso do event loop por hora, p95",
        "pool_wait_p95_per_day": "Espera no pool por dia, p95",
        "pool_hold_p95_per_day": "Conexão retida por dia, p95",
        "pool_timeouts_per_day": "Timeouts do pool por dia",
        "loop_lag_p95_per_day": "Atraso do event loop por dia, p95",
        "dep_p95_ms": "{name}: latência, p95",
        "dep_error_rate": "{name}: taxa de erro",
        "dep_p95_per_day": "{name}: latência por dia, p95",
        "task_performance": "Tarefas em segundo plano",
        "runs": "Execuções",
        "runs_per_hour": "Execuções por hora",
        "slowest_tasks": "Tarefas mais lentas (p95, ms)",
        "busiest_tasks": "Tarefas mais executadas (execuções)",
        "failing_tasks": "Tarefas com mais falhas (execuções)",
        "longest_waits": "Maior espera na fila (p95, ms)",
        "no_failures": "Nenhuma falha",
    },
}
"""Catalog key to text, per locale; keys may carry ``{placeholders}``."""

__all__: list[str] = ["OBSERVABILITY_TEXTS"]
