"""Social login (OAuth2 / OIDC) routes of ``make_auth_router``.

Split out of ``auth/router.py`` (#1064).
"""

from __future__ import annotations

import base64
import hashlib
from typing import TYPE_CHECKING

from fastapi import Depends, Request, Response, status
from fastapi.responses import RedirectResponse

from tempest_fastapi_sdk.api.cookies import clear_cookie, set_cookie
from tempest_fastapi_sdk.api.dependencies._refuse_head import NO_HEAD
from tempest_fastapi_sdk.api.oauth import (
    OAuthAudienceVerifier,
    OAuthClient,
    OAuthTokens,
    generate_oauth_state,
)
from tempest_fastapi_sdk.auth._router_context import AuthRouterContext
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum
from tempest_fastapi_sdk.auth.schemas import (
    LoginResponseSchema,
    OAuthAccountSchema,
    OAuthTokenLoginSchema,
    OAuthUnlinkSchema,
)
from tempest_fastapi_sdk.auth.token_delivery import (
    apply_auth_cookies,
)
from tempest_fastapi_sdk.exceptions import (
    OAuthAudienceUnverifiableException,
    OAuthCodeMissingException,
    OAuthProviderDeniedException,
    OAuthProviderNotConfiguredException,
    OAuthStateMismatchException,
)
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal
from tempest_fastapi_sdk.utils.token_types import (
    AMR_EXTERNAL,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.db.user_model import BaseUserModel


def _state_for(nonce: str) -> str:
    """Derive the ``state`` sent to the provider from the cookie nonce.

    The state cookie keeps ``nonce``, which never appears in a URL; the
    authorize URL and therefore the callback URL carry only its SHA-256
    digest. A reader of any log that kept the callback URL learns the
    digest, which cannot be turned back into the cookie value, so a refused
    callback cannot be replayed from another browser.

    Args:
        nonce (str): The random value stored in the state cookie.

    Returns:
        str: The URL-safe, unpadded base64 of ``sha256(nonce)``.
    """
    digest = hashlib.sha256(nonce.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def install_oauth_routes(ctx: AuthRouterContext) -> None:
    """Register the social login (OAuth2 / OIDC) routes.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`
    calls the installers in the order the routes had inside it before #1064.

    Args:
        ctx (AuthRouterContext): The state built by
            :func:`~tempest_fastapi_sdk.auth.router.make_auth_router`.
    """
    _challenge = ctx.challenge
    _issue_pair = ctx.issue_pair
    _page_locale = ctx.page_locale
    auth_settings = ctx.auth_settings
    authenticated_responses = ctx.authenticated_responses
    cookie_enabled = ctx.cookie_enabled
    cookies = ctx.cookies
    current_user_dep = ctx.current_user_dep
    refuse_impersonated = Depends(ctx.refuse_impersonated_dep)
    mount_bearer = ctx.mount_bearer
    oauth_clients = ctx.oauth_clients
    prefix = ctx.prefix
    route_docs = ctx.route_docs
    router = ctx.router
    service = ctx.service
    session_dep = ctx.session_dep

    if auth_settings.AUTH_OAUTH_ENABLED and ctx.mounts(AuthFlowEnum.OAUTH):
        if not oauth_clients:
            raise RuntimeError(
                "AUTH_OAUTH_ENABLED=True requires at least one configured "
                "client passed to make_auth_router(oauth_clients={...}), "
                "keyed by the provider name the URLs will use."
            )
        if service.oauth_account_model is None:
            raise RuntimeError(
                "AUTH_OAUTH_ENABLED=True requires a concrete "
                "oauth_account_model (subclass of BaseUserOAuthAccountModel) "
                "passed to UserAuthService(oauth_account_model=...)."
            )
        if not hasattr(service.user_model, "name"):
            raise RuntimeError(
                "AUTH_OAUTH_ENABLED=True requires a user model carrying a "
                "'name' column: the callback creates accounts and must store "
                "the display name the provider reports. Mix in NameMixin "
                "(`class UserModel(NameMixin, BaseUserModel)`) and migrate."
            )
        clients: dict[str, OAuthClient] = dict(oauth_clients)
        state_cookie = auth_settings.AUTH_OAUTH_STATE_COOKIE_NAME
        state_ttl = auth_settings.AUTH_OAUTH_STATE_TTL_SECONDS

        def _client_for(provider: str) -> OAuthClient:
            """Resolve ``provider`` against the registered clients.

            Args:
                provider (str): The ``{provider}`` path segment.

            Returns:
                OAuthClient: The registered client.

            Raises:
                OAuthProviderNotConfiguredException: When nothing is
                    registered under that key. A 404 rather than a 400:
                    the provider is part of the path, so an unknown one
                    is an unknown route.
            """
            client = clients.get(provider)
            if client is None:
                raise OAuthProviderNotConfiguredException(
                    details={"provider": provider, "known": sorted(clients)},
                )
            return client

        @router.get(
            "/oauth/{provider}/login",
            status_code=status.HTTP_302_FOUND,
            response_class=RedirectResponse,
            summary=route_docs.summary("auth.oauth_login"),
            description=route_docs.description("auth.oauth_login"),
        )
        async def oauth_login(provider: str) -> RedirectResponse:
            """Redirect the browser to the provider's consent screen.

            Args:
                provider (str): Key of the registered client.

            Returns:
                RedirectResponse: A 302 to the authorize URL, carrying
                the state cookie.
            """
            client = _client_for(provider)
            nonce = generate_oauth_state()
            redirect = RedirectResponse(
                client.build_authorize_url(state=_state_for(nonce)),
                status_code=status.HTTP_302_FOUND,
            )
            set_cookie(
                redirect,
                state_cookie,
                f"{provider}:{nonce}",
                max_age=state_ttl,
                path=prefix,
                domain=cookies.domain,
                http_only=True,
                secure=cookies.secure,
                samesite="lax",
            )
            return redirect

        @router.get(
            "/oauth/{provider}/callback",
            dependencies=NO_HEAD,
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.oauth_callback"),
            description=route_docs.description("auth.oauth_callback"),
        )
        async def oauth_callback(
            provider: str,
            request: Request,
            response: Response,
            code: str | None = None,
            state: str | None = None,
            error: str | None = None,
            session: AsyncSession = session_dep,
        ) -> LoginResponseSchema:
            """Complete the OAuth dance and log the user in.

            Args:
                provider (str): Key of the registered client.
                request (Request): The inbound request, read for the
                    state cookie and the locale signals.
                response (Response): The outgoing response, used to
                    clear the state cookie and — in cookie delivery —
                    to set the session pair.
                code (str | None): Authorization code from the
                    provider.
                state (str | None): CSRF state echoed by the provider.
                error (str | None): Error key the provider sends
                    instead of a code when the user declines.
                session (AsyncSession): The request-scoped DB session.

            Returns:
                LoginResponseSchema: The authenticated user and, unless
                delivery is cookie-only, the JWT pair.

            Raises:
                OAuthProviderDeniedException: When the provider
                    reported an ``error`` instead of a code.
                OAuthStateMismatchException: When the ``state`` does not
                    match the cookie the redirect wrote.
                OAuthCodeMissingException: When the callback carries
                    neither a code nor an error.
            """
            client = _client_for(provider)
            clear_cookie(
                response,
                state_cookie,
                path=prefix,
                domain=cookies.domain,
                http_only=True,
                secure=cookies.secure,
                samesite="lax",
            )
            if error:
                raise OAuthProviderDeniedException(
                    details={"provider": provider, "error": error},
                )
            presented = request.cookies.get(state_cookie) or ""
            bound_to, _, nonce = presented.rpartition(":")
            if (
                not state
                or not nonce
                or bound_to != provider
                or not constant_time_equal(_state_for(nonce), state)
            ):
                raise OAuthStateMismatchException(
                    details={"provider": provider},
                )
            if not code:
                raise OAuthCodeMissingException(
                    details={"provider": provider},
                )
            tokens = await client.exchange_code(code)
            profile = await client.fetch_user(tokens)
            user = await service.authenticate_oauth(
                session,
                profile,
                locale=_page_locale(request),
            )
            if service.is_mfa_enrolled(user):
                mfa_token = _challenge(user, (AMR_EXTERNAL,))
                await session.commit()
                return LoginResponseSchema(
                    user_id=user.id,
                    mfa_required=True,
                    mfa_token=mfa_token,
                )
            access, refresh = await _issue_pair(session, user, (AMR_EXTERNAL,))
            await session.commit()
            if cookie_enabled:
                apply_auth_cookies(
                    response,
                    access_token=access,
                    refresh_token=refresh,
                    config=cookies,
                )
            if not mount_bearer:
                return LoginResponseSchema(user_id=user.id)
            return LoginResponseSchema(
                user_id=user.id,
                access_token=access,
                refresh_token=refresh,
            )

        @router.post(
            "/oauth/{provider}/token",
            response_model=LoginResponseSchema,
            summary=route_docs.summary("auth.oauth_token"),
            description=route_docs.description("auth.oauth_token"),
        )
        async def oauth_token(
            provider: str,
            payload: OAuthTokenLoginSchema,
            request: Request,
            response: Response,
            session: AsyncSession = session_dep,
        ) -> LoginResponseSchema:
            """Log in from a provider token the client already holds.

            Args:
                provider (str): Key of the registered client.
                payload (OAuthTokenLoginSchema): The provider's access
                    token, as the device SDK returned it.
                request (Request): Used only to negotiate the locale
                    that names an account the provider left unnamed.
                response (Response): Carries the session cookies when
                    the cookie delivery is enabled.
                session (AsyncSession): The request-scoped DB session.

            Returns:
                LoginResponseSchema: The session — the JWT pair in
                bearer mode, the user id alone in cookie-only mode.

            Raises:
                OAuthAudienceUnverifiableException: When the registered
                    client cannot check which application the token was
                    issued to. Refusing is the safe answer: accepting
                    would let a token minted for any other app log in.
                OAuthTokenAudienceMismatchException: When the token
                    belongs to a different application.
                OAuthTokenRejectedException: When the provider refuses
                    the token.
            """
            client = _client_for(provider)
            if not isinstance(client, OAuthAudienceVerifier):
                raise OAuthAudienceUnverifiableException(
                    details={"provider": provider},
                )
            tokens = OAuthTokens(
                access_token=payload.access_token,
                token_type=payload.token_type,
            )
            await client.verify_token_audience(tokens)
            profile = await client.fetch_user(tokens)
            user = await service.authenticate_oauth(
                session,
                profile,
                locale=_page_locale(request),
            )
            if service.is_mfa_enrolled(user):
                mfa_token = _challenge(user, (AMR_EXTERNAL,))
                await session.commit()
                return LoginResponseSchema(
                    user_id=user.id,
                    mfa_required=True,
                    mfa_token=mfa_token,
                )
            access, refresh = await _issue_pair(session, user, (AMR_EXTERNAL,))
            await session.commit()
            if cookie_enabled:
                apply_auth_cookies(
                    response,
                    access_token=access,
                    refresh_token=refresh,
                    config=cookies,
                )
            if not mount_bearer:
                return LoginResponseSchema(user_id=user.id)
            return LoginResponseSchema(
                user_id=user.id,
                access_token=access,
                refresh_token=refresh,
            )

        @router.get(
            "/oauth/accounts",
            responses=authenticated_responses,
            response_model=list[OAuthAccountSchema],
            summary=route_docs.summary("auth.oauth_list_accounts"),
            description=route_docs.description("auth.oauth_list_accounts"),
        )
        async def oauth_list_accounts(
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> list[OAuthAccountSchema]:
            """Return the caller's linked identities.

            Args:
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.

            Returns:
                list[OAuthAccountSchema]: The links, possibly empty.
            """
            records = await service.list_oauth_accounts(session, user)
            return [OAuthAccountSchema.model_validate(record) for record in records]

        @router.post(
            "/oauth/accounts/unlink",
            dependencies=[refuse_impersonated],
            responses=authenticated_responses,
            status_code=status.HTTP_204_NO_CONTENT,
            summary=route_docs.summary("auth.oauth_unlink_account"),
            description=route_docs.description("auth.oauth_unlink_account"),
        )
        async def oauth_unlink_account(
            payload: OAuthUnlinkSchema,
            session: AsyncSession = session_dep,
            user: BaseUserModel = Depends(current_user_dep),
        ) -> None:
            """Detach one provider from the caller's account.

            Args:
                payload (OAuthUnlinkSchema): The provider to detach.
                session (AsyncSession): The request-scoped DB session.
                user (BaseUserModel): The authenticated caller.
            """
            await service.unlink_oauth_account(
                session,
                user,
                provider=payload.provider,
            )
            await session.commit()
