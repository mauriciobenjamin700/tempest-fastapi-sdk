"""Points of interest (POIs) via the Overpass API and the ``PlacesBackend`` seam.

Re-exported from :mod:`tempest_geo.places` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.places import (
    DEFAULT_OVERPASS_AMENITY_TYPES as DEFAULT_OVERPASS_AMENITY_TYPES,
)
from tempest_geo.places import (
    DEFAULT_OVERPASS_RETRY_STATUSES as DEFAULT_OVERPASS_RETRY_STATUSES,
)
from tempest_geo.places import DEFAULT_OVERPASS_URL as DEFAULT_OVERPASS_URL
from tempest_geo.places import BoundingBoxPlacesBackend as BoundingBoxPlacesBackend
from tempest_geo.places import OverpassPlacesBackend as OverpassPlacesBackend
from tempest_geo.places import PlacesBackend as PlacesBackend
from tempest_geo.places import PlaceSchema as PlaceSchema
from tempest_geo.places import parse_overpass_places as parse_overpass_places

__all__: list[str] = [
    "DEFAULT_OVERPASS_AMENITY_TYPES",
    "DEFAULT_OVERPASS_RETRY_STATUSES",
    "DEFAULT_OVERPASS_URL",
    "BoundingBoxPlacesBackend",
    "OverpassPlacesBackend",
    "PlaceSchema",
    "PlacesBackend",
    "parse_overpass_places",
]
