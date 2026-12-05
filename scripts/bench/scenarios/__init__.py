"""Every HTTP scenario, collected from the area modules.

To add an area: write ``scripts/bench/scenarios/<area>.py`` with a
``SCENARIOS: list[Scenario]`` and import it below.
"""

from __future__ import annotations

from scripts.bench.scenario import Scenario
from scripts.bench.scenarios import auth, db, http_base, realtime

ALL_SCENARIOS: list[Scenario] = [
    *http_base.SCENARIOS,
    *auth.SCENARIOS,
    *db.SCENARIOS,
    *realtime.SCENARIOS,
]
"""In report order."""

__all__: list[str] = ["ALL_SCENARIOS"]
