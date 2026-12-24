"""Pydantic DTOs for the bundled auth flows.

Every schema in this module inherits from :class:`BaseSchema`
(the SDK's gold-standard Pydantic base) so it shares the same
``ConfigDict`` (``extra="ignore"``, ``from_attributes=True``,
``str_strip_whitespace=True``, ``validate_assignment=True``,
``use_enum_values=True``) and exposes ``to_dict`` / ``to_json``.

The schemas split into two groups:

* **Request / response DTOs** consumed by
  :func:`tempest_fastapi_sdk.auth.make_auth_router` — wired into the
  ``signup`` / ``activate`` / ``login`` / ``password-reset``
  endpoints. These end up in the OpenAPI ``/docs`` page so every
  field carries ``title``, ``description`` and ``examples``
  metadata.
* **Service-level value objects** (``ActivationToken``,
  ``ActivationWithheld``, ``PasswordResetToken``) returned by
  :class:`tempest_fastapi_sdk.auth.UserAuthService` to the caller —
  carry the one-time plaintext token alongside the rendered URL
  and expiry so the caller can either mail it, log it, or hand
  it back to the client (dev mode).
"""

from __future__ import annotations

from tempest_fastapi_sdk.auth._schemas_account import (
    ActivationRequestSchema as ActivationRequestSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import (
    ActivationResendResponseSchema as ActivationResendResponseSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import (
    ActivationResponseSchema as ActivationResponseSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import ActivationToken as ActivationToken
from tempest_fastapi_sdk.auth._schemas_account import (
    ActivationWithheld as ActivationWithheld,
)
from tempest_fastapi_sdk.auth._schemas_account import AuthUserSchema as AuthUserSchema
from tempest_fastapi_sdk.auth._schemas_account import (
    CookieLogoutSchema as CookieLogoutSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import (
    LoginResponseSchema as LoginResponseSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import LoginSchema as LoginSchema
from tempest_fastapi_sdk.auth._schemas_account import LogoutSchema as LogoutSchema
from tempest_fastapi_sdk.auth._schemas_account import (
    PasswordChangeSchema as PasswordChangeSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import (
    PasswordResetConfirmSchema as PasswordResetConfirmSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import (
    PasswordResetRequestSchema as PasswordResetRequestSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import (
    PasswordResetResponseSchema as PasswordResetResponseSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import (
    PasswordResetToken as PasswordResetToken,
)
from tempest_fastapi_sdk.auth._schemas_account import RefreshSchema as RefreshSchema
from tempest_fastapi_sdk.auth._schemas_account import (
    SignupResponseSchema as SignupResponseSchema,
)
from tempest_fastapi_sdk.auth._schemas_account import SignupSchema as SignupSchema
from tempest_fastapi_sdk.auth._schemas_factors import (
    EmailChangeConfirmSchema as EmailChangeConfirmSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    EmailChangeRequestSchema as EmailChangeRequestSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    EmailChangeResponseSchema as EmailChangeResponseSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    EmailChangeToken as EmailChangeToken,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    EmailRecoveryRequestSchema as EmailRecoveryRequestSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    EmailVerificationToken as EmailVerificationToken,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    MFAConfirmSchema as MFAConfirmSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    MFADisableSchema as MFADisableSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    MFAEnrollResponseSchema as MFAEnrollResponseSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    MFAEnrollSchema as MFAEnrollSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import MFAVerifySchema as MFAVerifySchema
from tempest_fastapi_sdk.auth._schemas_factors import (
    OAuthAccountSchema as OAuthAccountSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    OAuthTokenLoginSchema as OAuthTokenLoginSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    OAuthUnlinkSchema as OAuthUnlinkSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    WebAuthnAuthenticateBeginSchema as WebAuthnAuthenticateBeginSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    WebAuthnAuthenticateCompleteSchema as WebAuthnAuthenticateCompleteSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    WebAuthnCredentialSchema as WebAuthnCredentialSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    WebAuthnDeleteSchema as WebAuthnDeleteSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    WebAuthnOptionsSchema as WebAuthnOptionsSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    WebAuthnRegisterBeginSchema as WebAuthnRegisterBeginSchema,
)
from tempest_fastapi_sdk.auth._schemas_factors import (
    WebAuthnRegisterCompleteSchema as WebAuthnRegisterCompleteSchema,
)

__all__: list[str] = [
    "ActivationRequestSchema",
    "ActivationResendResponseSchema",
    "ActivationResponseSchema",
    "ActivationToken",
    "ActivationWithheld",
    "AuthUserSchema",
    "CookieLogoutSchema",
    "EmailChangeConfirmSchema",
    "EmailChangeRequestSchema",
    "EmailChangeResponseSchema",
    "EmailChangeToken",
    "EmailRecoveryRequestSchema",
    "EmailVerificationToken",
    "LoginResponseSchema",
    "LoginSchema",
    "LogoutSchema",
    "MFAConfirmSchema",
    "MFADisableSchema",
    "MFAEnrollResponseSchema",
    "MFAEnrollSchema",
    "MFAVerifySchema",
    "OAuthAccountSchema",
    "OAuthTokenLoginSchema",
    "OAuthUnlinkSchema",
    "PasswordChangeSchema",
    "PasswordResetConfirmSchema",
    "PasswordResetRequestSchema",
    "PasswordResetResponseSchema",
    "PasswordResetToken",
    "SignupResponseSchema",
    "SignupSchema",
    "WebAuthnAuthenticateBeginSchema",
]
