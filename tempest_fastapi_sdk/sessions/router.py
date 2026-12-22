"""``make_session_router`` — bundled session login / logout / list endpoints.

Mounts five HTTP endpoints that cover the entire server-side
session lifecycle the project would otherwise hand-roll. Every
endpoint speaks JSON; the cookie is set / cleared by the SDK at
the right moment so callers never touch ``Set-Cookie`` directly.

* ``POST /auth/session/login`` — verify credentials, mint a
  session, set the cookie. Charged against the same per-e-mail login
  budget as the auth routers, and refused with ``403 MFA_REQUIRED`` for
  an account with an active second factor: this door proves only the
  password, so it must not open the session the MFA login withholds.
* ``POST /auth/session/logout`` — invalidate the current session,
  clear the cookie. Idempotent.
* ``GET /auth/session/me`` — return the live session resolving
  the current cookie.
* ``GET /auth/session/list`` — list every session the current
  user owns (active devices UI).
* ``DELETE /auth/session/{id}`` — revoke a specific session by
  its public id. The current session can revoke itself this way
  too — the cookie is cleared when it does.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request, Response, status

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.auth import (
    LOGIN_THROTTLE_MAX_ATTEMPTS,
    LOGIN_THROTTLE_WINDOW_SECONDS,
    LOGIN_THROTTLED_MESSAGE,
)
from tempest_fastapi_sdk.auth._login_flow import throttled_password_check
from tempest_fastapi_sdk.db import MFAMixin
from tempest_fastapi_sdk.exceptions import MFARequiredException
from tempest_fastapi_sdk.sessions.dependencies import make_session_dependency
from tempest_fastapi_sdk.sessions.schemas import (
    Session,
    SessionLoginSchema,
    SessionResponseSchema,
    SessionSummarySchema,
)
from tempest_fastapi_sdk.utils.client_ip import get_client_ip
from tempest_fastapi_sdk.utils.throttle import AttemptThrottle, InMemoryThrottleBackend
from tempest_fastapi_sdk.utils.token_types import PASSWORD_AMR

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.db import BaseUserModel
    from tempest_fastapi_sdk.sessions.service import SessionAuth


_SESSION_LOGIN_MFA_MESSAGE: str = (
    "this account has a second factor; sign in through the MFA login"
)
"""Message of the ``403 MFA_REQUIRED`` the JSON session login answers."""


def _totp_enrolled(user: BaseUserModel) -> bool:
    """Return whether ``user`` has a confirmed TOTP second factor.

    The default ``is_mfa_enrolled`` of :func:`make_session_router`: a model
    with :class:`~tempest_fastapi_sdk.db.MFAMixin` and ``totp_enabled_at``
    set. It does not read ``AUTH_MFA_ENABLED``; pass
    ``is_mfa_enrolled=auth_service.is_mfa_enrolled`` to honour that
    kill-switch exactly as the auth routers do.

    Args:
        user (BaseUserModel): The account whose password just matched.

    Returns:
        bool: ``True`` when the account must finish a second factor.
    """
    return isinstance(user, MFAMixin) and user.totp_enabled_at is not None


def make_session_router(
    service: SessionAuth,
    *,
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    prefix: str = "/auth/session",
    tags: list[str] | None = None,
    docs_locale: str | None = None,
    login_throttle: AttemptThrottle | None = None,
    login_ip_throttle: AttemptThrottle | None = None,
    is_mfa_enrolled: Callable[[BaseUserModel], bool] = _totp_enrolled,
) -> APIRouter:
    """Build the bundled session router.

    ``POST {prefix}/login`` is a password door into the same cookie
    session :func:`~tempest_fastapi_sdk.auth.make_auth_pages_router` opens,
    so it applies the same policy: the per-e-mail (and, when given,
    per-IP) login budget of the auth routers, and no session for an
    account whose ``is_mfa_enrolled`` is true — that one answers
    ``403 MFA_REQUIRED`` after the right password, and finishes its login
    through the MFA-aware routers. The session it opens records
    ``amr=["pwd"]``.

    Args:
        service (SessionAuth): Configured auth service that talks
            to the store + verifies passwords against the user
            model.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]):
            FastAPI dependency yielding an async SQLAlchemy session
            — typically ``db.session_dependency``.
        prefix (str): URL prefix. Defaults to ``"/auth/session"``.
        tags (list[str] | None): OpenAPI tags. Defaults to
            ``["session"]``.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.
        login_throttle (AttemptThrottle | None): Per-e-mail login
            budget. ``None`` (default) builds an in-memory one with
            ``LOGIN_THROTTLE_MAX_ATTEMPTS`` (5) per
            ``LOGIN_THROTTLE_WINDOW_SECONDS`` (900 s). Mounted next to
            ``make_auth_router`` or ``make_auth_pages_router``, pass the
            **same** instance to all of them, or each door keeps a budget
            of its own and an e-mail gets one per door.
        login_ip_throttle (AttemptThrottle | None): Per-IP budget; off
            when ``None``.
        is_mfa_enrolled (Callable[[BaseUserModel], bool]): Whether the
            account must prove a second factor, so this password-only
            login refuses it. Defaults to a check for a confirmed TOTP
            (``MFAMixin.totp_enabled_at`` set); pass
            ``auth_service.is_mfa_enrolled`` to follow
            ``AUTH_MFA_ENABLED``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: When ``service`` was built with ``authenticator=``
            (for example by :meth:`SessionAuth.from_credentials`).
    """
    if service.user_model is None:
        raise ValueError(
            "make_session_router needs a SessionAuth built with user_model=; "
            "a SessionAuth from authenticator= / from_credentials() has no "
            "user table for the bundled JSON login. Write the login route "
            "with SessionAuth.login_with_credentials() instead."
        )
    settings = service.settings
    resolved_login_throttle = login_throttle or AttemptThrottle(
        InMemoryThrottleBackend(),
        max_attempts=LOGIN_THROTTLE_MAX_ATTEMPTS,
        window_seconds=LOGIN_THROTTLE_WINDOW_SECONDS,
    )
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["session"]))

    db_dep = Depends(session_provider_for(session_factory))
    current_session_required = Depends(make_session_dependency(required=True))

    def _set_session_cookie(response: Response, plaintext: str) -> None:
        """Write the session cookie from ``SessionSettings``.

        Args:
            response (Response): The outgoing response.
            plaintext (str): The session id to send.
        """
        response.set_cookie(value=plaintext, **settings.session_cookie_kwargs())

    def _clear_session_cookie(response: Response) -> None:
        """Delete the session cookie with the attributes it was set with.

        Args:
            response (Response): The outgoing response.
        """
        response.delete_cookie(**settings.session_cookie_delete_kwargs())

    @router.post(
        "/login",
        description=route_docs.description("sessions.login"),
        response_model=SessionResponseSchema,
        status_code=status.HTTP_200_OK,
        summary=route_docs.summary("sessions.login"),
    )
    async def login(
        payload: SessionLoginSchema,
        request: Request,
        response: Response,
        session: AsyncSession = db_dep,
    ) -> SessionResponseSchema:
        """Authenticate and open a server-side session.

        Args:
            payload (SessionLoginSchema): Email and password.
            request (Request): The inbound request, read for client metadata.
            response (Response): The outgoing response, used to set the cookie.
            session (AsyncSession): The request-scoped DB session.

        Returns:
            Response: The session cookie plus the login payload.

        Raises:
            LoginThrottledException: When the login budget is spent.
            UnauthorizedException: On wrong credentials.
            MFARequiredException: When the account has a second factor.
        """
        client_ip = get_client_ip(request)

        async def check() -> BaseUserModel:
            """Verify the submitted password.

            Returns:
                BaseUserModel: The authenticated user.
            """
            return await service.authenticate(
                session,
                email=payload.email,
                password=payload.password,
            )

        user = await throttled_password_check(
            check,
            email=payload.email,
            client_ip=client_ip,
            login_throttle=resolved_login_throttle,
            login_ip_throttle=login_ip_throttle,
            throttled_message=LOGIN_THROTTLED_MESSAGE,
        )
        if is_mfa_enrolled(user):
            raise MFARequiredException(message=_SESSION_LOGIN_MFA_MESSAGE)
        await session.commit()
        previous = request.cookies.get(settings.SESSION_COOKIE_NAME)
        new_session, plaintext = await service.login(
            user_id=user.id,
            ip=client_ip,
            user_agent=request.headers.get("user-agent"),
            previous_session_id=previous,
            amr=PASSWORD_AMR,
        )
        _set_session_cookie(response, plaintext)
        return SessionResponseSchema(
            user_id=user.id,
            expires_at=new_session.expires_at,
        )

    @router.post(
        "/logout",
        description=route_docs.description("sessions.logout"),
        status_code=status.HTTP_204_NO_CONTENT,
        summary=route_docs.summary("sessions.logout"),
    )
    async def logout(
        request: Request,
        response: Response,
    ) -> Response:
        cookie = request.cookies.get(settings.SESSION_COOKIE_NAME)
        if cookie:
            await service.revoke(cookie)
        _clear_session_cookie(response)
        response.status_code = status.HTTP_204_NO_CONTENT
        return response

    @router.get(
        "/me",
        description=route_docs.description("sessions.me"),
        response_model=Session,
        summary=route_docs.summary("sessions.me"),
    )
    async def me(
        session: Session = current_session_required,
    ) -> Session:
        return session

    @router.get(
        "/list",
        description=route_docs.description("sessions.list_sessions"),
        response_model=list[SessionSummarySchema],
        summary=route_docs.summary("sessions.list_sessions"),
    )
    async def list_sessions(
        request: Request,
        session: Session = current_session_required,
    ) -> list[SessionSummarySchema]:
        """List the caller's active sessions.

        Args:
            request (Request): The inbound request, read for client metadata.
            session (Session): The caller's current server-side session.

        Returns:
            list[SessionInfoSchema]: One entry per active session.
        """
        current_plain: str | None = getattr(request.state, "session_id_plaintext", None)
        return await service.list_sessions(
            session.user_id,
            current_session_id_plaintext=current_plain,
        )

    @router.delete(
        "/{public_id}",
        description=route_docs.description("sessions.revoke_one"),
        status_code=status.HTTP_204_NO_CONTENT,
        summary=route_docs.summary("sessions.revoke_one"),
    )
    async def revoke_one(
        public_id: str,
        request: Request,
        response: Response,
        session: Session = current_session_required,
    ) -> Response:
        """Revoke one of the caller's sessions by its public id.

        Revoking your own session also clears the cookie, so the browser
        stops presenting an identifier that no longer resolves.

        Args:
            public_id (str): Public id of the session to revoke.
            request (Request): The inbound request.
            response (Response): The outgoing response, used to clear the
                cookie when the caller revoked themselves.
            session (Session): The caller's current session.

        Returns:
            Response: An empty ``204``.
        """
        revoked = await service.revoke_by_public_id(session.user_id, public_id)
        if revoked.session_id == session.session_id:
            _clear_session_cookie(response)
        response.status_code = status.HTTP_204_NO_CONTENT
        return response

    return router


__all__: list[str] = ["make_session_router"]
