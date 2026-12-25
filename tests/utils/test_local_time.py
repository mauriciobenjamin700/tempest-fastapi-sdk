"""Dates on the local clock, by their SDK name, against the criteria of #1201."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tempest_fastapi_sdk.exceptions import ValidationValueError
from tempest_fastapi_sdk.utils import (
    UFEnum,
    format_local_date,
    format_local_datetime,
    format_local_time,
    iso_week_key,
    local_date,
    local_day_end,
    local_day_start,
    month_key,
    timezone_for_uf,
    to_local,
    to_utc,
)

SAO_PAULO: str = "America/Sao_Paulo"
"""The zone of the examples."""

NEAR_MIDNIGHT: datetime = datetime(2026, 8, 23, 2, 30, tzinfo=UTC)
"""23:30 of the 22nd in São Paulo, already the 23rd in UTC."""


class TestNaiveIsUtc:
    """A naive value is read the way ``to_utc`` reads it."""

    def test_a_naive_value_gives_the_same_as_the_utc_one(self) -> None:
        naive = NEAR_MIDNIGHT.replace(tzinfo=None)

        assert to_local(naive, SAO_PAULO) == to_local(to_utc(naive), SAO_PAULO)
        assert format_local_datetime(naive, SAO_PAULO) == "22/08/2026 23:30"


class TestNearMidnight:
    """The local day differs from the UTC day, which is the bug this avoids."""

    def test_the_local_day_is_not_the_utc_day(self) -> None:
        assert NEAR_MIDNIGHT.date() == date(2026, 8, 23)
        assert local_date(NEAR_MIDNIGHT, SAO_PAULO) == date(2026, 8, 22)

    @pytest.mark.parametrize(
        ("uf", "expected"),
        [
            ("SP", "22/08/2026 23:30"),
            ("MT", "22/08/2026 22:30"),
            ("AC", "22/08/2026 21:30"),
        ],
    )
    def test_each_state_reads_its_own_clock(self, uf: str, expected: str) -> None:
        zone = timezone_for_uf(uf)

        assert format_local_datetime(NEAR_MIDNIGHT, zone) == expected
        assert format_local_date(NEAR_MIDNIGHT, zone) == expected[:10]
        assert format_local_time(NEAR_MIDNIGHT, zone) == expected[11:]

    def test_the_day_limits_are_utc_and_the_end_is_exclusive(self) -> None:
        day = date(2026, 8, 22)
        start = local_day_start(day, SAO_PAULO)
        end = local_day_end(day, SAO_PAULO)

        assert start == datetime(2026, 8, 22, 3, tzinfo=UTC)
        assert start <= NEAR_MIDNIGHT < end
        assert end == local_day_start(day + timedelta(days=1), SAO_PAULO)

    @pytest.mark.parametrize(
        ("day", "hours"),
        [(date(2018, 11, 4), 23), (date(2018, 2, 17), 25), (date(2026, 8, 22), 24)],
    )
    def test_a_daylight_saving_change_does_not_break_the_limits(
        self, day: date, hours: int
    ) -> None:
        length = local_day_end(day, SAO_PAULO) - local_day_start(day, SAO_PAULO)

        assert length == timedelta(hours=hours)

    def test_the_month_and_week_keys_take_the_local_day(self) -> None:
        paid_at = datetime(2026, 9, 1, 1, tzinfo=UTC)

        assert month_key(local_date(paid_at, SAO_PAULO)) == "2026-08"
        assert iso_week_key(date(2027, 1, 1)) == "2026-W53"
        with pytest.raises(TypeError, match="local_date"):
            month_key(paid_at)


class TestTimezoneOfEachState:
    """Every unit has a zone, and an unknown one is refused."""

    def test_the_27_units_have_a_brazilian_zone(self) -> None:
        zones = {uf: timezone_for_uf(uf) for uf in UFEnum}

        assert len(zones) == 27
        assert {type(zone) for zone in zones.values()} == {ZoneInfo}
        assert {
            to_local(NEAR_MIDNIGHT, zone).utcoffset() for zone in zones.values()
        } == {timedelta(hours=-3), timedelta(hours=-4), timedelta(hours=-5)}

    def test_a_state_with_two_zones_answers_the_capital(self) -> None:
        """What the recipe's table says of ``AM``, ``PA`` and ``PE``."""
        assert [timezone_for_uf(uf).key for uf in ("AM", "PA", "PE")] == [
            "America/Manaus",
            "America/Belem",
            "America/Recife",
        ]

    @pytest.mark.parametrize("uf", ["XX", "", "Mato Grosso"])
    def test_an_unknown_unit_raises(self, uf: str) -> None:
        with pytest.raises(ValidationValueError) as excinfo:
            timezone_for_uf(uf)

        assert excinfo.value.code == "INVALID_UF"

    def test_an_unknown_zone_raises(self) -> None:
        with pytest.raises(ValidationValueError) as excinfo:
            to_local(NEAR_MIDNIGHT, "Brasilia")

        assert excinfo.value.code == "INVALID_TIMEZONE"


def test_it_works_without_a_time_zone_database_in_the_system() -> None:
    """``PYTHONTZPATH=""`` hides the system database, as in a minimal image."""
    code = (
        "import zoneinfo\n"
        "from datetime import UTC, datetime\n"
        "from tempest_fastapi_sdk.utils import format_local_datetime, timezone_for_uf\n"
        "assert zoneinfo.TZPATH == (), zoneinfo.TZPATH\n"
        "at = datetime(2026, 8, 23, 2, 30, tzinfo=UTC)\n"
        "print(format_local_datetime(at, timezone_for_uf('AC')))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={"PYTHONTZPATH": "", "PATH": ""},
    )

    assert completed.stdout == "22/08/2026 21:30\n"
