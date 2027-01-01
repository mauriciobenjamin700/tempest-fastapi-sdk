---
description: "Use to check that private buckets deny anonymous reads and public ones allow them; covers the CLI, the startup gate and the readiness check."
---

# Storage: check private buckets

Use this when a bucket holds sensitive files (documents, contracts) served only
through presigned URLs. If the bucket policy on the store allows anonymous
reads, nothing fails: uploads work, the signed URL opens, and removing its query
string is enough to read the file with no signature.

The probe measures it on each bucket: it writes a small object to
`.tempest-probe/<uuid>`, fetches it **without a signature** from the same address
presigned URLs use, and deletes it, whether or not something failed on the way.

| Bucket | `200` with the object | `401` / `403` | Another answer, or none |
| --- | --- | --- | --- |
| private | exposed | ok | not verified |
| in `STORAGE_PUBLIC_BUCKETS` | ok | denied | not verified |

The probe covers every bucket the settings name:

- `STORAGE_DEFAULT_BUCKET`;
- the ones in `STORAGE_BUCKET_CREDENTIALS` and `STORAGE_PUBLIC_BUCKETS`;
- the ones in `STORAGE_VISIBILITY_BUCKETS`;
- `BACKUP_BUCKET`, with `BackupSettings` in the same class and `BACKUP_ENABLED=true`. It
  is always expected private.

!!! warning "One credential for every bucket? List the private ones"
    Without `STORAGE_BUCKET_CREDENTIALS`, nothing tells the SDK that the `documents`
    bucket exists, and it is left out of the check without notice. Declare it:
    `STORAGE_VISIBILITY_BUCKETS='["documents"]'`.

The default bucket is optional while you do not set it. If the service does not use
`uploads`, and writing to it answers `NoSuchBucket` or `AccessDenied`, its line comes out
as `skip` and does not fail. Set by you, or named in another variable, it is checked
again like the others.

A `200` with other content (a proxy's page, a SPA's `index.html`) counts as not
verified: it was not the bucket that answered.

## On deploy

Use the CLI as a gate. It exits 1 if any bucket is not ok:

```bash
tempest storage check --visibility                        # every bucket in the settings
tempest storage check --visibility -b documents -b images # just these
tempest storage check --expect-private --bucket documents # ignores STORAGE_PUBLIC_BUCKETS
tempest storage check --expect-public --bucket images
```

```text
error: bucket 'documents' (declared private): unsigned GET -> 200, anyone with an object's URL can read it without a signature
ok: bucket 'images' (declared public): unsigned GET -> 200, as declared
skip: bucket 'uploads' (declared private): unsigned GET -> no answer, not in use: writing the probe object failed with StorageException (AccessDenied)
```

## On startup

To make the service refuse to start, turn the flag on and call the check in the
`lifespan`:

```bash
ENV=production
STORAGE_PUBLIC_BUCKETS='["images"]'
STORAGE_VISIBILITY_BUCKETS='["documents"]'
STORAGE_VERIFY_VISIBILITY=true
```

```python
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_health_router
from tempest_fastapi_sdk.settings import EnvironmentSettings, StorageSettings
from tempest_fastapi_sdk.storage import make_bucket_visibility_check


class Settings(EnvironmentSettings, StorageSettings):
    """The service's settings."""


settings = Settings()
storage = settings.build_storage_client()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Check the buckets before serving traffic."""
    await storage.ensure_bucket("documents")
    await storage.ensure_bucket("images")
    await settings.verify_storage_visibility(storage)
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(
    make_health_router(
        checks={
            "storage_visibility": make_bucket_visibility_check(
                storage, **settings.visibility_kwargs()
            )
        }
    )
)
```

With `ENV=production`, an exposed private bucket raises `StorageVisibilityError`
and the service does not start. The other problems are logged at `ERROR` and do
not block the boot: a public bucket that denies reads, and a bucket that could
not be verified. A project created by `tempest new` with the `[s3]` extra already
has the call.

The readiness check is optional. It repeats the probe every 5 minutes
(`interval=`) and fails only for an exposed private bucket. Pass
`**settings.visibility_kwargs()`: without it the check knows only the client's buckets,
and the ones in `STORAGE_VISIBILITY_BUCKETS` and the backup one are left out.

!!! warning "The flag alone does nothing"
    `STORAGE_VERIFY_VISIBILITY=true` only matters if the app calls
    `verify_storage_visibility()`. With `STORAGE_BACKEND=local` or
    `STORAGE_ENABLED=false` the call probes nothing.

## Limits

What the probe needs and what it cannot see:

- The bucket's credential must be able to write and delete under
  `.tempest-probe/`. If the delete is refused, the object stays and its key is
  logged.
- The probe sees that prefix only. A policy that opens just `photos/*` passes.
- The server must reach the public endpoint. If it cannot, the bucket is reported
  as not verified.
- A `401` or `403` counts as a closed bucket, wherever it came from. If a proxy or
  WAF in front of the storage refused the request, the bucket may be open at another
  address: probe the direct address too.

## Recap

- An open private bucket raises no error; only an unsigned GET shows it.
- With a single credential, `STORAGE_VISIBILITY_BUCKETS` says which buckets are private.
- On deploy, `tempest storage check --visibility` exits 1 on a mismatch.
- On startup, `STORAGE_VERIFY_VISIBILITY=true` plus the call in the `lifespan`
  blocks a production boot with an exposed private bucket.
- The client and the `STORAGE_*` variables are in [Storage (S3)](storage.md).
