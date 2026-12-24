"""Current-user FastAPI dependencies and the SSE router of :class:`UserAuthService`.

Split out of ``auth/service.py`` (#1064):
:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth import guards as auth_guards
from tempest_fastapi_sdk.auth._activity import ActivityTracker
from tempest_fastapi_sdk.auth._service_mfa import (
    AuthMFAFlows,
)
from tempest_fastapi_sdk.auth.guards import (
    GuardException,
)
from tempest_fastapi_sdk.db._account_state import account_is_live
from tempest_fastapi_sdk.exceptions import (
    MISSING_TOKEN_MESSAGE,
    NotFoundException,
)
from tempest_fastapi_sdk.utils.token_types import (
    DEFAULT_LEGACY_TYPE_CLAIMS,
)

if TYPE_CHECKING:
    from collections.abc import (
        Awaitable,
        Callable,
        Collection,
    )
    from typing import Any

    from fastapi import APIRouter, Request

    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.sse.broker import SSEBroker


class AuthDependencyFlows(AuthMFAFlows):
    """Current-user FastAPI dependencies and the SSE router of :class:`UserAuthService`.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    def current_user_dependency(
        self,
        *,
        soft: bool = False,
        optional: bool = False,
        session_dependency: Callable[..., Any] | None = None,
        cookie_name: str | None = None,
        query_param: str | None = None,
        strict: bool = False,
        legacy_claims: Collection[str] = DEFAULT_LEGACY_TYPE_CLAIMS,
        require_active: bool = True,
        inactive_exception: GuardException | None = None,
        unauthorized_message: str = MISSING_TOKEN_MESSAGE,
        track_activity: timedelta | None = None,
    ) -> Callable[..., Awaitable[Any]]:
        """Build a FastAPI dependency that returns the authenticated user.

        Follows :func:`tempest_fastapi_sdk.api.make_jwt_user_dependency` with
        this service's own :class:`JWTUtils` and :meth:`get_user`, so
        the bearer token is verified with the **same** secret the
        service signs with — there is no second ``JWTUtils`` to keep in
        sync. Mount it on any of your routes:

            >>> get_current_user = auth_service.current_user_dependency()
            >>> get_current_user_or_none = auth_service.current_user_dependency(
            ...     soft=True
            ... )

        The authenticated user is loaded on the **request-scoped**
        session (``self.db.session_dependency`` by default), so it is
        attached to the same session the request's repositories use and
        can be mutated / refreshed without an
        ``InvalidRequestError: Instance is not persistent within this
        Session``. If your repositories depend on a different session
        callable (e.g. a project-local ``get_session`` wrapper), pass it
        as ``session_dependency`` so both resolve to the *same* request
        session — FastAPI caches a sub-dependency by its callable, so a
        distinct wrapper would open a second session and detach the user.

        Requires the service to have been built with ``db=``.

        Args:
            soft (bool): When ``True``, the dependency returns ``None``
                instead of raising on a missing / invalid token — for an
                endpoint that must answer even when the session is over
                (an error report sent by the app, for one).
            optional (bool): When ``True``, the dependency returns ``None``
                only when the request carries **no** token — for a public
                endpoint whose answer depends on who asks. A token that
                was sent is judged as in the default mode: ``401``
                ``TOKEN_EXPIRED`` / ``INVALID_TOKEN``, ``401`` for a
                deleted account and the ``require_active`` rule for a
                deactivated one, so an owner whose session expired is told
                to refresh instead of being served the visitor's version.
                Refused together with ``soft``.
            session_dependency (Callable[..., Any] | None): The
                request-scoped session provider to share with
                repositories. Defaults to ``self.db.session_dependency``.
            cookie_name (str | None): Cookie to read the access token
                from when the ``Authorization`` header is absent (the
                header still wins). ``None`` (default) auto-derives it
                from ``AUTH_ACCESS_COOKIE_NAME`` whenever
                ``AUTH_TOKEN_DELIVERY`` is ``"cookie"`` or ``"both"`` —
                so a route guarded by this dependency accepts the cookie
                the bundled login set, with no extra wiring. Pass an
                explicit name to force it, or a bearer-only delivery
                mode leaves it ``None`` (header only).
            query_param (str | None): Query-string parameter to read the
                access token from when both the ``Authorization`` header
                and the cookie are absent (lookup order: header → cookie →
                query). ``None`` (default) disables it. Unlike
                ``cookie_name`` it is **never** auto-derived — it is an
                opt-in escape hatch for cookieless clients such as the
                browser ``EventSource`` (SSE), which cannot send a header.
                A token in the URL leaks into access logs, history and the
                ``Referer`` header, so enable it only over TLS with
                short-lived access tokens (never a refresh token).
            strict (bool): Refuse a token that carries no recognizable
                type marker. ``False`` (default) accepts it, which is
                the compatibility window for sessions minted before the
                ``typ`` claim existed. Legacy tokens typed under ``type``
                or ``token_type`` are classified by the default
                ``legacy_claims``. A service whose legacy tokens use
                another claim name has no ``typ`` and no SDK fallback
                marker on any of them, so under the default each of its
                refresh tokens authorizes any route for the length of its
                TTL — that service wants ``strict=True`` plus
                ``legacy_claims``.
            legacy_claims (Collection[str]): Claim names to read the token
                type from when ``typ`` is absent, in order. Defaults to
                :data:`~tempest_fastapi_sdk.utils.DEFAULT_LEGACY_TYPE_CLAIMS`
                (``type``, ``token_type``); ``()`` reads none. See
                :func:`~tempest_fastapi_sdk.utils.token_type_allowed`.
            require_active (bool): Refuse a token whose account is no
                longer active (default ``True``). ``login`` already
                refuses an inactive account, but a token issued before the
                deactivation stays valid until it expires — up to the
                whole access TTL — so without this check every route had
                to remember :func:`~tempest_fastapi_sdk.auth.require_active`.
                ``False`` restores the pre-0.305.0 behavior, for the one
                route that must serve an inactive account (reactivation).
            inactive_exception (GuardException | None): Factory for the
                refusal of an inactive account. ``None`` (default)
                raises :meth:`inactive_account_error` — ``403``
                ``ACCOUNT_INACTIVE``, or the product's
                ``exceptions.account_inactive``. With
                ``soft=True`` an inactive account yields ``None``
                instead, as an invalid token does.
            unauthorized_message (str): ``detail`` of the ``401`` for a
                missing or invalid token, or one whose account no longer
                exists. Defaults to
                :data:`~tempest_fastapi_sdk.exceptions.unauthorized.MISSING_TOKEN_MESSAGE`,
                in English. Before this parameter a service answering in
                another language could not reword it: the dependency built
                here forwarded no message to
                :func:`~tempest_fastapi_sdk.api.make_jwt_user_dependency`, and
                the English phrase reached the end user.
            track_activity (timedelta | None): Keep
                ``user.last_active_at``
                (:class:`~tempest_fastapi_sdk.db.LastActiveMixin`) as the
                last request that used the account, writing only when the
                stored value is older than this. ``None`` (default) writes
                nothing. The write runs before the user is loaded, in a
                session of its own on ``self.db``: it never commits the
                request's work, leaves ``updated_at`` alone, and a failure
                is logged as ``WARNING`` on
                ``tempest_fastapi_sdk.auth.activity`` while the request
                goes on. An impersonated session, and an account this
                dependency refuses, are not recorded.

        Returns:
            Callable[..., Awaitable[Any]]: An async FastAPI dependency
            yielding the user (or ``None`` in soft mode, and for a request
            without a token in optional mode). The user is
            typed ``Any`` on purpose: the service is not generic in the
            user model, so the only static type it knows is
            ``BaseUserModel``, and naming it would make every route cast
            to read a column of the project's own subclass. A route that
            wants the precise type builds its dependency with
            :func:`~tempest_fastapi_sdk.api.make_jwt_user_dependency`, whose
            return carries the loader's type.

        Raises:
            RuntimeError: When the service was created without ``db=``, or
                ``track_activity`` is set and the user model has no
                :class:`~tempest_fastapi_sdk.db.LastActiveMixin`.
            ValueError: When ``soft`` and ``optional`` are both ``True``, or
                ``track_activity`` is not positive.
        """
        if self.db is None:
            raise RuntimeError(
                "UserAuthService was created without `db=`; pass an "
                "AsyncDatabaseManager to use current_user_dependency."
            )
        from tempest_fastapi_sdk.api.dependencies._jwt_user import (
            build_jwt_user_dependency,
        )
        from tempest_fastapi_sdk.api.dependencies.auth import (
            make_bearer_token_dependency,
        )

        tracker = (
            None
            if track_activity is None
            else ActivityTracker(
                self.db,
                self.user_model,
                track_activity,
                require_live=require_active,
            )
        )
        resolved_cookie_name = (
            cookie_name if cookie_name is not None else self._access_cookie_name()
        )

        async def load_token_user(
            subject: str | UUID,
            session: AsyncSession,
        ) -> BaseUserModel | None:
            """Load the token's user, declining a subject that resolves to none.

            :meth:`get_user` raises ``NotFoundException`` for a deleted
            account or a malformed subject. Let through, that reached the
            client as ``404 NOT_FOUND`` on a URL that exists, and a front
            end that treats ``401`` as "session over, back to login" kept
            the dead session forever. Returning ``None`` is the loader
            declining the subject, which
            :func:`~tempest_fastapi_sdk.api.make_jwt_user_dependency` answers
            like a missing or invalid token: ``401``, or ``None`` under
            ``soft=True``.

            Args:
                subject (str | UUID): The token's ``sub`` claim.
                session (AsyncSession): The request-scoped session.

            Returns:
                BaseUserModel | None: The user, or ``None`` when no
                account matches the subject.
            """
            try:
                user = await self.get_user(subject, session)
            except NotFoundException:
                return None
            if tracker is not None:
                tracker.observe(user)
            return user

        async def load_active_user(
            subject: str | UUID,
            session: AsyncSession,
        ) -> BaseUserModel | None:
            """Load the token's user and refuse it when inactive.

            Args:
                subject (str | UUID): The token's ``sub`` claim.
                session (AsyncSession): The request-scoped session.

            Returns:
                BaseUserModel | None: The active user; ``None`` when no
                account matches the subject, or for an inactive one under
                ``soft=True``.

            Raises:
                AppException: ``inactive_exception()`` (``403`` by
                    default) for an inactive account when ``soft`` is
                    ``False``.
            """
            user = await load_token_user(subject, session)
            if user is None or account_is_live(user):
                return user
            if soft:
                return None
            return auth_guards.require_active(
                user,
                exception=inactive_exception or self.inactive_account_error,
            )

        return build_jwt_user_dependency(
            make_bearer_token_dependency(
                self.jwt,
                soft=soft,
                optional=optional,
                cookie_name=resolved_cookie_name,
                query_param=query_param,
                strict=strict,
                legacy_claims=legacy_claims,
                error_message=unauthorized_message,
            ),
            load_active_user if require_active else load_token_user,
            soft=soft,
            subject_claim="sub",
            error_message=unauthorized_message,
            session_dependency=session_dependency or self.db.session_dependency,
            before_load=None if tracker is None else tracker.record,
        )

    def _access_cookie_name(self) -> str | None:
        """Return the access cookie a login set, under a cookie delivery.

        Returns:
            str | None: ``AUTH_ACCESS_COOKIE_NAME`` when
            ``AUTH_TOKEN_DELIVERY`` is ``"cookie"`` or ``"both"``, else
            ``None`` (bearer only).
        """
        if self.auth_settings.AUTH_TOKEN_DELIVERY in ("cookie", "both"):
            return self.auth_settings.AUTH_ACCESS_COOKIE_NAME
        return None

    def sse_router(
        self,
        broker: SSEBroker | Callable[[Request], SSEBroker],
        *,
        session_dependency: Callable[..., Any] | None = None,
        strict: bool = False,
        legacy_claims: Collection[str] = DEFAULT_LEGACY_TYPE_CLAIMS,
        allow_access_token_query: bool = False,
        access_token_param: str = "access_token",
        channel_for: Callable[[Any], str] | None = None,
        prefix: str = "/sse",
        tag: str = "SSE",
        ticket_ttl: timedelta | None = None,
        ticket_param: str = "ticket",
    ) -> APIRouter:
        """Build the authenticated SSE router for this service's users.

        Wires :func:`~tempest_fastapi_sdk.sse.make_sse_router` to the service:
        ``POST <prefix>/ticket`` is guarded by
        :meth:`current_user_dependency` (header or the login cookie, active
        account), the ticket is signed with this service's ``jwt``, and
        ``GET <prefix>/stream`` also accepts ``Authorization: Bearer`` for a
        client that can send it.

        With a broker instance and the default ``channel_for``, the
        broker's :meth:`~tempest_fastapi_sdk.sse.SSEBroker.disconnect_user`
        is registered with :meth:`add_session_revoker`, so every flow that
        revokes the user's sessions also ends the streams this worker holds
        for them. With a broker factory or a custom ``channel_for`` the
        service cannot tell which streams are the user's; register a
        revoker yourself.

        The browser opens the stream in two steps::

            const { ticket } = await api.post("/sse/ticket");
            const events = new EventSource(`/sse/stream?ticket=${ticket}`);

        ``allow_access_token_query=True`` additionally accepts the access
        token itself as ``?access_token=`` on the stream — the shape a
        client written against ``current_user_dependency(query_param=...)``
        already sends. It exists so that client keeps working while it
        moves to the ticket; the access token in the URL authorizes every
        route until it expires, so turn it off once nothing sends it.

        Args:
            broker (SSEBroker | Callable[[Request], SSEBroker]): The
                broker, or a factory called with each request.
            session_dependency (Callable[..., Any] | None): The
                request-scoped session provider shared with repositories;
                see :meth:`current_user_dependency`.
            strict (bool): Refuse access tokens without a type marker; see
                :meth:`current_user_dependency`.
            legacy_claims (Collection[str]): Extra claims naming a legacy
                token's type; see :meth:`current_user_dependency`.
            allow_access_token_query (bool): Also open the stream with the
                access token in ``?<access_token_param>=``. ``False``
                (default) refuses it.
            access_token_param (str): Query parameter read when
                ``allow_access_token_query`` is set. Defaults to
                ``"access_token"``.
            channel_for (Callable[[Any], str] | None): Maps the user to its
                broker channel. ``None`` (default) uses ``str(user.id)``.
            prefix (str): URL prefix. Defaults to ``"/sse"``.
            tag (str): OpenAPI tag. Defaults to ``"SSE"``.
            ticket_ttl (timedelta | None): Ticket lifetime. ``None``
                (default) uses
                :data:`~tempest_fastapi_sdk.sse.DEFAULT_SSE_TICKET_TTL`.
            ticket_param (str): Query parameter of the ticket. Defaults to
                ``"ticket"``.

        Returns:
            APIRouter: The router, ready for ``app.include_router``.

        Raises:
            RuntimeError: When the service was created without ``db=``.
            ValueError: When ``allow_access_token_query`` is set and
                ``access_token_param`` equals ``ticket_param``, or
                ``ticket_ttl`` is shorter than one second.
        """
        from tempest_fastapi_sdk.api.dependencies.auth import (
            make_jwt_user_dependency,
        )
        from tempest_fastapi_sdk.sse.broker import SSEBroker
        from tempest_fastapi_sdk.sse.router import make_sse_router

        db = self.db
        if db is None:
            raise RuntimeError(
                "UserAuthService was created without `db=`; pass an "
                "AsyncDatabaseManager to use sse_router."
            )
        if allow_access_token_query and access_token_param == ticket_param:
            raise ValueError(
                "access_token_param and ticket_param must differ: the stream "
                "reads the ticket first, so the access token would never be "
                "tried."
            )
        current_user = self.current_user_dependency(
            session_dependency=session_dependency,
            strict=strict,
            legacy_claims=legacy_claims,
        )

        async def load_streaming_user(subject: str | UUID) -> BaseUserModel | None:
            """Load the active user in a session that closes before the stream.

            A request-scoped session lives until the response ends, and an
            SSE response ends when the client leaves — so sharing it would
            hold a database connection for as long as each stream stays
            open. The user is read here, the session closes, and the
            stream runs on the detached row (``expire_on_commit=False``).

            Args:
                subject (str | UUID): The token's ``sub`` claim.

            A subject that resolves to no user — an account deleted after
            the token was issued — is ``None`` too, so the stream answers
            the same ``401`` as any unusable credential instead of a
            ``404`` that tells a token holder which ids exist.

            Returns:
                BaseUserModel | None: The user, or ``None`` when inactive or
                gone.
            """
            try:
                async with db.get_session_context() as session:
                    user = await self.get_user(subject, session)
            except NotFoundException:
                return None
            return user if account_is_live(user) else None

        fallback_user = make_jwt_user_dependency(
            self.jwt,
            load_streaming_user,
            soft=True,
            cookie_name=self._access_cookie_name(),
            query_param=access_token_param if allow_access_token_query else None,
            strict=strict,
            legacy_claims=legacy_claims,
        )
        if isinstance(broker, SSEBroker) and channel_for is None:
            self.add_session_revoker(broker.disconnect_user)
        return make_sse_router(
            broker,
            tokens=self.jwt,
            current_user=current_user,
            fallback_user=fallback_user,
            channel_for=channel_for,
            prefix=prefix,
            tag=tag,
            ticket_ttl=ticket_ttl,
            ticket_param=ticket_param,
        )
