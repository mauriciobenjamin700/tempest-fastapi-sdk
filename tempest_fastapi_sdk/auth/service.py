"""User auth flows — signup, activation, login, password reset.

Implements every step of the local-account lifecycle on top of
the SDK primitives:

* :class:`tempest_fastapi_sdk.utils.PasswordUtils` for bcrypt hashing.
* :class:`tempest_fastapi_sdk.utils.JWTUtils` for token issuance.
* :func:`tempest_fastapi_sdk.utils.generate_opaque_token` /
  :func:`hash_opaque_token` for one-shot activation + reset
  tokens (plaintext returned once, hash persisted).
* :class:`tempest_fastapi_sdk.utils.EmailUtils` (optional) for
  template-rendered transactional mail.

The service is generic over the concrete ``UserModel`` and
``UserTokenModel`` the consuming project ships — pattern matches
the rest of the SDK so the same code runs against any
:class:`BaseUserModel` subclass.
"""

from __future__ import annotations

from tempest_fastapi_sdk.auth._service_core import (
    SIGNUP_PROTECTED_FIELDS as SIGNUP_PROTECTED_FIELDS,
)
from tempest_fastapi_sdk.auth._service_core import (
    revoke_user_refresh_tokens as revoke_user_refresh_tokens,
)
from tempest_fastapi_sdk.auth._service_verification import AuthVerificationFlows
from tempest_fastapi_sdk.auth.schemas import ActivationToken as ActivationToken
from tempest_fastapi_sdk.auth.schemas import EmailChangeToken as EmailChangeToken
from tempest_fastapi_sdk.auth.schemas import (
    EmailVerificationToken as EmailVerificationToken,
)
from tempest_fastapi_sdk.auth.schemas import PasswordResetToken as PasswordResetToken


class UserAuthService(AuthVerificationFlows):
    """Compose ``UserModel`` + ``UserTokenModel`` into a full auth flow.

    Example:

        >>> service = UserAuthService(
        ...     db=db,
        ...     user_model=UserModel,
        ...     token_model=UserTokenModel,
        ...     auth_settings=settings,
        ...     jwt_settings=settings,
        ...     email=email_utils,
        ... )
        >>> async with db.get_session_context() as s:
        ...     result = await service.signup(s, payload)

    The core flow methods take the active ``AsyncSession`` explicitly
    so callers control the transaction boundary. The only exception is
    :meth:`load_user` (and the :meth:`current_user_dependency` it backs),
    which opens its own short-lived session from the ``db=`` handle so
    it can serve as a one-argument FastAPI dependency loader.
    """


__all__: list[str] = [
    "SIGNUP_PROTECTED_FIELDS",
    "ActivationToken",
    "EmailChangeToken",
    "EmailVerificationToken",
    "PasswordResetToken",
    "UserAuthService",
    "revoke_user_refresh_tokens",
]
