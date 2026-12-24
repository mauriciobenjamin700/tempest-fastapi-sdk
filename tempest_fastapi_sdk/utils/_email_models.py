"""Value types and constants of :mod:`tempest_fastapi_sdk.utils.email`.

Re-exported from :mod:`tempest_common.email.models` (``tempest-common``). Every
name below is the object defined there, not a copy.
"""

from tempest_common.email.models import (
    DEFAULT_BULK_BATCH_SIZE as DEFAULT_BULK_BATCH_SIZE,
)
from tempest_common.email.models import (
    DEFAULT_BULK_CONCURRENCY as DEFAULT_BULK_CONCURRENCY,
)
from tempest_common.email.models import BulkEmailReport as BulkEmailReport
from tempest_common.email.models import EmailAttachment as EmailAttachment
from tempest_common.email.models import FailedRecipient as FailedRecipient
from tempest_common.email.models import _guess_content_type as _guess_content_type

__all__: list[str] = [
    "DEFAULT_BULK_BATCH_SIZE",
    "DEFAULT_BULK_CONCURRENCY",
    "BulkEmailReport",
    "EmailAttachment",
    "FailedRecipient",
]
