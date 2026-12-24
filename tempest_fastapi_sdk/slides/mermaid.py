"""Mermaid blocks drawn as inline SVG by headless Chromium.

Re-exported from :mod:`tempest_common.slides.mermaid` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.mermaid``, the
module whose code reads it.
"""

from tempest_common.slides.mermaid import (
    DEFAULT_MERMAID_TIMEOUT as DEFAULT_MERMAID_TIMEOUT,
)
from tempest_common.slides.mermaid import MERMAID_BLOCK_RE as MERMAID_BLOCK_RE
from tempest_common.slides.mermaid import MERMAID_JS_URL as MERMAID_JS_URL
from tempest_common.slides.mermaid import PAGE_WIDTH_PX as PAGE_WIDTH_PX
from tempest_common.slides.mermaid import fit_svg_to_page as fit_svg_to_page
from tempest_common.slides.mermaid import mermaid_error_html as mermaid_error_html
from tempest_common.slides.mermaid import render_mermaid_blocks as render_mermaid_blocks

__all__: list[str] = [
    "DEFAULT_MERMAID_TIMEOUT",
    "MERMAID_BLOCK_RE",
    "MERMAID_JS_URL",
    "PAGE_WIDTH_PX",
    "fit_svg_to_page",
    "mermaid_error_html",
    "render_mermaid_blocks",
]
