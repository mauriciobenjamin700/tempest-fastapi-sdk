"""Re-export of ``tempest_common.storage._local_read`` (#1104)."""

from tempest_common.storage._local_read import (
    _LocalReadMixin as _LocalReadMixin,
)

__all__: list[str] = ["_LocalReadMixin"]
