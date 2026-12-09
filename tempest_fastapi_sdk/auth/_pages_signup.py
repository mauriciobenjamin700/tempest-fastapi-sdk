"""Signup pages of ``make_auth_pages_router``.

Split out of ``auth/pages.py`` (#1064); ``UNPROCESSABLE_STATUS`` is
re-exported from :mod:`tempest_fastapi_sdk.auth.pages`, where it always lived.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol

from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import SecretStr, ValidationError

from tempest_fastapi_sdk.auth.form_csrf import (
    FORM_CSRF_FIELD,
    FormCSRF,
)
from tempest_fastapi_sdk.auth.locale import (
    auth_page_message,
)
from tempest_fastapi_sdk.auth.router import (
    _read_form_fields,
)
from tempest_fastapi_sdk.auth.schemas import ActivationWithheld, SignupSchema
from tempest_fastapi_sdk.exceptions import (
    AppException,
    ConflictException,
)
from tempest_fastapi_sdk.exceptions.i18n import (
    VALIDATION_KEY_PREFIX,
)
from tempest_fastapi_sdk.utils.throttle import AttemptThrottle
from tempest_fastapi_sdk.utils.token_types import (
    PASSWORD_AMR,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.auth.router import SignupHook
    from tempest_fastapi_sdk.auth.service import UserAuthService
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.exceptions.i18n import MessageCatalog
    from tempest_fastapi_sdk.settings.mixins import AuthSettings

UNPROCESSABLE_STATUS: Final[int] = 422
"""Status of a signup form with invalid fields.

