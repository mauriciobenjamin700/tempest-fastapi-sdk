"""Ranking measured models: composite cost score and Pareto frontier.

Re-exported from :mod:`tempest_modelops.ranking` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.ranking``, the module whose code reads
it.
"""

from tempest_modelops.ranking import DEFAULT_COST_WEIGHTS as DEFAULT_COST_WEIGHTS
from tempest_modelops.ranking import composite_scores as composite_scores
from tempest_modelops.ranking import pareto_points as pareto_points
from tempest_modelops.ranking import rank as rank
from tempest_modelops.schemas import BenchmarkProfile as BenchmarkProfile
from tempest_modelops.schemas import BenchmarkReport as BenchmarkReport
from tempest_modelops.schemas import ParetoPoint as ParetoPoint
from tempest_modelops.schemas import StaticModelMetrics as StaticModelMetrics

__all__: list[str] = [
    "DEFAULT_COST_WEIGHTS",
    "composite_scores",
    "pareto_points",
    "rank",
]
