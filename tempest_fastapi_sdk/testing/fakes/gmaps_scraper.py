"""In-memory stand-in for :class:`GmapsScraperClient` with zero network I/O.

:class:`FakeGmapsScraperClient` matches :class:`GmapsScraperClient` (and
:class:`~tempest_fastapi_sdk.geo.PlacesBackend`) in memory so services can
exercise keyword validation, job-payload construction, spatial radius
filtering, and failure paths (via :meth:`fail_next`) without running a
``gosom/google-maps-scraper`` Docker sidecar.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import JsonValue

from tempest_fastapi_sdk.geo.distance import haversine_km
from tempest_fastapi_sdk.geo.places import PlaceSchema
from tempest_fastapi_sdk.geo.schemas import Coordinate
from tempest_fastapi_sdk.integrations.places.gmaps_scraper.client import (
    MIN_GMAPS_MAX_TIME_SECONDS,
    GmapsScraperClient,
    _validate_keywords,
    _validate_positive_finite,
)
from tempest_fastapi_sdk.integrations.places.gmaps_scraper.parser import (
    parse_gmaps_csv,
)
from tempest_fastapi_sdk.testing.fakes._control import _Steerable


class FakeGmapsScraperClient(_Steerable):
    """In-memory stand-in for ``GmapsScraperClient`` and ``PlacesBackend``.

    Delegates :meth:`build_job` to :meth:`GmapsScraperClient.build_job` so
    payload validation (``fast_mode=True``, ``email=False``,
    ``max_time_seconds >= 180``, non-empty ``keywords``) stays identical to the
    real client. Registered places are filtered by great-circle distance using
    :func:`~tempest_fastapi_sdk.geo.haversine_km`.

    Example:
        >>> fake = FakeGmapsScraperClient(default_keywords=("padaria",))
        >>> fake.add_place(
        ...     PlaceSchema(
        ...         source="gmaps_scraper",
        ...         external_id="ChIJ1",
        ...         name="Padaria Central",
        ...         coordinate=Coordinate(latitude=-5.0892, longitude=-42.8019),
        ...     )
        ... )
        >>> places = await fake.search_nearby(
        ...     Coordinate(latitude=-5.0892, longitude=-42.8019),
        ...     radius_m=800,
        ... )
        >>> len(places)
        1

    Attributes:
        default_keywords (tuple[str, ...]): Fallback search keywords used by
            :meth:`search_nearby` when ``included_types`` is omitted.
        zoom (int): Default map zoom level.
        depth (int): Default pagination depth.
        lang (str): Default language code.
        max_time_seconds (int): Default server-side ``max_time`` budget in
            seconds.
        poll_seconds (float): Default polling interval in seconds.
        wait_seconds (float): Default wait deadline in seconds.
        jobs (list[dict[str, JsonValue]]): Every job payload produced during
            :meth:`scrape` or :meth:`search_nearby`, in order.
        scrape_calls (list[tuple[Coordinate, tuple[str, ...], int]]): Every
            ``(coordinate, keywords, radius_m)`` observed, in order.
        calls (list[str]): Methods that ran, in order.
    """

    def __init__(
        self,
        places: Sequence[PlaceSchema] = (),
        *,
        default_keywords: Sequence[str] = (),
        zoom: int = 15,
        depth: int = 1,
        lang: str = "pt",
        max_time_seconds: int = MIN_GMAPS_MAX_TIME_SECONDS,
        poll_seconds: float = 2.0,
        wait_seconds: float = 600.0,
    ) -> None:
        """Start with an optional initial catalog of places.

        Args:
            places (Sequence[PlaceSchema]): Initial places returned when they
                fall within the requested radius.
            default_keywords (Sequence[str]): Optional default keywords used by
                :meth:`search_nearby` when ``included_types`` is omitted.
            zoom (int): Default zoom level (1-21). Defaults to ``15``.
            depth (int): Default pagination depth (>= 1). Defaults to ``1``.
            lang (str): Default language code. Defaults to ``"pt"``.
            max_time_seconds (int): Default server-side ``max_time`` budget in
                seconds (>= 180). Defaults to ``180``.
            poll_seconds (float): Default polling interval in seconds (> 0).
                Defaults to ``2.0``.
            wait_seconds (float): Default wait deadline in seconds (> 0).
                Defaults to ``600.0``.

        Raises:
            ValueError: When any default parameter is out of range or
                ``default_keywords`` contains a blank string.
        """
        super().__init__()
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
        self._places: list[PlaceSchema] = list(places)
        self.jobs: list[dict[str, JsonValue]] = []
        self.scrape_calls: list[tuple[Coordinate, tuple[str, ...], int]] = []

    def add_place(self, place: PlaceSchema) -> None:
        """Register one place in the in-memory catalog.

        Args:
            place (PlaceSchema): Place to include in future scrape results.
        """
        self._places.append(place)

    def add_csv(self, text: str) -> list[PlaceSchema]:
        """Parse a CSV snapshot via :func:`parse_gmaps_csv` and register its places.

        Args:
            text (str): Raw CSV content exported by
                ``gosom/google-maps-scraper``.

        Returns:
            list[PlaceSchema]: The newly parsed and registered places.
        """
        parsed: list[PlaceSchema] = parse_gmaps_csv(text)
        self._places.extend(parsed)
        return parsed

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
        """Build a hardened job payload using :meth:`GmapsScraperClient.build_job`.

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
        """
        return GmapsScraperClient.build_job(
            coordinate,
            keywords=keywords,
            radius_m=radius_m,
            zoom=zoom,
            depth=depth,
            lang=lang,
            max_time_seconds=max_time_seconds,
        )

    def _execute_scrape(
        self,
        coordinate: Coordinate,
        *,
        keywords: Sequence[str],
        radius_m: int,
        zoom: int | None,
        depth: int | None,
        lang: str | None,
        max_time_seconds: int | None,
        poll_seconds: float | None,
        wait_seconds: float | None,
    ) -> list[PlaceSchema]:
        """Validate arguments, record the job payload, and filter places by radius.

        Args:
            coordinate (Coordinate): Center coordinate.
            keywords (Sequence[str]): Search keywords.
            radius_m (int): Search radius in meters.
            zoom (int | None): Optional zoom override.
            depth (int | None): Optional depth override.
            lang (str | None): Optional language override.
            max_time_seconds (int | None): Optional ``max_time`` override.
            poll_seconds (float | None): Optional poll interval override.
            wait_seconds (float | None): Optional wait deadline override.

        Returns:
            list[PlaceSchema]: Registered places within ``radius_m`` meters.
        """
        _validate_positive_finite(
            self.poll_seconds if poll_seconds is None else poll_seconds,
            name="poll_seconds",
        )
        _validate_positive_finite(
            self.wait_seconds if wait_seconds is None else wait_seconds,
            name="wait_seconds",
        )
        payload: dict[str, JsonValue] = self.build_job(
            coordinate,
            keywords=keywords,
            radius_m=radius_m,
            zoom=self.zoom if zoom is None else zoom,
            depth=self.depth if depth is None else depth,
            lang=self.lang if lang is None else lang,
            max_time_seconds=(
                self.max_time_seconds if max_time_seconds is None else max_time_seconds
            ),
        )
        self.jobs.append(payload)
        self.scrape_calls.append((coordinate, tuple(keywords), radius_m))
        return [
            place
            for place in self._places
            if place.coordinate is not None
            and haversine_km(coordinate, place.coordinate) * 1000.0 <= radius_m
        ]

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
        """Record a scrape job and return registered places within ``radius_m``.

        Args:
            coordinate (Coordinate): Center coordinate of the search area.
            keywords (Sequence[str]): One or more non-empty search queries.
            radius_m (int): Search radius in meters (``> 0``). Defaults to
                ``800``.
            zoom (int | None): Optional zoom override.
            depth (int | None): Optional pagination depth override.
            lang (str | None): Optional language override.
            max_time_seconds (int | None): Optional ``max_time`` override
                (``>= 180``).
            poll_seconds (float | None): Optional poll interval override
                (``> 0``).
            wait_seconds (float | None): Optional wait deadline override
                (``> 0``).

        Returns:
            list[PlaceSchema]: Registered places within ``radius_m`` meters.

        Raises:
            ValueError: When any parameter violates the real client's rules.
            BaseException: Whatever :meth:`fail_next` queued.
        """
        self._record("scrape")
        return self._execute_scrape(
            coordinate,
            keywords=keywords,
            radius_m=radius_m,
            zoom=zoom,
            depth=depth,
            lang=lang,
            max_time_seconds=max_time_seconds,
            poll_seconds=poll_seconds,
            wait_seconds=wait_seconds,
        )

    async def search_nearby(
        self,
        coordinate: Coordinate,
        *,
        radius_m: int = 800,
        included_types: Sequence[str] | None = None,
    ) -> list[PlaceSchema]:
        """Return registered places near ``coordinate``, matching ``PlacesBackend``.

        Args:
            coordinate (Coordinate): Center coordinate of the search.
            radius_m (int): Search radius in meters (``> 0``). Defaults to
                ``800``.
            included_types (Sequence[str] | None): Optional search keywords for
                this call; falls back to :attr:`default_keywords` when
                ``None``.

        Returns:
            list[PlaceSchema]: Registered places within ``radius_m`` meters.

        Raises:
            ValueError: When neither ``included_types`` nor
                :attr:`default_keywords` provides a keyword, or when
                ``radius_m <= 0``.
            BaseException: Whatever :meth:`fail_next` queued.
        """
        self._record("search_nearby")
        keywords: Sequence[str] = (
            included_types if included_types is not None else self.default_keywords
        )
        if not keywords:
            raise ValueError(
                "keywords must be non-empty; pass included_types or configure "
                "default_keywords on FakeGmapsScraperClient"
            )
        return self._execute_scrape(
            coordinate,
            keywords=keywords,
            radius_m=radius_m,
            zoom=None,
            depth=None,
            lang=None,
            max_time_seconds=None,
            poll_seconds=None,
            wait_seconds=None,
        )


__all__: list[str] = ["FakeGmapsScraperClient"]
