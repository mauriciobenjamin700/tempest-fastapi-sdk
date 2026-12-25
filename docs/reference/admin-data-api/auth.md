---
description: "O fluxo de autenticação embutido: cadastro, ativação, login, reset de senha, JWT, OAuth e MFA TOTP."
---

# `tempest_fastapi_sdk.auth`

O fluxo de autenticação embutido: cadastro, ativação, login, reset de senha, JWT, OAuth e MFA TOTP.

[« Admin, dados e API](../admin-data-api.md)

---

::: tempest_fastapi_sdk.auth.service.UserAuthService
    options:
      inherited_members: true
::: tempest_fastapi_sdk.auth.service.revoke_user_refresh_tokens
::: tempest_fastapi_sdk.auth.service.SIGNUP_PROTECTED_FIELDS
::: tempest_fastapi_sdk.auth.introspection.IntrospectionAuth
::: tempest_fastapi_sdk.auth.firebase.FirebaseAuth
::: tempest_fastapi_sdk.auth.firebase.FirebaseIdentity
::: tempest_fastapi_sdk.auth.firebase.FirebaseUserResolver
::: tempest_fastapi_sdk.auth.firebase.FirebaseCredentialError
::: tempest_fastapi_sdk.auth.firebase.FirebaseTokenMissingError
::: tempest_fastapi_sdk.auth.firebase.FirebaseTokenInvalidError
::: tempest_fastapi_sdk.auth.firebase.FirebaseTokenExpiredError
::: tempest_fastapi_sdk.auth.firebase.FirebaseTokenRevokedError
::: tempest_fastapi_sdk.auth.firebase.FirebaseUserDisabledError
::: tempest_fastapi_sdk.auth.firebase.FirebaseUnavailableError
::: tempest_fastapi_sdk.auth.exceptions.MFAAlreadyEnrolledException
::: tempest_fastapi_sdk.auth.exceptions.MFANotEnrolledException
::: tempest_fastapi_sdk.auth.exceptions.AccountInactiveException
::: tempest_fastapi_sdk.auth.exceptions.EmailLinkForbiddenException
::: tempest_fastapi_sdk.auth.exceptions.AuthExceptions
::: tempest_fastapi_sdk.auth.exceptions.LoginThrottledException
::: tempest_fastapi_sdk.auth.exceptions.MfaThrottledException
::: tempest_fastapi_sdk.auth.exceptions.SignupThrottledException
::: tempest_fastapi_sdk.auth.firebase.DEFAULT_FIREBASE_APP_NAME
::: tempest_fastapi_sdk.auth.router.make_auth_router
::: tempest_fastapi_sdk.auth.pages.make_auth_pages_router
::: tempest_fastapi_sdk.auth.form_csrf.FormCSRF
::: tempest_fastapi_sdk.auth.form_csrf.is_local_path
::: tempest_fastapi_sdk.auth.router.LOGIN_THROTTLE_MAX_ATTEMPTS
::: tempest_fastapi_sdk.auth.router.LOGIN_THROTTLE_WINDOW_SECONDS
::: tempest_fastapi_sdk.auth.router.LOGIN_THROTTLED_MESSAGE
::: tempest_fastapi_sdk.auth.router.MFA_THROTTLE_MAX_ATTEMPTS
::: tempest_fastapi_sdk.auth.router.MFA_THROTTLE_WINDOW_SECONDS
::: tempest_fastapi_sdk.auth.router.SIGNUP_THROTTLED_MESSAGE
::: tempest_fastapi_sdk.auth.guards.require_authenticated
::: tempest_fastapi_sdk.auth.guards.require_active
::: tempest_fastapi_sdk.auth.guards.require_admin
::: tempest_fastapi_sdk.auth.guards.make_flag_guard
::: tempest_fastapi_sdk.auth.guards.make_value_guard
::: tempest_fastapi_sdk.auth.guards.FlagGuard
::: tempest_fastapi_sdk.auth.schemas.SignupSchema
::: tempest_fastapi_sdk.auth.schemas.SignupResponseSchema
::: tempest_fastapi_sdk.auth.schemas.LoginSchema
::: tempest_fastapi_sdk.auth.schemas.LoginResponseSchema
::: tempest_fastapi_sdk.auth.schemas.ActivationResponseSchema
::: tempest_fastapi_sdk.auth.schemas.ActivationRequestSchema
::: tempest_fastapi_sdk.auth.schemas.ActivationResendResponseSchema
::: tempest_fastapi_sdk.auth.schemas.PasswordResetRequestSchema
::: tempest_fastapi_sdk.auth.schemas.PasswordResetResponseSchema
::: tempest_fastapi_sdk.auth.schemas.PasswordResetConfirmSchema
::: tempest_fastapi_sdk.auth.schemas.ActivationToken
::: tempest_fastapi_sdk.auth.schemas.ActivationWithheld
::: tempest_fastapi_sdk.auth.schemas.PasswordResetToken
::: tempest_fastapi_sdk.auth.schemas.MFAEnrollResponseSchema
::: tempest_fastapi_sdk.auth.schemas.MFAConfirmSchema
::: tempest_fastapi_sdk.auth.schemas.MFAVerifySchema
::: tempest_fastapi_sdk.auth.schemas.MFADisableSchema
::: tempest_fastapi_sdk.auth.schemas.OAuthAccountSchema
::: tempest_fastapi_sdk.auth.schemas.OAuthUnlinkSchema
::: tempest_fastapi_sdk.auth.webauthn.WebAuthnService
::: tempest_fastapi_sdk.auth.webauthn.WebAuthnChallengeStore
::: tempest_fastapi_sdk.auth.webauthn.MemoryWebAuthnChallengeStore
::: tempest_fastapi_sdk.auth.webauthn.RedisWebAuthnChallengeStore
::: tempest_fastapi_sdk.auth.webauthn.CHALLENGE_ID_BYTES
::: tempest_fastapi_sdk.auth.schemas.WebAuthnOptionsSchema
::: tempest_fastapi_sdk.auth.schemas.WebAuthnRegisterBeginSchema
::: tempest_fastapi_sdk.auth.schemas.WebAuthnRegisterCompleteSchema
::: tempest_fastapi_sdk.auth.schemas.WebAuthnAuthenticateBeginSchema
::: tempest_fastapi_sdk.auth.schemas.WebAuthnAuthenticateCompleteSchema
::: tempest_fastapi_sdk.auth.schemas.WebAuthnCredentialSchema
::: tempest_fastapi_sdk.auth.schemas.WebAuthnDeleteSchema

