"""Typed stylesheets: CSS written in Python, checked by the type checker.

Re-exported from :mod:`tempestweb.ssr_kit.css.rules` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.css.rules``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.css.rules import SYSTEM_FONT_STACK as SYSTEM_FONT_STACK
from tempestweb.ssr_kit.css.rules import Layout as Layout
from tempestweb.ssr_kit.css.rules import Media as Media
from tempestweb.ssr_kit.css.rules import Rule as Rule
from tempestweb.ssr_kit.css.rules import StyleSheet as StyleSheet
from tempestweb.ssr_kit.css.rules import cls as cls

__all__: list[str] = [
    "SYSTEM_FONT_STACK",
    "Layout",
    "Media",
    "Rule",
    "StyleSheet",
    "cls",
]
