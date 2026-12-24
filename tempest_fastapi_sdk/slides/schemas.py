"""Schemas of slide decks and answer keys.

Re-exported from :mod:`tempest_common.slides.schemas` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.schemas``, the
module whose code reads it.
"""

from tempest_common.slides.schemas import AnswerKey as AnswerKey
from tempest_common.slides.schemas import AnswerKeyItem as AnswerKeyItem
from tempest_common.slides.schemas import AnswerKeySection as AnswerKeySection
from tempest_common.slides.schemas import Slide as Slide
from tempest_common.slides.schemas import SlideBullet as SlideBullet
from tempest_common.slides.schemas import SlideDeck as SlideDeck
from tempest_common.slides.schemas import SlideKindEnum as SlideKindEnum
from tempest_common.slides.schemas import SlideThemeEnum as SlideThemeEnum

__all__: list[str] = [
    "AnswerKey",
    "AnswerKeyItem",
    "AnswerKeySection",
    "Slide",
    "SlideBullet",
    "SlideDeck",
    "SlideKindEnum",
    "SlideThemeEnum",
]
