"""Bundled auth flow — signup, activation, password reset.

Exposes a service + router pair so a scaffolded project can mount
end-to-end account management in one wiring call. Requires the
``[auth]`` extra for password hashing and JWT issuance;
``[email]`` is optional — in development, the
``AUTH_RETURN_TOKEN_IN_RESPONSE`` setting returns the activation / reset
links in the JSON response body instead of mailing them.

Re-exports use the PEP 484 ``from x import Y as Y`` explicit
re-export form combined with ``__all__`` so every type-checker
(mypy, pyright, pylance, basedpyright) accepts
``from tempest_fastapi_sdk.auth import UserAuthService`` without
a "private import usage" / "is not exported" diagnostic.
"""

from tempest_fastapi_sdk.auth.exceptions import (
    AccountInactiveException as AccountInactiveException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    AuthExceptions as AuthExceptions,
)
from tempest_fastapi_sdk.auth.exceptions import (
    EmailLinkForbiddenException as EmailLinkForbiddenException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    EmailNotVerifiedException as EmailNotVerifiedException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    ImpersonatedSessionForbiddenException as ImpersonatedSessionForbiddenException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    LoginThrottledException as LoginThrottledException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    MFAAlreadyEnrolledException as MFAAlreadyEnrolledException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    MFANotEnrolledException as MFANotEnrolledException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    MfaThrottledException as MfaThrottledException,
)
from tempest_fastapi_sdk.auth.exceptions import (
    SignupThrottledException as SignupThrottledException,
)
from tempest_fastapi_sdk.auth.firebase import (
    DEFAULT_FIREBASE_APP_NAME as DEFAULT_FIREBASE_APP_NAME,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseAuth as FirebaseAuth,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseCredentialError as FirebaseCredentialError,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseIdentity as FirebaseIdentity,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseTokenExpiredError as FirebaseTokenExpiredError,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseTokenInvalidError as FirebaseTokenInvalidError,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseTokenMissingError as FirebaseTokenMissingError,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseTokenRevokedError as FirebaseTokenRevokedError,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseUnavailableError as FirebaseUnavailableError,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseUserDisabledError as FirebaseUserDisabledError,
)
from tempest_fastapi_sdk.auth.firebase import (
    FirebaseUserResolver as FirebaseUserResolver,
)
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum as AuthFlowEnum
from tempest_fastapi_sdk.auth.form_csrf import FormCSRF as FormCSRF
from tempest_fastapi_sdk.auth.form_csrf import is_local_path as is_local_path
from tempest_fastapi_sdk.auth.guards import FlagGuard as FlagGuard
from tempest_fastapi_sdk.auth.guards import GuardException as GuardException
from tempest_fastapi_sdk.auth.guards import make_flag_guard as make_flag_guard
from tempest_fastapi_sdk.auth.guards import make_value_guard as make_value_guard
from tempest_fastapi_sdk.auth.guards import require_active as require_active
from tempest_fastapi_sdk.auth.guards import require_admin as require_admin
from tempest_fastapi_sdk.auth.guards import (
    require_authenticated as require_authenticated,
)
from tempest_fastapi_sdk.auth.introspection import (
    IntrospectionAuth as IntrospectionAuth,
)
from tempest_fastapi_sdk.auth.locale import (
    AUTH_DEFAULT_DISPLAY_NAME as AUTH_DEFAULT_DISPLAY_NAME,
)
from tempest_fastapi_sdk.auth.locale import (
    DEFAULT_AUTH_LOCALE as DEFAULT_AUTH_LOCALE,
)
from tempest_fastapi_sdk.auth.locale import (
    LOCALE_QUERY_PARAM as LOCALE_QUERY_PARAM,
)
from tempest_fastapi_sdk.auth.locale import SUPPORTED_LOCALES as SUPPORTED_LOCALES
from tempest_fastapi_sdk.auth.locale import (
    default_display_name as default_display_name,
)
from tempest_fastapi_sdk.auth.locale import format_expires_at as format_expires_at
from tempest_fastapi_sdk.auth.locale import negotiate_locale as negotiate_locale
from tempest_fastapi_sdk.auth.locale import normalize_locale as normalize_locale
from tempest_fastapi_sdk.auth.locale import resolve_locale as resolve_locale
from tempest_fastapi_sdk.auth.locale import stamp_locale as stamp_locale
from tempest_fastapi_sdk.auth.pages import (
    make_auth_pages_router as make_auth_pages_router,
)
from tempest_fastapi_sdk.auth.router import (
    LOGIN_THROTTLE_MAX_ATTEMPTS as LOGIN_THROTTLE_MAX_ATTEMPTS,
)
from tempest_fastapi_sdk.auth.router import (
    LOGIN_THROTTLE_WINDOW_SECONDS as LOGIN_THROTTLE_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.auth.router import (
    LOGIN_THROTTLED_MESSAGE as LOGIN_THROTTLED_MESSAGE,
)
from tempest_fastapi_sdk.auth.router import (
    MFA_THROTTLE_MAX_ATTEMPTS as MFA_THROTTLE_MAX_ATTEMPTS,
)
from tempest_fastapi_sdk.auth.router import (
    MFA_THROTTLE_WINDOW_SECONDS as MFA_THROTTLE_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.auth.router import (
    SIGNUP_THROTTLED_MESSAGE as SIGNUP_THROTTLED_MESSAGE,
)
from tempest_fastapi_sdk.auth.router import SignupHook as SignupHook
from tempest_fastapi_sdk.auth.router import make_auth_router as make_auth_router
from tempest_fastapi_sdk.auth.schemas import (
    ActivationRequestSchema as ActivationRequestSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    ActivationResendResponseSchema as ActivationResendResponseSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    ActivationResponseSchema as ActivationResponseSchema,
)
from tempest_fastapi_sdk.auth.schemas import ActivationToken as ActivationToken
from tempest_fastapi_sdk.auth.schemas import (
    ActivationWithheld as ActivationWithheld,
)
from tempest_fastapi_sdk.auth.schemas import AuthUserSchema as AuthUserSchema
from tempest_fastapi_sdk.auth.schemas import CookieLogoutSchema as CookieLogoutSchema
from tempest_fastapi_sdk.auth.schemas import (
    EmailChangeConfirmSchema as EmailChangeConfirmSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    EmailChangeRequestSchema as EmailChangeRequestSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    EmailChangeResponseSchema as EmailChangeResponseSchema,
)
from tempest_fastapi_sdk.auth.schemas import EmailChangeToken as EmailChangeToken
from tempest_fastapi_sdk.auth.schemas import (
    EmailRecoveryRequestSchema as EmailRecoveryRequestSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    EmailVerificationToken as EmailVerificationToken,
)
from tempest_fastapi_sdk.auth.schemas import (
    LoginResponseSchema as LoginResponseSchema,
)
from tempest_fastapi_sdk.auth.schemas import LoginSchema as LoginSchema
from tempest_fastapi_sdk.auth.schemas import LogoutSchema as LogoutSchema
from tempest_fastapi_sdk.auth.schemas import MFAConfirmSchema as MFAConfirmSchema
from tempest_fastapi_sdk.auth.schemas import MFADisableSchema as MFADisableSchema
from tempest_fastapi_sdk.auth.schemas import (
    MFAEnrollResponseSchema as MFAEnrollResponseSchema,
)
from tempest_fastapi_sdk.auth.schemas import MFAEnrollSchema as MFAEnrollSchema
from tempest_fastapi_sdk.auth.schemas import MFAVerifySchema as MFAVerifySchema
from tempest_fastapi_sdk.auth.schemas import (
    OAuthAccountSchema as OAuthAccountSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    OAuthTokenLoginSchema as OAuthTokenLoginSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    OAuthUnlinkSchema as OAuthUnlinkSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    PasswordChangeSchema as PasswordChangeSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    PasswordResetConfirmSchema as PasswordResetConfirmSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    PasswordResetRequestSchema as PasswordResetRequestSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    PasswordResetResponseSchema as PasswordResetResponseSchema,
)
from tempest_fastapi_sdk.auth.schemas import PasswordResetToken as PasswordResetToken
from tempest_fastapi_sdk.auth.schemas import RefreshSchema as RefreshSchema
from tempest_fastapi_sdk.auth.schemas import (
    SignupResponseSchema as SignupResponseSchema,
)
from tempest_fastapi_sdk.auth.schemas import SignupSchema as SignupSchema
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnAuthenticateBeginSchema as WebAuthnAuthenticateBeginSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnAuthenticateCompleteSchema as WebAuthnAuthenticateCompleteSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnCredentialSchema as WebAuthnCredentialSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnDeleteSchema as WebAuthnDeleteSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnOptionsSchema as WebAuthnOptionsSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnRegisterBeginSchema as WebAuthnRegisterBeginSchema,
)
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnRegisterCompleteSchema as WebAuthnRegisterCompleteSchema,
)
from tempest_fastapi_sdk.auth.service import (
    SIGNUP_PROTECTED_FIELDS as SIGNUP_PROTECTED_FIELDS,
)
from tempest_fastapi_sdk.auth.service import UserAuthService as UserAuthService
from tempest_fastapi_sdk.auth.service import (
    revoke_user_refresh_tokens as revoke_user_refresh_tokens,
)
from tempest_fastapi_sdk.auth.signing_key import (
    JWT_SERVICE_SECRET_NAME as JWT_SERVICE_SECRET_NAME,
)
from tempest_fastapi_sdk.auth.signing_key import bind_jwt_secret as bind_jwt_secret
from tempest_fastapi_sdk.auth.token_delivery import (
    AuthCookieConfig as AuthCookieConfig,
)
from tempest_fastapi_sdk.auth.token_delivery import TokenDelivery as TokenDelivery
from tempest_fastapi_sdk.auth.token_delivery import (
    apply_auth_cookies as apply_auth_cookies,
)
from tempest_fastapi_sdk.auth.token_delivery import (
    clear_auth_cookies as clear_auth_cookies,
)
from tempest_fastapi_sdk.auth.user_mailer import UserMailer as UserMailer
from tempest_fastapi_sdk.auth.user_mailer import (
    UserMailOutcomeEnum as UserMailOutcomeEnum,
)
from tempest_fastapi_sdk.auth.user_mailer import UserMailTransport as UserMailTransport
from tempest_fastapi_sdk.auth.user_mailer import verified_email as verified_email
from tempest_fastapi_sdk.auth.webauthn import (
    MemoryWebAuthnChallengeStore as MemoryWebAuthnChallengeStore,
)
from tempest_fastapi_sdk.auth.webauthn import (
    RedisWebAuthnChallengeStore as RedisWebAuthnChallengeStore,
)
from tempest_fastapi_sdk.auth.webauthn import (
    WebAuthnChallengeStore as WebAuthnChallengeStore,
)
from tempest_fastapi_sdk.auth.webauthn import WebAuthnService as WebAuthnService
from tempest_fastapi_sdk.utils.blocks import BlockRegistry as BlockRegistry

