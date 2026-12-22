"""Email change, MFA, WebAuthn and OAuth DTOs of the auth flows.

Split out of ``tempest_fastapi_sdk/auth/schemas.py`` (#1064); every public name
is re-exported from :mod:`tempest_fastapi_sdk.auth.schemas`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import EmailStr, Field

from tempest_fastapi_sdk.schemas.base import BaseSchema


class EmailChangeRequestSchema(BaseSchema):
    """Request body for ``POST /auth/email-change/request``.

    Used by an **already-authenticated** user to start moving to a new
    email address. The bearer ``access_token`` identifies the user;
    ``current_password`` re-confirms ownership before the change is
    staged. A confirmation link is sent to the NEW address — the change
    only takes effect once that link is confirmed.

    Attributes:
        new_email (EmailStr): The address the user wants to move to.
        current_password (str): The user's current plaintext password,
            re-entered for confirmation. A mismatch returns ``401``.
    """

    new_email: EmailStr = Field(
        title="New email",
        description="The address the user wants to move the account to.",
        examples=["nova@example.com"],
    )
    current_password: str = Field(
        min_length=1,
        title="Current password",
        description="The user's current plaintext password, for confirmation.",
        examples=["my-current-password"],
    )


class EmailChangeConfirmSchema(BaseSchema):
    """Request body for ``POST /auth/email-change/confirm``.

    Carries the opaque token the user copied from the confirmation
    link sent to their new address. The service consumes the token
    (one-shot) and flips the account email to the staged value.

    Attributes:
        token (str): Opaque token issued by ``request``. Plaintext form
            — the SDK stores only the hash.
    """

    token: str = Field(
        min_length=16,
        title="Email-change token",
        description="Opaque token from the confirmation email / response body.",
        examples=["abc123def456…"],
    )


class EmailRecoveryRequestSchema(BaseSchema):
    """Request body for ``POST /auth/email-recovery/request``.

    The **unauthenticated** recovery entry point for a user who lost
    access to their mailbox. Identity is proven by the account password
    (and a valid MFA code when TOTP is enrolled) rather than a bearer
    token. Always returns ``202`` with a generic message so the endpoint
    can't be used to enumerate accounts. On success a confirmation link
    is sent to the NEW address and a security notice to the old one.

    Attributes:
        email (EmailStr): The account's CURRENT (old) email — locates
            the account.
        new_email (EmailStr): The address the user wants to move to.
        current_password (str): The account password, for identity proof.
        mfa_code (str | None): TOTP or recovery code — required when the
            account has MFA enrolled, ignored otherwise.
    """

    email: EmailStr = Field(
        title="Current email",
        description=(
            "The account's current (old) email. The endpoint always "
            "returns 202 — it never leaks whether the email exists."
        ),
        examples=["ana@example.com"],
    )
    new_email: EmailStr = Field(
        title="New email",
        description="The address the user wants to recover the account to.",
        examples=["nova@example.com"],
    )
    current_password: str = Field(
        min_length=1,
        title="Account password",
        description="The account's plaintext password, for identity proof.",
        examples=["my-current-password"],
    )
    mfa_code: str | None = Field(
        default=None,
        title="MFA code",
        description=(
            "6-digit TOTP code or a recovery code. Required when the "
            "account has MFA enrolled; ignored otherwise."
        ),
        examples=[None, "123456", "abcde-fghij"],
    )


class EmailChangeResponseSchema(BaseSchema):
    """Response body for the email change / verify / recovery ``request`` endpoints.

    ``message`` is a generic, constant string. ``confirm_url`` is
    populated only when ``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` or when
    the ``[email]`` extra isn't installed — otherwise the link travels
    only through email.

    Attributes:
        message (str): Human-readable summary of the next step.
        confirm_url (str | None): Confirmation URL when the caller asked
            for an inline response, ``None`` in production.
    """

    message: str = Field(
        title="Message",
        description="Human-readable summary of the next step.",
        examples=["Check your new inbox to confirm the change."],
    )
    confirm_url: str | None = Field(
        default=None,
        title="Confirmation URL",
        description=(
            "Set only when ``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` "
            "(dev mode) or when the ``[email]`` extra is missing. "
            "``None`` in production — the link only goes via email."
        ),
        examples=[None, "http://localhost:3000/confirm-email?token=…"],
    )


