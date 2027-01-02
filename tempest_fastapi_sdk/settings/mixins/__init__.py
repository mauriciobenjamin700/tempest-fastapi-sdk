"""Composable settings mixins covering common service dependencies.

Each mixin is a fully-typed Pydantic model with sensible defaults so
projects can opt in by listing the mixins they need alongside their
own concrete ``Settings`` class:

    class Settings(DatabaseSettings, RedisSettings, BaseAppSettings):
        ...

Every mixin inherits :class:`BaseAppSettings` (not raw
``pydantic_settings.BaseSettings``), so each one carries the canonical
``model_config`` — ``env_file=".env"``, ``extra="ignore"``,
``case_sensitive=True`` — materialized on its own class. This makes the
*value* of ``.env`` loading independent of mixin ordering: pydantic
materializes a *complete* ``model_config`` onto every settings class,
so a mixin listed before ``BaseAppSettings`` would otherwise overwrite
the whole config (resetting ``env_file`` to ``None``) even though it
never declared that key. Inheriting ``BaseAppSettings`` keeps ``.env``
in the materialized config no matter where the mixin sits.

Because the mixins now subclass ``BaseAppSettings``, ``BaseAppSettings``
**must be the last base** of the composed ``Settings``. Listing it
before any mixin violates Python's C3 linearization (a base cannot
precede its own subclass) and raises ``TypeError: Cannot create a
consistent method resolution order (MRO)`` at import — so keep
``BaseAppSettings`` at the end of the bases, as shown above.

Every field carries ``title``, ``description`` and ``examples`` so
JSON-Schema consumers (FastAPI ``/docs``, ``/redoc``, IDE tooling,
``pydantic.model_json_schema()``) render rich metadata out of the
box.

The mixins live in private submodules grouped by family (``_core``,
``_data``, ``_email``, ``_push``, ``_messaging``, ``_auth``, ``_storage``,
``_backup``, ``_session``, ``_genai``, ``_payments``, ``_hostbridge``), with the shared
constants and helpers in ``_shared``. This package re-exports every public
name the single ``mixins.py`` module defined, so
``from tempest_fastapi_sdk.settings.mixins import AuthSettings`` keeps
working. The SDK names that module merely imported (``BaseAppSettings``,
the ``*Kwargs`` typed dicts and the other helpers below) stay importable
from here too, as they were when ``mixins`` was one file; their canonical
homes are the modules they come from.
"""

from __future__ import annotations

