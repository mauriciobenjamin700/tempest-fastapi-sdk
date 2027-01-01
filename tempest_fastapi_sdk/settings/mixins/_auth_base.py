"""First half of the :class:`AuthSettings` fields.

``AuthSettings`` declares more fields than fit in one module under
the 1000-line ceiling, so the signup, activation, reset, branding,
password, locale and auth-pages fields (with their validators) live
on :class:`_AuthSettingsBase`, which ``AuthSettings`` subclasses.
``production_violations`` stays on ``AuthSettings`` so the API reference
keeps rendering it there. Pydantic orders inherited fields before
the subclass' own, so the field order is the one the single class had.
"""

from __future__ import annotations

from pydantic import Field, field_validator

from tempest_fastapi_sdk.settings.base import BaseAppSettings


class _AuthSettingsBase(BaseAppSettings):
    """Signup, activation, reset, branding and auth-pages fields.

    Private base of :class:`AuthSettings`; every field is documented
    on ``AuthSettings`` itself. Not meant to be composed directly.
    """

    AUTH_SIGNUP_ENABLED: bool = Field(
        default=True,
        title="Self-service signup kill-switch",
        description=(
            "When ``False``, ``make_auth_router`` does not mount "
            "``POST /auth/signup`` — the route is absent from the "
            "application and from the OpenAPI schema, so a closed "
            "system where accounts are created by an administrator "
            "does not expose a public registration door. Activation, "
            "password reset and every other endpoint are unaffected: "
            "an admin-created account still completes activation "
            "through ``/auth/activate/{token}``. The "
            "``allow_signup`` argument of ``make_auth_router`` "
            "overrides this per router."
        ),
        examples=[True, False],
    )
    AUTH_AUTO_ACTIVATE: bool = Field(
        default=False,
        title="Auto-activate on signup",
        description=(
            "When ``True``, signup immediately marks the user "
            "active and skips the activation email entirely. "
            "Useful for dev environments where users don't have "
            "real inboxes. Development only: ``ENV=production`` "
            "refuses to build with it on."
        ),
        examples=[False, True],
    )
    AUTH_REVEAL_INACTIVE_ACCOUNT: bool = Field(
        default=False,
        title="Reveal a deactivated account to its owner",
        description=(
            "When ``False`` (default), login on a deactivated account "
            "answers the same ``401`` as a wrong password, so the response "
            "does not reveal which emails have an account. When ``True``, "
            "the **right** password on a deactivated account answers "
            "``403`` ``ACCOUNT_INACTIVE`` instead; a wrong password is "
            "still the generic ``401``. Every branch pays one bcrypt "
            "verification either way."
        ),
        examples=[False, True],
    )
    AUTH_EMAIL_VERIFIED_ONLY: bool = Field(
        default=False,
        title="Mail only verified addresses",
        description=(
            "When ``True``, ``UserMailer`` and "
            "``UserEmailNotificationChannel`` skip every account without "
            "``email_verified_at``. The auth flow's own mail (activation, "
            "verification, password reset, e-mail change) is always sent. "
            "``EmailUtils`` called directly does not apply the rule."
        ),
        examples=[False, True],
    )
    AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL: bool = Field(
        default=False,
        title="Require a verified e-mail to sign in",
        description=(
            "When ``True``, an account without ``email_verified_at`` "
            "cannot sign in or refresh its session: ``403`` "
            "``EMAIL_NOT_VERIFIED``. ``POST /auth/activation/request`` "
            "then mails it a verification link. Refused together with "
            "``AUTH_AUTO_ACTIVATE`` or ``AUTH_RETURN_TOKEN_IN_RESPONSE``, "
            "under which no link proves the address."
        ),
        examples=[False, True],
    )
    AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION: bool = Field(
        default=False,
        title="Allow marking e-mails as verified without proof",
        description=(
            "When ``True``, ``tempest user trust-emails`` and "
            "``trust_unverified_emails`` may mark existing accounts as "
            "verified without a confirmed link. Meant for the migration of "
            "a base that predates ``email_verified_at``."
        ),
        examples=[False, True],
    )
    AUTH_RETURN_TOKEN_IN_RESPONSE: bool = Field(
        default=False,
        title="Return token in HTTP response",
        description=(
            "When ``True``, signup / password-reset endpoints "
            "include the activation / reset link in the JSON "
            "response body instead of (or in addition to) "
            "sending the email. Useful when the SMTP host is "
            "MailHog and you don't want to round-trip through "
            "the inbox UI. Development only: ``ENV=production`` "
            "refuses to build with it on."
        ),
        examples=[False, True],
    )
    AUTH_SEND_EMAILS_IN_BACKGROUND: bool = Field(
        default=False,
        title="Send auth emails after the response",
        description=(
            "When ``True``, the emails the auth routes send (activation, "
            "password reset, email change and verification) go to the "
            "request's ``BackgroundTasks``: the response does not wait "
            "for SMTP, its time no longer reveals whether an email was "
            "sent, and an SMTP failure is logged instead of answering "
            "``503 EMAIL_UNAVAILABLE``. ``False`` (default) awaits the "
            "send inside the request, as before."
        ),
        examples=[False, True],
    )
    AUTH_ACTIVATION_TTL_SECONDS: int = Field(
        default=86_400 * 7,
        ge=60,
        title="Activation-token TTL (seconds)",
        description=(
            "How long an activation token stays valid after "
            "issuance. Defaults to 7 days."
        ),
        examples=[3600, 86_400, 86_400 * 7],
    )
    AUTH_PASSWORD_RESET_TTL_SECONDS: int = Field(
        default=3_600,
        ge=60,
        title="Password-reset token TTL (seconds)",
        description=(
            "How long a password-reset token stays valid. "
            "Defaults to 1 hour — shorter is safer; longer hurts "
            "UX."
        ),
        examples=[900, 3_600, 7_200],
    )
    AUTH_ACTIVATION_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/activate?token={token}",
        title="Activation URL template",
        description=(
            "Front-end URL where the user is redirected to "
            "complete activation. The literal ``{token}`` is "
            "replaced with the issued token."
        ),
        examples=[
            "http://localhost:3000/activate?token={token}",
            "https://app.example.com/activate/{token}",
        ],
    )
    AUTH_PASSWORD_RESET_URL_TEMPLATE: str = Field(
        default="http://localhost:3000/reset-password?token={token}",
        title="Password-reset URL template",
        description=(
            "Front-end URL where the user completes the reset "
            "flow. ``{token}`` is replaced with the issued "
            "token."
        ),
        examples=[
            "http://localhost:3000/reset-password?token={token}",
            "https://app.example.com/reset?token={token}",
        ],
    )
    AUTH_EMAIL_BRAND_NAME: str = Field(
        default="",
        title="Email brand name",
        description=(
            "Name shown in the header of the bundled auth emails. Empty "
            "(default) leaves the header out."
        ),
        examples=["", "Acme"],
    )
    AUTH_EMAIL_BRAND_COLOR: str = Field(
        default="#2563eb",
        title="Email brand color",
        description=(
            "Hex color (``#rgb`` / ``#rrggbb``) of the button and accents "
            "of the bundled auth emails. The button text turns dark on a "
            "light color on its own."
        ),
        examples=["#2563eb", "#7c3aed"],
    )
    AUTH_EMAIL_BRAND_LOGO_URL: str = Field(
        default="",
        title="Email brand logo URL",
        description=(
            "Absolute ``http(s)`` URL of the logo shown in the email header "
            "instead of the name. An email client cannot reach a relative "
            "path. Empty (default) shows the name."
        ),
        examples=["", "https://acme.com/logo.png"],
    )
    AUTH_EMAIL_FOOTER_TEXT: str = Field(
        default="",
        title="Email footer text",
        description=(
            "Extra line in the footer of the bundled auth emails "
            "(company name, address). Empty by default."
        ),
        examples=["", "Acme Ltda · São Paulo, SP"],
    )
    AUTH_ACTIVATION_TEMPLATE: str = Field(
        default="activation.html",
        title="Activation email template name",
        description=(
            "Jinja2 template filename rendered by "
            "``EmailUtils.render_template``. Resolved against "
            "the ``template_dir`` configured on ``EmailUtils``; "
            "the SDK ships a default ``activation.html`` you can "
            "shadow by placing one with the same name in your "
            "project's template directory."
        ),
        examples=["activation.html", "auth/welcome.html"],
    )
    AUTH_PASSWORD_RESET_TEMPLATE: str = Field(
        default="password_reset.html",
        title="Password-reset email template name",
        description=(
            "Jinja2 template filename rendered by "
            "``EmailUtils.render_template``. Same resolution "
            "rules as ``AUTH_ACTIVATION_TEMPLATE``."
        ),
        examples=["password_reset.html"],
    )
    AUTH_PASSWORD_MIN_LENGTH: int = Field(
        default=8,
        ge=1,
        title="Minimum password length (chars)",
        description=(
            "Signup + reset reject passwords shorter than this. "
            "Fully configurable — the default of 8 is the minimum "
            "OWASP and NIST SP 800-63B accept for a password chosen by "
            "the user; raise it (12 or more) for accounts worth more, "
            "since length is the biggest brute-force deterrent. Any value "
            "from 1 up is accepted. This floor is the single source of "
            "truth: the request schemas do NOT impose their own length "
            "bound, so lowering it (e.g. to 4) takes effect on the "
            "router path too."
        ),
        examples=[4, 8, 12, 16],
    )
    AUTH_PASSWORD_MAX_BYTES: int = Field(
        default=72,
        ge=1,
        title="Maximum password length (UTF-8 bytes)",
        description=(
            "Signup + reset + change reject passwords longer than this, "
            "measured in **bytes** rather than characters because that is "
            "what the hash sees. The default of 72 is bcrypt's hard limit: "
            "``bcrypt.hashpw`` raises ``ValueError`` past it, which without "
            "this check surfaced as an HTTP 500 instead of a validation "
            "error. Note that 72 bytes is fewer than 72 characters for "
            "non-ASCII input — an emoji costs 4 bytes, an accented Latin "
            "letter 2. Raise it only if you swap the hasher for one without "
            "the limit."
        ),
        examples=[72, 128],
    )
    AUTH_PASSWORD_REQUIRE_COMPLEXITY: bool = Field(
        default=False,
        title="Require password character complexity",
        description=(
            "When ``False`` (default), any password meeting "
            "``AUTH_PASSWORD_MIN_LENGTH`` is accepted. When ``True``, "
            "signup + reset additionally require at least one lowercase "
            "letter, one uppercase letter, one digit, and one special "
            "character (any non-alphanumeric), AND the effective length "
            "floor is raised to at least 8 — a configured "
            "``AUTH_PASSWORD_MIN_LENGTH`` below 8 is ignored while this "
            "flag is on."
        ),
        examples=[False, True],
    )
    AUTH_BACKEND_LINKS: bool = Field(
        default=False,
        title="Backend-controlled activation/reset pages",
        description=(
            "When ``True``, ``make_auth_router`` mounts three extra "
            "endpoints — ``GET /auth/activate/{token}``, "
            "``GET /auth/password-reset/{token}`` and "
            "``POST /auth/password-reset/{token}`` (form-encoded) — "
            "that render HTML success/error pages directly from the "
            "backend. The email link points at the BACKEND, not the "
            "frontend, so the project does not need a SPA route to "
            "process tokens. Set ``AUTH_ACTIVATION_URL_TEMPLATE`` "
            "and ``AUTH_PASSWORD_RESET_URL_TEMPLATE`` to your "
            "backend's public URL when this is on."
        ),
        examples=[False, True],
    )
    AUTH_LOGIN_URL: str | None = Field(
        default=None,
        title="Login page URL (rendered in backend success pages)",
        description=(
            "When ``AUTH_BACKEND_LINKS=True``, the bundled HTML "
            "success pages render a 'go to login' button pointing "
            "at this URL. ``None`` hides the button — the user is "
            "told the action succeeded but no link is offered."
        ),
        examples=[None, "https://app.example.com/login"],
    )
    AUTH_DEFAULT_LOCALE: str = Field(
        default="pt-BR",
        title="Default language for bundled auth emails and pages",
        description=(
            "Language of the SDK-bundled activation / password-reset "
            "**emails** and the backend HTML **pages** when no other "
            "signal is available. Supported values: ``pt-BR`` (default) "
            "and ``en-US``. The value is normalized case-insensitively, "
            "so ``PT-BR``, ``pt_br`` and ``ptbr`` all resolve to "
            "``pt-BR``. This is the **last** resort: pages first "
            "honour the ``?lang=`` on the emailed link, then the user's "
            "stored ``locale``, then the browser's ``Accept-Language`` "
            "header; emails honour the stored ``locale`` (there is no "
            "link yet when the email is built)."
        ),
        examples=["pt-BR", "en-US"],
    )
    AUTH_STAMP_LOCALE_IN_LINK: bool = Field(
        default=True,
        title="Append ?lang= to the links inside bundled auth emails",
        description=(
            "Stamps the resolved locale onto the activation / password "
            "reset / email-change / verification link, so the page the "
            "link opens renders in the language of the email that "
            "carried it — the only signal available for an account that "
            "was just created and has no stored ``locale`` yet. Turn it "
            "off when the URL template points at a front-end route that "
            "rejects unknown query parameters; the language then falls "
            "back to ``Accept-Language``, which is what produced the "
            "bilingual flow this setting exists to fix."
        ),
        examples=[True, False],
    )

    @field_validator("AUTH_EMAIL_BRAND_COLOR")
    @classmethod
    def _check_brand_color(cls, value: str) -> str:
        """Refuse a brand color that is not a hex color.

        The value lands inside the emails' ``style`` attributes, so only
        ``#rgb`` / ``#rrggbb`` is accepted.

        Args:
            value (str): The configured color.

        Returns:
            str: The color, stripped.

        Raises:
            ValueError: When it is not ``#rgb`` / ``#rrggbb``.
        """
        from tempest_fastapi_sdk.utils.color import HEX_COLOR_PATTERN

        color = value.strip()
        if not HEX_COLOR_PATTERN.fullmatch(color):
            raise ValueError(
                f"AUTH_EMAIL_BRAND_COLOR must be #rgb or #rrggbb, got {value!r}"
            )
        return color

    @field_validator("AUTH_EMAIL_BRAND_LOGO_URL")
    @classmethod
    def _check_brand_logo_url(cls, value: str) -> str:
        """Refuse a logo URL an email client cannot load.

        Args:
            value (str): The configured URL.

        Returns:
            str: The URL, stripped; empty stays empty.

        Raises:
            ValueError: When it is set and not an absolute ``http(s)`` URL.
        """
        url = value.strip()
        if url and not url.startswith(("https://", "http://")):
            raise ValueError(
                "AUTH_EMAIL_BRAND_LOGO_URL must be an absolute http(s) URL, "
                f"got {value!r}"
            )
        return url

    @field_validator("AUTH_DEFAULT_LOCALE")
    @classmethod
    def _normalize_default_locale(cls, value: str) -> str:
        """Coerce ``AUTH_DEFAULT_LOCALE`` into a canonical supported tag.

        Args:
            value (str): The raw configured value.

        Returns:
            str: One of the supported locales (``"pt-BR"`` / ``"en-US"``).
        """
        from tempest_fastapi_sdk.auth.locale import normalize_locale

        return normalize_locale(value)

    AUTH_ACTIVATION_SUCCESS_TEMPLATE: str = Field(
        default="activation_success.html",
        title="Backend activation success page template",
        description=(
            "Jinja2 template rendered by "
            "``GET /auth/activate/{token}`` on success. Resolved "
            "against the ``template_dir`` passed to "
            "``make_auth_router`` (per-locale folder first), then the "
            "SDK's bundled copy; ship a file of the same name to "
            "shadow it."
        ),
        examples=["activation_success.html"],
    )
    AUTH_ACTIVATION_ERROR_TEMPLATE: str = Field(
        default="activation_error.html",
        title="Backend activation error page template",
        description=(
            "Jinja2 template rendered when the activation token is "
            "expired, already used, or unknown. Same resolution "
            "rules as ``AUTH_ACTIVATION_SUCCESS_TEMPLATE``."
        ),
        examples=["activation_error.html"],
    )
    AUTH_PASSWORD_RESET_FORM_TEMPLATE: str = Field(
        default="password_reset_form.html",
        title="Backend password-reset form template",
        description=(
            "Jinja2 template rendered by "
            "``GET /auth/password-reset/{token}`` — the HTML form "
            "where the user types the new password."
        ),
        examples=["password_reset_form.html"],
    )
    AUTH_PASSWORD_RESET_SUCCESS_TEMPLATE: str = Field(
        default="password_reset_success.html",
        title="Backend password-reset success page template",
        description=(
            "Jinja2 template rendered after a successful "
            "``POST /auth/password-reset/{token}``."
        ),
        examples=["password_reset_success.html"],
    )
    AUTH_PASSWORD_RESET_ERROR_TEMPLATE: str = Field(
        default="password_reset_error.html",
        title="Backend password-reset error page template",
        description=(
            "Jinja2 template rendered when the reset token is "
            "expired, already used, or unknown."
        ),
        examples=["password_reset_error.html"],
    )
    AUTH_PAGES_PREFIX: str = Field(
        default="",
        title="Mount prefix of the server-side auth pages",
        description=(
            "Where ``make_auth_pages_router`` mounts ``/login``, "
            "``/signup``, ``/activate/{token}``, ``/logout`` and the rest. "
            "Empty (the default) mounts them at the site root. It must "
            "not be the JSON router's prefix (``/auth`` by default): both "
            "would answer ``POST {prefix}/login``. An empty string or a "
            "path starting with ``/`` and not ending with one."
        ),
        examples=["", "/account"],
    )
    AUTH_PAGES_LOGIN_REDIRECT: str = Field(
        default="/",
        title="Where the pages send the browser after signing in",
        description=(
            "Used when the login form carries no ``next``. Must be a "
            "path on this site (``/dashboard``); an absolute URL or a "
            "``//host`` path is refused at boot, so the redirect can "
            "never leave the site."
        ),
        examples=["/", "/dashboard"],
    )
    AUTH_PAGES_LOGOUT_REDIRECT: str | None = Field(
        default=None,
        title="Where the pages send the browser after signing out",
        description=(
            "A path on this site. ``None`` (the default) goes back to the login page."
        ),
        examples=[None, "/"],
    )
    AUTH_LOGIN_PAGE_TEMPLATE: str = Field(
        default="login.html",
        title="Server-side login page template",
        description=(
            "Rendered by ``GET {AUTH_PAGES_PREFIX}/login`` and by every "
            "refused submit. Resolved like the other auth pages: the "
            "router's ``template_dir`` (per-locale folder first), then "
            "the bundled copy."
        ),
        examples=["login.html"],
    )
    AUTH_LOGIN_MFA_PAGE_TEMPLATE: str = Field(
        default="login_mfa.html",
        title="Server-side second-factor page template",
        description=(
            "Rendered by ``GET {AUTH_PAGES_PREFIX}/login/mfa``: the TOTP "
            "or recovery-code step of an account with MFA enrolled."
        ),
        examples=["login_mfa.html"],
    )
    AUTH_SIGNUP_PAGE_TEMPLATE: str = Field(
        default="signup.html",
        title="Server-side signup page template",
        description=(
            "Rendered by ``GET {AUTH_PAGES_PREFIX}/signup``; the fields "
            "come from the router's ``signup_schema``."
        ),
        examples=["signup.html"],
    )
    AUTH_SIGNUP_DONE_TEMPLATE: str = Field(
        default="signup_done.html",
        title="Server-side 'check your e-mail' page template",
        description=(
            "Rendered after a signup that waits for activation. A signup "
            "with ``AUTH_AUTO_ACTIVATE`` opens the session instead."
        ),
        examples=["signup_done.html"],
    )
    AUTH_ACTIVATION_REQUEST_PAGE_TEMPLATE: str = Field(
        default="activation_request.html",
        title="Server-side 'resend the activation link' page template",
        description="Rendered by ``GET {AUTH_PAGES_PREFIX}/activation/request``.",
        examples=["activation_request.html"],
    )
    AUTH_ACTIVATION_REQUEST_DONE_TEMPLATE: str = Field(
        default="activation_request_done.html",
        title="Server-side 'link sent if the account exists' page template",
        description=(
            "Rendered after every resend request, with or without an "
            "account behind the e-mail, so the page does not tell them "
            "apart."
        ),
        examples=["activation_request_done.html"],
    )

    @field_validator("AUTH_PAGES_PREFIX")
    @classmethod
    def _check_pages_prefix(cls, value: str) -> str:
        """Refuse a prefix that would not compose into a path.

        Args:
            value (str): The configured prefix.

        Returns:
            str: The prefix, unchanged.

        Raises:
            ValueError: When it is neither empty nor ``/segment``.
        """
        if value and (not value.startswith("/") or value.endswith("/")):
            raise ValueError(
                "AUTH_PAGES_PREFIX must be empty or start with '/' and not "
                f"end with one, got {value!r}"
            )
        return value

    @field_validator("AUTH_PAGES_LOGIN_REDIRECT", "AUTH_PAGES_LOGOUT_REDIRECT")
    @classmethod
    def _check_pages_redirect(cls, value: str | None) -> str | None:
        """Refuse a redirect target that can leave the site.

        Args:
            value (str | None): The configured target.

        Returns:
            str | None: The target, unchanged.

        Raises:
            ValueError: When it is not a path on this site.
        """
        from tempest_fastapi_sdk.auth.form_csrf import is_local_path

        if value is not None and not is_local_path(value):
            raise ValueError(
                "auth page redirects must be a path on this site, such as "
                f"'/dashboard', got {value!r}"
            )
        return value