class EmailChangeToken(BaseSchema):
    """Service-level result of issuing an email-change token.

    Returned by :meth:`UserAuthService.request_email_change` /
    :meth:`request_email_recovery` when the caller asked the service to
    surface the link (``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` or no
    :class:`EmailUtils` wired). The plaintext token is one-shot, hashed
    at rest, and expires after ``AUTH_EMAIL_CHANGE_TTL_SECONDS``.

    Attributes:
        user_id (UUID): UUID of the user the token authorizes.
        new_email (str): The pending new address the token confirms.
        token (str): Plaintext token — display once, never store.
        url (str): Confirmation URL with the token already substituted
            into ``AUTH_EMAIL_CHANGE_URL_TEMPLATE``.
        expires_at (datetime): UTC timestamp the token becomes invalid.
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the user this email-change token authorizes.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )
    new_email: str = Field(
        title="New email",
        description="The pending new address the token confirms.",
        examples=["nova@example.com"],
    )
    token: str = Field(
        title="Plaintext token",
        description="Opaque token — display once, never persist in cleartext.",
        examples=["abc123def456…"],
    )
    url: str = Field(
        title="Confirmation URL",
        description=(
            "Confirmation URL with the token already substituted. "
            "Derived from ``AUTH_EMAIL_CHANGE_URL_TEMPLATE``."
        ),
        examples=["http://localhost:3000/confirm-email?token=abc123…"],
    )
    expires_at: datetime = Field(
        title="Expires at",
        description="UTC timestamp the token becomes invalid.",
        examples=["2026-06-04T17:00:00Z"],
    )


class EmailVerificationToken(BaseSchema):
    """Service-level result of issuing an email re-verification token.

    Returned by :meth:`UserAuthService.request_email_verification` when
    the caller asked the service to surface the link. Confirms the
    user's CURRENT email (no address change). Expires after
    ``AUTH_EMAIL_VERIFICATION_TTL_SECONDS``.

    Attributes:
        user_id (UUID): UUID of the user the token authorizes.
        token (str): Plaintext token — display once, never store.
        url (str): Verification URL with the token already substituted
            into ``AUTH_EMAIL_VERIFICATION_URL_TEMPLATE``.
        expires_at (datetime): UTC timestamp the token becomes invalid.
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the user this verification token authorizes.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )
    token: str = Field(
        title="Plaintext token",
        description="Opaque token — display once, never persist in cleartext.",
        examples=["abc123def456…"],
    )
    url: str = Field(
        title="Verification URL",
        description=(
            "Verification URL with the token already substituted. "
            "Derived from ``AUTH_EMAIL_VERIFICATION_URL_TEMPLATE``."
        ),
        examples=["http://localhost:3000/verify-email?token=abc123…"],
    )
    expires_at: datetime = Field(
        title="Expires at",
        description="UTC timestamp the token becomes invalid.",
        examples=["2026-06-04T17:00:00Z"],
    )


