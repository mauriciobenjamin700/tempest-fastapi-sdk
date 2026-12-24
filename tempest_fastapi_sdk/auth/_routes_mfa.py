"""TOTP MFA routes of ``make_auth_router``.

Split out of ``auth/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import Depends, Request, Response, status

from tempest_fastapi_sdk.api.error_docs import error_responses
from tempest_fastapi_sdk.auth._router_context import AuthRouterContext
from tempest_fastapi_sdk.auth.exceptions import (
    MFAAlreadyEnrolledException,
    MfaThrottledException,
)
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum
from tempest_fastapi_sdk.auth.schemas import (
    LoginResponseSchema,
    MFAConfirmSchema,
    MFADisableSchema,
    MFAEnrollResponseSchema,
    MFAEnrollSchema,
    MFAVerifySchema,
)
from tempest_fastapi_sdk.auth.token_delivery import (
    apply_auth_cookies,
)
from tempest_fastapi_sdk.db.mixins import MFAMixin
from tempest_fastapi_sdk.exceptions import UnauthorizedException
from tempest_fastapi_sdk.utils.token_types import (
    MFA_AMR,
)
from tempest_fastapi_sdk.utils.totp import provisioning_qr_data_uri

if TYPE_CHECKING:
    from typing import Any

    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.db.user_model import BaseUserModel


def install_mfa_routes(ctx: AuthRouterContext) -> None:
    """Register the TOTP MFA routes.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`
    calls the installers in the order the routes had inside it before #1064.

    Args:
        ctx (AuthRouterContext): The state built by
            :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`.
    """
    _issue_pair = ctx.issue_pair
    auth_settings = ctx.auth_settings
    authenticated_responses = ctx.authenticated_responses
    cookie_enabled = ctx.cookie_enabled
    cookies = ctx.cookies
    current_user_dep = ctx.current_user_dep
    refuse_impersonated = Depends(ctx.refuse_impersonated_dep)
    forward_confirm_throttle = ctx.forward_confirm_throttle
    forward_disable_throttle = ctx.forward_disable_throttle
    recovery_code_model = ctx.recovery_code_model
    resolved_mfa_throttle = ctx.resolved_mfa_throttle
    route_docs = ctx.route_docs
    router = ctx.router
    service = ctx.service
    session_dep = ctx.session_dep

    if auth_settings.AUTH_MFA_ENABLED and ctx.mounts(AuthFlowEnum.MFA):
        if recovery_code_model is None:
            raise RuntimeError(
                "AUTH_MFA_ENABLED=True requires a concrete recovery_code_model "
                "(subclass of BaseUserRecoveryCodeModel) passed to "
                "make_auth_router(recovery_code_model=...)."
            )

        @router.post(
            "/mfa/enroll",
            dependencies=[refuse_impersonated],
            response_model=MFAEnrollResponseSchema,
            summary=route_docs.summary("auth.mfa_enroll"),
            description=route_docs.description("auth.mfa_enroll"),
            responses={
                **authenticated_responses,
                status.HTTP_409_CONFLICT: {
                    "description": route_docs.text("auth.mfa_enroll.409"),
                },
            },
        )
        async def mfa_enroll(
            payload: MFAEnrollSchema | None = None,
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> MFAEnrollResponseSchema:
            """Start TOTP enrollment and return the secret plus recovery codes.

            The access token is not enough on its own: the factor this
            stages gates every later login, and ``/mfa/confirm`` revokes
            the other sessions and hands the confirming device a fresh
            pair. Whoever holds a leaked token could otherwise lock the
            owner behind an authenticator of their own. With
            ``AUTH_MFA_ENROLL_REQUIRES_PASSWORD`` on (default) the caller
            re-enters the password (:meth:`UserAuthService.reauthenticate`)
            before any secret is staged, as ``/webauthn/register/begin``
            does. An account with an active factor gets ``409`` first.

            Args:
                payload (MFAEnrollSchema | None): The current password.
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.

            Returns:
                MFAEnrollResponseSchema: The shared secret, provisioning URI,
            its QR code (``None`` without ``segno``) and one-time recovery
            codes — returned only once.

            Raises:
                MFAAlreadyEnrolledException: When MFA is already active
                    for the caller.
                UnauthorizedException: When the password is required and
                    missing or wrong.
            """
            if auth_settings.AUTH_MFA_ENROLL_REQUIRES_PASSWORD:
                if isinstance(user, MFAMixin) and user.totp_enabled_at is not None:
                    raise MFAAlreadyEnrolledException()
                current_password = (
                    payload.current_password if payload is not None else None
                )
                if current_password is None:
                    raise UnauthorizedException(message="current password is required")
                user = await service.reauthenticate(
                    session,
                    user=user,
                    current_password=current_password,
                )
            secret, uri, codes = await service.mfa_enroll(
                session,
                user=user,
                recovery_code_model=recovery_code_model,
            )
            await session.commit()
            try:
                qr: str | None = provisioning_qr_data_uri(uri)
            except ImportError:
                qr = None
            return MFAEnrollResponseSchema(
                secret=secret,
                provisioning_uri=uri,
                provisioning_qr=qr,
                recovery_codes=codes,
            )

        mfa_throttle_responses: dict[int | str, dict[str, Any]] = error_responses(
            MfaThrottledException,
            descriptions={
                status.HTTP_429_TOO_MANY_REQUESTS: route_docs.text("auth.mfa.429"),
            },
        )

        @router.post(
            "/mfa/confirm",
            dependencies=[refuse_impersonated],
            responses={
                **authenticated_responses,
                **error_responses(
                    MFAAlreadyEnrolledException,
                    descriptions={
                        status.HTTP_409_CONFLICT: route_docs.text(
                            "auth.mfa_confirm.409"
                        ),
                    },
                ),
                **mfa_throttle_responses,
            },
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.mfa_confirm"),
            description=route_docs.description("auth.mfa_confirm"),
        )
        async def mfa_confirm(
            payload: MFAConfirmSchema,
            request: Request,
            response: Response,
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> LoginResponseSchema:
            """Confirm TOTP enrollment and hand the caller an MFA session.

            Args:
                payload (MFAConfirmSchema): The 6-digit code from the authenticator.
                request (Request): Tells a bearer caller from a cookie one.
                response (Response): Receives the cookies in cookie mode.
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.

            Returns:
                LoginResponseSchema: The new pair in the body for a bearer
                caller; ``user_id`` only (tokens in cookies) for a caller
                that authenticated with the access cookie.
            """
            if forward_confirm_throttle:
                await service.mfa_confirm(
                    session,
                    user=user,
                    code=payload.code,
                    throttle=resolved_mfa_throttle,
                )
            else:
                await service.mfa_confirm(session, user=user, code=payload.code)
            access, refresh = await _issue_pair(session, user, MFA_AMR)
            await session.commit()
            bearer_caller = (
                request.headers.get("authorization", "").lower().startswith("bearer ")
            )
            if cookie_enabled and not bearer_caller:
                apply_auth_cookies(
                    response,
                    access_token=access,
                    refresh_token=refresh,
                    config=cookies,
                )
                return LoginResponseSchema(user_id=user.id)
            return LoginResponseSchema(
                user_id=user.id,
                access_token=access,
                refresh_token=refresh,
            )

        @router.post(
            "/mfa/disable",
            dependencies=[refuse_impersonated],
            responses={**authenticated_responses, **mfa_throttle_responses},
            status_code=status.HTTP_204_NO_CONTENT,
            summary=route_docs.summary("auth.mfa_disable"),
            description=route_docs.description("auth.mfa_disable"),
        )
        async def mfa_disable(
            payload: MFADisableSchema,
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> None:
            """Disable TOTP after re-authenticating with password and code.

            Args:
                payload (MFADisableSchema): The account password plus a valid TOTP
                    or recovery code.
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.
            """
            if forward_disable_throttle:
                await service.mfa_disable(
                    session,
                    user=user,
                    password=payload.password,
                    code=payload.code,
                    recovery_code_model=recovery_code_model,
                    throttle=resolved_mfa_throttle,
                )
            else:
                await service.mfa_disable(
                    session,
                    user=user,
                    password=payload.password,
                    code=payload.code,
                    recovery_code_model=recovery_code_model,
                )
            await session.commit()

        @router.post(
            "/mfa/verify",
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.mfa_verify"),
            description=route_docs.description("auth.mfa_verify"),
        )
        async def mfa_verify(
            payload: MFAVerifySchema,
            session: AsyncSession = session_dep,
        ) -> LoginResponseSchema:
            """Exchange an MFA token plus TOTP code for the real JWT pair.

            Args:
                payload (MFAVerifySchema): The short-lived ``mfa_token`` from step
                    one plus the current TOTP or recovery code.
                session (AsyncSession): The request-scoped DB session.

            Returns:
                LoginResponseSchema: The access + refresh token pair.
            """
            user = await service.mfa_verify(
                session,
                mfa_token=payload.mfa_token,
                code=payload.code,
                recovery_code_model=recovery_code_model,
                throttle=resolved_mfa_throttle,
            )
            access, refresh = await _issue_pair(
                session, user, service.second_factor_amr(payload.mfa_token)
            )
            await session.commit()
            return LoginResponseSchema(
                user_id=user.id,
                access_token=access,
                refresh_token=refresh,
            )
