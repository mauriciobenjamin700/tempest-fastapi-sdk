"""Brazilian states (UF), regions and municipalities.

Re-exported from :mod:`tempest_common.br.locations` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.br.locations``, the module whose code
reads it.

The municipality dataset (``br_locations.json``) ships inside the
``tempest-common`` wheel.
"""

from tempest_common.br.locations import ChoiceBR as ChoiceBR
from tempest_common.br.locations import CityBR as CityBR
from tempest_common.br.locations import CityNameField as CityNameField
from tempest_common.br.locations import RegionEnum as RegionEnum
from tempest_common.br.locations import StateBR as StateBR
from tempest_common.br.locations import UFEnum as UFEnum
from tempest_common.br.locations import UFField as UFField
from tempest_common.br.locations import cities_by_uf as cities_by_uf
from tempest_common.br.locations import city_choices as city_choices
from tempest_common.br.locations import get_state as get_state
from tempest_common.br.locations import is_valid_city as is_valid_city
from tempest_common.br.locations import is_valid_uf as is_valid_uf
from tempest_common.br.locations import list_states as list_states
from tempest_common.br.locations import normalize_city as normalize_city
from tempest_common.br.locations import normalize_uf as normalize_uf
from tempest_common.br.locations import region_choices as region_choices
from tempest_common.br.locations import states_by_region as states_by_region
from tempest_common.br.locations import uf_choices as uf_choices

__all__: list[str] = [
    "ChoiceBR",
    "CityBR",
    "CityNameField",
    "RegionEnum",
    "StateBR",
    "UFEnum",
    "UFField",
    "cities_by_uf",
    "city_choices",
    "get_state",
    "is_valid_city",
    "is_valid_uf",
    "list_states",
    "normalize_city",
    "normalize_uf",
    "region_choices",
    "states_by_region",
    "uf_choices",
]
