# Testing

Use this page to build the suite of a service on the SDK: pytest +
pytest-asyncio + `httpx.AsyncClient`, with the app's lifespan running, a real
login and the LLM swapped for a fake.

!!! note "`from src... import` from any folder under `tests/`"
    The `pyproject.toml` that `tempest new` writes carries `pythonpath = ["."]` under `[tool.pytest.ini_options]`. Without it, pytest puts the first folder **without** an `__init__.py` above the test file on `sys.path`: `tests/repositories/test_user.py` with no `tests/repositories/__init__.py`, or `pytest tests/repositories`, fails at collection with `ModuleNotFoundError: No module named 'src'`. A project generated before 0.323.0 gets the line by hand:

    ```toml
    [tool.pytest.ini_options]
    asyncio_mode = "auto"
    pythonpath = ["."]
    testpaths = ["tests"]
    ```

Each topic lives in a subpage; the order below is the recommended reading path.

## Where each task lives

| Subpage | What it solves |
| --- | --- |
| [App, login and fakes](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing/app.md) | Run the app in a test, real login, a fake LLM in a route, the error envelope and the documentation against the routes. |
| [Database, helpers and factories](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing/database.md) | Repositories against SQLite, the `testing` helpers, overlapping sessions and model factories. |
| [The suite in parallel](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing/parallel.md) | The suite spread across cores by `tempest test`, one database per worker, and the test that only fails there. |

## Recap

- The suite is pytest + pytest-asyncio + `httpx.AsyncClient`, never touching
  the production database: a route test runs the lifespan over SQLite in a
  temporary file, a repository test uses in-memory SQLite.
- Signup → login → `/auth/me` runs through the real `make_auth_router`; the
  `auth_headers` fixture hands the header to your protected routes.
- Shared fixtures live in your project's `conftest.py` — the SDK ships the
  helpers, not the fixtures, so production runtimes never need `pytest` to be
  importable.
- `create_test_engine`, `make_test_database` and `make_test_session` cover the case where
  you do not want a whole `AsyncDatabaseManager` (no `lifespan`, no health
  probes) — and they check foreign keys, so the test seeds the parent before
  the child.
- Overlapping sessions (`gather`, a task beside the test, two requests in
  flight) need file SQLite under `tmp_path`: in memory they all share one
  connection and are not isolated.
- `ModelFactory` + `seq` remove the required-field boilerplate: declare the
  defaults once, override per test, and the row index reaches the callable so a
  unique column stays unique across `create_many`.
- An endpoint test boots the app with `AsyncClient` and swaps dependencies
  through `dependency_overrides` — the same seam where a [fake »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/fakes.md)
  goes in place of the real provider, such as `FakeStructuredBackend` in place
  of `OllamaGenerator`.
- `tempest test` (and `tempest check`) spreads the suite across the cores
  with the pytest-xdist of the `[tests]` extra, by default; a test that fails
  only in parallel is an isolation problem until it runs alone and fails too.
