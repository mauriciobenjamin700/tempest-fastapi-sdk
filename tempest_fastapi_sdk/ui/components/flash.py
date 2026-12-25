"""FlashMessages: the one-shot notices a redirect carries to the next screen.

Re-exported from :mod:`tempestweb.ssr_kit.components.flash` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.components.flash``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.components.flash import FlashMessage as FlashMessage
from tempestweb.ssr_kit.components.flash import FlashMessages as FlashMessages

__all__: list[str] = [
    "FlashMessage",
    "FlashMessages",
]
