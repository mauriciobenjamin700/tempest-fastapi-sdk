"""Service-account access tokens for the Google Drive API.

Re-exported from :mod:`tempest_integrations.storage.google_drive.auth`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.storage.google_drive.auth import (
    ASSERTION_LIFETIME_SECONDS as ASSERTION_LIFETIME_SECONDS,
)
from tempest_integrations.storage.google_drive.auth import (
    DRIVE_FILE_SCOPE as DRIVE_FILE_SCOPE,
)
from tempest_integrations.storage.google_drive.auth import DRIVE_SCOPE as DRIVE_SCOPE
from tempest_integrations.storage.google_drive.auth import (
    GOOGLE_DRIVE_EXTRA_HINT as GOOGLE_DRIVE_EXTRA_HINT,
)
from tempest_integrations.storage.google_drive.auth import (
    GOOGLE_TOKEN_URI as GOOGLE_TOKEN_URI,
)
from tempest_integrations.storage.google_drive.auth import (
    JWT_BEARER_GRANT_TYPE as JWT_BEARER_GRANT_TYPE,
)
from tempest_integrations.storage.google_drive.auth import (
    OAUTH_REFRESH_GRANT_TYPE as OAUTH_REFRESH_GRANT_TYPE,
)
from tempest_integrations.storage.google_drive.auth import (
    TOKEN_REFRESH_MARGIN_SECONDS as TOKEN_REFRESH_MARGIN_SECONDS,
)
from tempest_integrations.storage.google_drive.auth import (
    AccessTokenProvider as AccessTokenProvider,
)
from tempest_integrations.storage.google_drive.auth import (
    GoogleDriveSettingsProtocol as GoogleDriveSettingsProtocol,
)
from tempest_integrations.storage.google_drive.auth import (
    OAuthRefreshTokenProvider as OAuthRefreshTokenProvider,
)
from tempest_integrations.storage.google_drive.auth import (
    ServiceAccountCredentials as ServiceAccountCredentials,
)
from tempest_integrations.storage.google_drive.auth import (
    ServiceAccountTokenProvider as ServiceAccountTokenProvider,
)
from tempest_integrations.storage.google_drive.auth import (
    _parse_token_error as _parse_token_error,
)
from tempest_integrations.storage.google_drive.auth import (
    build_token_provider as build_token_provider,
)
from tempest_integrations.storage.google_drive.auth import (
    token_provider_from_settings as token_provider_from_settings,
)

__all__: list[str] = [
    "ASSERTION_LIFETIME_SECONDS",
    "DRIVE_FILE_SCOPE",
    "DRIVE_SCOPE",
    "GOOGLE_DRIVE_EXTRA_HINT",
    "GOOGLE_TOKEN_URI",
    "JWT_BEARER_GRANT_TYPE",
    "OAUTH_REFRESH_GRANT_TYPE",
    "TOKEN_REFRESH_MARGIN_SECONDS",
    "AccessTokenProvider",
    "GoogleDriveSettingsProtocol",
    "OAuthRefreshTokenProvider",
    "ServiceAccountCredentials",
    "ServiceAccountTokenProvider",
    "build_token_provider",
    "token_provider_from_settings",
]
