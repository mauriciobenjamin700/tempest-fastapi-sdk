"""Every non-HTTP suite, collected from the area modules.

To add an area: write ``scripts/bench/suites/<area>.py`` with a
``SUITES: list[Suite]`` and import it below.
"""

from __future__ import annotations

from scripts.bench.scenario import Suite
from scripts.bench.suites import auth, realtime

ALL_SUITES: list[Suite] = [*auth.SUITES, *realtime.SUITES]
"""In report order."""

__all__: list[str] = ["ALL_SUITES"]
