"""The e-mail verification page of ``make_auth_pages_router``.

Split out of ``auth/pages.py``, which is at the repository's line ceiling.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._refuse_head import NO_HEAD
from tempest_fastapi_sdk.exceptions.jwt import InvalidTokenException

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from tempest_fastapi_sdk.auth._pages_signup import LocaleResolver, PageRenderer
    from tempest_fastapi_sdk.auth.service import UserAuthService


def install_email_verification_page(
    router: APIRouter,
    service: UserAuthService,
    *,
    session_provider: Callable[..., AsyncIterator[AsyncSession]],
    page: PageRenderer,
    locale: LocaleResolver,
    login_path: str,
) -> None:
    """Mount ``GET /email-verify/{token}`` when the login rule needs it.

    Under ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` the resend page mails a
    verification link to an active account, and an app that serves only these
    pages had no route to open it. With the rule off nothing is mounted.

    Args:
        router (APIRouter): The pages router.
        service (UserAuthService): The auth service.
        session_provider (Callable[..., AsyncIterator[AsyncSession]]): The
            request-scoped DB session dependency.
        page (PageRenderer): Renders a template as a response.
        locale (LocaleResolver): Resolves the page language.
        login_path (str): Where the page sends the user next.
    """
    settings = service.auth_settings
    if not settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL:
        return

    @router.get(
        "/email-verify/{token}", response_class=HTMLResponse, dependencies=NO_HEAD
    )
    async def email_verify(
        request: Request,
        token: str,
        session: AsyncSession = Depends(session_provider),
    ) -> HTMLResponse:
        """Confirm the address and point to the login.

        Args:
            request (Request): The inbound request.
            token (str): The mailed verification token.
            session (AsyncSession): The DB session.

        Returns:
            HTMLResponse: The success page, or the error page with ``400``.
        """
        language = locale(request)
        try:
            user = await service.confirm_email_verification(session, token=token)
        except InvalidTokenException as exc:
            await session.rollback()
            return page(
                request,
                settings.AUTH_EMAIL_VERIFICATION_ERROR_TEMPLATE,
                {"reason": exc.message, "login_url": login_path},
                status_code=status.HTTP_400_BAD_REQUEST,
                locale=language,
            )
        response = page(
            request,
            settings.AUTH_EMAIL_VERIFICATION_SUCCESS_TEMPLATE,
            {"user": user, "login_url": login_path},
            locale=language,
        )
        await session.commit()
        return response


__all__: list[str] = ["install_email_verification_page"]
