"""CSS class names used by the bundled components.

Re-exported from :mod:`tempestweb.ssr_kit.components.classes` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.components.classes``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.components.classes import DEFAULT_CLASSES as DEFAULT_CLASSES
from tempestweb.ssr_kit.components.classes import ComponentClasses as ComponentClasses

__all__: list[str] = [
    "DEFAULT_CLASSES",
    "ComponentClasses",
]
