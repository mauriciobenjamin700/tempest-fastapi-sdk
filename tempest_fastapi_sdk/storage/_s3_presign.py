"""Re-export of ``tempest_common.storage._s3_presign`` (#1104)."""

from tempest_common.storage._s3_presign import (
    _S3PresignMixin as _S3PresignMixin,
)

__all__: list[str] = ["_S3PresignMixin"]
