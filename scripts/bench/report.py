"""Turn ``results.json`` into ``REPORT.md``, flagging what looks wrong.

Flags are heuristics, not verdicts — each one names the threshold that
fired, so a reader can disagree with the threshold:

* a fixed-rate step that answered under 99.9 % with the expected status, or
  reached under 95 % of the requested rate;
* p99 above 10x the p50 in a fixed-rate step (a tail, not a slowdown);
* a scenario whose ceiling (max step) is under 70 % of its baseline's at the
  same worker count;
* in-process RSS growing more than 64 KiB per 10 000 requests above its
  baseline's slope (256 KiB absolute when it has no baseline): the
  allocator alone moves plain FastAPI by ~150 KiB per 10k at 200k requests;
* a soak run ending more than 25 % above where it started;
* a suite operation with errors.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

SUCCESS_FLOOR: float = 0.999
RATE_FLOOR: float = 0.95
TAIL_FACTOR: float = 10.0
BASELINE_FLOOR: float = 0.70
INPROC_GROWTH_KB: float = 64.0
INPROC_ABSOLUTE_KB: float = 256.0
SOAK_GROWTH: float = 0.25

Row = Mapping[str, object]


def _f(row: Row, key: str) -> float:
    """Read a numeric field.

    Args:
        row (Row): A result row.
        key (str): Field name.

    Returns:
        float: The value, ``nan`` when absent.
    """
    value = row.get(key)
    return float(value) if isinstance(value, int | float) else float("nan")


def _fmt(value: float, digits: int = 1) -> str:
    """Format a number for a table cell.

    Args:
        value (float): The number.
        digits (int): Decimal places.

    Returns:
        str: Formatted, ``-`` for ``nan``.
    """
    if value != value:
        return "-"
    return f"{value:,.{digits}f}"


def _rows(results: Mapping[str, object], key: str) -> list[Row]:
    """Return a list section of the results.

    Args:
        results (Mapping[str, object]): All results.
        key (str): Section.

    Returns:
        list[Row]: Its rows.
    """
    section = results.get(key)
    return (
        [r for r in section if isinstance(r, Mapping)]
        if isinstance(section, list)
        else []
    )


def flags(
    results: Mapping[str, object], baselines: Mapping[str, str | None]
) -> list[str]:
    """Compute the heuristic flags.

    Args:
        results (Mapping[str, object]): All results.
        baselines (Mapping[str, str | None]): Scenario name to baseline name.

    Returns:
        list[str]: One line per flag.
    """
    found: list[str] = []
    http = _rows(results, "http")
    ceilings: dict[tuple[str, int], float] = {}
    for row in http:
        name, workers = str(row["scenario"]), int(_f(row, "workers"))
        target = row.get("target_rps")
        if target is None:
            ceilings[(name, workers)] = _f(row, "achieved_rps")
            continue
        tag = f"`{name}` w={workers} @ {target} req/s"
        if _f(row, "success_rate") < SUCCESS_FLOOR:
            found.append(
                f"{tag}: "
                f"success {_f(row, 'success_rate'):.4f} < {SUCCESS_FLOOR} "
                f"({row.get('status_counts')})"
            )
        if _f(row, "achieved_rps") < RATE_FLOOR * float(str(target)):
            found.append(
                f"{tag}: "
                f"reached {_fmt(_f(row, 'achieved_rps'), 0)} req/s, "
                f"under {RATE_FLOOR:.0%} of target"
            )
        if _f(row, "p99_ms") > TAIL_FACTOR * _f(row, "p50_ms"):
            found.append(
                f"{tag}: "
                f"p99 {_fmt(_f(row, 'p99_ms'), 2)} ms > {TAIL_FACTOR:.0f}x "
                f"p50 {_fmt(_f(row, 'p50_ms'), 2)} ms"
            )
    for (name, workers), ceiling in ceilings.items():
        base = baselines.get(name)
        if base and (base, workers) in ceilings:
            ratio = ceiling / ceilings[(base, workers)]
            if ratio < BASELINE_FLOOR:
                found.append(
                    f"`{name}` w={workers}: "
                    f"ceiling {ratio:.0%} of `{base}` (< {BASELINE_FLOOR:.0%})"
                )
    inproc = _rows(results, "inproc")
    growths = {str(r["scenario"]): _f(r, "rss_growth_kb_per_10k") for r in inproc}
    for name, growth in growths.items():
        base = baselines.get(name)
        reference = growths.get(base, float("nan")) if base else float("nan")
        if reference == reference:
            excess = growth - reference
            if excess > INPROC_GROWTH_KB:
                found.append(
                    f"`{name}` in-process: RSS +{_fmt(growth)} KiB per 10k, "
                    f"{_fmt(excess)} over `{base}`"
                )
        elif growth > INPROC_ABSOLUTE_KB:
            found.append(
                f"`{name}` in-process: RSS +{_fmt(growth)} KiB per 10k requests"
            )
    for row in _rows(results, "soak"):
        start, end = _f(row, "rss_start_mb"), _f(row, "rss_end_mb")
        if start and end > start * (1 + SOAK_GROWTH):
            found.append(
                f"`{row['scenario']}` soak: "
                f"RSS {_fmt(start)} -> {_fmt(end)} MiB over "
                f"{int(_f(row, 'requests')):,} requests"
            )
        if _f(row, "success_rate") < SUCCESS_FLOOR:
            found.append(
                f"`{row['scenario']}` soak: success {_f(row, 'success_rate'):.4f}"
            )
    for row in _rows(results, "ops"):
        if _f(row, "errors") > 0:
            found.append(
                f"ops `{row['area']}/{row['name']}`: "
                f"{int(_f(row, 'errors'))} errors of {int(_f(row, 'operations'))}"
            )
    for failure in _rows(results, "failures"):
        found.append(f"failed to run: {json.dumps(dict(failure))[:300]}")
    return found


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    """Render a Markdown table.

    Args:
        header (Sequence[str]): Column names.
        rows (Sequence[Sequence[str]]): Cells.

    Returns:
        list[str]: Lines.
    """
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return lines


def write_report(results: Mapping[str, object], path: Path) -> None:
    """Write the Markdown report.

    Args:
        results (Mapping[str, object]): All results.
        path (Path): Destination.
    """
    from scripts.bench.scenarios import ALL_SCENARIOS

    baselines = {s.name: s.baseline for s in ALL_SCENARIOS}
    described = {s.name: f"{s.area}: {s.description}" for s in ALL_SCENARIOS}
    lines = ["# SDK benchmark", ""]
    env = results.get("environment")
    if isinstance(env, Mapping):
        lines += ["## Environment", ""]
        lines += [f"- **{k}**: {v}" for k, v in env.items()]
        lines.append("")
    found = flags(results, baselines)
    lines += ["## Flags", ""]
    lines += [f"- {f}" for f in found] or ["- none"]
    lines.append("")
    http = _rows(results, "http")
    if http:
        lines += ["## HTTP (uvicorn + oha)", ""]
        lines += _table(
            [
                "scenario",
                "w",
                "target",
                "conns",
                "req/s",
                "ok",
                "p50 ms",
                "p95 ms",
                "p99 ms",
                "max ms",
                "CPU %",
                "RSS MiB start→end",
            ],
            [
                [
                    f"`{r['scenario']}`",
                    str(int(_f(r, "workers"))),
                    str(r.get("target_rps") or "max"),
                    str(int(_f(r, "connections"))),
                    _fmt(_f(r, "achieved_rps"), 0),
                    f"{_f(r, 'success_rate'):.4f}",
                    _fmt(_f(r, "p50_ms"), 2),
                    _fmt(_f(r, "p95_ms"), 2),
                    _fmt(_f(r, "p99_ms"), 2),
                    _fmt(_f(r, "max_ms"), 1),
                    _fmt(_f(r, "cpu_percent"), 0),
                    f"{_fmt(_f(r, 'rss_start_mb'))}→{_fmt(_f(r, 'rss_end_mb'))}",
                ]
                for r in http
            ],
        )
        lines.append("")
    inproc = _rows(results, "inproc")
    if inproc:
        lines += ["## In-process (ASGI call, no socket)", ""]
        lines += _table(
            [
                "scenario",
                "requests",
                "µs/req",
                "ceiling req/s/core",
                "p50 µs",
                "p99 µs",
                "RSS growth KiB/10k",
                "statuses",
            ],
            [
                [
                    f"`{r['scenario']}`",
                    f"{int(_f(r, 'requests')):,}",
                    _fmt(_f(r, "us_per_request"), 1),
                    _fmt(1e6 / _f(r, "us_per_request"), 0),
                    _fmt(_f(r, "p50_us"), 1),
                    _fmt(_f(r, "p99_us"), 1),
                    _fmt(_f(r, "rss_growth_kb_per_10k"), 1),
                    json.dumps(r.get("status_counts")),
                ]
                for r in inproc
            ],
        )
        lines.append("")
    soak = _rows(results, "soak")
    if soak:
        lines += ["## Soak (fixed request count, unlimited rate)", ""]
        lines += _table(
            [
                "scenario",
                "w",
                "requests",
                "req/s",
                "ok",
                "p99 ms",
                "RSS start",
                "RSS peak",
                "RSS end",
            ],
            [
                [
                    f"`{r['scenario']}`",
                    str(int(_f(r, "workers"))),
                    f"{int(_f(r, 'requests')):,}",
                    _fmt(_f(r, "achieved_rps"), 0),
                    f"{_f(r, 'success_rate'):.4f}",
                    _fmt(_f(r, "p99_ms"), 2),
                    _fmt(_f(r, "rss_start_mb")),
                    _fmt(_f(r, "rss_peak_mb")),
                    _fmt(_f(r, "rss_end_mb")),
                ]
                for r in soak
            ],
        )
        lines.append("")
    ops = _rows(results, "ops")
    if ops:
        lines += ["## Non-HTTP operations", ""]
        lines += _table(
            [
                "area",
                "operation",
                "n",
                "conc",
                "ops/s",
                "p50 µs",
                "p95 µs",
                "p99 µs",
                "errors",
                "RSS Δ MiB",
                "note",
            ],
            [
                [
                    str(r["area"]),
                    f"`{r['name']}`",
                    f"{int(_f(r, 'operations')):,}",
                    str(int(_f(r, "concurrency"))),
                    _fmt(_f(r, "ops_per_s"), 0),
                    _fmt(_f(r, "p50_us"), 1),
                    _fmt(_f(r, "p95_us"), 1),
                    _fmt(_f(r, "p99_us"), 1),
                    str(int(_f(r, "errors"))),
                    _fmt(_f(r, "rss_end_mb") - _f(r, "rss_start_mb")),
                    str(r.get("note", "")),
                ]
                for r in ops
            ],
        )
        lines.append("")
    lines += ["## Scenarios", ""]
    lines += [f"- `{name}` — {text}" for name, text in described.items()]
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    """Re-render a report: ``python -m scripts.bench.report <results.json>``."""
    source = Path(sys.argv[1])
    write_report(json.loads(source.read_text()), source.with_name("REPORT.md"))


if __name__ == "__main__":
    main()
