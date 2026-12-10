---
description: "Use to know how long a deprecated SDK name keeps working; shows the TempestDeprecationWarning, how to turn it into an error and how to silence it."
---

# Deprecation policy

When the SDK renames or removes a public name, the old name **keeps working** for at least **10 minor releases**, emitting a `TempestDeprecationWarning` that names the replacement and the version that removes the old name. Only in that version is the name deleted.

This page shows what you see when you use a deprecated name, how to turn the warning into an error in your test suite, and how to silence it while you migrate.

## The rule

- Renaming or removing a public name (class, function, constant, parameter) leaves the old name in place, resolving to the new one.
- Using the old name emits `TempestDeprecationWarning`, with the replacement and the removal version in the message.
- At least 10 minor releases separate the release that deprecates from the one that removes. A major release also counts as a full window.
- **Nothing is removed before 1.0.0.** While the SDK is on 0.x, every removal version is 1.0.0: a minor release never deletes a name you import.
- Removal happens in the announced version. The SDK's own suite fails when the current version reaches it and the name is still there.
- Every CHANGELOG entry that breaks compatibility (prose marked **Quebra**) carries a **Migração:** line saying what to change in your code.

!!! info "Names deprecated before the policy"
    `test_database`, `test_session` (from `tempest_fastapi_sdk.testing`) and `MinIOSettings` (from `tempest_fastapi_sdk.settings`) have been deprecated since 0.309.0. The suffix-less aliases `CPF`, `CNPJ`, `CPFOrCNPJ`, `PhoneBR`, `CEP` (from `tempest_fastapi_sdk.utils`) and `AsyncBrokerManager` (from `tempest_fastapi_sdk.queue`) worked silently and started warning in 0.390.0. All of them are removed in **1.0.0**; so are the `MINIO_*` environment variables.

## What you see

A service that still calls the old name:

```python
from tempest_fastapi_sdk.testing import test_database


def main() -> None:
    test_database()


if __name__ == "__main__":
    main()
```

Running `python app.py`:

```text
app.py:5: TempestDeprecationWarning: tempest_fastapi_sdk.testing.test_database is deprecated since 0.309.0 and is removed in 1.0.0; use tempest_fastapi_sdk.testing.make_test_database instead. It was renamed because pytest collects any imported callable whose name starts with 'test' as a phantom test.
  test_database()
```

The warning points at **your** line (`app.py:5`), not inside the SDK, and says three things: since when the name is deprecated, which version removes it, and what to use instead.

!!! warning "Outside `__main__`, Python hides the warning"
    `TempestDeprecationWarning` subclasses `DeprecationWarning`, and Python's default filter only shows a `DeprecationWarning` raised in `__main__` itself. The same call inside an imported module (`lib.py`) prints nothing under `python run.py`; with `python -W default run.py` it shows up. pytest lists every one in its `warnings summary`, so your test suite is where you will see them.

## Turn it into an error in your suite

The safest way not to be caught by a removal is to make your suite fail on the first use of a deprecated SDK name. In your service's `pyproject.toml`:

```toml
[tool.pytest.ini_options]
filterwarnings = [
    "error::tempest_fastapi_sdk.core.TempestDeprecationWarning",
]
```

With that, a test that calls `test_database()` fails with `TempestDeprecationWarning` instead of passing with a line in the summary. Because the category belongs to the SDK, the filter does not catch other libraries' deprecations.

## Silence it while you migrate

If you need time, silence **only** the SDK's deprecations, not every `DeprecationWarning`:

```python
import warnings

from tempest_fastapi_sdk.core import TempestDeprecationWarning
from tempest_fastapi_sdk.testing import test_database


def main() -> None:
    warnings.filterwarnings("ignore", category=TempestDeprecationWarning)
    test_database()
    print("sem aviso")


if __name__ == "__main__":
    main()
```

The output is only `sem aviso`. In the suite, the equivalent is
`"ignore::tempest_fastapi_sdk.core.TempestDeprecationWarning"` in `filterwarnings`.

!!! tip "Silencing does not postpone the removal"
    The name goes away in the version the message announces. Silencing only moves the warning out of sight; note the version and migrate before it.

## The root in 1.0

In 1.0.0 the `tempest_fastapi_sdk` root keeps only the **core**, the way FastAPI does with `from fastapi import FastAPI, APIRouter, Depends`. Everything else comes from the subpackage of its domain. Use this section to know what stays at the root and how to change your imports before 1.0.0.

The core is 16 names:

| For | Names |
| --- | --- |
| Application | `TempestAPIRouter`, `register_exception_handlers`, `run_server` |
| Layers | `BaseModel`, `BaseRepository`, `BaseService`, `BaseController`, `Controller` |
| Schemas | `BaseSchema`, `BaseResponseSchema` |
| Database | `AsyncDatabaseManager` |
| Exceptions | `AppException`, `NotFoundException`, `ConflictException`, `ForbiddenException`, `UnauthorizedException` |

```python
from tempest_fastapi_sdk import BaseRepository, BaseService, NotFoundException
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.utils import PasswordUtils
```

Since 0.392.0, `from tempest_fastapi_sdk import X` with `X` outside the core **keeps working** and returns the same object as `tempest_fastapi_sdk.<subpackage>.X`, but emits `TempestDeprecationWarning` with the new import. The root's `__all__` already holds only the core (plus `__version__`), so `from tempest_fastapi_sdk import *` does not warn. Your type checker keeps accepting the old import until 1.0.0 (`tests/core/test_root_deprecation.py` runs `mypy --strict` over it).

An `app.py` that imports one name of each kind on its first line, `from tempest_fastapi_sdk import BaseModel, PasswordUtils`, and prints `BaseModel.__name__` and `PasswordUtils.__name__` inside `main()`.

Running `python app.py` (0.392.0):

```text
app.py:1: TempestDeprecationWarning: tempest_fastapi_sdk.PasswordUtils is deprecated since 0.392.0 and is removed in 1.0.0; use tempest_fastapi_sdk.utils.PasswordUtils instead. Import it with: from tempest_fastapi_sdk.utils import PasswordUtils
  from tempest_fastapi_sdk import BaseModel, PasswordUtils
BaseModel PasswordUtils
```

`BaseModel` is core and does not warn; `PasswordUtils` warns once and names the line to write instead.

### Migrating the imports

1. Find the affected imports by running your suite with the SDK's deprecations as errors:

    ```bash
    uv run pytest -W error::tempest_fastapi_sdk.core.TempestDeprecationWarning
    ```

    Every module that imports a non-core name from the root stops at collection with the message above, which already carries the right import.

2. Replace each import with the one the message gives, leaving only the core at the root:

    ```diff
    -from tempest_fastapi_sdk import BaseModel, PasswordUtils
    +from tempest_fastapi_sdk import BaseModel
    +from tempest_fastapi_sdk.utils import PasswordUtils
    ```

3. Keep the `error::tempest_fastapi_sdk.core.TempestDeprecationWarning` filter in your `pyproject.toml` `filterwarnings`, so a new root import does not come back.

!!! tip "Where each name lives"
    The reference's [Top-level surface](../../reference/top/) lists the core and, for every other root name, the subpackage to import it from.

## For SDK contributors

Every deprecation is one entry of `DEPRECATIONS` in `tempest_fastapi_sdk/core/deprecation.py`, with the module, the old name, the new one, the release that deprecated it (`since`) and the one that removes it (`removed_in`). The helpers refuse a name that is not registered:

- `deprecated_module_getattr(__name__, globals())` becomes the `__getattr__` of the module that lost the name: the old name resolves to the new one and warns once per process.
- `@renamed_parameter("old")` accepts the parameter under its old name, warns, and forwards it under the new name; passing both raises `TypeError`.
- `warn_deprecated(find_deprecation(...))` serves an old name that is still defined in code, like `test_database`.
- The root names outside the core are not written one by one: `root_export_deprecations()` derives one entry per name from the root's name map (`tempest_fastapi_sdk/_root_exports.py`), and `tests/test_root_import_guard.py` fails when a module, test, template or doc of this repository imports one of them from the root.

The `tests/test_deprecation_registry_guard.py` guard fails when the SDK version reaches an entry's `removed_in`, when the window is shorter than 10 minors, when an entry removes in a 0.x version, or when one of the names does not resolve. `tests/test_changelog_migration_guard.py` fails when an `[Unreleased]` entry marked **Quebra** has no **Migração:** line.

## Recap

- A renamed or removed public name keeps working for at least 10 minors, and nothing is removed before 1.0.0.
- The warning is `TempestDeprecationWarning`, a `DeprecationWarning` subclass, naming the replacement and the removal version.
- `error::tempest_fastapi_sdk.core.TempestDeprecationWarning` in `filterwarnings` makes your suite fail on the first use.
- `warnings.filterwarnings("ignore", category=TempestDeprecationWarning)` silences only the SDK.
- Every break in the CHANGELOG carries a **Migração:** line.
- In 1.0.0 the root keeps only the 16-name core; since 0.392.0 every other root name warns with its subpackage import.