from tempest_fastapi_sdk.core.deprecation import find_deprecation as find_deprecation
from tempest_fastapi_sdk.core.deprecation import warn_deprecated as warn_deprecated
from tempest_fastapi_sdk.core.docs_locale import (
    DEFAULT_DOCS_LOCALE as DEFAULT_DOCS_LOCALE,
)
from tempest_fastapi_sdk.core.docs_locale import DocsLocale as DocsLocale
from tempest_fastapi_sdk.core.docs_locale import (
    normalize_docs_locale as normalize_docs_locale,
)
from tempest_fastapi_sdk.core.enums import BaseStrEnum as BaseStrEnum
from tempest_fastapi_sdk.core.logging import (
    DEFAULT_LOG_BACKUP_COUNT as DEFAULT_LOG_BACKUP_COUNT,
)
from tempest_fastapi_sdk.core.logging import (
    DEFAULT_LOG_MAX_BYTES as DEFAULT_LOG_MAX_BYTES,
)
from tempest_fastapi_sdk.core.logging import (
    validate_rotate_when as validate_rotate_when,
)
from tempest_fastapi_sdk.settings.base import BaseAppSettings as BaseAppSettings
from tempest_fastapi_sdk.settings.base import (
    DeprecatedEnvAliasesSettingsSource as DeprecatedEnvAliasesSettingsSource,
)
from tempest_fastapi_sdk.settings.kwargs import AnthropicKwargs as AnthropicKwargs
from tempest_fastapi_sdk.settings.kwargs import BackupKwargs as BackupKwargs
from tempest_fastapi_sdk.settings.kwargs import DatabaseKwargs as DatabaseKwargs
from tempest_fastapi_sdk.settings.kwargs import DeepSeekKwargs as DeepSeekKwargs
from tempest_fastapi_sdk.settings.kwargs import DeferredJWTKwargs as DeferredJWTKwargs
from tempest_fastapi_sdk.settings.kwargs import EmailKwargs as EmailKwargs
from tempest_fastapi_sdk.settings.kwargs import FirebaseKwargs as FirebaseKwargs
from tempest_fastapi_sdk.settings.kwargs import GeminiKwargs as GeminiKwargs
from tempest_fastapi_sdk.settings.kwargs import GitHubOAuthKwargs as GitHubOAuthKwargs
from tempest_fastapi_sdk.settings.kwargs import GoogleOAuthKwargs as GoogleOAuthKwargs
from tempest_fastapi_sdk.settings.kwargs import HostBridgeKwargs as HostBridgeKwargs
from tempest_fastapi_sdk.settings.kwargs import HostedGenAIKwargs as HostedGenAIKwargs
from tempest_fastapi_sdk.settings.kwargs import HTTPClientKwargs as HTTPClientKwargs
from tempest_fastapi_sdk.settings.kwargs import JWTKwargs as JWTKwargs
from tempest_fastapi_sdk.settings.kwargs import KafkaKwargs as KafkaKwargs
from tempest_fastapi_sdk.settings.kwargs import LocalStorageKwargs as LocalStorageKwargs
from tempest_fastapi_sdk.settings.kwargs import LoggingKwargs as LoggingKwargs
from tempest_fastapi_sdk.settings.kwargs import OpenAIKwargs as OpenAIKwargs
from tempest_fastapi_sdk.settings.kwargs import OpenAISpeechKwargs as OpenAISpeechKwargs
from tempest_fastapi_sdk.settings.kwargs import (
    QueryWarningKwargs as QueryWarningKwargs,
)
from tempest_fastapi_sdk.settings.kwargs import RedisKwargs as RedisKwargs
from tempest_fastapi_sdk.settings.kwargs import (
    RemoteHostBridgeKwargs as RemoteHostBridgeKwargs,
)
from tempest_fastapi_sdk.settings.kwargs import StorageKwargs as StorageKwargs
from tempest_fastapi_sdk.settings.kwargs import UploadKwargs as UploadKwargs
from tempest_fastapi_sdk.settings.kwargs import VisibilityKwargs as VisibilityKwargs
from tempest_fastapi_sdk.settings.kwargs import WebPushKwargs as WebPushKwargs
from tempest_fastapi_sdk.settings.mixins._auth import AuthSettings as AuthSettings
from tempest_fastapi_sdk.settings.mixins._auth import OAuthSettings as OAuthSettings
from tempest_fastapi_sdk.settings.mixins._backup import (
    BackupSettings as BackupSettings,
)
from tempest_fastapi_sdk.settings.mixins._core import (
    EnvironmentSettings as EnvironmentSettings,
)
from tempest_fastapi_sdk.settings.mixins._core import LogSettings as LogSettings
from tempest_fastapi_sdk.settings.mixins._core import ServerSettings as ServerSettings
from tempest_fastapi_sdk.settings.mixins._data import CORSSettings as CORSSettings
from tempest_fastapi_sdk.settings.mixins._data import (
    DatabaseSettings as DatabaseSettings,
)
from tempest_fastapi_sdk.settings.mixins._data import JWTSettings as JWTSettings
from tempest_fastapi_sdk.settings.mixins._data import (
    RabbitMQSettings as RabbitMQSettings,
)
from tempest_fastapi_sdk.settings.mixins._data import RedisSettings as RedisSettings
from tempest_fastapi_sdk.settings.mixins._email import EmailSettings as EmailSettings
from tempest_fastapi_sdk.settings.mixins._email import TokenSettings as TokenSettings
from tempest_fastapi_sdk.settings.mixins._email import UploadSettings as UploadSettings
from tempest_fastapi_sdk.settings.mixins._genai import GenAISettings as GenAISettings
from tempest_fastapi_sdk.settings.mixins._genai import (
    HostedGenAISettings as HostedGenAISettings,
)
from tempest_fastapi_sdk.settings.mixins._hostbridge import (
    HostBridgeSettings as HostBridgeSettings,
)
from tempest_fastapi_sdk.settings.mixins._messaging import (
    KafkaSaslMechanismEnum as KafkaSaslMechanismEnum,
)
from tempest_fastapi_sdk.settings.mixins._messaging import (
    KafkaSecurityProtocolEnum as KafkaSecurityProtocolEnum,
)
from tempest_fastapi_sdk.settings.mixins._messaging import (
    KafkaSettings as KafkaSettings,
)
from tempest_fastapi_sdk.settings.mixins._messaging import (
    TaskIQSettings as TaskIQSettings,
)
from tempest_fastapi_sdk.settings.mixins._payments import (
    MercadoPagoSettings as MercadoPagoSettings,
)
from tempest_fastapi_sdk.settings.mixins._payments import (
    OpenPixSettings as OpenPixSettings,
)
from tempest_fastapi_sdk.settings.mixins._payments import (
    RevenueCatSettings as RevenueCatSettings,
)
from tempest_fastapi_sdk.settings.mixins._push import (
    FirebaseSettings as FirebaseSettings,
)
from tempest_fastapi_sdk.settings.mixins._push import PushSettings as PushSettings
from tempest_fastapi_sdk.settings.mixins._push import WebPushSettings as WebPushSettings
from tempest_fastapi_sdk.settings.mixins._session import (
    SessionCookieDeleteKwargs as SessionCookieDeleteKwargs,
)
from tempest_fastapi_sdk.settings.mixins._session import (
    SessionCookieKwargs as SessionCookieKwargs,
)
from tempest_fastapi_sdk.settings.mixins._session import (
    SessionCookieSameSite as SessionCookieSameSite,
)
from tempest_fastapi_sdk.settings.mixins._session import (
    SessionSettings as SessionSettings,
)
from tempest_fastapi_sdk.settings.mixins._session import (
    WebSocketSettings as WebSocketSettings,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    AUTH_EMAIL_LINK_FIELDS as AUTH_EMAIL_LINK_FIELDS,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    DEFAULT_LOCAL_MAX_UPLOAD_BYTES as DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX as DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    DEV_LOCAL_STORAGE_SIGNING_SECRET as DEV_LOCAL_STORAGE_SIGNING_SECRET,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    SPOOFABLE_IP_HEADERS as SPOOFABLE_IP_HEADERS,
)
from tempest_fastapi_sdk.settings.mixins._shared import AppEnvironment as AppEnvironment
from tempest_fastapi_sdk.settings.mixins._shared import (
    email_link_violation as email_link_violation,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    is_reserved_domain as is_reserved_domain,
)
from tempest_fastapi_sdk.settings.mixins._storage import (
    StorageSettings as StorageSettings,
)
from tempest_fastapi_sdk.settings.storage_credential import (
    StorageBucketCredential as StorageBucketCredential,
)
from tempest_fastapi_sdk.utils.vapid import check_vapid_subject as check_vapid_subject

