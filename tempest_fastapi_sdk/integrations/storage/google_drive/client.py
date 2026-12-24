"""An async client for the Drive API v3 calls an upload backend needs.

Five calls, each written from Google's reference
(https://developers.google.com/workspace/drive/api/reference/rest/v3/files):
``files.list``, ``files.get``, ``files.delete``, and ``files.create`` /
``files.update`` through the **resumable** upload protocol
(https://developers.google.com/workspace/drive/api/guides/manage-uploads#resumable).

Every call sends ``supportsAllDrives=true``, so a folder inside a Shared
Drive behaves like one in My Drive.

The resumable upload streams in pieces of a multiple of 256 KiB (the
protocol's granularity). Each piece that is not the last says
``Content-Range: bytes <first>-<last>/*``; the server answers
``308 Resume Incomplete`` with a ``Range: bytes=0-<n>`` header naming what
it kept, and the next piece starts right after it, so bytes the server did
not keep are re-sent and nothing else is. The client reads one piece
ahead, so the last ``PUT`` always carries bytes **and** the total — a
payload that is an exact multiple of the piece size never ends on an empty
``bytes */<total>``, which the protocol also uses as a status query. The
only empty closing ``PUT`` is the zero-byte file's ``bytes */0``.

A ``429``/``5xx``, a ``403`` whose reason is ``rateLimitExceeded`` or
``userRateLimitExceeded``, or a transport error is retried with
exponential backoff — or after the ``Retry-After`` seconds of a
``429``/``503``, capped at ``backoff_max_seconds`` — up to ``max_retries``
times. On a piece, the client first asks the session how much it holds
(``Content-Range: bytes */<total or *>``); the stream already sent is
never replayed. A ``404`` on a piece or a status query means the session
itself is gone (reason :data:`UPLOAD_SESSION_NOT_FOUND_REASON`).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from typing import TYPE_CHECKING
from urllib.parse import quote

import httpx

from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    DEFAULT_MAX_RETRIES as DEFAULT_MAX_RETRIES,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    DEFAULT_UPLOAD_CHUNK_SIZE as DEFAULT_UPLOAD_CHUNK_SIZE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    DRIVE_API_BASE_URL as DRIVE_API_BASE_URL,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    DRIVE_FOLDER_MIME_TYPE as DRIVE_FOLDER_MIME_TYPE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    DRIVE_UPLOAD_BASE_URL as DRIVE_UPLOAD_BASE_URL,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    FILE_FIELDS as FILE_FIELDS,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    RATE_LIMIT_REASONS as RATE_LIMIT_REASONS,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    RESUME_INCOMPLETE as RESUME_INCOMPLETE,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    RETRY_AFTER_STATUSES as RETRY_AFTER_STATUSES,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    RETRYABLE_STATUSES as RETRYABLE_STATUSES,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    UPLOAD_CHUNK_GRANULARITY as UPLOAD_CHUNK_GRANULARITY,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    UPLOAD_SESSION_NOT_FOUND_REASON as UPLOAD_SESSION_NOT_FOUND_REASON,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    GoogleDriveFile as GoogleDriveFile,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    _committed_bytes,
    _error_from_response,
    _is_retryable,
    _retry_after,
    _session_not_found,
    _starting_parent,
)
from tempest_fastapi_sdk.integrations.storage.google_drive._client_support import (
    escape_query_value as escape_query_value,
)
from tempest_fastapi_sdk.integrations.storage.google_drive.auth import (
    DRIVE_SCOPE,
    GOOGLE_TOKEN_URI,
    AccessTokenProvider,
    token_provider_from_settings,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.settings.google_drive import GoogleDriveSettings

DEFAULT_HTTP_TIMEOUT_SECONDS: float = 60.0
"""Timeout of the ``httpx.AsyncClient`` the ``from_settings`` factories build."""

_logger: logging.Logger = logging.getLogger(__name__)


class GoogleDriveClient:
    """Async Drive API v3 client over an injected ``httpx.AsyncClient``.

    Safe to share between concurrent requests: it keeps no per-call state,
    and the token provider serializes its own refresh.
    """

    def __init__(
        self,
        *,
        token_provider: AccessTokenProvider,
        http_client: httpx.AsyncClient,
        principal_email: str | None = None,
        chunk_size: int = DEFAULT_UPLOAD_CHUNK_SIZE,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_base_seconds: float = 0.5,
        backoff_max_seconds: float = 16.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        api_base_url: str = DRIVE_API_BASE_URL,
        upload_base_url: str = DRIVE_UPLOAD_BASE_URL,
    ) -> None:
        """Initialize the client.

        Args:
            token_provider (AccessTokenProvider): Source of bearer tokens.
            http_client (httpx.AsyncClient): The caller owns and closes it.
            principal_email (str | None): The account the token belongs to,
                named in folder-not-found messages.
            chunk_size (int): Piece size of a resumable upload; a positive
                multiple of :data:`UPLOAD_CHUNK_GRANULARITY`.
            max_retries (int): Retries per request or piece on
                ``429``/``5xx``, rate-limit ``403`` and transport errors;
                also how many no-progress ``308`` answers in a row a piece
                survives.
            backoff_base_seconds (float): First backoff delay; doubles per
                attempt.
            backoff_max_seconds (float): Ceiling of one backoff delay.
            sleep (Callable[[float], Awaitable[None]]): Awaited between
                attempts; tests inject a no-op.
            api_base_url (str): Metadata endpoint root.
            upload_base_url (str): Upload endpoint root.

        Raises:
            ValueError: When ``chunk_size`` is not a positive multiple of
                256 KiB or ``max_retries`` is negative.
        """
        if chunk_size <= 0 or chunk_size % UPLOAD_CHUNK_GRANULARITY:
            raise ValueError(
                "chunk_size must be a positive multiple of 256 KiB "
                f"({UPLOAD_CHUNK_GRANULARITY} bytes)."
            )
        if max_retries < 0:
            raise ValueError("max_retries must not be negative.")
        self.token_provider: AccessTokenProvider = token_provider
        self.principal_email: str | None = principal_email
        self.chunk_size: int = chunk_size
        self.max_retries: int = max_retries
        self._http: httpx.AsyncClient = http_client
        self._backoff_base: float = backoff_base_seconds
        self._backoff_max: float = backoff_max_seconds
        self._sleep: Callable[[float], Awaitable[None]] = sleep
        self._api: str = api_base_url.rstrip("/")
        self._upload: str = upload_base_url.rstrip("/")
        self._owned_http: httpx.AsyncClient | None = None

    @classmethod
    def from_settings(
        cls,
        settings: GoogleDriveSettings,
        *,
        http_client: httpx.AsyncClient | None = None,
        scopes: Sequence[str] = (DRIVE_SCOPE,),
        token_uri: str = GOOGLE_TOKEN_URI,
        chunk_size: int = DEFAULT_UPLOAD_CHUNK_SIZE,
    ) -> GoogleDriveClient:
        """Build an authenticated client from ``settings``, with no folder bound.

        Picks the token provider from ``GOOGLE_DRIVE_AUTH`` through
        :func:`~tempest_fastapi_sdk.integrations.storage.google_drive.auth.build_token_provider`
        and, for a service account, sets :attr:`principal_email` to the
        account's ``client_email``, so a folder-not-found error names the
        account that needs access. ``GOOGLE_DRIVE_FOLDER_ID`` is not read:
        one client can back a
        :class:`~tempest_fastapi_sdk.integrations.storage.google_drive.GoogleDriveUploadStorage`
        per folder, all sharing it.

        Args:
            settings (GoogleDriveSettings): Configured Drive settings.
            http_client (httpx.AsyncClient | None): Client for the token
                endpoint and the API, owned by the caller. ``None`` builds
                one with :data:`DEFAULT_HTTP_TIMEOUT_SECONDS` that this
                client owns and closes in :meth:`aclose`.
            scopes (Sequence[str]): OAuth scopes for ``service_account`` mode.
            token_uri (str): OAuth 2.0 token endpoint for ``oauth`` mode.
            chunk_size (int): Resumable piece size, a multiple of 256 KiB.

        Returns:
            GoogleDriveClient: The client.

        Raises:
            ValueError: When the auth mode is invalid or the selected mode's
                credentials are missing.
        """
        owned: httpx.AsyncClient | None = None
        if http_client is None:
            owned = http = httpx.AsyncClient(timeout=DEFAULT_HTTP_TIMEOUT_SECONDS)
        else:
            http = http_client
        provider, principal_email = token_provider_from_settings(
            settings, http_client=http, scopes=scopes, token_uri=token_uri
        )
        client = cls(
            token_provider=provider,
            http_client=http,
            principal_email=principal_email,
            chunk_size=chunk_size,
        )
        client._owned_http = owned
        return client

    async def aclose(self) -> None:
        """Close the HTTP client :meth:`from_settings` built, if it built one.

        A client constructed with an ``http_client`` leaves it to its owner,
        so closing one client never closes a connection pool other clients
        or storages share.
        """
        if self._owned_http is not None:
            await self._owned_http.aclose()

    def _delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        """Return the wait before retry number ``attempt`` (1-based).

        Args:
            attempt (int): The retry about to happen, from ``1``.
            response (httpx.Response | None): The answer that failed; its
                ``Retry-After`` seconds (on ``429``/``503``) win over the
                exponential backoff, both capped at ``backoff_max_seconds``.

        Returns:
            float: Seconds to sleep.
        """
        hinted = None if response is None else _retry_after(response)
        if hinted is not None:
            return float(min(self._backoff_max, hinted))
        return float(min(self._backoff_max, self._backoff_base * 2 ** (attempt - 1)))

    async def _headers(self) -> dict[str, str]:
        """Return the ``Authorization`` header for the next request."""
        return {"Authorization": f"Bearer {await self.token_provider.access_token()}"}

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send one API request, retrying transient errors.

        Retried: ``429``/``5xx``, a rate-limit ``403`` and transport errors.

        Args:
            method (str): HTTP method.
            url (str): Absolute URL.
            params (Mapping[str, str] | None): Query parameters.
            json_body (Mapping[str, object] | None): JSON body.
            headers (Mapping[str, str] | None): Extra headers.

        Returns:
            httpx.Response: The first non-retryable answer (success or not).

        Raises:
            GoogleDriveException: When every attempt failed with a
                retryable status or a transport error.
        """
        attempt = 0
        while True:
            request_headers = {**(headers or {}), **await self._headers()}
            try:
                response = await self._http.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=request_headers,
                )
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    from tempest_fastapi_sdk.exceptions.integration import (
                        GoogleDriveException,
                    )

                    raise GoogleDriveException(
                        upstream_status=None,
                        reason="transport_error",
                        message=(
                            f"Could not reach Google Drive ({type(exc).__name__})."
                        ),
                    ) from exc
                status_label = type(exc).__name__
                failed: httpx.Response | None = None
            else:
                if not _is_retryable(response):
                    return response
                if attempt >= self.max_retries:
                    raise _error_from_response(response)
                status_label = str(response.status_code)
                failed = response
            attempt += 1
            delay = self._delay(attempt, failed)
            _logger.warning(
                "Google Drive %s failed (%s); retry %d/%d in %.1fs",
                method,
                status_label,
                attempt,
                self.max_retries,
                delay,
            )
            await self._sleep(delay)

    async def list_files(
        self,
        query: str,
        *,
        drive_id: str | None = None,
        page_size: int = 100,
    ) -> list[GoogleDriveFile]:
        """Run ``files.list`` and follow every page.

        Args:
            query (str): A Drive ``q`` expression. Escape string values
                with :func:`escape_query_value`.
            drive_id (str | None): Restrict the search to this Shared Drive
                (``corpora=drive``). ``None`` searches every drive the
                account can see (``corpora=allDrives``).
            page_size (int): Page size requested.

        Returns:
            list[GoogleDriveFile]: Matching files; ``[]`` when none match.

        Raises:
            GoogleDriveException: On an error answer.
        """
        params: dict[str, str] = {
            "q": query,
            "fields": f"nextPageToken,files({FILE_FIELDS})",
            "pageSize": str(page_size),
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if drive_id:
            params["corpora"] = "drive"
            params["driveId"] = drive_id
        else:
            params["corpora"] = "allDrives"
        found: list[GoogleDriveFile] = []
        while True:
            response = await self._request("GET", f"{self._api}/files", params=params)
            if response.status_code != 200:
                raise _error_from_response(response)
            body: object = response.json()
            if not isinstance(body, dict):
                return found
            files = body.get("files")
            if isinstance(files, list):
                found.extend(
                    GoogleDriveFile.from_resource(item)
                    for item in files
                    if isinstance(item, dict)
                )
            token = body.get("nextPageToken")
            if not isinstance(token, str) or not token:
                return found
            params["pageToken"] = token

    async def get_file(self, file_id: str) -> GoogleDriveFile:
        """Run ``files.get`` for metadata.

        Args:
            file_id (str): The file id.

        Returns:
            GoogleDriveFile: The file.

        Raises:
            GoogleDriveException: On an error answer (``404`` included).
        """
        response = await self._request(
            "GET",
            f"{self._api}/files/{quote(file_id, safe='')}",
            params={"fields": FILE_FIELDS, "supportsAllDrives": "true"},
        )
        if response.status_code != 200:
            raise _error_from_response(response)
        return GoogleDriveFile.from_resource(response.json())

    async def delete_file(self, file_id: str) -> bool:
        """Run ``files.delete`` — permanent, the file skips the trash.

        Args:
            file_id (str): The file id.

        Returns:
            bool: ``True`` when deleted, ``False`` when Drive answered
            ``404`` (already gone).

        Raises:
            GoogleDriveException: On any other error answer.
        """
        response = await self._request(
            "DELETE",
            f"{self._api}/files/{quote(file_id, safe='')}",
            params={"supportsAllDrives": "true"},
        )
        if response.status_code in (200, 204):
            return True
        if response.status_code == 404:
            return False
        raise _error_from_response(response)

    async def create_folder(
        self,
        name: str,
        parent_id: str | None = None,
    ) -> GoogleDriveFile:
        """Create a Drive folder via ``files.create``.

        Follows https://developers.google.com/workspace/drive/api/guides/folder
        using ``mimeType = application/vnd.google-apps.folder``.

        Args:
            name (str): Display name of the folder.
            parent_id (str | None): Parent folder id, or ``None`` to create
                at the root of My Drive.

        Returns:
            GoogleDriveFile: The created folder resource.

        Raises:
            ValueError: When ``name`` is empty.
            GoogleDriveException: On an error answer.
        """
        if not name:
            raise ValueError("Folder name must not be empty.")
        body: dict[str, object] = {
            "name": name,
            "mimeType": DRIVE_FOLDER_MIME_TYPE,
        }
        if parent_id is not None:
            body["parents"] = [parent_id]
        response = await self._request(
            "POST",
            f"{self._api}/files",
            params={"fields": FILE_FIELDS, "supportsAllDrives": "true"},
            json_body=body,
        )
        if response.status_code not in (200, 201):
            raise _error_from_response(response)
        return GoogleDriveFile.from_resource(response.json())

    async def find_folder(
        self,
        name: str,
        parent_id: str | None = None,
        *,
        drive_id: str | None = None,
    ) -> GoogleDriveFile | None:
        """Find a non-trashed folder by ``name`` (optionally under ``parent_id``).

        Escapes ``name`` and ``parent_id`` with :func:`escape_query_value` so
        names containing single quotes or backslashes cannot break the query.

        Args:
            name (str): Display name of the folder.
            parent_id (str | None): Restrict the lookup to children of this
                folder.
            drive_id (str | None): Restrict the search to this Shared Drive.

        Returns:
            GoogleDriveFile | None: The first matching folder, or ``None``
            when none exists.

        Raises:
            GoogleDriveException: On an error answer.
        """
        escaped_name = escape_query_value(name)
        parts: list[str] = [
            f"mimeType = '{DRIVE_FOLDER_MIME_TYPE}'",
            f"name = '{escaped_name}'",
            "trashed = false",
        ]
        if parent_id is not None:
            parts.append(f"'{escape_query_value(parent_id)}' in parents")
        matches = await self.list_files(" and ".join(parts), drive_id=drive_id)
        return matches[0] if matches else None

    async def ensure_folder_path(
        self,
        segments: Sequence[str],
        root_id: str | None = None,
        *,
        drive_id: str | None = None,
    ) -> GoogleDriveFile:
        """Ensure every folder segment exists under ``root_id`` and return the leaf.

        Idempotent: each segment is looked up with :meth:`find_folder` first,
        and :meth:`create_folder` is only called when it is missing. Running
        the same path a second time issues no ``POST`` requests.

        Args:
            segments (Sequence[str]): Folder names from top to leaf (for
                example ``["machine-a", "postgres"]``).
            root_id (str | None): Starting parent folder id. ``None`` starts
                at the root of the Shared Drive ``drive_id`` when it is given,
                otherwise at the root of My Drive: the first segment is looked
                up and created there only, never reused from another folder.
            drive_id (str | None): Shared Drive holding ``root_id``.

        Returns:
            GoogleDriveFile: The leaf folder (or ``root_id`` itself when
            ``segments`` is empty and ``root_id`` is given).

        Raises:
            ValueError: When ``segments`` is empty without ``root_id``, or
                when any segment is empty or contains ``"/"``.
            GoogleDriveException: On an error answer.
        """
        if not segments:
            if root_id is None:
                raise ValueError(
                    "ensure_folder_path needs at least one segment or a root_id."
                )
            return await self.get_file(root_id)
        current_parent: str = _starting_parent(root_id, drive_id)
        current: GoogleDriveFile | None = None
        for segment in segments:
            if not segment or "/" in segment:
                raise ValueError(
                    f"Invalid folder segment {segment!r}: must be non-empty "
                    "and must not contain '/'."
                )
            existing = await self.find_folder(
                segment, parent_id=current_parent, drive_id=drive_id
            )
            if existing is None:
                current = await self.create_folder(segment, parent_id=current_parent)
            else:
                current = existing
            current_parent = current.id
        assert current is not None
        return current

    async def find_folder_path(
        self,
        segments: Sequence[str],
        root_id: str | None = None,
        *,
        drive_id: str | None = None,
    ) -> GoogleDriveFile | None:
        """Look up a folder path without creating anything.

        The read-only counterpart of :meth:`ensure_folder_path`: walks the
        segments with :meth:`find_folder` and stops at the first one that is
        missing. Deleting a file by path uses it to learn the file is not
        there without creating the folders on the way.

        Args:
            segments (Sequence[str]): Folder names from top to leaf.
            root_id (str | None): Starting parent folder id. ``None`` starts
                at the same root :meth:`ensure_folder_path` uses: the Shared
                Drive ``drive_id`` when it is given, otherwise My Drive.
            drive_id (str | None): Shared Drive holding ``root_id``.

        Returns:
            GoogleDriveFile | None: The leaf folder (or ``root_id`` itself
            when ``segments`` is empty and ``root_id`` is given), or ``None``
            when a segment is missing.

        Raises:
            ValueError: When ``segments`` is empty without ``root_id``, or
                when any segment is empty or contains ``"/"``.
            GoogleDriveException: On an error answer.
        """
        if not segments:
            if root_id is None:
                raise ValueError(
                    "find_folder_path needs at least one segment or a root_id."
                )
            return await self.get_file(root_id)
        current_parent: str = _starting_parent(root_id, drive_id)
        current: GoogleDriveFile | None = None
        for segment in segments:
            if not segment or "/" in segment:
                raise ValueError(
                    f"Invalid folder segment {segment!r}: must be non-empty "
                    "and must not contain '/'."
                )
            current = await self.find_folder(
                segment, parent_id=current_parent, drive_id=drive_id
            )
            if current is None:
                return None
            current_parent = current.id
        return current

    async def list_children(
        self,
        folder_id: str,
        *,
        drive_id: str | None = None,
        page_size: int = 100,
    ) -> list[GoogleDriveFile]:
        """List every non-trashed direct child of ``folder_id``.

        Follows ``nextPageToken`` across all pages and returns ``[]`` when
        the folder is empty.

        Args:
            folder_id (str): Parent folder id.
            drive_id (str | None): Shared Drive holding ``folder_id``.
            page_size (int): Page size requested per API call.

        Returns:
            list[GoogleDriveFile]: All direct children; ``[]`` when empty.

        Raises:
            GoogleDriveException: On an error answer.
        """
        escaped_folder = escape_query_value(folder_id)
        return await self.list_files(
            f"'{escaped_folder}' in parents and trashed = false",
            drive_id=drive_id,
            page_size=page_size,
        )

    async def upload(
        self,
        chunks: AsyncIterator[bytes],
        *,
        metadata: Mapping[str, object],
        content_type: str,
        file_id: str | None = None,
        parent_id: str | None = None,
    ) -> GoogleDriveFile:
        """Stream ``chunks`` through a resumable session.

        The first piece is read from ``chunks`` **before** the session is
        opened, so an iterator that raises on its first chunk (a content
        validator) leaves nothing behind on Drive. Google's upload guide
        describes the file as created when the session completes, so an
        exception raised by ``chunks`` mid-stream, which abandons the
        session before its last piece, is expected to leave no file —
        not measured against the live service. When the upload fails,
        ``chunks`` is closed (``aclose``) if it is an async generator.

        The stream is read one piece ahead: a piece goes out with
        ``/*`` only while more bytes are known to follow, so the last
        ``PUT`` always carries bytes and the total. The zero-byte file is
        the exception — it is closed with an empty ``bytes */0``.

        A ``308`` naming fewer bytes than were sent re-sends the missing
        ones; one that names no progress at all waits the backoff before
        re-sending, and gives up as ``upload_stalled`` after
        ``max_retries`` such answers in a row. A ``308`` naming fewer
        bytes than the client already dropped from its buffer cannot be
        recovered and is raised at once as ``upload_range_regressed``.

        Args:
            chunks (AsyncIterator[bytes]): The payload.
            metadata (Mapping[str, object]): The ``File`` metadata
                (``name``, ``parents``, ``appProperties``…).
            content_type (str): MIME type of the payload.
            file_id (str | None): Replace the content of this existing file
                (``files.update``, same id) instead of creating one.
            parent_id (str | None): Folder id where a new file is placed.
                Sets ``metadata["parents"] = [parent_id]`` on a shallow copy
                of ``metadata``. Cannot be combined with ``file_id``.

        Returns:
            GoogleDriveFile: The created or updated file.

        Raises:
            ValueError: When both ``file_id`` and ``parent_id`` are passed.
            GoogleDriveException: On an error answer, when retries run
                out, when the session stalls or loses bytes, or when the
                session answers ``404`` (reason
                :data:`UPLOAD_SESSION_NOT_FOUND_REASON`).
        """
        if file_id is not None and parent_id is not None:
            raise ValueError("Pass file_id or parent_id, not both.")
        effective_metadata: Mapping[str, object] = metadata
        if parent_id is not None:
            effective_metadata = {**metadata, "parents": [parent_id]}
        try:
            return await self._run_upload(
                chunks,
                metadata=effective_metadata,
                content_type=content_type,
                file_id=file_id,
            )
        except BaseException:
            if isinstance(chunks, AsyncGenerator):
                await chunks.aclose()
            raise

    async def _run_upload(
        self,
        chunks: AsyncIterator[bytes],
        *,
        metadata: Mapping[str, object],
        content_type: str,
        file_id: str | None,
    ) -> GoogleDriveFile:
        """Run the resumable upload :meth:`upload` describes.

        Args:
            chunks (AsyncIterator[bytes]): The payload.
            metadata (Mapping[str, object]): The ``File`` metadata.
            content_type (str): MIME type of the payload.
            file_id (str | None): Existing file to update, or ``None``.

        Returns:
            GoogleDriveFile: The created or updated file.

        Raises:
            GoogleDriveException: See :meth:`upload`.
        """
        iterator = aiter(chunks)
        buffer = bytearray()
        exhausted = False

        async def fill() -> None:
            """Read until more than a whole piece is buffered or ``chunks`` ends."""
            nonlocal exhausted
            while not exhausted and len(buffer) <= self.chunk_size:
                try:
                    buffer.extend(await anext(iterator))
                except StopAsyncIteration:
                    exhausted = True

        await fill()
        session = await self._start_session(
            metadata=metadata, content_type=content_type, file_id=file_id
        )
        offset = 0
        stalled = 0
        while True:
            await fill()
            if exhausted and len(buffer) <= self.chunk_size:
                piece = bytes(buffer)
                total: int | None = offset + len(piece)
            else:
                piece = bytes(buffer[: self.chunk_size])
                total = None
            outcome = await self._send_piece(session, piece, offset, total)
            if isinstance(outcome, GoogleDriveFile):
                return outcome
            if outcome < offset:
                from tempest_fastapi_sdk.exceptions.integration import (
                    GoogleDriveException,
                )

                raise GoogleDriveException(
                    upstream_status=RESUME_INCOMPLETE,
                    reason="upload_range_regressed",
                    message=(
                        f"Google Drive reports holding {outcome} bytes of an "
                        f"upload already acknowledged up to {offset}; the "
                        "bytes in between are no longer buffered. Upload the "
                        "file again."
                    ),
                )
            if outcome == offset:
                stalled += 1
                if stalled > self.max_retries:
                    from tempest_fastapi_sdk.exceptions.integration import (
                        GoogleDriveException,
                    )

                    raise GoogleDriveException(
                        upstream_status=RESUME_INCOMPLETE,
                        reason="upload_stalled",
                        message="Google Drive stopped accepting upload bytes.",
                    )
                delay = self._delay(stalled)
                _logger.warning(
                    "Google Drive kept no bytes of the piece at byte %d; "
                    "retry %d/%d in %.1fs",
                    offset,
                    stalled,
                    self.max_retries,
                    delay,
                )
                await self._sleep(delay)
                continue
            stalled = 0
            del buffer[: outcome - offset]
            offset = outcome

    async def _start_session(
        self,
        *,
        metadata: Mapping[str, object],
        content_type: str,
        file_id: str | None,
    ) -> str:
        """Open a resumable session and return its URI.

        Args:
            metadata (Mapping[str, object]): The ``File`` metadata.
            content_type (str): Sent as ``X-Upload-Content-Type``.
            file_id (str | None): ``PATCH`` this file instead of creating.

        Returns:
            str: The session URI from the ``Location`` header. It is a
            capability, so it is never logged.

        Raises:
            GoogleDriveException: On an error answer or a missing
                ``Location``.
        """
        if file_id is None:
            method, url = "POST", f"{self._upload}/files"
        else:
            method, url = "PATCH", f"{self._upload}/files/{quote(file_id, safe='')}"
        response = await self._request(
            method,
            url,
            params={
                "uploadType": "resumable",
                "supportsAllDrives": "true",
                "fields": FILE_FIELDS,
            },
            json_body=metadata,
            headers={"X-Upload-Content-Type": content_type},
        )
        if response.status_code != 200:
            raise _error_from_response(response)
        location: str | None = response.headers.get("Location")
        if not location:
            from tempest_fastapi_sdk.exceptions.integration import GoogleDriveException

            raise GoogleDriveException(
                upstream_status=response.status_code,
                reason="no_upload_session",
                message="Google Drive opened no resumable session (no Location).",
            )
        return location

    async def _send_piece(
        self,
        session: str,
        piece: bytes,
        offset: int,
        total: int | None,
    ) -> GoogleDriveFile | int:
        """PUT one piece, retrying it on transient errors.

        Retried like :meth:`_request`; a ``404`` means the session is gone.

        Args:
            session (str): The session URI.
            piece (bytes): Bytes starting at ``offset``.
            offset (int): Position of ``piece[0]`` in the file.
            total (int | None): The file size when this is the last piece,
                else ``None`` (``/*``).

        Returns:
            GoogleDriveFile | int: The file when the upload completed, else
            how many bytes the session now holds.

        Raises:
            GoogleDriveException: On a non-retryable error, when retries
                run out, or when the session answers ``404``.
        """
        size = "*" if total is None else str(total)
        if piece:
            content_range = f"bytes {offset}-{offset + len(piece) - 1}/{size}"
        else:
            content_range = f"bytes */{size}"
        attempt = 0
        while True:
            try:
                response = await self._http.put(
                    session,
                    content=piece,
                    headers={**await self._headers(), "Content-Range": content_range},
                )
            except httpx.TransportError as exc:
                if attempt >= self.max_retries:
                    from tempest_fastapi_sdk.exceptions.integration import (
                        GoogleDriveException,
                    )

                    raise GoogleDriveException(
                        upstream_status=None,
                        reason="transport_error",
                        message=(
                            "Could not reach Google Drive while uploading "
                            f"({type(exc).__name__})."
                        ),
                    ) from exc
                status_label = type(exc).__name__
                failed: httpx.Response | None = None
            else:
                if response.status_code in (200, 201):
                    return GoogleDriveFile.from_resource(response.json())
                if response.status_code == RESUME_INCOMPLETE:
                    return _committed_bytes(response)
                if response.status_code == 404:
                    raise _session_not_found(response)
                if not _is_retryable(response) or attempt >= self.max_retries:
                    raise _error_from_response(response)
                status_label = str(response.status_code)
                failed = response
            attempt += 1
            delay = self._delay(attempt, failed)
            _logger.warning(
                "Google Drive upload piece at byte %d failed (%s); retry %d/%d "
                "in %.1fs",
                offset,
                status_label,
                attempt,
                self.max_retries,
                delay,
            )
            await self._sleep(delay)
            status = await self._query_session(session, size)
            if status is not None and (
                isinstance(status, GoogleDriveFile) or status != offset
            ):
                return status

    async def _query_session(
        self, session: str, size: str
    ) -> GoogleDriveFile | int | None:
        """Ask an interrupted session how much it holds.

        Args:
            session (str): The session URI.
            size (str): The total when known, else ``*``.

        Returns:
            GoogleDriveFile | int | None: The file when complete, the byte
            count on ``308``, or ``None`` when the status query itself
            failed transiently (the caller re-sends the piece).

        Raises:
            GoogleDriveException: When the session answers ``404`` (reason
                :data:`UPLOAD_SESSION_NOT_FOUND_REASON`) or any other
                non-retryable error.
        """
        try:
            response = await self._http.put(
                session,
                content=b"",
                headers={**await self._headers(), "Content-Range": f"bytes */{size}"},
            )
        except httpx.TransportError:
            return None
        if response.status_code in (200, 201):
            return GoogleDriveFile.from_resource(response.json())
        if response.status_code == RESUME_INCOMPLETE:
            return _committed_bytes(response)
        if response.status_code == 404:
            raise _session_not_found(response)
        if _is_retryable(response):
            return None
        raise _error_from_response(response)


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
    "GoogleDriveClient",
    "GoogleDriveFile",
    "escape_query_value",
]
