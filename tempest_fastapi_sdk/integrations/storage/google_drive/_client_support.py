"""Shared constants, data types and HTTP helpers for ``GoogleDriveClient``.

Split out of ``client.py`` to keep both modules well below the 1000-line
repository cap while keeping every public symbol re-exported from
:mod:`tempest_fastapi_sdk.integrations.storage.google_drive.client`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx

from tempest_fastapi_sdk.core.redaction import RedactionPolicy

if TYPE_CHECKING:
    from tempest_fastapi_sdk.exceptions.integration import GoogleDriveException

DRIVE_API_BASE_URL: str = "https://www.googleapis.com/drive/v3"
"""Base URL of the Drive API v3 metadata endpoints."""

DRIVE_UPLOAD_BASE_URL: str = "https://www.googleapis.com/upload/drive/v3"
"""Base URL of the Drive API v3 media upload endpoints."""

DRIVE_FOLDER_MIME_TYPE: str = "application/vnd.google-apps.folder"
"""MIME type Google Drive assigns to folder resources."""

UPLOAD_CHUNK_GRANULARITY: int = 256 * 1024
"""Every piece but the last must be a multiple of this (256 KiB)."""

DEFAULT_UPLOAD_CHUNK_SIZE: int = 32 * UPLOAD_CHUNK_GRANULARITY
"""Default piece size of a resumable upload: 8 MiB."""

DEFAULT_MAX_RETRIES: int = 5
"""How many times one request or one piece is retried on a transient error."""

RETRYABLE_STATUSES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
"""Statuses retried with backoff; every other error but a rate-limit ``403``
is raised at once."""

RATE_LIMIT_REASONS: frozenset[str] = frozenset(
    {"rateLimitExceeded", "userRateLimitExceeded"}
)
"""``error.errors[].reason`` values that make a ``403`` retryable.

