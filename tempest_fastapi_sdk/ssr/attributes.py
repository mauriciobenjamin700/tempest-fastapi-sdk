"""Typed builders for the open HTML attribute maps used on SSR widgets.

Re-exported from :mod:`tempestweb.ssr_kit.attributes` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.attributes``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.attributes import CONFIRM_ATTRIBUTE as CONFIRM_ATTRIBUTE
from tempestweb.ssr_kit.attributes import aria as aria
from tempestweb.ssr_kit.attributes import confirm as confirm
from tempestweb.ssr_kit.attributes import data as data
from tempestweb.ssr_kit.attributes import htmx as htmx

__all__: list[str] = [
    "CONFIRM_ATTRIBUTE",
    "aria",
    "confirm",
    "data",
    "htmx",
]
