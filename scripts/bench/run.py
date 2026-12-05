"""Run the benchmark: HTTP steps, in-process cost, soak and non-HTTP suites.

Examples::

    # everything, full size (takes a while; results in bench-results/<ts>/)
    uv run python -m scripts.bench.run

    # a smoke pass to check the harness and the scenarios answer
    uv run python -m scripts.bench.run --quick

    # one area, HTTP only, 1 and 4 workers
    uv run python -m scripts.bench.run --areas http --modes http --workers 1,4

Modes:

* ``http`` — each scenario served by uvicorn, ``oha`` at fixed rates
  (``--steps``, ``max`` = unlimited) for each ``--workers`` count;
* ``inproc`` — the same app called as ASGI ``--inproc-requests`` times in a
  child process: microseconds per request and RSS slope;
* ``soak`` — ``--soak-requests`` requests in one go against the scenarios in
  ``--soak``, watching server RSS;
* ``ops`` — the non-HTTP suites (queue, tasks, stores, AI...).

Nothing measured here runs concurrently with anything else from this tool:
steps, scenarios and suites go one after the other.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil

from scripts.bench.http_runner import OHA, REPO_ROOT, measure_step, served, warm_up
from scripts.bench.report import write_report
from scripts.bench.scenario import Scenario, ServiceName, Suite
from scripts.bench.scenarios import ALL_SCENARIOS
from scripts.bench.services import services
from scripts.bench.suites import ALL_SUITES

DEFAULT_SOAK: tuple[str, ...] = (
    "http_template_stack",
    "http_access_log",
    "http_500_alerts",
)


def _parse_steps(raw: str) -> list[int | None]:
    """Parse ``100,1000,max`` into rates.

    Args:
        raw (str): Comma-separated rates; ``max`` means unlimited.

    Returns:
        list[int | None]: Rates, ``None`` for unlimited.
    """
    return [None if part == "max" else int(part) for part in raw.split(",") if part]


def _child(args: list[str], env: dict[str, str]) -> object:
    """Run ``scripts.bench.child`` and parse its JSON.

    Args:
        args (list[str]): Arguments after the module.
        env (dict[str, str]): Extra environment.

    Returns:
        object: The decoded JSON.
    """
    done = subprocess.run(
        [sys.executable, "-m", "scripts.bench.child", *args],
        cwd=REPO_ROOT,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def _environment() -> dict[str, object]:
    """Describe the machine and versions the numbers came from.

    Returns:
        dict[str, object]: Host facts.
    """
    import fastapi
    import pydantic
    import starlette
    import uvicorn

    import tempest_fastapi_sdk

    oha = subprocess.run([OHA, "--version"], capture_output=True, text=True).stdout
    return {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpu": platform.processor() or platform.machine(),
        "cores_logical": psutil.cpu_count(),
        "memory_gb": round(psutil.virtual_memory().total / 1e9, 1),
        "tempest_fastapi_sdk": tempest_fastapi_sdk.__version__,
        "fastapi": fastapi.__version__,
        "starlette": starlette.__version__,
        "pydantic": pydantic.__version__,
        "uvicorn": uvicorn.__version__,
        "oha": oha.strip(),
    }


def _selected(
    args: argparse.Namespace,
) -> tuple[list[Scenario], list[Suite]]:
    """Filter scenarios and suites by ``--areas`` and ``--only``.

    Args:
        args (argparse.Namespace): Parsed CLI.

    Returns:
        tuple[list[Scenario], list[Suite]]: What to run.
    """
    areas = set(args.areas.split(",")) if args.areas else None
    only = set(args.only.split(",")) if args.only else None

    def keep(name: str, area: str) -> bool:
        return (areas is None or area in areas) and (only is None or name in only)

    return (
        [s for s in ALL_SCENARIOS if keep(s.name, s.area)],
        [s for s in ALL_SUITES if keep(s.name, s.area)],
    )


def _log(message: str) -> None:
    """Print progress to stderr with a timestamp.

    Args:
        message (str): The line.
    """
    sys.stderr.write(f"[{time.strftime('%H:%M:%S')}] {message}\n")
    sys.stderr.flush()


def main() -> None:
    """Parse the CLI, run every selected mode and write the report."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--areas", default="", help="comma-separated areas")
    parser.add_argument("--only", default="", help="comma-separated names")
    parser.add_argument("--modes", default="http,inproc,soak,ops")
    parser.add_argument("--steps", default="")
    parser.add_argument("--workers", default="")
    parser.add_argument("--duration", type=float, default=0.0)
    parser.add_argument("--max-connections", type=int, default=64)
    parser.add_argument("--inproc-requests", type=int, default=1_000_000)
    parser.add_argument(
        "--inproc-budget", type=float, default=120.0, help="seconds per scenario"
    )
    parser.add_argument("--soak", default=",".join(DEFAULT_SOAK))
    parser.add_argument("--soak-requests", type=int, default=2_000_000)
    parser.add_argument("--soak-workers", type=int, default=4)
    parser.add_argument("--quick", action="store_true", help="tiny smoke pass")
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    if args.quick:
        args.inproc_requests, args.soak_requests = 20_000, 20_000
    args.steps = args.steps or ("100,max" if args.quick else "100,1000,10000,max")
    args.workers = args.workers or ("1" if args.quick else "1,4,12")
    args.duration = args.duration or (3.0 if args.quick else 15.0)
    modes = set(args.modes.split(","))
    steps = _parse_steps(args.steps)
    worker_counts = [int(w) for w in args.workers.split(",")]
    scenarios, suites = _selected(args)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out) if args.out else REPO_ROOT / "bench-results" / stamp
    out.mkdir(parents=True, exist_ok=True)
    environment = _environment()
    http_rows: list[object] = []
    inproc_rows: list[object] = []
    soak_rows: list[object] = []
    ops_rows: list[object] = []
    failures: list[dict[str, object]] = []

    def save() -> None:
        results: dict[str, object] = {
            "environment": environment,
            "config": vars(args),
            "http": http_rows,
            "inproc": inproc_rows,
            "soak": soak_rows,
            "ops": ops_rows,
            "failures": failures,
        }
        (out / "results.json").write_text(json.dumps(results, indent=2))
        write_report(results, out / "REPORT.md")

    needed: list[ServiceName] = []
    for scenario in scenarios:
        needed.extend(scenario.services)
    for suite in suites:
        needed.extend(suite.services)
    soak_names = set(args.soak.split(",")) if args.soak else set()
    with services(needed) as env:
        for scenario in scenarios:
            if "inproc" in modes:
                _log(f"inproc {scenario.name} x{args.inproc_requests}")
                try:
                    payload = _child(
                        [
                            "inproc",
                            scenario.name,
                            "--requests",
                            str(args.inproc_requests),
                            "--budget",
                            str(args.inproc_budget),
                        ],
                        env,
                    )
                    inproc_rows.append(payload)
                except subprocess.CalledProcessError as exc:
                    failures.append(
                        {
                            "scenario": scenario.name,
                            "mode": "inproc",
                            "error": exc.stderr[-2000:],
                        }
                    )
                save()
            if "http" in modes:
                for workers in worker_counts:
                    try:
                        with served(scenario, workers, env) as (base, pid):
                            warm_up(base, scenario)
                            for rate in steps:
                                _log(
                                    f"http {scenario.name} w={workers} "
                                    f"rate={rate or 'max'}"
                                )
                                step = measure_step(
                                    base,
                                    pid,
                                    scenario,
                                    workers=workers,
                                    rate=rate,
                                    duration_s=args.duration,
                                    max_connections=args.max_connections,
                                )
                                http_rows.append(dataclasses.asdict(step))
                                save()
                    except (RuntimeError, subprocess.CalledProcessError) as exc:
                        failures.append(
                            {
                                "scenario": scenario.name,
                                "mode": "http",
                                "workers": workers,
                                "error": str(exc)[-2000:],
                            }
                        )
                        save()
            if "soak" in modes and scenario.name in soak_names:
                _log(f"soak {scenario.name} n={args.soak_requests}")
                try:
                    with served(scenario, args.soak_workers, env) as (base, pid):
                        warm_up(base, scenario)
                        step = measure_step(
                            base,
                            pid,
                            scenario,
                            workers=args.soak_workers,
                            rate=None,
                            duration_s=None,
                            max_connections=args.max_connections,
                            requests=args.soak_requests,
                        )
                        soak_rows.append(dataclasses.asdict(step))
                except (RuntimeError, subprocess.CalledProcessError) as exc:
                    failures.append(
                        {
                            "scenario": scenario.name,
                            "mode": "soak",
                            "error": str(exc)[-2000:],
                        }
                    )
                save()
        if "ops" in modes:
            for suite in suites:
                _log(f"ops {suite.name}")
                try:
                    payload = _child(
                        ["suite", suite.name, *(["--quick"] if args.quick else [])], env
                    )
                    if isinstance(payload, list):
                        ops_rows.extend(payload)
                except subprocess.CalledProcessError as exc:
                    failures.append(
                        {
                            "suite": suite.name,
                            "mode": "ops",
                            "error": exc.stderr[-2000:],
                        }
                    )
                save()
    save()
    _log(f"done: {out / 'REPORT.md'}")


if __name__ == "__main__":
    main()
