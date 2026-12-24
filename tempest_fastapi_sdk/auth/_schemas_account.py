"""Signup, activation, login, password and account DTOs of the auth flows.

Split out of ``tempest_fastapi_sdk/auth/schemas.py`` (#1064); every public name
is re-exported from :mod:`tempest_fastapi_sdk.auth.schemas`.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import EmailStr, Field

from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.schemas.response import BaseResponseSchema


class SignupSchema(BaseSchema):
    """Request body for ``POST /auth/signup``.

    Carries the credentials and the optional display name a new
    account starts with. The email is normalized to lowercase
    before insert (matches the unique-index convention every SDK
    user table follows); the password is hashed with bcrypt by
    :class:`tempest_fastapi_sdk.utils.PasswordUtils` and never stored
    in plaintext.

    Attributes:
        email (EmailStr): Login identifier — validated by
            ``email-validator`` so malformed addresses fail at
            the Pydantic layer (422) instead of at insert time.
        password (str): Plaintext password. The schema only rejects an
            empty string; the *configured* minimum length (default 12)
            and optional complexity rules are the single source of
            truth and are applied by :class:`UserAuthService`, so
            lowering / raising ``AUTH_PASSWORD_MIN_LENGTH`` (or toggling
            ``AUTH_PASSWORD_REQUIRE_COMPLEXITY``) takes effect on the
            router path without the schema fighting it.
        name (str | None): Optional display name shown in the
            admin UI / front-end profile. ``None`` keeps the
            column ``NULL``.
    """

    email: EmailStr = Field(
        title="Email",
        description="Login identifier — normalized to lowercase before insert.",
        examples=["ana@example.com"],
    )
    password: str = Field(
        min_length=1,
        title="Password",
        description=(
            "Plaintext password — hashed with bcrypt before storage. "
            "The schema only rejects empty strings; the effective "
            "minimum length and complexity come from "
            "``AUTH_PASSWORD_MIN_LENGTH`` / "
            "``AUTH_PASSWORD_REQUIRE_COMPLEXITY`` and are enforced "
            "server-side."
        ),
        examples=["correct-horse-battery-staple"],
    )
    name: str | None = Field(
        default=None,
        max_length=120,
        title="Display name",
        description="Optional display name shown in the admin / UI.",
        examples=[None, "Ana Souza"],
    )


class SignupResponseSchema(BaseSchema):
    """Response body for ``POST /auth/signup``.

    The shape depends on the active settings:

    * When ``AUTH_AUTO_ACTIVATE=True`` the user is born active,
      ``activation_required=False`` and both ``access_token`` /
      ``refresh_token`` are populated — the client can log in
      immediately.
    * When ``AUTH_AUTO_ACTIVATE=False`` (production default) the
      user must confirm the activation link before logging in.
      ``activation_required=True``, the tokens stay ``None`` and
      ``activation_url`` is set only when
      ``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` (dev).

    Attributes:
        user_id (UUID): Primary key of the freshly-inserted row.
        activation_required (bool): Whether the user still needs
            to confirm via the activation link.
        activation_url (str | None): Front-end URL the user must
            visit, set only with ``AUTH_RETURN_TOKEN_IN_RESPONSE=True``.
            ``None`` otherwise.
        access_token (str | None): Short-lived JWT. Only set
            when ``activation_required=False``.
        refresh_token (str | None): Long-lived JWT. Only set
            when ``activation_required=False``.
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the freshly-created row.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )
    activation_required: bool = Field(
        title="Activation required",
        description="``True`` when the user must confirm the activation link.",
        examples=[True, False],
    )
    activation_url: str | None = Field(
        default=None,
        title="Activation URL",
        description=(
            "The front-end URL the user must visit to confirm, set "
            "only when ``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` (dev "
            "mode). ``None`` in production — the link only goes via "
            "email — and when ``AUTH_AUTO_ACTIVATE`` skipped activation."
        ),
        examples=[None, "http://localhost:3000/activate?token=…"],
    )
    access_token: str | None = Field(
        default=None,
        title="JWT access token",
        description=(
            "Short-lived bearer token. Set only when ``activation_required=False``."
        ),
        examples=[None, "eyJhbGciOi…"],
    )
    refresh_token: str | None = Field(
        default=None,
        title="JWT refresh token",
        description=(
            "Long-lived refresh token used by ``POST /auth/refresh``. "
            "Set only when ``activation_required=False``."
        ),
        examples=[None, "eyJhbGciOi…"],
    )


