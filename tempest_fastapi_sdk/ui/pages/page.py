"""Typed page base for server-side rendering.

Re-exported from :mod:`tempestweb.ssr_kit.pages.page` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.pages.page``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.pages.page import Page as Page

__all__: list[str] = [
    "Page",
]
