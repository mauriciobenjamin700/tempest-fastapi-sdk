"""HTML output of slide decks and answer keys.

Re-exported from :mod:`tempest_common.slides.html_renderer` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.html_renderer``, the
module whose code reads it.
"""

from tempest_common.slides.html_renderer import HTML_TAG_RE as HTML_TAG_RE
from tempest_common.slides.html_renderer import TEMPLATE_DIR as TEMPLATE_DIR
from tempest_common.slides.html_renderer import strip_tags as strip_tags
from tempest_common.slides.html_renderer import (
    write_answer_key_html as write_answer_key_html,
)
from tempest_common.slides.html_renderer import write_slides_html as write_slides_html

__all__: list[str] = [
    "HTML_TAG_RE",
    "TEMPLATE_DIR",
    "strip_tags",
    "write_answer_key_html",
    "write_slides_html",
]