class ActivationRequestSchema(BaseSchema):
    """Request body for ``POST /auth/activation/request``.

    The endpoint always answers ``202`` with the same generic message —
    for an unknown address, for an account that is already active, and
    for a genuine re-send alike — so probing it cannot enumerate
    accounts.

    Attributes:
        email (EmailStr): Email of the account whose activation link
            never arrived.
    """

    email: EmailStr = Field(
        ...,
        description="Email of the account waiting for activation.",
        examples=["user@example.com"],
    )


class ActivationResendResponseSchema(BaseSchema):
    """Response body for ``POST /auth/activation/request``.

    Attributes:
        message (str): Generic sentence, identical in every case.
        activation_url (str | None): The ready-to-use link, set only
            when ``AUTH_RETURN_TOKEN_IN_RESPONSE`` is on **and** the
            account was really pending. ``None`` otherwise, including
            when the link was emailed.
    """

    message: str = Field(
        ...,
        description="Generic confirmation, identical whatever the outcome.",
        examples=["If the email matches a pending account, a link was sent."],
    )
    activation_url: str | None = Field(
        default=None,
        description="Activation link, when the caller surfaces it instead of emailing.",
        examples=[None, "https://app.example.com/activate/abc123"],
    )


class ActivationResponseSchema(BaseSchema):
    """Response body for ``POST /auth/activate/{token}``.

    Returned after the SDK has consumed a one-shot activation
    token and flipped the user's ``is_active=True``. The user is
    automatically logged in — both JWTs are issued so the
    front-end can complete the post-confirmation redirect in one
    round-trip.

    Two shapes packed into one schema, as in
    :class:`LoginResponseSchema`. A fresh signup has no factor, so
    it never branches; but ``/activation/request`` can issue a link
    for a deactivated account that *does* have TOTP enrolled, and
    then the route follows ``/login`` and answers ``mfa_required``.

    Attributes:
        user_id (UUID): UUID of the freshly-activated user.
        access_token (str | None): Short-lived JWT — ``None`` when
            ``mfa_required=True``.
        refresh_token (str | None): Long-lived JWT — ``None`` when
            ``mfa_required=True``.
        mfa_required (bool): When ``True``, the caller must submit
            the TOTP code via ``POST /auth/mfa/verify`` to complete
            the login.
        mfa_token (str | None): Short-lived JWT the caller passes
            back to ``POST /auth/mfa/verify`` together with the TOTP
            code. Populated only when ``mfa_required=True``.
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the activated user.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )
    access_token: str | None = Field(
        default=None,
        title="JWT access token",
        description=(
            "Short-lived bearer token issued on successful activation. "
            "``None`` when ``mfa_required=True``."
        ),
        examples=["eyJhbGciOi…", None],
    )
    refresh_token: str | None = Field(
        default=None,
        title="JWT refresh token",
        description=(
            "Long-lived token for the refresh endpoint. ``None`` when "
            "``mfa_required=True``."
        ),
        examples=["eyJhbGciOi…", None],
    )
    mfa_required: bool = Field(
        default=False,
        title="MFA step required",
        description=(
            "When ``True``, the caller must complete step 2 via "
            "``POST /auth/mfa/verify``. ``False`` (default) signals a "
            "fully authenticated response — the JWT pair is in the body."
        ),
        examples=[False, True],
    )
    mfa_token: str | None = Field(
        default=None,
        title="Intermediate MFA token",
        description=(
            "Short-lived JWT carried back to ``POST /auth/mfa/verify`` "
            "together with the TOTP code. Populated only when "
            "``mfa_required=True``."
        ),
        examples=[None, "eyJhbGciOi…"],
    )


class LoginSchema(BaseSchema):
    """Request body for ``POST /auth/login``.

    Standard email + password authentication. Both error paths
    (wrong password / unknown email / inactive user) collapse
    into the same generic ``UnauthorizedException`` so attackers
    can't enumerate accounts by reading the response.

    Attributes:
        email (EmailStr): Login identifier.
        password (str): Plaintext password — verified against
            the bcrypt hash stored on the row.
    """

    email: EmailStr = Field(
        title="Email",
        description="Login identifier.",
        examples=["ana@example.com"],
    )
    password: str = Field(
        title="Password",
        description="Plaintext password.",
        examples=["correct-horse-battery-staple"],
    )


class LoginResponseSchema(BaseSchema):
    """Response body for ``POST /auth/login`` and the password-reset confirm.

    Two shapes packed into one schema so callers can branch on
    ``mfa_required`` without parsing different JSON layouts:

    * **Normal login (or MFA disabled / not enrolled)** —
      ``mfa_required=False``, ``access_token`` + ``refresh_token``
      populated, ``mfa_token=None``.
    * **MFA required (step 1 of two-step login)** —
      ``mfa_required=True``, ``access_token`` /
      ``refresh_token=None``, ``mfa_token`` populated. The
      frontend prompts for the TOTP code and replays it via
      ``POST /auth/mfa/verify`` to swap the short-lived token for
      the real JWT pair.

    The bundled router reuses this shape for ``POST /auth/login``,
    ``POST /auth/password-reset/confirm``, ``POST /auth/mfa/confirm`` and
    ``POST /auth/password-change``, since each of them ends with an
    authenticated session or, for an account with MFA enrolled, with the
    challenge ``/auth/mfa/verify`` completes.

    Attributes:
        user_id (UUID): UUID of the authenticated user.
        access_token (str | None): Short-lived JWT — populated only
            when ``mfa_required=False``.
        refresh_token (str | None): Long-lived JWT — populated
            only when ``mfa_required=False``.
        mfa_required (bool): When ``True``, the caller MUST submit
            the TOTP code via ``POST /auth/mfa/verify`` to
            complete the login.
        mfa_token (str | None): Short-lived JWT (5-minute TTL by
            default) the caller passes back to
            ``POST /auth/mfa/verify`` together with the TOTP code.
            Populated only when ``mfa_required=True``.
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the authenticated user.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )
    access_token: str | None = Field(
        default=None,
        title="JWT access token",
        description=("Short-lived bearer token. ``None`` when ``mfa_required=True``."),
        examples=["eyJhbGciOi…", None],
    )
    refresh_token: str | None = Field(
        default=None,
        title="JWT refresh token",
        description=("Long-lived refresh token. ``None`` when ``mfa_required=True``."),
        examples=["eyJhbGciOi…", None],
    )
    mfa_required: bool = Field(
        default=False,
        title="MFA step required",
        description=(
            "When ``True``, the caller must complete step 2 via "
            "``POST /auth/mfa/verify``. ``False`` (default) signals "
            "a fully authenticated response — the JWT pair is in "
            "the body."
        ),
        examples=[False, True],
    )
    mfa_token: str | None = Field(
        default=None,
        title="Intermediate MFA token",
        description=(
            "Short-lived JWT (``AUTH_MFA_TOKEN_TTL_SECONDS``, 5min "
            "default) carrying the ``sub`` of the user awaiting "
            "step 2. ``None`` when ``mfa_required=False``."
        ),
        examples=[None, "eyJhbGciOi…"],
    )