::: tempest_fastapi_sdk.auth.guards.GuardException
::: tempest_fastapi_sdk.auth.locale.AUTH_DEFAULT_DISPLAY_NAME
::: tempest_fastapi_sdk.auth.locale.DEFAULT_AUTH_LOCALE
::: tempest_fastapi_sdk.auth.locale.default_display_name
::: tempest_fastapi_sdk.auth.locale.format_expires_at
::: tempest_fastapi_sdk.auth.locale.LOCALE_QUERY_PARAM
::: tempest_fastapi_sdk.auth.locale.negotiate_locale
::: tempest_fastapi_sdk.auth.locale.normalize_locale
::: tempest_fastapi_sdk.auth.locale.resolve_locale
::: tempest_fastapi_sdk.auth.locale.stamp_locale
::: tempest_fastapi_sdk.auth.locale.SUPPORTED_LOCALES
::: tempest_fastapi_sdk.auth.router.SignupHook
::: tempest_fastapi_sdk.auth.flows.AuthFlowEnum
::: tempest_fastapi_sdk.auth.schemas.AuthUserSchema
::: tempest_fastapi_sdk.auth.schemas.CookieLogoutSchema
::: tempest_fastapi_sdk.auth.schemas.EmailChangeConfirmSchema
::: tempest_fastapi_sdk.auth.schemas.EmailChangeRequestSchema
::: tempest_fastapi_sdk.auth.schemas.EmailChangeResponseSchema
::: tempest_fastapi_sdk.auth.schemas.EmailChangeToken
::: tempest_fastapi_sdk.auth.schemas.EmailRecoveryRequestSchema
::: tempest_fastapi_sdk.auth.schemas.EmailVerificationToken
::: tempest_fastapi_sdk.auth.schemas.LogoutSchema
::: tempest_fastapi_sdk.auth.schemas.OAuthTokenLoginSchema
::: tempest_fastapi_sdk.auth.schemas.PasswordChangeSchema
::: tempest_fastapi_sdk.auth.schemas.RefreshSchema
::: tempest_fastapi_sdk.auth.signing_key.bind_jwt_secret
::: tempest_fastapi_sdk.auth.signing_key.JWT_SERVICE_SECRET_NAME
::: tempest_fastapi_sdk.auth.token_delivery.apply_auth_cookies
::: tempest_fastapi_sdk.auth.token_delivery.AuthCookieConfig
::: tempest_fastapi_sdk.auth.token_delivery.clear_auth_cookies
::: tempest_fastapi_sdk.auth.token_delivery.TokenDelivery
