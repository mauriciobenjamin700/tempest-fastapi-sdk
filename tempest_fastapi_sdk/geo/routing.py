"""Real road routing via OSRM — free, open-source, no paid API key.

Re-exported from :mod:`tempest_geo.routing` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.routing import DEFAULT_MODE_PROFILES as DEFAULT_MODE_PROFILES
from tempest_geo.routing import DEFAULT_OSRM_BASE_URL as DEFAULT_OSRM_BASE_URL
from tempest_geo.routing import DEFAULT_OSRM_MAX_POINTS as DEFAULT_OSRM_MAX_POINTS
from tempest_geo.routing import OSRMBackend as OSRMBackend
from tempest_geo.routing import RoutingBackend as RoutingBackend

__all__: list[str] = [
    "DEFAULT_MODE_PROFILES",
    "DEFAULT_OSRM_BASE_URL",
    "DEFAULT_OSRM_MAX_POINTS",
    "OSRMBackend",
    "RoutingBackend",
]
