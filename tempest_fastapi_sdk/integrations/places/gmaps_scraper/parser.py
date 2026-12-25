"""Pure CSV parser and normalizers for ``gosom/google-maps-scraper`` exports.

Re-exported from :mod:`tempest_integrations.places.gmaps_scraper.parser`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.places.gmaps_scraper.parser import (
    BR_STATE_NAME_TO_UF as BR_STATE_NAME_TO_UF,
)
from tempest_integrations.places.gmaps_scraper.parser import (
    GMAPS_SCRAPER_SOURCE as GMAPS_SCRAPER_SOURCE,
)
from tempest_integrations.places.gmaps_scraper.parser import (
    parse_gmaps_csv as parse_gmaps_csv,
)

__all__: list[str] = [
    "BR_STATE_NAME_TO_UF",
    "GMAPS_SCRAPER_SOURCE",
    "parse_gmaps_csv",
]