class RefreshSchema(BaseSchema):
    """Request body for ``POST /auth/refresh``.

    Carries the long-lived refresh token so the caller can mint a fresh
    ``access_token`` + ``refresh_token`` pair without re-entering their
    email and password. Both tokens rotate on success — store the new
    refresh token and discard the one sent here.

    Attributes:
        refresh_token (str): The refresh JWT issued by login / signup /
            activation / password-reset / mfa-verify. Must still carry
            the ``refresh`` claim and not be expired.
    """

    refresh_token: str = Field(
        title="JWT refresh token",
        description="The long-lived refresh token to exchange for a new pair.",
        examples=["eyJhbGciOi…"],
    )


class LogoutSchema(BaseSchema):
    """Request body for ``POST /auth/logout``.

    Carries the refresh token to revoke so the session can be
    killed before its natural expiry. Only meaningful when the
    service is wired with a ``refresh_token_model`` (DB-backed
    refresh tokens) — in stateless mode the endpoint is not
    mounted, since a stateless JWT cannot be revoked.

    Attributes:
        refresh_token (str): The opaque refresh token to revoke.
            Its whole rotation *family* is revoked, so the
            descendant token a thief may hold dies too.
        all_sessions (bool): When ``True``, end **every** session of
            the user (log out everywhere), not just this token's
            family: the active refresh tokens and the stores registered
            with ``add_session_revoker``. Defaults to ``False``.
    """

    refresh_token: str = Field(
        title="Refresh token",
        description="The opaque refresh token to revoke (its family is killed).",
        examples=["3f7c1a9e8b…"],
    )
    all_sessions: bool = Field(
        default=False,
        title="Revoke every session",
        description=(
            "When ``True``, end every session of the user (log out "
            "everywhere), not just this family."
        ),
        examples=[False, True],
    )


