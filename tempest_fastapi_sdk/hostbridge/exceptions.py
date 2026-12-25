"""Domain exceptions raised by the host bridge.

Each one subclasses an SDK envelope exception, so a service that already
calls :func:`register_exception_handlers` answers a host failure in the
standard ``{detail, code, details}`` shape with no extra wiring. Every
``code`` below ships a PT-BR and an en-US sentence in
:func:`default_message_catalog`, which is what keeps a raise site from
having to build prose it cannot translate.

Each one also subclasses its framework-free namesake in
:mod:`tempest_hostbridge.exceptions`, and
:mod:`tempest_fastapi_sdk._extracted_errors` registers it, so the bridge that
lives in ``tempest-hostbridge`` raises the classes below.
"""

from tempest_hostbridge.exceptions import (
    HostBridgeRemoteError as CoreHostBridgeRemoteError,
)
from tempest_hostbridge.exceptions import (
    HostBridgeUnauthorizedError as CoreHostBridgeUnauthorizedError,
)
from tempest_hostbridge.exceptions import HostCommandError as CoreHostCommandError
from tempest_hostbridge.exceptions import (
    HostCommandTimeoutError as CoreHostCommandTimeoutError,
)
from tempest_hostbridge.exceptions import HostFileDecodeError as CoreHostFileDecodeError
from tempest_hostbridge.exceptions import (
    HostFileNotFoundError as CoreHostFileNotFoundError,
)
from tempest_hostbridge.exceptions import (
    HostFileTooLargeError as CoreHostFileTooLargeError,
)
from tempest_hostbridge.exceptions import (
    HostUnavailableError as CoreHostUnavailableError,
)
from tempest_hostbridge.exceptions import (
    InvalidHostPathError as CoreInvalidHostPathError,
)

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.exceptions.upload import FileTooLargeException
from tempest_fastapi_sdk.exceptions.validation import ValidationException


class InvalidHostPathError(ValidationException, CoreInvalidHostPathError):
    """Path resolves outside every allowed base path, or cannot be translated."""

    message: str = "Path is not allowed."
    code: str = "HOST_INVALID_PATH"
    status_code: int = 400


class HostFileNotFoundError(NotFoundException, CoreHostFileNotFoundError):
    """Target does not exist on the host filesystem."""

    message: str = "File not found on host."
    code: str = "HOST_FILE_NOT_FOUND"


class HostFileTooLargeError(FileTooLargeException, CoreHostFileTooLargeError):
    """File is larger than the configured read ceiling."""

    message: str = "File exceeds maximum allowed size."
    code: str = "HOST_FILE_TOO_LARGE"


class HostFileDecodeError(ValidationException, CoreHostFileDecodeError):
    """File bytes do not decode with the requested text encoding.

    This is what pointing the text reader at a PDF or an image looks like.
    Left to propagate as a ``UnicodeDecodeError`` it would surface as an
    opaque 500, when it is a client error the caller can act on.
    """

    message: str = (
        "File is not decodable as text with the requested encoding. "
        "Read PDFs through the PDF reader, or pass the file's real encoding."
    )
    code: str = "HOST_FILE_DECODE_FAILED"
    status_code: int = 400


class HostCommandError(AppException, CoreHostCommandError):
    """A host command exited with a non-zero status."""

    message: str = "Command execution failed."
    code: str = "HOST_COMMAND_FAILED"
    status_code: int = 500


class HostCommandTimeoutError(AppException, CoreHostCommandTimeoutError):
    """A host command outlived its timeout and was killed.

    A process that command started on its own is not, and can outlive it.
    """

    message: str = "Command execution timed out."
    code: str = "HOST_COMMAND_TIMEOUT"
    status_code: int = 504


class HostUnavailableError(AppException, CoreHostUnavailableError):
    """The host control surface is not reachable from this process.

    Raised when the configured shell or ``wslpath`` is missing — which is
    what this package looks like on a plain Linux box, or on a Windows host
    whose PowerShell is not on ``PATH``. It is distinct from
    :class:`HostCommandError` on purpose: the command never ran, so a
    caller can degrade instead of reporting a failed action.
    """

    message: str = "Host control is not available in this environment."
    code: str = "HOST_UNAVAILABLE"
    status_code: int = 503


class HostBridgeUnauthorizedError(
    HostUnavailableError, CoreHostBridgeUnauthorizedError
):
    """The host agent refused this service's token.

    A :class:`~tempest_fastapi_sdk.hostbridge.RemoteHostBridge` raises it
    when the agent answers ``401`` or ``403``. It is a configuration fault
    between two processes the operator owns — the token on one side does
    not match the other — so it answers ``503`` like
    :class:`HostUnavailableError`, which it extends: forwarding the agent's
    ``401`` would tell the *end user* their own session expired.
    """

    message: str = "The host agent refused this service's token."
    code: str = "HOST_BRIDGE_UNAUTHORIZED"
    status_code: int = 503


class HostBridgeRemoteError(AppException, CoreHostBridgeRemoteError):
    """The host agent answered with a failure this SDK does not know.

    Raised by :class:`~tempest_fastapi_sdk.hostbridge.RemoteHostBridge` for a
    response whose ``code`` maps to no host bridge exception — an unhandled
    error on the agent (a full disk on a write is the usual one), a request
    the agent refused as invalid, a proxy in between answering on its own.
    ``details`` carries the agent's ``status`` and ``code``.
    """

    message: str = "The host agent answered with an unexpected failure."
    code: str = "HOST_BRIDGE_REMOTE_ERROR"
    status_code: int = 502


__all__: list[str] = [
    "HostBridgeRemoteError",
    "HostBridgeUnauthorizedError",
    "HostCommandError",
    "HostCommandTimeoutError",
    "HostFileDecodeError",
    "HostFileNotFoundError",
    "HostFileTooLargeError",
    "HostUnavailableError",
    "InvalidHostPathError",
]
