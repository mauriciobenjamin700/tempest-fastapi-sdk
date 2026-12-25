"""The streak state and the pure functions that move it.

Re-exported from :mod:`tempest_common.streak` (``tempest-common``). Every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.streak.state``, the module whose code
reads it.
"""

from tempest_common.streak import StreakState as StreakState
from tempest_common.streak import advance_streak as advance_streak
from tempest_common.streak import calendar_days_between as calendar_days_between
from tempest_common.streak import effective_streak as effective_streak
from tempest_common.streak import forgive_missed_days as forgive_missed_days
from tempest_common.streak import replay_streak as replay_streak

__all__: list[str] = [
    "StreakState",
    "advance_streak",
    "calendar_days_between",
    "effective_streak",
    "forgive_missed_days",
    "replay_streak",
]
