"""Prometheus metrics for genai inference.

`GenAIMetrics` bundles the counters and histogram every inference service ends
up reimplementing — request count, latency, and tokens in/out — labelled by
model and operation, with the request count and latency also labelled by
outcome (``status="ok"`` / ``"error"``). It reuses ``prometheus-client`` (the
``[prometheus]`` extra) and accepts an explicit registry so it composes with the
SDK's existing ``PrometheusMiddleware`` / ``/metrics`` endpoint. It is
**opt-in**: nothing is recorded unless you construct one and either call
:meth:`GenAIMetrics.track` around a call or pass ``metrics=`` to a generator.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.metrics`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.metrics import (
    GenAIMetrics as GenAIMetrics,
)

__all__: list[str] = [
    "GenAIMetrics",
]
