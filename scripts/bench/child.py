"""Run one in-process measurement in a fresh interpreter and print JSON.

The main runner calls this as a child process so each scenario or suite
starts from a clean heap: imports, caches and leaks of one never show up in
the RSS of the next.

Usage::

    python -m scripts.bench.child inproc <scenario> --requests 1000000
    python -m scripts.bench.child suite <suite> [--quick]
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import importlib
import json
import os
import sys

from scripts.bench.inproc_runner import run_inproc
from scripts.bench.scenario import OpResult, SuiteRunner
from scripts.bench.scenarios import ALL_SCENARIOS
from scripts.bench.suites import ALL_SUITES


def main() -> None:
    """Parse arguments, run, print one JSON document on stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["inproc", "suite"])
    parser.add_argument("name")
    parser.add_argument("--requests", type=int, default=1_000_000)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--budget", type=float, default=0.0)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    if args.kind == "inproc":
        scenario = next(s for s in ALL_SCENARIOS if s.name == args.name)
        result = asyncio.run(
            run_inproc(
                scenario,
                requests=args.requests,
                concurrency=args.concurrency,
                budget_s=args.budget or None,
            )
        )
        payload: object = dataclasses.asdict(result)
    else:
        suite = next(s for s in ALL_SUITES if s.name == args.name)
        module_name, _, func_name = suite.runner.partition(":")
        runner: SuiteRunner = getattr(importlib.import_module(module_name), func_name)
        results: list[OpResult] = asyncio.run(runner(dict(os.environ), args.quick))
        payload = [dataclasses.asdict(r) for r in results]
    sys.stdout.write(json.dumps(payload) + "\n")


if __name__ == "__main__":
    main()
