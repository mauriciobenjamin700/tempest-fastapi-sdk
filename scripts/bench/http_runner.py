"""Drive a served scenario with ``oha`` and sample the server while it runs.

Each scenario is served in a child process (see :mod:`scripts.bench.serve`),
warmed up, then hit in steps:

* **fixed-rate steps** (``oha -q``) with ``--latency-correction``, so a
  server that falls behind shows it in the percentiles instead of hiding it
  behind a generator that politely waits (coordinated omission);
* a **max step** with no rate limit, which finds the throughput ceiling.

While each step runs, a thread sums RSS and CPU over the uvicorn process
tree (master plus workers) four times a second.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Generator, Mapping
from pathlib import Path

import psutil

from scripts.bench.scenario import Scenario, StepResult

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
OHA: str = (
    os.environ.get("OHA") or shutil.which("oha") or str(Path.home() / ".local/bin/oha")
)
READY_TIMEOUT_S: float = 60.0
SAMPLE_INTERVAL_S: float = 0.25


def free_port() -> int:
    """Ask the kernel for a free TCP port on the loopback.

    Returns:
        int: A port nothing listens on right now.
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _tree(pid: int) -> list[psutil.Process]:
    """Return the process and all its descendants that still exist.

    Args:
        pid (int): Root process id.

    Returns:
        list[psutil.Process]: Root first, then children.
    """
    try:
        root = psutil.Process(pid)
        return [root, *root.children(recursive=True)]
    except psutil.NoSuchProcess:
        return []


def tree_rss_mb(pid: int) -> float:
    """Sum the resident memory of a process tree.

    Args:
        pid (int): Root process id.

    Returns:
        float: Megabytes (MiB) resident across the tree.
    """
    total = 0
    for proc in _tree(pid):
        with contextlib.suppress(psutil.Error):
            total += proc.memory_info().rss
    return total / 1_048_576


class TreeSampler:
    """Sample RSS and CPU of a process tree in a background thread.

    Attributes:
        peak_mb (float): Highest RSS seen.
        cpu_samples (list[float]): Summed CPU percent per sample.
    """

    def __init__(self, pid: int) -> None:
        """Prepare the sampler.

        Args:
            pid (int): Root of the tree to watch.
        """
        self._pid: int = pid
        self._stop: threading.Event = threading.Event()
        self._thread: threading.Thread = threading.Thread(target=self._run, daemon=True)
        self.peak_mb: float = 0.0
        self.cpu_samples: list[float] = []
        self._procs: dict[int, psutil.Process] = {}

    def _run(self) -> None:
        """Sample until stopped."""
        while not self._stop.is_set():
            cpu = 0.0
            for proc in _tree(self._pid):
                tracked = self._procs.setdefault(proc.pid, proc)
                with contextlib.suppress(psutil.Error):
                    cpu += tracked.cpu_percent(None)
            self.cpu_samples.append(cpu)
            self.peak_mb = max(self.peak_mb, tree_rss_mb(self._pid))
            self._stop.wait(SAMPLE_INTERVAL_S)

    def __enter__(self) -> TreeSampler:
        """Start sampling.

        Returns:
            TreeSampler: Itself.
        """
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        """Stop sampling and wait for the thread.

        Args:
            *exc (object): Ignored.
        """
        self._stop.set()
        self._thread.join()

    @property
    def cpu_mean(self) -> float:
        """Mean CPU percent, skipping the first (always zero) sample.

        Returns:
            float: 100 means one fully used core.
        """
        samples = self.cpu_samples[1:] or [0.0]
        return sum(samples) / len(samples)


@contextlib.contextmanager
def served(
    scenario: Scenario, workers: int, env: Mapping[str, str]
) -> Generator[tuple[str, int]]:
    """Serve ``scenario`` and yield its base URL and server pid.

    Args:
        scenario (Scenario): What to serve.
        workers (int): uvicorn workers.
        env (Mapping[str, str]): Extra environment (service URLs).

    Yields:
        tuple[str, int]: ``http://127.0.0.1:<port>`` and the master pid.

    Raises:
        RuntimeError: When the server does not answer the probe in time.
    """
    port = free_port()
    child_env = {**os.environ, **scenario.env, **env}
    log_path = REPO_ROOT / "bench-results" / "server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "scripts.bench.serve",
                scenario.factory,
                "--port",
                str(port),
                "--workers",
                str(workers),
            ],
            cwd=REPO_ROOT,
            env=child_env,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    base = f"http://127.0.0.1:{port}"
    try:
        _wait_ready(base, proc)
        yield base, proc.pid
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def _wait_ready(base: str, proc: subprocess.Popen[bytes]) -> None:
    """Poll the server until it accepts a request.

    Args:
        base (str): Base URL.
        proc (subprocess.Popen[bytes]): The server process.

    Raises:
        RuntimeError: When it exits or does not answer in time.
    """
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"server exited with {proc.returncode}; see server.log")
        try:
            with urllib.request.urlopen(f"{base}/__bench_ready", timeout=1):
                return
        except urllib.error.HTTPError:
            return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("server did not become ready; see bench-results/server.log")


