"""Application settings primitives exposed at module level.

Re-exports follow the PEP 484 ``from x import Y as Y`` explicit
re-export form **in addition to** ``__all__`` — this is the union
of the two patterns recognized by every type-checker (mypy, pyright,
pylance, basedpyright) without requiring a project-level
``pyrightconfig.json``. Consumers can rely on
``from tempest_fastapi_sdk.settings import AuthSettings`` with no
"private import usage" / "X is not exported from module Y"
complaint from any IDE.
"""

from tempest_fastapi_sdk.settings.alerts import AlertKwargs as AlertKwargs
from tempest_fastapi_sdk.settings.alerts import AlertSettings as AlertSettings
from tempest_fastapi_sdk.settings.alerts import EmailAlertKwargs as EmailAlertKwargs
from tempest_fastapi_sdk.settings.apify import ApifyHttpKwargs as ApifyHttpKwargs
from tempest_fastapi_sdk.settings.apify import ApifySettings as ApifySettings
from tempest_fastapi_sdk.settings.base import (
    ENV_ALIASES_STRICT_VAR as ENV_ALIASES_STRICT_VAR,
)
from tempest_fastapi_sdk.settings.base import AppSettingsMeta as AppSettingsMeta
from tempest_fastapi_sdk.settings.base import BaseAppSettings as BaseAppSettings
from tempest_fastapi_sdk.settings.base import (
    DeprecatedEnvAliasesSettingsSource as DeprecatedEnvAliasesSettingsSource,
)
from tempest_fastapi_sdk.settings.base import EnvAliasConverter as EnvAliasConverter
from tempest_fastapi_sdk.settings.base import (
    reject_conflicting_env_aliases as reject_conflicting_env_aliases,
)
from tempest_fastapi_sdk.settings.gmaps_scraper import (
    GmapsScraperHTTPKwargs as GmapsScraperHTTPKwargs,
)
from tempest_fastapi_sdk.settings.gmaps_scraper import (
    GmapsScraperSettings as GmapsScraperSettings,
)
from tempest_fastapi_sdk.settings.google_drive import (
    GoogleDriveOAuthStorageKwargs as GoogleDriveOAuthStorageKwargs,
)
from tempest_fastapi_sdk.settings.google_drive import (
    GoogleDriveSettings as GoogleDriveSettings,
)
from tempest_fastapi_sdk.settings.google_drive import (
    GoogleDriveStorageKwargs as GoogleDriveStorageKwargs,
)
from tempest_fastapi_sdk.settings.google_places import (
    GooglePlacesHTTPKwargs as GooglePlacesHTTPKwargs,
)
from tempest_fastapi_sdk.settings.google_places import (
    GooglePlacesSettings as GooglePlacesSettings,
)
from tempest_fastapi_sdk.settings.instagram import (
    InstagramHTTPKwargs as InstagramHTTPKwargs,
)
from tempest_fastapi_sdk.settings.instagram import (
    InstagramOAuthKwargs as InstagramOAuthKwargs,
)
from tempest_fastapi_sdk.settings.instagram import (
    InstagramSettings as InstagramSettings,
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
from tempest_fastapi_sdk.settings.linkedin import (
    LinkedInHTTPKwargs as LinkedInHTTPKwargs,
)
from tempest_fastapi_sdk.settings.linkedin import (
    LinkedInOAuthKwargs as LinkedInOAuthKwargs,
)
from tempest_fastapi_sdk.settings.linkedin import (
    LinkedInSettings as LinkedInSettings,
)
from tempest_fastapi_sdk.settings.mixins import (
    SPOOFABLE_IP_HEADERS as SPOOFABLE_IP_HEADERS,
)
from tempest_fastapi_sdk.settings.mixins import AppEnvironment as AppEnvironment
from tempest_fastapi_sdk.settings.mixins import AuthSettings as AuthSettings
from tempest_fastapi_sdk.settings.mixins import BackupSettings as BackupSettings
from tempest_fastapi_sdk.settings.mixins import CORSSettings as CORSSettings
from tempest_fastapi_sdk.settings.mixins import DatabaseSettings as DatabaseSettings
from tempest_fastapi_sdk.settings.mixins import EmailSettings as EmailSettings
from tempest_fastapi_sdk.settings.mixins import (
    EnvironmentSettings as EnvironmentSettings,
)
from tempest_fastapi_sdk.settings.mixins import FirebaseSettings as FirebaseSettings
from tempest_fastapi_sdk.settings.mixins import GenAISettings as GenAISettings
from tempest_fastapi_sdk.settings.mixins import (
    HostBridgeSettings as HostBridgeSettings,
)
from tempest_fastapi_sdk.settings.mixins import (
    HostedGenAISettings as HostedGenAISettings,
)
from tempest_fastapi_sdk.settings.mixins import JWTSettings as JWTSettings
from tempest_fastapi_sdk.settings.mixins import (
    KafkaSaslMechanismEnum as KafkaSaslMechanismEnum,
)
from tempest_fastapi_sdk.settings.mixins import (
    KafkaSecurityProtocolEnum as KafkaSecurityProtocolEnum,
)
from tempest_fastapi_sdk.settings.mixins import KafkaSettings as KafkaSettings
from tempest_fastapi_sdk.settings.mixins import LogSettings as LogSettings
from tempest_fastapi_sdk.settings.mixins import (
    MercadoPagoSettings as MercadoPagoSettings,
)
from tempest_fastapi_sdk.settings.mixins import OAuthSettings as OAuthSettings
from tempest_fastapi_sdk.settings.mixins import OpenPixSettings as OpenPixSettings
from tempest_fastapi_sdk.settings.mixins import PushSettings as PushSettings
from tempest_fastapi_sdk.settings.mixins import RabbitMQSettings as RabbitMQSettings
from tempest_fastapi_sdk.settings.mixins import RedisSettings as RedisSettings
from tempest_fastapi_sdk.settings.mixins import (
    RevenueCatSettings as RevenueCatSettings,
)
from tempest_fastapi_sdk.settings.mixins import ServerSettings as ServerSettings
from tempest_fastapi_sdk.settings.mixins import (
    SessionCookieDeleteKwargs as SessionCookieDeleteKwargs,
)
from tempest_fastapi_sdk.settings.mixins import (
    SessionCookieKwargs as SessionCookieKwargs,
)
from tempest_fastapi_sdk.settings.mixins import (
    SessionCookieSameSite as SessionCookieSameSite,
)
from tempest_fastapi_sdk.settings.mixins import SessionSettings as SessionSettings
from tempest_fastapi_sdk.settings.mixins import StorageSettings as StorageSettings
from tempest_fastapi_sdk.settings.mixins import TaskIQSettings as TaskIQSettings
from tempest_fastapi_sdk.settings.mixins import TokenSettings as TokenSettings
from tempest_fastapi_sdk.settings.mixins import UploadSettings as UploadSettings
from tempest_fastapi_sdk.settings.mixins import WebPushSettings as WebPushSettings
from tempest_fastapi_sdk.settings.mixins import WebSocketSettings as WebSocketSettings
from tempest_fastapi_sdk.settings.sentry import SentrySettings as SentrySettings
from tempest_fastapi_sdk.settings.storage_credential import (
    StorageBucketCredential as StorageBucketCredential,
)
from tempest_fastapi_sdk.settings.version import (
    read_project_version as read_project_version,
)
from tempest_fastapi_sdk.settings.zap import ZapHttpKwargs as ZapHttpKwargs
from tempest_fastapi_sdk.settings.zap import ZapSettings as ZapSettings

__all__: list[str] = [
    "ENV_ALIASES_STRICT_VAR",
    "SPOOFABLE_IP_HEADERS",
    "AlertKwargs",
    "AlertSettings",
    "AnthropicKwargs",
    "ApifyHttpKwargs",
    "ApifySettings",
    "AppEnvironment",
    "AppSettingsMeta",
    "AuthSettings",
    "BackupKwargs",
    "BackupSettings",
    "BaseAppSettings",
    "CORSSettings",
    "DatabaseKwargs",
    "DatabaseSettings",
    "DeepSeekKwargs",
    "DeferredJWTKwargs",
    "DeprecatedEnvAliasesSettingsSource",
    "EmailAlertKwargs",
    "EmailKwargs",
    "EmailSettings",
    "EnvAliasConverter",
    "EnvironmentSettings",
    "FirebaseKwargs",
    "FirebaseSettings",
    "GeminiKwargs",
    "GenAISettings",
    "GitHubOAuthKwargs",
    "GmapsScraperHTTPKwargs",
    "GmapsScraperSettings",
    "GoogleDriveOAuthStorageKwargs",
    "GoogleDriveSettings",
    "GoogleDriveStorageKwargs",
    "GoogleOAuthKwargs",
    "GooglePlacesHTTPKwargs",
    "GooglePlacesSettings",
    "HTTPClientKwargs",
    "HostBridgeKwargs",
    "HostBridgeSettings",
    "HostedGenAIKwargs",
    "HostedGenAISettings",
    "InstagramHTTPKwargs",
    "InstagramOAuthKwargs",
    "InstagramSettings",
    "JWTKwargs",
    "JWTSettings",
    "KafkaKwargs",
    "KafkaSaslMechanismEnum",
    "KafkaSecurityProtocolEnum",
    "KafkaSettings",
    "LinkedInHTTPKwargs",
    "LinkedInOAuthKwargs",
    "LinkedInSettings",
    "LocalStorageKwargs",
    "LogSettings",
    "LoggingKwargs",
    "MercadoPagoSettings",
    "OAuthSettings",
    "OpenAIKwargs",
    "OpenAISpeechKwargs",
    "OpenPixSettings",
    "PushSettings",
    "QueryWarningKwargs",
    "RabbitMQSettings",
    "RedisKwargs",
    "RedisSettings",
    "RemoteHostBridgeKwargs",
    "RevenueCatSettings",
    "SentrySettings",
    "ServerSettings",
    "SessionCookieDeleteKwargs",
    "SessionCookieKwargs",
    "SessionCookieSameSite",
    "SessionSettings",
    "StorageBucketCredential",
    "StorageKwargs",
    "StorageSettings",
    "TaskIQSettings",
    "TokenSettings",
    "UploadKwargs",
    "UploadSettings",
    "VisibilityKwargs",
    "WebPushKwargs",
    "WebPushSettings",
    "WebSocketSettings",
    "ZapHttpKwargs",
    "ZapSettings",
    "read_project_version",
    "reject_conflicting_env_aliases",
]
