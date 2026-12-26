---
description: "Use to tell which bucket holds each path saved in the database, copy files between disk and S3, and find paths with no file; covers `StoredPathLayout` and `tempest storage copy`."
---

# Storage: copy, migrate and audit

The database keeps `/documents/id.pdf`. This page shows how to get the bucket
and the link of that path without writing the mapping by hand, how to move the
files from disk to S3 (and back), and how to find the path left without a file.

The core comes from [`tempest-common`](https://mauriciobenjamin700.github.io/tempest-common/)
and works over any `ObjectStorageClient`: `AsyncS3Client`,
`BucketRoutedS3Client` and `LocalObjectStorageClient`.

## Declaring the kinds of file

Use this when a table keeps a path and the code has to know which bucket it is
in and whether it is public. Declare each kind once:

```python
# src/core/storage.py
from tempest_fastapi_sdk.storage import StoredPathKind, StoredPathLayout

from src.core.settings import settings

layout: StoredPathLayout = StoredPathLayout(
    settings.build_storage_client(),
    {
        "images": StoredPathKind(
            path_prefix="/images/",
            bucket="images",
            public_base_url="https://cdn.example.com/images",
        ),
        "documents": StoredPathKind(path_prefix="/documents/", bucket="documents"),
    },
)
```

`path_prefix` is how the path saved in the database starts. With
`public_base_url` the kind is public; without it, it is private and only opens
with a signed link.

Without a CDN, the public URL is the storage's own. List the bucket in
`STORAGE_PUBLIC_BUCKETS` and let the settings build the layout *(v1.15.0+)*:

```python
from tempest_fastapi_sdk.settings import StorageSettings
from tempest_fastapi_sdk.storage import StoredPathKind, StoredPathLayout

settings: StorageSettings = StorageSettings(
    STORAGE_PUBLIC_ENDPOINT="https://storage.example.com",
    STORAGE_PUBLIC_BUCKETS=["images"],
)
layout: StoredPathLayout = settings.build_stored_path_layout(
    {"images": StoredPathKind(path_prefix="/images/", bucket="images")}
)
print(layout.public_url("/images/ana.png"))
```

```text
https://storage.example.com/images/ana.png
```

The address is the one of the presigned URLs. To get it alone, call
`settings.storage_public_bucket_url("images")`. With `STORAGE_BACKEND=local` the
answer is `None` and the kind stays private. A `public_base_url` you declared is
never replaced.

Now the path answers by itself:

```python
import asyncio
from datetime import timedelta

from src.core.storage import layout


async def main() -> None:
    """Save a document and ask about it."""
    await layout.ensure_buckets()
    path: str = await layout.save("documents", b"%PDF-1.7", "application/pdf")
    print(path)
    print(layout.bucket_of(path), layout.key_of(path))
    print(await layout.link(path, timedelta(minutes=10)))
    print(layout.public_url("/images/ana.png"))
    print(await layout.find_missing([path, "/images/ana.png"]))


asyncio.run(main())
```

```text
/documents/b084ddcbf4824eceb800de074d00ea0c.pdf
documents b084ddcbf4824eceb800de074d00ea0c.pdf
http://127.0.0.1:9000/documents/b084ddcbf4824eceb800de074d00ea0c.pdf?X-Amz-Algorithm=...
https://cdn.example.com/images/ana.png
['/images/ana.png']
```

- `ensure_buckets()` creates the missing buckets. Call it when the service
  starts.
- `save()` returns the path to write in the column.
- `link()` is for a private kind; `public_url()`, for a public one. Asking for
  the public URL of a private kind raises `ValueError`.
- `find_missing()` lists each bucket **once**, however many paths there are.
- A column that also holds outside values, such as the photo of a login
  provider: `find_kind(path)` returns `None` instead of raising, and
  `find_missing(paths, skip_unmatched=True)` leaves that value out.
- An unsafe key, such as `/documents/../x`, raises `ValueError`.

!!! warning "`ensure_buckets()` does not open the bucket"
    It sets no access policy. Making the bucket behind `public_base_url` public
    is up to whoever runs the store.

## Copying between disk and S3

Use this when the project changes backends. The database keeps the key, not the
URL, so copying the objects and switching `STORAGE_BACKEND` is the whole
migration.

```console
$ tempest storage copy s3:documents local:documents --dry-run
s3:documents -> local:documents
would copy 1 object(s), 8 byte(s); skipped 0 already at the target
  b084ddcbf4824eceb800de074d00ea0c.pdf
$ tempest storage copy s3:documents local:documents
s3:documents -> local:documents
copied 1 object(s), 8 byte(s); skipped 0 already at the target
  b084ddcbf4824eceb800de074d00ea0c.pdf
$ tempest storage copy s3:documents local:documents
s3:documents -> local:documents
copied 0 object(s), 0 byte(s); skipped 1 already at the target
```

Source and target are always explicit: `s3`, `local`, `s3:<bucket>` or
`local:<bucket>`. Without a bucket, `STORAGE_DEFAULT_BUCKET` is used. `s3` reads
the `STORAGE_*` variables and `local` the `STORAGE_LOCAL_*` ones, whatever
`STORAGE_BACKEND` says.

!!! info "No credential on the command line"
    Endpoint, key and secret come from the project's settings. The command only
    accepts the name of the backend and of the bucket, so no secret ends up in
    the shell history.

What the copy guarantees:

- the source is only read;
- each object is read back from the target and compared by SHA-256; if it
  differs, the command exits with code 1, names the key, and the bad copy is
  deleted;
- `Content-Type` and user metadata go along;
- running it again picks up where it stopped: a key already at the target with
  the same size is skipped;
- a large object never sits whole in memory.

| Option | What it does |
| --- | --- |
| `--dry-run` | compares both sides and writes nothing, not even the bucket |
| `--prefix` / `-p` | only the keys starting with this |
| `--compare-content` | skips only what has the same bytes, not just the same size; reads both sides |

!!! tip "One bucket at a time"
    With several buckets, run it once for each. Two `s3` sides are the same
    server; to copy between two servers, use the function with two
    `AsyncS3Client`s.

!!! warning "A file rewritten with the same size"
    The default test is the size. If a file was replaced by another of the same
    size between two runs, use `--compare-content`. Do the same if the previous
    process was killed in the middle of an object.

### In code

The same, without the CLI:

```python
import asyncio

from tempest_fastapi_sdk.storage import (
    AsyncS3Client,
    LocalObjectStorageClient,
    StorageCopyReport,
    copy_storage,
)

from src.core.settings import settings


async def main() -> None:
    """Show what would be copied from disk to S3."""
    source = LocalObjectStorageClient(**settings.local_storage_kwargs())
    async with AsyncS3Client(**settings.storage_kwargs()) as target:
        report: StorageCopyReport = await copy_storage(source, target, dry_run=True)
    print(report.render())


asyncio.run(main())
```

A mismatch raises `StorageIntegrityException`, with the key in `failed_keys`.

## Migrating a plain folder

Use this when the files were written straight to disk, without the SDK's
client. The key is the path relative to the folder and the `Content-Type` comes
from the file name:

```console
$ tempest storage migrate-dir legacy s3:documents
legacy -> s3:documents
copied 2 object(s), 5 byte(s); skipped 0 already at the target
  2026/a.txt
  b.txt
```

It is the same copy, with the same options and guarantees. Symbolic links are
not followed.

!!! note "The folder of `LocalObjectStorageClient` is another thing"
    `STORAGE_LOCAL_DIR` has a layout of its own, with metadata and maybe
    encryption. For that one, use `tempest storage copy local ...`.
    `migrate-dir` refuses to copy the store into itself.

## Auditing the paths in the database

Use this after a migration, or in a periodic job, to find rows that point to a
file that does not exist:

```console
$ tempest storage audit --layout src.core.storage:layout \
    --column src.db.models:UserModel.photo_path \
    --column src.db.models:UserModel.document_path
missing /images/ana.png
unmatched /avatars/x.png
s3: 2 path(s) checked, 1 missing, 1 unmatched
```

- `missing`: the object is not in the bucket.
- `unmatched`: no declared kind resolves the path.

`--layout` takes the `StoredPathLayout`, a `dict` of `StoredPathKind`, or a
zero-argument function returning one of them. Only the declaration is used: the
command builds its own client. `--column` may be repeated, and `NULL` or empty
text does not count. The database is the one in `DATABASE_URL`.

The command only reads. It exits with code 1 if it found a path of either type,
so it works as a check in a script.

!!! tip "Check before you flip the switch"
    `--store local` or `--store s3` picks where to look. Copy, audit the target,
    and only then change `STORAGE_BACKEND`.

## Recap

- `StoredPathLayout` gives the bucket, the key and the link of a saved path.
- `tempest storage copy <source> <target>` copies a bucket, checking every
  object; run it with `--dry-run` first.
- `tempest storage migrate-dir <folder> <target>` does the same with a folder.
- `tempest storage audit` lists the paths in the database without a file.
- To switch backends without changing the code that stores and serves, see
  [File store](file-store.md); for the on-disk client,
  [Storage on local disk](local-storage.md).