__all__: list[str] = [
    "AUTH_EMAIL_LINK_FIELDS",
    "DEFAULT_LOCAL_MAX_UPLOAD_BYTES",
    "DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX",
    "DEV_LOCAL_STORAGE_SIGNING_SECRET",
    "SPOOFABLE_IP_HEADERS",
    "AppEnvironment",
    "AuthSettings",
    "BackupSettings",
    "CORSSettings",
    "DatabaseSettings",
    "EmailSettings",
    "EnvironmentSettings",
    "FirebaseSettings",
    "GenAISettings",
    "HostBridgeSettings",
    "HostedGenAISettings",
    "JWTSettings",
    "KafkaSaslMechanismEnum",
    "KafkaSecurityProtocolEnum",
    "KafkaSettings",
    "LogSettings",
    "MercadoPagoSettings",
    "OAuthSettings",
    "OpenPixSettings",
    "PushSettings",
    "QueryWarningKwargs",
    "RabbitMQSettings",
    "RedisSettings",
    "RevenueCatSettings",
    "ServerSettings",
    "SessionCookieDeleteKwargs",
    "SessionCookieKwargs",
    "SessionCookieSameSite",
    "SessionSettings",
    "StorageSettings",
    "TaskIQSettings",
    "TokenSettings",
    "UploadSettings",
    "WebPushSettings",
    "WebSocketSettings",
    "email_link_violation",
    "is_reserved_domain",
]
