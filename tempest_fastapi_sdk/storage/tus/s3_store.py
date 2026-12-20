"""Re-export of ``tempest_common.storage.tus.s3_store`` (#1104)."""

from tempest_common.storage.tus.s3_store import (
    DEFAULT_S3_TUS_MIN_CHUNK_SIZE as DEFAULT_S3_TUS_MIN_CHUNK_SIZE,
)
from tempest_common.storage.tus.s3_store import (
    TUS_ASSEMBLY_SPOOL_BYTES as TUS_ASSEMBLY_SPOOL_BYTES,
)
from tempest_common.storage.tus.s3_store import (
    S3TusStore as S3TusStore,
)
from tempest_common.storage.tus.s3_store import (
    TusObjectClient as TusObjectClient,
)

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "DEFAULT_S3_TUS_MIN_CHUNK_SIZE",
    "TUS_ASSEMBLY_SPOOL_BYTES",
    "S3TusStore",
    "TusObjectClient",
]