class CookieLogoutSchema(BaseSchema):
    """Optional request body for the cookie-mode logout.

    The refresh token rides in its ``HttpOnly`` cookie, which JavaScript
    cannot read, so the body carries only how far the logout reaches.
    Sending no body ends the current session alone.

    Attributes:
        all_sessions (bool): When ``True``, end **every** session of the
            account the cookie belongs to (log out everywhere): the active
            refresh tokens and the stores registered with
            ``add_session_revoker``. Defaults to ``False``.
    """

    all_sessions: bool = Field(
        default=False,
        title="Revoke every session",
        description=(
            "When ``True``, end every session of the user (log out "
            "everywhere), not just this one."
        ),
        examples=[False, True],
    )


class PasswordResetRequestSchema(BaseSchema):
    """Request body for ``POST /auth/password-reset/request``.

    The endpoint always returns ``202`` with a generic message —
    even when the email isn't on file — so probing the endpoint
    can't enumerate accounts. The reset link travels via email
    (production) or in the response body when
    ``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` (dev).

    Attributes:
        email (EmailStr): Email of the account asking for a
            reset.
    """

    email: EmailStr = Field(
        title="Email",
        description=(
            "Email of the account asking to reset. The endpoint "
            "always returns 202 — never leaks whether the email "
            "exists in the system."
        ),
        examples=["ana@example.com"],
    )


class PasswordResetResponseSchema(BaseSchema):
    """Response body for ``POST /auth/password-reset/request``.

    ``message`` is the same generic string regardless of whether
    the email matched an account. ``reset_url`` is populated only
    when ``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` — otherwise the link
    only travels through SMTP.

    Attributes:
        message (str): Human-readable summary of the next step.
            Always identical across the "email found" / "email
            not found" branches.
        reset_url (str | None): Front-end reset URL when the
            caller asked for an inline response, ``None`` in
            production.
    """

    message: str = Field(
        title="Message",
        description="Human-readable summary of the next step.",
        examples=["If the email matches an account, a reset link was sent."],
    )
    reset_url: str | None = Field(
        default=None,
        title="Reset URL",
        description=(
            "Set only when ``AUTH_RETURN_TOKEN_IN_RESPONSE=True`` "
            "(dev mode). ``None`` in production — the link only goes "
            "via email."
        ),
        examples=[None, "http://localhost:3000/reset-password?token=…"],
    )


class PasswordResetConfirmSchema(BaseSchema):
    """Request body for ``POST /auth/password-reset/confirm``.

    Carries the opaque token the user copied from the reset
    link plus the replacement password. The service consumes the
    token (one-shot — ``used_at`` is stamped) and replaces the
    bcrypt hash atomically.

    Attributes:
        token (str): Opaque token issued by ``request``. The
            plaintext form — the SDK stores only the hash, so
            this value cannot be guessed from the database.
        new_password (str): Plaintext replacement password. The schema
            only rejects empty strings; the effective minimum length
            and complexity come from ``AUTH_PASSWORD_MIN_LENGTH`` /
            ``AUTH_PASSWORD_REQUIRE_COMPLEXITY`` and are applied by the
            service.
    """

    token: str = Field(
        min_length=16,
        title="Reset token",
        description="Opaque token from the reset email / response body.",
        examples=["example-reset-token-0123456789"],
    )
    new_password: str = Field(
        min_length=1,
        title="New password",
        description=(
            "Plaintext replacement password. The schema only rejects "
            "empty strings; the effective minimum length and complexity "
            "come from ``AUTH_PASSWORD_MIN_LENGTH`` / "
            "``AUTH_PASSWORD_REQUIRE_COMPLEXITY``, applied server-side."
        ),
        examples=["new-correct-horse-battery"],
    )


