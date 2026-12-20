"""Re-export of ``tempest_common.storage._errors`` (#1104)."""

from tempest_common.storage._errors import (
    S3_NOT_FOUND_CODES as S3_NOT_FOUND_CODES,
)
from tempest_common.storage._errors import (
    S3_UNAVAILABLE_CODES as S3_UNAVAILABLE_CODES,
)
from tempest_common.storage._errors import (
    UNAVAILABLE_HTTP_STATUSES as UNAVAILABLE_HTTP_STATUSES,
)
from tempest_common.storage._errors import call_s3 as call_s3
from tempest_common.storage._errors import run_s3 as run_s3
from tempest_common.storage._errors import (
    translate_storage_error as translate_storage_error,
)

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "S3_NOT_FOUND_CODES",
    "S3_UNAVAILABLE_CODES",
    "UNAVAILABLE_HTTP_STATUSES",
    "call_s3",
    "run_s3",
    "translate_storage_error",
]
