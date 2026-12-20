"""Brazil-specific geolocation helpers built on the SDK's BR datasets.

Re-exported from :mod:`tempest_geo.br` since 1.3.5 (#1104): the framework-
free geolocation core lives in ``tempest-geo``, and every name here is the
same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.br import CEP_PATTERN as CEP_PATTERN
from tempest_geo.br import UF_CENTROIDS as UF_CENTROIDS
from tempest_geo.br import cep_to_coordinate as cep_to_coordinate
from tempest_geo.br import extract_cep as extract_cep
from tempest_geo.br import resolve_br_coordinate as resolve_br_coordinate
from tempest_geo.br import uf_centroid as uf_centroid

__all__: list[str] = [
    "CEP_PATTERN",
    "UF_CENTROIDS",
    "cep_to_coordinate",
    "extract_cep",
    "resolve_br_coordinate",
    "uf_centroid",
]
