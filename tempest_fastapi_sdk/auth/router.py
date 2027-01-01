"""``make_auth_router`` — FastAPI router for the bundled auth flow.

Wraps the canonical signup-with-email endpoints every project
ends up implementing the same way. The router exposes two
flavors:

**Default (SPA mode)** — five JSON endpoints designed to be
consumed by a frontend that owns the activation / reset UI:

* ``POST /auth/signup`` — create user + maybe send activation
* ``POST /auth/activate/{token}`` — consume activation + log in
* ``POST /auth/login`` — email + password → JWT pair
* ``GET /auth/me`` — the account behind the bearer token
* ``POST /auth/refresh`` — exchange a refresh token for a new pair
* ``POST /auth/logout`` — revoke a refresh token *(mounted only
  when a ``refresh_token_model`` is wired — DB-backed mode)*
* ``POST /auth/password-reset/request`` — issue reset token
* ``POST /auth/password-reset/confirm`` — consume reset token

**Backend-only mode** — enabled by setting
``AuthSettings.AUTH_BACKEND_LINKS=True``. On top of the JSON
endpoints above, the router mounts three HTML endpoints that
render activation success / error pages and a password-reset
form directly from the backend, so the project doesn't need a
SPA route to process tokens:

* ``GET /auth/activate/{token}`` — activate + render an HTML
  success page (or an HTML error page on bad / expired
  tokens)
* ``GET /auth/password-reset/{token}`` — peek the token +
  render the reset form
* ``POST /auth/password-reset/{token}`` *(form-encoded)* —
  process the form + render a success / error HTML page

The router is generic over the service so the consuming
application keeps full control over the underlying user /
token models and the email rendering pipeline.

:func:`make_auth_router` resolves its arguments into an
``AuthRouterContext`` (``auth/_router_context.py``) and registers each
group of routes from its own module (``auth/_routes_*.py``), in the order
the routes had inside the factory before #1064.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Collection, Mapping
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, status
from pydantic import BaseModel

from tempest_fastapi_sdk.api.dependencies import (
    make_bearer_token_dependency,
    make_jwt_user_dependency,
)
from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.error_docs import error_responses
from tempest_fastapi_sdk.api.oauth import (
    OAuthClient,
)
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.auth._router_context import (
    AuthRouterContext,
    make_impersonation_guard,
)
from tempest_fastapi_sdk.auth._router_support import (
    LOGIN_THROTTLE_MAX_ATTEMPTS as LOGIN_THROTTLE_MAX_ATTEMPTS,
)
from tempest_fastapi_sdk.auth._router_support import (
    LOGIN_THROTTLE_WINDOW_SECONDS as LOGIN_THROTTLE_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.auth._router_support import (
    LOGIN_THROTTLED_MESSAGE as LOGIN_THROTTLED_MESSAGE,
)
from tempest_fastapi_sdk.auth._router_support import (
    MFA_THROTTLE_MAX_ATTEMPTS as MFA_THROTTLE_MAX_ATTEMPTS,
)
from tempest_fastapi_sdk.auth._router_support import (
    MFA_THROTTLE_WINDOW_SECONDS as MFA_THROTTLE_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.auth._router_support import (
    SIGNUP_THROTTLED_MESSAGE as SIGNUP_THROTTLED_MESSAGE,
)
from tempest_fastapi_sdk.auth._router_support import SignupHook as SignupHook
from tempest_fastapi_sdk.auth._router_support import (
    _credential_schema as _credential_schema,
)
from tempest_fastapi_sdk.auth._router_support import (
    _decode_credential_id as _decode_credential_id,
)
from tempest_fastapi_sdk.auth._router_support import (
    _make_user_loader as _make_user_loader,
)
from tempest_fastapi_sdk.auth._router_support import (
    _overridden_below as _overridden_below,
)
from tempest_fastapi_sdk.auth._router_support import (
    _read_form_fields as _read_form_fields,
)
from tempest_fastapi_sdk.auth._router_support import (
    _reload_if_expired as _reload_if_expired,
)
from tempest_fastapi_sdk.auth._router_support import _require_jinja2 as _require_jinja2
from tempest_fastapi_sdk.auth._router_support import logger as logger
from tempest_fastapi_sdk.auth._routes_account import install_account_routes
from tempest_fastapi_sdk.auth._routes_links import install_backend_link_routes
from tempest_fastapi_sdk.auth._routes_mfa import install_mfa_routes
from tempest_fastapi_sdk.auth._routes_oauth import install_oauth_routes
from tempest_fastapi_sdk.auth._routes_session import install_session_routes
from tempest_fastapi_sdk.auth._routes_webauthn import install_webauthn_routes
from tempest_fastapi_sdk.auth.exceptions import (
    LoginThrottledException,
    SignupThrottledException,
)
from tempest_fastapi_sdk.auth.flows import AuthFlowEnum, resolve_excluded_flows
from tempest_fastapi_sdk.auth.schemas import (
    SignupSchema,
)
from tempest_fastapi_sdk.auth.token_delivery import (
    AuthCookieConfig,
    TokenDelivery,
)
from tempest_fastapi_sdk.exceptions import (
    UnauthorizedException,
)
from tempest_fastapi_sdk.utils._signature import accepts_keyword
from tempest_fastapi_sdk.utils.blocks import BlockKeyKindEnum, BlockRegistry
from tempest_fastapi_sdk.utils.throttle import (
    AttemptThrottle,
    InMemoryThrottleBackend,
)
from tempest_fastapi_sdk.utils.token_types import (
    DEFAULT_LEGACY_TYPE_CLAIMS,
)

if TYPE_CHECKING:
    from typing import Any

    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.auth.service import UserAuthService
    from tempest_fastapi_sdk.auth.webauthn import WebAuthnService
    from tempest_fastapi_sdk.db.user_recovery_code_model import (
        BaseUserRecoveryCodeModel,
    )


def make_auth_router(
    service: UserAuthService,
    *,
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    prefix: str = "/auth",
    tags: list[str] | None = None,
    template_dir: str | None = None,
    recovery_code_model: type[BaseUserRecoveryCodeModel] | None = None,
    me_response_model: type[BaseModel] | None = None,
    allow_signup: bool | None = None,
    signup_schema: type[SignupSchema] | None = None,
    on_signup: SignupHook | None = None,
    token_delivery: TokenDelivery | None = None,
    cookie_config: AuthCookieConfig | None = None,
    webauthn: WebAuthnService | None = None,
    oauth_clients: Mapping[str, OAuthClient] | None = None,
    token_strict: bool = False,
    token_legacy_claims: Collection[str] = DEFAULT_LEGACY_TYPE_CLAIMS,
    mfa_throttle: AttemptThrottle | None = None,
    login_throttle: AttemptThrottle | Literal[False] | None = None,
    login_ip_throttle: AttemptThrottle | None = None,
    signup_throttle: AttemptThrottle | None = None,
    trusted_ip_header: str | None = None,
    blocks: BlockRegistry | None = None,
    docs_locale: str | None = None,
    exclude: Collection[AuthFlowEnum] = (),
) -> APIRouter:
    """Build the bundled auth router.

    Args:
        service (UserAuthService): The configured service handling
            signup / activation / reset.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]):
            FastAPI dependency yielding an async session — the same
            ``get_session`` the rest of the app uses, sub-dependencies
            included (``get_session(database=Depends(get_database))``),
            or ``db.session_dependency`` where ``db`` is an
            :class:`AsyncDatabaseManager`. An (async) generator function is
            registered as ``Depends(session_factory)`` itself, so an
            ``app.dependency_overrides[session_factory]`` reaches the auth
            routes too; any other zero-argument callable returning an async
            iterator is wrapped and iterated, as before.
        prefix (str): The full public path the auth routes live under;
            defaults to ``"/auth"``. Pass the whole path here
            (``prefix="/api/auth"``) rather than adding one through
            ``app.include_router(router, prefix=...)``: the router also
            writes this value into the URLs it builds itself, and it
            cannot see a prefix added at mount time. The refresh
            cookie's ``Path`` (``AuthCookieConfig.refresh_path``) is
            ``prefix`` (``prefix + "/cookie"`` in ``both`` mode), the
            backend-rendered password-reset form posts to
            ``prefix + "/password-reset/{token}"``, and the OAuth state
            cookie is scoped to ``prefix``. Mounting
            ``make_auth_router(prefix="/auth")`` with
            ``include_router(..., prefix="/api")`` serves
            ``/api/auth/login`` but sets the refresh cookie with
            ``Path=/auth``, which the browser never sends to
            ``/api/auth/refresh``; and ``include_router(...,
            prefix="/api/auth")`` doubles it into ``/api/auth/auth/*``.
        tags (list[str] | None): OpenAPI tags. Defaults to
            ``["auth"]``.
        template_dir (str | None): Optional directory holding
            HTML templates that override the SDK-bundled
            ``activation_success.html`` /
            ``activation_error.html`` /
            ``password_reset_form.html`` /
            ``password_reset_success.html`` /
            ``password_reset_error.html``. Only consulted when
            ``AuthSettings.AUTH_BACKEND_LINKS=True``.
        me_response_model (type[BaseModel] | None): Response model for
            ``GET /auth/me``. ``None`` (default) uses
            :class:`~tempest_fastapi_sdk.auth.schemas.AuthUserSchema`,
            which covers exactly the columns ``BaseUserModel``
            guarantees. Pass a subclass to expose the extra columns your
            user table carries — the endpoint hands the ORM instance to
            FastAPI, so whatever the model does not declare is never
            serialized.
        allow_signup (bool | None): Whether to mount
            ``POST /auth/signup``. ``False`` leaves the route out of the
            application and out of the OpenAPI schema, which is what a
            closed system wants — accounts created by an administrator,
            never by whoever reaches the door. Activation is not
            unmounted with it: an admin-created account still completes
            ``/auth/activate/{token}``. ``None`` (default) reads
            ``AuthSettings.AUTH_SIGNUP_ENABLED``.
        signup_schema (type[SignupSchema] | None): Request body for
            ``POST /auth/signup``. A subclass of :class:`SignupSchema`,
            so ``email`` / ``password`` / ``name`` keep their validation
            and the SDK keeps reading them by name; the extra fields are
            whatever the product's account carries at birth — a phone,
            a document, a role flag. Each extra field that is also a
            column of the user model (outside
            :meth:`UserAuthService.signup_protected_fields`) is set on the
            row before the insert, so a ``NOT NULL`` column needs no hook; a unique one
            that collides answers ``409``. The payload still reaches
            ``on_signup`` as-is. ``None`` (default) uses
            :class:`SignupSchema`.
        on_signup (SignupHook | None): Awaited right after the row is
            created and **before** the commit, as
            ``on_signup(session, user, payload)``. It is where the
            fields :paramref:`signup_schema` added get written onto the
            instance, and it runs inside the same transaction the row
            was inserted in — so a hook that raises rolls the account
            back instead of leaving a half-built one behind. Returning
            anything is ignored: the response is still
            :class:`SignupResponseSchema`.
        token_delivery (TokenDelivery | None): How login / refresh hand
            back the JWT pair — ``"bearer"`` (body only), ``"cookie"``
            (``HttpOnly`` cookies, body omits tokens) or ``"both"``
            (bearer at ``/auth/*`` plus a parallel cookie set at
            ``/auth/cookie/*``). ``None`` (default) reads
            ``AuthSettings.AUTH_TOKEN_DELIVERY``.
        cookie_config (AuthCookieConfig | None): Override the cookie
            security attributes. ``None`` (default) builds one from the
            ``AUTH_COOKIE_*`` settings and the JWT TTLs. Only used when
            the delivery mode involves cookies.
        recovery_code_model (type[BaseUserRecoveryCodeModel] | None): Model
            storing the one-time MFA recovery codes. ``None`` (default)
            falls back to the SDK's bundled model, built on demand — pass
            your own when the project owns that table.
        webauthn (WebAuthnService | None): Configured
            :class:`~tempest_fastapi_sdk.auth.webauthn.WebAuthnService`.
            Required when ``AUTH_WEBAUTHN_ENABLED`` is on; it carries the
            relying-party identity, the credential model and the challenge
            store, none of which the router can infer. When the service
            was built without ``webauthn_credential_model``, the router
            sets it to ``webauthn.credential_model``, so the recovery flows
            (password reset, MFA reset) delete the user's passkeys.
        oauth_clients (Mapping[str, OAuthClient] | None): Social-login
            clients keyed by the provider name the URLs will carry —
            ``{"google": GoogleOAuthClient(...)}`` serves
            ``/auth/oauth/google/login``. Required when
            ``AUTH_OAUTH_ENABLED`` is on. The key is stored on every
            linked-identity row, so renaming one after accounts exist
            orphans them. Anything satisfying
            :class:`~tempest_fastapi_sdk.api.OAuthClient` is accepted, so a
            provider the SDK does not ship is wired the same way Google
            is.
        token_strict (bool): Whether the router's authenticated routes
            refuse an access token carrying no recognizable type marker.
            ``False`` (default) accepts it — the compatibility window
            for sessions minted before the ``typ`` claim existed. Legacy
            tokens typed under ``type`` or ``token_type`` are classified
            by the default ``token_legacy_claims``. A service whose
            legacy tokens use another claim name has no ``typ`` and no
            SDK fallback marker on any of them, so under the default each
            of its refresh tokens authorizes ``/auth/me``,
            ``/auth/password-change`` and every other guarded route for
            the length of its TTL.
        token_legacy_claims (Collection[str]): Claim names to read the
            token type from when ``typ`` is absent, in order. Defaults to
            :data:`~tempest_fastapi_sdk.utils.DEFAULT_LEGACY_TYPE_CLAIMS`
            (``type``, ``token_type``); ``()`` reads none. Pair a custom
            name with ``token_strict=True``: the claims classify the old
            tokens, strict refuses whatever stays unclassified. See
            :func:`~tempest_fastapi_sdk.utils.token_type_allowed`.
        mfa_throttle (AttemptThrottle | None): Failure budget for
            every route of this router that checks a TOTP or recovery
            code (``POST /auth/mfa/verify``, ``/auth/mfa/confirm`` and
            ``/auth/mfa/disable`` among them), keyed per account
            (``f"mfa:{user_id}"``) and shared between them, so a fresh
            ``mfa_token`` from a new ``/auth/login`` does not reset it.
            Once the budget is spent the endpoint answers ``429`` with
            ``Retry-After`` before the code is checked; a successful
            verification clears the key.
            ``None`` (default) builds one over an
            :class:`~tempest_fastapi_sdk.utils.InMemoryThrottleBackend` with
            ``MFA_THROTTLE_MAX_ATTEMPTS`` (5) wrong codes per
            ``MFA_THROTTLE_WINDOW_SECONDS`` (900). That counter lives in
            the process: with more than one worker or replica, pass an
            :class:`~tempest_fastapi_sdk.utils.AttemptThrottle` over the shared
            Redis client instead.
        login_throttle (AttemptThrottle | Literal[False] | None): Failure
            budget for ``POST /auth/login`` (and the cookie login), keyed
            per normalized e-mail (``"login:<sha256 of the e-mail>"``, so
            the backend never stores the address). Like ``mfa_throttle``,
            each attempt reserves one unit **before** the password is
            checked and a successful login clears the key, so only wrong
            passwords accumulate; the attempt past ``max_attempts`` answers
            ``429`` with ``Retry-After`` whatever the password. The key is
            spent the same way for an e-mail that has no account, so the
            ``429`` does not tell which addresses exist. ``None``
            (default) builds one over an
            :class:`~tempest_fastapi_sdk.utils.InMemoryThrottleBackend` with
            ``LOGIN_THROTTLE_MAX_ATTEMPTS`` (5) per
            ``LOGIN_THROTTLE_WINDOW_SECONDS`` (900) — per process, so pass
            one over Redis with more than one worker. ``False`` turns the
            per-e-mail budget off (a service that limits login elsewhere).
            Whoever knows an e-mail can spend its budget and keep its owner
            out for one window: the trade every per-account lock makes.
        login_ip_throttle (AttemptThrottle | None): Failure budget for the
            login routes keyed per client IP (``"login-ip:<addr>"``), for
            one source trying many e-mails. Counts only wrong credentials,
            checked before the e-mail budget is spent; a success does not
            clear it, since one valid account would otherwise reset the
            counter between guesses. ``None`` (default) leaves it off: an
            IP key is only meaningful once ``trusted_ip_header`` names the
            header your edge sets — without it every client behind a proxy
            shares the proxy's address, and one budget would lock everyone
            out.
        signup_throttle (AttemptThrottle | None): Budget for
            ``POST /auth/signup`` keyed per client IP
            (``"signup:<addr>"``). Every attempt counts, successful or not,
            since the point is to cap account creation per source; the
            attempt past ``max_attempts`` answers ``429`` with
            ``Retry-After`` before the body reaches the service. ``None``
            (default) leaves it off, for the same proxy reason as
            ``login_ip_throttle``.
        trusted_ip_header (str | None): Single edge-set header holding the
            real client IP (e.g. ``"x-real-ip"``) for the IP-keyed
            throttles. ``None`` uses the transport peer. See
            :func:`~tempest_fastapi_sdk.utils.get_client_ip`.
        blocks (BlockRegistry | None): Optional registry receiving the
            resolved login, IP, MFA and signup throttles that are active
            on this router, each with its key prefix.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.
        exclude (Collection[AuthFlowEnum]): Flows this service does not
            offer. Every route of an excluded flow stays out of the
            application (``404``) and of the OpenAPI schema, its
            backend-rendered pages included, and what the flow would
            require (a ``recovery_code_model`` for MFA, a ``webauthn``
            service, an OAuth client) is no longer demanded. Login,
            refresh, logout and ``/me`` are always mounted; signup has
            ``allow_signup``. Empty (default) mounts everything the
            settings turn on. The service methods behind an excluded flow
            keep working for the project's own routes.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Notes:
        Which endpoint groups get mounted, and where:

        * **JSON / SPA endpoints** are always mounted, except
          ``POST /auth/signup``, which is skipped when
          ``AUTH_SIGNUP_ENABLED`` is off (or ``allow_signup=False``), and
          the flows named in ``exclude``.
        * **Cookie endpoints** are mounted when ``AUTH_TOKEN_DELIVERY`` is
          ``cookie`` or ``both``. In ``cookie`` mode they take the normal
          ``/login``, ``/refresh`` and ``/logout`` paths; in ``both`` mode
          they move under a ``/cookie/*`` sub-prefix so they do not collide
          with the bearer endpoints sharing the router.
        * **Backend-rendered HTML endpoints** are mounted only when
          ``AUTH_BACKEND_LINKS`` is on.
        * **MFA endpoints** are mounted only when ``AUTH_MFA_ENABLED`` is on.
        * **WebAuthn endpoints** are mounted only when
          ``AUTH_WEBAUTHN_ENABLED`` is on and a ``webauthn`` service is
          passed.
        * **Social-login endpoints** are mounted only when
          ``AUTH_OAUTH_ENABLED`` is on, at least one client is passed,
          the service carries an ``oauth_account_model`` and the user
          model carries a ``name`` column. The callback honours
          ``AUTH_TOKEN_DELIVERY`` like every other login-equivalent
          step, except that ``both`` sets cookies *and* fills the body
          rather than mounting a parallel ``/auth/cookie/*`` route: the
          callback URL is registered at the provider, so a second one
          would have to be registered there too.

        The refresh cookie is scoped to the auth base path rather than the
        site root, so it reaches the refresh and logout endpoints but is not
        sent along with ordinary API requests.

        The authenticated-user dependency is shared by the password-change
        route and, when enabled, the MFA routes. With cookies in play it also
        accepts the access token from the cookie, with the header still
        taking precedence.

    Raises:
        RuntimeError: When the requested token delivery mode needs a
            refresh-token model and the service was built without one;
            when ``AUTH_MFA_ENABLED`` is on without a
            ``recovery_code_model``; when ``AUTH_WEBAUTHN_ENABLED`` is
            on without a ``webauthn`` service; or when
            ``AUTH_OAUTH_ENABLED`` is on and any of its three
            prerequisites — a client, an ``oauth_account_model``, a
            ``name`` column — is missing; or when ``AUTH_BACKEND_LINKS``
            is on and Jinja2 (the ``[email]`` extra) is not installed;
            or when ``exclude`` drops ``EMAIL_CHANGE`` while
            ``AUTH_EMAIL_RECOVERY_ENABLED`` still mounts the recovery
            request, whose link only ``/email-change/confirm`` opens.
            Every one of these fails at
            construction rather than on the first request that needs
            the piece.
        ValueError: When ``exclude`` names something that is no flow.
    """
    from fastapi import Depends

    route_docs: RouteDocs = RouteDocs(docs_locale)
    from tempest_fastapi_sdk.auth.email_delivery import bind_background_tasks

    router = APIRouter(
        prefix=prefix,
        tags=list(tags or ["auth"]),
        dependencies=[Depends(bind_background_tasks)],
    )

    session_provider = session_provider_for(session_factory)
    session_dep = Depends(session_provider)

    auth_settings = service.auth_settings
    excluded_flows = resolve_excluded_flows(exclude)
    recovery_mounted = (
        auth_settings.AUTH_EMAIL_RECOVERY_ENABLED
        and AuthFlowEnum.EMAIL_RECOVERY not in excluded_flows
    )
    mfa_mounted = (
        auth_settings.AUTH_MFA_ENABLED and AuthFlowEnum.MFA not in excluded_flows
    )
    if recovery_mounted and AuthFlowEnum.EMAIL_CHANGE in excluded_flows:
        raise RuntimeError(
            "exclude drops EMAIL_CHANGE while AUTH_EMAIL_RECOVERY_ENABLED=True "
            "mounts /email-recovery/request, and the link it sends is confirmed "
            "at /email-change/confirm. Exclude EMAIL_RECOVERY too, or keep "
            "EMAIL_CHANGE."
        )
    if auth_settings.AUTH_MFA_ENABLED and not mfa_mounted:
        logger.warning(
            "exclude drops MFA while AUTH_MFA_ENABLED=True: the login of an "
            "account with TOTP enrolled still answers mfa_required, and "
            "/mfa/verify is not mounted to finish it. Set "
            "AUTH_MFA_ENABLED=false, or serve the second step yourself."
        )
    backend_links = auth_settings.AUTH_BACKEND_LINKS
    signup_enabled = (
        auth_settings.AUTH_SIGNUP_ENABLED if allow_signup is None else allow_signup
    )
    service.require_mailer_for_login_rule()
    if auth_settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL:
        for flow in (AuthFlowEnum.ACTIVATION, AuthFlowEnum.EMAIL_VERIFY):
            if flow in excluded_flows:
                logger.warning(
                    "exclude drops %s while AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL="
                    "True: an unverified account asks for its link at "
                    "/activation/request and opens it at /email-verify/confirm. "
                    "Serve that step yourself, or keep the flow.",
                    flow.name,
                )
    if (
        signup_enabled
        and not auth_settings.AUTH_AUTO_ACTIVATE
        and AuthFlowEnum.ACTIVATION in excluded_flows
    ):
        logger.warning(
            "exclude drops ACTIVATION while /signup is mounted and "
            "AUTH_AUTO_ACTIVATE=False: the activation link a new account gets "
            "has no route to open it. Turn signup off (allow_signup=False), "
            "serve the activation yourself, or activate accounts in "
            "on_signup or the admin."
        )
    signup_model: type[SignupSchema] = signup_schema or SignupSchema
    signup_columns: frozenset[str] = service.signup_column_names()
    if not issubclass(signup_model, SignupSchema):
        raise RuntimeError(
            "signup_schema must subclass SignupSchema: POST /auth/signup "
            "reads 'email', 'password' and 'name' off the payload by name, "
            f"and {signup_model.__name__} does not inherit them."
        )
    forward_signup_fields: bool = accepts_keyword(service.signup, "fields")
    forward_amr: bool = accepts_keyword(service.issue_token_pair, "amr")
    if not forward_amr:
        logger.warning(
            "%s.issue_token_pair() does not accept 'amr', so the tokens from "
            "/mfa/verify, /mfa/confirm and /webauthn/authenticate/complete "
            "carry the override's default amr and "
            "make_mfa_required_dependency refuses them; add "
            "'amr: Sequence[str] | None = PASSWORD_AMR' to the override and "
            "pass it on to super().issue_token_pair().",
            type(service).__name__,
        )
    forward_mfa_amr: bool = accepts_keyword(service.issue_mfa_token, "amr")
    forward_recovery_throttles: bool = accepts_keyword(
        service.request_email_recovery, "mfa_throttle"
    )
    if recovery_mounted and not forward_recovery_throttles:
        logger.warning(
            "%s.request_email_recovery() does not accept the throttle "
            "keywords, so /email-recovery/request checks the password and "
            "the second factor without the login and MFA budgets; add "
            "'login_throttle', 'login_ip_throttle', 'client_ip' and "
            "'mfa_throttle' (all '... | None = None') to the override and "
            "pass them on to super().request_email_recovery().",
            type(service).__name__,
        )
    forward_confirm_throttle: bool = accepts_keyword(service.mfa_confirm, "throttle")
    forward_disable_throttle: bool = accepts_keyword(service.mfa_disable, "throttle")
    if mfa_mounted and not (forward_confirm_throttle and forward_disable_throttle):
        logger.warning(
            "%s.mfa_confirm() or mfa_disable() does not accept 'throttle', "
            "so /mfa/confirm or /mfa/disable checks the TOTP code without "
            "the MFA attempt budget; add 'throttle: AttemptThrottle | None "
            "= None' to the override and pass it on to super().",
            type(service).__name__,
        )
    if not forward_mfa_amr:
        logger.warning(
            "%s.issue_mfa_token() does not accept 'amr', so /mfa/verify "
            "stamps ['pwd', 'otp'] on every session it opens, including the "
            "ones that began with a social login or an emailed link; add "
            "'amr: Sequence[str] | None = PASSWORD_AMR' to the override and "
            "pass it on to super().issue_mfa_token().",
            type(service).__name__,
        )
    if _overridden_below(type(service), "login_with_oauth", "authenticate_oauth"):
        logger.warning(
            "%s overrides login_with_oauth(), which the OAuth routes no "
            "longer call: they call authenticate_oauth() and ask an account "
            "with TOTP enrolled for the second factor before issuing. Move "
            "the override to authenticate_oauth().",
            type(service).__name__,
        )
    schema_columns: frozenset[str] = signup_columns & (
        frozenset(signup_model.model_fields) - frozenset(SignupSchema.model_fields)
    )
    if schema_columns and not forward_signup_fields:
        logger.warning(
            "%s.signup() does not accept 'fields', so the signup_schema "
            "columns %s are not set before the insert; fill them in "
            "on_signup, or add 'fields: Mapping[str, Any] | None = None' to "
            "the override and pass it on to super().signup().",
            type(service).__name__,
            sorted(schema_columns),
        )
    login_url = auth_settings.AUTH_LOGIN_URL
    min_length = auth_settings.AUTH_PASSWORD_MIN_LENGTH
    default_locale = auth_settings.AUTH_DEFAULT_LOCALE

    resolved_mfa_throttle: AttemptThrottle = (
        mfa_throttle
        if mfa_throttle is not None
        else AttemptThrottle(
            InMemoryThrottleBackend(),
            max_attempts=MFA_THROTTLE_MAX_ATTEMPTS,
            window_seconds=MFA_THROTTLE_WINDOW_SECONDS,
        )
    )
    resolved_login_throttle: AttemptThrottle | None
    if login_throttle is False:
        resolved_login_throttle = None
    elif login_throttle is None:
        resolved_login_throttle = AttemptThrottle(
            InMemoryThrottleBackend(),
            max_attempts=LOGIN_THROTTLE_MAX_ATTEMPTS,
            window_seconds=LOGIN_THROTTLE_WINDOW_SECONDS,
        )
    else:
        resolved_login_throttle = login_throttle
    if blocks is not None:
        if resolved_login_throttle is not None:
            blocks.add_throttle(
                "auth-login",
                resolved_login_throttle,
                kind=BlockKeyKindEnum.IDENTIFIER,
                prefix="login:",
            )
        if login_ip_throttle is not None:
            blocks.add_throttle(
                "auth-login-ip",
                login_ip_throttle,
                kind=BlockKeyKindEnum.IP,
                prefix="login-ip:",
            )
        blocks.add_throttle(
            "auth-mfa",
            resolved_mfa_throttle,
            kind=BlockKeyKindEnum.ACCOUNT,
            prefix="mfa:",
        )
        if signup_throttle is not None:
            blocks.add_throttle(
                "auth-signup",
                signup_throttle,
                kind=BlockKeyKindEnum.IP,
                prefix="signup:",
            )
    login_throttled = (
        resolved_login_throttle is not None or login_ip_throttle is not None
    )
    login_responses: dict[int | str, dict[str, Any]] = (
        error_responses(
            LoginThrottledException,
            descriptions={
                status.HTTP_429_TOO_MANY_REQUESTS: route_docs.text("auth.login.429"),
            },
        )
        if login_throttled
        else {}
    )
    signup_responses: dict[int | str, dict[str, Any]] = (
        error_responses(
            SignupThrottledException,
            descriptions={
                status.HTTP_429_TOO_MANY_REQUESTS: route_docs.text("auth.signup.429"),
            },
        )
        if signup_throttle is not None
        else {}
    )

    delivery: TokenDelivery = token_delivery or auth_settings.AUTH_TOKEN_DELIVERY
    mount_bearer = delivery in ("bearer", "both")
    cookie_enabled = delivery in ("cookie", "both")
    cookie_suffix = "/cookie" if delivery == "both" else ""
    cookie_base = f"{prefix}{cookie_suffix}"
    cookies = cookie_config or AuthCookieConfig(
        access_name=auth_settings.AUTH_ACCESS_COOKIE_NAME,
        refresh_name=auth_settings.AUTH_REFRESH_COOKIE_NAME,
        access_max_age=service.jwt_settings.JWT_ACCESS_TTL_SECONDS,
        refresh_max_age=service.jwt_settings.JWT_REFRESH_TTL_SECONDS,
        refresh_path=cookie_base or "/",
        secure=auth_settings.AUTH_COOKIE_SECURE,
        samesite=auth_settings.AUTH_COOKIE_SAMESITE,
        domain=auth_settings.AUTH_COOKIE_DOMAIN,
    )

    current_user_dep = make_jwt_user_dependency(
        service.jwt,
        user_loader=_make_user_loader(service),
        cookie_name=cookies.access_name if cookie_enabled else None,
        strict=token_strict,
        legacy_claims=token_legacy_claims,
        session_dependency=session_provider,
    )
    authenticated_responses: dict[int | str, dict[str, Any]] = error_responses(
        UnauthorizedException,
        service.exceptions.account_inactive,
    )
    """``responses=`` for every route behind ``current_user_dep``.

    Each of those routes answers ``401`` without a valid token and ``403``
    for an inactive account, but declared neither, so the OpenAPI showed an
    operation with ``security`` and no ``401`` (#691): generated clients did
    not type the error, and a service guarding "every secured operation
    documents 401" failed only for mounting this router. One dict, so a new
    authenticated route is one argument away from the same contract;
    ``tests/auth/test_auth_router_openapi_401.py`` fails if it is left out.
    """
    current_claims_dep = make_bearer_token_dependency(
        service.jwt,
        cookie_name=cookies.access_name if cookie_enabled else None,
        strict=token_strict,
        legacy_claims=token_legacy_claims,
    )

    ctx = AuthRouterContext(
        service=service,
        router=router,
        route_docs=route_docs,
        session_dep=session_dep,
        auth_settings=auth_settings,
        prefix=prefix,
        template_dir=template_dir,
        recovery_code_model=recovery_code_model,
        me_response_model=me_response_model,
        on_signup=on_signup,
        signup_throttle=signup_throttle,
        signup_model=signup_model,
        signup_columns=signup_columns,
        signup_enabled=signup_enabled,
        signup_responses=signup_responses,
        forward_signup_fields=forward_signup_fields,
        forward_amr=forward_amr,
        forward_mfa_amr=forward_mfa_amr,
        forward_recovery_throttles=forward_recovery_throttles,
        forward_confirm_throttle=forward_confirm_throttle,
        forward_disable_throttle=forward_disable_throttle,
        resolved_mfa_throttle=resolved_mfa_throttle,
        resolved_login_throttle=resolved_login_throttle,
        login_ip_throttle=login_ip_throttle,
        trusted_ip_header=trusted_ip_header,
        login_responses=login_responses,
        mount_bearer=mount_bearer,
        cookie_enabled=cookie_enabled,
        cookie_suffix=cookie_suffix,
        cookies=cookies,
        backend_links=backend_links,
        login_url=login_url,
        min_length=min_length,
        default_locale=default_locale,
        authenticated_responses=authenticated_responses,
        current_user_dep=current_user_dep,
        current_claims_dep=current_claims_dep,
        refuse_impersonated_dep=make_impersonation_guard(current_claims_dep),
        webauthn=webauthn,
        oauth_clients=oauth_clients,
        excluded_flows=excluded_flows,
    )
    install_account_routes(ctx)
    install_session_routes(ctx)
    install_backend_link_routes(ctx)
    install_mfa_routes(ctx)
    install_webauthn_routes(ctx)
    install_oauth_routes(ctx)

    return router


__all__: list[str] = [
    "LOGIN_THROTTLED_MESSAGE",
    "LOGIN_THROTTLE_MAX_ATTEMPTS",
    "LOGIN_THROTTLE_WINDOW_SECONDS",
    "MFA_THROTTLE_MAX_ATTEMPTS",
    "MFA_THROTTLE_WINDOW_SECONDS",
    "SIGNUP_THROTTLED_MESSAGE",
    "make_auth_router",
]