class MFAEnrollResponseSchema(BaseSchema):
    """Response body for ``POST /auth/mfa/enroll`` — shown ONCE.

    The user is responsible for screenshotting / printing the
    payload before navigating away. The SDK does NOT re-show
    these values; calling ``enroll`` again rotates the secret
    and invalidates every previously issued recovery code.

    Attributes:
        secret (str): Base32 TOTP secret — exposed once so an
            advanced user can copy it manually into a desktop
            password manager (1Password, Bitwarden). Most users
            only scan the QR.
        provisioning_uri (str): ``otpauth://`` URI to render as a
            QR code. Authenticator apps scan it to import the
            secret + issuer + account name in one step.
        provisioning_qr (str | None): ``provisioning_uri`` already
            drawn as a QR code, as a ``data:image/svg+xml;base64,...``
            URI the app drops into an ``<img>``. ``None`` when
            ``segno`` is not installed (it ships with the ``[mfa]``
            extra), so a service without it keeps the same response.
            The image IS the secret: show it once, never log or store it.
        recovery_codes (list[str]): N single-use codes
            (``AUTH_MFA_RECOVERY_CODES_COUNT``, default 10).
            Display prominently — the user MUST save them
            somewhere offline.
    """

    secret: str = Field(
        title="TOTP secret (base32)",
        description=(
            "16-char base32 TOTP secret. Persisted on the user row; "
            "exposed in the response ONCE for manual import into "
            "desktop password managers."
        ),
        examples=["JBSWY3DPEHPK3PXP"],
    )
    provisioning_uri: str = Field(
        title="otpauth:// URI",
        description=(
            "Provisioning URI ready to be encoded as a QR code. "
            "Authenticator apps scan it to import the secret + "
            "issuer + account name in one step."
        ),
        examples=[
            "otpauth://totp/Acme:ana%40example.com?secret=JBSW…&issuer=Acme",
        ],
    )
    provisioning_qr: str | None = Field(
        default=None,
        title="Provisioning QR code (SVG data URI)",
        description=(
            "provisioning_uri drawn as a QR code, as a "
            "data:image/svg+xml;base64 URI ready for an <img>. Null when "
            "the server has no QR encoder installed. Shown ONCE: the "
            "image carries the TOTP secret."
        ),
        examples=["data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDov…"],
    )
    recovery_codes: list[str] = Field(
        default_factory=list,
        title="Single-use recovery codes",
        description=(
            "Plaintext recovery codes shown ONCE. Each can replace "
            "the TOTP code exactly once at login when the user "
            "loses access to their Authenticator app."
        ),
        examples=[["abcde-fghij", "klmno-pqrst", "uvwxy-zabcd"]],
    )


class MFAEnrollSchema(BaseSchema):
    """Request body for ``POST /auth/mfa/enroll``.

    Enrolling a factor locks the account behind whatever authenticator
    reads the secret, so a bearer access token alone is not proof enough:
    with ``AUTH_MFA_ENROLL_REQUIRES_PASSWORD`` on (default) the route
    re-verifies the password before it stages a secret, as
    ``/auth/webauthn/register/begin`` does.

    Attributes:
        current_password (str | None): The account's password. Required
            while ``AUTH_MFA_ENROLL_REQUIRES_PASSWORD`` is on; a missing
            or wrong one answers ``401``.
    """

    current_password: str | None = Field(
        default=None,
        min_length=1,
        title="Account password",
        description=(
            "Plaintext password — re-verified server-side before the "
            "secret is staged. Required unless "
            "``AUTH_MFA_ENROLL_REQUIRES_PASSWORD`` is off."
        ),
        examples=["strong-pass-12-chars"],
    )


class MFAConfirmSchema(BaseSchema):
    """Request body for ``POST /auth/mfa/confirm``."""

    code: str = Field(
        min_length=6,
        max_length=8,
        title="TOTP code",
        description=(
            "6-digit code displayed by the Authenticator app. The "
            "SDK strips spaces / dashes before validation."
        ),
        examples=["123456"],
    )


class MFADisableSchema(BaseSchema):
    """Request body for ``POST /auth/mfa/disable``.

    Requires both the account password AND an active TOTP / recovery
    code so a hijacked session cannot silently disable MFA.
    """

    password: str = Field(
        min_length=1,
        title="Account password",
        description="Plaintext password — re-verified server-side.",
        examples=["strong-pass-12-chars"],
    )
    code: str = Field(
        min_length=6,
        max_length=16,
        title="TOTP code OR recovery code",
        description=(
            "Either a 6-digit code from the Authenticator OR one of "
            "the recovery codes printed at enrollment."
        ),
        examples=["123456", "abcde-fghij"],
    )


