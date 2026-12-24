"""Plain text to slide decks and answer keys.

Re-exported from :mod:`tempest_common.slides.parser` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.parser``, the
module whose code reads it.
"""

from tempest_common.slides.parser import BULLET_MARKERS as BULLET_MARKERS
from tempest_common.slides.parser import (
    DEFAULT_MAX_SOURCE_CHARS as DEFAULT_MAX_SOURCE_CHARS,
)
from tempest_common.slides.parser import (
    MAX_ANSWER_KEY_SECTION_TITLE_LENGTH as MAX_ANSWER_KEY_SECTION_TITLE_LENGTH,
)
from tempest_common.slides.parser import (
    MAX_BULLET_HEAD_LENGTH as MAX_BULLET_HEAD_LENGTH,
)
from tempest_common.slides.parser import MAX_BULLET_HEAD_WORDS as MAX_BULLET_HEAD_WORDS
from tempest_common.slides.parser import MAX_BULLETS_PER_SLIDE as MAX_BULLETS_PER_SLIDE
from tempest_common.slides.parser import (
    MAX_CHARS_PER_CONTENT_SLIDE as MAX_CHARS_PER_CONTENT_SLIDE,
)
from tempest_common.slides.parser import (
    MAX_SECTION_TITLE_LENGTH as MAX_SECTION_TITLE_LENGTH,
)
from tempest_common.slides.parser import (
    MIN_ANSWER_KEY_SECTION_TITLE_LENGTH as MIN_ANSWER_KEY_SECTION_TITLE_LENGTH,
)
from tempest_common.slides.parser import (
    MIN_BULLET_TAIL_LENGTH as MIN_BULLET_TAIL_LENGTH,
)
from tempest_common.slides.parser import (
    MIN_SECTION_TITLE_LENGTH as MIN_SECTION_TITLE_LENGTH,
)
from tempest_common.slides.parser import parse_answer_key as parse_answer_key
from tempest_common.slides.parser import parse_slides as parse_slides

__all__: list[str] = [
    "BULLET_MARKERS",
    "DEFAULT_MAX_SOURCE_CHARS",
    "MAX_ANSWER_KEY_SECTION_TITLE_LENGTH",
    "MAX_BULLETS_PER_SLIDE",
    "MAX_BULLET_HEAD_LENGTH",
    "MAX_BULLET_HEAD_WORDS",
    "MAX_CHARS_PER_CONTENT_SLIDE",
    "MAX_SECTION_TITLE_LENGTH",
    "MIN_ANSWER_KEY_SECTION_TITLE_LENGTH",
    "MIN_BULLET_TAIL_LENGTH",
    "MIN_SECTION_TITLE_LENGTH",
    "parse_answer_key",
    "parse_slides",
]
