"""Markdown output of slide decks and answer keys.

Re-exported from :mod:`tempest_common.slides.markdown_renderer` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.markdown_renderer``, the
module whose code reads it.
"""

from tempest_common.slides.markdown_renderer import SLIDE_SEPARATOR as SLIDE_SEPARATOR
from tempest_common.slides.markdown_renderer import (
    write_answer_key_markdown as write_answer_key_markdown,
)
from tempest_common.slides.markdown_renderer import (
    write_slides_markdown as write_slides_markdown,
)

__all__: list[str] = [
    "SLIDE_SEPARATOR",
    "write_answer_key_markdown",
    "write_slides_markdown",
]
