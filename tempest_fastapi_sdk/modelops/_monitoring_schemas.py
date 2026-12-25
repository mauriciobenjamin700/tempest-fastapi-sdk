"""Report and baseline schemas produced by the prediction monitor.

Re-exported from :mod:`tempest_modelops._monitoring_schemas`
(``tempest-modelops``): every name below is the object defined there, not a
copy. Kept because a baseline pickled by an SDK up to 1.10.0 names this module.
"""

from tempest_modelops._monitoring_schemas import DriftReport as DriftReport
from tempest_modelops._monitoring_schemas import DriftVerdictEnum as DriftVerdictEnum
from tempest_modelops._monitoring_schemas import FeatureBaseline as FeatureBaseline
from tempest_modelops._monitoring_schemas import FeatureBins as FeatureBins
from tempest_modelops._monitoring_schemas import FeatureDrift as FeatureDrift
from tempest_modelops._monitoring_schemas import LatencyReport as LatencyReport
from tempest_modelops._monitoring_schemas import MonitoringReport as MonitoringReport
from tempest_modelops._monitoring_schemas import (
    PredictionDistribution as PredictionDistribution,
)

__all__: list[str] = [
    "DriftReport",
    "DriftVerdictEnum",
    "FeatureBaseline",
    "FeatureBins",
    "FeatureDrift",
    "LatencyReport",
    "MonitoringReport",
    "PredictionDistribution",
]
