"""Email recovery, refresh, logout and cookie-delivery routes of ``make_auth_router``.

Split out of ``auth/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Request, Response, status
from pydantic import BeforeValidator

from tempest_fastapi_sdk.auth._router_context import AuthRouterContext
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum
from tempest_fastapi_sdk.auth.schemas import (
    CookieLogoutSchema,
    EmailChangeResponseSchema,
    EmailRecoveryRequestSchema,
    LoginResponseSchema,
    LoginSchema,
    LogoutSchema,
    RefreshSchema,
)
from tempest_fastapi_sdk.auth.token_delivery import (
    apply_auth_cookies,
    clear_auth_cookies,
)
from tempest_fastapi_sdk.exceptions import (
    UnauthorizedException,
)

if TYPE_CHECKING:
    from typing import Any

    from sqlalchemy.ext.asyncio import AsyncSession


def _ignore_non_json(body: object) -> object:
    """Read a body that did not come as JSON as no body at all.

    The cookie logout took no body before ``all_sessions`` existed, so a form
    carrying a CSRF token was ignored and answered ``204``. FastAPI hands
    a body of another content type over as raw ``bytes``; refusing it with
    ``422`` would leave that client logged in.

    Args:
        body (object): The parsed JSON, or the raw bytes.

    Returns:
        object: ``body``, or ``None`` for raw bytes.
    """
    return None if isinstance(body, bytes) else body


def install_session_routes(ctx: AuthRouterContext) -> None:
    """Register the email recovery, refresh, logout and cookie-delivery routes.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`
    calls the installers in the order the routes had inside it before #1064.

    Args:
        ctx (AuthRouterContext): The state built by
            :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`.
    """
    _client_ip = ctx.client_ip
    _mount_if = ctx.mount_if
    _throttled_login = ctx.throttled_login
    auth_settings = ctx.auth_settings
    cookie_enabled = ctx.cookie_enabled
    cookie_suffix = ctx.cookie_suffix
    cookies = ctx.cookies
    forward_recovery_throttles = ctx.forward_recovery_throttles
    login_ip_throttle = ctx.login_ip_throttle
    login_responses = ctx.login_responses
    mount_bearer = ctx.mount_bearer
    recovery_code_model = ctx.recovery_code_model
    resolved_login_throttle = ctx.resolved_login_throttle
    resolved_mfa_throttle = ctx.resolved_mfa_throttle
    route_docs = ctx.route_docs
    router = ctx.router
    service = ctx.service
    session_dep = ctx.session_dep

    @_mount_if(
        auth_settings.AUTH_EMAIL_RECOVERY_ENABLED
        and ctx.mounts(AuthFlowEnum.EMAIL_RECOVERY),
        router.post(
            "/email-recovery/request",
            response_model=EmailChangeResponseSchema,
            status_code=status.HTTP_202_ACCEPTED,
            summary=route_docs.summary("auth.email_recovery_request"),
            description=route_docs.description("auth.email_recovery_request"),
        ),
    )
    async def email_recovery_request(
        payload: EmailRecoveryRequestSchema,
        request: Request,
        session: AsyncSession = session_dep,
    ) -> EmailChangeResponseSchema:
        """Start an email move proven by password (and second factor).

        The password and code checked here spend the budgets of
        ``/auth/login`` and ``/auth/mfa/verify`` — the same throttle
        instances — so this route is not a way around them. A spent budget
        answers the same generic ``202``.

        Args:
            payload (EmailRecoveryRequestSchema): Old and new address,
                password, optional code.
            request (Request): The inbound request (client IP).
            session (AsyncSession): The request-scoped DB session.

        Returns:
            EmailChangeResponseSchema: The generic message, plus the link
            when the service surfaces it.
        """
        throttles: dict[str, Any] = (
            {
                "login_throttle": resolved_login_throttle,
                "login_ip_throttle": login_ip_throttle,
                "client_ip": _client_ip(request),
                "mfa_throttle": resolved_mfa_throttle,
            }
            if forward_recovery_throttles
            else {}
        )
        token = await service.request_email_recovery(
            session,
            email=payload.email,
            new_email=payload.new_email,
            current_password=payload.current_password,
            mfa_code=payload.mfa_code,
            recovery_code_model=recovery_code_model,
            **throttles,
        )
        await session.commit()
        message = "If the details match an account, a confirmation link was sent."
        if token is None:
            return EmailChangeResponseSchema(message=message, confirm_url=None)
        return EmailChangeResponseSchema(message=message, confirm_url=token.url)

    @_mount_if(
        mount_bearer,
        router.post(
            "/refresh",
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.refresh"),
            description=route_docs.description("auth.refresh"),
        ),
    )
    async def refresh(
        payload: RefreshSchema,
        session: AsyncSession = session_dep,
    ) -> LoginResponseSchema:
        user, access, refresh_token = await service.refresh_tokens(
            session,
            refresh_token=payload.refresh_token,
        )
        await session.commit()
        return LoginResponseSchema(
            user_id=user.id,
            access_token=access,
            refresh_token=refresh_token,
        )

    if mount_bearer and service.refresh_token_model is not None:

        @router.post(
            "/logout",
            status_code=status.HTTP_204_NO_CONTENT,
            summary=route_docs.summary("auth.logout"),
            description=route_docs.description("auth.logout"),
        )
        async def logout(
            payload: LogoutSchema,
            session: AsyncSession = session_dep,
        ) -> None:
            await service.revoke_refresh_token(
                session,
                refresh_token=payload.refresh_token,
                all_sessions=payload.all_sessions,
            )
            await session.commit()

    if cookie_enabled:

        @router.post(
            f"{cookie_suffix}/login",
            response_model=LoginResponseSchema,
            responses=login_responses,
            summary=route_docs.summary("auth.login_cookie"),
            description=route_docs.description("auth.login_cookie"),
        )
        async def login_cookie(
            payload: LoginSchema,
            request: Request,
            response: Response,
            session: AsyncSession = session_dep,
        ) -> LoginResponseSchema:
            user = await _throttled_login(request, session, payload)
            if service.is_mfa_enrolled(user):
                mfa_token = service.issue_mfa_token(user)
                await session.commit()
                return LoginResponseSchema(
                    user_id=user.id,
                    mfa_required=True,
                    mfa_token=mfa_token,
                )
            access, refresh = await service.issue_token_pair(session, user)
            await session.commit()
            apply_auth_cookies(
                response,
                access_token=access,
                refresh_token=refresh,
                config=cookies,
            )
            return LoginResponseSchema(user_id=user.id)

        @router.post(
            f"{cookie_suffix}/refresh",
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.refresh_cookie"),
            description=route_docs.description("auth.refresh_cookie"),
        )
        async def refresh_cookie(
            request: Request,
            response: Response,
            session: AsyncSession = session_dep,
        ) -> LoginResponseSchema:
            token = request.cookies.get(cookies.refresh_name)
            if not token:
                raise UnauthorizedException(
                    message="Missing refresh token cookie",
                )
            user, access, refresh_token = await service.refresh_tokens(
                session,
                refresh_token=token,
            )
            await session.commit()
            apply_auth_cookies(
                response,
                access_token=access,
                refresh_token=refresh_token,
                config=cookies,
            )
            return LoginResponseSchema(user_id=user.id)

        @router.post(
            f"{cookie_suffix}/logout",
            status_code=status.HTTP_204_NO_CONTENT,
            summary=route_docs.summary("auth.logout_cookie"),
            description=route_docs.description("auth.logout_cookie"),
        )
        async def logout_cookie(
            request: Request,
            response: Response,
            payload: Annotated[
                CookieLogoutSchema | None, BeforeValidator(_ignore_non_json)
            ] = None,
            session: AsyncSession = session_dep,
        ) -> None:
            token = request.cookies.get(cookies.refresh_name)
            if token and service.refresh_token_model is not None:
                await service.revoke_refresh_token(
                    session,
                    refresh_token=token,
                    all_sessions=payload is not None and payload.all_sessions,
                )
                await session.commit()
            clear_auth_cookies(response, config=cookies)
