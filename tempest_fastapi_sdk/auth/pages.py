"""Server-side login, signup and activation pages over a cookie session.

:func:`~tempest_fastapi_sdk.auth.make_auth_router` speaks JSON to a separate
frontend. A service that serves its own HTML needs the same flows as
pages: the browser gets a form, posts it without JavaScript, and the
session is a cookie. :func:`make_auth_pages_router` mounts them on top of
the same :class:`~tempest_fastapi_sdk.auth.UserAuthService` and an opaque,
revocable :class:`~tempest_fastapi_sdk.sessions.SessionAuth` session.

Every rule the JSON routes enforce holds here too, because both call the
same code: the login budget rule (the shared ``throttled_login``), the
generic refusal for a wrong password or an inactive account, the
second-factor anti-replay and budget of :meth:`UserAuthService.mfa_verify`,
the signup kill-switch and the resend answer that does not tell accounts
apart by content. The *budget itself* is one only when both routers are
handed the same :class:`~tempest_fastapi_sdk.utils.AttemptThrottle` instance —
each builds its own in-memory one by default. What the pages add is what
HTML needs: a CSRF field on every form
(:class:`~tempest_fastapi_sdk.auth.form_csrf.FormCSRF`, login included),
a ``next`` that can only point back into the site, and the MFA step held
in an ``HttpOnly`` cookie rather than the URL.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tempest_fastapi_sdk.api.dependencies._refuse_head import NO_HEAD
from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.auth._login_flow import (
    _retry_after,
    require_verified_after_link,
    throttled_login,
)
from tempest_fastapi_sdk.auth._pages_email_verification import (
    install_email_verification_page,
)
from tempest_fastapi_sdk.auth._pages_signup import (
    _BASE_SIGNUP_FIELDS as _BASE_SIGNUP_FIELDS,
)
from tempest_fastapi_sdk.auth._pages_signup import (
    _PASSWORD_FIELDS as _PASSWORD_FIELDS,
)
from tempest_fastapi_sdk.auth._pages_signup import (
    UNPROCESSABLE_STATUS as UNPROCESSABLE_STATUS,
)
from tempest_fastapi_sdk.auth._pages_signup import (
    SignupPagesContext,
    install_signup_pages,
)
from tempest_fastapi_sdk.auth._pages_signup import (
    _field_input_type as _field_input_type,
)
from tempest_fastapi_sdk.auth._pages_signup import (
    _signup_form_fields as _signup_form_fields,
)
from tempest_fastapi_sdk.auth.exceptions import (
    LoginThrottledException,
    MfaThrottledException,
)
from tempest_fastapi_sdk.auth.form_csrf import (
    FORM_CSRF_FIELD,
    FormCSRF,
    is_local_path,
)
from tempest_fastapi_sdk.auth.locale import (
    LOCALE_QUERY_PARAM,
    auth_page_message,
    resolve_locale,
)
from tempest_fastapi_sdk.auth.page_renderer import render_auth_page
from tempest_fastapi_sdk.auth.router import (
    LOGIN_THROTTLE_MAX_ATTEMPTS,
    LOGIN_THROTTLE_WINDOW_SECONDS,
    LOGIN_THROTTLED_MESSAGE,
    MFA_THROTTLE_MAX_ATTEMPTS,
    MFA_THROTTLE_WINDOW_SECONDS,
    _read_form_fields,
    _require_jinja2,
)
from tempest_fastapi_sdk.auth.schemas import SignupSchema
from tempest_fastapi_sdk.exceptions import (
    AppException,
    IntegrationDisabledException,
    InvalidTokenException,
    UnauthorizedException,
)
from tempest_fastapi_sdk.exceptions.i18n import (
    default_message_catalog,
)
from tempest_fastapi_sdk.utils._signature import accepts_keyword
from tempest_fastapi_sdk.utils.blocks import BlockKeyKindEnum, BlockRegistry
from tempest_fastapi_sdk.utils.client_ip import get_client_ip
from tempest_fastapi_sdk.utils.throttle import AttemptThrottle, InMemoryThrottleBackend
from tempest_fastapi_sdk.utils.token_types import (
    AMR_EMAIL_LINK,
    PASSWORD_AMR,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.auth.router import SignupHook
    from tempest_fastapi_sdk.auth.service import UserAuthService
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.db.user_recovery_code_model import (
        BaseUserRecoveryCodeModel,
    )
    from tempest_fastapi_sdk.sessions.service import SessionAuth

AUTH_PAGES_MFA_COOKIE: Final[str] = "tempest_auth_mfa"
"""Cookie holding the pending second-factor token between the two steps.

