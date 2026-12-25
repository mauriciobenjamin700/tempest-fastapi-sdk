"""The streak functions under the SDK's names (#1195)."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from itertools import permutations

import pytest

from tempest_fastapi_sdk.streak import (
    StreakState,
    advance_streak,
    calendar_days_between,
    effective_streak,
    forgive_missed_days,
    replay_streak,
)
from tempest_fastapi_sdk.utils import month_key

START: date = date(2026, 8, 3)


def _streak_of(days: int, last_day: date) -> StreakState:
    """A state in the middle of a streak."""
    return StreakState(current_days=days, longest_days=days, last_day=last_day)


@pytest.mark.parametrize("day", [START, START - timedelta(days=1)])
def test_a_repeated_or_late_day_changes_nothing(day: date) -> None:
    state = _streak_of(3, START)
    assert advance_streak(state, day, monthly_limit=2) == state


def test_a_forgiven_gap_keeps_the_streak_and_spends_the_month() -> None:
    day = START + timedelta(days=2)
    missed = calendar_days_between(START, day)
    state = advance_streak(_streak_of(3, START), day, missed, monthly_limit=1)
    assert state == StreakState(
        current_days=4, longest_days=4, last_day=day, forgiven_by_month={"2026-08": 1}
    )


def test_a_gap_over_the_limit_restarts_and_spends_nothing() -> None:
    day = START + timedelta(days=3)
    missed = calendar_days_between(START, day)
    state = advance_streak(_streak_of(3, START), day, missed, monthly_limit=1)
    assert state == StreakState(current_days=1, longest_days=3, last_day=day)


def test_forgiveness_is_charged_to_the_month_of_the_missed_day() -> None:
    missed = [date(2026, 8, 31), date(2026, 9, 1)]
    spent = forgive_missed_days({"2026-08": 1}, missed, monthly_limit=2)
    assert spent == {"2026-08": 2, "2026-09": 1}
    assert forgive_missed_days({"2026-08": 2}, missed, monthly_limit=2) is None


def test_replay_gives_the_same_state_in_any_order() -> None:
    active = [date(2026, 8, 30), date(2026, 8, 31), date(2026, 9, 2), date(2026, 9, 3)]
    missed = [date(2026, 9, 1)]
    states = [
        replay_streak([*order, order[0]], missed, monthly_limit=1)
        for order in permutations(active)
    ]
    assert states[0].current_days == 4
    assert states[0].forgiven_by_month == {"2026-09": 1}
    assert all(state == states[0] for state in states)


def test_the_number_to_show_drops_to_zero_without_spending() -> None:
    state = _streak_of(4, START)
    today = START + timedelta(days=3)
    missed = calendar_days_between(START, today)
    assert effective_streak(state, today, missed, monthly_limit=2) == 4
    assert effective_streak(state, today, missed, monthly_limit=1) == 0
    assert state.forgiven_by_month == {}


def test_the_other_format_becomes_the_counter_by_month() -> None:
    days = [date(2026, 8, 3), date(2026, 8, 17), date(2026, 9, 1)]
    state = StreakState(
        current_days=4,
        longest_days=9,
        last_day=date(2026, 9, 2),
        forgiven_by_month=Counter(month_key(day) for day in days),
    )
    row = state.model_dump(mode="json")
    assert row["forgiven_by_month"] == {"2026-08": 2, "2026-09": 1}
    assert StreakState.model_validate(row) == state
