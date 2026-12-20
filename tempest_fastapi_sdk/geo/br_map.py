"""A map of Brazil by state, drawn offline as SVG.

Re-exported from :mod:`tempest_geo.br_map` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.br_map import BR_MAP_LEVELS as BR_MAP_LEVELS
from tempest_geo.br_map import BR_MAP_MAX_RADIUS as BR_MAP_MAX_RADIUS
from tempest_geo.br_map import BR_MAP_MIN_RADIUS as BR_MAP_MIN_RADIUS
from tempest_geo.br_map import BR_MAP_PADDING as BR_MAP_PADDING
from tempest_geo.br_map import BR_MAP_WIDTH as BR_MAP_WIDTH
from tempest_geo.br_map import BRMapLegendEntry as BRMapLegendEntry
from tempest_geo.br_map import BRMapPoint as BRMapPoint
from tempest_geo.br_map import br_map_height as br_map_height
from tempest_geo.br_map import br_map_legend as br_map_legend
from tempest_geo.br_map import br_state_outlines as br_state_outlines
from tempest_geo.br_map import project_br as project_br
from tempest_geo.br_map import render_br_map_svg as render_br_map_svg
from tempest_geo.br_map import uf_at as uf_at

__all__: list[str] = [
    "BR_MAP_LEVELS",
    "BR_MAP_MAX_RADIUS",
    "BR_MAP_MIN_RADIUS",
    "BR_MAP_PADDING",
    "BR_MAP_WIDTH",
    "BRMapLegendEntry",
    "BRMapPoint",
    "br_map_height",
    "br_map_legend",
    "br_state_outlines",
    "project_br",
    "render_br_map_svg",
    "uf_at",
]
