"""Streaks of consecutive days, with monthly forgiveness, as pure functions.

Nothing here reads the clock or the database: you keep the
:class:`StreakState` and say which days were missed.
"""

from tempest_fastapi_sdk.streak.state import StreakState as StreakState
from tempest_fastapi_sdk.streak.state import advance_streak as advance_streak
from tempest_fastapi_sdk.streak.state import (
    calendar_days_between as calendar_days_between,
)
from tempest_fastapi_sdk.streak.state import effective_streak as effective_streak
from tempest_fastapi_sdk.streak.state import (
    forgive_missed_days as forgive_missed_days,
)
from tempest_fastapi_sdk.streak.state import replay_streak as replay_streak

__all__: list[str] = [
    "StreakState",
    "advance_streak",
    "calendar_days_between",
    "effective_streak",
    "forgive_missed_days",
    "replay_streak",
]
