"""Login, logout and MFA routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import (
    Depends,
    Form,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tempest_fastapi_sdk.admin._router_base import (
    LOOPBACK_HOSTNAMES,
    logger,
)
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin.auth import AdminAuthError, PrincipalT
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal
from tempest_fastapi_sdk.utils.client_ip import get_client_ip
from tempest_fastapi_sdk.utils.throttle import (
    login_throttle_key,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_auth_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the login, logout and MFA routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _credential_digest = ctx.credential_digest
    _credential_matches = ctx.credential_matches
    _db_session = ctx.db_session
    _load_session = ctx.load_session
    _render = ctx.render
    _t = ctx.t
    auth_backend = ctx.auth_backend
    cookie_secure = ctx.cookie_secure
    login_csrf = ctx.login_csrf
    prefix = ctx.prefix
    resolved_login_ip_throttle = ctx.resolved_login_ip_throttle
    resolved_login_throttle = ctx.resolved_login_throttle
    resolved_mfa_throttle = ctx.resolved_mfa_throttle
    revocations = ctx.revocations
    router = ctx.router
    store = ctx.store
    trusted_ip_header = ctx.trusted_ip_header

    @router.get("/login", name="admin_login_form")
    async def login_form(
        request: Request,
        next: str | None = None,
    ) -> HTMLResponse:
        """Render the login form (or redirect when already signed in).

        Args:
            request (Request): The inbound request.
            next (str | None): Optional post-login destination.

        Returns:
            HTMLResponse: The rendered login template.

        With ``Secure`` cookies, a request that arrives as ``http`` on a
        public host is a TLS-terminating proxy the app does not know
        about: the form posts to ``http://``, the browser flags the
        password field as not secure, and the ``Secure`` cookies never
        come back. The page still renders; a warning names the setting
        that fixes it, since nothing else in the response says why.
        """
        if (
            cookie_secure
            and request.url.scheme == "http"
            and request.url.hostname not in LOOPBACK_HOSTNAMES
        ):
            logger.warning(
                "Admin login page served over http on %s with Secure cookies:"
                " the form posts to http:// and the browser flags it as not"
                " secure. Behind a TLS-terminating proxy, set"
                " SERVER_PUBLIC_SCHEME=https and add PublicSchemeMiddleware.",
                request.url.hostname,
            )
        if await _load_session(request) is not None:
            return _render_login(request, {"user": None})
        return _render_login(
            request,
            {"user": None, "error": None, "next": next or ""},
        )

    def _render_login(
        request: Request,
        context: dict[str, Any],
        *,
        status_code: int = 200,
    ) -> HTMLResponse:
        """Render ``login.html`` with a CSRF token in the form and the cookie.

        Every render of the login page goes through here — the plain form,
        a wrong password, a spent budget, an expired form — so whichever
        page the operator submits next carries a token the submit accepts.

        Args:
            request (Request): The inbound request.
            context (dict[str, Any]): Template variables.
            status_code (int): HTTP status code.

        Returns:
            HTMLResponse: The login page, with the token cookie set.
        """
        token = login_csrf.issue(request)
        response = _render(
            request,
            "login.html",
            {**context, "csrf_token": token},
            status_code=status_code,
        )
        login_csrf.attach(response, token)
        return response

    def _login_throttled(request: Request, retry_after_seconds: int) -> Response:
        """Re-render the login form as ``429`` with ``Retry-After``.

        Args:
            request (Request): The inbound request.
            retry_after_seconds (int): Seconds until the budget resets.

        Returns:
            Response: The login page carrying the throttle message.
        """
        blocked = _render_login(
            request,
            {"user": None, "error": _t("login.error.throttled")},
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        blocked.headers["Retry-After"] = str(max(retry_after_seconds, 1))
        return blocked

    @router.post("/login", name="admin_login")
    async def login_submit(
        request: Request,
        identifier: str = Form(...),
        password: str = Form(...),
        csrf_token: str = Form(""),
        db_session: AsyncSession = Depends(_db_session),
    ) -> Response:
        """Verify credentials and issue the session cookie.

        Args:
            request (Request): The inbound request.
            identifier (str): The email submitted in the form.
            password (str): The submitted password.
            csrf_token (str): The pre-login token from the form's hidden
                field; empty when the field is missing, which is refused
                like a wrong one rather than as a ``422``.
            db_session (AsyncSession): The DB session.

        The CSRF token is checked first, before either budget and before
        the password: a cross-site submit must not spend the operator's
        attempts, and must not learn whether the credentials work. It is
        refused with ``403`` and the form re-rendered with a fresh token.

        The two login budgets run in the order ``make_auth_router`` uses
        for ``/auth/login``. The IP budget is **reserved** first, so a
        blocked source does not spend the budget of the identifier it is
        trying. The identifier budget is then reserved too, both before
        the password is checked — a burst of concurrent guesses cannot
        all pass a "not blocked yet" read together. A refused login keeps
        its IP slot spent; any other outcome gives it back. A successful
        login clears the identifier's key.

        Returns:
            Response: Redirect to the dashboard on success; rendered
            login form with an error message on failure, ``429`` with
            ``Retry-After`` when a budget is spent, ``403`` when the CSRF
            token is missing, expired or does not match its cookie.
        """
        if not login_csrf.verify(request, csrf_token):
            return _render_login(
                request,
                {"user": None, "error": _t("login.error.csrf")},
                status_code=status.HTTP_403_FORBIDDEN,
            )
        ip_key = (
            f"admin-login-ip:{get_client_ip(request, trusted_header=trusted_ip_header)}"
        )
        if resolved_login_ip_throttle is not None:
            ip_status = await resolved_login_ip_throttle.hit(ip_key)
            if ip_status.attempts > resolved_login_ip_throttle.max_attempts:
                return _login_throttled(request, ip_status.retry_after_seconds)
        failed = False
        try:
            identifier_key = login_throttle_key(identifier)
            if resolved_login_throttle is not None:
                attempt = await resolved_login_throttle.hit(identifier_key)
                if attempt.attempts > resolved_login_throttle.max_attempts:
                    return _login_throttled(request, attempt.retry_after_seconds)
            try:
                principal = await auth_backend.authenticate(
                    db_session,
                    identifier=identifier,
                    password=password,
                )
            except AdminAuthError as exc:
                failed = True
                return _render_login(
                    request,
                    {"user": None, "error": exc.message},
                    status_code=exc.status_code,
                )
        finally:
            if resolved_login_ip_throttle is not None and not failed:
                await resolved_login_ip_throttle.release(ip_key)
        if resolved_login_throttle is not None:
            await resolved_login_throttle.reset(identifier_key)
        pending = auth_backend.mfa_enabled(principal)
        session = AdminSession(
            principal_id=auth_backend.principal_id(principal),
            issued_at=datetime.now(tz=UTC).timestamp(),
            csrf_token=secrets.token_urlsafe(32),
            mfa_pending=pending,
            credential_digest=_credential_digest(principal),
        )
        response = RedirectResponse(
            url=f"{prefix}/mfa" if pending else f"{prefix}/",
            status_code=status.HTTP_303_SEE_OTHER,
        )
        store.save(response, session)
        login_csrf.clear(response)
        return response

    @router.post("/logout", name="admin_logout")
    async def logout(
        request: Request,
        csrf_token: str = Form(...),
    ) -> Response:
        """Clear the active session.

        Args:
            request (Request): The inbound request.
            csrf_token (str): CSRF token submitted with the form.

        Returns:
            Response: Redirect to the login page.

        Raises:
            HTTPException: ``403`` when the CSRF token mismatches.
        """
        session = store.load(request)
        if session is not None and not constant_time_equal(
            session.csrf_token, csrf_token
        ):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "csrf token mismatch")
        if session is not None:
            await revocations.revoke(session)
        response = RedirectResponse(
            url=f"{prefix}/login",
            status_code=status.HTTP_303_SEE_OTHER,
        )
        store.clear(response)
        return response

    @router.get("/mfa", name="admin_mfa")
    async def mfa_challenge(request: Request) -> Response:
        """Render the TOTP challenge after a password step that needs MFA.

        Args:
            request (Request): The inbound request.

        Returns:
            Response: The challenge page, or a redirect to login (no
            session) / dashboard (already fully authenticated).
        """
        session = await _load_session(request)
        if session is None:
            return RedirectResponse(
                f"{prefix}/login", status_code=status.HTTP_303_SEE_OTHER
            )
        if not session.mfa_pending:
            return RedirectResponse(f"{prefix}/", status_code=status.HTTP_303_SEE_OTHER)
        return _render(
            request,
            "mfa.html",
            {"user": None, "session": session, "error": None},
        )

    @router.post("/mfa", name="admin_mfa_submit")
    async def mfa_submit(
        request: Request,
        code: str = Form(...),
        csrf_token: str = Form(...),
        db_session: AsyncSession = Depends(_db_session),
    ) -> Response:
        """Verify the TOTP code and upgrade the pending session.

        Args:
            request (Request): The inbound request.
            code (str): The submitted authenticator code.
            csrf_token (str): CSRF token from the challenge form.
            db_session (AsyncSession): The DB session.

        Returns:
            Response: Redirect to the dashboard on success; the
            re-rendered challenge (``401``) on a bad code.

        Raises:
            HTTPException: ``403`` on CSRF mismatch.
        """
        session = await _load_session(request)
        if session is None or not session.mfa_pending:
            return RedirectResponse(
                f"{prefix}/login", status_code=status.HTTP_303_SEE_OTHER
            )
        if not constant_time_equal(session.csrf_token, csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "csrf token mismatch")
        principal = await auth_backend.load_principal(db_session, session.principal_id)
        if principal is None or not _credential_matches(session, principal):
            return RedirectResponse(
                f"{prefix}/login", status_code=status.HTTP_303_SEE_OTHER
            )
        throttle_key = f"admin-mfa:{session.principal_id}"
        attempt = await resolved_mfa_throttle.hit(throttle_key)
        if attempt.attempts > resolved_mfa_throttle.max_attempts:
            blocked = _render(
                request,
                "mfa.html",
                {
                    "user": None,
                    "session": session,
                    "error": _t("mfa.error.throttled"),
                },
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            )
            blocked.headers["Retry-After"] = str(attempt.retry_after_seconds)
            return blocked
        if not await auth_backend.claim_mfa_step(db_session, principal, code):
            return _render(
                request,
                "mfa.html",
                {"user": None, "session": session, "error": _t("mfa.error.invalid")},
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
        await db_session.commit()
        await resolved_mfa_throttle.reset(throttle_key)
        upgraded = AdminSession(
            principal_id=session.principal_id,
            issued_at=datetime.now(tz=UTC).timestamp(),
            csrf_token=secrets.token_urlsafe(32),
            mfa_pending=False,
            credential_digest=_credential_digest(principal),
        )
        response = RedirectResponse(
            url=f"{prefix}/", status_code=status.HTTP_303_SEE_OTHER
        )
        store.save(response, upgraded)
        return response
