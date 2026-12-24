"""Async client for a hardened ``gosom/google-maps-scraper`` sidecar.

Talks to the scraper REST v1 API (``POST /api/v1/jobs``,
``GET /api/v1/jobs/{id}``, ``GET /api/v1/jobs/{id}/download``,
``DELETE /api/v1/jobs/{id}``) over :class:`~tempest_fastapi_sdk.utils.HTTPClient`
and satisfies :class:`~tempest_fastapi_sdk.geo.PlacesBackend`.

Hardening enforced directly in the Python API:

* :meth:`GmapsScraperClient.build_job` always locks ``fast_mode=True`` and
  ``email=False`` and intentionally omits ``fast_mode``, ``email`` and
  ``proxies`` parameters so callers cannot spin up headless Chromium or route
  traffic through unverified proxies by accident.
* ``max_time_seconds`` is enforced to be at least
  :data:`MIN_GMAPS_MAX_TIME_SECONDS` (180 seconds, converted to Go
  nanoseconds).
* Every ``job_id`` returned by the sidecar is validated against path traversal
  before building any URL path.
* ``DELETE /api/v1/jobs/{id}`` always runs in a ``finally`` block so finished,
  failed and timed-out jobs do not accumulate on the sidecar's filesystem,
  while logging and swallowing cleanup errors to preserve the primary failure.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

from pydantic import JsonValue
from tempest_geo.places import PlaceSchema
from tempest_geo.schemas import Coordinate

from tempest_fastapi_sdk.integrations.places.gmaps_scraper.parser import (
    parse_gmaps_csv,
)
from tempest_fastapi_sdk.utils.http_client import HTTPClient

if TYPE_CHECKING:
    import httpx

    from tempest_fastapi_sdk.utils.retry import RetryPolicy

_logger: logging.Logger = logging.getLogger(__name__)

MIN_GMAPS_MAX_TIME_SECONDS: Final[int] = 180
"""Minimum ``max_time`` accepted by ``gosom/google-maps-scraper`` (3 minutes)."""

_NANOSECONDS_PER_SECOND: Final[int] = 1_000_000_000
_FORBIDDEN_JOB_ID_CHARS: Final[tuple[str, ...]] = ("/", "\\", "?", "#", "%")


def _validate_keywords(keywords: Sequence[str]) -> list[str]:
    """Validate and trim a non-empty keyword sequence for a scraper job.

    Args:
        keywords (Sequence[str]): Search queries supplied by the caller.

    Returns:
        list[str]: Trimmed non-empty keywords in original order.

    Raises:
        ValueError: When ``keywords`` is empty or contains any blank string.
    """
    if isinstance(keywords, str | bytes):
        raise ValueError("keywords must be a sequence of strings, not a single string")
    cleaned: list[str] = []
    for raw in keywords:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("every keyword must be a non-empty string")
        cleaned.append(raw.strip())
    if not cleaned:
        raise ValueError("keywords must contain at least one search term")
    return cleaned


def _validate_job_id(job_id: str) -> str:
    """Validate a sidecar ``job_id`` against path traversal and injection.

    Args:
        job_id (str): Job identifier returned by ``POST /api/v1/jobs``.

    Returns:
        str: Validated job identifier safe to embed as a single URL segment.

    Raises:
        ValueError: When ``job_id`` is blank, is a dot segment (``.`` or
            ``..``), contains ``..`` or URL-reserved delimiters, or carries
            whitespace or control characters.
    """
    if (
        not job_id
        or job_id in {".", ".."}
        or ".." in job_id
        or any(ch in job_id for ch in _FORBIDDEN_JOB_ID_CHARS)
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in job_id)
    ):
        raise ValueError(f"invalid gmaps-scraper job_id: {job_id!r}")
    return job_id


def _validate_positive_finite(value: float, *, name: str) -> float:
    """Ensure a numeric duration parameter is finite and strictly positive.

    Args:
        value (float): Candidate duration in seconds.
        name (str): Parameter name included in the error message.

    Returns:
        float: The validated finite positive value.

    Raises:
        ValueError: When ``value`` is boolean, non-finite, or ``<= 0``.
    """
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return float(value)


def gmaps_scraper_http_client(
    base_url: str,
    *,
    timeout: float = 30.0,
    retry_policy: RetryPolicy | None = None,
    extra_headers: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HTTPClient:
    """Build an :class:`~tempest_fastapi_sdk.utils.HTTPClient` for the scraper sidecar.

    Args:
        base_url (str): Internal base URL of the ``gosom/google-maps-scraper``
            sidecar (for example ``"http://gmaps-scraper:8080"``).
        timeout (float): Per-request HTTP timeout in seconds. Must be strictly
            positive. Defaults to ``30.0``.
        retry_policy (RetryPolicy | None): Optional retry policy forwarded to
            :class:`~tempest_fastapi_sdk.utils.HTTPClient`.
        extra_headers (Mapping[str, str] | None): Optional extra headers merged
            on top of ``{"Accept": "application/json"}``.
        transport (httpx.AsyncBaseTransport | None): Transport override (for
            example ``httpx.MockTransport`` in offline tests).

    Returns:
        HTTPClient: Configured HTTP client ready for
        :class:`GmapsScraperClient`.

    Raises:
        ValueError: When ``base_url`` is blank or ``timeout`` is not finite
            and positive.
    """
    cleaned_url: str = base_url.strip()
    if not cleaned_url:
        raise ValueError("base_url must be a non-empty URL")
    validated_timeout: float = _validate_positive_finite(timeout, name="timeout")
    headers: dict[str, str] = {"Accept": "application/json"}
    if extra_headers is not None:
        headers.update(extra_headers)
    return HTTPClient(
        base_url=cleaned_url,
        timeout=validated_timeout,
        retry_policy=retry_policy,
        default_headers=headers,
        transport=transport,
    )


class GmapsScraperClient:
    """Async client for ``gosom/google-maps-scraper`` satisfying ``PlacesBackend``.

    Wraps a caller-owned :class:`~tempest_fastapi_sdk.utils.HTTPClient` pointed at
    the sidecar. Supports direct scraping with explicit keywords via
    :meth:`scrape` as well as provider-agnostic discovery through
    :meth:`search_nearby` (implementing
    :class:`~tempest_fastapi_sdk.geo.PlacesBackend`).

    Attributes:
        default_keywords (tuple[str, ...]): Fallback search keywords used by
            :meth:`search_nearby` when ``included_types`` is omitted.
        zoom (int): Default map zoom level (1-21).
        depth (int): Default pagination depth (>= 1).
        lang (str): Default ISO language code sent to Google Maps.
        max_time_seconds (int): Default server-side job budget in seconds
            (>= 180).
        poll_seconds (float): Default polling interval in seconds.
        wait_seconds (float): Default client-side job deadline in seconds.
    """

    def __init__(
        self,
        client: HTTPClient,
        *,
        default_keywords: Sequence[str] = (),
        zoom: int = 15,
        depth: int = 1,
        lang: str = "pt",
        max_time_seconds: int = MIN_GMAPS_MAX_TIME_SECONDS,
        poll_seconds: float = 2.0,
        wait_seconds: float = 600.0,
    ) -> None:
        """Initialize the Google Maps scraper client.

        Args:
            client (HTTPClient): Caller-owned HTTP client built with
                :func:`gmaps_scraper_http_client` or
                ``HTTPClient(**settings.gmaps_scraper_http_kwargs())``.
            default_keywords (Sequence[str]): Optional default keywords used
                when :meth:`search_nearby` is called without
                ``included_types``.
            zoom (int): Default map zoom level between ``1`` and ``21``.
                Defaults to ``15``.
            depth (int): Default scroll/pagination depth (``>= 1``).
                Defaults to ``1``.
            lang (str): Default language tag (for example ``"pt"``).
                Defaults to ``"pt"``.
            max_time_seconds (int): Default server-side ``max_time`` budget in
                seconds. Must be ``>= 180``. Defaults to ``180``.
            poll_seconds (float): Default polling interval in seconds. Must be
                ``> 0``. Defaults to ``2.0``.
            wait_seconds (float): Default total wait deadline in seconds. Must
                be ``> 0``. Defaults to ``600.0``.

        Raises:
            ValueError: When any default parameter is out of range or
                ``default_keywords`` contains a blank string.
        """
        if default_keywords:
            self.default_keywords: tuple[str, ...] = tuple(
                _validate_keywords(default_keywords)
            )
        else:
            self.default_keywords = ()
        if not (1 <= zoom <= 21):
            raise ValueError("zoom must be between 1 and 21")
        if depth < 1:
            raise ValueError("depth must be >= 1")
        cleaned_lang: str = lang.strip()
        if not cleaned_lang:
            raise ValueError("lang must be a non-empty string")
        if max_time_seconds < MIN_GMAPS_MAX_TIME_SECONDS:
            raise ValueError(
                f"max_time_seconds must be >= {MIN_GMAPS_MAX_TIME_SECONDS}"
            )
        self._client: HTTPClient = client
        self.zoom: int = zoom
        self.depth: int = depth
        self.lang: str = cleaned_lang
        self.max_time_seconds: int = max_time_seconds
        self.poll_seconds: float = _validate_positive_finite(
            poll_seconds, name="poll_seconds"
        )
        self.wait_seconds: float = _validate_positive_finite(
            wait_seconds, name="wait_seconds"
        )

    @staticmethod
    def build_job(
        coordinate: Coordinate,
        *,
        keywords: Sequence[str],
        radius_m: int = 800,
        zoom: int = 15,
        depth: int = 1,
        lang: str = "pt",
        max_time_seconds: int = MIN_GMAPS_MAX_TIME_SECONDS,
    ) -> dict[str, JsonValue]:
        """Build a hardened ``POST /api/v1/jobs`` payload for the sidecar.

        Always pins ``fast_mode=True`` and ``email=False``, never emits a
        ``proxies`` field, and converts ``max_time_seconds`` to Go
        nanoseconds.

        Args:
            coordinate (Coordinate): Center coordinate of the search area.
            keywords (Sequence[str]): One or more non-empty search terms.
            radius_m (int): Search radius in meters (``> 0``). Defaults to
                ``800``.
            zoom (int): Map zoom level between ``1`` and ``21``. Defaults to
                ``15``.
            depth (int): Pagination depth (``>= 1``). Defaults to ``1``.
            lang (str): Language code sent to Google Maps. Defaults to
                ``"pt"``.
            max_time_seconds (int): Server-side job timeout in seconds
                (``>= 180``). Defaults to ``180``.

        Returns:
            dict[str, JsonValue]: JSON-serializable job creation payload.

        Raises:
            ValueError: When ``keywords`` is empty or contains blank entries,
                ``radius_m <= 0``, ``zoom`` is outside ``1..21``,
                ``depth < 1``, ``lang`` is blank, or
                ``max_time_seconds < 180``.
        """
        cleaned_keywords: list[str] = _validate_keywords(keywords)
        if radius_m <= 0:
            raise ValueError("radius_m must be > 0")
        if not (1 <= zoom <= 21):
            raise ValueError("zoom must be between 1 and 21")
        if depth < 1:
            raise ValueError("depth must be >= 1")
        cleaned_lang: str = lang.strip()
        if not cleaned_lang:
            raise ValueError("lang must be a non-empty string")
        if max_time_seconds < MIN_GMAPS_MAX_TIME_SECONDS:
            raise ValueError(
                f"max_time_seconds must be >= {MIN_GMAPS_MAX_TIME_SECONDS}"
            )
        keywords_payload: list[JsonValue] = list(cleaned_keywords)
        return {
            "name": f"tempest-{coordinate.latitude:.5f}-{coordinate.longitude:.5f}",
            "keywords": keywords_payload,
            "lang": cleaned_lang,
            "zoom": zoom,
            "lat": str(coordinate.latitude),
            "lon": str(coordinate.longitude),
            "fast_mode": True,
            "radius": radius_m,
            "depth": depth,
            "email": False,
            "max_time": max_time_seconds * _NANOSECONDS_PER_SECOND,
        }

    async def scrape(
        self,
        coordinate: Coordinate,
        *,
        keywords: Sequence[str],
        radius_m: int = 800,
        zoom: int | None = None,
        depth: int | None = None,
        lang: str | None = None,
        max_time_seconds: int | None = None,
        poll_seconds: float | None = None,
        wait_seconds: float | None = None,
    ) -> list[PlaceSchema]:
        """Submit a scraping job, poll until completion, parse CSV and delete the job.

        Always issues ``DELETE /api/v1/jobs/{job_id}`` in a ``finally`` block
        after the job is created — including when the job fails, times out, or
        raises an HTTP error — logging cleanup failures at ``WARNING`` without
        masking the original exception.

        Args:
            coordinate (Coordinate): Center coordinate of the search area.
            keywords (Sequence[str]): One or more non-empty search queries.
            radius_m (int): Search radius in meters (``> 0``). Defaults to
                ``800``.
            zoom (int | None): Optional zoom override (defaults to
                :attr:`zoom`).
            depth (int | None): Optional pagination depth override (defaults
                to :attr:`depth`).
            lang (str | None): Optional language override (defaults to
                :attr:`lang`).
            max_time_seconds (int | None): Optional server-side time budget in
                seconds (``>= 180``, defaults to :attr:`max_time_seconds`).
            poll_seconds (float | None): Optional polling interval in seconds
                (``> 0``, defaults to :attr:`poll_seconds`).
            wait_seconds (float | None): Optional client-side wait deadline in
                seconds (``> 0``, defaults to :attr:`wait_seconds`).

        Returns:
            list[PlaceSchema]: Deduplicated places parsed from the job's CSV.

        Raises:
            ValueError: When input parameters or the returned ``job_id`` are
                invalid.
            GmapsScraperJobError: When the sidecar omits ``id``, reports
                ``status="failed"``, or exceeds ``wait_seconds``.
            httpx.HTTPStatusError: When the sidecar responds with a non-2xx
                status on job creation, polling, or CSV download.
        """
        effective_zoom: int = self.zoom if zoom is None else zoom
        effective_depth: int = self.depth if depth is None else depth
        effective_lang: str = self.lang if lang is None else lang
        effective_max_time: int = (
            self.max_time_seconds if max_time_seconds is None else max_time_seconds
        )
        effective_poll: float = _validate_positive_finite(
            self.poll_seconds if poll_seconds is None else poll_seconds,
            name="poll_seconds",
        )
        effective_wait: float = _validate_positive_finite(
            self.wait_seconds if wait_seconds is None else wait_seconds,
            name="wait_seconds",
        )

        payload: dict[str, JsonValue] = self.build_job(
            coordinate,
            keywords=keywords,
            radius_m=radius_m,
            zoom=effective_zoom,
            depth=effective_depth,
            lang=effective_lang,
            max_time_seconds=effective_max_time,
        )

        create_response: httpx.Response = await self._client.post(
            "/api/v1/jobs",
            json=payload,
        )
        create_response.raise_for_status()
        created_body: JsonValue = create_response.json()
        if not isinstance(created_body, Mapping):
            from tempest_fastapi_sdk.exceptions.integration import GmapsScraperJobError

            raise GmapsScraperJobError(
                message="gmaps-scraper returned a non-object response on job creation"
            )
        raw_job_id: JsonValue = created_body.get("id")
        if not isinstance(raw_job_id, str):
            from tempest_fastapi_sdk.exceptions.integration import GmapsScraperJobError

            raise GmapsScraperJobError(
                message="gmaps-scraper job creation response is missing string 'id'"
            )
        job_id: str = _validate_job_id(raw_job_id)
        encoded_id: str = quote(job_id, safe="")

        try:
            deadline: float = time.monotonic() + effective_wait
            while True:
                status_response: httpx.Response = await self._client.get(
                    f"/api/v1/jobs/{encoded_id}"
                )
                status_response.raise_for_status()
                status_body: JsonValue = status_response.json()
                if not isinstance(status_body, Mapping):
                    from tempest_fastapi_sdk.exceptions.integration import (
                        GmapsScraperJobError,
                    )

                    raise GmapsScraperJobError(
                        job_id=job_id,
                        message="gmaps-scraper returned a non-object job status",
                    )
                raw_status: JsonValue = status_body.get("status")
                if raw_status is None:
                    raw_status = status_body.get("Status")
                status: str = (
                    raw_status.strip().lower() if isinstance(raw_status, str) else ""
                )
                if status == "ok":
                    break
                if status == "failed":
                    raw_reason: JsonValue = status_body.get("error") or status_body.get(
                        "message"
                    )
                    reason: str | None = (
                        raw_reason.strip()
                        if isinstance(raw_reason, str) and raw_reason.strip()
                        else None
                    )
                    detail_msg: str = (
                        f"gmaps-scraper job {job_id!r} failed: {reason}"
                        if reason is not None
                        else f"gmaps-scraper job {job_id!r} failed"
                    )
                    from tempest_fastapi_sdk.exceptions.integration import (
                        GmapsScraperJobError,
                    )

                    raise GmapsScraperJobError(
                        job_id=job_id,
                        status="failed",
                        reason=reason,
                        message=detail_msg,
                    )
                remaining: float = deadline - time.monotonic()
                if remaining <= 0.0:
                    from tempest_fastapi_sdk.exceptions.integration import (
                        GmapsScraperJobError,
                    )

                    raise GmapsScraperJobError(
                        job_id=job_id,
                        status=status or "timeout",
                        reason="timeout",
                        message=(
                            f"gmaps-scraper job {job_id!r} timed out after "
                            f"{effective_wait}s"
                        ),
                    )
                await asyncio.sleep(min(effective_poll, remaining))

            download_response: httpx.Response = await self._client.get(
                f"/api/v1/jobs/{encoded_id}/download"
            )
            download_response.raise_for_status()
            return parse_gmaps_csv(download_response.text)
        finally:
            try:
                delete_response: httpx.Response = await self._client.delete(
                    f"/api/v1/jobs/{encoded_id}"
                )
                delete_response.raise_for_status()
            except Exception:
                _logger.warning(
                    "Failed to delete gmaps-scraper job %s during cleanup",
                    job_id,
                    exc_info=True,
                )

    async def search_nearby(
        self,
        coordinate: Coordinate,
        *,
        radius_m: int = 800,
        included_types: Sequence[str] | None = None,
    ) -> list[PlaceSchema]:
        """Search places near ``coordinate``, implementing :class:`PlacesBackend`.

        Uses ``included_types`` as scraper keywords when supplied, falling back
        to :attr:`default_keywords` configured at client construction time.

        Args:
            coordinate (Coordinate): Center coordinate of the search.
            radius_m (int): Search radius in meters (``> 0``). Defaults to
                ``800``.
            included_types (Sequence[str] | None): Optional search keywords for
                this call; falls back to :attr:`default_keywords` when
                ``None``.

        Returns:
            list[PlaceSchema]: Deduplicated places returned by the scraper.

        Raises:
            ValueError: When neither ``included_types`` nor
                :attr:`default_keywords` provides at least one keyword, or when
                ``radius_m <= 0``.
            GmapsScraperJobError: When the scraping job fails or times out.
            httpx.HTTPStatusError: When the sidecar returns a non-2xx status.
        """
        keywords: Sequence[str] = (
            included_types if included_types is not None else self.default_keywords
        )
        if not keywords:
            raise ValueError(
                "keywords must be non-empty; pass included_types or configure "
                "default_keywords on GmapsScraperClient"
            )
        return await self.scrape(
            coordinate,
            keywords=keywords,
            radius_m=radius_m,
        )


__all__: list[str] = [
    "MIN_GMAPS_MAX_TIME_SECONDS",
    "GmapsScraperClient",
    "gmaps_scraper_http_client",
]
