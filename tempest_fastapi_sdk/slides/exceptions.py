"""Failures of the slide, answer-key and Markdown renderers.

The classes live in :mod:`tempest_fastapi_sdk.exceptions.slides`, next to the
other SDK exceptions registered for the errors of ``tempest-common``. Each one
is an :class:`~tempest_fastapi_sdk.exceptions.AppException`, so a route that
lets it propagate answers with the SDK envelope and its own ``code``.
"""

from tempest_common.slides.errors import missing_extra_message as missing_extra_message

from tempest_fastapi_sdk.exceptions.slides import (
    MarkdownArchiveError as MarkdownArchiveError,
)
from tempest_fastapi_sdk.exceptions.slides import (
    SlideSourceEmptyError as SlideSourceEmptyError,
)
from tempest_fastapi_sdk.exceptions.slides import (
    SlideSourceTooLargeError as SlideSourceTooLargeError,
)

__all__: list[str] = [
    "MarkdownArchiveError",
    "SlideSourceEmptyError",
    "SlideSourceTooLargeError",
    "missing_extra_message",
]
