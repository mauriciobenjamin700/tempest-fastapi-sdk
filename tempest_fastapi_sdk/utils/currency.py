"""Brazilian money: printed amounts, exact decimals and cents divided by weight.

Re-exported from :mod:`tempest_common.money.currency` and
:mod:`tempest_common.money.allocation` (``tempest-common``). Every name below is
the object defined there, not a copy. A test that monkeypatches a module global
patches the module whose code reads it.
"""

from tempest_common.money.allocation import allocate_cents as allocate_cents
from tempest_common.money.currency import CENT as CENT
from tempest_common.money.currency import HUNDRED as HUNDRED
from tempest_common.money.currency import format_currency_br as format_currency_br
from tempest_common.money.currency import format_percent_br as format_percent_br
from tempest_common.money.currency import format_quantity_br as format_quantity_br
from tempest_common.money.currency import parse_currency_br as parse_currency_br
from tempest_common.money.currency import quantize_money as quantize_money

__all__: list[str] = [
    "CENT",
    "HUNDRED",
    "allocate_cents",
    "format_currency_br",
    "format_percent_br",
    "format_quantity_br",
    "parse_currency_br",
    "quantize_money",
]
