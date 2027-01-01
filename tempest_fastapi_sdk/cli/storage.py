"""``tempest storage`` — inspect and move objects in the project's bucket.

Everything here goes through ``AsyncS3Client(**settings.storage_kwargs())``,
so the endpoint, credentials, region and — importantly — the *public*
endpoint used to sign URLs are the ones the service uses. A presigned URL
produced with the internal endpoint is valid and useless: the browser it
is handed to cannot resolve ``minio:9000``. With
``STORAGE_BUCKET_CREDENTIALS`` set the client is the
``BucketRoutedS3Client`` the service builds, so ``--bucket documents``
is signed with the documents key.

``encrypt-local`` and ``reencrypt-local`` act on the local backend instead,
through ``LocalObjectStorageClient(**settings.local_storage_kwargs())``: they
migrate the files under ``STORAGE_LOCAL_DIR`` to the encryption at rest that
``STORAGE_LOCAL_ENCRYPTION_KEYS`` switches on.

``copy``, ``migrate-dir`` and ``audit`` name the backend they act on and live
in ``_storage_transfer``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from tempest_fastapi_sdk.cli._storage_store import (
    _client_kwargs,
    _local_kwargs,
    error_reason,
    visibility_kwargs,
)
from tempest_fastapi_sdk.cli._storage_transfer import (
    storage_audit,
    storage_copy,
    storage_migrate_dir,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from tempest_fastapi_sdk.storage import BucketVisibilityReport

storage_app: typer.Typer = typer.Typer(
    name="storage",
    help="Inspect and move objects in the configured object store.",
    no_args_is_help=True,
)

_BUCKET_OPTION: Any = typer.Option(
    "",
    "--bucket",
    "-b",
    help="Bucket to act on. Defaults to STORAGE_DEFAULT_BUCKET.",
)


def _run(operation: Callable[[Any], Awaitable[Any]]) -> Any:
    """Run ``operation`` against a client built from the settings.

    Args:
        operation (Callable[[Any], Awaitable[Any]]): Coroutine function
            taking the client.

    Returns:
        Any: Whatever ``operation`` returned.

    Raises:
        typer.Exit: Exit code 2 when the ``[s3]`` extra is missing;
            code 1 when the store refuses the call, carrying its own
            message (``NoSuchBucket`` names the fix, "failed" does not):
            for a translated ``StorageException`` with an ``s3_code``,
            the chained ``S3Error`` is printed, since the envelope message
            alone hides the code on purpose.
    """
    kwargs = _client_kwargs()

    async def _call() -> Any:
        from tempest_fastapi_sdk.storage import (
            AsyncS3Client,
            BucketRoutedS3Client,
        )

        client_class: type[AsyncS3Client] = (
            BucketRoutedS3Client if "bucket_credentials" in kwargs else AsyncS3Client
        )
        async with client_class(**kwargs) as client:
            return await operation(client)

    try:
        return asyncio.run(_call())
    except ImportError as exc:
        typer.echo(
            "error: the object store needs the [s3] extra. Install it: "
            'uv add "tempest-fastapi-sdk[s3]".',
            err=True,
        )
        raise typer.Exit(2) from exc
    except Exception as exc:
        typer.echo(f"error: {kwargs['endpoint']} — {error_reason(exc)}", err=True)
        raise typer.Exit(1) from exc


def _rewrite_local(bucket: str, prefix: str, *, rotate: bool) -> dict[str, int]:
    """Run the local store's migration over one bucket or all of them.

    Args:
        bucket (str): Bucket to act on; empty for every bucket on disk.
        prefix (str): Key prefix.
        rotate (bool): ``True`` runs ``reencrypt``; ``False`` runs
            ``encrypt_existing``.

    Returns:
        dict[str, int]: Objects rewritten, per bucket.

    Raises:
        typer.Exit: Exit code 2 when ``STORAGE_LOCAL_ENCRYPTION_KEYS`` is
            empty or the ``[storage-encryption]`` extra is missing;
            code 1 when an object fails, carrying the error.
    """
    kwargs = _local_kwargs()
    if not kwargs.get("encryption_keys"):
        typer.echo(
            "error: STORAGE_LOCAL_ENCRYPTION_KEYS is empty — there is no key "
            "to encrypt with.",
            err=True,
        )
        raise typer.Exit(2)

    async def _call() -> dict[str, int]:
        from tempest_fastapi_sdk.storage import LocalObjectStorageClient

        client = LocalObjectStorageClient(**kwargs)
        buckets = [bucket] if bucket else await client.list_buckets()
        done: dict[str, int] = {}
        for name in buckets:
            if rotate:
                done[name] = await client.reencrypt(prefix, bucket=name)
            else:
                done[name] = await client.encrypt_existing(prefix, bucket=name)
        return done

    try:
        return asyncio.run(_call())
    except ImportError as exc:
        typer.echo(
            "error: encrypting the local store needs the [storage-encryption] "
            'extra. Install it: uv add "tempest-fastapi-sdk[storage-encryption]".',
            err=True,
        )
        raise typer.Exit(2) from exc
    except Exception as exc:
        typer.echo(f"error: {type(exc).__name__}: {exc}", err=True)
        raise typer.Exit(1) from exc


_LOCAL_BUCKET_OPTION: Any = typer.Option(
    "",
    "--bucket",
    "-b",
    help="Bucket to act on. Defaults to every bucket under STORAGE_LOCAL_DIR.",
)


@storage_app.command("encrypt-local")
def storage_encrypt_local(
    prefix: str = typer.Argument("", help="Key prefix. Empty covers every key."),
    bucket: str = _LOCAL_BUCKET_OPTION,
) -> None:
    """Encrypt the plaintext files of the local store with the first key.

    The migration of a volume written before STORAGE_LOCAL_ENCRYPTION_KEYS
    was set. Idempotent: a file that is already encrypted is skipped, so it
    is safe to run again after an interruption. Run it while nothing
    writes to the store.
    """
    for name, count in _rewrite_local(bucket, prefix, rotate=False).items():
        typer.echo(f"{name}: {count} object(s) encrypted")


@storage_app.command("reencrypt-local")
def storage_reencrypt_local(
    prefix: str = typer.Argument("", help="Key prefix. Empty covers every key."),
    bucket: str = _LOCAL_BUCKET_OPTION,
) -> None:
    """Rewrite files sealed with an older key under the first key.

    The second half of a key rotation: put the new key first in
    STORAGE_LOCAL_ENCRYPTION_KEYS, keep the old one, run this, then drop
    the old key. Idempotent: a file already under the first key is skipped.
    """
    for name, count in _rewrite_local(bucket, prefix, rotate=True).items():
        typer.echo(f"{name}: {count} object(s) re-encrypted")


def _check_visibility(buckets: list[str], expect_public: bool | None) -> None:
    """Probe buckets for anonymous reads and print one line for each.

    Args:
        buckets (list[str]): Buckets to probe; empty for every one the
            settings name, or for the default one when ``expect_public`` is
            given.
        expect_public (bool | None): The visibility to require instead of
            what ``STORAGE_PUBLIC_BUCKETS`` declares.

    Raises:
        typer.Exit: Exit code 1 when a bucket does not answer as expected,
            or could not be verified.
    """
    from tempest_fastapi_sdk.storage import (
        BucketVisibilityOutcomeEnum,
        verify_bucket_visibility,
    )

    kwargs = _client_kwargs()
    expected = visibility_kwargs()
    if expect_public is not None:
        buckets = buckets or [kwargs["default_bucket"]]
        expected["public_buckets"] = buckets if expect_public else []
    if buckets:
        expected["buckets"] = buckets
        expected["optional_buckets"] = []
    reports: list[BucketVisibilityReport] = _run(
        lambda client: verify_bucket_visibility(client, **expected)
    )
    for report in reports:
        label = "ok" if report.ok else "error"
        if report.outcome is BucketVisibilityOutcomeEnum.UNUSED:
            label = "skip"
        typer.echo(f"{label}: {report}", err=not report.ok)
    if not all(report.ok for report in reports):
        raise typer.Exit(1)


@storage_app.command("check")
def storage_check(
    buckets: list[str] = typer.Option(
        [],
        "--bucket",
        "-b",
        help=(
            "Bucket to check; repeat it for several. Defaults to "
            "STORAGE_DEFAULT_BUCKET."
        ),
        show_default=False,
    ),
    visibility: bool = typer.Option(
        False,
        "--visibility",
        help=(
            "Check instead that private buckets deny anonymous reads and public "
            "ones allow them. Without --bucket, covers every bucket the "
            "settings name, STORAGE_VISIBILITY_BUCKETS and the backup one "
            "included."
        ),
    ),
    expect_public: bool | None = typer.Option(
        None,
        "--expect-public/--expect-private",
        help=(
            "Visibility the bucket must have, whatever STORAGE_PUBLIC_BUCKETS "
            "says. Implies --visibility."
        ),
        show_default=False,
    ),
) -> None:
    """Report whether the store answers and the bucket exists.

    With --visibility, writes a small object to each bucket, fetches it
    without a signature from the public endpoint, and deletes it.

    Raises:
        typer.Exit: Exit code 1 when the store answers but a bucket is
            absent, or when a bucket's visibility is not the expected one,
            so the command is usable as a deploy gate.
    """
    if visibility or expect_public is not None:
        _check_visibility(buckets, expect_public)
        return
    kwargs = _client_kwargs()
    targets = list(dict.fromkeys(buckets or [kwargs["default_bucket"]]))

    async def _probe(client: Any) -> tuple[dict[str, bool], list[str]]:
        exists = {target: await client.bucket_exists(target) for target in targets}
        return exists, await client.list_buckets()

    exists, stored = _run(_probe)
    typer.echo(f"endpoint  {kwargs['endpoint']} ({len(stored)} bucket(s))")
    for target, found in exists.items():
        if found:
            typer.echo(f"bucket    {target} exists")
        else:
            typer.echo(f"error: bucket {target!r} does not exist.", err=True)
    if not all(exists.values()):
        raise typer.Exit(1)


@storage_app.command("ls")
def storage_ls(
    prefix: str = typer.Argument("", help="Prefix filter. Empty lists everything."),
    bucket: str = _BUCKET_OPTION,
    flat: bool = typer.Option(
        False,
        "--flat",
        help="List only the immediate level instead of walking prefixes.",
    ),
) -> None:
    """List object keys under a prefix.

    An empty bucket prints nothing and exits 0 — no object is a result,
    not a failure, the same convention the SDK's repositories follow.
    """
    keys: list[str] = _run(
        lambda client: client.list_objects(
            prefix,
            bucket=bucket or None,
            recursive=not flat,
        )
    )
    for key in keys:
        typer.echo(key)


@storage_app.command("put")
def storage_put(
    source: Path = typer.Argument(..., help="Local file to upload."),
    key: str = typer.Option(
        "",
        "--key",
        "-k",
        help="Object key. Defaults to the file's name.",
    ),
    bucket: str = _BUCKET_OPTION,
) -> None:
    """Upload a local file into the bucket.

    Raises:
        typer.Exit: Exit code 2 when the local file does not exist.
    """
    if not source.is_file():
        typer.echo(f"error: {source} is not a file.", err=True)
        raise typer.Exit(2)
    target_key = key or source.name
    etag: str = _run(
        lambda client: client.fput_object(
            target_key,
            str(source),
            bucket=bucket or None,
        )
    )
    typer.echo(f"Uploaded {source} -> {target_key} (etag {etag})")


@storage_app.command("get")
def storage_get(
    key: str = typer.Argument(..., help="Object key to download."),
    out: Path = typer.Option(
        ...,
        "--out",
        "-o",
        help="Local path to write.",
    ),
    bucket: str = _BUCKET_OPTION,
) -> None:
    """Download one object to a local file."""
    _run(lambda client: client.fget_object(key, str(out), bucket=bucket or None))
    typer.echo(f"Downloaded {key} -> {out}")


@storage_app.command("presign")
def storage_presign(
    key: str = typer.Argument(..., help="Object key to sign a GET URL for."),
    expires: int = typer.Option(
        3600,
        "--expires",
        "-e",
        min=1,
        help="Lifetime of the URL, in seconds.",
    ),
    bucket: str = _BUCKET_OPTION,
) -> None:
    """Print a presigned GET URL for one object.

    The URL is signed against ``STORAGE_PUBLIC_ENDPOINT`` when the project
    sets one. Without it the signature names the internal endpoint,
    which is valid and unusable from a browser that cannot resolve
    ``minio:9000`` — so the command says which host it signed for.
    """
    from datetime import timedelta

    kwargs = _client_kwargs()
    url: str = _run(
        lambda client: client.presigned_get_url(
            key,
            expires=timedelta(seconds=expires),
            bucket=bucket or None,
        )
    )
    typer.echo(url)
    signed_for = kwargs.get("public_endpoint") or kwargs["endpoint"]
    typer.echo(f"(signed for {signed_for}, valid {expires}s)", err=True)


@storage_app.command("rm")
def storage_rm(
    key: str = typer.Argument(..., help="Object key to delete."),
    bucket: str = _BUCKET_OPTION,
) -> None:
    """Delete one object from the bucket."""
    _run(lambda client: client.remove_object(key, bucket=bucket or None))
    typer.echo(f"Removed {key}")


storage_app.command("copy")(storage_copy)
storage_app.command("migrate-dir")(storage_migrate_dir)
storage_app.command("audit")(storage_audit)


__all__: list[str] = [
    "storage_app",
]
