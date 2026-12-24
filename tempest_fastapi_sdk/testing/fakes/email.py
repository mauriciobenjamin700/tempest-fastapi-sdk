"""In-memory email sender.

Re-exported from :mod:`tempest_common.testing.email` (``tempest-common``).
Every name below is the object defined there, not a copy.
:class:`FakeEmailUtils` subclasses the same
:class:`~tempest_fastapi_sdk.utils.EmailUtils` that ``UserAuthService`` is typed
against, so it goes straight into ``UserAuthService(email=...)``.

This module registers the SDK's templates and exceptions on import, like
:mod:`tempest_fastapi_sdk.utils.email`, so a test that imports only the fake
still renders the bundled activation and password-reset e-mails and catches the
SDK classes.
"""

from tempest_common.email import EmailAttachment as EmailAttachment
from tempest_common.email import EmailUtils as EmailUtils
from tempest_common.testing.email import FakeEmailUtils as FakeEmailUtils
from tempest_common.testing.email import SentEmail as SentEmail

from tempest_fastapi_sdk import _bundled_email_templates as _bundled_email_templates
from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.email", "tempest_common.storage")

__all__: list[str] = [
    "EmailAttachment",
    "EmailUtils",
    "FakeEmailUtils",
    "SentEmail",
]
