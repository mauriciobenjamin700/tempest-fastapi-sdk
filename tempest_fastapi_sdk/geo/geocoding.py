"""Geocoding — address <-> coordinate — via Nominatim (OSM), no paid key.

Re-exported from :mod:`tempest_geo.geocoding` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.geocoding import (
    DEFAULT_MAX_RETRY_AFTER_SECONDS as DEFAULT_MAX_RETRY_AFTER_SECONDS,
)
from tempest_geo.geocoding import (
    DEFAULT_NOMINATIM_BASE_URL as DEFAULT_NOMINATIM_BASE_URL,
)
from tempest_geo.geocoding import GeocodingBackend as GeocodingBackend
from tempest_geo.geocoding import NominatimBackend as NominatimBackend
from tempest_geo.geocoding import RetryingGeocoder as RetryingGeocoder

__all__: list[str] = [
    "DEFAULT_MAX_RETRY_AFTER_SECONDS",
    "DEFAULT_NOMINATIM_BASE_URL",
    "GeocodingBackend",
    "NominatimBackend",
    "RetryingGeocoder",
]