class MFAVerifySchema(BaseSchema):
    """Request body for ``POST /auth/mfa/verify``."""

    mfa_token: str = Field(
        min_length=1,
        title="Intermediate MFA token",
        description=(
            "Short-lived JWT returned by ``POST /auth/login`` "
            "when ``mfa_required=True``. Identifies the user the "
            "code belongs to without exposing the user id directly."
        ),
        examples=["eyJhbGciOi…"],
    )
    code: str = Field(
        min_length=6,
        max_length=16,
        title="TOTP code OR recovery code",
        description=(
            "6-digit Authenticator code OR a single-use recovery code from enrollment."
        ),
        examples=["123456", "abcde-fghij"],
    )


class WebAuthnOptionsSchema(BaseSchema):
    """Response body for both ``/auth/webauthn/*/begin`` endpoints.

    Attributes:
        challenge_id (str): Handle naming the server-side ceremony
            state. Echo it back on the matching ``/complete`` call; it
            is single-use, so a captured response cannot be replayed.
        options (dict[str, Any]): The ``publicKey`` payload to hand
            straight to ``navigator.credentials``. Passed through
            verbatim — the shape is the browser's contract, not the
            SDK's, so the SDK does not reshape it.
    """

    challenge_id: str = Field(
        title="Ceremony handle",
        description=(
            "Names the server-side challenge for this ceremony. Send it "
            "back on the ``/complete`` call. Single-use and short-lived "
            "(``AUTH_WEBAUTHN_CHALLENGE_TTL_SECONDS``)."
        ),
        examples=["Rk9vYmFyQmF6UXV1eA"],
    )
    options: dict[str, Any] = Field(
        title="WebAuthn options",
        description=(
            "The object the browser expects: pass ``options.publicKey`` "
            "to ``navigator.credentials.create()`` (registration) or "
            "``navigator.credentials.get()`` (login)."
        ),
        examples=[{"publicKey": {"challenge": "…", "rpId": "example.com"}}],
    )


class WebAuthnRegisterBeginSchema(BaseSchema):
    """Request body for ``POST /auth/webauthn/register/begin``.

    Registering a passkey adds a lasting way into the account, one that
    signs in without the password or the second factor. A bearer access
    token alone is not enough proof for that: the route asks for the
    password, and for the second factor when the account has TOTP
    enrolled, exactly as disabling MFA does.

    Attributes:
        current_password (str): The account's password, re-verified.
        code (str | None): A TOTP code or a recovery code. Required when
            the account has MFA enrolled; ignored otherwise.
    """

    current_password: str = Field(
        min_length=1,
        title="Account password",
        description="Plaintext password — re-verified server-side.",
        examples=["strong-pass-12-chars"],
    )
    code: str | None = Field(
        default=None,
        min_length=6,
        max_length=16,
        title="TOTP code OR recovery code",
        description=(
            "Required when the account has MFA enrolled: a 6-digit code "
            "from the Authenticator OR one of the recovery codes printed "
            "at enrollment."
        ),
        examples=["123456", "abcde-fghij"],
    )


class WebAuthnRegisterCompleteSchema(BaseSchema):
    """Request body for ``POST /auth/webauthn/register/complete``.

    Attributes:
        challenge_id (str): Handle returned by the ``begin`` call.
        credential (dict[str, Any]): The registration response, as
            produced by the browser's WebAuthn JSON serialization.
        name (str | None): Label for this authenticator.
    """

    challenge_id: str = Field(
        min_length=1,
        title="Ceremony handle",
        description="The ``challenge_id`` returned by the begin call.",
        examples=["Rk9vYmFyQmF6UXV1eA"],
    )
    credential: dict[str, Any] = Field(
        title="Registration response",
        description=(
            "What ``navigator.credentials.create()`` returned, serialized "
            "with ``PublicKeyCredential.toJSON()`` (or the equivalent "
            "base64url encoding your client library produces)."
        ),
        examples=[{"id": "…", "rawId": "…", "type": "public-key", "response": {}}],
    )
    name: str | None = Field(
        default=None,
        max_length=120,
        title="Authenticator label",
        description=(
            "Shown in the credential list so a person holding several "
            "passkeys can tell them apart."
        ),
        examples=["YubiKey 5", "iPhone"],
    )