A literal rather than ``status.HTTP_422_UNPROCESSABLE_ENTITY``: Starlette
deprecated that name with a ``UserWarning`` subclass, and its replacement
does not exist on the Starlette the ``fastapi`` floor accepts.
"""

_BASE_SIGNUP_FIELDS: Final[frozenset[str]] = frozenset({"email", "password", "name"})
"""Fields of :class:`SignupSchema` whose labels come from the page catalog."""

_PASSWORD_FIELDS: Final[frozenset[str]] = frozenset({"password"})
"""Signup fields rendered as password inputs and never echoed back."""


def _field_input_type(name: str, annotation: object) -> str:
    """Pick the ``<input type>`` for a signup field.

    Args:
        name (str): The field name.
        annotation (object): Its annotation.

    Returns:
        str: ``password``, ``email``, ``number``, ``checkbox`` or ``text``.
    """
    if name in _PASSWORD_FIELDS or annotation is SecretStr:
        return "password"
    if name == "email":
        return "email"
    if annotation is bool:
        return "checkbox"
    if annotation in (int, float):
        return "number"
    return "text"


def _signup_form_fields(
    schema: type[SignupSchema],
    locale: str,
) -> list[dict[str, Any]]:
    """Describe the signup form from ``schema`` for the template.

    The base fields (``email``, ``password``, ``name``) are labelled from
    the page catalog in ``locale``; their schema titles are English and
    would show on the Portuguese page too. A field the project adds is
    labelled by its ``title``, which the project writes in its own language.

    Args:
        schema (type[SignupSchema]): The signup schema.
        locale (str): The page language.

    Returns:
        list[dict[str, Any]]: One entry per field — ``name``, ``label``,
        ``type``, ``required`` and ``autocomplete``.
    """
    autocomplete = {"email": "email", "password": "new-password", "name": "name"}
    fields: list[dict[str, Any]] = []
    for name, info in schema.model_fields.items():
        fields.append(
            {
                "name": name,
                "label": (
                    auth_page_message(locale, f"field_{name}")
                    if name in _BASE_SIGNUP_FIELDS
                    else info.title or name.replace("_", " ").capitalize()
                ),
                "type": _field_input_type(name, info.annotation),
                "required": info.is_required(),
                "autocomplete": autocomplete.get(name, "off"),
            }
        )
    return fields


class LocaleResolver(Protocol):
    """The page-locale closure of :func:`make_auth_pages_router`."""

    def __call__(self, request: Request, user: object | None = None, /) -> str:
        """Pick the page locale.

        Args:
            request (Request): The inbound request.
            user (object | None): The account, when known.

        Returns:
            str: A canonical supported locale.
        """
        ...


class PageRenderer(Protocol):
    """The page-rendering closure of :func:`make_auth_pages_router`."""

    def __call__(
        self,
        request: Request,
        template: str,
        context: dict[str, Any],
        /,
        *,
        status_code: int = status.HTTP_200_OK,
        locale: str | None = None,
    ) -> HTMLResponse:
        """Render ``template`` with the shared page context.

        Args:
            request (Request): The inbound request.
            template (str): The template to render.
            context (dict[str, Any]): The page-specific values.
            status_code (int): The HTTP status.
            locale (str | None): The page language, resolved when ``None``.

        Returns:
            HTMLResponse: The rendered page.
        """
        ...


class SessionOpener(Protocol):
    """The session-opening closure of :func:`make_auth_pages_router`."""

    async def __call__(
        self,
        request: Request,
        response: Response,
        user: BaseUserModel,
        amr: tuple[str, ...],
        /,
    ) -> None:
        """Open the cookie session for ``user`` on ``response``.

        Args:
            request (Request): The inbound request.
            response (Response): The response carrying the cookie.
            user (BaseUserModel): The signed-in account.
            amr (tuple[str, ...]): RFC 8176 methods the login proved.
        """
        ...


@dataclass(frozen=True, slots=True)
class SignupPagesContext:
    """What the signup pages read from :func:`make_auth_pages_router`.

    The helper closures of the factory travel as fields and are bound,
    in :func:`install_signup_pages`, to the names they had there.

    Attributes:
        router (APIRouter): The pages router.
        service (UserAuthService): The auth service.
        settings (AuthSettings): ``service.auth_settings``.
        session_dep (Any): ``Depends(...)`` on the request-scoped session.
        csrf (FormCSRF): The form CSRF guard.
        catalog (MessageCatalog): The message catalog of service refusals.
        signup_model (type[SignupSchema]): The body model of the signup form.
        signup_columns (frozenset[str]): User columns signup may set.
        signup_enabled (bool): Whether the signup pages are mounted.
        forward_signup_fields (bool): Whether ``service.signup`` takes ``fields``.
        on_signup (SignupHook | None): Post-create signup hook.
        resolved_signup_throttle (AttemptThrottle): The per-IP signup budget.
        client_ip (Callable[[Request], str]): Resolves the client IP the
            throttle counts against.
        locale (LocaleResolver): Picks the page locale.
        page (PageRenderer): Renders a page with the shared context.
        redirect (Callable[[str], RedirectResponse]): Builds a ``303`` redirect.
        open_session (SessionOpener): Opens the cookie session for a user.
        service_message (Callable[[AppException, str], str]): Translates a
            service refusal.
    """

    router: APIRouter
    service: UserAuthService
    settings: AuthSettings
    session_dep: Any
    csrf: FormCSRF
    catalog: MessageCatalog
    signup_model: type[SignupSchema]
    signup_columns: frozenset[str]
    signup_enabled: bool
    forward_signup_fields: bool
    on_signup: SignupHook | None
    resolved_signup_throttle: AttemptThrottle
    client_ip: Callable[[Request], str]
    locale: LocaleResolver
    page: PageRenderer
    redirect: Callable[[str], RedirectResponse]
    open_session: SessionOpener
    service_message: Callable[[AppException, str], str]


def install_signup_pages(ctx: SignupPagesContext) -> None:
    """Register the signup pages (``GET``/``POST /signup``) when enabled.

    Called by :func:`~tempest_fastapi_sdk.auth.pages.make_auth_pages_router`
    at the point the routes had inside it before #1064, so the registration
    order is unchanged.

    Args:
        ctx (SignupPagesContext): The state built by the factory.
    """
    router = ctx.router
    service = ctx.service
    settings = ctx.settings
    session_dep = ctx.session_dep
    csrf = ctx.csrf
    catalog = ctx.catalog
    signup_model = ctx.signup_model
    signup_columns = ctx.signup_columns
    signup_enabled = ctx.signup_enabled
    forward_signup_fields = ctx.forward_signup_fields
    on_signup = ctx.on_signup
    resolved_signup_throttle = ctx.resolved_signup_throttle
    _client_ip = ctx.client_ip
    _locale = ctx.locale
    _page = ctx.page
    _redirect = ctx.redirect
    _open_session = ctx.open_session
    _service_message = ctx.service_message

    def _signup_page(
        request: Request,
        *,
        values: dict[str, str] | None = None,
        errors: dict[str, str] | None = None,
        error: str | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render the signup form, keeping what was typed (no passwords).

        Args:
            request (Request): The inbound request.
            values (dict[str, str] | None): Submitted values to keep.
            errors (dict[str, str] | None): Per-field errors.
            error (str | None): Form-level error.
            status_code (int): HTTP status.

        Returns:
            HTMLResponse: The signup page.
        """
        kept = {
            key: value
            for key, value in (values or {}).items()
            if key not in _PASSWORD_FIELDS
        }
        locale = _locale(request)
        return _page(
            request,
            settings.AUTH_SIGNUP_PAGE_TEMPLATE,
            {
                "fields": _signup_form_fields(signup_model, locale),
                "values": kept,
                "errors": errors or {},
                "error": error,
                "min_length": settings.AUTH_PASSWORD_MIN_LENGTH,
            },
            status_code=status_code,
            locale=locale,
        )

    if signup_enabled:

        @router.get("/signup", response_class=HTMLResponse)
        async def signup_form(request: Request) -> HTMLResponse:
            """Render the signup form.

            Args:
                request (Request): The inbound request.

            Returns:
                HTMLResponse: The signup page.
            """
            return _signup_page(request)

        @router.post("/signup", response_class=HTMLResponse)
        async def signup_submit(
            request: Request,
            session: AsyncSession = session_dep,
        ) -> Response:
            """Create the account from the form.

            Args:
                request (Request): The form submission.
                session (AsyncSession): The DB session.

            Returns:
                Response: "Check your e-mail", or ``303`` with a session
                under ``AUTH_AUTO_ACTIVATE``; the form again with ``403``,
                ``422`` (invalid fields), ``429`` or the service's status
                (``409`` duplicate e-mail, ``503`` mail down).
            """
            form = await _read_form_fields(request)
            locale = _locale(request)
            if not csrf.verify(request, form.get(FORM_CSRF_FIELD, "")):
                return _signup_page(
                    request,
                    values=form,
                    error=auth_page_message(locale, "form_expired"),
                    status_code=status.HTTP_403_FORBIDDEN,
                )
            attempt = await resolved_signup_throttle.hit(
                f"signup-page:{_client_ip(request)}",
            )
            if attempt.attempts > resolved_signup_throttle.max_attempts:
                page = _signup_page(
                    request,
                    values=form,
                    error=auth_page_message(locale, "too_many_attempts"),
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                )
                page.headers["Retry-After"] = str(max(attempt.retry_after_seconds, 1))
                return page
            submitted = {
                name: form[name]
                for name in signup_model.model_fields
                if name in form and form[name] != ""
            }
            try:
                payload = signup_model.model_validate(submitted)
            except ValidationError as exc:
                errors = {
                    str(item["loc"][0]): catalog.resolve(
                        f"{VALIDATION_KEY_PREFIX}{item['type']}",
                        locale,
                        item.get("ctx"),
                    )
                    or item["msg"]
                    for item in exc.errors()
                    if item["loc"]
                }
                return _signup_page(
                    request,
                    values=form,
                    errors=errors,
                    status_code=UNPROCESSABLE_STATUS,
                )
            fields = {
                key: value
                for key, value in payload.model_dump(
                    exclude=set(SignupSchema.model_fields)
                ).items()
                if key in signup_columns
            }
            try:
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
            except ConflictException as exc:
                await session.rollback()
                return _signup_page(
                    request,
                    values=form,
                    errors={"email": auth_page_message(locale, "email_taken")},
                    status_code=exc.status_code,
                )
            except AppException as exc:
                await session.rollback()
                key = exc.message_key or exc.code
                message = _service_message(exc, locale)
                if key and key.startswith("PASSWORD_"):
                    return _signup_page(
                        request,
                        values=form,
                        errors={"password": message},
                        status_code=exc.status_code,
                    )
                return _signup_page(
                    request,
                    values=form,
                    error=message,
                    status_code=exc.status_code,
                )
            if activation is None:
                response = _redirect(settings.AUTH_PAGES_LOGIN_REDIRECT)
                await _open_session(request, response, user, PASSWORD_AMR)
                await session.commit()
                return response
            await session.commit()
            activation_url = (
                activation.url
                if not isinstance(activation, ActivationWithheld)
                and (settings.AUTH_RETURN_TOKEN_IN_RESPONSE or service.email is None)
                else None
            )
            return _page(
                request,
                settings.AUTH_SIGNUP_DONE_TEMPLATE,
                {"email": payload.email, "activation_url": activation_url},
                locale=locale,
            )
