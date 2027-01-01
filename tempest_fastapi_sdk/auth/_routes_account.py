"""Account routes of ``make_auth_router``.

Signup, activation, login, password reset, ``/me``, password change and
email change.

Split out of ``auth/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import Depends, Request, Response, status

from tempest_fastapi_sdk.auth._login_flow import require_verified_after_link
from tempest_fastapi_sdk.auth._router_context import AuthRouterContext
from tempest_fastapi_sdk.auth._router_support import (
    SIGNUP_THROTTLED_MESSAGE,
)
from tempest_fastapi_sdk.auth.exceptions import (
    SignupThrottledException,
)
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum
from tempest_fastapi_sdk.auth.schemas import (
    ActivationRequestSchema,
    ActivationResendResponseSchema,
    ActivationResponseSchema,
    ActivationWithheld,
    AuthUserSchema,
    EmailChangeConfirmSchema,
    EmailChangeRequestSchema,
    EmailChangeResponseSchema,
    LoginResponseSchema,
    LoginSchema,
    PasswordChangeSchema,
    PasswordResetConfirmSchema,
    PasswordResetRequestSchema,
    PasswordResetResponseSchema,
    SignupResponseSchema,
    SignupSchema,
)
from tempest_fastapi_sdk.auth.token_delivery import (
    apply_auth_cookies,
)
from tempest_fastapi_sdk.utils.token_types import (
    AMR_EMAIL_LINK,
    MFA_AMR,
    MFA_AMR_METHODS,
    PASSWORD_AMR,
    token_amr,
)

if TYPE_CHECKING:
    from typing import Any

    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.db.user_model import BaseUserModel


def install_account_routes(ctx: AuthRouterContext) -> None:
    """Register the account routes.

    Signup, activation, login, password reset, ``/me``, password change
    and email change.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`
    calls the installers in the order the routes had inside it before #1064.

    Args:
        ctx (AuthRouterContext): The state built by
            :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`.
    """
    _challenge = ctx.challenge
    _client_ip = ctx.client_ip
    _issue_pair = ctx.issue_pair
    _mount_if = ctx.mount_if
    _throttled_login = ctx.throttled_login
    authenticated_responses = ctx.authenticated_responses
    cookie_enabled = ctx.cookie_enabled
    cookies = ctx.cookies
    current_claims_dep = ctx.current_claims_dep
    current_user_dep = ctx.current_user_dep
    refuse_impersonated = Depends(ctx.refuse_impersonated_dep)
    forward_signup_fields = ctx.forward_signup_fields
    login_responses = ctx.login_responses
    me_response_model = ctx.me_response_model
    mount_bearer = ctx.mount_bearer
    on_signup = ctx.on_signup
    recovery_code_model = ctx.recovery_code_model
    resolved_mfa_throttle = ctx.resolved_mfa_throttle
    route_docs = ctx.route_docs
    router = ctx.router
    service = ctx.service
    session_dep = ctx.session_dep
    signup_columns = ctx.signup_columns
    signup_enabled = ctx.signup_enabled
    signup_model = ctx.signup_model
    signup_responses = ctx.signup_responses
    signup_throttle = ctx.signup_throttle

    async def signup(
        payload: SignupSchema,
        request: Request,
        session: AsyncSession = session_dep,
    ) -> SignupResponseSchema:
        """Register a new account.

        The declared ``payload`` type is the base :class:`SignupSchema`,
        but the registered annotation is :paramref:`signup_schema` when
        the caller passed one — rebound below, before the route is
        mounted, because ``from __future__ import annotations`` turns
        the literal above into a string FastAPI would resolve against
        this module's globals, where a factory-local name does not
        exist.

        The fields :paramref:`signup_schema` adds on top of
        :class:`SignupSchema` that are also columns of the user model
        (minus :meth:`UserAuthService.signup_protected_fields`) are set on the row
        **before** the insert, so a ``NOT NULL`` column the product adds
        is filled from the body. Fields that are not columns reach only
        ``on_signup``.

        ``on_signup`` runs after the insert and before the commit, so
        the extra columns it writes and the row itself land in one
        transaction: a hook that raises leaves no account behind.

        With ``signup_throttle`` set, the attempt is counted against the
        client IP first and the one past the budget answers ``429``
        before the service sees the body.

        Only ``None`` from :meth:`UserAuthService.signup` mints the JWT
        pair. :class:`ActivationWithheld` — the ``refuses_email_link``
        predicate matched the new account — answers exactly like a pending
        signup whose link was emailed (``activation_required=true``,
        ``activation_url=null``), so the response does not tell a refused
        account apart. With ``AUTH_RETURN_TOKEN_IN_RESPONSE`` on, the
        normal body carries the link and this one carries ``null``, like
        ``/activation/request`` already does.

        Args:
            payload (SignupSchema): Email, password and optional name —
                or a subclass of those, when ``signup_schema`` is set.
            request (Request): The inbound request (client IP).
            session (AsyncSession): The request-scoped DB session.

        Returns:
            SignupResponseSchema: The created user, plus the activation
            token or JWT pair depending on the configured flow.

        Raises:
            SignupThrottledException: When the client's signup budget is
                spent.
        """
        if signup_throttle is not None:
            attempt = await signup_throttle.hit(f"signup:{_client_ip(request)}")
            if attempt.attempts > signup_throttle.max_attempts:
                raise SignupThrottledException(
                    message=SIGNUP_THROTTLED_MESSAGE,
                    retry_after_seconds=attempt.retry_after_seconds,
                )
        fields: dict[str, Any] = {
            key: value
            for key, value in payload.model_dump(
                exclude=set(SignupSchema.model_fields)
            ).items()
            if key in signup_columns
        }
        if fields and forward_signup_fields:
            user, activation = await service.signup(
                session,
                email=payload.email,
                password=payload.password,
                name=payload.name,
                fields=fields,
            )
        else:
            user, activation = await service.signup(
                session,
                email=payload.email,
                password=payload.password,
                name=payload.name,
            )
        if on_signup is not None:
            await on_signup(session, user, payload)
        if activation is None:
            access, refresh = await service.issue_token_pair(session, user)
            await session.commit()
            return SignupResponseSchema(
                user_id=user.id,
                activation_required=False,
                activation_url=None,
                access_token=access,
                refresh_token=refresh,
            )
        await session.commit()
        return_url = (
            activation.url
            if not isinstance(activation, ActivationWithheld)
            and service.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE
            else None
        )
        return SignupResponseSchema(
            user_id=user.id,
            activation_required=True,
            activation_url=return_url,
        )

    signup.__annotations__["payload"] = signup_model

    _mount_if(
        signup_enabled,
        router.post(
            "/signup",
            response_model=SignupResponseSchema,
            status_code=status.HTTP_201_CREATED,
            responses=signup_responses,
            summary=route_docs.summary("auth.signup"),
            description=route_docs.description("auth.signup"),
        ),
    )(signup)

    @_mount_if(
        ctx.mounts(AuthFlowEnum.ACTIVATION),
        router.post(
            "/activate/{token}",
            response_model=ActivationResponseSchema,
            summary=route_docs.summary("auth.activate"),
            description=route_docs.description("auth.activate"),
        ),
    )
    async def activate(
        token: str,
        session: AsyncSession = session_dep,
    ) -> ActivationResponseSchema:
        """Activate an account from its activation token.

        Args:
            token (str): The activation token from the emailed link.
            session (AsyncSession): The request-scoped DB session.

        Returns:
            ActivationResponseSchema: The activated user with the JWT
            pair, or an MFA challenge when the reactivated account has
            TOTP enrolled.
        """
        user = await service.activate(session, token=token)
        await require_verified_after_link(service, session, user)
        if service.is_mfa_enrolled(user):
            mfa_token = _challenge(user, (AMR_EMAIL_LINK,))
            await session.commit()
            return ActivationResponseSchema(
                user_id=user.id,
                access_token=None,
                refresh_token=None,
                mfa_required=True,
                mfa_token=mfa_token,
            )
        access, refresh = await _issue_pair(session, user, (AMR_EMAIL_LINK,))
        await session.commit()
        return ActivationResponseSchema(
            user_id=user.id,
            access_token=access,
            refresh_token=refresh,
        )

    @_mount_if(
        mount_bearer,
        router.post(
            "/login",
            response_model=LoginResponseSchema,
            responses=login_responses,
            summary=route_docs.summary("auth.login"),
            description=route_docs.description("auth.login"),
        ),
    )
    async def login(
        payload: LoginSchema,
        request: Request,
        session: AsyncSession = session_dep,
    ) -> LoginResponseSchema:
        """Authenticate and issue the JWT pair.

        Args:
            payload (LoginSchema): Email and password.
            request (Request): The inbound request (client IP).
            session (AsyncSession): The request-scoped DB session.

        Returns:
            LoginResponseSchema: The token pair, or an MFA challenge when
            the account has TOTP enrolled.
        """
        user = await _throttled_login(request, session, payload)
        if service.is_mfa_enrolled(user):
            mfa_token = service.issue_mfa_token(user)
            await session.commit()
            return LoginResponseSchema(
                user_id=user.id,
                access_token=None,
                refresh_token=None,
                mfa_required=True,
                mfa_token=mfa_token,
            )
        access, refresh = await service.issue_token_pair(session, user)
        await session.commit()
        return LoginResponseSchema(
            user_id=user.id,
            access_token=access,
            refresh_token=refresh,
        )

    @_mount_if(
        ctx.mounts(AuthFlowEnum.ACTIVATION),
        router.post(
            "/activation/request",
            response_model=ActivationResendResponseSchema,
            status_code=status.HTTP_202_ACCEPTED,
            summary=route_docs.summary("auth.activation_request"),
            description=route_docs.description("auth.activation_request"),
        ),
    )
    async def activation_request(
        payload: ActivationRequestSchema,
        session: AsyncSession = session_dep,
    ) -> ActivationResendResponseSchema:
        token = await service.request_activation(session, email=payload.email)
        await session.commit()
        message = "If the email matches a pending account, a link was sent."
        if token is None:
            return ActivationResendResponseSchema(message=message, activation_url=None)
        return ActivationResendResponseSchema(message=message, activation_url=token.url)

    @_mount_if(
        ctx.mounts(AuthFlowEnum.PASSWORD_RESET),
        router.post(
            "/password-reset/request",
            response_model=PasswordResetResponseSchema,
            status_code=status.HTTP_202_ACCEPTED,
            summary=route_docs.summary("auth.password_reset_request"),
            description=route_docs.description("auth.password_reset_request"),
        ),
    )
    async def password_reset_request(
        payload: PasswordResetRequestSchema,
        session: AsyncSession = session_dep,
    ) -> PasswordResetResponseSchema:
        token = await service.request_password_reset(session, email=payload.email)
        await session.commit()
        message = "If the email matches an account, a reset link was sent."
        if token is None:
            return PasswordResetResponseSchema(message=message, reset_url=None)
        return PasswordResetResponseSchema(message=message, reset_url=token.url)

    @_mount_if(
        ctx.mounts(AuthFlowEnum.PASSWORD_RESET),
        router.post(
            "/password-reset/confirm",
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.password_reset_confirm"),
            description=route_docs.description("auth.password_reset_confirm"),
        ),
    )
    async def password_reset_confirm(
        payload: PasswordResetConfirmSchema,
        session: AsyncSession = session_dep,
    ) -> LoginResponseSchema:
        user = await service.confirm_password_reset(
            session,
            token=payload.token,
            new_password=payload.new_password,
        )
        await require_verified_after_link(service, session, user)
        if service.is_mfa_enrolled(user):
            mfa_token = _challenge(user, (AMR_EMAIL_LINK,))
            await session.commit()
            return LoginResponseSchema(
                user_id=user.id,
                access_token=None,
                refresh_token=None,
                mfa_required=True,
                mfa_token=mfa_token,
            )
        access, refresh = await _issue_pair(session, user, (AMR_EMAIL_LINK,))
        await session.commit()
        return LoginResponseSchema(
            user_id=user.id,
            access_token=access,
            refresh_token=refresh,
        )

    @router.get(
        "/me",
        responses=authenticated_responses,
        response_model=me_response_model or AuthUserSchema,
        summary=route_docs.summary("auth.me"),
        description=route_docs.description("auth.me"),
    )
    async def me(
        user: BaseUserModel = Depends(current_user_dep),
    ) -> BaseUserModel:
        """Return the account owning the request's bearer token.

        Args:
            user (BaseUserModel): Resolved from the token by the shared
                authenticated-user dependency.

        Returns:
            BaseUserModel: The account, serialized through
            ``me_response_model`` (defaults to
            :class:`~tempest_fastapi_sdk.auth.schemas.AuthUserSchema`).
        """
        return user

    @_mount_if(
        ctx.mounts(AuthFlowEnum.PASSWORD_CHANGE),
        router.post(
            "/password-change",
            dependencies=[refuse_impersonated],
            responses=authenticated_responses,
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.password_change"),
            description=route_docs.description("auth.password_change"),
        ),
    )
    async def password_change(
        payload: PasswordChangeSchema,
        request: Request,
        response: Response,
        session: AsyncSession = session_dep,
        user: BaseUserModel = Depends(current_user_dep),
        claims: dict[str, Any] = Depends(current_claims_dep),
    ) -> LoginResponseSchema:
        """Change the caller's password and hand back what ``/login`` would.

        :meth:`~tempest_fastapi_sdk.auth.UserAuthService.change_password` revokes
        every session of the user, the caller's own refresh token included,
        so the route answers with the session the same proofs would open at
        ``/login`` — never a fuller one:

        * **Account without MFA** — a new pair, issued after the revocation
          so its refresh token is the only one left. It repeats the ``amr``
          of the access token that authenticated the request minus any
          second-factor method (:data:`~tempest_fastapi_sdk.utils.MFA_AMR_METHODS`),
          or :data:`~tempest_fastapi_sdk.utils.PASSWORD_AMR` when nothing is left.
        * **Account with MFA, no ``code``** — the password is changed and
          the sessions revoked, then the response is the ``/login`` challenge
          (``mfa_required=true`` plus an ``mfa_token`` for
          ``/auth/mfa/verify``); no pair is issued.
        * **Account with MFA and a ``code``** — the password and the factor
          are checked first (:meth:`UserAuthService.reauthenticate`, which
          spends the TOTP step or the recovery code under the ``mfa_throttle``
          budget); a wrong code answers ``401`` and changes nothing. Then
          the password changes and a pair stamped
          :data:`~tempest_fastapi_sdk.utils.MFA_AMR` is issued.

        The ``amr`` of the current access token never carries a second
        factor into the new pair: only a code proved in this request does.

        Args:
            payload (PasswordChangeSchema): Current and new password, and
                the optional second-factor ``code``.
            request (Request): Tells a bearer caller from a cookie one.
            response (Response): Receives the cookies in cookie mode.
            session (AsyncSession): The request-scoped DB session.
            user (BaseUserModel): The authenticated caller.
            claims (dict[str, Any]): The claims of the caller's access
                token, read for its ``amr``.

        Returns:
            LoginResponseSchema: The MFA challenge, the new pair in the body
            for a bearer caller, or ``user_id`` only (tokens in cookies) for
            a caller that authenticated with the access cookie.
        """
        if service.is_mfa_enrolled(user) and payload.code is None:
            user = await service.change_password(
                session,
                user=user,
                current_password=payload.current_password,
                new_password=payload.new_password,
            )
            mfa_token = service.issue_mfa_token(user)
            await session.commit()
            return LoginResponseSchema(
                user_id=user.id,
                access_token=None,
                refresh_token=None,
                mfa_required=True,
                mfa_token=mfa_token,
            )
        amr: tuple[str, ...]
        if service.is_mfa_enrolled(user):
            user = await service.reauthenticate(
                session,
                user=user,
                current_password=payload.current_password,
                code=payload.code,
                recovery_code_model=recovery_code_model,
                throttle=resolved_mfa_throttle,
            )
            amr = MFA_AMR
        else:
            kept = tuple(
                method
                for method in token_amr(claims) or ()
                if method not in MFA_AMR_METHODS
            )
            amr = kept or PASSWORD_AMR
        user = await service.change_password(
            session,
            user=user,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
        access, refresh = await _issue_pair(session, user, amr)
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

    @_mount_if(
        ctx.mounts(AuthFlowEnum.EMAIL_CHANGE),
        router.post(
            "/email-change/request",
            dependencies=[refuse_impersonated],
            responses=authenticated_responses,
            response_model=EmailChangeResponseSchema,
            status_code=status.HTTP_202_ACCEPTED,
            summary=route_docs.summary("auth.email_change_request"),
            description=route_docs.description("auth.email_change_request"),
        ),
    )
    async def email_change_request(
        payload: EmailChangeRequestSchema,
        session: AsyncSession = session_dep,
        user: BaseUserModel = Depends(current_user_dep),
    ) -> EmailChangeResponseSchema:
        token = await service.request_email_change(
            session,
            user=user,
            current_password=payload.current_password,
            new_email=payload.new_email,
        )
        await session.commit()
        message = "Check your new inbox to confirm the change."
        if token is None:
            return EmailChangeResponseSchema(message=message, confirm_url=None)
        return EmailChangeResponseSchema(message=message, confirm_url=token.url)

    @_mount_if(
        ctx.mounts(AuthFlowEnum.EMAIL_CHANGE),
        router.post(
            "/email-change/confirm",
            response_model=EmailChangeResponseSchema,
            summary=route_docs.summary("auth.email_change_confirm"),
            description=route_docs.description("auth.email_change_confirm"),
        ),
    )
    async def email_change_confirm(
        payload: EmailChangeConfirmSchema,
        session: AsyncSession = session_dep,
    ) -> EmailChangeResponseSchema:
        await service.confirm_email_change(session, token=payload.token)
        await session.commit()
        return EmailChangeResponseSchema(
            message="Your email was changed.",
            confirm_url=None,
        )

    @_mount_if(
        ctx.mounts(AuthFlowEnum.EMAIL_VERIFY),
        router.post(
            "/email-verify/request",
            responses=authenticated_responses,
            response_model=EmailChangeResponseSchema,
            status_code=status.HTTP_202_ACCEPTED,
            summary=route_docs.summary("auth.email_verify_request"),
            description=route_docs.description("auth.email_verify_request"),
        ),
    )
    async def email_verify_request(
        session: AsyncSession = session_dep,
        user: BaseUserModel = Depends(current_user_dep),
    ) -> EmailChangeResponseSchema:
        token = await service.request_email_verification(session, user=user)
        await session.commit()
        message = "Check your inbox to verify your email."
        if token is None:
            return EmailChangeResponseSchema(message=message, confirm_url=None)
        return EmailChangeResponseSchema(message=message, confirm_url=token.url)

    @_mount_if(
        ctx.mounts(AuthFlowEnum.EMAIL_VERIFY),
        router.post(
            "/email-verify/confirm",
            response_model=EmailChangeResponseSchema,
            summary=route_docs.summary("auth.email_verify_confirm"),
            description=route_docs.description("auth.email_verify_confirm"),
        ),
    )
    async def email_verify_confirm(
        payload: EmailChangeConfirmSchema,
        session: AsyncSession = session_dep,
    ) -> EmailChangeResponseSchema:
        await service.confirm_email_verification(session, token=payload.token)
        await session.commit()
        return EmailChangeResponseSchema(
            message="Your email was verified.",
            confirm_url=None,
        )
