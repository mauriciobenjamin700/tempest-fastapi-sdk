"""Measure a non-HTTP async operation: ops/s, latency percentiles, RSS.

For the pieces that are not a request: publishing to a queue, enqueuing a
task, a store read, an embedding call. ``bench_op`` runs the operation ``n``
times with ``concurrency`` of them in flight, timing each one.
"""

from __future__ import annotations

import asyncio
import time
from array import array
from collections.abc import Awaitable, Callable

import psutil

from scripts.bench.scenario import OpResult

Operation = Callable[[int], Awaitable[object]]
"""One operation; receives its index so it can vary keys or payloads."""


def _percentile_us(values: array[int], q: float) -> float:
    """Percentile of nanosecond samples, in microseconds.

    Args:
        values (array[int]): Samples.
        q (float): Between 0 and 1.

    Returns:
        float: Microseconds, ``nan`` when empty.
    """
    if not values:
        return float("nan")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))] / 1000


async def bench_op(
    area: str,
    name: str,
    operation: Operation,
    *,
    operations: int,
    concurrency: int = 1,
    warmup: int = 200,
    note: str = "",
) -> OpResult:
    """Run ``operation`` and measure it.

    Args:
        area (str): Report section.
        name (str): What is measured.
        operation (Operation): The async operation.
        operations (int): How many to run.
        concurrency (int): How many in flight at once.
        warmup (int): Untimed runs first.
        note (str): Conditions that qualify the number.

    Returns:
        OpResult: The measurement.
    """
    for index in range(min(warmup, operations)):
        await operation(-1 - index)
    proc = psutil.Process()
    rss_start = proc.memory_info().rss / 1_048_576
    latencies: array[int] = array("q")
    errors = 0
    next_index = 0
    lock = asyncio.Lock()

    async def worker() -> None:
        nonlocal errors, next_index
        while True:
            async with lock:
                if next_index >= operations:
                    return
                index = next_index
                next_index += 1
            t0 = time.perf_counter_ns()
            try:
                await operation(index)
            except Exception:
                errors += 1
            latencies.append(time.perf_counter_ns() - t0)

    start = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    duration = time.perf_counter() - start
    return OpResult(
        area=area,
        name=name,
        operations=operations,
        concurrency=concurrency,
        duration_s=duration,
        ops_per_s=operations / duration if duration else 0.0,
        p50_us=_percentile_us(latencies, 0.50),
        p95_us=_percentile_us(latencies, 0.95),
        p99_us=_percentile_us(latencies, 0.99),
        rss_start_mb=rss_start,
        rss_end_mb=proc.memory_info().rss / 1_048_576,
        errors=errors,
        note=note,
    )


__all__: list[str] = ["Operation", "bench_op"]
