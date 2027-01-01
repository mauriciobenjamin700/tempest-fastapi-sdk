"""Open the stores the ``tempest storage`` commands act on.

Endpoint, credentials and encryption keys only ever come from the project's
settings. A command line names a backend and a bucket (``s3:documents``,
``local``) and nothing else, so no secret reaches ``argv``, where any process
of the machine and the shell history would keep it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from tempest_fastapi_sdk.cli.project import load_project_settings

if TYPE_CHECKING:
    from tempest_fastapi_sdk.settings import VisibilityKwargs
    from tempest_fastapi_sdk.storage import ObjectStorageClient

STORE_BACKENDS: tuple[str, ...] = ("s3", "local")
"""The backend names a command line accepts."""


def _client_kwargs() -> dict[str, Any]:
    """Read the object-store kwargs off the project's settings.

    Returns:
        dict[str, Any]: Arguments for ``AsyncS3Client``, plus
        ``bucket_credentials`` when ``STORAGE_BUCKET_CREDENTIALS`` is set
        (the arguments of ``BucketRoutedS3Client`` then).

    Raises:
        typer.Exit: Exit code 2 when the project composes no
            ``StorageSettings``, or when ``STORAGE_ENABLED`` is off.
    """
    settings = load_project_settings()
    if settings is None or not hasattr(settings, "storage_kwargs"):
        typer.echo(
            "error: this project has no object-store settings. Compose "
            "StorageSettings into your Settings class.",
            err=True,
        )
        raise typer.Exit(2)
    kwargs: dict[str, Any] = settings.storage_kwargs()
    if kwargs.get("enabled") is False:
        typer.echo(
            "error: STORAGE_ENABLED=false — the object-store integration is "
            "switched off in this environment.",
            err=True,
        )
        raise typer.Exit(2)
    bucket_credentials = getattr(settings, "STORAGE_BUCKET_CREDENTIALS", None)
    if bucket_credentials:
        kwargs["bucket_credentials"] = bucket_credentials
    return kwargs


def visibility_kwargs() -> VisibilityKwargs:
    """Read which buckets the project's settings name, and what is expected.

    Returns:
        VisibilityKwargs: The buckets the startup check probes.

    Raises:
        typer.Exit: Exit code 2 when the project composes no
            ``StorageSettings``.
    """
    from tempest_fastapi_sdk.settings import StorageSettings

    settings = load_project_settings()
    if not isinstance(settings, StorageSettings):
        typer.echo(
            "error: this project has no object-store settings. Compose "
            "StorageSettings into your Settings class.",
            err=True,
        )
        raise typer.Exit(2)
    return settings.visibility_kwargs()


def _local_kwargs() -> dict[str, Any]:
    """Read the local-store kwargs off the project's settings.

    Returns:
        dict[str, Any]: Arguments for ``LocalObjectStorageClient``.

    Raises:
        typer.Exit: Exit code 2 when the project composes no
            ``StorageSettings``, or when ``STORAGE_ENABLED`` is off.
    """
    settings = load_project_settings()
    if settings is None or not hasattr(settings, "local_storage_kwargs"):
        typer.echo(
            "error: this project has no object-store settings. Compose "
            "StorageSettings into your Settings class.",
            err=True,
        )
        raise typer.Exit(2)
    kwargs: dict[str, Any] = settings.local_storage_kwargs()
    if kwargs.get("enabled") is False:
        typer.echo(
            "error: STORAGE_ENABLED=false — the object-store integration is "
            "switched off in this environment.",
            err=True,
        )
        raise typer.Exit(2)
    return kwargs


def error_reason(exc: Exception) -> str:
    """Describe a failure for the terminal, with the store's own message.

    For a translated ``StorageException`` with an ``s3_code``, the chained
    ``S3Error`` is what gets described: ``NoSuchBucket`` names the fix and the
    envelope message hides it on purpose.

    Args:
        exc (Exception): What stopped the command.

    Returns:
        str: ``<type>: <message>``, followed by the notes the error carries.
    """
    cause = exc.__cause__ if getattr(exc, "s3_code", None) else None
    reason = f"{type(cause).__name__}: {cause}" if cause else f"{exc}"
    lines = [f"{type(exc).__name__}: {reason}", *getattr(exc, "__notes__", ())]
    return "\n  ".join(lines)


@dataclass(frozen=True, slots=True)
class StoreRef:
    """One store a command acts on, resolved against the settings.

    Attributes:
        backend (str): ``"s3"`` or ``"local"``.
        bucket (str): The bucket; never empty.
        kwargs (dict[str, Any]): Arguments of the client. Holds the
            credentials, so it is left out of the ``repr``.
    """

    backend: str
    bucket: str
    kwargs: dict[str, Any]

    def __repr__(self) -> str:
        """Name the store without its credentials.

        Returns:
            str: The same text as :meth:`__str__`.
        """
        return str(self)

    def __str__(self) -> str:
        """Name the store the way the command line does.

        Returns:
            str: ``<backend>:<bucket>``.
        """
        return f"{self.backend}:{self.bucket}"

    @property
    def base_dir(self) -> Path | None:
        """The directory of a local store.

        Returns:
            Path | None: ``STORAGE_LOCAL_DIR`` resolved, or ``None`` on S3.
        """
        if self.backend != "local":
            return None
        return Path(self.kwargs["base_dir"]).resolve()

    @asynccontextmanager
    async def open(self) -> AsyncIterator[ObjectStorageClient]:
        """Build the client the service would build for this backend.

        Yields:
            ObjectStorageClient: The client.
        """
        from tempest_fastapi_sdk.storage import (
            AsyncS3Client,
            BucketRoutedS3Client,
            LocalObjectStorageClient,
        )

        if self.backend == "local":
            yield LocalObjectStorageClient(**self.kwargs)
            return
        client_class: type[AsyncS3Client] = (
            BucketRoutedS3Client
            if "bucket_credentials" in self.kwargs
            else AsyncS3Client
        )
        async with client_class(**self.kwargs) as client:
            yield client


def resolve_store(spec: str) -> StoreRef:
    """Read ``s3[:bucket]`` or ``local[:bucket]`` against the settings.

    Both backends resolve whatever ``STORAGE_BACKEND`` says: a migration has
    one foot in each.

    Args:
        spec (str): The command-line value.

    Returns:
        StoreRef: The store; without a bucket, ``STORAGE_DEFAULT_BUCKET``.

    Raises:
        typer.Exit: Exit code 2 when the value names no known backend, or
            the settings cannot provide it. The message leaves the value
            out: a URL with credentials pasted by mistake would reach the log.
    """
    backend, separator, bucket = spec.partition(":")
    if backend not in STORE_BACKENDS or (separator and not bucket):
        typer.echo(
            "error: not a store name. Use 's3', 'local', 's3:<bucket>' or "
            "'local:<bucket>'; endpoint and credentials come from the "
            "project's settings.",
            err=True,
        )
        raise typer.Exit(2)
    kwargs = _client_kwargs() if backend == "s3" else _local_kwargs()
    return StoreRef(
        backend=backend,
        bucket=bucket or kwargs["default_bucket"],
        kwargs=kwargs,
    )


def run_storage[ResultT](operation: Callable[[], Awaitable[ResultT]]) -> ResultT:
    """Run a command's coroutine, turning a failure into an exit code.

    Args:
        operation (Callable[[], Awaitable[ResultT]]): The coroutine function.

    Returns:
        ResultT: Whatever ``operation`` returned.

    Raises:
        typer.Exit: Exit code 2 when an extra is missing; code 1 for any
            other failure, with its message on stderr.
    """

    async def _call() -> ResultT:
        return await operation()

    try:
        return asyncio.run(_call())
    except typer.Exit:
        raise
    except ImportError as exc:
        typer.echo(
            f"error: {exc}\nS3 needs the [s3] extra, and an encrypted local "
            "store the [storage-encryption] one: "
            'uv add "tempest-fastapi-sdk[s3,storage-encryption]".',
            err=True,
        )
        raise typer.Exit(2) from exc
    except Exception as exc:
        typer.echo(f"error: {error_reason(exc)}", err=True)
        raise typer.Exit(1) from exc


__all__: list[str] = [
    "STORE_BACKENDS",
    "StoreRef",
    "_client_kwargs",
    "_local_kwargs",
    "error_reason",
    "resolve_store",
    "run_storage",
    "visibility_kwargs",
]
