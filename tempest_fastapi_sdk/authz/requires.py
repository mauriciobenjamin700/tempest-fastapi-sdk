"""Declarative permission decorator over plain guard functions.

Re-exported from :mod:`tempest_common.authz.requires`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.authz.requires``, the module whose code reads it.

The common code raises ``ForbiddenError`` through
``tempest_common.errors.make_error``. The package ``__init__``, which runs
first, registers the SDK exceptions (``register_extracted_errors``), so
importing this module alone raises the SDK classes.
``AppException`` becomes a denial type of ``@requires`` when
:mod:`tempest_fastapi_sdk.exceptions` is imported, which a guard that raises
it has already done.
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
