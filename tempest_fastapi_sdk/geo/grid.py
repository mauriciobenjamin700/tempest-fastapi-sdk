"""Pure-Python spatial grid tiling over WGS84 coordinates (zero dependencies).

Re-exported from :mod:`tempest_geo.grid` since 1.3.5 (#1104): the framework-
free geolocation core lives in ``tempest-geo``, and every name here is the
same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.grid import DEFAULT_GRID_DECIMAL_PLACES as DEFAULT_GRID_DECIMAL_PLACES
from tempest_geo.grid import cell_for as cell_for
from tempest_geo.grid import generate_grid as generate_grid
from tempest_geo.grid import neighbor_cells as neighbor_cells
from tempest_geo.grid import round_to_grid as round_to_grid

__all__: list[str] = [
    "DEFAULT_GRID_DECIMAL_PLACES",
    "cell_for",
    "generate_grid",
    "neighbor_cells",
    "round_to_grid",
]