def run_oha(
    url: str,
    scenario: Scenario,
    *,
    duration_s: float | None,
    connections: int,
    rate: int | None,
    requests: int | None = None,
) -> dict[str, object]:
    """Run ``oha`` once and return its JSON report.

    Args:
        url (str): Full URL.
        scenario (Scenario): Supplies method, body and headers.
        duration_s (float | None): Step length; ignored with ``requests``.
        requests (int | None): Send exactly this many instead of running
            for a duration (the soak run).
        connections (int): Concurrent connections.
        rate (int | None): Fixed total rate, or ``None`` for unlimited.

    Returns:
        dict[str, object]: ``oha --output-format json`` parsed.
    """
    probe = scenario.probe
    cmd = [
        OHA,
        "--no-tui",
        "--output-format",
        "json",
        *(["-n", str(requests)] if requests else ["-z", f"{duration_s}s"]),
        "-c",
        str(connections),
        "-m",
        probe.method,
    ]
    if rate is not None:
        cmd += ["-q", str(rate), "--latency-correction"]
    if probe.body is not None:
        cmd += ["-d", probe.body]
    for name, value in probe.headers.items():
        cmd += ["-H", f"{name}: {value}"]
    cmd.append(url)
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    report: dict[str, object] = json.loads(out)
    return report


def connections_for(rate: int | None, max_connections: int) -> int:
    """Pick enough connections for a rate without flooding the server.

    Args:
        rate (int | None): Target rate, ``None`` for the max step.
        max_connections (int): Connections for the max step.

    Returns:
        int: Connections to hold.
    """
    if rate is None:
        return max_connections
    return max(4, min(max_connections, rate // 100))


def measure_step(
    base: str,
    pid: int,
    scenario: Scenario,
    *,
    workers: int,
    rate: int | None,
    duration_s: float | None,
    max_connections: int,
    requests: int | None = None,
) -> StepResult:
    """Run one step and fold ``oha`` plus the sampler into a result.

    Args:
        base (str): Base URL.
        pid (int): Server master pid.
        scenario (Scenario): What is being measured.
        workers (int): uvicorn workers (for the record).
        rate (int | None): Target rate or ``None``.
        duration_s (float | None): Step length.
        max_connections (int): Connections for the max step.
        requests (int | None): Fixed request count instead of a duration.

    Returns:
        StepResult: The step.
    """
    connections = connections_for(rate, max_connections)
    rss_start = tree_rss_mb(pid)
    with TreeSampler(pid) as sampler:
        report = run_oha(
            base + scenario.probe.path,
            scenario,
            duration_s=duration_s,
            connections=connections,
            rate=rate,
            requests=requests,
        )
    summary = report["summary"]
    percentiles = report["latencyPercentiles"]
    statuses = report.get("statusCodeDistribution") or {}
    errors = report.get("errorDistribution") or {}
    assert isinstance(summary, dict)
    assert isinstance(percentiles, dict)
    assert isinstance(statuses, dict)
    assert isinstance(errors, dict)
    counted = {str(code): int(n) for code, n in statuses.items()}
    for kind, n in errors.items():
        if "deadline" not in str(kind):
            counted[f"error:{kind}"] = int(n)
    total = sum(counted.values())
    ok = counted.get(str(scenario.probe.expect_status), 0)
    elapsed = float(summary["total"])

    def ms(key: str) -> float:
        value = percentiles.get(key)
        return float(value) * 1000 if value is not None else float("nan")

    return StepResult(
        scenario=scenario.name,
        workers=workers,
        target_rps=rate,
        connections=connections,
        duration_s=elapsed,
        requests=total,
        achieved_rps=total / elapsed if elapsed else 0.0,
        success_rate=ok / total if total else 0.0,
        p50_ms=ms("p50"),
        p95_ms=ms("p95"),
        p99_ms=ms("p99"),
        max_ms=float(summary.get("slowest") or 0.0) * 1000,
        status_counts=counted,
        rss_start_mb=rss_start,
        rss_end_mb=tree_rss_mb(pid),
        rss_peak_mb=sampler.peak_mb,
        cpu_percent=sampler.cpu_mean,
    )


def warm_up(base: str, scenario: Scenario, seconds: float = 3.0) -> None:
    """Exercise the app before measuring (imports, pools, JIT-ish caches).

    Args:
        base (str): Base URL.
        scenario (Scenario): What to warm.
        seconds (float): How long.
    """
    run_oha(
        base + scenario.probe.path,
        scenario,
        duration_s=seconds,
        connections=16,
        rate=None,
    )


__all__: list[str] = [
    "OHA",
    "REPO_ROOT",
    "TreeSampler",
    "connections_for",
    "free_port",
    "measure_step",
    "run_oha",
    "served",
    "tree_rss_mb",
    "warm_up",
]
