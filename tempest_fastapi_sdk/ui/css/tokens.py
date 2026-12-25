"""Design tokens emitted as CSS custom properties.

Re-exported from :mod:`tempestweb.ssr_kit.css.tokens` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.css.tokens``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.css.tokens import ThemeTokens as ThemeTokens

__all__: list[str] = [
    "ThemeTokens",
]