class WebAuthnAuthenticateBeginSchema(BaseSchema):
    """Request body for ``POST /auth/webauthn/authenticate/begin``.

    Attributes:
        email (str | None): Narrows the ceremony to one account's
            credentials. Omit it for the usernameless flow, where the
            authenticator picks the account.
    """

    email: str | None = Field(
        default=None,
        title="Account email (optional)",
        description=(
            "Omit for the passwordless flow — the authenticator offers "
            "the accounts it stores. Pass it to help an authenticator "
            "that keeps no discoverable credential. An unknown address "
            "yields a normal ceremony with an empty credential list, so "
            "the endpoint cannot be used to enumerate accounts."
        ),
        examples=[None, "ana@example.com"],
    )


class WebAuthnAuthenticateCompleteSchema(BaseSchema):
    """Request body for ``POST /auth/webauthn/authenticate/complete``.

    Attributes:
        challenge_id (str): Handle returned by the ``begin`` call.
        credential (dict[str, Any]): The assertion, as produced by the
            browser's WebAuthn JSON serialization.
    """

    challenge_id: str = Field(
        min_length=1,
        title="Ceremony handle",
        description="The ``challenge_id`` returned by the begin call.",
        examples=["Rk9vYmFyQmF6UXV1eA"],
    )
    credential: dict[str, Any] = Field(
        title="Authentication response",
        description=(
            "What ``navigator.credentials.get()`` returned, serialized "
            "with ``PublicKeyCredential.toJSON()``."
        ),
        examples=[{"id": "…", "rawId": "…", "type": "public-key", "response": {}}],
    )


class WebAuthnCredentialSchema(BaseSchema):
    """One registered authenticator, as returned by the listing endpoint.

    Attributes:
        credential_id (str): Base64url credential ID — the value to pass
            back when deleting this credential.
        name (str | None): User-supplied label.
        transports (str | None): Comma-separated transport hints.
        aaguid (str | None): Authenticator model identifier, hex.
        backed_up (bool): Whether the credential is synced.
        created_at (datetime): Registration timestamp.
        last_used_at (datetime | None): Last successful assertion.
    """

    credential_id: str = Field(
        title="Credential ID (base64url)",
        description="Identifies the credential in the delete endpoint.",
        examples=["AQIDBAUGBwgJCgsMDQ4PEA"],
    )
    name: str | None = Field(
        default=None,
        title="Authenticator label",
        description="User-supplied label, or ``null`` when unnamed.",
        examples=["YubiKey 5", None],
    )
    transports: str | None = Field(
        default=None,
        title="Transport hints",
        description="Comma-separated transports reported at registration.",
        examples=["usb,nfc", "internal", None],
    )
    aaguid: str | None = Field(
        default=None,
        title="Authenticator model (AAGUID, hex)",
        description="Informational — never use it for authorization.",
        examples=["d8522d9f575b486688a9ba99fa02f35b"],
    )
    backed_up: bool = Field(
        title="Backed up (synced passkey)",
        description=(
            "``True`` when the authenticator reported the credential as "
            "backed up. A device-bound credential is lost with the "
            "device; a synced one is not."
        ),
        examples=[True, False],
    )
    created_at: datetime = Field(
        title="Registered at",
        description="When the credential was registered.",
        examples=["2026-08-13T12:00:00Z"],
    )
    last_used_at: datetime | None = Field(
        default=None,
        title="Last used at",
        description="Last successful assertion, or ``null`` if never used.",
        examples=["2026-08-13T18:30:00Z", None],
    )


class WebAuthnDeleteSchema(BaseSchema):
    """Request body for ``POST /auth/webauthn/credentials/delete``.

    Attributes:
        credential_id (str): Base64url credential ID to remove.
    """

    credential_id: str = Field(
        min_length=1,
        title="Credential ID (base64url)",
        description="The value the listing endpoint returned.",
        examples=["AQIDBAUGBwgJCgsMDQ4PEA"],
    )


