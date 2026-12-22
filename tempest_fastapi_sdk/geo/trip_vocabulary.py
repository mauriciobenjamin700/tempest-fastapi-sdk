"""Brazilian Portuguese vocabulary for :func:`parse_trip_intent`.

Re-exported from :mod:`tempest_geo.trip_vocabulary` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.trip_vocabulary import DAY_AFTER_TOMORROW as DAY_AFTER_TOMORROW
from tempest_geo.trip_vocabulary import DAY_WORD as DAY_WORD
from tempest_geo.trip_vocabulary import DESTINATION_MARKERS as DESTINATION_MARKERS
from tempest_geo.trip_vocabulary import (
    DESTINATION_VERB_LINKERS as DESTINATION_VERB_LINKERS,
)
from tempest_geo.trip_vocabulary import DESTINATION_VERBS as DESTINATION_VERBS
from tempest_geo.trip_vocabulary import FALLBACK_STOPWORDS as FALLBACK_STOPWORDS
from tempest_geo.trip_vocabulary import MONTH_LOOKAHEAD as MONTH_LOOKAHEAD
from tempest_geo.trip_vocabulary import MONTHS as MONTHS
from tempest_geo.trip_vocabulary import NEXT_WEEK_PREFIXES as NEXT_WEEK_PREFIXES
from tempest_geo.trip_vocabulary import NEXT_WEEK_SUFFIX as NEXT_WEEK_SUFFIX
from tempest_geo.trip_vocabulary import NOW_PHRASES as NOW_PHRASES
from tempest_geo.trip_vocabulary import NUMERIC_DATE as NUMERIC_DATE
from tempest_geo.trip_vocabulary import ORIGIN_MARKERS as ORIGIN_MARKERS
from tempest_geo.trip_vocabulary import ORIGIN_VERB_LINKERS as ORIGIN_VERB_LINKERS
from tempest_geo.trip_vocabulary import ORIGIN_VERBS as ORIGIN_VERBS
from tempest_geo.trip_vocabulary import PERIOD_LINKERS as PERIOD_LINKERS
from tempest_geo.trip_vocabulary import PERIODS as PERIODS
from tempest_geo.trip_vocabulary import ROMAN_ORDINALS as ROMAN_ORDINALS
from tempest_geo.trip_vocabulary import STATE_QUALIFIERS as STATE_QUALIFIERS
from tempest_geo.trip_vocabulary import TODAY_WORDS as TODAY_WORDS
from tempest_geo.trip_vocabulary import TOMORROW_WORD as TOMORROW_WORD
from tempest_geo.trip_vocabulary import (
    TRIP_FUZZY_CACHE_MAX_ENTRIES as TRIP_FUZZY_CACHE_MAX_ENTRIES,
)
from tempest_geo.trip_vocabulary import (
    TRIP_FUZZY_CACHE_MAX_PHRASE_CHARS as TRIP_FUZZY_CACHE_MAX_PHRASE_CHARS,
)
from tempest_geo.trip_vocabulary import (
    TRIP_FUZZY_CANDIDATE_CUTOFF as TRIP_FUZZY_CANDIDATE_CUTOFF,
)
from tempest_geo.trip_vocabulary import TRIP_FUZZY_CUTOFF as TRIP_FUZZY_CUTOFF
from tempest_geo.trip_vocabulary import TRIP_FUZZY_MIN_CHARS as TRIP_FUZZY_MIN_CHARS
from tempest_geo.trip_vocabulary import TRIP_MAX_FUZZY_LOOKUPS as TRIP_MAX_FUZZY_LOOKUPS
from tempest_geo.trip_vocabulary import TRIP_SEPARATOR as TRIP_SEPARATOR
from tempest_geo.trip_vocabulary import (
    UNRECOGNIZED_CITY_IGNORED_WORDS as UNRECOGNIZED_CITY_IGNORED_WORDS,
)
from tempest_geo.trip_vocabulary import VOCALIZED_L as VOCALIZED_L
from tempest_geo.trip_vocabulary import WEEKDAYS as WEEKDAYS

__all__: list[str] = [
    "DAY_AFTER_TOMORROW",
    "DAY_WORD",
    "DESTINATION_MARKERS",
    "DESTINATION_VERBS",
    "DESTINATION_VERB_LINKERS",
    "FALLBACK_STOPWORDS",
    "MONTHS",
    "MONTH_LOOKAHEAD",
    "NEXT_WEEK_PREFIXES",
    "NEXT_WEEK_SUFFIX",
    "NOW_PHRASES",
    "NUMERIC_DATE",
    "ORIGIN_MARKERS",
    "ORIGIN_VERBS",
    "ORIGIN_VERB_LINKERS",
    "PERIODS",
    "PERIOD_LINKERS",
    "ROMAN_ORDINALS",
    "STATE_QUALIFIERS",
    "TODAY_WORDS",
    "TOMORROW_WORD",
    "TRIP_FUZZY_CACHE_MAX_ENTRIES",
    "TRIP_FUZZY_CACHE_MAX_PHRASE_CHARS",
    "TRIP_FUZZY_CANDIDATE_CUTOFF",
    "TRIP_FUZZY_CUTOFF",
    "TRIP_FUZZY_MIN_CHARS",
    "TRIP_MAX_FUZZY_LOOKUPS",
    "TRIP_SEPARATOR",
    "UNRECOGNIZED_CITY_IGNORED_WORDS",
    "VOCALIZED_L",
    "WEEKDAYS",
]
