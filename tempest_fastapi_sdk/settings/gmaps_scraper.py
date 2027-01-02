"""Settings mixin for the ``gosom/google-maps-scraper`` sidecar client.

Kept in its own module rather than in :mod:`tempest_fastapi_sdk.settings.mixins`
and re-exported from :mod:`tempest_fastapi_sdk.settings` like every other mixin.
"""

from __future__ import annotations

from pydantic import Field
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings


class GmapsScraperHTTPKwargs(TypedDict, closed=True):
    """Keyword arguments for ``gmaps_scraper_http_client`` and ``HTTPClient``.

    Returned by :meth:`GmapsScraperSettings.gmaps_scraper_http_kwargs`, typed
    so the splat is statically checked against both
    :func:`~tempest_fastapi_sdk.integrations.places.gmaps_scraper.gmaps_scraper_http_client`
    and :class:`~tempest_fastapi_sdk.utils.HTTPClient`.

    Attributes:
        base_url (str): Sidecar base URL (``GMAPS_SCRAPER_URL``).
        timeout (float): Per-request HTTP timeout in seconds
            (``GMAPS_SCRAPER_TIMEOUT``).
    """

    base_url: str
    timeout: float


class GmapsScraperSettings(BaseAppSettings):
    """Connection and job-polling settings for the Google Maps scraper sidecar.

    Opt-in by default (``GMAPS_SCRAPER_ENABLED=False``) because the scraper
    runs as an optional sidecar container. When enabled in production,
    :meth:`production_violations` refuses an empty ``GMAPS_SCRAPER_URL``.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        GMAPS_SCRAPER_ENABLED (bool): Opt-in switch for the scraper sidecar.
            ``False`` skips the production URL check and appends
            ``"gmaps_scraper"`` to :meth:`disabled_integrations`.
            Default: ``False``.
        GMAPS_SCRAPER_URL (str): Internal base URL of the sidecar (for example
            ``"http://gmaps-scraper:8080"``). Default: ``""``.
        GMAPS_SCRAPER_TIMEOUT (float): Per-request HTTP timeout in seconds.
            Must be strictly positive. Default: ``30.0``.
        GMAPS_SCRAPER_POLL_SECONDS (float): Delay between job status polls in
            seconds. Must be strictly positive. Default: ``2.0``.
        GMAPS_SCRAPER_WAIT_SECONDS (float): Maximum total time to wait for a
            scraping job to finish before raising
            :class:`~tempest_fastapi_sdk.exceptions.GmapsScraperJobError`.
            Must be strictly positive. Default: ``600.0``.
        GMAPS_SCRAPER_MAX_TIME_SECONDS (int): Server-side ``max_time`` budget
            sent to the scraper in nanoseconds. ``gosom/google-maps-scraper``
            rejects values under 180 seconds. Default: ``180``.
    """

    GMAPS_SCRAPER_ENABLED: bool = Field(
        default=False,
        title="Google Maps scraper enabled",
        description=(
            "Opt-in switch for the gosom/google-maps-scraper sidecar. False "
            "skips the production URL check and lists 'gmaps_scraper' in "
            "disabled_integrations()."
        ),
        examples=[False, True],
    )
    GMAPS_SCRAPER_URL: str = Field(
        default="",
        title="Google Maps scraper sidecar URL",
        description=(
            "Internal base URL of the gosom/google-maps-scraper sidecar "
            "(never expose the sidecar on a public port)."
        ),
        examples=["", "http://gmaps-scraper:8080"],
    )
    GMAPS_SCRAPER_TIMEOUT: float = Field(
        default=30.0,
        gt=0,
        allow_inf_nan=False,
        title="Google Maps scraper HTTP timeout (seconds)",
        description="Per-request HTTP timeout when talking to the sidecar.",
        examples=[30.0, 60.0],
    )
    GMAPS_SCRAPER_POLL_SECONDS: float = Field(
        default=2.0,
        gt=0,
        allow_inf_nan=False,
        title="Google Maps scraper poll interval (seconds)",
        description="Seconds to wait between GET /api/v1/jobs/{id} polls.",
        examples=[2.0, 5.0],
    )
    GMAPS_SCRAPER_WAIT_SECONDS: float = Field(
        default=600.0,
        gt=0,
        allow_inf_nan=False,
        title="Google Maps scraper max wait (seconds)",
        description="Client-side deadline in seconds to wait for a job to finish.",
        examples=[600.0, 900.0],
    )
    GMAPS_SCRAPER_MAX_TIME_SECONDS: int = Field(
        default=180,
        ge=180,
        title="Google Maps scraper job max_time (seconds)",
        description=(
            "Server-side job time budget in seconds (sent to Go as "
            "nanoseconds). Minimum accepted by the scraper is 180 seconds."
        ),
        examples=[180, 300],
    )

    def production_violations(self) -> list[str]:
        """Refuse an enabled scraper without a sidecar URL in production.

        Skipped entirely when ``GMAPS_SCRAPER_ENABLED`` is ``False``.

        Returns:
            list[str]: The parent's entries, plus one when
            ``GMAPS_SCRAPER_ENABLED`` is ``True`` and ``GMAPS_SCRAPER_URL`` is
            empty.
        """
        violations: list[str] = super().production_violations()
        if not self.GMAPS_SCRAPER_ENABLED:
            return violations
        if not self.GMAPS_SCRAPER_URL.strip():
            violations.append(
                "GMAPS_SCRAPER_URL: empty while GMAPS_SCRAPER_ENABLED is true"
            )
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"gmaps_scraper"`` when ``GMAPS_SCRAPER_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"gmaps_scraper"`` when
            disabled.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.GMAPS_SCRAPER_ENABLED:
            disabled.append("gmaps_scraper")
        return disabled

    def gmaps_scraper_http_kwargs(self) -> GmapsScraperHTTPKwargs:
        """Map these settings onto ``gmaps_scraper_http_client``.

        Use as::

            http = gmaps_scraper_http_client(
                **settings.gmaps_scraper_http_kwargs()
            )

        Returns:
            GmapsScraperHTTPKwargs: ``base_url`` and ``timeout`` ready to
            splat into :func:`gmaps_scraper_http_client` or
            :class:`~tempest_fastapi_sdk.utils.HTTPClient`.
        """
        return {
            "base_url": self.GMAPS_SCRAPER_URL,
            "timeout": self.GMAPS_SCRAPER_TIMEOUT,
        }


__all__: list[str] = ["GmapsScraperHTTPKwargs", "GmapsScraperSettings"]
