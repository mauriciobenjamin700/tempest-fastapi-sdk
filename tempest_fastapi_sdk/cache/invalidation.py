"""Re-export of ``tempest_common.cache.invalidation`` (#1104)."""

from tempest_common.cache.invalidation import (
    CacheInvalidator as CacheInvalidator,
)
from tempest_common.cache.invalidation import (
    namespace_registry_key as namespace_registry_key,
)
from tempest_common.cache.invalidation import (
    tag_registry_key as tag_registry_key,
)

__all__: list[str] = [
    "CacheInvalidator",
    "namespace_registry_key",
    "tag_registry_key",
]
