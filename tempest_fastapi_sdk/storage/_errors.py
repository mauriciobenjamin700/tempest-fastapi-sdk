"""Translate the errors of ``minio`` and ``urllib3`` into the SDK's own.

Every call :class:`~tempest_fastapi_sdk.storage.AsyncMinIOClient` makes to
the blocking ``Minio`` client runs through :func:`run_s3` (in a thread) or,
for the one call that must stay on the caller's thread, :func:`call_s3`.
:func:`call_s3` is the one place an upstream error is translated, so no
method needs its own ``try``/``except`` and a method added later is covered
by calling either.

The ``minio`` and ``urllib3`` imports are lazy: they run only on the error
path, and an error that is neither theirs nor already translated passes
through untouched.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Final

from tempest_fastapi_sdk.exceptions.storage import (
    StorageException,
    StorageObjectNotFoundException,
    StorageUnavailableException,
)

S3_NOT_FOUND_CODES: Final[frozenset[str]] = frozenset(
    {"NoSuchKey", "NoSuchObject", "NoSuchVersion"}
)
"""S3 codes that answer ``404``: the named object is not there."""

S3_UNAVAILABLE_CODES: Final[frozenset[str]] = frozenset(
    {
        "InternalError",
        "RequestTimeout",
        "ServiceUnavailable",
        "SlowDown",
        "XMinioServerNotInitialized",
    }
)
"""S3 codes that answer ``503``: the store is down or asks to retry later."""

UNAVAILABLE_HTTP_STATUSES: Final[frozenset[int]] = frozenset({500, 502, 503, 504})
"""Statuses of a non-S3 answer (``ServerError``, ``InvalidResponseError``)
that answer ``503`` — what a proxy in front of the store says when it is
down."""


def translate_storage_error(exc: BaseException) -> StorageException | None:
    """Map one upstream error to the SDK exception it means.

    Rules, in order:

    * ``minio.error.S3Error`` with a code in :data:`S3_NOT_FOUND_CODES` is
      :class:`StorageObjectNotFoundException` (``404``); with a code in
      :data:`S3_UNAVAILABLE_CODES` it is
      :class:`StorageUnavailableException` (``503``); any other code —
      ``InvalidAccessKeyId``, ``SignatureDoesNotMatch``, ``AccessDenied``,
      ``NoSuchBucket`` — is :class:`StorageException` (``502``).
    * ``minio.error.ServerError`` and ``minio.error.InvalidResponseError``
      (an answer that is not an S3 error document) are ``503`` for a status
      in :data:`UNAVAILABLE_HTTP_STATUSES` and ``502`` otherwise.
    * Every ``urllib3.exceptions.HTTPError`` (connection refused, timeout,
      dropped connection, after the client's retries) is ``503``.

    Args:
        exc (BaseException): What the ``Minio`` call raised.

    Returns:
        StorageException | None: The exception to raise in its place, or
        ``None`` when ``exc`` is not an upstream storage error (already an
        SDK exception, a ``ValueError`` of ours, ``minio`` not installed).
    """
    try:
        from minio.error import InvalidResponseError, S3Error, ServerError
        from urllib3.exceptions import HTTPError
    except ImportError:
        return None
    if isinstance(exc, S3Error):
        code: str | None = exc.code
        if code in S3_NOT_FOUND_CODES:
            return StorageObjectNotFoundException(s3_code=code)
        if code in S3_UNAVAILABLE_CODES:
            return StorageUnavailableException(s3_code=code)
        return StorageException(s3_code=code)
    if isinstance(exc, ServerError | InvalidResponseError):
        status: object = (
            exc.status_code
            if isinstance(exc, ServerError)
            else getattr(exc, "_code", None)
        )
        if status in UNAVAILABLE_HTTP_STATUSES:
            return StorageUnavailableException()
        return StorageException()
    if isinstance(exc, HTTPError):
        return StorageUnavailableException()
    return None


def call_s3[**P, T](func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """Call ``func`` here, translating its errors.

    The one place an upstream error is translated: the SDK exception from
    :func:`translate_storage_error` is raised ``from`` the upstream one, so
    the log keeps the S3 code, the bucket and the request id while the
    response carries none of them. :func:`run_s3` calls it in a thread;
    a call that must stay on the caller's thread (signing a POST policy
    inside a ``warnings.catch_warnings`` block, whose filter state is
    process-wide) calls it directly.

    Args:
        func (Callable[P, T]): The ``Minio`` callable.
        *args (P.args): Positional arguments for ``func``.
        **kwargs (P.kwargs): Keyword arguments for ``func``.

    Returns:
        T: What ``func`` returned.

    Raises:
        StorageException: Or a subclass, when ``func`` raised an error of
            ``minio`` or ``urllib3``.
    """
    try:
        return func(*args, **kwargs)
    except Exception as exc:
        translated = translate_storage_error(exc)
        if translated is None:
            raise
        raise translated from exc


async def run_s3[**P, T](
    func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs
) -> T:
    """Run a blocking ``Minio`` call in a thread, translating its errors.

    :func:`asyncio.to_thread` over :func:`call_s3`.

    Args:
        func (Callable[P, T]): The blocking callable.
        *args (P.args): Positional arguments for ``func``.
        **kwargs (P.kwargs): Keyword arguments for ``func``.

    Returns:
        T: What ``func`` returned.

    Raises:
        StorageException: Or a subclass, when ``func`` raised an error of
            ``minio`` or ``urllib3``.
    """
    return await asyncio.to_thread(call_s3, func, *args, **kwargs)


__all__: list[str] = [
    "S3_NOT_FOUND_CODES",
    "S3_UNAVAILABLE_CODES",
    "UNAVAILABLE_HTTP_STATUSES",
    "call_s3",
    "run_s3",
    "translate_storage_error",
]
