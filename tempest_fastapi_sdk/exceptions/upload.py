"""File-upload related exceptions."""

from tempest_common.errors import PayloadTooLargeError
from tempest_common.media.errors import InvalidFileTypeError

from tempest_fastapi_sdk.exceptions.base import AppException


class FileTooLargeException(AppException, PayloadTooLargeError):  # noqa: N818
    """Raised when an uploaded file exceeds the configured size limit.

    Also a :class:`tempest_common.errors.PayloadTooLargeError` (#1104), so code
    without a web framework catches it with ``except PayloadTooLargeError``, and
    ``tempest_common.errors.make_error(PayloadTooLargeError, ...)`` builds this
    class once :mod:`tempest_fastapi_sdk.exceptions` is imported.
    """

    status_code: int = 413
    message: str = "File too large"
    code: str = "FILE_TOO_LARGE"


class UploadTooLargeException(FileTooLargeException):
    """Raised when ``read_upload_capped`` stops at its byte ceiling.

    The request body is past the size the route accepts, so the answer is
    ``413 Payload Too Large``, the status an HTTP client and the OpenAI wire
    expect for it. A subclass of :class:`FileTooLargeException`, so
    ``except FileTooLargeException`` covers it too. ``details["max_bytes"]``
    carries the ceiling.
    """

    status_code: int = 413
    message: str = "Upload too large"
    code: str = "UPLOAD_TOO_LARGE"


class FileTooSmallException(AppException):
    """Raised when an uploaded file is below the signed minimum size."""

    status_code: int = 400
    message: str = "File too small"
    code: str = "FILE_TOO_SMALL"


class InvalidFileTypeException(AppException, InvalidFileTypeError):  # noqa: N818
    """Raised when an uploaded file's extension or MIME is not allowed.

    Also a :class:`tempest_common.media.InvalidFileTypeError`, so the upload
    backends and ``strip_image_metadata`` of ``tempest-common`` build this
    class, and code without a web framework catches it by that name.
    """

    status_code: int = 415
    message: str = "Invalid file type"
    code: str = "INVALID_FILE_TYPE"


__all__: list[str] = [
    "FileTooLargeException",
    "FileTooSmallException",
    "InvalidFileTypeException",
    "UploadTooLargeException",
]
