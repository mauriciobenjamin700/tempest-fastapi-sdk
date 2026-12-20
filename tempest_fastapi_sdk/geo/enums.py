"""Travel modes for geolocation distance and duration estimates.

Re-exported from :mod:`tempest_geo.enums` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.enums import TravelModeEnum as TravelModeEnum
from tempest_geo.enums import TripRoleEnum as TripRoleEnum

__all__: list[str] = [
    "TravelModeEnum",
    "TripRoleEnum",
]
