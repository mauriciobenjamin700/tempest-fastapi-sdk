"""Declarative permission decorator over plain guard functions.

Re-exported from :mod:`tempest_common.authz.requires`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.authz.requires``, the module whose code reads it.

The common code raises ``ForbiddenError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_common_error_classes``), so importing it
alone keeps raising the SDK classes it raised before. It also
registers ``AppException`` as a denial type of ``@requires``.
"""

from tempest_common.authz.requires import USER_PARAM_NAMES as USER_PARAM_NAMES
from tempest_common.authz.requires import Guard as Guard
from tempest_common.authz.requires import GuardContractWarning as GuardContractWarning
from tempest_common.authz.requires import (
    TempestPermissionError as TempestPermissionError,
)
from tempest_common.authz.requires import declared_guards as declared_guards
from tempest_common.authz.requires import guard_metadata as guard_metadata
from tempest_common.authz.requires import guarded_user_param as guarded_user_param
from tempest_common.authz.requires import requires as requires

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "USER_PARAM_NAMES",
    "Guard",
    "GuardContractWarning",
    "TempestPermissionError",
    "declared_guards",
    "guard_metadata",
    "guarded_user_param",
    "requires",
]
