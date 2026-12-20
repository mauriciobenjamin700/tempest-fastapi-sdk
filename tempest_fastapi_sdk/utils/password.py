"""Password hashing helpers backed by bcrypt.

Re-exported from :mod:`tempest_common.security.password`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.security.password``, the module whose code reads it.

The common code raises ``PasswordTooLongError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_common_error_classes``), so importing it
alone keeps raising the SDK classes it raised before.
"""

from tempest_common.security.password import (
    DEFAULT_GENERATED_PASSWORD_LENGTH as DEFAULT_GENERATED_PASSWORD_LENGTH,
)
from tempest_common.security.password import PasswordPolicy as PasswordPolicy
from tempest_common.security.password import (
    PasswordPolicyViolation as PasswordPolicyViolation,
)
from tempest_common.security.password import (
    PasswordSettingsLike as PasswordSettingsLike,
)
from tempest_common.security.password import PasswordUtils as PasswordUtils
from tempest_common.security.password import (
    PasswordViolationCodeEnum as PasswordViolationCodeEnum,
)
from tempest_common.security.password import (
    check_password_policy as check_password_policy,
)
from tempest_common.security.password import generate_password as generate_password

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "DEFAULT_GENERATED_PASSWORD_LENGTH",
    "PasswordPolicy",
    "PasswordPolicyViolation",
    "PasswordSettingsLike",
    "PasswordUtils",
    "PasswordViolationCodeEnum",
    "check_password_policy",
    "generate_password",
]