Drive reports per-user and per-project quota as ``403`` with one of these
reasons (https://developers.google.com/workspace/drive/api/guides/handle-errors).
"""

RETRY_AFTER_STATUSES: frozenset[int] = frozenset({429, 503})
"""Statuses whose ``Retry-After`` (in seconds) replaces the backoff delay."""

UPLOAD_SESSION_NOT_FOUND_REASON: str = "upload_session_not_found"
"""``reason`` of the error raised when a resumable session answers ``404``."""

FILE_FIELDS: str = "id,name,mimeType,size,webViewLink,appProperties"
"""The ``fields`` mask requested for every file resource."""

RESUME_INCOMPLETE: int = 308
"""Status of a resumable session that has not received the whole file yet."""

_REDACTION: RedactionPolicy = RedactionPolicy()
"""Redacts tokens and e-mails out of upstream error text before it is raised."""


def escape_query_value(value: str) -> str:
    """Escape a value for a single-quoted string in a Drive ``q`` query.

    The Drive search syntax
    (https://developers.google.com/workspace/drive/api/guides/ref-search-terms)
    delimits strings with ``'`` and escapes ``'`` and ``\\`` with a
    backslash. The backslash is escaped first, so the backslash added in
    front of a quote is not doubled again.

    Args:
        value (str): The raw value.

    Returns:
        str: The value, safe between single quotes.
    """
    return value.replace("\\", "\\\\").replace("'", "\\'")


@dataclass(frozen=True, slots=True)
class GoogleDriveFile:
    """The parts of a Drive ``File`` resource this client reads.

    Attributes:
        id (str): The file id.
        name (str): The display name.
        mime_type (str | None): The stored MIME type.
        size (int | None): Size in bytes; Drive sends it as a string and
            omits it for Google Docs-type files.
        web_view_link (str | None): The link that opens the file in Drive,
            for someone with access to it. Not a download URL and not
            temporary.
        app_properties (dict[str, str]): Private properties set by this
            app.
    """

    id: str
    name: str
    mime_type: str | None = None
    size: int | None = None
    web_view_link: str | None = None
    app_properties: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_resource(cls, resource: Mapping[str, object]) -> GoogleDriveFile:
        """Parse a ``File`` resource as returned by the API.

        Args:
            resource (Mapping[str, object]): The decoded JSON object.

        Returns:
            GoogleDriveFile: The parsed file.

        Raises:
            GoogleDriveException: When the resource has no ``id``.
        """
        file_id = resource.get("id")
        if not isinstance(file_id, str) or not file_id:
            from tempest_fastapi_sdk.exceptions.integration import GoogleDriveException

            raise GoogleDriveException(
                upstream_status=None,
                reason="malformed_response",
                message="Google Drive answered a file resource without an id.",
            )
        name = resource.get("name")
        mime_type = resource.get("mimeType")
        size = resource.get("size")
        link = resource.get("webViewLink")
        raw_properties = resource.get("appProperties")
        properties: dict[str, str] = {}
        if isinstance(raw_properties, dict):
            properties = {str(key): str(value) for key, value in raw_properties.items()}
        return cls(
            id=file_id,
            name=name if isinstance(name, str) else "",
            mime_type=mime_type if isinstance(mime_type, str) else None,
            size=int(size)
            if isinstance(size, int) or (isinstance(size, str) and size.isdigit())
            else None,
            web_view_link=link if isinstance(link, str) else None,
            app_properties=properties,
        )


def _error_from_response(response: httpx.Response) -> GoogleDriveException:
    """Map a Drive error answer onto :class:`GoogleDriveException`.

    Reads ``error.errors[0].reason`` and ``error.message`` from the
    standard Google error body; the message is redacted before it is
    quoted.

    Args:
        response (httpx.Response): The failed response.

    Returns:
        GoogleDriveException: The exception to raise.
    """
    reason: str | None = None
    upstream_message = ""
    body: object
    try:
        body = response.json()
    except ValueError:
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        message = error.get("message")
        upstream_message = message if isinstance(message, str) else ""
        errors = error.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            first_reason = errors[0].get("reason")
            reason = first_reason if isinstance(first_reason, str) else None
        if reason is None:
            status = error.get("status")
            reason = status if isinstance(status, str) else None
    from tempest_fastapi_sdk.exceptions.integration import GoogleDriveException

    summary = f"Google Drive answered {response.status_code} {reason or 'error'}"
    return GoogleDriveException(
        upstream_status=response.status_code,
        reason=reason,
        message=_REDACTION.redact_text(
            f"{summary}: {upstream_message}" if upstream_message else summary
        ),
    )


def _error_reasons(response: httpx.Response) -> set[str]:
    """Return every ``error.errors[].reason`` of a Google error body.

    Args:
        response (httpx.Response): The failed response.

    Returns:
        set[str]: The reasons; empty when the body has none.
    """
    try:
        body: object = response.json()
    except ValueError:
        return set()
    error = body.get("error") if isinstance(body, dict) else None
    errors = error.get("errors") if isinstance(error, dict) else None
    if not isinstance(errors, list):
        return set()
    return {
        item["reason"]
        for item in errors
        if isinstance(item, dict) and isinstance(item.get("reason"), str)
    }


def _is_retryable(response: httpx.Response) -> bool:
    """Return whether an error answer is worth retrying.

    ``429`` and ``5xx`` in :data:`RETRYABLE_STATUSES` are; so is a ``403``
    whose reasons include one of :data:`RATE_LIMIT_REASONS`.

    Args:
        response (httpx.Response): The answer.

    Returns:
        bool: ``True`` when the call should be retried.
    """
    if response.status_code in RETRYABLE_STATUSES:
        return True
    return response.status_code == 403 and bool(
        _error_reasons(response) & RATE_LIMIT_REASONS
    )


def _retry_after(response: httpx.Response) -> float | None:
    """Read ``Retry-After`` as seconds from a ``429``/``503``.

    The HTTP-date form is not parsed: the caller falls back to its backoff.

    Args:
        response (httpx.Response): The answer.

    Returns:
        float | None: The non-negative delay, or ``None`` when the status
        does not carry one or the header is absent or not a number.
    """
    if response.status_code not in RETRY_AFTER_STATUSES:
        return None
    header = response.headers.get("Retry-After")
    if header is None:
        return None
    try:
        seconds = float(header.strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _session_not_found(response: httpx.Response) -> GoogleDriveException:
    """Build the error for a resumable session that answered ``404``.

    Args:
        response (httpx.Response): The ``404`` answer.

    Returns:
        GoogleDriveException: Reason :data:`UPLOAD_SESSION_NOT_FOUND_REASON`.
    """
    from tempest_fastapi_sdk.exceptions.integration import GoogleDriveException

    return GoogleDriveException(
        upstream_status=response.status_code,
        reason=UPLOAD_SESSION_NOT_FOUND_REASON,
        message=(
            "The Google Drive resumable upload session was not found: it "
            "expired or was lost. Nothing was created; upload the file again."
        ),
    )


def _transport_error(
    exc: httpx.TransportError,
    during: str = "",
) -> GoogleDriveException:
    """Build the error for a Google Drive that could not be reached.

    Args:
        exc (httpx.TransportError): What the last attempt raised. Only its
            class name goes into the message.
        during (str): What was going on, with a leading space; empty for a
            plain request.

    Returns:
        GoogleDriveException: Reason ``"transport_error"``, no upstream
        status.
    """
    from tempest_fastapi_sdk.exceptions.integration import GoogleDriveException

    return GoogleDriveException(
        upstream_status=None,
        reason="transport_error",
        message=f"Could not reach Google Drive{during} ({type(exc).__name__}).",
    )


def _committed_bytes(response: httpx.Response) -> int:
    """Read how many bytes a ``308`` says the session holds.

    Args:
        response (httpx.Response): A ``308 Resume Incomplete`` answer.

    Returns:
        int: ``last + 1`` from ``Range: bytes=0-<last>``, or ``0`` when the
        header is absent (nothing received yet).

    Raises:
        GoogleDriveException: When the header is present but unparsable.
    """
    header = response.headers.get("Range")
    if not header:
        return 0
    _, _, span = header.partition("=")
    _, _, last = span.partition("-")
    try:
        return int(last) + 1
    except ValueError:
        from tempest_fastapi_sdk.exceptions.integration import GoogleDriveException

        raise GoogleDriveException(
            upstream_status=response.status_code,
            reason="malformed_range",
            message="Google Drive answered an unparsable Range header.",
        ) from None


_MY_DRIVE_ROOT: str = "root"
"""Drive API alias of the My Drive root folder, usable in ``parents``."""


def _starting_parent(root_id: str | None, drive_id: str | None) -> str:
    """Resolve the folder a path walk starts from.

    ``ensure_folder_path`` and ``find_folder_path`` share it so the lookup and
    the creation of the first segment happen under the same parent. Without
    it the first lookup ran with no parent restriction and reused a folder of
    the same name nested anywhere, while the creation went to the root of My
    Drive (#1113).

    Args:
        root_id (str | None): Explicit starting folder id.
        drive_id (str | None): Shared Drive id, whose root folder id is the
            drive id itself.

    Returns:
        str: ``root_id``, else ``drive_id``, else ``"root"``, the Drive API
        alias of the My Drive root folder.
    """
    if root_id is not None:
        return root_id
    if drive_id is not None:
        return drive_id
    return _MY_DRIVE_ROOT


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
