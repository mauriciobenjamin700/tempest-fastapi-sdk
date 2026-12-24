"""PPTX output of slide decks.

Re-exported from :mod:`tempest_common.slides.pptx_renderer` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.pptx_renderer``, the
module whose code reads it.
"""

from tempest_common.slides.pptx_renderer import BLANK_LAYOUT_INDEX as BLANK_LAYOUT_INDEX
from tempest_common.slides.pptx_renderer import FONT_NAME as FONT_NAME
from tempest_common.slides.pptx_renderer import MARGIN_INCHES as MARGIN_INCHES
from tempest_common.slides.pptx_renderer import PPTX_PALETTES as PPTX_PALETTES
from tempest_common.slides.pptx_renderer import (
    SLIDE_HEIGHT_INCHES as SLIDE_HEIGHT_INCHES,
)
from tempest_common.slides.pptx_renderer import SLIDE_WIDTH_INCHES as SLIDE_WIDTH_INCHES
from tempest_common.slides.pptx_renderer import PptxPalette as PptxPalette
from tempest_common.slides.pptx_renderer import write_slides_pptx as write_slides_pptx

__all__: list[str] = [
    "BLANK_LAYOUT_INDEX",
    "FONT_NAME",
    "MARGIN_INCHES",
    "PPTX_PALETTES",
    "SLIDE_HEIGHT_INCHES",
    "SLIDE_WIDTH_INCHES",
    "PptxPalette",
    "write_slides_pptx",
]
