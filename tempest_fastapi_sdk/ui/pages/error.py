"""ErrorPage: the screen an HTML route answers when a request fails.

Re-exported from :mod:`tempestweb.ssr_kit.pages.error` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.pages.error``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.pages.error import ErrorPage as ErrorPage

__all__: list[str] = [
    "ErrorPage",
]
