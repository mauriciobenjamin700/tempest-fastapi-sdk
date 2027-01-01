"""Django-admin-style management UI for FastAPI services.

Mount via :func:`make_admin_router`; register one :class:`AdminModel`
per SQLAlchemy model on the :class:`AdminSite` instance. The site
auto-derives list/detail views from the existing
:class:`tempest_fastapi_sdk.BaseRepository` so no extra controllers
are needed for read-only management.

Requires the ``[admin]`` optional extra (``jinja2`` +
``itsdangerous``). Authentication relies on
:class:`tempest_fastapi_sdk.db.BaseUserModel`: any user with
``is_admin=True`` may sign in.
"""

from tempest_fastapi_sdk.admin.actions import ActionHandler as ActionHandler
from tempest_fastapi_sdk.admin.actions import AdminAction as AdminAction
from tempest_fastapi_sdk.admin.actions import AdminActionContext as AdminActionContext
from tempest_fastapi_sdk.admin.actions import AdminActionResult as AdminActionResult
from tempest_fastapi_sdk.admin.actions import AdminCreateHandler as AdminCreateHandler
from tempest_fastapi_sdk.admin.actions import AdminSecret as AdminSecret
from tempest_fastapi_sdk.admin.actions import AnyActionHandler as AnyActionHandler
from tempest_fastapi_sdk.admin.actions import CreateHandlerFunc as CreateHandlerFunc
from tempest_fastapi_sdk.admin.actions import (
    SchemaActionHandler as SchemaActionHandler,
)
from tempest_fastapi_sdk.admin.actions import admin_action as admin_action
from tempest_fastapi_sdk.admin.actions import (
    resolve_admin_action as resolve_admin_action,
)
from tempest_fastapi_sdk.admin.auth import AdminAuthBackend as AdminAuthBackend
from tempest_fastapi_sdk.admin.auth import AdminAuthError as AdminAuthError
from tempest_fastapi_sdk.admin.auth import UserModelAuthBackend as UserModelAuthBackend
from tempest_fastapi_sdk.admin.blocks import (
    ADMIN_BLOCK_RELEASE_FAILED_EVENT as ADMIN_BLOCK_RELEASE_FAILED_EVENT,
)
from tempest_fastapi_sdk.admin.blocks import (
    ADMIN_BLOCK_RELEASED_EVENT as ADMIN_BLOCK_RELEASED_EVENT,
)
from tempest_fastapi_sdk.admin.config import (
    AdminCountStrategy as AdminCountStrategy,
)
from tempest_fastapi_sdk.admin.config import (
    AdminCountStrategyEnum as AdminCountStrategyEnum,
)
from tempest_fastapi_sdk.admin.config import AdminModel as AdminModel
from tempest_fastapi_sdk.admin.config import AdminRowScope as AdminRowScope
from tempest_fastapi_sdk.admin.config import (
    AdminRowScopeError as AdminRowScopeError,
)
from tempest_fastapi_sdk.admin.config import ChoiceSource as ChoiceSource
from tempest_fastapi_sdk.admin.config import EditValidator as EditValidator
from tempest_fastapi_sdk.admin.config import FieldRef as FieldRef
from tempest_fastapi_sdk.admin.config import Inline as Inline
from tempest_fastapi_sdk.admin.config import Lens as Lens
from tempest_fastapi_sdk.admin.config import OrderRef as OrderRef
from tempest_fastapi_sdk.admin.config import (
    ReadonlyFieldsFor as ReadonlyFieldsFor,
)
from tempest_fastapi_sdk.admin.config import RelatedCount as RelatedCount
from tempest_fastapi_sdk.admin.csv_import import (
    ADMIN_IMPORT_MAX_BYTES as ADMIN_IMPORT_MAX_BYTES,
)
from tempest_fastapi_sdk.admin.csv_import import (
    ADMIN_IMPORT_PREVIEW_MAX_AGE_SECONDS as ADMIN_IMPORT_PREVIEW_MAX_AGE_SECONDS,
)
from tempest_fastapi_sdk.admin.csv_import import (
    ADMIN_IMPORT_PREVIEW_ROWS as ADMIN_IMPORT_PREVIEW_ROWS,
)
from tempest_fastapi_sdk.admin.dashboard import MetricCard as MetricCard
from tempest_fastapi_sdk.admin.dashboard import MetricPartition as MetricPartition
from tempest_fastapi_sdk.admin.dashboard import MetricTrend as MetricTrend
from tempest_fastapi_sdk.admin.dashboard import MetricValue as MetricValue
from tempest_fastapi_sdk.admin.discovery import discover_models as discover_models
from tempest_fastapi_sdk.admin.email_verification import (
    SEND_EMAIL_VERIFICATION_ACTION as SEND_EMAIL_VERIFICATION_ACTION,
)
from tempest_fastapi_sdk.admin.email_verification import (
    make_send_email_verification_action as make_send_email_verification_action,
)
from tempest_fastapi_sdk.admin.i18n import ADMIN_LOCALES as ADMIN_LOCALES
from tempest_fastapi_sdk.admin.i18n import ADMIN_MESSAGES as ADMIN_MESSAGES
from tempest_fastapi_sdk.admin.i18n import (
    DEFAULT_ADMIN_LOCALE as DEFAULT_ADMIN_LOCALE,
)
from tempest_fastapi_sdk.admin.i18n import AdminLocale as AdminLocale
from tempest_fastapi_sdk.admin.i18n import admin_plural as admin_plural
from tempest_fastapi_sdk.admin.i18n import admin_text as admin_text
from tempest_fastapi_sdk.admin.impersonation import (
    ADMIN_IMPERSONATION_EVENT as ADMIN_IMPERSONATION_EVENT,
)
from tempest_fastapi_sdk.admin.impersonation import (
    ADMIN_IMPERSONATION_FAILED_EVENT as ADMIN_IMPERSONATION_FAILED_EVENT,
)
from tempest_fastapi_sdk.admin.impersonation import (
    ADMIN_IMPERSONATION_TTL as ADMIN_IMPERSONATION_TTL,
)
from tempest_fastapi_sdk.admin.impersonation import (
    IMPERSONATION_TOKEN_PLACEHOLDER as IMPERSONATION_TOKEN_PLACEHOLDER,
)
from tempest_fastapi_sdk.admin.impersonation import (
    AdminImpersonateAccount as AdminImpersonateAccount,
)
from tempest_fastapi_sdk.admin.impersonation import (
    AdminImpersonateHandler as AdminImpersonateHandler,
)
from tempest_fastapi_sdk.admin.impersonation import (
    make_jwt_impersonation_handler as make_jwt_impersonation_handler,
)
from tempest_fastapi_sdk.admin.location_map import BRLocationMap as BRLocationMap
from tempest_fastapi_sdk.admin.manual_payout import (
    MARK_PAID_ACTION as MARK_PAID_ACTION,
)
from tempest_fastapi_sdk.admin.manual_payout import (
    RECEIPT_CONTENT_TYPES as RECEIPT_CONTENT_TYPES,
)
from tempest_fastapi_sdk.admin.manual_payout import (
    REJECT_ACTION as REJECT_ACTION,
)
from tempest_fastapi_sdk.admin.manual_payout import (
    STATUS_LABELS as STATUS_LABELS,
)
from tempest_fastapi_sdk.admin.manual_payout import (
    make_mark_paid_action as make_mark_paid_action,
)
from tempest_fastapi_sdk.admin.manual_payout import (
    make_reject_action as make_reject_action,
)
from tempest_fastapi_sdk.admin.manual_payout import (
    manual_payout_admin as manual_payout_admin,
)
from tempest_fastapi_sdk.admin.mercado_pago_simulation import (
    DANGEROUS_TRANSITIONS as DANGEROUS_TRANSITIONS,
)
from tempest_fastapi_sdk.admin.mercado_pago_simulation import (
    DEFAULT_SIMULATION_TRANSITIONS as DEFAULT_SIMULATION_TRANSITIONS,
)
from tempest_fastapi_sdk.admin.mercado_pago_simulation import (
    SIMULATION_ACTION_LABELS as SIMULATION_ACTION_LABELS,
)
from tempest_fastapi_sdk.admin.mercado_pago_simulation import (
    SIMULATION_ACTION_PREFIX as SIMULATION_ACTION_PREFIX,
)
from tempest_fastapi_sdk.admin.mercado_pago_simulation import (
    mercado_pago_simulation_actions as mercado_pago_simulation_actions,
)
from tempest_fastapi_sdk.admin.metrics import DateRange as DateRange
from tempest_fastapi_sdk.admin.metrics import DateRangeError as DateRangeError
from tempest_fastapi_sdk.admin.metrics import DateRangeFilter as DateRangeFilter
from tempest_fastapi_sdk.admin.metrics import (
    DateRangeProblemEnum as DateRangeProblemEnum,
)
from tempest_fastapi_sdk.admin.metrics import MetricLevelEnum as MetricLevelEnum
from tempest_fastapi_sdk.admin.metrics import MetricsArea as MetricsArea
from tempest_fastapi_sdk.admin.metrics import MetricsAreaBinder as MetricsAreaBinder
from tempest_fastapi_sdk.admin.metrics import MetricsProvider as MetricsProvider
from tempest_fastapi_sdk.admin.metrics import Threshold as Threshold
from tempest_fastapi_sdk.admin.observability import (
    KeyedLatencyWindowSource as KeyedLatencyWindowSource,
)
from tempest_fastapi_sdk.admin.observability import (
    LatencyWindowSource as LatencyWindowSource,
)
from tempest_fastapi_sdk.admin.observability import day_steps as day_steps
from tempest_fastapi_sdk.admin.observability import hour_steps as hour_steps
from tempest_fastapi_sdk.admin.observability import (
    ranking_from_windows as ranking_from_windows,
)
from tempest_fastapi_sdk.admin.observability import (
    series_from_windows as series_from_windows,
)
from tempest_fastapi_sdk.admin.observability_areas import (
    api_history_area as api_history_area,
)
from tempest_fastapi_sdk.admin.observability_areas import (
    api_performance_area as api_performance_area,
)
from tempest_fastapi_sdk.admin.observability_areas import (
    resource_history_area as resource_history_area,
)
from tempest_fastapi_sdk.admin.observability_areas import runtime_area as runtime_area
from tempest_fastapi_sdk.admin.observability_tasks import (
    TASK_SCHEDULE_DELAY_KEY_NAME as TASK_SCHEDULE_DELAY_KEY_NAME,
)
from tempest_fastapi_sdk.admin.observability_tasks import (
    TASK_WAIT_KEY_NAME as TASK_WAIT_KEY_NAME,
)
from tempest_fastapi_sdk.admin.observability_tasks import (
    task_performance_area as task_performance_area,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminAccessPolicy as AdminAccessPolicy,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminActionPolicy as AdminActionPolicy,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum as AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.permissions import AdminSurfaceEnum as AdminSurfaceEnum
from tempest_fastapi_sdk.admin.permissions import (
    AdminSurfacePolicy as AdminSurfacePolicy,
)
from tempest_fastapi_sdk.admin.router import (
    ADMIN_SEARCH_MAX_QUERY_LENGTH as ADMIN_SEARCH_MAX_QUERY_LENGTH,
)
from tempest_fastapi_sdk.admin.router import (
    ADMIN_SEARCH_MAX_TERMS as ADMIN_SEARCH_MAX_TERMS,
)
from tempest_fastapi_sdk.admin.router import (
    ADMIN_SEARCH_RESULTS_PER_MODEL as ADMIN_SEARCH_RESULTS_PER_MODEL,
)
from tempest_fastapi_sdk.admin.router import make_admin_router as make_admin_router
from tempest_fastapi_sdk.admin.series import MetricSeries as MetricSeries
from tempest_fastapi_sdk.admin.series import MetricSeriesKind as MetricSeriesKind
from tempest_fastapi_sdk.admin.session import AdminLoginCSRF as AdminLoginCSRF
from tempest_fastapi_sdk.admin.session import AdminSession as AdminSession
from tempest_fastapi_sdk.admin.session import (
    AdminSessionRevocations as AdminSessionRevocations,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSubmissionNonces as AdminSubmissionNonces,
)
from tempest_fastapi_sdk.admin.session import SessionStore as SessionStore
from tempest_fastapi_sdk.admin.session import (
    SignedCookieSessionStore as SignedCookieSessionStore,
)
from tempest_fastapi_sdk.admin.session import (
    admin_credential_digest as admin_credential_digest,
)
from tempest_fastapi_sdk.admin.site import AdminSite as AdminSite
from tempest_fastapi_sdk.admin.sql_shell import SqlAudit as SqlAudit
from tempest_fastapi_sdk.admin.sql_shell import SqlAuditor as SqlAuditor
from tempest_fastapi_sdk.admin.sql_shell import SqlCapabilityEnum as SqlCapabilityEnum
from tempest_fastapi_sdk.admin.sql_shell import SqlResult as SqlResult
from tempest_fastapi_sdk.admin.sql_shell import SqlShellDenied as SqlShellDenied
from tempest_fastapi_sdk.admin.sql_shell import SqlShellError as SqlShellError
from tempest_fastapi_sdk.admin.sql_shell import SqlShellPolicy as SqlShellPolicy
from tempest_fastapi_sdk.admin.sql_shell import SqlShellService as SqlShellService
from tempest_fastapi_sdk.admin.sql_shell import SqlStatement as SqlStatement
from tempest_fastapi_sdk.admin.sql_shell import analyze_sql as analyze_sql
from tempest_fastapi_sdk.admin.storage import (
    DEFAULT_STORAGE_MAX_TEXT_BYTES as DEFAULT_STORAGE_MAX_TEXT_BYTES,
)
from tempest_fastapi_sdk.admin.storage import (
    DEFAULT_STORAGE_MAX_UPLOAD_BYTES as DEFAULT_STORAGE_MAX_UPLOAD_BYTES,
)
from tempest_fastapi_sdk.admin.storage import (
    DEFAULT_STORAGE_PAGE_SIZE as DEFAULT_STORAGE_PAGE_SIZE,
)
from tempest_fastapi_sdk.admin.storage import (
    STORAGE_KEY_MAX_BYTES as STORAGE_KEY_MAX_BYTES,
)
from tempest_fastapi_sdk.admin.storage import STORAGE_SPOOL_BYTES as STORAGE_SPOOL_BYTES
from tempest_fastapi_sdk.admin.storage import (
    STORAGE_STAT_CONCURRENCY as STORAGE_STAT_CONCURRENCY,
)
from tempest_fastapi_sdk.admin.storage import TEXT_MEDIA_TYPES as TEXT_MEDIA_TYPES
from tempest_fastapi_sdk.admin.storage import AdminStorageClient as AdminStorageClient
from tempest_fastapi_sdk.admin.storage import StorageBrowserError as StorageBrowserError
from tempest_fastapi_sdk.admin.storage import (
    StorageBrowserService as StorageBrowserService,
)
from tempest_fastapi_sdk.admin.storage import StorageCrumb as StorageCrumb
from tempest_fastapi_sdk.admin.storage import StorageEntry as StorageEntry
from tempest_fastapi_sdk.admin.storage import StorageListing as StorageListing
from tempest_fastapi_sdk.admin.storage import (
    StorageObjectMissingError as StorageObjectMissingError,
)
from tempest_fastapi_sdk.admin.storage import StorageObjectView as StorageObjectView
from tempest_fastapi_sdk.admin.storage import StoragePreviewEnum as StoragePreviewEnum
from tempest_fastapi_sdk.admin.storage import check_storage_key as check_storage_key
from tempest_fastapi_sdk.admin.storage import (
    guess_storage_content_type as guess_storage_content_type,
)
from tempest_fastapi_sdk.admin.storage import (
    normalize_storage_prefix as normalize_storage_prefix,
)
from tempest_fastapi_sdk.admin.storage import storage_preview_for as storage_preview_for
from tempest_fastapi_sdk.admin.tasks import ScheduledTask as ScheduledTask
from tempest_fastapi_sdk.admin.tasks import TaskPanelService as TaskPanelService
from tempest_fastapi_sdk.admin.tasks import TaskTrigger as TaskTrigger
from tempest_fastapi_sdk.admin.theme import AdminTheme as AdminTheme

__all__: list[str] = [
    "ADMIN_BLOCK_RELEASED_EVENT",
    "ADMIN_BLOCK_RELEASE_FAILED_EVENT",
    "ADMIN_IMPERSONATION_EVENT",
    "ADMIN_IMPERSONATION_FAILED_EVENT",
    "ADMIN_IMPERSONATION_TTL",
    "ADMIN_IMPORT_MAX_BYTES",
    "ADMIN_IMPORT_PREVIEW_MAX_AGE_SECONDS",
    "ADMIN_IMPORT_PREVIEW_ROWS",
    "ADMIN_LOCALES",
    "ADMIN_MESSAGES",
    "ADMIN_SEARCH_MAX_QUERY_LENGTH",
    "ADMIN_SEARCH_MAX_TERMS",
    "ADMIN_SEARCH_RESULTS_PER_MODEL",
    "DANGEROUS_TRANSITIONS",
    "DEFAULT_ADMIN_LOCALE",
    "DEFAULT_SIMULATION_TRANSITIONS",
    "DEFAULT_STORAGE_MAX_TEXT_BYTES",
    "DEFAULT_STORAGE_MAX_UPLOAD_BYTES",
    "DEFAULT_STORAGE_PAGE_SIZE",
    "IMPERSONATION_TOKEN_PLACEHOLDER",
    "MARK_PAID_ACTION",
    "RECEIPT_CONTENT_TYPES",
    "REJECT_ACTION",
    "SEND_EMAIL_VERIFICATION_ACTION",
    "SIMULATION_ACTION_LABELS",
    "SIMULATION_ACTION_PREFIX",
    "STATUS_LABELS",
    "STORAGE_KEY_MAX_BYTES",
    "STORAGE_SPOOL_BYTES",
    "STORAGE_STAT_CONCURRENCY",
    "TASK_SCHEDULE_DELAY_KEY_NAME",
    "TASK_WAIT_KEY_NAME",
    "TEXT_MEDIA_TYPES",
    "ActionHandler",
    "AdminAccessPolicy",
    "AdminAction",
    "AdminActionContext",
    "AdminActionPolicy",
    "AdminActionResult",
    "AdminAuthBackend",
    "AdminAuthError",
    "AdminCountStrategy",
    "AdminCountStrategyEnum",
    "AdminCreateHandler",
    "AdminImpersonateAccount",
    "AdminImpersonateHandler",
    "AdminLocale",
    "AdminLoginCSRF",
    "AdminModel",
    "AdminPermissionEnum",
    "AdminRowScope",
    "AdminRowScopeError",
    "AdminSecret",
    "AdminSession",
    "AdminSessionRevocations",
    "AdminSite",
    "AdminStorageClient",
    "AdminSubmissionNonces",
    "AdminSurfaceEnum",
    "AdminSurfacePolicy",
    "AdminTheme",
    "AnyActionHandler",
    "BRLocationMap",
    "ChoiceSource",
    "CreateHandlerFunc",
    "DateRange",
    "DateRangeError",
    "DateRangeFilter",
    "DateRangeProblemEnum",
    "EditValidator",
    "FieldRef",
    "Inline",
    "KeyedLatencyWindowSource",
    "LatencyWindowSource",
    "Lens",
    "MetricCard",
    "MetricLevelEnum",
    "MetricPartition",
    "MetricSeries",
    "MetricSeriesKind",
    "MetricTrend",
    "MetricValue",
    "MetricsArea",
    "MetricsAreaBinder",
    "MetricsProvider",
    "OrderRef",
    "ReadonlyFieldsFor",
    "RelatedCount",
    "ScheduledTask",
    "SchemaActionHandler",
    "SessionStore",
    "SignedCookieSessionStore",
    "SqlAudit",
    "SqlAuditor",
    "SqlCapabilityEnum",
    "SqlResult",
    "SqlShellDenied",
    "SqlShellError",
    "SqlShellPolicy",
    "SqlShellService",
    "SqlStatement",
    "StorageBrowserError",
    "StorageBrowserService",
    "StorageCrumb",
    "StorageEntry",
    "StorageListing",
    "StorageObjectMissingError",
    "StorageObjectView",
    "StoragePreviewEnum",
    "TaskPanelService",
    "TaskTrigger",
    "Threshold",
    "UserModelAuthBackend",
    "admin_action",
    "admin_credential_digest",
    "admin_plural",
    "admin_text",
    "analyze_sql",
    "api_history_area",
    "api_performance_area",
    "check_storage_key",
    "day_steps",
    "discover_models",
    "guess_storage_content_type",
    "hour_steps",
    "make_admin_router",
    "make_jwt_impersonation_handler",
    "make_mark_paid_action",
    "make_reject_action",
    "make_send_email_verification_action",
    "manual_payout_admin",
    "mercado_pago_simulation_actions",
    "normalize_storage_prefix",
    "ranking_from_windows",
    "resolve_admin_action",
    "resource_history_area",
    "runtime_area",
    "series_from_windows",
    "storage_preview_for",
    "task_performance_area",
]
