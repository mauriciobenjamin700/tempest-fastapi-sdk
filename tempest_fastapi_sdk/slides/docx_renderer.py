"""DOCX output of slide decks and answer keys.

Re-exported from :mod:`tempest_common.slides.docx_renderer` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.docx_renderer``, the
module whose code reads it.
"""

from tempest_common.slides.docx_renderer import ACCENT_COLOR as ACCENT_COLOR
from tempest_common.slides.docx_renderer import (
    ANSWER_KEY_TITLE_COLOR as ANSWER_KEY_TITLE_COLOR,
)
from tempest_common.slides.docx_renderer import BLANK_NOTE_LINES as BLANK_NOTE_LINES
from tempest_common.slides.docx_renderer import MUTED_COLOR as MUTED_COLOR
from tempest_common.slides.docx_renderer import NOTES_COLOR as NOTES_COLOR
from tempest_common.slides.docx_renderer import QUESTION_COLOR as QUESTION_COLOR
from tempest_common.slides.docx_renderer import TITLE_COLOR as TITLE_COLOR
from tempest_common.slides.docx_renderer import (
    write_answer_key_docx as write_answer_key_docx,
)
from tempest_common.slides.docx_renderer import write_slides_docx as write_slides_docx

__all__: list[str] = [
    "ACCENT_COLOR",
    "ANSWER_KEY_TITLE_COLOR",
    "BLANK_NOTE_LINES",
    "MUTED_COLOR",
    "NOTES_COLOR",
    "QUESTION_COLOR",
    "TITLE_COLOR",
    "write_answer_key_docx",
    "write_slides_docx",
]
