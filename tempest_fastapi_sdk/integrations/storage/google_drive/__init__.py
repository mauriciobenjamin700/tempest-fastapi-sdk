"""Google Drive: upload files into a shared folder as an ``UploadUtils`` backend.

.. code-block:: python

    from tempest_fastapi_sdk.utils import UploadUtils
    from tempest_fastapi_sdk.integrations.storage.google_drive import (
        GoogleDriveUploadStorage,
    )

    storage = GoogleDriveUploadStorage.from_service_account(
        **settings.google_drive_kwargs()
    )
    uploads = UploadUtils(backend=storage)

Three pieces, each written from Google's documentation (the URL is in every
module docstring; the suite checks the requests on the wire against an
``httpx.MockTransport``, and a live test runs only when a real service
account is configured):

- **auth** -- :class:`ServiceAccountTokenProvider`, the JWT bearer grant of a
  service account (``RS256`` over ``pyjwt`` + ``cryptography``), cached and
  refreshed under a lock, behind the :class:`AccessTokenProvider` protocol.
- **client** -- :class:`GoogleDriveClient`, the Drive API v3 calls the
  backend needs, with the resumable upload protocol and retries.
- **storage** -- :class:`GoogleDriveUploadStorage`, the
  :class:`~tempest_fastapi_sdk.utils.UploadStorage` implementation: the
  key lives in ``appProperties``, a repeated key replaces the content of the
  same file, and ``presigned_url`` raises
  :class:`~tempest_fastapi_sdk.exceptions.PresignedUrlUnsupportedException`.

Requires the ``[google-drive]`` extra (``pyjwt`` and ``cryptography``;
``httpx`` is a base dependency).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    ASSERTION_LIFETIME_SECONDS as ASSERTION_LIFETIME_SECONDS,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    DRIVE_FILE_SCOPE as DRIVE_FILE_SCOPE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    DRIVE_SCOPE as DRIVE_SCOPE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    GOOGLE_DRIVE_EXTRA_HINT as GOOGLE_DRIVE_EXTRA_HINT,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    GOOGLE_TOKEN_URI as GOOGLE_TOKEN_URI,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    JWT_BEARER_GRANT_TYPE as JWT_BEARER_GRANT_TYPE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    OAUTH_REFRESH_GRANT_TYPE as OAUTH_REFRESH_GRANT_TYPE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    TOKEN_REFRESH_MARGIN_SECONDS as TOKEN_REFRESH_MARGIN_SECONDS,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    AccessTokenProvider as AccessTokenProvider,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    GoogleDriveSettingsProtocol as GoogleDriveSettingsProtocol,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    OAuthRefreshTokenProvider as OAuthRefreshTokenProvider,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    ServiceAccountCredentials as ServiceAccountCredentials,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    ServiceAccountTokenProvider as ServiceAccountTokenProvider,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    build_token_provider as build_token_provider,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    token_provider_from_settings as token_provider_from_settings,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    DEFAULT_HTTP_TIMEOUT_SECONDS as DEFAULT_HTTP_TIMEOUT_SECONDS,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    DEFAULT_MAX_RETRIES as DEFAULT_MAX_RETRIES,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    DEFAULT_UPLOAD_CHUNK_SIZE as DEFAULT_UPLOAD_CHUNK_SIZE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    DRIVE_API_BASE_URL as DRIVE_API_BASE_URL,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    DRIVE_FOLDER_MIME_TYPE as DRIVE_FOLDER_MIME_TYPE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    DRIVE_UPLOAD_BASE_URL as DRIVE_UPLOAD_BASE_URL,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    FILE_FIELDS as FILE_FIELDS,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    RATE_LIMIT_REASONS as RATE_LIMIT_REASONS,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    RESUME_INCOMPLETE as RESUME_INCOMPLETE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    RETRY_AFTER_STATUSES as RETRY_AFTER_STATUSES,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    RETRYABLE_STATUSES as RETRYABLE_STATUSES,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    UPLOAD_CHUNK_GRANULARITY as UPLOAD_CHUNK_GRANULARITY,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    UPLOAD_SESSION_NOT_FOUND_REASON as UPLOAD_SESSION_NOT_FOUND_REASON,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    GoogleDriveClient as GoogleDriveClient,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    GoogleDriveFile as GoogleDriveFile,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.client import (
    escape_query_value as escape_query_value,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.storage import (
    APP_PROPERTY_MAX_BYTES as APP_PROPERTY_MAX_BYTES,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.storage import (
    GOOGLE_DRIVE_BACKEND as GOOGLE_DRIVE_BACKEND,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.storage import (
    TEMPEST_KEY_PROPERTY as TEMPEST_KEY_PROPERTY,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.storage import (
    GoogleDriveUploadStorage as GoogleDriveUploadStorage,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        DEFAULT_CONNECT_TIMEOUT_SECONDS as DEFAULT_CONNECT_TIMEOUT_SECONDS,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        DEFAULT_STATE_COOKIE_NAME as DEFAULT_STATE_COOKIE_NAME,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        DEFAULT_STATE_TTL_SECONDS as DEFAULT_STATE_TTL_SECONDS,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        GOOGLE_DRIVE_PROVIDER_KEY as GOOGLE_DRIVE_PROVIDER_KEY,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        GoogleDriveConnectResponseSchema as GoogleDriveConnectResponseSchema,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        PKCEPair as PKCEPair,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        build_google_drive_authorize_url as build_google_drive_authorize_url,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        exchange_google_drive_code as exchange_google_drive_code,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        generate_pkce_pair as generate_pkce_pair,
    )
    from tempest_fastapi_sdk.integrations.storage.google_drive.oauth import (
        make_google_drive_connect_router as make_google_drive_connect_router,
    )

_LAZY_OAUTH_NAMES: frozenset[str] = frozenset(
    {
        "DEFAULT_CONNECT_TIMEOUT_SECONDS",
        "DEFAULT_STATE_COOKIE_NAME",
        "DEFAULT_STATE_TTL_SECONDS",
        "GOOGLE_DRIVE_PROVIDER_KEY",
        "GoogleDriveConnectResponseSchema",
        "PKCEPair",
        "build_google_drive_authorize_url",
        "exchange_google_drive_code",
        "generate_pkce_pair",
        "make_google_drive_connect_router",
    }
)

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Resolve OAuth helpers lazily so importing this package avoids FastAPI."""
        if name in _LAZY_OAUTH_NAMES:
            from importlib import import_module

            value = getattr(import_module(f"{__name__}.oauth"), name)
            globals()[name] = value
            return value
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List exported names, lazy OAuth helpers included."""
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "APP_PROPERTY_MAX_BYTES",
    "ASSERTION_LIFETIME_SECONDS",
    "DEFAULT_CONNECT_TIMEOUT_SECONDS",
    "DEFAULT_HTTP_TIMEOUT_SECONDS",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_STATE_COOKIE_NAME",
    "DEFAULT_STATE_TTL_SECONDS",
    "DEFAULT_UPLOAD_CHUNK_SIZE",
    "DRIVE_API_BASE_URL",
    "DRIVE_FILE_SCOPE",
    "DRIVE_FOLDER_MIME_TYPE",
    "DRIVE_SCOPE",
    "DRIVE_UPLOAD_BASE_URL",
    "FILE_FIELDS",
    "GOOGLE_DRIVE_BACKEND",
    "GOOGLE_DRIVE_EXTRA_HINT",
    "GOOGLE_DRIVE_PROVIDER_KEY",
    "GOOGLE_TOKEN_URI",
    "JWT_BEARER_GRANT_TYPE",
    "OAUTH_REFRESH_GRANT_TYPE",
    "RATE_LIMIT_REASONS",
    "RESUME_INCOMPLETE",
    "RETRYABLE_STATUSES",
    "RETRY_AFTER_STATUSES",
    "TEMPEST_KEY_PROPERTY",
    "TOKEN_REFRESH_MARGIN_SECONDS",
    "UPLOAD_CHUNK_GRANULARITY",
    "UPLOAD_SESSION_NOT_FOUND_REASON",
    "AccessTokenProvider",
    "GoogleDriveClient",
    "GoogleDriveConnectResponseSchema",
    "GoogleDriveFile",
    "GoogleDriveSettingsProtocol",
    "GoogleDriveUploadStorage",
    "OAuthRefreshTokenProvider",
    "PKCEPair",
    "ServiceAccountCredentials",
    "ServiceAccountTokenProvider",
    "build_google_drive_authorize_url",
    "build_token_provider",
    "escape_query_value",
    "exchange_google_drive_code",
    "generate_pkce_pair",
    "make_google_drive_connect_router",
    "token_provider_from_settings",
]