class OAuthAccountSchema(BaseSchema):
    """One linked social identity, as returned by the listing endpoint.

    Deliberately omits the raw provider payload
    (:attr:`~tempest_fastapi_sdk.api.OAuthUser.raw`): it is whatever the
    IdP felt like sending, it is not part of any contract, and it is
    the field most likely to carry something the account owner did not
    expect to see echoed back.

    Attributes:
        provider (str): Provider key — the value to pass back when
            unlinking.
        subject (str): The provider's stable id for this person.
            Opaque; useful for support, never for lookup by the client.
        email (str | None): Email the provider reported at the last
            login through this link.
        email_verified (bool | None): Whether the provider stated it
            verified that address. ``None`` means it said nothing.
        name (str | None): Display name the provider reported.
        picture (str | None): Avatar URL the provider reported.
        created_at (datetime): When the identity was linked.
        last_login_at (datetime | None): Last login through this link.
    """

    provider: str = Field(
        title="Provider key",
        description="Identifies the link in the unlink endpoint.",
        examples=["google", "github", "oidc:auth0"],
    )
    subject: str = Field(
        title="Provider subject",
        description="The provider's stable id for this person.",
        examples=["101234567890123456789"],
    )
    email: str | None = Field(
        default=None,
        title="Email at the provider",
        description="Email the provider reported at the last login.",
        examples=["person@example.com", None],
    )
    email_verified: bool | None = Field(
        default=None,
        title="Provider verified the email",
        description=(
            "Whether the provider stated it verified the address. "
            "``null`` means the provider said nothing either way, "
            "which is not the same as ``false``."
        ),
        examples=[True, False, None],
    )
    name: str | None = Field(
        default=None,
        title="Display name at the provider",
        description="Display name the provider reported.",
        examples=["Ana Souza", None],
    )
    picture: str | None = Field(
        default=None,
        title="Avatar URL",
        description="Profile picture URL the provider reported.",
        examples=["https://lh3.googleusercontent.com/a/…", None],
    )
    created_at: datetime = Field(
        title="Linked at",
        description="When this identity was first linked to the account.",
        examples=["2024-01-02T12:00:00Z"],
    )
    last_login_at: datetime | None = Field(
        default=None,
        title="Last login through this link",
        description=(
            "Timestamp of the most recent callback completed through "
            "this provider. ``null`` before the first one."
        ),
        examples=["2024-01-02T12:00:00Z", None],
    )


class OAuthUnlinkSchema(BaseSchema):
    """Request body for ``POST /auth/oauth/accounts/unlink``.

    Attributes:
        provider (str): Provider key to detach, as the listing endpoint
            reported it.
    """

    provider: str = Field(
        min_length=1,
        title="Provider key",
        description="The value the listing endpoint returned.",
        examples=["google", "github"],
    )


class OAuthTokenLoginSchema(BaseSchema):
    """Request body for ``POST /auth/oauth/{provider}/token``.

    The token-in-hand half of social login. A native mobile client
    completes the provider's own SDK flow on the device and ends up
    holding an access token, with no browser to redirect through the
    ``/login`` → consent → ``/callback`` dance. It posts that token
    here and gets back the same session the redirect flow issues.

    The token travels in the **body**, never in the path or the query
    string: a URL is written to the access log, the browser history and
    every ``Referer`` header on the way, and this value is a live
    credential at the provider.

    Attributes:
        access_token (str): The provider's OAuth2 access token, as the
            device SDK returned it. Exchanged for the profile through
            the registered client's ``fetch_user``, so a forged or
            expired one fails at the provider rather than here.
        token_type (str): Scheme the ``Authorization`` header will use
            when the SDK calls the provider's userinfo endpoint.
            Defaults to ``Bearer``, which is what every provider the SDK
            ships a client for expects.
    """

    access_token: str = Field(
        min_length=1,
        title="Provider access token",
        description=(
            "The OAuth2 access token the device SDK obtained from the "
            "provider. Sent in the body — never in the URL — because it "
            "is a live credential."
        ),
        examples=["ya29.a0AfH6SM..."],
    )
    token_type: str = Field(
        default="Bearer",
        min_length=1,
        title="Token type",
        description=(
            "Authorization scheme used when calling the provider's userinfo endpoint."
        ),
        examples=["Bearer"],
    )