class PasswordChangeSchema(BaseSchema):
    """Request body for ``POST /auth/password-change``.

    Used by an **already-authenticated** user to rotate their own
    password. Unlike the reset flow there is no token — the bearer
    ``access_token`` identifies the user and ``current_password``
    re-confirms ownership before the new password is accepted.

    Attributes:
        current_password (str): The user's current plaintext password,
            re-entered for confirmation. A mismatch is rejected with
            ``401``.
        new_password (str): Plaintext replacement password. The schema
            only rejects empty strings; the effective minimum length
            and complexity come from ``AUTH_PASSWORD_MIN_LENGTH`` /
            ``AUTH_PASSWORD_REQUIRE_COMPLEXITY`` and are applied by the
            service.
        code (str | None): A TOTP code or a recovery code. Only an account
            with MFA enrolled reads it: with a valid code the response
            carries a new pair; without one the password still changes and
            the response is the ``/login`` MFA challenge. Ignored for an
            account without MFA.
    """

    current_password: str = Field(
        min_length=1,
        title="Current password",
        description="The user's current plaintext password, for confirmation.",
        examples=["my-old-password"],
    )
    new_password: str = Field(
        min_length=1,
        title="New password",
        description=(
            "Plaintext replacement password. The schema only rejects "
            "empty strings; the effective minimum length and complexity "
            "come from ``AUTH_PASSWORD_MIN_LENGTH`` / "
            "``AUTH_PASSWORD_REQUIRE_COMPLEXITY``, applied server-side."
        ),
        examples=["new-correct-horse-battery"],
    )
    code: str | None = Field(
        default=None,
        min_length=1,
        title="Second-factor code",
        description=(
            "TOTP or recovery code. Read only for an account with MFA "
            "enrolled: a valid code returns a new token pair; without it the "
            "password still changes and the response is the MFA challenge "
            "``/auth/login`` returns."
        ),
        examples=["123456"],
    )


class AuthUserSchema(BaseResponseSchema):
    """The authenticated account, as returned by ``GET /auth/me``.

    Covers exactly the columns
    :class:`~tempest_fastapi_sdk.db.user_model.BaseUserModel`
    guarantees, so it is safe as the default response model for any
    project: ``id`` / ``is_active`` / ``created_at`` / ``updated_at``
    come from :class:`BaseResponseSchema`, and ``email`` / ``is_admin``
    / ``last_login_at`` / ``email_verified_at`` are added here.

    ``hashed_password`` is deliberately absent. FastAPI serializes the
    handler's return value **through** the response model, so a column
    the schema does not declare never reaches the wire — that is what
    makes the default safe even though the handler hands over the whole
    ORM instance.

    A project whose user table carries extra fields (a display name, an
    avatar, a tenant id) subclasses this and passes the subclass as
    ``me_response_model`` to
    :func:`tempest_fastapi_sdk.auth.make_auth_router`::

        class UserResponseSchema(AuthUserSchema):
            name: str | None = None

    Attributes:
        email (str): The account's login identifier.
        is_admin (bool): Whether the account may reach the admin site.
        last_login_at (datetime | None): Timestamp of the most recent
            successful login; ``None`` for an account that never
            logged in.
        email_verified_at (datetime | None): When ownership of the
            current email was proven; ``None`` when it never was.
    """

    email: EmailStr = Field(
        title="Email",
        description="The account's login identifier.",
        examples=["person@example.com"],
    )
    is_admin: bool = Field(
        title="Is Admin",
        description="Whether the account may reach the admin site.",
        examples=[False, True],
    )
    last_login_at: datetime | None = Field(
        default=None,
        title="Last Login At",
        description=(
            "Timestamp of the most recent successful login. ``None`` "
            "for an account that has never logged in."
        ),
        examples=["2024-01-02T12:00:00Z", None],
    )
    email_verified_at: datetime | None = Field(
        default=None,
        title="Email Verified At",
        description=(
            "When ownership of the current email was proven. ``None`` "
            "for an address that was never proven."
        ),
        examples=["2024-01-02T12:00:00Z", None],
    )


