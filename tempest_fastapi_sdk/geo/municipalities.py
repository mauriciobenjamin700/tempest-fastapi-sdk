"""Brazilian municipalities: lookup by code or name, and found in free text.

Re-exported from :mod:`tempest_geo.municipalities` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.municipalities import BR_CITY_NICKNAMES as BR_CITY_NICKNAMES
from tempest_geo.municipalities import BRASILIA_IBGE_CODE as BRASILIA_IBGE_CODE
from tempest_geo.municipalities import FUZZY_EDGE_STOPWORDS as FUZZY_EDGE_STOPWORDS
from tempest_geo.municipalities import LOCATIVE_CUES as LOCATIVE_CUES
from tempest_geo.municipalities import MAX_NAME_TOKENS as MAX_NAME_TOKENS
from tempest_geo.municipalities import STATE_SEPARATORS as STATE_SEPARATORS
from tempest_geo.municipalities import (
    UNCUED_SINGLE_WORD_FACTOR as UNCUED_SINGLE_WORD_FACTOR,
)
from tempest_geo.municipalities import Municipality as Municipality
from tempest_geo.municipalities import MunicipalityMatch as MunicipalityMatch
from tempest_geo.municipalities import br_municipalities as br_municipalities
from tempest_geo.municipalities import (
    find_municipalities_in_text as find_municipalities_in_text,
)
from tempest_geo.municipalities import (
    municipality_by_ibge_code as municipality_by_ibge_code,
)
from tempest_geo.municipalities import municipality_by_name as municipality_by_name
from tempest_geo.municipalities import search_municipalities as search_municipalities

__all__: list[str] = [
    "BRASILIA_IBGE_CODE",
    "BR_CITY_NICKNAMES",
    "FUZZY_EDGE_STOPWORDS",
    "LOCATIVE_CUES",
    "MAX_NAME_TOKENS",
    "STATE_SEPARATORS",
    "UNCUED_SINGLE_WORD_FACTOR",
    "Municipality",
    "MunicipalityMatch",
    "br_municipalities",
    "find_municipalities_in_text",
    "municipality_by_ibge_code",
    "municipality_by_name",
    "search_municipalities",
]
