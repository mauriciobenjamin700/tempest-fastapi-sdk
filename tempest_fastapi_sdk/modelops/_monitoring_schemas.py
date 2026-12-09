"""Report and baseline schemas produced by the prediction monitor.

Split out of :mod:`tempest_fastapi_sdk.modelops.monitoring`, which re-exports
every name here; import them from there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.schemas.base import BaseSchema

if TYPE_CHECKING:
    pass


class DriftVerdictEnum(BaseStrEnum):
    """How much the live population has moved from the baseline.

    Attributes:
        STABLE: No feature crossed :data:`PSI_MODERATE`.
        MODERATE: At least one feature moved; worth investigating.
        SIGNIFICANT: At least one feature crossed :data:`PSI_SIGNIFICANT`;
            the model's calibration should not be trusted.
        INSUFFICIENT_DATA: Fewer than :data:`MIN_ROWS_FOR_DRIFT` rows
            observed — reported explicitly rather than shown as stable,
            because "no data" and "no drift" are different answers.
    """

    STABLE = "stable"
    MODERATE = "moderate"
    SIGNIFICANT = "significant"
    INSUFFICIENT_DATA = "insufficient_data"


class FeatureBins(BaseSchema):
    """The baseline distribution of one feature.

    Attributes:
        name (str): Feature name, or its positional index as a string.
        edges (list[float]): Interior bin boundaries, ascending. A value
            falls in bin ``bisect_right(edges, value)``, so ``len(edges) + 1``
            bins exist and the outer two are unbounded — a live value beyond
            anything seen in training still lands somewhere.
        proportions (list[float]): Share of baseline rows per bin.
        constant (bool): Whether the training data held a single value.
            Such a feature gets a narrow middle bin, so any live value that
            differs registers instead of vanishing into one catch-all bin.
    """

    name: str = Field(
        title="Feature",
        description="Feature name or positional index.",
        examples=["petal_width"],
    )
    edges: list[float] = Field(
        default_factory=list,
        title="Edges",
        description="Interior bin boundaries, ascending.",
    )
    proportions: list[float] = Field(
        default_factory=list,
        title="Proportions",
        description="Share of baseline rows per bin.",
    )
    constant: bool = Field(
        default=False,
        title="Constant",
        description="Whether training held a single value for this feature.",
        examples=[False],
    )


class FeatureBaseline(BaseSchema):
    """What the training data looked like, small enough to ship with a model.

    Built by :func:`baseline_from_samples` at training time and saved next to
    the model file. It holds bin edges and proportions — never the training
    rows themselves — so it is a few kilobytes and carries no records.

    Example:

        >>> baseline = baseline_from_samples(X_train, labels=y_train)
        >>> Path("dist/baseline.json").write_text(baseline.model_dump_json())

    Attributes:
        features (list[FeatureBins]): Per-feature baseline distribution.
        n_samples (int): Rows the baseline was built from.
        label_proportions (dict[str, float]): Share per predicted class in
            the baseline, when labels were supplied. Empty for a regressor
            or when they were not.
    """

    features: list[FeatureBins] = Field(
        default_factory=list,
        title="Features",
        description="Per-feature baseline distribution.",
    )
    n_samples: int = Field(
        default=0,
        title="Samples",
        description="Rows the baseline was built from.",
        examples=[5000],
    )
    label_proportions: dict[str, float] = Field(
        default_factory=dict,
        title="Label proportions",
        description="Share per class in the baseline.",
        examples=[{"0": 0.7, "1": 0.3}],
    )


class FeatureDrift(BaseSchema):
    """How far one feature has moved.

    Attributes:
        name (str): Feature name.
        psi (float): Population Stability Index against the baseline.
        verdict (DriftVerdictEnum): The PSI read against the conventional
            thresholds.
        proportions (list[float]): Observed share per bin, so a dashboard
            can show *where* it moved rather than only how much.
    """

    name: str = Field(
        title="Feature",
        description="Feature name.",
        examples=["petal_width"],
    )
    psi: float = Field(
        default=0.0,
        title="PSI",
        description="Population Stability Index against the baseline.",
        examples=[0.03],
    )
    verdict: DriftVerdictEnum = Field(
        default=DriftVerdictEnum.STABLE,
        title="Verdict",
        description="The PSI read against the conventional thresholds.",
    )
    proportions: list[float] = Field(
        default_factory=list,
        title="Proportions",
        description="Observed share per bin.",
    )


class DriftReport(BaseSchema):
    """Input drift over the current window.

    Attributes:
        features (list[FeatureDrift]): Per-feature drift, worst first.
        worst_psi (float): The highest PSI across features.
        verdict (DriftVerdictEnum): The worst feature's verdict, or
            ``INSUFFICIENT_DATA``.
        n_rows (int): Rows in this window.
        sufficient_sample (bool): Whether the window holds at least
            :data:`MIN_ROWS_FOR_DRIFT` rows.
    """

    features: list[FeatureDrift] = Field(
        default_factory=list,
        title="Features",
        description="Per-feature drift, worst first.",
    )
    worst_psi: float = Field(
        default=0.0,
        title="Worst PSI",
        description="Highest PSI across features.",
        examples=[0.31],
    )
    verdict: DriftVerdictEnum = Field(
        default=DriftVerdictEnum.INSUFFICIENT_DATA,
        title="Verdict",
        description="Overall drift verdict.",
    )
    n_rows: int = Field(
        default=0,
        title="Rows",
        description="Rows in this window.",
        examples=[1000],
    )
    sufficient_sample: bool = Field(
        default=False,
        title="Sufficient sample",
        description="Whether enough rows were seen for the number to mean anything.",
        examples=[True],
    )


class PredictionDistribution(BaseSchema):
    """What the model has been answering.

    For a classifier this is the share per class, compared against the
    baseline share when one was supplied. For a regressor the class fields
    stay empty and the summary statistics carry the signal.

    Attributes:
        shares (dict[str, float]): Observed share per predicted class.
        baseline_shares (dict[str, float]): Share per class in the
            baseline, when known.
        psi (float): PSI of the predicted-class distribution against the
            baseline. Zero when there is no baseline to compare against.
        verdict (DriftVerdictEnum): That PSI read against the thresholds.
        n_rows (int): Predictions in this window.
        mean (float | None): Mean predicted value, for a regressor.
        minimum (float | None): Smallest predicted value seen.
        maximum (float | None): Largest predicted value seen.
    """

    shares: dict[str, float] = Field(
        default_factory=dict,
        title="Shares",
        description="Observed share per predicted class.",
        examples=[{"0": 0.62, "1": 0.38}],
    )
    baseline_shares: dict[str, float] = Field(
        default_factory=dict,
        title="Baseline shares",
        description="Share per class in the baseline.",
    )
    psi: float = Field(
        default=0.0,
        title="PSI",
        description="PSI of the predicted-class distribution.",
        examples=[0.08],
    )
    verdict: DriftVerdictEnum = Field(
        default=DriftVerdictEnum.INSUFFICIENT_DATA,
        title="Verdict",
        description="Output drift verdict.",
    )
    n_rows: int = Field(
        default=0,
        title="Rows",
        description="Predictions in this window.",
        examples=[1000],
    )
    mean: float | None = Field(
        default=None,
        title="Mean",
        description="Mean predicted value, for a regressor.",
    )
    minimum: float | None = Field(
        default=None,
        title="Minimum",
        description="Smallest predicted value seen.",
    )
    maximum: float | None = Field(
        default=None,
        title="Maximum",
        description="Largest predicted value seen.",
    )


class LatencyReport(BaseSchema):
    """How fast and how much the device has been answering.

    Attributes:
        n_calls (int): Prediction calls observed.
        n_rows (int): Rows across those calls — a batch of 64 is one call
            and 64 rows, and throughput questions need the second number.
        seconds_total (float): Total inference time.
        median_ms (float): Median call latency, over the recent window.
        p95_ms (float): 95th percentile call latency, over the recent
            window.
        max_ms (float): Slowest call in the recent window.
    """

    n_calls: int = Field(
        default=0,
        title="Calls",
        description="Prediction calls observed.",
        examples=[1420],
    )
    n_rows: int = Field(
        default=0,
        title="Rows",
        description="Rows predicted across those calls.",
        examples=[1420],
    )
    seconds_total: float = Field(
        default=0.0,
        title="Total seconds",
        description="Total inference time.",
    )
    median_ms: float = Field(
        default=0.0,
        title="Median ms",
        description="Median call latency over the recent window.",
        examples=[0.42],
    )
    p95_ms: float = Field(
        default=0.0,
        title="p95 ms",
        description="95th percentile call latency over the recent window.",
        examples=[1.1],
    )
    max_ms: float = Field(
        default=0.0,
        title="Max ms",
        description="Slowest call in the recent window.",
    )


class MonitoringReport(BaseSchema):
    """Everything the monitor knows, in one object.

    Attributes:
        latency (LatencyReport): Speed and volume.
        drift (DriftReport): Input drift over the current window.
        predictions (PredictionDistribution): What the model is answering.
        model_version (str | None): Which version produced these numbers,
            when the predictor is registry-backed. Without it, a drift
            report cannot be attributed to a model.
    """

    latency: LatencyReport = Field(
        default_factory=LatencyReport,
        title="Latency",
        description="Speed and volume.",
    )
    drift: DriftReport = Field(
        default_factory=DriftReport,
        title="Drift",
        description="Input drift over the current window.",
    )
    predictions: PredictionDistribution = Field(
        default_factory=PredictionDistribution,
        title="Predictions",
        description="What the model is answering.",
    )
    model_version: str | None = Field(
        default=None,
        title="Model version",
        description="Which version produced these numbers.",
    )
