"""Async SMTP email sender backed by ``aiosmtplib``.

Re-exported from :mod:`tempest_common.email` (``tempest-common``). Every name
below is the object defined there, not a copy. A test that replaces the
transport patches ``aiosmtplib.send`` or ``aiosmtplib.SMTP``, and the failure
log comes from the ``tempest_common.email.client`` logger.

Requires the ``[email]`` extra. ``aiosmtplib`` is imported by the first
:class:`EmailUtils` built with ``enabled=True`` and Jinja2 by the first
:meth:`EmailUtils.render_template`, so importing this module needs neither.

The common code raises ``EmailDeliveryError`` and ``IntegrationDisabledError``
through ``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_extracted_errors``), so importing it alone
raises ``EmailDeliveryException`` and ``IntegrationDisabledException`` without
loading FastAPI until one is raised. It also registers the SDK's own templates
(:mod:`tempest_fastapi_sdk._bundled_email_templates`), so a mailer without a
``template_dir`` still renders the activation and password-reset e-mails.
"""

from tempest_common.email.client import EmailUtils as EmailUtils

from tempest_fastapi_sdk import _bundled_email_templates as _bundled_email_templates
from tempest_fastapi_sdk._extracted_errors import register_extracted_errors
from tempest_fastapi_sdk.utils._email_models import (
    DEFAULT_BULK_BATCH_SIZE as DEFAULT_BULK_BATCH_SIZE,
)
from tempest_fastapi_sdk.utils._email_models import (
    DEFAULT_BULK_CONCURRENCY as DEFAULT_BULK_CONCURRENCY,
)
from tempest_fastapi_sdk.utils._email_models import BulkEmailReport as BulkEmailReport
from tempest_fastapi_sdk.utils._email_models import EmailAttachment as EmailAttachment
from tempest_fastapi_sdk.utils._email_models import FailedRecipient as FailedRecipient
from tempest_fastapi_sdk.utils._email_models import (
    _guess_content_type as _guess_content_type,
)

register_extracted_errors("tempest_common.email", "tempest_common.storage")

__all__: list[str] = [
    "DEFAULT_BULK_BATCH_SIZE",
    "DEFAULT_BULK_CONCURRENCY",
    "BulkEmailReport",
    "EmailAttachment",
    "EmailUtils",
    "FailedRecipient",
]
