"""Errors raised by the object stores of :mod:`tempest_fastapi_sdk.storage`."""

from typing import Any, ClassVar, overload

from tempest_common.storage.errors import (
    StorageError,
    StorageIntegrityError,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class StorageIntegrityException(AppException, StorageIntegrityError):  # noqa: N818
    """Raised when an encrypted object cannot be authenticated or parsed.

    :class:`~tempest_fastapi_sdk.storage.LocalObjectStorageClient`, built
    with ``encryption_keys``, raises it instead of returning bytes it could
    not authenticate: a block whose tag does not verify (wrong key, a byte
    changed on disk, a block moved, a file copied to another key), a file
    cut short, a header it cannot parse, a key id it does not hold, or a
    plaintext file while ``allow_plaintext_read`` is off.

    It is a ``500``: the request was fine, the stored object is not. The
    response carries ``details["reason"]`` only — never the bucket, the key
    or any byte of the file — and the handler logs it like any other server
    error.

    Attributes:
        reason (str): ``"authentication"``, ``"format"``, ``"unknown_key"``
            or ``"plaintext"``.
    """

    status_code: int = 500
    message: str = "The stored object failed its integrity check"
    code: str = "STORAGE_INTEGRITY_ERROR"
    details_example: ClassVar[dict[str, Any]] = {"reason": "authentication"}

    @overload
    def __init__(self, reason: str, *, message: str | None = None) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        reason: str | None = None,
        *,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception, in the SDK's form or in ``make_error``'s.

        The SDK's form is ``(reason, *, message)``. The form
        ``(message, /, *, code, details)`` is the one
        :func:`tempest_common.errors.make_error` calls, and is chosen
        whenever ``code`` or ``details`` is passed, or when no positional
        argument is given; ``reason`` is then read from
        ``details["reason"]``.

        Args:
            reason (str | None): Which check failed — ``"authentication"``,
                ``"format"``, ``"unknown_key"`` or ``"plaintext"`` — or, in
                ``make_error``'s form, the message override.
            message (str | None): The SDK's form only: override the message,
                for the log. Never built from the object's name or contents.
            code (str | None): ``make_error``'s form only: override the
                class-level ``code`` on this instance.
            details (dict[str, Any] | None): ``make_error``'s form only:
                context dict carrying ``"reason"``.
        """
        if code is None and details is None and reason is not None:
            self.reason: str = reason
            super().__init__(message=message, details={"reason": reason})
            return
        context: dict[str, Any] = dict(details or {})
        self.reason = str(context.get("reason", ""))
        super().__init__(message=reason, code=code, details=context)


class PresignedUrlUnsupportedException(AppException):
    """Raised by an upload backend that cannot mint a presigned URL.

    ``presigned_url`` on a backend whose store has no such thing — Google
    Drive serves files by id to callers holding a Drive permission, never
    through a temporary signed link — raises it instead of returning a
    permanent link that a caller would treat as one that expires. Serve the
    file through your own authenticated download route instead.

    It is a ``501``: the operation is not implemented by the configured
    backend, whatever the request.

    Attributes:
        backend (str): The backend that refused, such as ``"google_drive"``.
    """

    status_code: int = 501
    message: str = "This storage backend cannot mint presigned URLs"
    code: str = "PRESIGNED_URL_UNSUPPORTED"
    details_example: ClassVar[dict[str, Any]] = {"backend": "google_drive"}

    def __init__(self, backend: str, *, message: str | None = None) -> None:
        """Initialize the exception.

        Args:
            backend (str): Name of the backend that refused.
            message (str | None): Override the message.
        """
        self.backend: str = backend
        super().__init__(message=message, details={"backend": backend})


class StorageException(AppException, StorageError):  # noqa: N818
    """Raised when the object store refuses or fails an operation.

    :class:`~tempest_fastapi_sdk.storage.AsyncS3Client` (and
    :class:`~tempest_fastapi_sdk.storage.BucketRoutedS3Client`) raise this
    hierarchy instead of letting ``minio.error.S3Error`` and the transport
    errors of ``urllib3`` escape, so a route that stores a file answers a
    clean envelope without importing ``minio``. The original error is
    chained as ``__cause__`` and logged with the traceback by the exception
    handler; the response carries neither the bucket, the key, the endpoint
    nor the S3 message.

    This class itself is the ``502``: the store answered, and refused —
    a rejected credential (``InvalidAccessKeyId``,
    ``SignatureDoesNotMatch``), a policy that denies the call
    (``AccessDenied``), a bucket the deployment points at that does not
    exist (``NoSuchBucket``: the bucket comes from the service's settings,
    not from the end user's request, so it is a misconfigured upstream and
    not a ``404``), or any other S3 code. The request reached this service
    fine; the storage behind it did not take it.

    Attributes:
        s3_code (str | None): The S3 error code (``"InvalidAccessKeyId"``,
            ``"NoSuchKey"``…), or ``None`` when no S3 answer arrived. It is
            not ``code``, which stays the envelope's identifier.
    """

    status_code: int = 502
    message: str = "The storage backend refused the request"
    code: str = "STORAGE_ERROR"

    @overload
    def __init__(
        self, *, s3_code: str | None = None, message: str | None = None
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        s3_code: str | None = None,
    ) -> None: ...

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        s3_code: str | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts both the SDK's keyword-only form
        ``(s3_code=..., message=...)`` and ``make_error``'s form
        ``(message, /, *, code, details)``. ``s3_code`` stays on the
        instance only and is never added to ``details``.

        Args:
            message (str | None): Override the message. Never built from
                the bucket, the key or the upstream message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): Context dict passed to the
                base exception.
            s3_code (str | None): The S3 error code, kept on the instance
                and out of the response body.
        """
        self.s3_code: str | None = s3_code
        super().__init__(message=message, code=code, details=details)


class StorageUnavailableException(StorageException, StorageUnavailableError):  # noqa: N818
    """Raised when the object store cannot be reached or is overloaded.

    A ``503``: the connection is refused, times out or drops (every
    ``urllib3.exceptions.HTTPError``, after the client's own retries), the
    store answers a 5xx that is not an S3 error document, or it answers an
    S3 code that says "try later" (``ServiceUnavailable``, ``SlowDown``,
    ``InternalError``, ``RequestTimeout``,
    ``XMinioServerNotInitialized``). Retrying the same request later can
    succeed, which is what tells it apart from :class:`StorageException`.
    """

    status_code: int = 503
    message: str = "The storage backend is unavailable; try again later"
    code: str = "STORAGE_UNAVAILABLE"


class StorageObjectNotFoundException(StorageException, StorageObjectNotFoundError):  # noqa: N818
    """Raised when the object a call names is not in the bucket.

    A ``404`` for the S3 codes ``NoSuchKey``, ``NoSuchObject`` and
    ``NoSuchVersion``, on any operation that names a key (read, stat,
    stream, copy source). It is also a :class:`FileNotFoundError`, the
    error :class:`~tempest_fastapi_sdk.storage.LocalObjectStorageClient`
    and :class:`~tempest_fastapi_sdk.testing.fakes.FakeObjectStorageClient`
    raise for the same miss, so ``except FileNotFoundError`` keeps working
    the same way against all three stores.

    A missing **bucket** is not this exception: see
    :class:`StorageException`.
    """

    status_code: int = 404
    message: str = "The requested object was not found"
    code: str = "STORAGE_OBJECT_NOT_FOUND"


__all__: list[str] = [
    "PresignedUrlUnsupportedException",
    "StorageException",
    "StorageIntegrityException",
    "StorageObjectNotFoundException",
    "StorageUnavailableException",
]
