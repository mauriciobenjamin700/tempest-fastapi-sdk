"""Async REST API v2 client for Apify synchronous actor runs.

Calls ``POST /acts/{actorId}/run-sync-get-dataset-items`` with
``Authorization: Bearer <token>`` (never placing the token in the URL query
string), strictly validates ``actor_id`` against path traversal, and surfaces
HTTP, transport and payload errors as
:class:`~tempest_fastapi_sdk.exceptions.ApifyRequestException` instead of
silently returning an empty list.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Protocol, runtime_checkable
from urllib.parse import quote

import httpx
from pydantic import JsonValue

from tempest_fastapi_sdk.utils.http_client import CircuitOpenError, HTTPClient
from tempest_fastapi_sdk.utils.retry import RetryPolicy

APIFY_BASE_URL: str = "https://api.apify.com/v2"
"""Default base URL of the Apify REST API v2."""

_ACTOR_SEGMENT_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_MAX_ERROR_DETAIL_LENGTH: int = 300


def normalize_actor_id(actor_id: str) -> str:
    """Validate and normalize an Apify actor identifier for a single URL path segment.

    Accepts either an opaque actor ID (``"aYG0l9s7dbB7j3gbS"``) or a
    two-part ``owner~actor`` / ``owner/actor`` slug. A single ``/`` separator
    is normalized to ``~`` per the Apify REST API v2 path convention.

    Args:
        actor_id (str): Raw actor identifier provided by the caller.

    Returns:
        str: Normalized actor identifier safe for interpolation into
        ``/acts/{actor_id}/run-sync-get-dataset-items``.

    Raises:
        ValueError: When ``actor_id`` is empty, contains whitespace, path
            traversal (``..``), extra slashes, query/fragment characters, or
            any disallowed character.
    """
    if not isinstance(actor_id, str) or not actor_id:
        raise ValueError(f"invalid Apify actor_id: {actor_id!r}")
    if actor_id != actor_id.strip() or any(ch.isspace() for ch in actor_id):
        raise ValueError(f"invalid Apify actor_id: {actor_id!r}")
    if ".." in actor_id:
        raise ValueError(f"invalid Apify actor_id: {actor_id!r}")

    has_slash: bool = "/" in actor_id
    has_tilde: bool = "~" in actor_id
    if has_slash and has_tilde:
        raise ValueError(f"invalid Apify actor_id: {actor_id!r}")

    if has_slash:
        parts: list[str] = actor_id.split("/")
        if len(parts) != 2:
            raise ValueError(f"invalid Apify actor_id: {actor_id!r}")
    elif has_tilde:
        parts = actor_id.split("~")
        if len(parts) != 2:
            raise ValueError(f"invalid Apify actor_id: {actor_id!r}")
    else:
        parts = [actor_id]

    for part in parts:
        if not part or part in {".", ".."} or not _ACTOR_SEGMENT_RE.fullmatch(part):
            raise ValueError(f"invalid Apify actor_id: {actor_id!r}")

    return "~".join(parts)


def apify_http_client(
    api_token: str,
    *,
    base_url: str = APIFY_BASE_URL,
    timeout: float = 120.0,
    retry_policy: RetryPolicy | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HTTPClient:
    """Build the :class:`~tempest_fastapi_sdk.utils.HTTPClient` for Apify v2.

    Authenticates strictly through the ``Authorization: Bearer <token>``
    header and never attaches ``?token=...`` to the URL. When ``retry_policy``
    is ``None``, retries on ``ReadTimeout`` are disabled by default so a slow
    synchronous actor run is not accidentally launched multiple times.

    Args:
        api_token (str): Apify personal API token.
        base_url (str): Apify REST API v2 base URL.
        timeout (float): Per-request timeout in seconds.
        retry_policy (RetryPolicy | None): Custom retry policy, or ``None``
            to use ``RetryPolicy(retry_on_read_timeout=False)``.
        transport (httpx.AsyncBaseTransport | None): Optional transport
            override (for example ``httpx.MockTransport`` in tests).

    Returns:
        HTTPClient: Configured async HTTP client for :class:`ApifyClient`.

    Raises:
        ValueError: When ``api_token`` or ``base_url`` is empty or blank, or
            when ``timeout`` is not positive.
    """
    cleaned_token: str = api_token.strip()
    if not cleaned_token:
        raise ValueError("api_token must be a non-empty string")
    cleaned_base_url: str = base_url.strip().rstrip("/")
    if not cleaned_base_url:
        raise ValueError("base_url must be a non-empty URL")
    if timeout <= 0.0:
        raise ValueError("timeout must be positive")

    resolved_retry: RetryPolicy = (
        retry_policy
        if retry_policy is not None
        else RetryPolicy(retry_on_read_timeout=False)
    )
    return HTTPClient(
        base_url=cleaned_base_url,
        timeout=timeout,
        retry_policy=resolved_retry,
        default_headers={
            "Authorization": f"Bearer {cleaned_token}",
            "Accept": "application/json",
        },
        transport=transport,
    )


def _extract_error_detail(response: httpx.Response) -> str | None:
    """Extract a short, safe error summary from a non-2xx Apify response.

    Args:
        response (httpx.Response): The failed upstream HTTP response.

    Returns:
        str | None: Short error string from Apify's ``error`` JSON envelope
        or truncated response body text, or ``None`` when empty.
    """
    try:
        payload: object = response.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        error_obj: object = payload.get("error")
        if isinstance(error_obj, dict):
            error_type: object = error_obj.get("type")
            error_message: object = error_obj.get("message")
            pieces: list[str] = []
            if isinstance(error_type, str) and error_type.strip():
                pieces.append(error_type.strip())
            if isinstance(error_message, str) and error_message.strip():
                pieces.append(error_message.strip())
            if pieces:
                return ": ".join(pieces)[:_MAX_ERROR_DETAIL_LENGTH]
        elif isinstance(error_obj, str) and error_obj.strip():
            return error_obj.strip()[:_MAX_ERROR_DETAIL_LENGTH]

    raw_text: str = response.text.strip()
    if not raw_text:
        return None
    return raw_text[:_MAX_ERROR_DETAIL_LENGTH]


def _coerce_items_payload(payload: object) -> list[dict[str, JsonValue]] | None:
    """Validate that a decoded JSON payload is a list of JSON objects.

    Args:
        payload (object): Decoded JSON value returned by Apify.

    Returns:
        list[dict[str, JsonValue]] | None: Copy of the item dicts when valid,
        or ``None`` when ``payload`` is not a list of dicts with string keys.
    """
    if not isinstance(payload, list):
        return None
    items: list[dict[str, JsonValue]] = []
    for entry in payload:
        if not isinstance(entry, dict):
            return None
        coerced: dict[str, JsonValue] = {}
        for key, value in entry.items():
            if not isinstance(key, str):
                return None
            coerced[key] = value
        items.append(coerced)
    return items


@runtime_checkable
class ApifyClientProtocol(Protocol):
    """Async interface implemented by :class:`ApifyClient` and ``FakeApifyClient``."""

    async def run_actor_sync_items(
        self,
        actor_id: str,
        run_input: Mapping[str, JsonValue],
        *,
        timeout: float | None = None,
    ) -> list[dict[str, JsonValue]]:
        """Run an Apify actor synchronously and return its dataset items.

        Args:
            actor_id (str): Apify actor ID or ``owner~actor`` / ``owner/actor``.
            run_input (Mapping[str, JsonValue]): JSON body sent as actor input.
            timeout (float | None): Optional per-call timeout override in
                seconds.

        Returns:
            list[dict[str, JsonValue]]: Dataset items returned by the actor run.
        """
        ...


class ApifyClient:
    """Generic async client for running Apify actors synchronously.

    Example:
        >>> http = apify_http_client("apify_api_secret")
        >>> client = ApifyClient(http)
        >>> items = await client.run_actor_sync_items(
        ...     "apify~instagram-profile-scraper",
        ...     {"usernames": ["instagram"]},
        ... )
    """

    def __init__(self, http: HTTPClient) -> None:
        """Wrap an :class:`~tempest_fastapi_sdk.utils.HTTPClient` aimed at Apify.

        Args:
            http (HTTPClient): Configured client from :func:`apify_http_client`.
        """
        self._http: HTTPClient = http

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        await self._http.aclose()

    async def __aenter__(self) -> ApifyClient:
        """Enter the async context manager.

        Returns:
            ApifyClient: This client instance.
        """
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the underlying HTTP client when leaving the context."""
        await self.aclose()

    async def run_actor_sync_items(
        self,
        actor_id: str,
        run_input: Mapping[str, JsonValue],
        *,
        timeout: float | None = None,
    ) -> list[dict[str, JsonValue]]:
        """Run an actor synchronously and return its dataset items.

        Sends ``POST /acts/{encoded_actor_id}/run-sync-get-dataset-items`` with
        ``run_input`` serialized as JSON.

        Args:
            actor_id (str): Apify actor ID, ``owner~actor`` or ``owner/actor``.
            run_input (Mapping[str, JsonValue]): JSON input payload for the
                actor.
            timeout (float | None): Optional per-call timeout override in
                seconds.

        Returns:
            list[dict[str, JsonValue]]: The list of JSON objects produced by
            the actor's default dataset.

        Raises:
            ValueError: When ``actor_id`` is invalid or ``timeout`` is not
                positive.
            ApifyRequestException: When the HTTP request fails, returns a
                non-2xx status, or returns a payload that is not a JSON list
                of objects.
        """
        normalized_actor_id: str = normalize_actor_id(actor_id)
        if timeout is not None and timeout <= 0.0:
            raise ValueError("timeout must be positive")

        encoded_actor_id: str = quote(normalized_actor_id, safe="~._-")
        path: str = f"/acts/{encoded_actor_id}/run-sync-get-dataset-items"

        try:
            response: httpx.Response = await self._http.post(
                path,
                json=dict(run_input),
                timeout=timeout,
            )
        except (httpx.HTTPError, CircuitOpenError) as exc:
            from tempest_fastapi_sdk.exceptions.integration import ApifyRequestException

            error_name: str = type(exc).__name__
            raise ApifyRequestException(
                upstream_status=None,
                actor_id=normalized_actor_id,
                detail=error_name,
                message=(
                    f"Apify request failed for actor {normalized_actor_id!r}: "
                    f"{error_name}"
                ),
            ) from exc

        if response.status_code < 200 or response.status_code >= 300:
            from tempest_fastapi_sdk.exceptions.integration import ApifyRequestException

            detail: str | None = _extract_error_detail(response)
            suffix: str = f": {detail}" if detail else ""
            raise ApifyRequestException(
                upstream_status=response.status_code,
                actor_id=normalized_actor_id,
                detail=detail,
                message=(
                    f"Apify actor {normalized_actor_id!r} failed with HTTP "
                    f"{response.status_code}{suffix}"
                ),
            )

        try:
            payload: object = response.json()
        except ValueError as exc:
            from tempest_fastapi_sdk.exceptions.integration import ApifyRequestException

            raise ApifyRequestException(
                upstream_status=response.status_code,
                actor_id=normalized_actor_id,
                detail="invalid_json",
                message=(f"Apify actor {normalized_actor_id!r} returned invalid JSON"),
            ) from exc

        items: list[dict[str, JsonValue]] | None = _coerce_items_payload(payload)
        if items is None:
            from tempest_fastapi_sdk.exceptions.integration import ApifyRequestException

            raise ApifyRequestException(
                upstream_status=response.status_code,
                actor_id=normalized_actor_id,
                detail="invalid_items_payload",
                message=(
                    f"Apify actor {normalized_actor_id!r} returned a non-list "
                    "or non-object dataset payload"
                ),
            )
        return items


__all__: list[str] = [
    "APIFY_BASE_URL",
    "ApifyClient",
    "ApifyClientProtocol",
    "apify_http_client",
    "normalize_actor_id",
]
