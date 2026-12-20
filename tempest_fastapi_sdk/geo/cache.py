"""Geocoding cache — a pluggable string store plus a backend wrapper.

Re-exported from :mod:`tempest_geo.cache` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.cache import (
    DEFAULT_GEOCODE_CACHE_KEY_PREFIX as DEFAULT_GEOCODE_CACHE_KEY_PREFIX,
)
from tempest_geo.cache import (
    DEFAULT_GEOCODE_CACHE_PRECISION as DEFAULT_GEOCODE_CACHE_PRECISION,
)
from tempest_geo.cache import (
    DEFAULT_GEOCODE_CACHE_TTL_SECONDS as DEFAULT_GEOCODE_CACHE_TTL_SECONDS,
)
from tempest_geo.cache import CachedGeocodingBackend as CachedGeocodingBackend
from tempest_geo.cache import GeocodeCacheStore as GeocodeCacheStore
from tempest_geo.cache import InMemoryGeocodeCacheStore as InMemoryGeocodeCacheStore
from tempest_geo.cache import RedisGeocodeCacheStore as RedisGeocodeCacheStore

__all__: list[str] = [
    "DEFAULT_GEOCODE_CACHE_KEY_PREFIX",
    "DEFAULT_GEOCODE_CACHE_PRECISION",
    "DEFAULT_GEOCODE_CACHE_TTL_SECONDS",
    "CachedGeocodingBackend",
    "GeocodeCacheStore",
    "InMemoryGeocodeCacheStore",
    "RedisGeocodeCacheStore",
]
