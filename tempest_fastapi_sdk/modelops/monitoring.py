"""Knowing whether a deployed model is still working.

Re-exported from :mod:`tempest_modelops.monitoring` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.monitoring``, the module whose code reads
it.
"""

from tempest_modelops.monitoring import DEFAULT_BINS as DEFAULT_BINS
from tempest_modelops.monitoring import DEFAULT_WINDOW_ROWS as DEFAULT_WINDOW_ROWS
from tempest_modelops.monitoring import MAX_TRACKED_LABELS as MAX_TRACKED_LABELS
from tempest_modelops.monitoring import MIN_ROWS_FOR_DRIFT as MIN_ROWS_FOR_DRIFT
from tempest_modelops.monitoring import OTHER_LABEL as OTHER_LABEL
from tempest_modelops.monitoring import PSI_MODERATE as PSI_MODERATE
from tempest_modelops.monitoring import PSI_SIGNIFICANT as PSI_SIGNIFICANT
from tempest_modelops.monitoring import DriftReport as DriftReport
from tempest_modelops.monitoring import DriftVerdictEnum as DriftVerdictEnum
from tempest_modelops.monitoring import FeatureBaseline as FeatureBaseline
from tempest_modelops.monitoring import FeatureBins as FeatureBins
from tempest_modelops.monitoring import FeatureDrift as FeatureDrift
from tempest_modelops.monitoring import LatencyReport as LatencyReport
from tempest_modelops.monitoring import MonitoringReport as MonitoringReport
from tempest_modelops.monitoring import PredictionDistribution as PredictionDistribution
from tempest_modelops.monitoring import PredictionMetrics as PredictionMetrics
from tempest_modelops.monitoring import PredictionMonitor as PredictionMonitor
from tempest_modelops.monitoring import baseline_from_samples as baseline_from_samples
from tempest_modelops.monitoring import (
    population_stability_index as population_stability_index,
)

__all__: list[str] = [
    "DEFAULT_BINS",
    "DEFAULT_WINDOW_ROWS",
    "MAX_TRACKED_LABELS",
    "MIN_ROWS_FOR_DRIFT",
    "OTHER_LABEL",
    "PSI_MODERATE",
    "PSI_SIGNIFICANT",
    "DriftReport",
    "DriftVerdictEnum",
    "FeatureBaseline",
    "FeatureBins",
    "FeatureDrift",
    "LatencyReport",
    "MonitoringReport",
    "PredictionDistribution",
    "PredictionMetrics",
    "PredictionMonitor",
    "baseline_from_samples",
    "population_stability_index",
]
