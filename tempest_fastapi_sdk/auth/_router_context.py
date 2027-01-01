"""State ``make_auth_router`` shares with its route modules.

Split out of ``auth/router.py`` (#1064): the factory resolves its
arguments and settings once, packs them here, and each ``_routes_*``
module registers its group of routes from this object, in the order the
routes had inside the factory.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse

from tempest_fastapi_sdk.auth._login_flow import throttled_login
from tempest_fastapi_sdk.auth._router_support import (
    LOGIN_THROTTLED_MESSAGE,
    SignupHook,
)
from tempest_fastapi_sdk.auth.exceptions import ImpersonatedSessionForbiddenException
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum
from tempest_fastapi_sdk.auth.locale import LOCALE_QUERY_PARAM, resolve_locale
from tempest_fastapi_sdk.auth.page_renderer import render_auth_page
from tempest_fastapi_sdk.utils.client_ip import get_client_ip
from tempest_fastapi_sdk.utils.token_types import token_actor

if TYPE_CHECKING:
    from fastapi import APIRouter
    from pydantic import BaseModel
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.api.oauth import OAuthClient
    from tempest_fastapi_sdk.api.route_docs import RouteDocs
    from tempest_fastapi_sdk.auth.schemas import LoginSchema, SignupSchema
    from tempest_fastapi_sdk.auth.service import UserAuthService
    from tempest_fastapi_sdk.auth.token_delivery import AuthCookieConfig
    from tempest_fastapi_sdk.auth.webauthn import WebAuthnService
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.db.user_recovery_code_model import (
        BaseUserRecoveryCodeModel,
    )
    from tempest_fastapi_sdk.settings.mixins import AuthSettings
    from tempest_fastapi_sdk.utils.throttle import AttemptThrottle


def make_impersonation_guard(
    claims_dep: Callable[..., Coroutine[Any, Any, dict[str, Any] | None]],
) -> Callable[..., Awaitable[None]]:
    """Build the dependency that refuses an impersonated session.

    An admin impersonation token carries ``act`` (RFC 8693) and is
    otherwise an ordinary access token, so every route behind
    ``current_user_dep`` accepted it. The routes that add, replace or
    remove a way into the account list this dependency, so an operator
    cannot install a factor of their own on the account or trade the
    short, attributable token for a refreshable pair without ``act``.

    Args:
        claims_dep (Callable[..., Coroutine[Any, Any, dict[str, Any] | None]]):
            The dependency resolving the request's access token to its
            verified claims.

    Returns:
        Callable[..., Awaitable[None]]: The dependency, for
        ``dependencies=[Depends(...)]``.
    """

    async def refuse_impersonated_session(
        claims: dict[str, Any] | None = Depends(claims_dep),
    ) -> None:
        """Raise when the access token was signed for an impersonation.

        Args:
            claims (dict[str, Any] | None): The verified claims of the
                request's access token.

        Raises:
            ImpersonatedSessionForbiddenException: When the token carries
                an ``act`` claim.
        """
        if claims is not None and token_actor(claims) is not None:
            raise ImpersonatedSessionForbiddenException()

    return refuse_impersonated_session


@dataclass(frozen=True, slots=True)
class AuthRouterContext:
    """What every route group of :func:`make_auth_router` reads.

    Each helper that used to be a closure of ``make_auth_router`` is a
    method here; the route installers bind the ones they use to the
    names the closures had (``_issue_pair``, ``_mount_if``, ...), so the
    route bodies read as they did inside the factory.

    Attributes:
        service (UserAuthService): The auth service behind every route.
        router (APIRouter): The router the routes are registered on.
        route_docs (RouteDocs): OpenAPI text in the chosen locale.
        session_dep (Any): ``Depends(...)`` on the request-scoped session.
        auth_settings (AuthSettings): ``service.auth_settings``.
        prefix (str): The router prefix.
        template_dir (str | None): Override directory of the HTML pages.
        recovery_code_model (type[BaseUserRecoveryCodeModel] | None): The
            recovery-code table of the MFA flow.
        me_response_model (type[BaseModel] | None): Response model of
            ``GET /me``.
        on_signup (SignupHook | None): Post-create signup hook.
        signup_throttle (AttemptThrottle | None): Per-IP signup budget.
        signup_model (type[SignupSchema]): Body model of ``/signup``.
        signup_columns (frozenset[str]): User columns signup may set.
        signup_enabled (bool): Whether ``/signup`` is mounted.
        signup_responses (dict[int | str, dict[str, Any]]): Extra
            ``responses=`` of ``/signup``.
        forward_signup_fields (bool): Whether ``service.signup`` takes
            ``fields``.
        forward_amr (bool): Whether ``service.issue_token_pair`` takes
            ``amr``.
        forward_mfa_amr (bool): Whether ``service.issue_mfa_token`` takes
            ``amr``.
        forward_recovery_throttles (bool): Whether
            ``service.request_email_recovery`` takes the throttles.
        forward_confirm_throttle (bool): Whether ``service.mfa_confirm``
            takes ``throttle``.
        forward_disable_throttle (bool): Whether ``service.mfa_disable``
            takes ``throttle``.
        resolved_mfa_throttle (AttemptThrottle): The MFA attempt budget.
        resolved_login_throttle (AttemptThrottle | None): The per-account
            login budget, ``None`` when disabled.
        login_ip_throttle (AttemptThrottle | None): The per-IP login budget.
        trusted_ip_header (str | None): Header naming the client IP.
        login_responses (dict[int | str, dict[str, Any]]): Extra
            ``responses=`` of the login routes.
        mount_bearer (bool): Whether the bearer routes are mounted.
        cookie_enabled (bool): Whether the cookie routes are mounted.
        cookie_suffix (str): Path suffix of the cookie routes.
        cookies (AuthCookieConfig): Cookie names and attributes.
        backend_links (bool): ``AUTH_BACKEND_LINKS``.
        login_url (str | None): ``AUTH_LOGIN_URL``.
        min_length (int): ``AUTH_PASSWORD_MIN_LENGTH``.
        default_locale (str): ``AUTH_DEFAULT_LOCALE``.
        authenticated_responses (dict[int | str, dict[str, Any]]):
            ``responses=`` of every route behind ``current_user_dep``.
        current_user_dep (Callable[..., Awaitable[Any]]): The
            dependency resolving the bearer to a user.
        current_claims_dep (Callable[..., Coroutine[Any, Any, dict[str, Any] | None]]):
            The dependency resolving the bearer to its claims.
        refuse_impersonated_dep (Callable[..., Awaitable[None]]):
            The dependency the routes that change sign-in factors list, so
            an impersonated session is refused with ``403``
            (:func:`make_impersonation_guard`).
        webauthn (WebAuthnService | None): The passkey service.
        oauth_clients (Mapping[str, OAuthClient] | None): Social login
            clients by provider name.
        excluded_flows (frozenset[AuthFlowEnum]): Flows the service left
            out with ``make_auth_router(exclude=...)``.
    """

    service: UserAuthService
    router: APIRouter
    route_docs: RouteDocs
    session_dep: Any
    auth_settings: AuthSettings
    prefix: str
    template_dir: str | None
    recovery_code_model: type[BaseUserRecoveryCodeModel] | None
    me_response_model: type[BaseModel] | None
    on_signup: SignupHook | None
    signup_throttle: AttemptThrottle | None
    signup_model: type[SignupSchema]
    signup_columns: frozenset[str]
    signup_enabled: bool
    signup_responses: dict[int | str, dict[str, Any]]
    forward_signup_fields: bool
    forward_amr: bool
    forward_mfa_amr: bool
    forward_recovery_throttles: bool
    forward_confirm_throttle: bool
    forward_disable_throttle: bool
    resolved_mfa_throttle: AttemptThrottle
    resolved_login_throttle: AttemptThrottle | None
    login_ip_throttle: AttemptThrottle | None
    trusted_ip_header: str | None
    login_responses: dict[int | str, dict[str, Any]]
    mount_bearer: bool
    cookie_enabled: bool
    cookie_suffix: str
    cookies: AuthCookieConfig
    backend_links: bool
    login_url: str | None
    min_length: int
    default_locale: str
    authenticated_responses: dict[int | str, dict[str, Any]]
    current_user_dep: Callable[..., Awaitable[Any]]
    current_claims_dep: Callable[..., Coroutine[Any, Any, dict[str, Any] | None]]
    refuse_impersonated_dep: Callable[..., Awaitable[None]]
    webauthn: WebAuthnService | None
    oauth_clients: Mapping[str, OAuthClient] | None
    excluded_flows: frozenset[AuthFlowEnum]

    def mounts(self, flow: AuthFlowEnum) -> bool:
        """Tell whether the routes of ``flow`` are registered.

        Args:
            flow (AuthFlowEnum): The flow the route belongs to.

        Returns:
            bool: ``False`` when the service excluded the flow.
        """
        return flow not in self.excluded_flows

    def client_ip(self, request: Request) -> str:
        """Resolve the client IP the IP-keyed throttles count against.

        Args:
            request (Request): The inbound request.

        Returns:
            str: The address from ``trusted_ip_header``, or the peer.
        """
        return get_client_ip(request, trusted_header=self.trusted_ip_header)

    async def throttled_login(
        self,
        request: Request,
        session: AsyncSession,
        payload: LoginSchema,
    ) -> BaseUserModel:
        """Run :meth:`UserAuthService.login` behind the login throttles.

        The rule lives in :func:`~tempest_fastapi_sdk.auth._login_flow.throttled_login`,
        shared with ``make_auth_pages_router`` so the HTML login is not a
        way around this route's budgets.

        Args:
            request (Request): The inbound request (client IP).
            session (AsyncSession): The request-scoped DB session.
            payload (LoginSchema): Email and password.

        Returns:
            BaseUserModel: The authenticated user.
        """
        return await throttled_login(
            self.service,
            session,
            email=payload.email,
            password=payload.password,
            client_ip=self.client_ip(request),
            login_throttle=self.resolved_login_throttle,
            login_ip_throttle=self.login_ip_throttle,
            throttled_message=LOGIN_THROTTLED_MESSAGE,
        )

    def page_locale(self, request: Request, user: object | None = None) -> str:
        """Pick the HTML-page locale, in the same order the emails use.

        The ``?lang=`` the emailed link carried, then the stored user
        preference, then ``Accept-Language``, then
        ``AUTH_DEFAULT_LOCALE``. Every token page calls this twice: once
        before the token is consumed (the error page has no user to
        read), then again with the row in hand, so a user whose
        ``locale`` says otherwise is not answered in the browser's
        language.

        Args:
            request (Request): The incoming HTTP request.
            user (object | None): The row the token resolved to, when the
                caller already has it. Only its ``locale`` is read.

        Returns:
            str: A canonical supported locale.
        """
        return resolve_locale(
            user=user,
            query_locale=request.query_params.get(LOCALE_QUERY_PARAM),
            accept_language=request.headers.get("accept-language"),
            default=self.default_locale,
        )

    def render_error(
        self,
        template: str,
        reason: str,
        locale: str,
        status_code: int = 400,
    ) -> HTMLResponse:
        """Render one of the backend-links error pages.

        Args:
            template (str): The error template to render.
            reason (str): The message the page shows.
            locale (str): The page language.
            status_code (int): The HTTP status; ``400`` for a bad link,
                ``403`` for an account that refuses emailed links.

        Returns:
            HTMLResponse: The rendered page.
        """
        html = render_auth_page(
            template,
            {"reason": reason, "login_url": self.login_url},
            template_dir=self.template_dir,
            locale=locale,
        )
        return HTMLResponse(content=html, status_code=status_code)

    async def issue_pair(
        self,
        session: AsyncSession,
        user: BaseUserModel,
        amr: tuple[str, ...],
    ) -> tuple[str, str]:
        """Issue a token pair stamped with ``amr``, when the service takes it.

        Args:
            session (AsyncSession): The request-scoped DB session.
            user (BaseUserModel): The authenticated user.
            amr (tuple[str, ...]): RFC 8176 methods the session proved.

        Returns:
            tuple[str, str]: ``(access_token, refresh_token)``. Without
            ``amr`` support in an ``issue_token_pair`` override, the pair
            carries the override's own default, which never claims MFA.

        Raises:
            ForbiddenException: When ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` is
                on and the address was never proven.
        """
        self.service.require_verified_login(user)
        if self.forward_amr:
            return await self.service.issue_token_pair(session, user, amr=amr)
        return await self.service.issue_token_pair(session, user)

    def challenge(self, user: BaseUserModel, amr: tuple[str, ...]) -> str:
        """Mint the ``mfa_token`` of step one, stamped with ``amr``.

        Args:
            user (BaseUserModel): The account that passed step one.
            amr (tuple[str, ...]): RFC 8176 methods step one proved; they
                lead the ``amr`` of the pair ``/mfa/verify`` issues.

        Returns:
            str: The short-lived ``mfa_token``. Without ``amr`` support in
            an ``issue_mfa_token`` override, the token carries none and the
            verified session falls back to ``["pwd", "otp"]``.
        """
        if self.forward_mfa_amr:
            return self.service.issue_mfa_token(user, amr=amr)
        return self.service.issue_mfa_token(user)

    @staticmethod
    def mount_if[RouteT: Callable[..., object]](
        condition: bool,
        decorator: Callable[[RouteT], RouteT],
    ) -> Callable[[RouteT], RouteT]:
        """Apply ``decorator`` only when ``condition`` holds.

        Lets a route be defined unconditionally but registered on the
        router only in the relevant delivery mode, without reindenting
        the handler into an ``if`` block.

        Args:
            condition (bool): Whether to register the route.
            decorator (Callable[[RouteT], RouteT]): The ``router.post(...)``
                decorator.

        Returns:
            Callable[[RouteT], RouteT]: ``decorator`` when ``condition`` is
            truthy, otherwise an identity decorator that skips registration.
        """
        if condition:
            return decorator
        return lambda func: func
