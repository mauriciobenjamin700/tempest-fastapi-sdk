"""Blocked-keys listing and release routes of the admin."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlencode

from fastapi import Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import inspect as sa_inspect

from tempest_fastapi_sdk.admin._i18n_blocks import default_block_source_label
from tempest_fastapi_sdk.admin._router_base import logger
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.blocks import (
    ADMIN_BLOCK_RELEASE_FAILED_EVENT as ADMIN_BLOCK_RELEASE_FAILED_EVENT,
)
from tempest_fastapi_sdk.admin.blocks import (
    ADMIN_BLOCK_RELEASED_EVENT as ADMIN_BLOCK_RELEASED_EVENT,
)
from tempest_fastapi_sdk.admin.permissions import AdminSurfaceEnum
from tempest_fastapi_sdk.admin.session import AdminSession
from tempest_fastapi_sdk.db.audit import AuditActionEnum, AuditRequestContext
from tempest_fastapi_sdk.utils.blocks import BlockKeyKindEnum

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_ALLOWED_FLASH_CATEGORIES: Final[frozenset[str]] = frozenset(
    {"info", "success", "warning", "error"}
)


def _block_audit_entry(
    audit_model: Any,
    request: Request,
    *,
    source: str,
    key: str,
    operator_id: str,
    operator_name: str,
    trusted_ip_header: str | None,
    event_name: str = ADMIN_BLOCK_RELEASED_EVENT,
    reason: str | None = None,
) -> Any:
    """Build an audit entry recording one block-release attempt.

    Stores the raw throttle or rate-limit ``key`` rather than any resolved
    e-mail address. Truncates ``entity_id`` to 64 characters to fit
    :attr:`BaseAuditLogModel.entity_id` while preserving the full key in
    ``context["key"]``.

    Args:
        audit_model (Any): The configured ``blocks_audit_model``.
        request (Request): The inbound release request.
        source (str): Registered block source name.
        key (str): Raw blocked key being released.
        operator_id (str): The operator's principal id.
        operator_name (str): The operator's display name.
        trusted_ip_header (str | None): The router's trusted IP header.
        event_name (str): Audit event name.
        reason (str | None): Optional failure reason stored in ``context``.

    Returns:
        Any: The unsaved audit row.
    """
    columns = {column.key for column in sa_inspect(audit_model).columns}
    has_origin = {"event", "ip", "user_agent"} <= columns
    return audit_model.new_entry(
        entity="BlockRegistry",
        entity_id=key[:64],
        action=AuditActionEnum.EVENT,
        changes={},
        actor=operator_id,
        context={
            "event": event_name,
            "operator": operator_name,
            "source": source,
            "key": key,
            **({"reason": reason} if reason is not None else {}),
        },
        event=event_name if has_origin else None,
        request_context=(
            AuditRequestContext.from_request(
                request, trusted_ip_header=trusted_ip_header
            )
            if has_origin
            else None
        ),
    )


def _blocks_redirect(prefix: str, *, message: str, category: str) -> RedirectResponse:
    """Build a ``303`` redirect back to the Blocks page with a flash message.

    Args:
        prefix (str): The admin router prefix.
        message (str): Localized flash message text.
        category (str): One of ``info``, ``success``, ``warning``, ``error``.

    Returns:
        RedirectResponse: Redirect to ``{prefix}/blocks``.
    """
    query = urlencode({"flash": message, "flash_cat": category})
    return RedirectResponse(
        url=f"{prefix}/blocks?{query}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


def install_block_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the Blocks listing and release routes when configured.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The shared admin router state.
    """
    if ctx.blocks is None:
        return
    blocks = ctx.blocks
    blocks_audit_model = ctx.blocks_audit_model
    _check_csrf = ctx.check_csrf
    _db_session = ctx.db_session
    _reload_expired = ctx.reload_expired
    _render = ctx.render
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _t = ctx.t
    auth_backend = ctx.auth_backend
    nonces = ctx.nonces
    prefix = ctx.prefix
    router = ctx.router
    trusted_ip_header = ctx.trusted_ip_header

    @router.get("/blocks", response_class=HTMLResponse, name="admin_blocks")
    async def blocks_page(
        request: Request,
        flash: str = "",
        flash_cat: str = "info",
        db_session: AsyncSession = Depends(_db_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Render every monitored block source and its currently blocked keys.

        Args:
            request (Request): The inbound request.
            flash (str): Optional status message from a prior redirect.
            flash_cat (str): Visual category for ``flash``.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated admin session.

        Returns:
            Response: The rendered ``blocks.html`` page with ``no-store``.
        """
        principal = await _resolve_principal(
            request, db_session, session, surface=AdminSurfaceEnum.BLOCKS
        )
        reports = await blocks.blocked()
        identifier_keys = {
            item.key
            for report in reports
            if report.kind is BlockKeyKindEnum.IDENTIFIER
            for item in report.keys
        }
        resolved_emails: dict[str, str] = (
            await auth_backend.resolve_login_keys(db_session, identifier_keys)
            if identifier_keys
            else {}
        )
        rows: list[dict[str, Any]] = []
        source_errors: list[dict[str, str]] = []
        sources_summary: list[dict[str, Any]] = []
        for report in reports:
            source_label = default_block_source_label(
                ctx.site.locale, report.name, report.label
            )
            sources_summary.append(
                {
                    "name": report.name,
                    "label": source_label,
                    "kind": report.kind.value,
                    "process_local": report.process_local,
                }
            )
            if report.error is not None:
                source_errors.append({"label": source_label, "error": report.error})
            for item in report.keys:
                if report.kind is BlockKeyKindEnum.IDENTIFIER:
                    email = resolved_emails.get(item.key)
                    if email is not None:
                        display_key = email
                        key_hint: str | None = item.key
                    else:
                        short_hash = item.key.removeprefix("login:")[:12]
                        display_key = _t("blocks.unknown_identifier", prefix=short_hash)
                        key_hint = None
                elif report.is_ban:
                    display_key = item.key
                    key_hint = report.reason_for(item.key)
                else:
                    display_key = item.key
                    key_hint = None
                rows.append(
                    {
                        "source_name": report.name,
                        "source_label": source_label,
                        "key": item.key,
                        "display_key": display_key,
                        "key_hint": key_hint,
                        "attempts": item.attempts,
                        "limit": item.limit,
                        "is_ban": report.is_ban,
                        "retry_after_seconds": item.retry_after_seconds,
                        "submission_nonce": nonces.issue(),
                    }
                )
        safe_flash_cat = flash_cat if flash_cat in _ALLOWED_FLASH_CATEGORIES else "info"
        response = _render(
            request,
            "blocks.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "blocks_url": f"{prefix}/blocks",
                "release_url": f"{prefix}/blocks/release",
                "any_process_local": any(r.process_local for r in reports),
                "sources": sources_summary,
                "source_errors": source_errors,
                "rows": rows,
                "flash": flash,
                "flash_cat": safe_flash_cat,
            },
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.post("/blocks/release", name="admin_blocks_release")
    async def blocks_release(
        request: Request,
        source: str = Form(...),
        key: str = Form(...),
        csrf_token: str = Form(...),
        submission_nonce: str = Form(...),
        db_session: AsyncSession = Depends(_db_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Release one blocked key after verifying surface policy, CSRF and nonce.

        When ``blocks_audit_model`` is configured, commits the audit row
        **before** calling :meth:`BlockRegistry.release` so an unrecorded
        unblock never executes; a release that then fails adds a second row.
        Each attempt is logged with the operator id, source, raw key (never
        a resolved e-mail) and outcome, through ``logger.exception`` when
        the backend raises and ``logger.info`` otherwise.

        Args:
            request (Request): The inbound request.
            source (str): Registered block source name.
            key (str): Raw blocked key reported by that source.
            csrf_token (str): CSRF token from the form.
            submission_nonce (str): Single-use nonce issued on the row.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated admin session.

        Returns:
            Response: ``303`` redirect back to ``{prefix}/blocks`` with a
            status flash message.
        """
        principal = await _resolve_principal(
            request, db_session, session, surface=AdminSurfaceEnum.BLOCKS
        )
        _check_csrf(session, csrf_token)
        if not await nonces.consume(session, submission_nonce):
            return _blocks_redirect(
                prefix,
                message=_t("blocks.flash.already_submitted"),
                category="warning",
            )
        operator_id = auth_backend.principal_id(principal)
        operator_name = auth_backend.display_name(principal)
        reports = await blocks.blocked()
        is_blocked = any(
            report.name == source
            and report.error is None
            and any(item.key == key for item in report.keys)
            for report in reports
        )
        if not is_blocked:
            logger.info(
                "Admin block release skipped: operator=%s source=%s key=%s released=%s",
                operator_id,
                source,
                key,
                False,
                extra={
                    "event": ADMIN_BLOCK_RELEASE_FAILED_EVENT,
                    "operator_id": operator_id,
                    "source": source,
                    "key": key,
                    "released": False,
                },
            )
            return _blocks_redirect(
                prefix,
                message=_t("blocks.flash.not_released", key=key, source=source),
                category="warning",
            )
        if blocks_audit_model is not None:
            db_session.add(
                _block_audit_entry(
                    blocks_audit_model,
                    request,
                    source=source,
                    key=key,
                    operator_id=operator_id,
                    operator_name=operator_name,
                    trusted_ip_header=trusted_ip_header,
                )
            )
            await db_session.commit()
            await _reload_expired(db_session, principal)

        async def _record_failure(reason: str) -> None:
            """Persist a follow-up failure audit row when auditing is enabled."""
            if blocks_audit_model is None:
                return
            await db_session.rollback()
            try:
                db_session.add(
                    _block_audit_entry(
                        blocks_audit_model,
                        request,
                        source=source,
                        key=key,
                        operator_id=operator_id,
                        operator_name=operator_name,
                        trusted_ip_header=trusted_ip_header,
                        event_name=ADMIN_BLOCK_RELEASE_FAILED_EVENT,
                        reason=reason,
                    )
                )
                await db_session.commit()
            except Exception:
                await db_session.rollback()
                logger.exception(
                    "Admin could not record failed block release for %s %s",
                    source,
                    key,
                )

        try:
            released = await blocks.release(source, key)
        except Exception as exc:
            logger.exception(
                "Admin block release failed: operator=%s source=%s key=%s released=%s",
                operator_id,
                source,
                key,
                False,
                extra={
                    "event": ADMIN_BLOCK_RELEASE_FAILED_EVENT,
                    "operator_id": operator_id,
                    "source": source,
                    "key": key,
                    "released": False,
                },
            )
            await _record_failure(type(exc).__name__)
            return _blocks_redirect(
                prefix,
                message=_t("blocks.flash.error", key=key, source=source),
                category="error",
            )
        logger.info(
            "Admin block release: operator=%s source=%s key=%s released=%s",
            operator_id,
            source,
            key,
            released,
            extra={
                "event": (
                    ADMIN_BLOCK_RELEASED_EVENT
                    if released
                    else ADMIN_BLOCK_RELEASE_FAILED_EVENT
                ),
                "operator_id": operator_id,
                "source": source,
                "key": key,
                "released": released,
            },
        )
        if not released:
            await _record_failure("still_blocked")
            return _blocks_redirect(
                prefix,
                message=_t("blocks.flash.not_released", key=key, source=source),
                category="warning",
            )
        return _blocks_redirect(
            prefix,
            message=_t("blocks.flash.released", key=key, source=source),
            category="success",
        )


__all__: list[str] = [
    "ADMIN_BLOCK_RELEASED_EVENT",
    "ADMIN_BLOCK_RELEASE_FAILED_EVENT",
    "install_block_routes",
]
