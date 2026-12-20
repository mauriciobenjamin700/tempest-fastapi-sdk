---
description: "Use to toggle features without redeploying with `FeatureFlags`; covers memory, env and Redis backends and the dependency that gates routes."
---

# Feature flags

Turn features on and off **without a redeploy**: gradual rollouts, kill-switches, beta behind a flag. The SDK ships a `FeatureFlags` service over pluggable backends (static env, runtime Redis, or both layered) plus a FastAPI dependency that gates routes.

!!! info "`FeatureFlags` and the backends come from `tempest-common`"
    `FeatureFlags` and the memory, env, Redis and composite backends are defined in [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/en/flags/) and re-exported from `tempest_fastapi_sdk.flags`. The `make_flag_dependency` dependency (FastAPI) stays in the SDK.

## Quick start

```python
import asyncio

from tempest_fastapi_sdk.flags import FeatureFlags, MemoryFeatureFlagBackend

flags = FeatureFlags(MemoryFeatureFlagBackend({"new_checkout": True}))


async def main() -> None:
    """Run this example."""
    if await flags.is_enabled("new_checkout"):
        ...                                                       # new path


asyncio.run(main())
```

`is_enabled(name)` returns the flag value, or the service `default` (`False`) when the flag is unset. Pass `default=True` per call to flip that locally. Toggle with `enable` / `disable` / `set`, and list everything with `all()`.

## Backends

| Backend | When to use |
| --- | --- |
| `MemoryFeatureFlagBackend(initial=...)` | Tests and dev (in-process). |
| `EnvFeatureFlagBackend(prefix="FEATURE_")` | **Static** config — `new_checkout` reads `FEATURE_NEW_CHECKOUT`. Read-only (`set` raises). |
| `RedisFeatureFlagBackend(redis_client, key="feature_flags")` | **Runtime** toggling, shared across replicas (one Redis hash). |
| `CompositeFeatureFlagBackend([redis, env])` | Layered: the Redis override beats the env default. |

!!! info "Values read as truthy"
    `1`, `true`, `yes`, `on`, `t`, `y` (case-insensitive) become `True`; anything else is `False`. Applies to both env and Redis.

### Production: Redis over env

The recommended pattern uses env as the static default (shipped with the deploy) and Redis as the runtime override (the team toggles without cutting a release):

```python
from redis.asyncio import Redis

from tempest_fastapi_sdk.flags import (
    CompositeFeatureFlagBackend,
    EnvFeatureFlagBackend,
    FeatureFlags,
    RedisFeatureFlagBackend,
)


def build_flags(redis: Redis) -> FeatureFlags:
    """Build the flags service with a Redis override over an env default.

    Args:
        redis (Redis): A connected async Redis client.

    Returns:
        FeatureFlags: The service ready to inject.
    """
    backend = CompositeFeatureFlagBackend(
        [
            RedisFeatureFlagBackend(redis, key="feature_flags"),  # runtime
            EnvFeatureFlagBackend(prefix="FEATURE_"),             # default
        ]
    )
    return FeatureFlags(backend)
```

## Gating a route

`make_flag_dependency(flags, name)` returns an async dependency that lets the route through only when the flag is on. Otherwise it raises an `AppException` in the SDK envelope — `404` by default, so the feature simply "doesn't exist":

```python
from fastapi import APIRouter, Depends

from tempest_fastapi_sdk.flags import make_flag_dependency

from src.api.dependencies.resources import get_flags

router = APIRouter()
flags = get_flags()


@router.get(
    "/checkout/v2",
    dependencies=[Depends(make_flag_dependency(flags, "new_checkout"))],
)
async def checkout_v2() -> dict[str, bool]:
    """Only answers while ``new_checkout`` is on."""
    return {"ok": True}
```

For a **kill-switch** on something legacy, invert the gate with `enabled=False` (the route answers only while the flag is off):

```python
from fastapi import APIRouter, Depends

from tempest_fastapi_sdk.flags import (
    EnvFeatureFlagBackend,
    FeatureFlags,
    make_flag_dependency,
)

flags = FeatureFlags(EnvFeatureFlagBackend())

router = APIRouter()


@router.get(
    "/legacy",
    dependencies=[
        Depends(make_flag_dependency(flags, "legacy_disabled", enabled=False)),
    ],
)
async def legacy() -> dict[str, bool]:
    """Stops answering the moment ``legacy_disabled`` is turned on."""
    return {"ok": True}
```

`status_code`, `detail` and `code` are configurable — use `status_code=403` to signal "exists but forbidden" instead of hiding it with `404`.

!!! note "The gate answers before FastAPI's error"
    FastAPI reads and decodes the body **before** it resolves dependencies. Left alone, a closed route would answer `422 json_invalid` to malformed JSON, `400` to a broken multipart body, `405` to a wrong method and `401` to an auth dependency declared before the gate — and each one reveals that the route exists. With `register_exception_handlers` installed, the `HTTPException` and `RequestValidationError` handlers check the matched route's gates first and answer the gate's error when one fails: a closed route answers the same `404` (or the configured `status_code`) whatever the body. With the flag on, FastAPI's errors go out as before.

## Recap

- `FeatureFlags(backend, default=False)` — `is_enabled` / `enable` / `disable` / `set` / `all`.
- Backends: `Memory` (dev), `Env` (static read-only), `Redis` (runtime), `Composite` (layered).
- `make_flag_dependency(flags, name, enabled=True, status_code=404)` gates routes.
- Redis override over an env default is the production pattern — toggle without a redeploy.
