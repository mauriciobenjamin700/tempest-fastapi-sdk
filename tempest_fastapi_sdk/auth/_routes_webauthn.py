"""WebAuthn / passkey routes of ``make_auth_router``.

Split out of ``auth/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Depends, status

from tempest_fastapi_sdk.auth._router_context import AuthRouterContext
from tempest_fastapi_sdk.auth._router_support import (
    _credential_schema,
    _decode_credential_id,
)
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum
from tempest_fastapi_sdk.auth.schemas import (
    LoginResponseSchema,
    WebAuthnAuthenticateBeginSchema,
    WebAuthnAuthenticateCompleteSchema,
    WebAuthnCredentialSchema,
    WebAuthnDeleteSchema,
    WebAuthnOptionsSchema,
    WebAuthnRegisterBeginSchema,
    WebAuthnRegisterCompleteSchema,
)
from tempest_fastapi_sdk.utils.token_types import (
    AMR_HARDWARE_KEY,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.auth.webauthn import WebAuthnService
    from tempest_fastapi_sdk.db.user_model import BaseUserModel


def install_webauthn_routes(ctx: AuthRouterContext) -> None:
    """Register the WebAuthn / passkey routes.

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
    current_user_dep = ctx.current_user_dep
    refuse_impersonated = Depends(ctx.refuse_impersonated_dep)
    recovery_code_model = ctx.recovery_code_model
    resolved_mfa_throttle = ctx.resolved_mfa_throttle
    route_docs = ctx.route_docs
    router = ctx.router
    service = ctx.service
    session_dep = ctx.session_dep
    webauthn = ctx.webauthn

    if webauthn is not None and service.webauthn_credential_model is None:
        service.webauthn_credential_model = webauthn.credential_model

    if auth_settings.AUTH_WEBAUTHN_ENABLED and ctx.mounts(AuthFlowEnum.WEBAUTHN):
        if webauthn is None:
            raise RuntimeError(
                "AUTH_WEBAUTHN_ENABLED=True requires a configured "
                "WebAuthnService passed to make_auth_router(webauthn=...)."
            )
        service_webauthn: WebAuthnService = webauthn

        @router.post(
            "/webauthn/register/begin",
            dependencies=[refuse_impersonated],
            responses=authenticated_responses,
            response_model=WebAuthnOptionsSchema,
            summary=route_docs.summary("auth.webauthn_register_begin"),
            description=route_docs.description("auth.webauthn_register_begin"),
        )
        async def webauthn_register_begin(
            payload: WebAuthnRegisterBeginSchema,
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> WebAuthnOptionsSchema:
            """Return the creation options plus the ceremony handle.

            The access token is not enough on its own: a passkey signs in
            without the password or the second factor, so whoever holds a
            leaked token could otherwise turn it into a credential that
            survives the token's expiry and a password reset. The caller
            re-enters the password, plus a TOTP or recovery code when the
            account has MFA enrolled (:meth:`UserAuthService.reauthenticate`),
            before any challenge is issued. The proof is spent here and
            committed, so a TOTP step accepted at ``begin`` cannot be
            replayed.

            Args:
                payload (WebAuthnRegisterBeginSchema): The password and,
                    for an MFA account, the second factor.
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.

            Returns:
                WebAuthnOptionsSchema: Options for
                ``navigator.credentials.create()`` and the
                ``challenge_id`` to echo back.
            """
            user = await service.reauthenticate(
                session,
                user=user,
                current_password=payload.current_password,
                code=payload.code,
                recovery_code_model=recovery_code_model,
                throttle=resolved_mfa_throttle,
            )
            await session.commit()
            options, challenge_id = await service_webauthn.register_begin(
                session,
                user=user,
            )
            return WebAuthnOptionsSchema(
                challenge_id=challenge_id,
                options=options,
            )

        @router.post(
            "/webauthn/register/complete",
            dependencies=[refuse_impersonated],
            responses=authenticated_responses,
            response_model=WebAuthnCredentialSchema,
            summary=route_docs.summary("auth.webauthn_register_complete"),
            description=route_docs.description("auth.webauthn_register_complete"),
        )
        async def webauthn_register_complete(
            payload: WebAuthnRegisterCompleteSchema,
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> WebAuthnCredentialSchema:
            """Verify the attestation and persist the credential.

            Args:
                payload (WebAuthnRegisterCompleteSchema): The ceremony
                    handle, the browser's response and an optional label.
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.

            Returns:
                WebAuthnCredentialSchema: The stored credential.
            """
            record = await service_webauthn.register_complete(
                session,
                user=user,
                challenge_id=payload.challenge_id,
                response=payload.credential,
                name=payload.name,
            )
            await session.commit()
            return _credential_schema(record)

        @router.post(
            "/webauthn/authenticate/begin",
            response_model=WebAuthnOptionsSchema,
            summary=route_docs.summary("auth.webauthn_authenticate_begin"),
            description=route_docs.description("auth.webauthn_authenticate_begin"),
        )
        async def webauthn_authenticate_begin(
            payload: WebAuthnAuthenticateBeginSchema,
            session: AsyncSession = session_dep,
        ) -> WebAuthnOptionsSchema:
            """Return the request options plus the ceremony handle.

            Args:
                payload (WebAuthnAuthenticateBeginSchema): Optional email
                    narrowing the ceremony.
                session (AsyncSession): The request-scoped DB session.

            Returns:
                WebAuthnOptionsSchema: Options for
                ``navigator.credentials.get()`` and the ``challenge_id``
                to echo back.
            """
            options, challenge_id = await service_webauthn.authenticate_begin(
                session,
                email=payload.email,
            )
            return WebAuthnOptionsSchema(
                challenge_id=challenge_id,
                options=options,
            )

        @router.post(
            "/webauthn/authenticate/complete",
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.webauthn_authenticate_complete"),
            description=route_docs.description("auth.webauthn_authenticate_complete"),
        )
        async def webauthn_authenticate_complete(
            payload: WebAuthnAuthenticateCompleteSchema,
            session: AsyncSession = session_dep,
        ) -> LoginResponseSchema:
            """Verify the assertion and mint the token pair.

            Args:
                payload (WebAuthnAuthenticateCompleteSchema): The ceremony
                    handle and the browser's assertion.
                session (AsyncSession): The request-scoped DB session.

            Returns:
                LoginResponseSchema: The access + refresh token pair.
            """
            user = await service_webauthn.authenticate_complete(
                session,
                challenge_id=payload.challenge_id,
                response=payload.credential,
            )
            service.require_verified_login(user)
            access, refresh = await _issue_pair(session, user, (AMR_HARDWARE_KEY,))
            await session.commit()
            return LoginResponseSchema(
                user_id=user.id,
                access_token=access,
                refresh_token=refresh,
            )

        @router.get(
            "/webauthn/credentials",
            responses=authenticated_responses,
            response_model=list[WebAuthnCredentialSchema],
            summary=route_docs.summary("auth.webauthn_list_credentials"),
            description=route_docs.description("auth.webauthn_list_credentials"),
        )
        async def webauthn_list_credentials(
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> list[WebAuthnCredentialSchema]:
            """Return the caller's registered credentials.

            Args:
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.

            Returns:
                list[WebAuthnCredentialSchema]: The credentials, possibly
                empty.
            """
            records = await service_webauthn.list_credentials(session, user=user)
            return [_credential_schema(record) for record in records]

        @router.post(
            "/webauthn/credentials/delete",
            dependencies=[refuse_impersonated],
            responses=authenticated_responses,
            status_code=status.HTTP_204_NO_CONTENT,
            summary=route_docs.summary("auth.webauthn_delete_credential"),
            description=route_docs.description("auth.webauthn_delete_credential"),
        )
        async def webauthn_delete_credential(
            payload: WebAuthnDeleteSchema,
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> None:
            """Delete one of the caller's credentials.

            Args:
                payload (WebAuthnDeleteSchema): The credential to remove.
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.
            """
            await service_webauthn.delete_credential(
                session,
                user=user,
                credential_id=_decode_credential_id(payload.credential_id),
            )
            await session.commit()
