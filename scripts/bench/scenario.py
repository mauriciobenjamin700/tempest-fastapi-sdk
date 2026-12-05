"""What a benchmark scenario declares, and the result shapes every runner writes.

A scenario is one FastAPI app built from SDK pieces plus the requests that
exercise it. The HTTP runner serves the app with uvicorn and drives it with
``oha``; the in-process runner calls the same app as a bare ASGI callable,
so both measure the identical stack.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

ServiceName = Literal["postgres", "redis", "rabbitmq"]
"""Containers a scenario may need; started by :mod:`scripts.bench.services`."""


@dataclass(frozen=True)
class Probe:
    """One request the load generator repeats.

    Attributes:
        path (str): Path and query, starting with ``/``.
        method (str): HTTP method.
        body (str | None): Raw request body, sent as-is.
        headers (dict[str, str]): Extra request headers.
        expect_status (int): The status a healthy run answers with; any
            other counts as an error in the report.
    """

    path: str
    method: str = "GET"
    body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    expect_status: int = 200


@dataclass(frozen=True)
class Scenario:
    """One app under test.

    Attributes:
        name (str): Unique id, used in file names (``snake_case``).
        area (str): Report section (``http``, ``auth``, ``db``...).
        description (str): One line: what this isolates.
        factory (str): ``module:function`` returning the ASGI app; uvicorn
            imports it in every worker, so it must be importable by path.
        probe (Probe): The request to repeat.
        services (tuple[ServiceName, ...]): Containers it needs.
        baseline (str | None): Name of the scenario this one is compared to.
        env (dict[str, str]): Environment the factory reads (service URLs
            are added by the runner).
    """

    name: str
    area: str
    description: str
    factory: str
    probe: Probe
    services: tuple[ServiceName, ...] = ()
    baseline: str | None = None
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class StepResult:
    """One load step of one scenario.

    Attributes:
        scenario (str): Scenario name.
        workers (int): uvicorn workers.
        target_rps (int | None): Requested rate; ``None`` is "as fast as
            possible".
        connections (int): Concurrent connections ``oha`` held.
        duration_s (float): Wall time of the step.
        requests (int): Responses received.
        achieved_rps (float): ``requests / duration``.
        success_rate (float): Share answered with ``expect_status``.
        p50_ms (float): Median latency.
        p95_ms (float): 95th percentile latency.
        p99_ms (float): 99th percentile latency.
        max_ms (float): Slowest response.
        status_counts (dict[str, int]): Responses per status code.
        rss_start_mb (float): Server RSS (all workers) before the step.
        rss_end_mb (float): Server RSS after the step.
        rss_peak_mb (float): Highest RSS sampled during the step.
        cpu_percent (float): Mean server CPU during the step (100 = 1 core).
    """

    scenario: str
    workers: int
    target_rps: int | None
    connections: int
    duration_s: float
    requests: int
    achieved_rps: float
    success_rate: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    status_counts: dict[str, int]
    rss_start_mb: float
    rss_end_mb: float
    rss_peak_mb: float
    cpu_percent: float


@dataclass
class OpResult:
    """One non-HTTP operation measured in-process (queue, store, AI...).

    Attributes:
        area (str): Report section.
        name (str): What was measured.
        operations (int): How many ran.
        concurrency (int): How many ran at once.
        duration_s (float): Wall time.
        ops_per_s (float): ``operations / duration``.
        p50_us (float): Median per-operation latency, microseconds.
        p95_us (float): 95th percentile.
        p99_us (float): 99th percentile.
        rss_start_mb (float): Process RSS before.
        rss_end_mb (float): Process RSS after.
        errors (int): Operations that raised.
        note (str): Conditions that qualify the number (backend, sizes).
    """

    area: str
    name: str
    operations: int
    concurrency: int
    duration_s: float
    ops_per_s: float
    p50_us: float
    p95_us: float
    p99_us: float
    rss_start_mb: float
    rss_end_mb: float
    errors: int
    note: str = ""


SuiteRunner = Callable[[Mapping[str, str], bool], Coroutine[Any, Any, list["OpResult"]]]
"""Runs a suite: receives the service env and ``quick``, returns its results."""


@dataclass(frozen=True)
class Suite:
    """A group of non-HTTP operations measured in-process.

    Attributes:
        name (str): Unique id.
        area (str): Report section.
        description (str): One line.
        runner (str): ``module:function`` of a :data:`SuiteRunner`.
        services (tuple[ServiceName, ...]): Containers it needs.
    """

    name: str
    area: str
    description: str
    runner: str
    services: tuple[ServiceName, ...] = ()


__all__: list[str] = [
    "OpResult",
    "Probe",
    "Scenario",
    "ServiceName",
    "StepResult",
    "Suite",
    "SuiteRunner",
]
