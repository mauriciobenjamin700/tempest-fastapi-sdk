"""HTTP exceptions for :mod:`tempest_fastapi_sdk.slides`.

Each class inherits from its SDK HTTP base and from the matching
framework-free error in :mod:`tempest_common.slides.errors`, and is registered
in :mod:`tempest_fastapi_sdk.exceptions._common_errors` so
:func:`tempest_common.errors.make_error` returns the SDK class.

A route that lets one propagate answers with the SDK envelope and its own
``code``. None of them echoes the text it refused: the source is whatever the
user typed, and a size limit or an archive member name is reported through
``message_params`` / ``details`` instead.
"""

from __future__ import annotations

from typing import Any, ClassVar

from tempest_common.slides.errors import (
    MarkdownArchiveError as CommonMarkdownArchiveError,
)
from tempest_common.slides.errors import (
    SlideSourceEmptyError as CommonSlideSourceEmptyError,
)
from tempest_common.slides.errors import (
    SlideSourceTooLargeError as CommonSlideSourceTooLargeError,
)

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.validation import ValidationException


class SlideSourceEmptyError(ValidationException, CommonSlideSourceEmptyError):
    """Raised when the text to parse or render is empty or whitespace."""

    code: str = "SLIDES_SOURCE_EMPTY"
    message: str = "The source text is empty"


class SlideSourceTooLargeError(AppException, CommonSlideSourceTooLargeError):
    """Raised when the text to parse or render exceeds the configured limit.

    The limit travels in ``message_params`` as ``limit``, so the catalog
    sentence names it in the caller's language.
    """

    status_code: int = 413
    code: str = "SLIDES_SOURCE_TOO_LARGE"
    message: str = "The source text exceeds the maximum of {limit} characters"
    details_example: ClassVar[dict[str, Any]] = {"limit": 200000}

    def __init__(
        self,
        limit: int | str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Args:
            limit (int | str): The maximum length, in characters. The
                extracted parsers build the error through
                :func:`tempest_common.errors.make_error`, which passes the
                finished message here and the limit in ``details``.
            code (str | None): Override the class-level error code.
            details (dict[str, Any] | None): Structured context. ``None``
                builds it from ``limit``.
        """
        context: dict[str, Any] = {"limit": limit} if details is None else dict(details)
        super().__init__(
            message=limit
            if isinstance(limit, str)
            else self.message.format(limit=limit),
            code=code,
            details=context,
            message_params={"limit": context["limit"]} if "limit" in context else None,
        )


class MarkdownArchiveError(ValidationException, CommonMarkdownArchiveError):
    """Raised when a Markdown archive cannot be turned into a document.

    ``details["reason"]`` says which check failed — ``not_a_zip``,
    ``unsafe_member``, ``too_large``, ``too_many_members``,
    ``no_markdown`` or ``not_utf8`` — so a client can branch without parsing
    prose. The member name of an unsafe entry is never included: it is
    attacker-chosen text.
    """

    code: str = "MARKDOWN_ARCHIVE_INVALID"
    message: str = "The archive is not a valid Markdown bundle"
    details_example: ClassVar[dict[str, Any]] = {"reason": "unsafe_member"}

    def __init__(
        self,
        reason: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Args:
            reason (str): Which check failed. With ``details``, the message:
                that is how :func:`tempest_common.errors.make_error` builds
                the error, with the reason in ``details``.
            code (str | None): Override the class-level error code.
            details (dict[str, Any] | None): Structured context. ``None``
                builds it from ``reason``.
        """
        if details is None:
            super().__init__(code=code, details={"reason": reason})
        else:
            super().__init__(message=reason, code=code, details=details)


__all__: list[str] = [
    "MarkdownArchiveError",
    "SlideSourceEmptyError",
    "SlideSourceTooLargeError",
]
