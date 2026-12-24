"""The words the slide parsers read and the renderers print.

Re-exported from :mod:`tempest_common.slides.vocabulary` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.slides.vocabulary``, the
module whose code reads it.
"""

from tempest_common.slides.vocabulary import (
    DEFAULT_ANSWER_KEY_VOCABULARY as DEFAULT_ANSWER_KEY_VOCABULARY,
)
from tempest_common.slides.vocabulary import (
    DEFAULT_SENTENCE_VERBS as DEFAULT_SENTENCE_VERBS,
)
from tempest_common.slides.vocabulary import (
    DEFAULT_SLIDE_VOCABULARY as DEFAULT_SLIDE_VOCABULARY,
)
from tempest_common.slides.vocabulary import AnswerKeyVocabulary as AnswerKeyVocabulary
from tempest_common.slides.vocabulary import SlideVocabulary as SlideVocabulary

__all__: list[str] = [
    "DEFAULT_ANSWER_KEY_VOCABULARY",
    "DEFAULT_SENTENCE_VERBS",
    "DEFAULT_SLIDE_VOCABULARY",
    "AnswerKeyVocabulary",
    "SlideVocabulary",
]
