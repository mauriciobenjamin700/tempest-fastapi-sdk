"""Shared constants, data types and HTTP helpers for ``GoogleDriveClient``.

Re-exported from :mod:`tempest_integrations.storage.google_drive._client_support`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.storage.google_drive._client_support import (
    DEFAULT_MAX_RETRIES as DEFAULT_MAX_RETRIES,
)
from tempest_integrations.storage.google_drive._client_support import (
    DEFAULT_UPLOAD_CHUNK_SIZE as DEFAULT_UPLOAD_CHUNK_SIZE,
)
from tempest_integrations.storage.google_drive._client_support import (
    DRIVE_API_BASE_URL as DRIVE_API_BASE_URL,
)
from tempest_integrations.storage.google_drive._client_support import (
    DRIVE_FOLDER_MIME_TYPE as DRIVE_FOLDER_MIME_TYPE,
)
from tempest_integrations.storage.google_drive._client_support import (
    DRIVE_UPLOAD_BASE_URL as DRIVE_UPLOAD_BASE_URL,
)
from tempest_integrations.storage.google_drive._client_support import (
    FILE_FIELDS as FILE_FIELDS,
)
from tempest_integrations.storage.google_drive._client_support import (
    RATE_LIMIT_REASONS as RATE_LIMIT_REASONS,
)
from tempest_integrations.storage.google_drive._client_support import (
    RESUME_INCOMPLETE as RESUME_INCOMPLETE,
)
from tempest_integrations.storage.google_drive._client_support import (
    RETRY_AFTER_STATUSES as RETRY_AFTER_STATUSES,
)
from tempest_integrations.storage.google_drive._client_support import (
    RETRYABLE_STATUSES as RETRYABLE_STATUSES,
)
from tempest_integrations.storage.google_drive._client_support import (
    UPLOAD_CHUNK_GRANULARITY as UPLOAD_CHUNK_GRANULARITY,
)
from tempest_integrations.storage.google_drive._client_support import (
    UPLOAD_SESSION_NOT_FOUND_REASON as UPLOAD_SESSION_NOT_FOUND_REASON,
)
from tempest_integrations.storage.google_drive._client_support import (
    GoogleDriveFile as GoogleDriveFile,
)
from tempest_integrations.storage.google_drive._client_support import (
    _committed_bytes as _committed_bytes,
)
from tempest_integrations.storage.google_drive._client_support import (
    _error_from_response as _error_from_response,
)
from tempest_integrations.storage.google_drive._client_support import (
    _is_retryable as _is_retryable,
)
from tempest_integrations.storage.google_drive._client_support import (
    _retry_after as _retry_after,
)
from tempest_integrations.storage.google_drive._client_support import (
    _session_not_found as _session_not_found,
)
from tempest_integrations.storage.google_drive._client_support import (
    _starting_parent as _starting_parent,
)
from tempest_integrations.storage.google_drive._client_support import (
    _transport_error as _transport_error,
)
from tempest_integrations.storage.google_drive._client_support import (
    escape_query_value as escape_query_value,
)

__all__: list[str] = [
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_UPLOAD_CHUNK_SIZE",
    "DRIVE_API_BASE_URL",
    "DRIVE_FOLDER_MIME_TYPE",
    "DRIVE_UPLOAD_BASE_URL",
    "FILE_FIELDS",
    "RATE_LIMIT_REASONS",
    "RESUME_INCOMPLETE",
    "RETRYABLE_STATUSES",
    "RETRY_AFTER_STATUSES",
    "UPLOAD_CHUNK_GRANULARITY",
    "UPLOAD_SESSION_NOT_FOUND_REASON",
    "GoogleDriveFile",
    "escape_query_value",
]
