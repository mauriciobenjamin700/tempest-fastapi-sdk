"""Great-circle distance — pure math, no dependencies, no network.

Re-exported from :mod:`tempest_geo.distance` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.distance import EARTH_RADIUS_KM as EARTH_RADIUS_KM
from tempest_geo.distance import haversine_km as haversine_km
