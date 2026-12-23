"""Reusable FastAPI routers shipped with the SDK."""

from tempest_fastapi_sdk.api.routers.health import (
    HealthCheck as HealthCheck,
)
from tempest_fastapi_sdk.api.routers.health import (
    make_health_router as make_health_router,
)
from tempest_fastapi_sdk.api.routers.latency import (
    DEFAULT_LATENCY_REPORT_MINUTES as DEFAULT_LATENCY_REPORT_MINUTES,
)
from tempest_fastapi_sdk.api.routers.latency import (
    LOOP_LAG_REPORT_KEY as LOOP_LAG_REPORT_KEY,
)
from tempest_fastapi_sdk.api.routers.latency import (
    DependencyLatencySchema as DependencyLatencySchema,
)
from tempest_fastapi_sdk.api.routers.latency import (
    LatencyReportSchema as LatencyReportSchema,
)
from tempest_fastapi_sdk.api.routers.latency import (
    LatencySeriesSchema as LatencySeriesSchema,
)
from tempest_fastapi_sdk.api.routers.latency import (
    RouteLatencySchema as RouteLatencySchema,
)
from tempest_fastapi_sdk.api.routers.latency import (
    make_latency_router as make_latency_router,
)
from tempest_fastapi_sdk.api.routers.logs import (
    DEFAULT_MAX_RECORDS_PER_FILE as DEFAULT_MAX_RECORDS_PER_FILE,
)
from tempest_fastapi_sdk.api.routers.logs import (
    LogReadResult as LogReadResult,
)
from tempest_fastapi_sdk.api.routers.logs import (
    LogSource as LogSource,
)
from tempest_fastapi_sdk.api.routers.logs import (
    clear_log_files as clear_log_files,
)
from tempest_fastapi_sdk.api.routers.logs import (
    is_log_dir_unset as is_log_dir_unset,
)
from tempest_fastapi_sdk.api.routers.logs import (
    make_logs_router as make_logs_router,
)
from tempest_fastapi_sdk.api.routers.logs import (
    read_log_entries as read_log_entries,
)
from tempest_fastapi_sdk.api.routers.logs import (
    render_entries_json as render_entries_json,
)
from tempest_fastapi_sdk.api.routers.logs import (
    render_entries_markdown as render_entries_markdown,
)
from tempest_fastapi_sdk.api.routers.logs import (
    rotated_log_files as rotated_log_files,
)
from tempest_fastapi_sdk.api.routers.metrics import (
    DEFAULT_LATENCY_BUCKETS as DEFAULT_LATENCY_BUCKETS,
)
from tempest_fastapi_sdk.api.routers.metrics import (
    BusinessMetrics as BusinessMetrics,
)
from tempest_fastapi_sdk.api.routers.metrics import (
    PrometheusMiddleware as PrometheusMiddleware,
)
from tempest_fastapi_sdk.api.routers.metrics import (
    make_prometheus_registry as make_prometheus_registry,
)
from tempest_fastapi_sdk.api.routers.metrics import (
    make_prometheus_router as make_prometheus_router,
)
from tempest_fastapi_sdk.api.routers.tool_spec import (
    make_tool_spec_router as make_tool_spec_router,
)

__all__: list[str] = [
    "DEFAULT_LATENCY_BUCKETS",
    "DEFAULT_LATENCY_REPORT_MINUTES",
    "DEFAULT_MAX_RECORDS_PER_FILE",
    "LOOP_LAG_REPORT_KEY",
    "BusinessMetrics",
    "DependencyLatencySchema",
    "HealthCheck",
    "LatencyReportSchema",
    "LatencySeriesSchema",
    "LogReadResult",
    "LogSource",
    "PrometheusMiddleware",
    "RouteLatencySchema",
    "clear_log_files",
    "is_log_dir_unset",
    "make_health_router",
    "make_latency_router",
    "make_logs_router",
    "make_prometheus_registry",
    "make_prometheus_router",
    "make_tool_spec_router",
    "read_log_entries",
    "render_entries_json",
    "render_entries_markdown",
    "rotated_log_files",
]
