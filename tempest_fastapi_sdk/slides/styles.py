"""Stylesheets of the Markdown PDF renderer.

Re-exported from :mod:`tempest_common.slides.styles` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.styles``, the
module whose code reads it.
"""

from tempest_common.slides.styles import ABNT_MARKDOWN_CSS as ABNT_MARKDOWN_CSS
from tempest_common.slides.styles import DEFAULT_MARKDOWN_CSS as DEFAULT_MARKDOWN_CSS

__all__: list[str] = [
    "ABNT_MARKDOWN_CSS",
    "DEFAULT_MARKDOWN_CSS",
]