``HttpOnly`` and scoped to ``{AUTH_PAGES_PREFIX}/login``, the one path
that reads it (``/login/mfa``): the token is a short-lived JWT that
proves the password step, so it never goes in a URL — where history,
logs and ``Referer`` would keep it — nor along with every other request
to the site.
"""

ACTIVATION_THROTTLE_MAX_ATTEMPTS: Final[int] = 5
"""Resend requests one client IP may make per window on the pages.

The JSON ``/activation/request`` is unthrottled; the page is a public
form that sends mail, and five a quarter-hour covers a user who mistyped
the address a few times.
"""

ACTIVATION_THROTTLE_WINDOW_SECONDS: Final[int] = 900
"""Length, in seconds, of the resend window."""

SIGNUP_THROTTLE_MAX_ATTEMPTS: Final[int] = 10
"""Signups one client IP may submit per window on the pages."""

SIGNUP_THROTTLE_WINDOW_SECONDS: Final[int] = 3600
"""Length, in seconds, of the signup window."""


def _register_page_blocks(
    blocks: BlockRegistry,
    *,
    login_throttle: AttemptThrottle,
    login_ip_throttle: AttemptThrottle | None,
    mfa_throttle: AttemptThrottle,
    signup_throttle: AttemptThrottle,
    activation_throttle: AttemptThrottle,
) -> None:
    """Register the auth-pages throttles in ``blocks`` with their prefixes."""
    blocks.add_throttle(
        "auth-pages-login",
        login_throttle,
        kind=BlockKeyKindEnum.IDENTIFIER,
        prefix="login:",
    )
    if login_ip_throttle is not None:
        blocks.add_throttle(
            "auth-pages-login-ip",
            login_ip_throttle,
            kind=BlockKeyKindEnum.IP,
            prefix="login-ip:",
        )
    blocks.add_throttle(
        "auth-pages-mfa",
        mfa_throttle,
        kind=BlockKeyKindEnum.ACCOUNT,
        prefix="mfa:",
    )
    blocks.add_throttle(
        "auth-pages-signup",
        signup_throttle,
        kind=BlockKeyKindEnum.IP,
        prefix="signup-page:",
    )
    blocks.add_throttle(
        "auth-pages-activation",
        activation_throttle,
        kind=BlockKeyKindEnum.IP,
        prefix="activation-page:",
    )


def make_auth_pages_router(
    service: UserAuthService,
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    *,
    session_auth: SessionAuth,
    template_dir: str | None = None,
    recovery_code_model: type[BaseUserRecoveryCodeModel] | None = None,
    allow_signup: bool | None = None,
    signup_schema: type[SignupSchema] | None = None,
    on_signup: SignupHook | None = None,
    login_throttle: AttemptThrottle | None = None,
    login_ip_throttle: AttemptThrottle | None = None,
    signup_throttle: AttemptThrottle | None = None,
    mfa_throttle: AttemptThrottle | None = None,
    activation_throttle: AttemptThrottle | None = None,
    trusted_ip_header: str | None = None,
    blocks: BlockRegistry | None = None,
) -> APIRouter:
    """Build the server-side login, signup and activation pages.

    Routes, under ``AUTH_PAGES_PREFIX`` (site root by default), all
    ``include_in_schema=False``:

    * ``GET/POST /login`` — e-mail and password. An account with MFA goes
      to ``/login/mfa`` without a session; otherwise the session opens and
      the browser goes to ``next`` or ``AUTH_PAGES_LOGIN_REDIRECT``.
    * ``GET/POST /login/mfa`` — TOTP or recovery code over the pending
      step kept in the :data:`AUTH_PAGES_MFA_COOKIE` cookie.
    * ``GET/POST /signup`` — the form generated from ``signup_schema``;
      only with signup enabled. Ends on "check your e-mail", or in a
      session with ``AUTH_AUTO_ACTIVATE``.
    * ``GET /activate/{token}`` — activates and opens the session
      (``amr=["email"]``); an account with MFA goes to ``/login/mfa``.
      Point ``AUTH_ACTIVATION_URL_TEMPLATE`` here.
    * ``GET/POST /activation/request`` — resend the link; the same answer
      with or without an account.
    * ``POST /logout`` — revokes the session in the store.

    Every POST requires the form's ``csrf_token``; a missing or
    mismatched one re-renders the form with ``403`` before anything else
    runs, so it spends no attempt.

    Args:
        service (UserAuthService): The auth service the JSON router uses.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): The
            request-scoped DB session provider.
        session_auth (SessionAuth): Opens, resolves and revokes the
            cookie session; its ``SESSION_*`` settings shape the cookie.
            Its ``revoke_all`` is registered on ``service``
            (:meth:`UserAuthService.add_session_revoker`), so every flow
            that revokes the user's sessions — password reset, password
            change, e-mail change, the MFA resets, a logout with
            ``all_sessions`` — ends the cookie sessions too.
        template_dir (str | None): Project folder overriding the bundled
            templates, by file name (per-locale subfolder first).
        recovery_code_model (type[BaseUserRecoveryCodeModel] | None):
            Required when ``AUTH_MFA_ENABLED`` is on, for the recovery
            codes ``/login/mfa`` accepts.
        allow_signup (bool | None): Overrides ``AUTH_SIGNUP_ENABLED``.
        signup_schema (type[SignupSchema] | None): The signup form's
            schema; extra fields that are user columns are set before the
            insert, as in the JSON route.
        on_signup (SignupHook | None): Runs after the insert, before the
            commit, as in the JSON route.
        login_throttle (AttemptThrottle | None): Per-e-mail budget; the
            JSON route's default when ``None``. Mounted next to
            ``make_auth_router``, pass both the **same** instance, or each
            router keeps a budget of its own and an e-mail gets both.
        login_ip_throttle (AttemptThrottle | None): Per-IP budget; off
            when ``None``.
        signup_throttle (AttemptThrottle | None): Per-IP signup budget;
            :data:`SIGNUP_THROTTLE_MAX_ATTEMPTS` per window when ``None``.
        mfa_throttle (AttemptThrottle | None): Per-account second-factor
            budget; the JSON route's default when ``None``.
        activation_throttle (AttemptThrottle | None): Per-IP resend budget;
            :data:`ACTIVATION_THROTTLE_MAX_ATTEMPTS` per window when ``None``.
        trusted_ip_header (str | None): Header carrying the client IP for
            the IP budgets, as in the JSON router.
        blocks (BlockRegistry | None): Optional registry receiving the
            resolved login, IP, MFA, signup and activation throttles active
            on these pages, each with its key prefix.

    Returns:
        APIRouter: The pages router.

    Raises:
        RuntimeError: When Jinja2 is not installed, or ``AUTH_MFA_ENABLED``
            is on without a ``recovery_code_model``, or ``signup_schema``
            does not subclass :class:`SignupSchema`.
    """
    _require_jinja2()
    service.require_mailer_for_login_rule()
    settings = service.auth_settings
    if settings.AUTH_MFA_ENABLED and recovery_code_model is None:
        raise RuntimeError(
            "AUTH_MFA_ENABLED=True needs make_auth_pages_router("
            "recovery_code_model=...): /login/mfa accepts recovery codes."
        )
    signup_model: type[SignupSchema] = signup_schema or SignupSchema
    if not issubclass(signup_model, SignupSchema):
        raise RuntimeError(
            "signup_schema must subclass SignupSchema: the signup page reads "
            f"'email', 'password' and 'name' by name, and "
            f"{signup_model.__name__} does not inherit them."
        )
    prefix = settings.AUTH_PAGES_PREFIX
    signup_enabled = (
        settings.AUTH_SIGNUP_ENABLED if allow_signup is None else allow_signup
    )
    signup_columns: frozenset[str] = service.signup_column_names()
    forward_signup_fields = accepts_keyword(service.signup, "fields")
    forward_mfa_amr = accepts_keyword(service.issue_mfa_token, "amr")
    service.add_session_revoker(session_auth.revoke_all)
    session_settings = session_auth.settings
    csrf = FormCSRF(
        secure=session_settings.SESSION_COOKIE_SECURE,
        samesite=session_settings.SESSION_COOKIE_SAMESITE,
    )
    resolved_login_throttle = login_throttle or AttemptThrottle(
        InMemoryThrottleBackend(),
        max_attempts=LOGIN_THROTTLE_MAX_ATTEMPTS,
        window_seconds=LOGIN_THROTTLE_WINDOW_SECONDS,
    )
    resolved_mfa_throttle = mfa_throttle or AttemptThrottle(
        InMemoryThrottleBackend(),
        max_attempts=MFA_THROTTLE_MAX_ATTEMPTS,
        window_seconds=MFA_THROTTLE_WINDOW_SECONDS,
    )
    resolved_signup_throttle = signup_throttle or AttemptThrottle(
        InMemoryThrottleBackend(),
        max_attempts=SIGNUP_THROTTLE_MAX_ATTEMPTS,
        window_seconds=SIGNUP_THROTTLE_WINDOW_SECONDS,
    )
    resolved_activation_throttle = activation_throttle or AttemptThrottle(
        InMemoryThrottleBackend(),
        max_attempts=ACTIVATION_THROTTLE_MAX_ATTEMPTS,
        window_seconds=ACTIVATION_THROTTLE_WINDOW_SECONDS,
    )
    if blocks is not None:
        _register_page_blocks(
            blocks,
            login_throttle=resolved_login_throttle,
            login_ip_throttle=login_ip_throttle,
            mfa_throttle=resolved_mfa_throttle,
            signup_throttle=resolved_signup_throttle,
            activation_throttle=resolved_activation_throttle,
        )
    catalog = default_message_catalog()
    login_path = f"{prefix}/login"
    mfa_cookie_path = login_path
    mfa_path = f"{prefix}/login/mfa"
    logout_target = settings.AUTH_PAGES_LOGOUT_REDIRECT or login_path

    router = APIRouter(prefix=prefix, include_in_schema=False)
    session_dep = Depends(session_provider_for(session_factory))

    def _locale(request: Request, user: object | None = None) -> str:
        """Pick the page language: ``?lang=``, user, browser, default.

        Args:
            request (Request): The inbound request.
            user (object | None): The account, when known.

        Returns:
            str: A supported locale.
        """
        return resolve_locale(
            user=user,
            query_locale=request.query_params.get(LOCALE_QUERY_PARAM),
            accept_language=request.headers.get("accept-language"),
            default=settings.AUTH_DEFAULT_LOCALE,
        )

    def _page(
        request: Request,
        template: str,
        context: dict[str, Any],
        *,
        status_code: int = status.HTTP_200_OK,
        locale: str | None = None,
    ) -> HTMLResponse:
        """Render a page carrying the CSRF token in the form and cookie.

        Args:
            request (Request): The inbound request.
            template (str): Template file name.
            context (dict[str, Any]): Template variables.
            status_code (int): HTTP status.
            locale (str | None): Page language; resolved when ``None``.

        Returns:
            HTMLResponse: The page, with the token cookie set.
        """
        token = csrf.issue(request)
        html = render_auth_page(
            template,
            {
                **context,
                "csrf_field": FORM_CSRF_FIELD,
                "csrf_token": token,
                "prefix": prefix,
                "lang_query": _lang_query(request),
                "signup_enabled": signup_enabled,
            },
            template_dir=template_dir,
            locale=locale or _locale(request),
        )
        response = HTMLResponse(content=html, status_code=status_code)
        csrf.attach(response, token)
        return response

    def _lang_query(request: Request) -> str:
        """Carry an explicit ``?lang=`` into the page's form actions and links.

        Without it, a page opened with ``?lang=pt-BR`` posts to a bare path,
        and the answer falls back to ``Accept-Language`` — another language
        than the form the user just filled in.

        Args:
            request (Request): The inbound request.

        Returns:
            str: ``"?lang=<locale>"`` for a supported ``lang``, else ``""``.
        """
        requested = request.query_params.get(LOCALE_QUERY_PARAM)
        if not requested:
            return ""
        return f"?{LOCALE_QUERY_PARAM}={_locale(request)}"

    def _next(value: str | None) -> str:
        """Return ``value`` when it is a path on this site, else ``""``.

        Args:
            value (str | None): The submitted ``next``.

        Returns:
            str: A safe ``next`` or the empty string.
        """
        return value if value and is_local_path(value) else ""

    def _client_ip(request: Request) -> str:
        """Resolve the client IP the IP budgets count against.

        Args:
            request (Request): The inbound request.

        Returns:
            str: The address from ``trusted_ip_header``, or the peer.
        """
        return get_client_ip(request, trusted_header=trusted_ip_header)

    async def _open_session(
        request: Request,
        response: Response,
        user: BaseUserModel,
        amr: tuple[str, ...],
    ) -> None:
        """Open a cookie session for ``user``, recording ``amr``.

        The cookie the request already carried (if any) is revoked first
        when ``SESSION_ROTATE_ON_LOGIN`` is on, which closes the
        session-fixation window.

        Args:
            request (Request): The inbound request.
            response (Response): The response that sets the cookie.
            user (BaseUserModel): The signed-in account.
            amr (tuple[str, ...]): Methods the login proved.
        """
        session, plaintext = await session_auth.login(
            user_id=user.id,
            ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            previous_session_id=request.cookies.get(
                session_settings.SESSION_COOKIE_NAME,
            ),
        )
        session.amr = list(amr)
        await session_auth.store.set(session)
        response.set_cookie(value=plaintext, **session_settings.session_cookie_kwargs())

    def _redirect(target: str) -> RedirectResponse:
        """Build the ``303`` every completed step answers with.

        Args:
            target (str): A path on this site.

        Returns:
            RedirectResponse: The redirect.
        """
        return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)

    def _start_mfa(
        response: Response,
        user: BaseUserModel,
        amr: tuple[str, ...],
    ) -> None:
        """Hold the second-factor step in its cookie.

        Args:
            response (Response): The redirect to ``/login/mfa``.
            user (BaseUserModel): The account that passed step one.
            amr (tuple[str, ...]): Methods step one proved.
        """
        token = (
            service.issue_mfa_token(user, amr=amr)
            if forward_mfa_amr
            else service.issue_mfa_token(user)
        )
        response.set_cookie(
            AUTH_PAGES_MFA_COOKIE,
            token,
            max_age=settings.AUTH_MFA_TOKEN_TTL_SECONDS,
            httponly=True,
            secure=session_settings.SESSION_COOKIE_SECURE,
            samesite=session_settings.SESSION_COOKIE_SAMESITE,
            path=mfa_cookie_path,
        )

    def _step_still_valid(mfa_token: str) -> bool:
        """Whether the held second-factor step can still be completed.

        Tells a wrong code (the form again) from a step that expired or
        was tampered with (back to the login), without reading the
        refusal's message.

        Args:
            mfa_token (str): The token in :data:`AUTH_PAGES_MFA_COOKIE`.

        Returns:
            bool: ``True`` when it decodes as a pending MFA step.
        """
        try:
            payload = service.jwt.decode(mfa_token)
        except Exception:
            return False
        return payload.get("purpose") == "mfa_pending"

    def _mfa_redirect(next_value: str) -> RedirectResponse:
        """Redirect to the second-factor page, carrying ``next``.

        Args:
            next_value (str): A safe ``next`` or ``""``.

        Returns:
            RedirectResponse: The redirect.
        """
        query = f"?next={quote(next_value, safe='/')}" if next_value else ""
        return _redirect(f"{mfa_path}{query}")

    async def _finish_login(
        request: Request,
        user: BaseUserModel,
        amr: tuple[str, ...],
        next_value: str,
    ) -> RedirectResponse:
        """Open the session, or start the second factor, and redirect.

        Args:
            request (Request): The inbound request.
            user (BaseUserModel): The account that proved ``amr``.
            amr (tuple[str, ...]): Methods proved so far.
            next_value (str): A safe ``next`` or ``""``.

        Returns:
            RedirectResponse: To ``/login/mfa``, ``next`` or the default.
        """
        if service.is_mfa_enrolled(user):
            response = _mfa_redirect(next_value)
            _start_mfa(response, user, amr)
            return response
        response = _redirect(next_value or settings.AUTH_PAGES_LOGIN_REDIRECT)
        await _open_session(request, response, user, amr)
        return response

    def _login_page(
        request: Request,
        *,
        email: str = "",
        next_value: str = "",
        error_key: str | None = None,
        error: str | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render the login form.

        Args:
            request (Request): The inbound request.
            email (str): E-mail to keep in the field.
            next_value (str): A safe ``next`` or ``""``.
            error_key (str | None): Message key to show.
            error (str | None): Message text to show, when there is no key.
            status_code (int): HTTP status.

        Returns:
            HTMLResponse: The login page.
        """
        locale = _locale(request)
        return _page(
            request,
            settings.AUTH_LOGIN_PAGE_TEMPLATE,
            {
                "email": email,
                "next": next_value,
                "error": auth_page_message(locale, error_key) if error_key else error,
            },
            status_code=status_code,
            locale=locale,
        )

    def _service_message(exc: AppException, locale: str) -> str:
        """Localize a refusal the service raised, through the SDK catalog.

        Args:
            exc (AppException): The refusal.
            locale (str): The page language.

        Returns:
            str: The catalog's message for its key, or its own message.
        """
        key = exc.message_key or exc.code
        resolved = catalog.resolve(key, locale, exc.message_params) if key else None
        return resolved or exc.message

    @router.get("/login", response_class=HTMLResponse)
    async def login_form(request: Request, next: str | None = None) -> HTMLResponse:
        """Render the login form.

        Args:
            request (Request): The inbound request.
            next (str | None): Where to go after signing in.

        Returns:
            HTMLResponse: The login page.
        """
        return _login_page(request, next_value=_next(next))

    @router.post("/login", response_class=HTMLResponse)
    async def login_submit(
        request: Request,
        session: AsyncSession = session_dep,
    ) -> Response:
        """Check the credentials and open the session (or start MFA).

        Args:
            request (Request): The form submission.
            session (AsyncSession): The DB session.

        Returns:
            Response: ``303`` onward, or the login page with ``403`` (form
            expired), ``401`` (wrong credentials, generic), ``429``
            (budget spent, with ``Retry-After``) or the status of any other
            refusal the service raises — ``403`` for an inactive account
            under ``AUTH_REVEAL_INACTIVE_ACCOUNT`` — with its message.
        """
        form = await _read_form_fields(request)
        email = form.get("email", "").strip()
        next_value = _next(form.get("next"))
        if not csrf.verify(request, form.get(FORM_CSRF_FIELD, "")):
            return _login_page(
                request,
                email=email,
                next_value=next_value,
                error_key="form_expired",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        try:
            user = await throttled_login(
                service,
                session,
                email=email,
                password=form.get("password", ""),
                client_ip=_client_ip(request),
                login_throttle=resolved_login_throttle,
                login_ip_throttle=login_ip_throttle,
                throttled_message=LOGIN_THROTTLED_MESSAGE,
            )
        except LoginThrottledException as exc:
            page = _login_page(
                request,
                email=email,
                next_value=next_value,
                error_key="too_many_attempts",
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            )
            page.headers["Retry-After"] = _retry_after(exc)
            return page
        except UnauthorizedException:
            await session.rollback()
            return _login_page(
                request,
                email=email,
                next_value=next_value,
                error_key="invalid_credentials",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        except AppException as exc:
            await session.rollback()
            return _login_page(
                request,
                email=email,
                next_value=next_value,
                error=_service_message(exc, _locale(request)),
                status_code=exc.status_code,
            )
        response = await _finish_login(request, user, PASSWORD_AMR, next_value)
        await session.commit()
        return response

    @router.get("/login/mfa", response_class=HTMLResponse)
    async def mfa_form(request: Request, next: str | None = None) -> Response:
        """Render the second-factor form, or go back to the login.

        Args:
            request (Request): The inbound request.
            next (str | None): Where to go after signing in.

        Returns:
            Response: The page, or ``303`` to ``/login`` with no step held.
        """
        if not request.cookies.get(AUTH_PAGES_MFA_COOKIE):
            return _redirect(login_path)
        return _page(
            request,
            settings.AUTH_LOGIN_MFA_PAGE_TEMPLATE,
            {"next": _next(next), "error": None},
        )

    @router.post("/login/mfa", response_class=HTMLResponse)
    async def mfa_submit(
        request: Request,
        session: AsyncSession = session_dep,
    ) -> Response:
        """Check the code and open the session.

        Args:
            request (Request): The form submission.
            session (AsyncSession): The DB session.

        Returns:
            Response: ``303`` onward; the form again with ``403`` (form
            expired), ``401`` (wrong code) or ``429`` (budget spent); or
            ``303`` to ``/login`` when the held step expired.
        """
        form = await _read_form_fields(request)
        next_value = _next(form.get("next"))
        locale = _locale(request)
        mfa_token = request.cookies.get(AUTH_PAGES_MFA_COOKIE)

        def _again(error_key: str, status_code: int) -> HTMLResponse:
            """Re-render the second-factor form with an error.

            Args:
                error_key (str): Message key.
                status_code (int): HTTP status.

            Returns:
                HTMLResponse: The page.
            """
            return _page(
                request,
                settings.AUTH_LOGIN_MFA_PAGE_TEMPLATE,
                {"next": next_value, "error": auth_page_message(locale, error_key)},
                status_code=status_code,
                locale=locale,
            )

        if not csrf.verify(request, form.get(FORM_CSRF_FIELD, "")):
            return _again("form_expired", status.HTTP_403_FORBIDDEN)
        if not mfa_token or recovery_code_model is None:
            return _redirect(login_path)
        try:
            user = await service.mfa_verify(
                session,
                mfa_token=mfa_token,
                code=form.get("code", "").strip(),
                recovery_code_model=recovery_code_model,
                throttle=resolved_mfa_throttle,
            )
        except MfaThrottledException as exc:
            page = _again("too_many_attempts", status.HTTP_429_TOO_MANY_REQUESTS)
            page.headers["Retry-After"] = _retry_after(exc)
            return page
        except UnauthorizedException:
            await session.rollback()
            if _step_still_valid(mfa_token):
                return _again("invalid_mfa_code", status.HTTP_401_UNAUTHORIZED)
            expired = _page(
                request,
                settings.AUTH_LOGIN_PAGE_TEMPLATE,
                {
                    "email": "",
                    "next": next_value,
                    "error": auth_page_message(locale, "mfa_expired"),
                },
                status_code=status.HTTP_401_UNAUTHORIZED,
                locale=locale,
            )
            expired.delete_cookie(AUTH_PAGES_MFA_COOKIE, path=mfa_cookie_path)
            return expired
        amr = service.second_factor_amr(mfa_token)
        response = _redirect(next_value or settings.AUTH_PAGES_LOGIN_REDIRECT)
        await _open_session(request, response, user, amr)
        response.delete_cookie(AUTH_PAGES_MFA_COOKIE, path=mfa_cookie_path)
        await session.commit()
        return response

    install_signup_pages(
        SignupPagesContext(
            router=router,
            service=service,
            settings=settings,
            session_dep=session_dep,
            csrf=csrf,
            catalog=catalog,
            signup_model=signup_model,
            signup_columns=signup_columns,
            signup_enabled=signup_enabled,
            forward_signup_fields=forward_signup_fields,
            on_signup=on_signup,
            resolved_signup_throttle=resolved_signup_throttle,
            client_ip=_client_ip,
            locale=_locale,
            page=_page,
            redirect=_redirect,
            open_session=_open_session,
            service_message=_service_message,
        )
    )

    install_email_verification_page(
        router,
        service,
        session_provider=session_provider_for(session_factory),
        page=_page,
        locale=_locale,
        login_path=login_path,
    )

    @router.get("/activate/{token}", response_class=HTMLResponse, dependencies=NO_HEAD)
    async def activate(
        request: Request,
        token: str,
        session: AsyncSession = session_dep,
    ) -> Response:
        """Activate the account and sign it in.

        Args:
            request (Request): The inbound request.
            token (str): The emailed activation token.
            session (AsyncSession): The DB session.

        Returns:
            Response: ``303`` with a session (or to ``/login/mfa``), or the
            activation error page — ``400`` for an unknown, used or
            expired link, as the ``AUTH_BACKEND_LINKS`` page answers.
        """
        locale = _locale(request)
        try:
            user = await service.activate(session, token=token)
            await require_verified_after_link(service, session, user)
        except (
            InvalidTokenException,
            service.exceptions.email_link_forbidden,
            service.exceptions.email_not_verified,
        ) as exc:
            await session.rollback()
            invalid = isinstance(exc, InvalidTokenException)
            return _page(
                request,
                settings.AUTH_ACTIVATION_ERROR_TEMPLATE,
                {"reason": exc.message, "login_url": login_path},
                status_code=status.HTTP_400_BAD_REQUEST if invalid else exc.status_code,
                locale=locale,
            )
        response = await _finish_login(request, user, (AMR_EMAIL_LINK,), "")
        await session.commit()
        return response

    def _resend_page(
        request: Request,
        *,
        email: str = "",
        error_key: str | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render the resend form.

        Args:
            request (Request): The inbound request.
            email (str): E-mail to keep in the field.
            error_key (str | None): Message key to show.
            status_code (int): HTTP status.

        Returns:
            HTMLResponse: The page.
        """
        locale = _locale(request)
        return _page(
            request,
            settings.AUTH_ACTIVATION_REQUEST_PAGE_TEMPLATE,
            {
                "email": email,
                "error": auth_page_message(locale, error_key) if error_key else None,
            },
            status_code=status_code,
            locale=locale,
        )

    @router.get("/activation/request", response_class=HTMLResponse)
    async def resend_form(request: Request) -> HTMLResponse:
        """Render the resend-activation form.

        Args:
            request (Request): The inbound request.

        Returns:
            HTMLResponse: The page.
        """
        return _resend_page(request)

    @router.post("/activation/request", response_class=HTMLResponse)
    async def resend_submit(
        request: Request,
        session: AsyncSession = session_dep,
    ) -> Response:
        """Resend the link, answering the same with or without an account.

        Args:
            request (Request): The form submission.
            session (AsyncSession): The DB session.

        Returns:
            Response: The confirmation page; the form with ``403``,
            ``429`` or ``503`` (e-mail integration switched off).

        Notes:
            The page is the same with or without an account, but not the
            time: :meth:`UserAuthService.request_activation` sends the mail
            inline, only for a pending account, so that answer waits on the
            SMTP server. The JSON ``/activation/request`` has the same
            property.
        """
        form = await _read_form_fields(request)
        email = form.get("email", "").strip()
        if not csrf.verify(request, form.get(FORM_CSRF_FIELD, "")):
            return _resend_page(
                request,
                email=email,
                error_key="form_expired",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        attempt = await resolved_activation_throttle.hit(
            f"activation-page:{_client_ip(request)}",
        )
        if attempt.attempts > resolved_activation_throttle.max_attempts:
            page = _resend_page(
                request,
                email=email,
                error_key="too_many_attempts",
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            )
            page.headers["Retry-After"] = str(max(attempt.retry_after_seconds, 1))
            return page
        if email:
            try:
                await service.request_activation(session, email=email)
            except IntegrationDisabledException:
                return _resend_page(
                    request,
                    email=email,
                    error_key="email_unavailable",
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            await session.commit()
        return _page(
            request,
            settings.AUTH_ACTIVATION_REQUEST_DONE_TEMPLATE,
            {"email": email},
        )

    @router.post("/logout")
    async def logout(request: Request) -> Response:
        """Revoke the session in the store and clear its cookie.

        Args:
            request (Request): The form submission.

        Returns:
            Response: ``303`` to ``AUTH_PAGES_LOGOUT_REDIRECT`` (or the
            login page), or ``403`` without the form's token.
        """
        form = await _read_form_fields(request)
        if not csrf.verify(request, form.get(FORM_CSRF_FIELD, "")):
            return Response(status_code=status.HTTP_403_FORBIDDEN)
        cookie = request.cookies.get(session_settings.SESSION_COOKIE_NAME)
        if cookie:
            await session_auth.revoke(cookie)
        response = _redirect(logout_target)
        response.delete_cookie(**session_settings.session_cookie_delete_kwargs())
        return response

    return router


__all__: list[str] = [
    "ACTIVATION_THROTTLE_MAX_ATTEMPTS",
    "ACTIVATION_THROTTLE_WINDOW_SECONDS",
    "AUTH_PAGES_MFA_COOKIE",
    "SIGNUP_THROTTLE_MAX_ATTEMPTS",
    "SIGNUP_THROTTLE_WINDOW_SECONDS",
    "UNPROCESSABLE_STATUS",
    "make_auth_pages_router",
]
