"""Fee and split arithmetic in integer cents.

Re-exported from :mod:`tempest_common.money.fees` and
:mod:`tempest_common.money.allocation` (``tempest-common``). Every name below is
the object defined there, not a copy. A test that monkeypatches a module global
patches the module whose code reads it.
"""

from tempest_common.money.allocation import allocate_cents as allocate_cents
from tempest_common.money.fees import BASIS_POINTS_PER_UNIT as BASIS_POINTS_PER_UNIT
from tempest_common.money.fees import OPENPIX_FEE_TIERS as OPENPIX_FEE_TIERS
from tempest_common.money.fees import NetSplit as NetSplit
from tempest_common.money.fees import OpenPixFeeTiers as OpenPixFeeTiers
from tempest_common.money.fees import openpix_fee_cents as openpix_fee_cents
from tempest_common.money.fees import split_net as split_net

__all__: list[str] = [
    "BASIS_POINTS_PER_UNIT",
    "OPENPIX_FEE_TIERS",
    "NetSplit",
    "OpenPixFeeTiers",
    "allocate_cents",
    "openpix_fee_cents",
    "split_net",
]