class ActivationToken(BaseSchema):
    """Service-level result of issuing an account-activation token.

    Returned by :meth:`UserAuthService.signup` when activation is
    required — i.e. when ``AUTH_AUTO_ACTIVATE`` is false. The
    plaintext token is included here exactly once; only its
    SHA-256 hash is persisted, so this value cannot be recovered
    later. Use it to mail the activation link, log it during
    tests, or hand it back to the client in dev mode.

    Attributes:
        user_id (UUID): UUID of the user the token authorizes.
        token (str): Plaintext token — show once, never store.
        url (str): Front-end activation URL with the token
            already substituted into ``AUTH_ACTIVATION_URL_TEMPLATE``.
        expires_at (datetime): UTC timestamp the token becomes
            invalid (default 7 days after issuance).
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the user the token authorizes.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )
    token: str = Field(
        title="Plaintext token",
        description="Opaque token — display once, never persist in cleartext.",
        examples=["abc123def456…"],
    )
    url: str = Field(
        title="Activation URL",
        description=(
            "Front-end URL with the token already substituted. "
            "Derived from ``AUTH_ACTIVATION_URL_TEMPLATE``."
        ),
        examples=["http://localhost:3000/activate?token=abc123…"],
    )
    expires_at: datetime = Field(
        title="Expires at",
        description="UTC timestamp the token becomes invalid.",
        examples=["2026-06-11T16:00:00Z"],
    )


class ActivationWithheld(BaseSchema):
    """Service-level result of a signup whose activation link was withheld.

    Returned by :meth:`UserAuthService.signup` in place of an
    :class:`ActivationToken` when ``AUTH_AUTO_ACTIVATE`` is false and the
    ``refuses_email_link`` predicate matches the account just inserted.
    The account exists and is inactive, but no activation token was
    persisted and no email was sent: a link would only fail with
    ``EMAIL_LINK_FORBIDDEN`` when used. Activate such an account out of
    band (``tempest user activate``, an admin action).

    It is a distinct type, and not ``None``, because ``None`` already
    means "born active" to every caller of ``signup`` — the router mints a
    JWT pair on it. Reading this value as ``None`` would log an inactive
    account in.

    Attributes:
        user_id (UUID): UUID of the inactive account.
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the inactive account that received no link.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )


class PasswordResetToken(BaseSchema):
    """Service-level result of issuing a password-reset token.

    Returned by :meth:`UserAuthService.request_password_reset`
    when the email matches a user **and** the caller asked the
    service to surface the link via
    ``AUTH_RETURN_TOKEN_IN_RESPONSE=True``. The plaintext token is
    one-shot, hashed at rest, and expires after
    ``AUTH_PASSWORD_RESET_TTL_SECONDS`` (default 1 hour).

    Attributes:
        user_id (UUID): UUID of the user whose password the
            token authorizes resetting.
        token (str): Plaintext token — display once, never store.
        url (str): Front-end reset URL with the token already
            substituted into ``AUTH_PASSWORD_RESET_URL_TEMPLATE``.
        expires_at (datetime): UTC timestamp the token becomes
            invalid.
    """

    user_id: UUID = Field(
        title="User id",
        description="UUID of the user this reset token authorizes.",
        examples=["7d8e4d5a-9f4b-4c3a-bd0a-1234567890ab"],
    )
    token: str = Field(
        title="Plaintext token",
        description="Opaque token — display once, never persist in cleartext.",
        examples=["abc123def456…"],
    )
    url: str = Field(
        title="Reset URL",
        description=(
            "Front-end URL with the token already substituted. "
            "Derived from ``AUTH_PASSWORD_RESET_URL_TEMPLATE``."
        ),
        examples=["http://localhost:3000/reset-password?token=abc123…"],
    )
    expires_at: datetime = Field(
        title="Expires at",
        description="UTC timestamp the token becomes invalid.",
        examples=["2026-06-04T17:00:00Z"],
    )
