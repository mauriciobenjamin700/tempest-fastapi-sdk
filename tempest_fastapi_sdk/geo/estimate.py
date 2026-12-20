"""Offline travel estimate — Haversine + circuity factor + average speed.

Re-exported from :mod:`tempest_geo.estimate` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.estimate import DEFAULT_CAR_SPEED_KMH as DEFAULT_CAR_SPEED_KMH
from tempest_geo.estimate import DEFAULT_CIRCUITY_FACTOR as DEFAULT_CIRCUITY_FACTOR
from tempest_geo.estimate import (
    DEFAULT_MODE_DURATION_FACTORS as DEFAULT_MODE_DURATION_FACTORS,
)
from tempest_geo.estimate import duration_factor as duration_factor
from tempest_geo.estimate import estimate_route_through as estimate_route_through
from tempest_geo.estimate import estimate_travel as estimate_travel
