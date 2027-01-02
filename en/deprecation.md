# Deprecation policy

When a minor or patch release of the SDK renames or removes a public name, the old name **keeps working** for at least **10 minor releases**, emitting a `TempestDeprecationWarning` that names the replacement and the version that removes the old one — always the next major. A **major** release is different: it breaks directly, with no alias and no warning period of its own.

This page shows what you see when you use a deprecated name, how to turn the warning into an error in your suite and how to silence it while you migrate.

## The rule

- **In 0.x**, renaming or removing a public name (class, function, constant, parameter) kept the old name in place, resolving to the new one, until 1.0.0.
- **After 1.0**, the same rule in a minor or patch: the old name stays, resolving to the new one, for at least 10 minor releases, and leaves only in the next major (`removed_in` is always `X.0.0`). A major release also counts as a full window.
- **The major itself breaks directly.** What it renames or removes without having warned first gets no alias: the old name stops existing in that version, and its migration guide says what to change. That is how 1.0.0 swapped the MinIO names for S3.
- Using a deprecated name emits `TempestDeprecationWarning`, with the new name and the removal version in the message.
- The removal happens in the announced version. The SDK's suite fails when the current version reaches it and the name is still there.
- Every CHANGELOG entry that breaks compatibility (prose marked **Quebra**) carries a **Migração:** line saying what to change in your code.

!!! warning "Recorded exceptions: 1.14.0, 1.24.0 and 1.25.0"
    1.14.0 changed the behaviour of queues and tasks in a minor release, with no warning period, when their code was swapped for the `tempest-workers` package. No name left and no import changes. The reason and the steps are in [Migration 1.14](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-14.md).

    1.24.0 closed the types the settings `*_kwargs()` return. Only the type checker complains, in code that subclasses them or swaps them for a type of its own. See [Migration 1.24](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-24.md).

    1.25.0 closed `EndpointDoc` and gave it the `tags` and `include_in_schema` keys. Only the type checker complains. See [Migration 1.25](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-25.md).

!!! info "1.0.0 removed everything 0.x deprecated"
    During 0.x nothing left: every removal version was 1.0.0. 1.0.0 deleted at once the root names outside the core, the `CPF`/`CNPJ`/`CPFOrCNPJ`/`PhoneBR`/`CEP` aliases, `AsyncBrokerManager`, `test_database`/`test_session`, `MinIOSettings` and the `MINIO_*` variables. In the same release it renamed the MinIO names to S3 (`AsyncMinIOClient` → `AsyncS3Client`, `[minio]` → `[s3]` and the rest) with no alias — table in [MinIO → S3](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-0.md#minio-s3). What to change in each case is in the [1.0 migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-0.md). What is deprecated today is [in the table below](#deprecated-today).

## Deprecated today

The names that still work and warn, with the version that removes them. All of them are imported from `tempest_fastapi_sdk.core`:

| Old name | Use | Since | Removed in |
| --- | --- | --- | --- |
| `OAUTH_CALLBACK_QUERY_KEYS` | `CREDENTIAL_QUERY_KEYS` | 1.10.0 | 2.0.0 |
| `OAUTH_CALLBACK_QUERY_PATTERN` | `CREDENTIAL_QUERY_PATTERN` | 1.10.0 | 2.0.0 |

## What you see

A deprecated name warns at **your** line, not inside the SDK, and the message says since when, in which version it leaves and what to use instead. This is how 0.392.0 warned when importing from the root a name 1.0.0 removed (`from tempest_fastapi_sdk import BaseModel, PasswordUtils` on line 1 of an `app.py`):

```text
app.py:1: TempestDeprecationWarning: tempest_fastapi_sdk.PasswordUtils is deprecated since 0.392.0 and is removed in 1.0.0; use tempest_fastapi_sdk.utils.PasswordUtils instead. Import it with: from tempest_fastapi_sdk.utils import PasswordUtils
  from tempest_fastapi_sdk import BaseModel, PasswordUtils
```

!!! warning "Outside `__main__` Python hides the warning"
    `TempestDeprecationWarning` subclasses `DeprecationWarning`, and Python's default filter only shows a `DeprecationWarning` raised in `__main__` itself. The same call inside an imported module prints nothing under `python run.py`; with `python -W default run.py` it shows. pytest shows all of them in the `warnings summary`, so your suite is where you will see them.

## Turn it into an error in your suite

The safest way not to be caught by a removal is to make your suite fail on the first use of a deprecated SDK name. In your service's `pyproject.toml`:

```toml
[tool.pytest.ini_options]
filterwarnings = [
    "error::tempest_fastapi_sdk.core.TempestDeprecationWarning",
]
```

With that, a test that uses a deprecated name fails with `TempestDeprecationWarning` instead of passing with a line in the summary. Because the category belongs to the SDK, the filter does not catch other libraries' deprecations.

## Silence it while you migrate

If you need time, silence **only** the SDK's deprecations, not every `DeprecationWarning`:

```python
import warnings

from tempest_fastapi_sdk.core import TempestDeprecationWarning


def main() -> None:
    warnings.filterwarnings("ignore", category=TempestDeprecationWarning)
    print("SDK deprecations silenced")


if __name__ == "__main__":
    main()
```

In the suite, the equivalent is
`"ignore::tempest_fastapi_sdk.core.TempestDeprecationWarning"` in `filterwarnings`.

!!! tip "Silencing does not postpone the removal"
    The name goes away in the version the message announces. Silencing only moves the warning out of the way; note the version and migrate before it.

## Environment variables

A renamed environment variable follows the same window: the old name keeps being read, with a warning, until the announced version. When it leaves, setting it does not fall silently back to the field's default: building the settings raises `SettingsError` with the new name (`REMOVED_ENV_VARS`). That is what 1.0.0 did with the `MINIO_*` names of `StorageSettings`; the same mechanism serves your service, in [Rename environment variables](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/env-migration.md).

## For SDK contributors

Every deprecation is an entry of `DEPRECATIONS` in `tempest_fastapi_sdk/core/deprecation.py`, with the module, the old name, the new one, the release that deprecated it (`since`) and the one that removes it (`removed_in`). The helpers refuse a name that is not registered:

- `deprecated_module_getattr(__name__, globals())` becomes the `__getattr__` of the module that lost the name: the old name resolves to the new one and warns once per process.
- `@renamed_parameter("old")` accepts the parameter under the old name, warns and forwards it under the new one; passing both raises `TypeError`.
- `warn_deprecated(find_deprecation(...))` serves an old name that is still defined in code.

The `tests/test_deprecation_registry_guard.py` guard fails when the SDK version reaches an entry's `removed_in`, when the window is shorter than 10 minors, when `removed_in` is not a major (`X.0.0`), when a name does not resolve, and when the root resolves any name outside the core. `tests/test_changelog_migration_guard.py` fails when an `[Unreleased]` entry marked **Quebra** has no **Migração:** line.

## Recap

- A public name renamed or removed in a minor keeps working for at least 10 minors and leaves in the next major.
- The major breaks directly, with no alias; its migration guide says what to change.
- The warning is `TempestDeprecationWarning`, a `DeprecationWarning` subclass, with the new name and the removal version.
- `error::tempest_fastapi_sdk.core.TempestDeprecationWarning` in `filterwarnings` makes your suite fail on the first use.
- `warnings.filterwarnings("ignore", category=TempestDeprecationWarning)` silences only the SDK.
- Every break in the CHANGELOG carries a **Migração:** line.
- 1.0.0 removed everything 0.x deprecated; the [1.0 migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-0.md) says what to change.
