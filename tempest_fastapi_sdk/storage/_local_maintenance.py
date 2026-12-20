"""Re-export of ``tempest_common.storage._local_maintenance`` (#1104)."""

from tempest_common.storage._local_maintenance import (
    _LocalMaintenanceMixin as _LocalMaintenanceMixin,
)

__all__: list[str] = ["_LocalMaintenanceMixin"]
