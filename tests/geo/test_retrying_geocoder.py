"""``RetryingGeocoder`` through the SDK path, as the geo recipe uses it (#1208).

The retry rules belong to the ``tempest-geo`` suite. Here: the recipe's
wiring, which is the SDK's ``RetryPolicy`` and ``resolve_br_coordinate``
around ``NominatimBackend``.
"""

from __future__ import annotations

import httpx
import pytest

from tempest_fastapi_sdk.geo import (
    Coordinate,
    GeocodingBackend,
    NominatimBackend,
    RetryingGeocoder,
    resolve_br_coordinate,
    uf_centroid,
)
from tempest_fastapi_sdk.utils import RetryPolicy

FOUND: Coordinate = Coordinate(latitude=-5.0845, longitude=-42.8016)
"""Where the fake Nominatim puts every address."""


class FlakyNominatim:
    """A transport that fails with each scripted answer, then finds the place.

    Attributes:
        calls (int): Requests received.
    """

    def __init__(self, *failures: int | httpx.TransportError) -> None:
        """Script the failures.

        Args:
            *failures (int | httpx.TransportError): A status to answer or an
                error to raise, one per request, in order.
        """
        self.calls: int = 0
        self._failures: list[int | httpx.TransportError] = list(failures)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request.

        Args:
            request (httpx.Request): The request.

        Returns:
            httpx.Response: The scripted status, or one match.

        Raises:
            httpx.TransportError: When the script says so.
        """
        self.calls += 1
        if self._failures:
            failure = self._failures.pop(0)
            if isinstance(failure, httpx.TransportError):
                raise failure
            return httpx.Response(failure)
        return httpx.Response(
            200,
            json=[
                {
                    "lat": str(FOUND.latitude),
                    "lon": str(FOUND.longitude),
                    "display_name": "Avenida Frei Serafim",
                }
            ],
        )


async def _resolve(transport: FlakyNominatim, *, retry: bool) -> Coordinate | None:
    """Resolve one address through the fake server.

    Args:
        transport (FlakyNominatim): The fake server.
        retry (bool): Whether to wrap the backend in ``RetryingGeocoder``.

    Returns:
        Coordinate | None: What ``resolve_br_coordinate`` answered.
    """
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        geocoder: GeocodingBackend = NominatimBackend(
            http_client=client, user_agent="tests/1.0"
        )
        if retry:
            geocoder = RetryingGeocoder(
                geocoder,
                policy=RetryPolicy(max_attempts=3, backoff_initial_seconds=0.0),
            )
        return await resolve_br_coordinate(
            geocoder=geocoder, uf="PI", address="Av. Frei Serafim", city="Teresina"
        )


async def test_a_transient_failure_no_longer_ends_in_the_centroid() -> None:
    transport = FlakyNominatim(httpx.ConnectError("refused"), 429)

    assert await _resolve(transport, retry=True) == FOUND
    assert transport.calls == 3


async def test_without_the_wrapper_one_failure_ends_in_the_centroid() -> None:
    transport = FlakyNominatim(httpx.ConnectError("refused"))

    assert await _resolve(transport, retry=False) == uf_centroid("PI")
    assert transport.calls == 1


@pytest.mark.parametrize("status", [400, 403, 404])
async def test_another_4xx_is_not_retried(status: int) -> None:
    transport = FlakyNominatim(status)

    assert await _resolve(transport, retry=True) == uf_centroid("PI")
    assert transport.calls == 1
