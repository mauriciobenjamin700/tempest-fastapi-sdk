# Testing: the suite in parallel

Index: [Testing](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing.md).

## The suite in parallel — the `tempest test` default

With a throw-away database per test, the tests already share no state.
Running them serially is paying for one core while the rest of the machine
sits idle. So `tempest test` and `tempest check` spread the suite across the
cores with [pytest-xdist](https://pytest-xdist.readthedocs.io/) **by
default**.

First, what the suite needs — the `[tests]` extra brings `pytest`,
`pytest-asyncio` and `pytest-xdist` (the `tempest new` project already
declares `pytest-xdist` in its `dev` group):

```bash
uv add --dev "tempest-fastapi-sdk[tests]"
```

!!! info "The `tempest` gates need the `[cli]` extra"
    `lint`, `fix`, `format`, `fmt-check`, `type`, `test`, `check` and
    `pr-prompt` come from `[cli]`; with only `[cli-ops]` (the server one),
    they exit with code 2 pointing at `[cli]`. Install it with
    `uv add --dev "tempest-fastapi-sdk[cli]"` — details in
    [Installation → CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/installation.md#cli).

Then, the suite:

```bash
tempest test                     # -n auto: one worker per core
tempest test -w 4                # four workers
tempest test tests/api           # the target is still forwarded
tempest test --serial            # serially: for --lf / --ff or a debugger
tempest check                    # the full gate, with the test step in parallel
```

Underneath it becomes `pytest -n <workers> -p no:cacheprovider [target]`,
and pytest's exit code comes back untranslated. The pytest cache is off
because several workers writing `.pytest_cache` at once is a race that buys
nothing — and that cache is what `--lf` / `--ff` read, so those two need
`--serial`. `--workers` with `--serial` is a usage error (exit `2`).

!!! info "Parallel by default since `tempest-cli` 0.6.0"
    The `test` and `check` commands belong to
    [`tempest-cli`](https://pypi.org/project/tempest-cli/), which the SDK
    mounts on its own CLI, and the `[cli]` extra declares
    `tempest-cli>=0.7.0`. Up to 0.5, parallel needed `--fast`; the flag is
    still accepted and now means "require pytest-xdist".

!!! warning "One database per worker"
    Every test that builds the app runs its lifespan, which migrates the
    `DATABASE_URL` database. Two workers migrating the **same** SQLite file
    failed with `table alembic_version already exists`. The
    `tests/conftest.py` `tempest new` writes points each worker's
    `DATABASE_URL` at a file of its own, in a temporary directory — and, as a
    bonus, the suite never touches the project's `app.db`.

### Without pytest-xdist

The default asks **the very interpreter that will run pytest** whether it
can import `xdist`. When it cannot, it prints one line and runs serially
(measured output):

```console
$ tempest test
note: pytest-xdist is not installed in the environment pytest runs in (.venv/bin/pytest), so the suite runs serially. Install it with 'uv add --dev pytest-xdist' — or a bundle that carries it, 'uv add --dev "tempest-cli[tools]"' or 'uv add --dev "tempest-fastapi-sdk[tests]"' — to run it in parallel.
```

An explicit `--fast` requires the plugin: without it, the message names the
package and the exit code is `127`, with nothing run:

```console
$ tempest test --fast
error: --fast needs pytest-xdist, which is not installed in the environment pytest runs in (.venv/bin/pytest). Install it with 'uv add --dev pytest-xdist' — or a bundle that carries it, 'uv add --dev "tempest-cli[tools]"' or 'uv add --dev "tempest-fastapi-sdk[tests]"' — and retry, or pass --serial to run the suite serially.
```

### When to use it

- **Use it** on the suite that gates the merge — locally, before the push,
  and in CI. The gain grows with the suite: a service with 2678 tests on a
  12-core machine went from ~5 min to 1 min 28 s
  ([#328](https://github.com/mauriciobenjamin700/tempest-fastapi-sdk/issues/328)).
  This SDK's own suite, at 10 218 tests during the v0.302.0 development
  cycle (the number grows every release), on a machine with 6 physical cores
  and 12 threads, went from 2127 s serial to 411 s with `--fast` — about
  5.2x, measured over one run of each.
- **`auto` counts physical cores when `psutil` is installed** (pytest-xdist's
  rule): on the machine above, `auto` started 6 workers. Without `psutil` it
  counts logical CPUs. To use the threads, `-w logical`.
- **Skip it** to run one file or one test: starting the workers costs more
  than the test.

### A test that fails only in parallel

Parallelism exposes tests that depend on order or on an idle machine: two
tests writing the same file, the same port, a module-level global, or a fixed
`sleep` waiting for something that takes longer once every core is busy.
Before treating the failure as a regression, run the test **alone and
serially**:

```bash
tempest test "tests/test_scheduler.py::test_lease_expires"
```

- **It passes alone**: the defect is the test's isolation, not the change
  under review. Fix the test — a file under `tmp_path`, a free port, wait on a
  condition instead of a `sleep`.
- **It fails alone too**: it is a real regression.

!!! warning "The extra carries an inherited cap: `pytest<10`"
    `[tests]` declares no upper bound, but it inherits the ones in the
    `requires-dist` of what it brings: `pytest-asyncio` 1.4.0 requires
    `pytest<10,>=8.4`, and `pytest` itself requires `pluggy<2`. Every service
    here already depends on `pytest-asyncio`, so the cap is not new — it is
    now written down. `pytest-xdist` 3.8.0 (`execnet>=2.1`, `pytest>=7.0.0`)
    brings no cap.

!!! check "Recap"
    - A route test opens the lifespan with `app.router.lifespan_context(app)` and talks to the app through `ASGITransport`; the transport alone does not run the lifespan.
    - The environment is pinned before the app import, and the database is a temporary file per worker, not `:memory:`.
    - `dependency_overrides` swaps the LLM generator for `FakeStructuredBackend` in a route.
    - The `db` fixture builds an in-memory SQLite per test with `create_tables()` / `drop_tables()` — **no arguments**, they use `BaseModel.metadata` internally — for a repository test with no HTTP.
    - The `tempest_fastapi_sdk.testing` helpers (`make_test_database` / `make_test_session`) give ready-made fixtures when you don't need a full `AsyncDatabaseManager`.
    - `tempest test` runs the suite in parallel by default (`--serial` to turn it off), with one database per worker; a test that fails only there is checked by running it alone.

**Next step:** see the [database recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database.md) for the `BaseRepository` and migration patterns these tests exercise.
