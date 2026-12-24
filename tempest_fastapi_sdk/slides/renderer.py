"""The slide-deck and answer-key renderers.

Re-exported from :mod:`tempest_common.slides.renderer` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.renderer``, the
module whose code reads it.
"""

from tempest_common.slides.renderer import AnswerKeyRenderer as AnswerKeyRenderer
from tempest_common.slides.renderer import SlideRenderer as SlideRenderer

__all__: list[str] = [
    "AnswerKeyRenderer",
    "SlideRenderer",
]
