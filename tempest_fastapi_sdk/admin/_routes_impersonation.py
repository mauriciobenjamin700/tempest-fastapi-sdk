"""Impersonation routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any

from fastapi import (
    Depends,
    Form,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tempest_fastapi_sdk.admin._router_base import (
    logger,
)
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_records import (
    _impersonation_audit_entry,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.forms import (
    fk_label,
)
from tempest_fastapi_sdk.admin.impersonation import (
    ADMIN_IMPERSONATION_FAILED_EVENT,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.exceptions import (
    AppException,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_impersonation_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the impersonation routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _already_processed = ctx.already_processed
    _check_csrf = ctx.check_csrf
    _row_session = ctx.row_session
    _get_scoped = ctx.get_scoped
    _impersonation_account = ctx.impersonation_account
    _impersonation_refused = ctx.impersonation_refused
    _reload_expired = ctx.reload_expired
    _render = ctx.render
    _require_access = ctx.require_access
    _require_admin = ctx.require_admin
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    auth_backend = ctx.auth_backend
    nonces = ctx.nonces
    prefix = ctx.prefix
    router = ctx.router
    trusted_ip_header = ctx.trusted_ip_header

    async def _impersonation_target(
        admin: AdminModel[Any],
        principal: Any,
        identity: str,
        db_session: AsyncSession,
    ) -> tuple[Any, Any]:
        """Check ``IMPERSONATE``, load the row in scope and resolve its account.

        Args:
            admin (AdminModel[Any]): The admin, with ``impersonate`` set.
            principal (Any): The reloaded admin principal.
            identity (str): The row identity from the URL.
            db_session (AsyncSession): The DB session.

        Returns:
            tuple[Any, Any]: ``(row, account)``.

        Raises:
            HTTPException: ``403`` when the policy denies ``IMPERSONATE``;
                ``404`` when the row is missing or outside the scope, or
                when :func:`_impersonation_account` finds no account (none,
                without ``id``, or outside its own admin's scope).
        """
        await _require_access(principal, admin, AdminPermissionEnum.IMPERSONATE)
        instance = await _get_scoped(admin, db_session, principal, identity)
        if instance is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        account = await _impersonation_account(admin, instance, principal, db_session)
        if account is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no account to enter as")
        return instance, account

    def _impersonate_page(
        request: Request,
        admin: AdminModel[Any],
        session: AdminSession,
        principal: Any,
        instance: Any,
        identity: str,
        *,
        refused: bool = False,
        form_error: str | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render the impersonation confirmation (or its refusal).

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The row's admin.
            session (AdminSession): The validated session.
            principal (Any): The signed-in admin.
            instance (Any): The target row.
            identity (str): The row identity from the URL.
            refused (bool): The target is an admin account; no form.
            form_error (str | None): The handler's refusal message.
            status_code (int): The response status.

        Returns:
            HTMLResponse: ``impersonate.html``.
        """
        slug = admin.get_slug()
        response = _render(
            request,
            "impersonate.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "identity": identity,
                "target_label": fk_label(admin, instance),
                "refused": refused,
                "form_error": form_error,
                "action_url": f"{prefix}/m/{slug}/{identity}/impersonate",
                "back_url": f"{prefix}/m/{slug}/{identity}",
                "submission_nonce": None if refused else nonces.issue(),
            },
            status_code=status_code,
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.get("/m/{slug}/{identity}/impersonate", name="admin_impersonate")
    async def impersonate_form(
        request: Request,
        slug: str,
        identity: str,
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Ask the operator to confirm entering the app as one row.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The row identity from the URL.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The confirmation page, or the refusal (``403``)
            when the row is an admin account.
        """
        admin = _require_admin(slug, lambda a: a.impersonate is not None)
        principal = await _resolve_principal(request, db_session, session)
        instance, account = await _impersonation_target(
            admin, principal, identity, db_session
        )
        refused = await _impersonation_refused(db_session, instance, account)
        return _impersonate_page(
            request,
            admin,
            session,
            principal,
            instance,
            identity,
            refused=refused,
            status_code=status.HTTP_403_FORBIDDEN if refused else status.HTTP_200_OK,
        )

    @router.post("/m/{slug}/{identity}/impersonate", name="admin_impersonate_submit")
    async def impersonate_submit(
        request: Request,
        slug: str,
        identity: str,
        csrf_token: str = Form(...),
        submission_nonce: str = Form(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Run the admin's ``impersonate`` handler and redirect to its URL.

        Order: the row inside the scope and its account, CSRF, the
        admin-account refusal, then the single-use nonce, so a reload of the
        answer is a no-op. The audit entry (when the admin has an
        ``audit_model``) is committed **next, before the handler runs**: an
        impersonation that could not be recorded never mints a credential.
        The entry therefore records the attempt; when the handler fails, a
        second entry (:data:`ADMIN_IMPERSONATION_FAILED_EVENT`, with the
        reason in ``context``) records that nothing was handed over. An
        ``AppException`` is also logged at ``WARNING`` and its message shown
        on the page; anything else propagates as a ``500``. The URL is not
        logged: it usually carries a credential.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The row identity from the URL.
            csrf_token (str): CSRF token from the form.
            submission_nonce (str): The confirmation's single-use nonce.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: ``303`` to the handler's URL; the refusal (``403``)
            for an admin account; the confirmation with the message
            (``400``) when the handler raises an ``AppException``.

        Raises:
            TypeError: When the handler returns something that is not a
                non-empty ``str``.
        """
        admin = _require_admin(slug, lambda a: a.impersonate is not None)
        principal = await _resolve_principal(request, db_session, session)
        instance, account = await _impersonation_target(
            admin, principal, identity, db_session
        )
        _check_csrf(session, csrf_token)
        if await _impersonation_refused(db_session, instance, account):
            return _impersonate_page(
                request,
                admin,
                session,
                principal,
                instance,
                identity,
                refused=True,
                status_code=status.HTTP_403_FORBIDDEN,
            )
        if not await nonces.consume(session, submission_nonce):
            return _already_processed(slug)
        operator_id = auth_backend.principal_id(principal)
        target_id = str(getattr(instance, "id", identity))
        if admin.audit_model is not None:
            db_session.add(
                _impersonation_audit_entry(
                    admin.audit_model,
                    request,
                    entity=admin.model.__name__,
                    entity_id=target_id,
                    operator_id=operator_id,
                    operator_name=auth_backend.display_name(principal),
                    trusted_ip_header=trusted_ip_header,
                )
            )
            await db_session.commit()
            await _reload_expired(db_session, principal, instance, account)
        handler = admin.impersonate
        assert handler is not None

        async def _record_failure(reason: str) -> None:
            """Write the failed-impersonation event after the attempt entry.

            Args:
                reason (str): Why the handler failed.
            """
            await db_session.rollback()
            if admin.audit_model is None:
                return
            try:
                db_session.add(
                    _impersonation_audit_entry(
                        admin.audit_model,
                        request,
                        entity=admin.model.__name__,
                        entity_id=target_id,
                        operator_id=operator_id,
                        operator_name=auth_backend.display_name(principal),
                        trusted_ip_header=trusted_ip_header,
                        event_name=ADMIN_IMPERSONATION_FAILED_EVENT,
                        reason=reason,
                    )
                )
                await db_session.commit()
            except Exception:
                await db_session.rollback()
                logger.exception(
                    "Admin could not record the failed impersonation of %s %s",
                    slug,
                    target_id,
                )

        try:
            outcome: Any = handler(principal, account)
            if not isinstance(outcome, str) and isinstance(outcome, Awaitable):
                outcome = await outcome
            if not isinstance(outcome, str) or not outcome:
                raise TypeError(
                    f"AdminModel({admin.model.__name__}).impersonate must return "
                    "the redirect URL as a non-empty str, got "
                    f"{type(outcome).__name__}",
                )
        except AppException as exc:
            logger.warning(
                "Admin %s impersonation of %s %s refused by the handler: %s",
                operator_id,
                slug,
                target_id,
                exc.message,
            )
            await _record_failure(exc.message)
            await _reload_expired(db_session, principal, instance)
            return _impersonate_page(
                request,
                admin,
                session,
                principal,
                instance,
                identity,
                form_error=exc.message,
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as exc:
            await _record_failure(type(exc).__name__)
            raise
        logger.info(
            "Admin %s impersonated %s %s",
            operator_id,
            slug,
            target_id,
        )
        response = RedirectResponse(url=outcome, status_code=status.HTTP_303_SEE_OTHER)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