__all__: list[str] = [
    "AUTH_DEFAULT_DISPLAY_NAME",
    "DEFAULT_AUTH_LOCALE",
    "DEFAULT_FIREBASE_APP_NAME",
    "JWT_SERVICE_SECRET_NAME",
    "LOCALE_QUERY_PARAM",
    "LOGIN_THROTTLED_MESSAGE",
    "LOGIN_THROTTLE_MAX_ATTEMPTS",
    "LOGIN_THROTTLE_WINDOW_SECONDS",
    "MFA_THROTTLE_MAX_ATTEMPTS",
    "MFA_THROTTLE_WINDOW_SECONDS",
    "SIGNUP_PROTECTED_FIELDS",
    "SIGNUP_THROTTLED_MESSAGE",
    "SUPPORTED_LOCALES",
    "AccountInactiveException",
    "ActivationRequestSchema",
    "ActivationResendResponseSchema",
    "ActivationResponseSchema",
    "ActivationToken",
    "ActivationWithheld",
    "AuthCookieConfig",
    "AuthExceptions",
    "AuthFlowEnum",
    "AuthUserSchema",
    "BlockRegistry",
    "CookieLogoutSchema",
    "EmailChangeConfirmSchema",
    "EmailChangeRequestSchema",
    "EmailChangeResponseSchema",
    "EmailChangeToken",
    "EmailLinkForbiddenException",
    "EmailNotVerifiedException",
    "EmailRecoveryRequestSchema",
    "EmailVerificationToken",
    "FirebaseAuth",
    "FirebaseCredentialError",
    "FirebaseIdentity",
    "FirebaseTokenExpiredError",
    "FirebaseTokenInvalidError",
    "FirebaseTokenMissingError",
    "FirebaseTokenRevokedError",
    "FirebaseUnavailableError",
    "FirebaseUserDisabledError",
    "FirebaseUserResolver",
    "FlagGuard",
    "FormCSRF",
    "GuardException",
    "ImpersonatedSessionForbiddenException",
    "IntrospectionAuth",
    "LoginResponseSchema",
    "LoginSchema",
    "LoginThrottledException",
    "LogoutSchema",
    "MFAAlreadyEnrolledException",
    "MFAConfirmSchema",
    "MFADisableSchema",
    "MFAEnrollResponseSchema",
    "MFAEnrollSchema",
    "MFANotEnrolledException",
    "MFAVerifySchema",
    "MemoryWebAuthnChallengeStore",
    "MfaThrottledException",
    "OAuthAccountSchema",
    "OAuthTokenLoginSchema",
    "OAuthUnlinkSchema",
    "PasswordChangeSchema",
    "PasswordResetConfirmSchema",
    "PasswordResetRequestSchema",
    "PasswordResetResponseSchema",
    "PasswordResetToken",
    "RedisWebAuthnChallengeStore",
    "RefreshSchema",
    "SignupHook",
    "SignupResponseSchema",
    "SignupSchema",
    "SignupThrottledException",
    "TokenDelivery",
    "UserAuthService",
    "UserMailOutcomeEnum",
    "UserMailTransport",
    "UserMailer",
    "WebAuthnAuthenticateBeginSchema",
    "WebAuthnAuthenticateCompleteSchema",
    "WebAuthnChallengeStore",
    "WebAuthnCredentialSchema",
    "WebAuthnDeleteSchema",
    "WebAuthnOptionsSchema",
    "WebAuthnRegisterBeginSchema",
    "WebAuthnRegisterCompleteSchema",
    "WebAuthnService",
    "apply_auth_cookies",
    "bind_jwt_secret",
    "clear_auth_cookies",
    "default_display_name",
    "format_expires_at",
    "is_local_path",
    "make_auth_pages_router",
    "make_auth_router",
    "make_flag_guard",
    "make_value_guard",
    "negotiate_locale",
    "normalize_locale",
    "require_active",
    "require_admin",
    "require_authenticated",
    "resolve_locale",
    "revoke_user_refresh_tokens",
    "stamp_locale",
    "verified_email",
]
