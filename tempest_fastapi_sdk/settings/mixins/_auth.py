"""Auth flow and OAuth provider settings mixins."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator

from tempest_fastapi_sdk.settings.base import BaseAppSettings
from tempest_fastapi_sdk.settings.kwargs import (
    GitHubOAuthKwargs,
    GoogleOAuthKwargs,
)
from tempest_fastapi_sdk.settings.mixins._auth_base import _AuthSettingsBase
from tempest_fastapi_sdk.settings.mixins._shared import (
    AUTH_EMAIL_LINK_FIELDS,
    email_link_violation,
)


class AuthSettings(_AuthSettingsBase):
    """Configuration for the bundled signup / activation / reset flows.

    Consumed by :class:`tempest_fastapi_sdk.auth.UserAuthService`
    and :func:`tempest_fastapi_sdk.auth.make_auth_router`. Each flag
    has a sensible production default; flip ``AUTH_AUTO_ACTIVATE``
    or ``AUTH_RETURN_TOKEN_IN_RESPONSE`` only in dev / CI.

    Without :class:`EnvironmentSettings` composed, the service reads the
    ``ENV`` environment variable to decide whether a link may travel in
    the response body, and treats an unset ``ENV`` as production.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        AUTH_SIGNUP_ENABLED (bool): Kill-switch mounting
            ``POST /auth/signup``. Default: ``True``.
        AUTH_AUTO_ACTIVATE (bool): Mark users active on signup, skipping the
            activation email. Default: ``False``.
        AUTH_RETURN_TOKEN_IN_RESPONSE (bool): Include the activation / reset
            link in the JSON response. Default: ``False``.
        AUTH_ACTIVATION_TTL_SECONDS (int): How long an activation token stays
            valid. Default: ``604800``.
        AUTH_PASSWORD_RESET_TTL_SECONDS (int): How long a password-reset
            token stays valid. Default: ``3600``.
        AUTH_ACTIVATION_URL_TEMPLATE (str): Front-end activation URL;
            ``{token}`` is substituted.
            Default: ``"http://localhost:3000/activate?token={token}"``.
        AUTH_PASSWORD_RESET_URL_TEMPLATE (str): Front-end reset URL;
            ``{token}`` is substituted.
            Default: ``"http://localhost:3000/reset-password?token={token}"``.
        AUTH_ACTIVATION_TEMPLATE (str): Jinja2 activation email template
            filename. Default: ``"activation.html"``.
        AUTH_PASSWORD_RESET_TEMPLATE (str): Jinja2 password-reset email
            template filename. Default: ``"password_reset.html"``.
        AUTH_EMAIL_BRAND_NAME (str): Name in the header of the bundled
            emails. Empty (default) leaves the header out.
        AUTH_EMAIL_BRAND_COLOR (str): Hex color of the email button and
            accents. Default: ``"#2563eb"``.
        AUTH_EMAIL_BRAND_LOGO_URL (str): Absolute ``http(s)`` URL of a logo
            shown in the email header instead of the name. Empty
            (default) shows the name.
        AUTH_EMAIL_FOOTER_TEXT (str): Extra line in the email footer
            (company, address). Empty by default.
        AUTH_PASSWORD_MIN_LENGTH (int): Minimum accepted password length.
            Default: ``8``.
        AUTH_PASSWORD_MAX_BYTES (int): Maximum accepted password length in
            UTF-8 bytes. Default: ``72`` (the bcrypt limit).
        AUTH_PASSWORD_REQUIRE_COMPLEXITY (bool): Require character-class
            complexity (and >= 8 length). Default: ``False``.
        AUTH_BACKEND_LINKS (bool): Mount backend-rendered activation/reset
            HTML pages. Default: ``False``.
        AUTH_LOGIN_URL (str | None): Login URL shown on backend success
            pages; ``None`` hides the button. Default: ``None``.
        AUTH_ACTIVATION_SUCCESS_TEMPLATE (str): Backend activation success
            page template. Default: ``"activation_success.html"``.
        AUTH_ACTIVATION_ERROR_TEMPLATE (str): Backend activation error page
            template. Default: ``"activation_error.html"``.
        AUTH_PASSWORD_RESET_FORM_TEMPLATE (str): Backend reset form page
            template. Default: ``"password_reset_form.html"``.
        AUTH_PASSWORD_RESET_SUCCESS_TEMPLATE (str): Backend reset success
            page template. Default: ``"password_reset_success.html"``.
        AUTH_PASSWORD_RESET_ERROR_TEMPLATE (str): Backend reset error page
            template. Default: ``"password_reset_error.html"``.
        AUTH_PAGES_PREFIX (str): Mount prefix of
            ``make_auth_pages_router``. Default: ``""`` (site root).
        AUTH_PAGES_LOGIN_REDIRECT (str): Path the pages redirect to after a
            login without ``next``. Default: ``"/"``.
        AUTH_PAGES_LOGOUT_REDIRECT (str | None): Path after logout; ``None``
            goes to the login page. Default: ``None``.
        AUTH_LOGIN_PAGE_TEMPLATE (str): Login page template.
            Default: ``"login.html"``.
        AUTH_LOGIN_MFA_PAGE_TEMPLATE (str): Second-factor page template.
            Default: ``"login_mfa.html"``.
        AUTH_SIGNUP_PAGE_TEMPLATE (str): Signup page template.
            Default: ``"signup.html"``.
        AUTH_SIGNUP_DONE_TEMPLATE (str): "Check your e-mail" page template.
            Default: ``"signup_done.html"``.
        AUTH_ACTIVATION_REQUEST_PAGE_TEMPLATE (str): Resend-activation page
            template. Default: ``"activation_request.html"``.
        AUTH_ACTIVATION_REQUEST_DONE_TEMPLATE (str): Resend-activation
            confirmation template. Default: ``"activation_request_done.html"``.
        AUTH_MFA_ENABLED (bool): Kill-switch enabling the MFA endpoints and
            TOTP login flow. Default: ``False``.
        AUTH_MFA_ISSUER (str): Issuer label shown in the Authenticator app.
            Default: ``"Tempest"``.
        AUTH_MFA_RECOVERY_CODES_COUNT (int): Number of single-use recovery
            codes generated at enrollment. Default: ``10``.
        AUTH_MFA_TOKEN_TTL_SECONDS (int): Lifetime of the intermediate MFA
            login token. Default: ``300``.
        AUTH_MFA_VERIFY_WINDOW (int): TOTP clock-drift tolerance in 30s
            steps. Default: ``1``.
        AUTH_WEBAUTHN_ENABLED (bool): Kill-switch enabling the WebAuthn /
            passkey endpoints. Default: ``False``.
        AUTH_WEBAUTHN_RP_ID (str): Domain the credential is bound to.
            Default: ``""``.
        AUTH_WEBAUTHN_RP_NAME (str): Product name shown by the browser.
            Default: ``"Tempest"``.
        AUTH_WEBAUTHN_ALLOWED_ORIGINS (list[str]): Exact origins allowed
            to complete a ceremony. Default: ``[]`` (the ``fido2`` rule).
        AUTH_WEBAUTHN_USER_VERIFICATION (str): Whether the authenticator
            must verify the user. Default: ``"preferred"``.
        AUTH_WEBAUTHN_RESIDENT_KEY (str): Whether the credential must be
            discoverable. Default: ``"preferred"``.
        AUTH_WEBAUTHN_CHALLENGE_TTL_SECONDS (int): Lifetime of the
            between-request ceremony state. Default: ``300``.
        AUTH_SINGLE_ACTIVE_TOKEN (bool): Issuing an account token spends
            the user's other unused tokens of the same purpose, so only
            the newest link works. Default: ``True``.
        AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS (bool): A password, address
            or MFA recovery change spends the pending password-reset and
            email-change links of every flow. Default: ``True``.
        AUTH_MFA_ENROLL_REQUIRES_PASSWORD (bool): ``/auth/mfa/enroll``
            re-checks the password before staging a secret.
            Default: ``True``.
        AUTH_OAUTH_ENABLED (bool): Kill-switch enabling the social-login
            (``/auth/oauth/*``) endpoints. Default: ``False``.
        AUTH_OAUTH_STATE_COOKIE_NAME (str): Cookie carrying the CSRF
            state between the redirect and the callback.
            Default: ``"oauth_state"``.
        AUTH_OAUTH_STATE_TTL_SECONDS (int): Lifetime of that state.
            Default: ``600``.
        AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL (bool): Attach a new provider
            identity to an existing account when the provider states the
            email is verified. Default: ``False``.
        AUTH_OAUTH_ALLOW_ACCOUNT_CREATION (bool | None): Whether the
            callback may create a user row. Default: ``None``
            (inherits ``AUTH_SIGNUP_ENABLED``).
        AUTH_REVEAL_INACTIVE_ACCOUNT (bool): Answer the right password on
            a deactivated account with ``403`` ``ACCOUNT_INACTIVE`` instead
            of the wrong-password ``401``. Default: ``False``.
        AUTH_EMAIL_VERIFIED_ONLY (bool): ``UserMailer`` and the user
            e-mail channel skip unverified accounts. Default: ``False``.
        AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL (bool): Refuse the sign-in of an
            unverified account. Default: ``False``.
        AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION (bool): Allow marking
            accounts as verified without proof. Default: ``False``.
        AUTH_SEND_EMAILS_IN_BACKGROUND (bool): Send the auth e-mails from
            the request's ``BackgroundTasks`` instead of inline.
            Default: ``False``.
        AUTH_DEFAULT_LOCALE (str): Last-resort language of the bundled
            e-mails and pages (``pt-BR`` or ``en-US``). Default: ``"pt-BR"``.
        AUTH_STAMP_LOCALE_IN_LINK (bool): Stamp the resolved locale onto
            the e-mailed links. Default: ``True``.
        AUTH_EMAIL_CHANGE_TTL_SECONDS (int): How long an e-mail change
            token stays valid. Default: ``3600``.
        AUTH_EMAIL_VERIFICATION_TTL_SECONDS (int): How long an e-mail
            verification token stays valid. Default: ``86400``.
        AUTH_EMAIL_CHANGE_URL_TEMPLATE (str): Front-end e-mail change
            confirmation URL; ``{token}`` is substituted.
            Default: ``"http://localhost:3000/confirm-email?token={token}"``.
        AUTH_EMAIL_VERIFICATION_URL_TEMPLATE (str): Front-end e-mail
            verification URL; ``{token}`` is substituted.
            Default: ``"http://localhost:3000/verify-email?token={token}"``.
        AUTH_EMAIL_CHANGE_TEMPLATE (str): E-mail change confirmation
            e-mail template. Default: ``"email_change.html"``.
        AUTH_EMAIL_VERIFICATION_TEMPLATE (str): E-mail verification
            e-mail template. Default: ``"email_verification.html"``.
        AUTH_EMAIL_CHANGED_NOTICE_TEMPLATE (str): Security notice sent to
            the old address. Default: ``"email_changed_notice.html"``.
        AUTH_EMAIL_CHANGE_NOTIFY_OLD (bool): Send that notice after a
            confirmed change. Default: ``True``.
        AUTH_EMAIL_RECOVERY_ENABLED (bool): Mount the unauthenticated
            ``POST /auth/email-recovery/request``. Default: ``False``.
        AUTH_EMAIL_CHANGE_SUCCESS_TEMPLATE (str): Backend e-mail change
            success page. Default: ``"email_change_success.html"``.
        AUTH_EMAIL_CHANGE_ERROR_TEMPLATE (str): Backend e-mail change
            error page. Default: ``"email_change_error.html"``.
        AUTH_EMAIL_VERIFICATION_SUCCESS_TEMPLATE (str): Backend e-mail
            verification success page.
            Default: ``"email_verification_success.html"``.
        AUTH_EMAIL_VERIFICATION_ERROR_TEMPLATE (str): Backend e-mail
            verification error page.
            Default: ``"email_verification_error.html"``.
        AUTH_TOKEN_DELIVERY (str): How the token pair is delivered
            (``bearer``, ``cookie`` or ``both``). Default: ``"bearer"``.
        AUTH_COOKIE_SECURE (bool): ``Secure`` flag on the auth cookies.
            Default: ``True``.
        AUTH_COOKIE_SAMESITE (str): ``SameSite`` policy of the auth
            cookies (``lax``/``strict``/``none``). Default: ``"lax"``.
        AUTH_COOKIE_DOMAIN (str | None): Explicit cookie ``Domain``;
            ``None`` binds to the issuing host. Default: ``None``.
        AUTH_ACCESS_COOKIE_NAME (str): Cookie carrying the access token.
            Default: ``"access_token"``.
        AUTH_REFRESH_COOKIE_NAME (str): Cookie carrying the refresh token.
            Default: ``"refresh_token"``.
    """

    @model_validator(mode="after")
    def _require_provable_login_email(self) -> Self:
        """Refuse a login rule that no account could ever satisfy.

        Returns:
            Self: The validated settings.

        Raises:
            ValueError: When ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` is on
                together with a flag under which a confirmed link does not
                set ``email_verified_at``.
        """
        if not self.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL:
            return self
        for name in ("AUTH_AUTO_ACTIVATE", "AUTH_RETURN_TOKEN_IN_RESPONSE"):
            if getattr(self, name):
                raise ValueError(
                    f"AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL needs {name}=false: "
                    "with it on, no link proves the address and nobody could "
                    "sign in."
                )
        return self

    def production_violations(self) -> list[str]:
        """Refuse e-mailed links that a real user could not open.

        Every field in :data:`AUTH_EMAIL_LINK_FIELDS` is checked with
        :func:`email_link_violation`: the host must be reachable from
        outside (not ``localhost``, loopback, ``0.0.0.0`` or a reserved
        name) and the scheme must be ``https``. The defaults
        (``http://localhost:3000/...``) fail both.

        Skipped when the e-mail integration cannot send — ``EMAIL_ENABLED``
        off on a composed :class:`EmailSettings` — because the link then
        never leaves the process. Without ``EmailSettings`` composed the
        attribute is absent and the check applies.

        ``AUTH_RETURN_TOKEN_IN_RESPONSE`` is refused regardless of
        ``EMAIL_ENABLED``: it hands the activation, reset, e-mail change
        and recovery links to whoever sent the request.
        ``AUTH_AUTO_ACTIVATE`` is refused the same way: it activates
        every signup without proof that the address belongs to whoever
        signed up.

        Returns:
            list[str]: The parent's entries, one for
            ``AUTH_AUTO_ACTIVATE`` and one for
            ``AUTH_RETURN_TOKEN_IN_RESPONSE`` when each is on, plus at most
            one per template.
        """
        violations: list[str] = super().production_violations()
        if self.AUTH_AUTO_ACTIVATE:
            violations.append(
                "AUTH_AUTO_ACTIVATE: activates every signup without proof "
                "that the e-mail address belongs to whoever signed up"
            )
        if self.AUTH_RETURN_TOKEN_IN_RESPONSE:
            violations.append(
                "AUTH_RETURN_TOKEN_IN_RESPONSE: hands the e-mailed links to "
                "the anonymous caller instead of the mailbox"
            )
        if getattr(self, "EMAIL_ENABLED", True) is False:
            return violations
        for field in AUTH_EMAIL_LINK_FIELDS:
            entry = email_link_violation(field, getattr(self, field))
            if entry is not None:
                violations.append(entry)
        return violations

    AUTH_EMAIL_CHANGE_TTL_SECONDS: int = Field(
        default=3_600,
        ge=60,
        title="Email-change token TTL (seconds)",
        description=(
            "How long a pending email-change confirmation token stays "
            "valid. Defaults to 1 hour — the confirmation link is sent "
            "to the NEW address and this bounds the window an attacker "
            "who intercepts it could act in."
        ),
        examples=[900, 3_600, 7_200],
    )
    AUTH_EMAIL_VERIFICATION_TTL_SECONDS: int = Field(
        default=86_400,
        ge=60,
        title="Email-verification token TTL (seconds)",
        description=(
            "How long a re-verification token for the user's CURRENT "
            "email stays valid. Defaults to 1 day."
        ),
        examples=[3_600, 86_400],
    )
    AUTH_EMAIL_CHANGE_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/confirm-email?token={token}",
        title="Email-change confirmation URL template",
        description=(
            "Front-end URL where the user confirms a pending email "
            "change. ``{token}`` is replaced with the issued token. "
            "Point it at the backend when ``AUTH_BACKEND_LINKS=True``."
        ),
        examples=[
            "http://localhost:3000/confirm-email?token={token}",
            "https://app.example.com/confirm-email/{token}",
        ],
    )
    AUTH_EMAIL_VERIFICATION_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/verify-email?token={token}",
        title="Email re-verification URL template",
        description=(
            "Front-end URL where the user confirms their current email. "
            "``{token}`` is replaced with the issued token."
        ),
        examples=[
            "http://localhost:3000/verify-email?token={token}",
            "https://app.example.com/verify-email/{token}",
        ],
    )
    AUTH_EMAIL_CHANGE_TEMPLATE: str = Field(
        default="email_change.html",
        title="Email-change confirmation email template name",
        description=(
            "Jinja2 template rendered for the confirmation email sent to "
            "the NEW address. Same resolution rules as "
            "``AUTH_ACTIVATION_TEMPLATE``."
        ),
        examples=["email_change.html"],
    )
    AUTH_EMAIL_VERIFICATION_TEMPLATE: str = Field(
        default="email_verification.html",
        title="Email re-verification email template name",
        description=(
            "Jinja2 template rendered for the re-verification email sent "
            "to the user's current address."
        ),
        examples=["email_verification.html"],
    )
    AUTH_EMAIL_CHANGED_NOTICE_TEMPLATE: str = Field(
        default="email_changed_notice.html",
        title="Email-changed security notice template name",
        description=(
            "Jinja2 template rendered for the security alert sent to the "
            "user's OLD address after an email change is confirmed. Sent "
            "only when ``AUTH_EMAIL_CHANGE_NOTIFY_OLD=True``."
        ),
        examples=["email_changed_notice.html"],
    )
    AUTH_EMAIL_CHANGE_NOTIFY_OLD: bool = Field(
        default=True,
        title="Notify the old email on a confirmed change",
        description=(
            "When ``True`` (default), a security alert is sent to the "
            "PREVIOUS email address once an email change is confirmed — "
            "the pattern banks and Google use so a hijacked account "
            "still surfaces the change to the rightful owner. Set "
            "``False`` to skip it."
        ),
        examples=[True, False],
    )
    AUTH_EMAIL_RECOVERY_ENABLED: bool = Field(
        default=False,
        title="Enable the email-recovery endpoint",
        description=(
            "When ``True``, ``make_auth_router`` mounts "
            "``POST /auth/email-recovery/request`` — an UNAUTHENTICATED "
            "endpoint that lets a user who lost access to their mailbox "
            "move to a new email by proving identity with their password "
            "(and a valid MFA code when TOTP is enrolled). Off by default "
            "because it is security-sensitive: enable it deliberately, and "
            "always with ``AUTH_EMAIL_CHANGE_NOTIFY_OLD=True`` so the old "
            "address is alerted."
        ),
        examples=[False, True],
    )
    AUTH_EMAIL_CHANGE_SUCCESS_TEMPLATE: str = Field(
        default="email_change_success.html",
        title="Backend email-change success page template",
        description=(
            "Jinja2 template rendered by ``GET /auth/email-change/{token}`` on success."
        ),
        examples=["email_change_success.html"],
    )
    AUTH_EMAIL_CHANGE_ERROR_TEMPLATE: str = Field(
        default="email_change_error.html",
        title="Backend email-change error page template",
        description=(
            "Jinja2 template rendered when the email-change token is "
            "expired, already used, unknown, or the target email was "
            "taken in the meantime."
        ),
        examples=["email_change_error.html"],
    )
    AUTH_EMAIL_VERIFICATION_SUCCESS_TEMPLATE: str = Field(
        default="email_verification_success.html",
        title="Backend email-verification success page template",
        description=(
            "Jinja2 template rendered by ``GET /auth/email-verify/{token}`` on success."
        ),
        examples=["email_verification_success.html"],
    )
    AUTH_EMAIL_VERIFICATION_ERROR_TEMPLATE: str = Field(
        default="email_verification_error.html",
        title="Backend email-verification error page template",
        description=(
            "Jinja2 template rendered when the verification token is "
            "expired, already used, or unknown."
        ),
        examples=["email_verification_error.html"],
    )
    AUTH_MFA_ENABLED: bool = Field(
        default=False,
        title="MFA endpoints kill-switch",
        description=(
            "When ``True``, ``make_auth_router`` mounts the four "
            "``POST /auth/mfa/*`` endpoints and the login flow "
            "issues an ``mfa_token`` for users with TOTP enabled. "
            "When ``False`` (default), MFA endpoints respond ``404`` "
            "and the login flow ignores any persisted TOTP secret — "
            "useful as a global kill-switch in case of "
            "Authenticator outage."
        ),
        examples=[False, True],
    )
    AUTH_MFA_ISSUER: str = Field(
        default="Tempest",
        title="MFA issuer label",
        description=(
            "Issuer shown next to the user's email inside the "
            "Authenticator app (Google Authenticator, 1Password, "
            "Authy, etc.). Use your product's user-facing name."
        ),
        examples=["Tempest", "Acme Inc.", "MyApp Production"],
    )
    AUTH_MFA_RECOVERY_CODES_COUNT: int = Field(
        default=10,
        ge=2,
        le=50,
        title="Recovery codes per enrollment",
        description=(
            "Number of single-use recovery codes generated when the "
            "user enrolls in MFA. Shown ONCE during enrollment; the "
            "SDK stores only the SHA-256 hash of each code."
        ),
        examples=[6, 10, 20],
    )
    AUTH_MFA_TOKEN_TTL_SECONDS: int = Field(
        default=300,
        ge=30,
        le=900,
        title="Intermediate MFA token TTL (seconds)",
        description=(
            "Lifetime of the short-lived JWT issued after step 1 of "
            "login (password OK) and consumed by step 2 (TOTP code). "
            "Defaults to 5 minutes — long enough for the user to "
            "open their Authenticator, short enough to neutralize "
            "interception."
        ),
        examples=[120, 300, 600],
    )
    AUTH_MFA_VERIFY_WINDOW: int = Field(
        default=1,
        ge=0,
        le=4,
        title="TOTP verification window (30s steps)",
        description=(
            "Tolerance in 30-second steps for clock drift between "
            "the user's device and the server. ``1`` (default) "
            "accepts previous + current + next step (90s window). "
            "Higher values weaken security; ``0`` is strict."
        ),
        examples=[0, 1, 2],
    )
    AUTH_WEBAUTHN_ENABLED: bool = Field(
        default=False,
        title="WebAuthn / passkey endpoints kill-switch",
        description=(
            "When ``True``, ``make_auth_router`` mounts the "
            "``/auth/webauthn/*`` endpoints. Requires a "
            "``WebAuthnService`` passed as ``webauthn=`` and the "
            "``[webauthn]`` extra. When ``False`` (default) the "
            "endpoints do not exist."
        ),
        examples=[False, True],
    )
    AUTH_WEBAUTHN_RP_ID: str = Field(
        default="",
        title="Relying-party ID (the credential's domain)",
        description=(
            "Domain the credential is bound to — the whole phishing "
            "resistance rests on it. Must be the site's origin domain "
            "or a registrable suffix of it (``example.com`` covers "
            "``app.example.com``; the reverse is invalid and the "
            "browser refuses the ceremony). Use ``localhost`` in "
            "development."
        ),
        examples=["example.com", "app.example.com", "localhost"],
    )
    AUTH_WEBAUTHN_RP_NAME: str = Field(
        default="Tempest",
        title="Relying-party display name",
        description=(
            "Product name shown by the browser and stored on the "
            "authenticator next to the credential."
        ),
        examples=["Tempest", "Acme Inc."],
    )
    AUTH_WEBAUTHN_ALLOWED_ORIGINS: list[str] = Field(
        default_factory=list,
        title="Origins accepted during a ceremony",
        description=(
            "Exact origins allowed to complete a ceremony. Empty "
            "(default) applies the ``fido2`` rule: ``https://`` plus "
            "the relying-party ID and its subdomains. Set it when the "
            "frontend runs somewhere that rule does not cover — a Vite "
            "dev server on ``http://localhost:5173``, for instance. "
            "Every entry here is a page allowed to spend the "
            "credential, so keep the list exact."
        ),
        examples=[[], ["https://app.example.com", "http://localhost:5173"]],
    )
    AUTH_WEBAUTHN_USER_VERIFICATION: Literal[
        "required",
        "preferred",
        "discouraged",
    ] = Field(
        default="preferred",
        title="User-verification requirement",
        description=(
            "Whether the authenticator must verify the *user* (PIN, "
            "biometric) and not merely their presence. ``required`` "
            "makes a passkey a genuine two-factor login on its own; "
            "``preferred`` (default) asks for it and accepts a key "
            "that cannot do it; ``discouraged`` skips the prompt."
        ),
        examples=["preferred", "required", "discouraged"],
    )
    AUTH_WEBAUTHN_RESIDENT_KEY: Literal[
        "required",
        "preferred",
        "discouraged",
    ] = Field(
        default="preferred",
        title="Resident (discoverable) credential requirement",
        description=(
            "Whether the authenticator must store the credential so it "
            "can be offered without the site naming an account — what "
            "makes usernameless login possible. ``required`` consumes "
            "one of a security key's limited credential slots; "
            "``preferred`` (default) asks for it without failing when "
            "the key cannot."
        ),
        examples=["preferred", "required", "discouraged"],
    )
    AUTH_WEBAUTHN_CHALLENGE_TTL_SECONDS: int = Field(
        default=300,
        ge=30,
        le=900,
        title="WebAuthn challenge TTL (seconds)",
        description=(
            "Lifetime of the server-side state between the *begin* and "
            "*complete* halves of a ceremony. Defaults to 5 minutes — "
            "long enough to find a security key, short enough that a "
            "captured challenge goes stale. The state is single-use "
            "regardless."
        ),
        examples=[120, 300, 600],
    )
    AUTH_SINGLE_ACTIVE_TOKEN: bool = Field(
        default=True,
        title="Only the newest link of each flow works",
        description=(
            "When ``True`` (default), issuing an account token spends "
            "every unused token of the **same purpose** the user still "
            "has, so only the most recent activation / password-reset / "
            "email-change link opens the account.\n\n"
            "This is the property that makes the victim's own correct "
            "reaction effective. An attacker requests a password reset "
            "for someone else; that person gets a recovery email they "
            "did not ask for, gets suspicious and resets the password "
            "themselves — and without this, the attacker's link stays "
            "valid until ``AUTH_PASSWORD_RESET_TTL_SECONDS``, so a "
            "token leaked through any side channel still resets the "
            "password after the incident looked handled.\n\n"
            "Set ``False`` only for a flow that deliberately keeps "
            "several links alive at once — and note that the SDK "
            "behaved this way before v0.274.0, so this is the flag that "
            "restores it."
        ),
        examples=[True, False],
    )
    AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS: bool = Field(
        default=True,
        title="A credential or address change spends the pending links",
        description=(
            "When ``True`` (default), every transition that changes how "
            "the account is recovered spends the user's unused "
            "password-reset and email-change links, whatever flow issued "
            "them: ``confirm_password_reset``, ``change_password``, "
            "``change_password_with_mfa``, ``admin_set_password`` and "
            "``mfa_reset``. ``confirm_email_change`` spends the pending "
            "password-reset, email-change and email-verification links.\n\n"
            "``AUTH_SINGLE_ACTIVE_TOKEN`` only supersedes links of the "
            "**same** purpose, so without this an email change an "
            "attacker started with a password they once knew still moves "
            "the account after the owner reset the password, and a reset "
            "link mailed to the previous address still sets the password "
            "after the owner moved the account away.\n\n"
            "Set ``False`` to keep the links of other flows alive across "
            "these transitions, as releases up to 1.6.1 did."
        ),
        examples=[True, False],
    )
    AUTH_MFA_ENROLL_REQUIRES_PASSWORD: bool = Field(
        default=True,
        title="TOTP enrollment re-asks for the password",
        description=(
            "When ``True`` (default), ``POST /auth/mfa/enroll`` requires "
            "``current_password`` in the body and checks it "
            "(``UserAuthService.reauthenticate``) before staging a secret, "
            "as ``/auth/webauthn/register/begin`` does. Without it, a "
            "leaked access token alone enrolls a factor its holder "
            "controls: ``/auth/mfa/confirm`` then revokes the owner's "
            "sessions, hands the holder a refreshable pair and leaves the "
            "owner's next login waiting for a code only the holder has.\n\n"
            "Set ``False`` only for accounts that have no password to "
            "re-enter (social-login-only users) and a front end that "
            "proves the owner some other way; the route then accepts the "
            "token alone, as releases up to 1.6.1 did."
        ),
        examples=[True, False],
    )
    AUTH_OAUTH_ENABLED: bool = Field(
        default=False,
        title="Social-login endpoints kill-switch",
        description=(
            "When ``True``, ``make_auth_router`` mounts the "
            "``/auth/oauth/*`` endpoints. Requires at least one "
            "configured client passed as ``oauth_clients=``, a "
            "``UserAuthService`` wired with an ``oauth_account_model``, "
            "and a user model carrying ``NameMixin``; each missing "
            "piece is refused at router construction. When ``False`` "
            "(default) the endpoints do not exist."
        ),
        examples=[False, True],
    )
    AUTH_OAUTH_STATE_COOKIE_NAME: str = Field(
        default="oauth_state",
        title="CSRF state cookie name",
        description=(
            "Cookie the login redirect writes and the callback compares "
            "against the ``state`` query parameter. The comparison is "
            "what makes a forged callback unusable, so the cookie is "
            "``HttpOnly`` and scoped to the auth prefix. It carries the "
            "provider key alongside the random value, so a state minted "
            "for one provider cannot be replayed at another's callback."
        ),
        examples=["oauth_state"],
    )
    AUTH_OAUTH_STATE_TTL_SECONDS: int = Field(
        default=600,
        ge=30,
        le=3600,
        title="CSRF state lifetime (seconds)",
        description=(
            "How long the state cookie survives, and therefore how long "
            "the user has to finish consenting at the provider. Ten "
            "minutes by default — long enough to type a password and "
            "clear a second factor, short enough that an abandoned tab "
            "cannot complete a login an hour later."
        ),
        examples=[300, 600, 900],
    )
    AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL: bool = Field(
        default=False,
        title="Attach a new provider identity to an existing account by email",
        description=(
            "When ``True``, a first-time callback whose email already "
            "belongs to a local account links the two instead of "
            "failing on the unique-email constraint — and **only** when "
            "the provider explicitly states it verified that address "
            "(``email_verified is True``; an unstated flag is not a "
            "yes). Default ``False``, because this is the setting that "
            "turns a provider's word about an email into control of an "
            "existing account: an IdP that lets a user set any address "
            "without proving it hands over every account whose email "
            "was guessed. Turn it on only for providers you trust to "
            "verify, and read the recipe's warning first. The local "
            "account must have proven the address too: the link is "
            "refused unless its ``email_verified_at`` is set, which "
            "only a confirmed mailed link (or a verified social "
            "signup) does — never an admin or CLI activation, "
            "``AUTH_AUTO_ACTIVATE`` or a link returned in the response."
        ),
        examples=[False, True],
    )
    AUTH_OAUTH_ALLOW_ACCOUNT_CREATION: bool | None = Field(
        default=None,
        title="Whether the OAuth callback may create an account",
        description=(
            "The OAuth callback is a signup door too: the first time an "
            "unknown identity arrives, it either creates a user row or "
            "refuses. ``None`` (default) inherits "
            "``AUTH_SIGNUP_ENABLED``, so closing the front door closes "
            "this one with it. Set ``True`` on a closed system that "
            "still wants onboarding through the provider; set ``False`` "
            "to keep an open signup form while restricting social login "
            "to identities an administrator already linked. Either way "
            "an account is created only when the provider states it "
            "verified the email (``email_verified is True``)."
        ),
        examples=[None, True, False],
    )
    AUTH_TOKEN_DELIVERY: Literal["bearer", "cookie", "both"] = Field(
        default="bearer",
        title="How login/refresh return the JWT pair",
        description=(
            "Controls how ``make_auth_router`` delivers the "
            "``access_token`` / ``refresh_token`` pair.\n\n"
            "* ``bearer`` (default) — tokens returned in the JSON body "
            "only; the client stores them and sends "
            "``Authorization: Bearer <token>``. Backward-compatible "
            "behaviour.\n"
            "* ``cookie`` — tokens set as ``HttpOnly`` cookies on the "
            "same ``/auth/login`` / ``/auth/refresh`` / ``/auth/logout`` "
            "paths; the body omits the token values (they stay "
            "``null``). The auth dependency reads the access token from "
            "the cookie. Safer against XSS.\n"
            "* ``both`` — the bearer endpoints stay at ``/auth/*`` and a "
            "parallel set of cookie endpoints is mounted at "
            "``/auth/cookie/*``, so a project can serve web (cookie) and "
            "mobile/API (bearer) clients from one backend."
        ),
        examples=["bearer", "cookie", "both"],
    )
    AUTH_COOKIE_SECURE: bool = Field(
        default=True,
        title="Flag auth cookies as Secure",
        description=(
            "When ``True`` (default) the auth cookies carry the "
            "``Secure`` flag, so browsers only send them back over "
            "HTTPS. Set to ``False`` ONLY when the API is served over "
            "plain HTTP (no TLS terminator in front) — otherwise the "
            "browser drops the cookie and the session never persists. "
            "Only relevant when ``AUTH_TOKEN_DELIVERY`` is ``cookie`` or "
            "``both``."
        ),
        examples=[True, False],
    )
    AUTH_COOKIE_SAMESITE: Literal["lax", "strict", "none"] = Field(
        default="lax",
        title="SameSite attribute for auth cookies",
        description=(
            "``lax`` (default) suits a frontend served from the same "
            "site as the API. A cross-site SPA (different origin) needs "
            "``none`` — which the browser only accepts together with "
            "``AUTH_COOKIE_SECURE=True`` (HTTPS). ``strict`` blocks the "
            "cookie on all cross-site navigations."
        ),
        examples=["lax", "strict", "none"],
    )
    AUTH_COOKIE_DOMAIN: str | None = Field(
        default=None,
        title="Domain for auth cookies",
        description=(
            "Explicit cookie ``Domain``. ``None`` (default) binds the "
            "cookie to the exact host that served the response. Set it "
            "(e.g. ``.example.com``) to share the session across "
            "subdomains."
        ),
        examples=[None, ".example.com"],
    )
    AUTH_ACCESS_COOKIE_NAME: str = Field(
        default="access_token",
        title="Access-token cookie name",
        description="Cookie name that carries the short-lived access token.",
        examples=["access_token"],
    )
    AUTH_REFRESH_COOKIE_NAME: str = Field(
        default="refresh_token",
        title="Refresh-token cookie name",
        description=(
            "Cookie name that carries the long-lived refresh token. "
            "Scoped to the refresh endpoint path so it is not sent on "
            "ordinary requests."
        ),
        examples=["refresh_token"],
    )


class OAuthSettings(BaseAppSettings):
    """Credentials for the bundled social-login providers.

    Splits cleanly from :class:`AuthSettings` along one line: this
    mixin says **who you are at the provider**, and the ``AUTH_OAUTH_*``
    fields of ``AuthSettings`` say **what the bundled router does**. The
    router never reads this mixin — it receives clients the application
    already built — so a project that gets its credentials from a
    secret manager instead of the environment can skip it entirely and
    still use every ``/auth/oauth/*`` endpoint.

    The redirect URI is derived rather than declared. It has to match
    what is registered at the provider *byte for byte*, and it is fully
    determined by the public base URL, the router prefix and the
    provider key — so declaring it separately is one more string to
    keep in sync for no gained freedom. Give the base URL; take the
    callback from :meth:`oauth_redirect_uri`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        OAUTH_REDIRECT_BASE_URL (str): Public origin the provider will
            redirect back to, scheme included and no trailing path
            (e.g. ``"https://api.example.com"``). Default: ``""``.
        OAUTH_GOOGLE_CLIENT_ID (str): OAuth client id from the Google
            Cloud console. Default: ``""``.
        OAUTH_GOOGLE_CLIENT_SECRET (SecretStr): Matching client secret.
            Default: ``""``.
        OAUTH_GOOGLE_EXTRA_AUDIENCES (list[str]): The project's other
            Google client ids — the Android and iOS ones — whose tokens
            ``POST /auth/oauth/google/token`` accepts. Default: ``[]``.
        OAUTH_GITHUB_CLIENT_ID (str): Client id of the GitHub OAuth
            app. Default: ``""``.
        OAUTH_GITHUB_CLIENT_SECRET (SecretStr): Matching client secret.
            Default: ``""``.
    """

    OAUTH_REDIRECT_BASE_URL: str = Field(
        default="",
        title="Public base URL the provider redirects back to",
        description=(
            "Scheme and host this service is reachable at from a "
            "browser, with no trailing slash and no path — the callback "
            "path is appended by ``oauth_redirect_uri``. In "
            "development this is the tunnel or ``http://localhost:8000``, "
            "not the container's internal address: the provider "
            "redirects the *user agent*, not itself."
        ),
        examples=["", "https://api.example.com", "http://localhost:8000"],
    )
    OAUTH_GOOGLE_CLIENT_ID: str = Field(
        default="",
        title="Google OAuth client id",
        description=(
            "``Client ID`` of the OAuth 2.0 credential created under "
            "APIs & Services in the Google Cloud console. Public — it "
            "travels in the authorize URL."
        ),
        examples=["", "1234567890-abc123.apps.googleusercontent.com"],
    )
    OAUTH_GOOGLE_CLIENT_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Google OAuth client secret",
        description=(
            "``Client secret`` paired with the id above. Sent only "
            "server-to-server on the token exchange — never put it in a "
            "frontend bundle."
        ),
        examples=["", "GOCSPX-…"],
    )
    OAUTH_GOOGLE_EXTRA_AUDIENCES: list[str] = Field(
        default_factory=list,
        title="Google client ids of this project's other platforms",
        description=(
            "Google issues one client id per platform, so a token minted "
            "by the Android app carries the **Android** id in ``aud``, "
            "not the one above. List those ids here and the token-in-hand "
            "endpoint accepts them; leave them out and every mobile login "
            "is refused as issued to another application.\n\n"
            "Every value is an application allowed to log people into "
            "this service — put this project's ids here, and only those."
        ),
        examples=[[], ["1234567890-android.apps.googleusercontent.com"]],
    )
    OAUTH_GITHUB_CLIENT_ID: str = Field(
        default="",
        title="GitHub OAuth app client id",
        description=(
            "``Client ID`` of the OAuth app registered under Developer "
            "settings. Public — it travels in the authorize URL."
        ),
        examples=["", "Iv1.a1b2c3d4e5f6"],
    )
    OAUTH_GITHUB_CLIENT_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="GitHub OAuth app client secret",
        description=(
            "``Client secret`` paired with the id above. Sent only "
            "server-to-server on the token exchange."
        ),
        examples=["", "ghp_…"],
    )

    def oauth_redirect_uri(self, provider: str, *, prefix: str = "/auth") -> str:
        """Build the callback URL to register with ``provider``.

        The value must match the provider's registered redirect URI
        exactly — a trailing slash or an ``http`` where the console
        holds ``https`` is rejected at the *authorize* step, before the
        user ever sees a consent screen, which makes it look like a
        credential problem. Deriving it here keeps the string that
        reaches the provider and the string the router serves as one
        expression.

        Args:
            provider (str): Provider key as the router routes it
                (``"google"``, ``"github"``, or whatever key the
                application registered an ``OIDCProvider`` under).
            prefix (str): The ``make_auth_router`` prefix. Defaults to
                ``"/auth"``; pass the same value you passed the router
                if you changed it.

        Returns:
            str: The absolute callback URL.
        """
        return (
            f"{self.OAUTH_REDIRECT_BASE_URL.rstrip('/')}"
            f"{prefix}/oauth/{provider}/callback"
        )

    def google_kwargs(self, *, prefix: str = "/auth") -> GoogleOAuthKwargs:
        """Map these settings onto ``GoogleOAuthClient``.

        ```python
        from tempest_fastapi_sdk.api import GoogleOAuthClient

        client: GoogleOAuthClient = GoogleOAuthClient(**settings.google_kwargs())
        ```

        Args:
            prefix (str): The ``make_auth_router`` prefix, forwarded to
                :meth:`oauth_redirect_uri`. Defaults to ``"/auth"``.

        Returns:
            GoogleOAuthKwargs: ``client_id``, ``client_secret``, the derived
            ``redirect_uri`` and ``extra_audiences`` — the last one being
            what lets a token minted by this project's Android or iOS
            client pass the token-in-hand endpoint's audience check.
            Scopes are left to the client's own defaults
            (``openid email profile``).
        """
        return {
            "client_id": self.OAUTH_GOOGLE_CLIENT_ID,
            "client_secret": self.OAUTH_GOOGLE_CLIENT_SECRET.get_secret_value(),
            "redirect_uri": self.oauth_redirect_uri("google", prefix=prefix),
            "extra_audiences": list(self.OAUTH_GOOGLE_EXTRA_AUDIENCES),
        }

    def github_kwargs(self, *, prefix: str = "/auth") -> GitHubOAuthKwargs:
        """Map these settings onto ``GitHubOAuthClient``.

        Args:
            prefix (str): The ``make_auth_router`` prefix, forwarded to
                :meth:`oauth_redirect_uri`. Defaults to ``"/auth"``.

        Returns:
            GitHubOAuthKwargs: ``client_id``, ``client_secret`` and the
            derived ``redirect_uri``. Scopes are left to the client's
            own defaults (``read:user user:email``).
        """
        return {
            "client_id": self.OAUTH_GITHUB_CLIENT_ID,
            "client_secret": self.OAUTH_GITHUB_CLIENT_SECRET.get_secret_value(),
            "redirect_uri": self.oauth_redirect_uri("github", prefix=prefix),
        }
