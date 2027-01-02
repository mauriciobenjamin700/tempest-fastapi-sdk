"""HTML routes of ``AUTH_BACKEND_LINKS`` of ``make_auth_router``.

The activation, password-reset and email pages.

Split out of ``auth/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Request
from fastapi.responses import HTMLResponse

from tempest_fastapi_sdk.api.dependencies._refuse_head import NO_HEAD
from tempest_fastapi_sdk.auth._router_context import AuthRouterContext
from tempest_fastapi_sdk.auth._router_support import (
    _read_form_fields,
    _reload_if_expired,
    _require_jinja2,
)
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum
from tempest_fastapi_sdk.auth.locale import (
    auth_page_message,
)
from tempest_fastapi_sdk.auth.page_renderer import render_auth_page
from tempest_fastapi_sdk.db.user_token_model import UserTokenPurposeEnum
from tempest_fastapi_sdk.exceptions import (
    ConflictException,
    InvalidTokenException,
    NotFoundException,
    ValidationException,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_backend_link_routes(ctx: AuthRouterContext) -> None:
    """Register the HTML routes of ``AUTH_BACKEND_LINKS``.

    The activation, password-reset and email pages.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`
    calls the installers in the order the routes had inside it before #1064.

    Args:
        ctx (AuthRouterContext): The state built by
            :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`.
    """
    _mount_if = ctx.mount_if
    _page_locale = ctx.page_locale
    _render_error = ctx.render_error
    auth_settings = ctx.auth_settings
    backend_links = ctx.backend_links
    login_url = ctx.login_url
    min_length = ctx.min_length
    prefix = ctx.prefix
    router = ctx.router
    service = ctx.service
    session_dep = ctx.session_dep
    template_dir = ctx.template_dir

    if backend_links:
        _require_jinja2()

        @_mount_if(
            ctx.mounts(AuthFlowEnum.ACTIVATION),
            router.get(
                "/activate/{token}",
                response_class=HTMLResponse,
                dependencies=NO_HEAD,
                include_in_schema=False,
                summary="Activate an account from the emailed link (HTML page)",
                description=(
                    "Backend-rendered activation landing page (mounted only "
                    "when ``AUTH_BACKEND_LINKS=True``). This is the URL the "
                    "activation **email button points at** when you have no "
                    "frontend: the user clicks it, the browser issues this "
                    "GET, the backend consumes the token and renders a "
                    "localized HTML success page "
                    "(``AUTH_ACTIVATION_SUCCESS_TEMPLATE``) — or an error "
                    "page (``AUTH_ACTIVATION_ERROR_TEMPLATE``) on a bad / "
                    "expired token. The page language follows the ``?lang=`` on "
                    "the emailed link, then the user's stored ``locale``, "
                    "then ``Accept-Language``, then ``AUTH_DEFAULT_LOCALE``."
                ),
            ),
        )
        async def activate_html(
            request: Request,
            token: str,
            session: AsyncSession = session_dep,
        ) -> HTMLResponse:
            locale = _page_locale(request)
            try:
                user = await service.activate(session, token=token)
            except InvalidTokenException as exc:
                await session.rollback()
                return _render_error(
                    auth_settings.AUTH_ACTIVATION_ERROR_TEMPLATE,
                    reason=exc.message,
                    locale=locale,
                )
            except service.exceptions.email_link_forbidden as exc:
                return _render_error(
                    auth_settings.AUTH_ACTIVATION_ERROR_TEMPLATE,
                    reason=exc.message,
                    locale=locale,
                    status_code=exc.status_code,
                )
            await session.commit()
            await _reload_if_expired(session, user)
            locale = _page_locale(request, user)
            html = render_auth_page(
                auth_settings.AUTH_ACTIVATION_SUCCESS_TEMPLATE,
                {"user": user, "login_url": login_url},
                template_dir=template_dir,
                locale=locale,
            )
            return HTMLResponse(content=html)

        @_mount_if(
            ctx.mounts(AuthFlowEnum.PASSWORD_RESET),
            router.get(
                "/password-reset/{token}",
                response_class=HTMLResponse,
                include_in_schema=False,
                summary="Render the password-reset form (HTML page)",
                description=(
                    "Backend-rendered password-reset form (mounted only when "
                    "``AUTH_BACKEND_LINKS=True``). This is the URL the reset "
                    "**email button points at** when you have no frontend: "
                    "the user clicks it and the backend validates the token, "
                    "then renders a localized HTML form "
                    "(``AUTH_PASSWORD_RESET_FORM_TEMPLATE``) that POSTs back "
                    "to the same path. A bad / expired token renders the "
                    "error page (``AUTH_PASSWORD_RESET_ERROR_TEMPLATE``) "
                    "instead. The page language follows the ``?lang=`` on "
                    "the emailed link, then the user's stored ``locale``, "
                    "then ``Accept-Language``, then ``AUTH_DEFAULT_LOCALE``."
                ),
            ),
        )
        async def password_reset_form(
            request: Request,
            token: str,
            session: AsyncSession = session_dep,
        ) -> HTMLResponse:
            locale = _page_locale(request)
            try:
                _record, user = await service.peek_token(
                    session,
                    token=token,
                    purpose=UserTokenPurposeEnum.PASSWORD_RESET,
                )
            except (InvalidTokenException, NotFoundException) as exc:
                return _render_error(
                    auth_settings.AUTH_PASSWORD_RESET_ERROR_TEMPLATE,
                    reason=exc.message,
                    locale=locale,
                )
            locale = _page_locale(request, user)
            if service.email_link_refused(user):
                refusal = service.exceptions.email_link_forbidden()
                return _render_error(
                    auth_settings.AUTH_PASSWORD_RESET_ERROR_TEMPLATE,
                    reason=refusal.message,
                    locale=locale,
                    status_code=refusal.status_code,
                )
            html = render_auth_page(
                auth_settings.AUTH_PASSWORD_RESET_FORM_TEMPLATE,
                {
                    "user": user,
                    "form_action": f"{prefix}/password-reset/{token}",
                    "min_length": min_length,
                    "error": None,
                    "login_url": login_url,
                },
                template_dir=template_dir,
                locale=locale,
            )
            return HTMLResponse(content=html)

        @_mount_if(
            ctx.mounts(AuthFlowEnum.PASSWORD_RESET),
            router.post(
                "/password-reset/{token}",
                response_class=HTMLResponse,
                include_in_schema=False,
                summary="Process the password-reset form (HTML, form-encoded)",
                description=(
                    "Form-encoded submit target for the backend password-"
                    "reset form (mounted only when "
                    "``AUTH_BACKEND_LINKS=True``). Validates that "
                    "``new_password`` and ``confirm_password`` match and "
                    "satisfy the password policy, consumes the token, stores "
                    "the new password, then re-renders the form with a "
                    "localized inline error on any problem, or the success "
                    "page (``AUTH_PASSWORD_RESET_SUCCESS_TEMPLATE``) when it "
                    "works. The page language follows the ``?lang=`` on "
                    "the emailed link, then the user's stored ``locale``, "
                    "then ``Accept-Language``, then ``AUTH_DEFAULT_LOCALE``."
                ),
            ),
        )
        async def password_reset_form_submit(
            request: Request,
            token: str,
            session: AsyncSession = session_dep,
        ) -> HTMLResponse:
            fields = await _read_form_fields(request)
            new_password = fields.get("new_password", "")
            confirm_password = fields.get("confirm_password", "")
            locale = _page_locale(request)
            if new_password != confirm_password:
                try:
                    _record, user = await service.peek_token(
                        session,
                        token=token,
                        purpose=UserTokenPurposeEnum.PASSWORD_RESET,
                    )
                except (InvalidTokenException, NotFoundException) as exc:
                    return _render_error(
                        auth_settings.AUTH_PASSWORD_RESET_ERROR_TEMPLATE,
                        reason=exc.message,
                        locale=locale,
                    )
                locale = _page_locale(request, user)
                html = render_auth_page(
                    auth_settings.AUTH_PASSWORD_RESET_FORM_TEMPLATE,
                    {
                        "user": user,
                        "form_action": f"{prefix}/password-reset/{token}",
                        "min_length": min_length,
                        "error": auth_page_message(locale, "passwords_do_not_match"),
                        "login_url": login_url,
                    },
                    template_dir=template_dir,
                    locale=locale,
                )
                return HTMLResponse(content=html, status_code=400)
            try:
                user = await service.confirm_password_reset(
                    session,
                    token=token,
                    new_password=new_password,
                )
            except (InvalidTokenException, NotFoundException) as exc:
                await session.rollback()
                return _render_error(
                    auth_settings.AUTH_PASSWORD_RESET_ERROR_TEMPLATE,
                    reason=exc.message,
                    locale=locale,
                )
            except service.exceptions.email_link_forbidden as exc:
                return _render_error(
                    auth_settings.AUTH_PASSWORD_RESET_ERROR_TEMPLATE,
                    reason=exc.message,
                    locale=locale,
                    status_code=exc.status_code,
                )
            except ValidationException as exc:
                await session.rollback()
                try:
                    _record, peek_user = await service.peek_token(
                        session,
                        token=token,
                        purpose=UserTokenPurposeEnum.PASSWORD_RESET,
                    )
                except (InvalidTokenException, NotFoundException):
                    return _render_error(
                        auth_settings.AUTH_PASSWORD_RESET_ERROR_TEMPLATE,
                        reason=exc.message,
                        locale=locale,
                    )
                locale = _page_locale(request, peek_user)
                html = render_auth_page(
                    auth_settings.AUTH_PASSWORD_RESET_FORM_TEMPLATE,
                    {
                        "user": peek_user,
                        "form_action": f"{prefix}/password-reset/{token}",
                        "min_length": min_length,
                        "error": exc.message,
                        "login_url": login_url,
                    },
                    template_dir=template_dir,
                    locale=locale,
                )
                return HTMLResponse(content=html, status_code=400)
            await session.commit()
            await _reload_if_expired(session, user)
            locale = _page_locale(request, user)
            html = render_auth_page(
                auth_settings.AUTH_PASSWORD_RESET_SUCCESS_TEMPLATE,
                {"user": user, "login_url": login_url},
                template_dir=template_dir,
                locale=locale,
            )
            return HTMLResponse(content=html)

        @_mount_if(
            ctx.mounts(AuthFlowEnum.EMAIL_CHANGE),
            router.get(
                "/email-change/{token}",
                response_class=HTMLResponse,
                dependencies=NO_HEAD,
                include_in_schema=False,
                summary="Confirm an email change from the emailed link (HTML page)",
                description=(
                    "Backend-rendered email-change confirmation page (mounted "
                    "only when ``AUTH_BACKEND_LINKS=True``). This is the URL "
                    "the confirmation **email button points at** when you have "
                    "no frontend: the user clicks it, the backend consumes the "
                    "token and applies the new address, then renders a "
                    "localized success page "
                    "(``AUTH_EMAIL_CHANGE_SUCCESS_TEMPLATE``) — or an error "
                    "page (``AUTH_EMAIL_CHANGE_ERROR_TEMPLATE``) on a bad / "
                    "expired token or a target address taken meanwhile. "
                    "The page language follows the ``?lang=`` on "
                    "the emailed link, then the user's stored ``locale``, "
                    "then ``Accept-Language``, then ``AUTH_DEFAULT_LOCALE``."
                ),
            ),
        )
        async def email_change_html(
            request: Request,
            token: str,
            session: AsyncSession = session_dep,
        ) -> HTMLResponse:
            locale = _page_locale(request)
            try:
                user = await service.confirm_email_change(session, token=token)
            except (InvalidTokenException, ConflictException) as exc:
                await session.rollback()
                return _render_error(
                    auth_settings.AUTH_EMAIL_CHANGE_ERROR_TEMPLATE,
                    reason=exc.message,
                    locale=locale,
                )
            await session.commit()
            await _reload_if_expired(session, user)
            locale = _page_locale(request, user)
            html = render_auth_page(
                auth_settings.AUTH_EMAIL_CHANGE_SUCCESS_TEMPLATE,
                {"user": user, "login_url": login_url},
                template_dir=template_dir,
                locale=locale,
            )
            return HTMLResponse(content=html)

        @_mount_if(
            ctx.mounts(AuthFlowEnum.EMAIL_VERIFY),
            router.get(
                "/email-verify/{token}",
                response_class=HTMLResponse,
                dependencies=NO_HEAD,
                include_in_schema=False,
                summary="Verify your current email from the emailed link (HTML page)",
                description=(
                    "Backend-rendered email-verification page (mounted only "
                    "when ``AUTH_BACKEND_LINKS=True``). Consumes the token, "
                    "marks the account active, and renders a localized success "
                    "page (``AUTH_EMAIL_VERIFICATION_SUCCESS_TEMPLATE``) — or "
                    "an error page (``AUTH_EMAIL_VERIFICATION_ERROR_TEMPLATE``) "
                    "on a bad / expired token. The page language follows the "
                    "``?lang=`` on the emailed link, then the user's stored "
                    "``locale``, "
                    "then ``Accept-Language``, then ``AUTH_DEFAULT_LOCALE``."
                ),
            ),
        )
        async def email_verify_html(
            request: Request,
            token: str,
            session: AsyncSession = session_dep,
        ) -> HTMLResponse:
            locale = _page_locale(request)
            try:
                user = await service.confirm_email_verification(session, token=token)
            except InvalidTokenException as exc:
                await session.rollback()
                return _render_error(
                    auth_settings.AUTH_EMAIL_VERIFICATION_ERROR_TEMPLATE,
                    reason=exc.message,
                    locale=locale,
                )
            await session.commit()
            await _reload_if_expired(session, user)
            locale = _page_locale(request, user)
            html = render_auth_page(
                auth_settings.AUTH_EMAIL_VERIFICATION_SUCCESS_TEMPLATE,
                {"user": user, "login_url": login_url},
                template_dir=template_dir,
                locale=locale,
            )
            return HTMLResponse(content=html)
