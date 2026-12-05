# SDK benchmark

Measures what each SDK piece costs on top of plain FastAPI, at fixed rates
(hundreds, thousands, tens of thousands of req/s), at the ceiling, over
millions of requests (leaks), and per call in-process (microseconds).

```bash
make bench-quick                       # harness smoke, minutes
make bench                             # everything, long
make bench ARGS="--areas http --workers 1,4"
uv run python -m scripts.bench.report bench-results/<ts>/results.json
```

Needs `oha` on `PATH` (or `OHA=/path/to/oha`) and Docker for the scenarios
that use Postgres, Redis or RabbitMQ (containers `tfs-bench-*`, removed at the
end; set `BENCH_NAMESPACE=<ns>` to name them `tfs-bench-<ns>-*` when two runs
share the machine). Results land in `bench-results/<UTC stamp>/` (`results.json` +
`REPORT.md`), ignored by git.

## Modes

| mode | what | numbers |
|---|---|---|
| `http` | uvicorn (uvloop + httptools) + `oha --latency-correction` at each `--steps` rate, per `--workers` | req/s, success, p50/p95/p99, CPU, RSS |
| `inproc` | the same app called as raw ASGI in a fresh child process | µs/request, p50/p99, RSS slope per 10k |
| `soak` | `--soak-requests` in one go against `--soak` scenarios | RSS start/peak/end |
| `ops` | non-HTTP suites (queue, tasks, stores, AI...) | ops/s, p50/p95/p99, errors |

## Adding a scenario

An HTTP scenario is a `Scenario` in `scripts/bench/scenarios/<area>.py`
pointing at an app factory (`"module:function"`) and a `Probe`; give it a
`baseline` so the report compares ceilings. A non-HTTP suite is a `Suite`
in `scripts/bench/suites/<area>.py` whose runner returns `OpResult`s built
with `ops_runner.bench_op`. Register both in the package `__init__`.

## Reading the flags

`report.py` flags heuristics, each naming its threshold: success under
99.9 %, rate under 95 % of target, p99 over 10x p50, ceiling under 70 % of
the baseline, in-process RSS over 64 KiB per 10k, soak RSS over +25 %, ops
with errors. A flag is a question, not a verdict — confirm with a larger N.
