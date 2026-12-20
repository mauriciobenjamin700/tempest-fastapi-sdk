"""Object-level permission framework.

Re-exported from :mod:`tempest_common.authz.permissions`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.authz.permissions``, the module whose code reads it.

The common code raises ``ForbiddenError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_common_error_classes``), so importing it
alone keeps raising the SDK classes it raised before.
"""

from tempest_common.authz.permissions import PermissionCheck as PermissionCheck
from tempest_common.authz.permissions import PermissionMixin as PermissionMixin
from tempest_common.authz.permissions import PermissionRegistry as PermissionRegistry
from tempest_common.authz.permissions import PermissionResolver as PermissionResolver
from tempest_common.authz.permissions import SuperuserPredicate as SuperuserPredicate
from tempest_common.authz.permissions import check_permission as check_permission
from tempest_common.authz.permissions import default_registry as default_registry
from tempest_common.authz.permissions import has_perm as has_perm
from tempest_common.authz.permissions import permission as permission

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "PermissionCheck",
    "PermissionMixin",
    "PermissionRegistry",
    "PermissionResolver",
    "SuperuserPredicate",
    "check_permission",
    "default_registry",
    "has_perm",
    "permission",
]
