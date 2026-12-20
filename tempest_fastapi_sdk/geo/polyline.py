"""Encoded polyline codec — the Google/OSRM algorithm, pure Python.

Re-exported from :mod:`tempest_geo.polyline` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.polyline import decode_polyline as decode_polyline
from tempest_geo.polyline import encode_polyline as encode_polyline

__all__: list[str] = [
    "decode_polyline",
    "encode_polyline",
]
