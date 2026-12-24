"""Handler factories for raw ``HTTPException`` and request-validation errors.

Split out of :mod:`tempest_fastapi_sdk.api.handlers`, which re-exports
:func:`make_http_exception_handler` and
:func:`make_validation_exception_handler` from its own path and wires them
in :func:`~tempest_fastapi_sdk.api.handlers.register_exception_handlers`.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from tempest_fastapi_sdk.api._handler_support import (
    _DEFAULT_LOGGER,
    VALIDATION_ERROR_CODE,
    HTTPExceptionHandler,
    ServerErrorCallback,
    ValidationExceptionHandler,
    _client_error_code,
    _detail_is_the_framework_default,
    _localize_error,
    _logged,
    _notify_after_response,
)
from tempest_fastapi_sdk.api.error_envelope_builder import (
    ErrorEnvelopeBuilder,
    ErrorEnvelopeContext,
    _render_envelope,
)
from tempest_fastapi_sdk.api.error_locale import (
    LocaleResolver,
    _resolve_request_locale,
)
from tempest_fastapi_sdk.api.redaction import (
    ExceptionRedactor,
    redact_rejected_values,
)
from tempest_fastapi_sdk.core.context import get_request_id
from tempest_fastapi_sdk.core.logging import HTTP_500_MARKER
from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.exceptions.i18n import (
    DEFAULT_LOCALE,
    MessageCatalog,
)


def make_http_exception_handler(
    *,
    log_traceback: bool = True,
    log_level: int = logging.ERROR,
    logger: logging.Logger | None = None,
    on_server_error: ServerErrorCallback | None = None,
    catalog: MessageCatalog | None = None,
    default_locale: str = DEFAULT_LOCALE,
    locale_resolver: LocaleResolver | None = None,
    envelope_client_errors: bool = False,
    redact_exception: ExceptionRedactor | None = redact_rejected_values,
    envelope_builder: ErrorEnvelopeBuilder | None = None,
) -> HTTPExceptionHandler:
    """Build the handler for raw :class:`starlette.exceptions.HTTPException`.

    Without this, ``raise HTTPException(500, "...")`` (or ``404``,
    ``403``, …) bypasses the SDK's ``Exception`` catch-all entirely:
    Starlette intercepts ``HTTPException`` instances inside its
    ``ExceptionMiddleware`` and routes them to its own default — a
    bare ``JSONResponse({"detail": exc.detail})`` with no log entry.
    Operators see the 500 in the access log and *no* trace.

    This handler closes that gap for 5xx HTTPExceptions:

    1. Whenever ``exc.status_code >= 500``, the failure is logged at
       ``log_level`` (ERROR by default) under
       ``tempest_fastapi_sdk.api.handlers``. The record is flagged
       with :data:`HTTP_500_MARKER` so ``configure_logging(log_dir=…)``
       routes it to the dedicated ``500.log`` alongside the trace.
    2. The response keeps the original ``status_code`` /
       ``headers`` and adds the SDK envelope shape
       (``detail`` / ``code`` / ``details``), so frontends consuming
       the same envelope across :class:`AppException` and raw
       ``HTTPException`` don't need to branch.

    4xx HTTPExceptions are returned untouched (Starlette's default
    behavior), since those represent normal client-side outcomes that
    don't deserve a stack trace.

    Args:
        log_traceback (bool): Whether to attach ``exc_info=exc`` to
            the 5xx log record. ``True`` by default.
        log_level (int): Logging level used for 5xx records.
        catalog (MessageCatalog | None): Catalog used to localize a
            generic 4xx ``detail`` when ``envelope_client_errors`` is on.
            This handler had no catalog parameter at all before v0.285.0,
            which is why a service configuring one still answered
            ``{"detail": "Forbidden"}`` in English.
        default_locale (str): Locale used when ``Accept-Language`` is
            absent or matches nothing in the catalog.
        locale_resolver (LocaleResolver | None): Optional callable taking
            the request and returning a locale tag (or ``None`` to fall
            back to ``Accept-Language`` negotiation). See
            :func:`make_locale_resolver`.
        envelope_client_errors (bool): Whether a 4xx answers the SDK
            envelope (``detail`` / ``code`` / ``details``) instead of
            Starlette's bare ``{"detail": ...}``. Off by default: adding
            ``code`` is additive, but a client that pins the exact body
            shape still sees a change.
        logger (logging.Logger | None): Where this handler logs.
            ``None`` uses the SDK's own
            ``tempest_fastapi_sdk.api.handlers`` logger — which a
            service that configures logging with
            ``LogUtils(..., scope="logger")`` does not cover: measured,
            the records then reach neither ``500.log`` nor
            ``error.log``. Pass ``LogUtils(...).logger`` to route them
            into the service's own configuration.

            Typed as ``logging.Logger`` and not as the
            :class:`~tempest_fastapi_sdk.utils.RetryLogger` protocol on
            purpose. That protocol carries ``warning`` and ``error``
            only, with no ``extra=`` and no ``exc_info=``, and these
            handlers pass both plus the ``500.log`` marker. Measured, no
            single type spans the two candidates:
            ``LogUtils.error(extra=...)`` stores a field *named*
            ``extra``, and ``logging.Logger.error(request_id=...)``
            raises ``TypeError``.
        on_server_error (ServerErrorCallback | None): Called with
            ``(request, exc)`` after a 5xx response is built, as a
            background task, so it never delays or alters the response.
            A failure inside it is logged and swallowed — a notifier
            that raises propagates up the ASGI stack and replaces the
            original exception in whatever the server logs.
        redact_exception (ExceptionRedactor | None): Maps the caught
            exception to the one the 5xx log record carries in
            ``exc_info``. Defaults to
            :func:`~tempest_fastapi_sdk.api.redact_rejected_values`, which
            replaces a ``sqlalchemy.exc.DBAPIError`` or a validation error
            anywhere in the chain with a summary: the Postgres ``DETAIL``
            line quotes the value the client sent, which
            ``hide_parameters=True`` does not remove, and pydantic prints
            ``input_value``. ``None`` logs the exception as raised. The response and
            ``on_server_error`` always receive the original.
        envelope_builder (ErrorEnvelopeBuilder | None): Builds the response
            body from an :class:`~tempest_fastapi_sdk.api.ErrorEnvelopeContext`
            in place of the SDK envelope. Status code and headers stay this
            handler's; a builder that raises is logged and the SDK envelope
            is answered instead. ``None`` keeps the SDK envelope.
            Setting it also envelopes every 4xx, as if
            ``envelope_client_errors`` were on: a service that shapes its own
            body wants the ``404``/``405`` in it too.

    Returns:
        HTTPExceptionHandler: An async
        ``(request, exc) -> JSONResponse`` callable ready to pass to
        :meth:`FastAPI.add_exception_handler`.

    Notes:
        4xx responses are logged at ``INFO`` with no traceback and no
        ``500.log`` marker, so an operator can still see which request
        failed without paying for a stack trace on normal client errors.
    """

    log: logging.Logger = _DEFAULT_LOGGER if logger is None else logger

    async def _handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        request_id = (
            get_request_id()
            or request.headers.get("X-Request-ID")
            or request.headers.get("x-request-id")
        )
        if exc.status_code >= 500:
            log.log(
                log_level,
                "HTTPException %s during %s %s: %s",
                exc.status_code,
                request.method,
                redact_request_url(request.url.path),
                exc.detail,
                exc_info=_logged(exc, redact_exception) if log_traceback else None,
                extra={
                    "request_id": request_id,
                    "path": redact_request_url(request.url.path),
                    "status_code": exc.status_code,
                    HTTP_500_MARKER: True,
                },
            )
            body: dict[str, Any] = {
                "detail": str(exc.detail or "Internal server error"),
                "code": "INTERNAL_SERVER_ERROR",
                "details": ({"request_id": request_id} if request_id else {}),
            }
            server_content: object = body
            if envelope_builder is not None:
                server_content = _render_envelope(
                    envelope_builder,
                    ErrorEnvelopeContext(
                        status_code=exc.status_code,
                        code=body["code"],
                        detail=body["detail"],
                        details=body["details"],
                        field=None,
                        request=request,
                        request_id=request_id,
                        exception=exc,
                    ),
                    fallback=body,
                    log=log,
                )
            return JSONResponse(
                status_code=exc.status_code,
                content=server_content,
                headers=getattr(exc, "headers", None),
                background=_notify_after_response(
                    on_server_error,
                    request,
                    exc,
                    log,
                ),
            )
        code: str = _client_error_code(exc.status_code)
        log.log(
            logging.INFO,
            "HTTPException %s during %s %s: %s",
            exc.status_code,
            request.method,
            redact_request_url(request.url.path),
            exc.detail,
            extra={
                "request_id": request_id,
                "path": redact_request_url(request.url.path),
                "status_code": exc.status_code,
                "code": code,
            },
        )
        if not envelope_client_errors and envelope_builder is None:
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=getattr(exc, "headers", None),
            )

        detail: str = str(exc.detail)
        if catalog is not None and _detail_is_the_framework_default(exc):
            locale = _resolve_request_locale(
                request,
                catalog,
                default_locale=default_locale,
                locale_resolver=locale_resolver,
            )
            localized = catalog.resolve(code, locale)
            if localized is not None:
                detail = localized
        envelope: dict[str, Any] = {
            "detail": detail,
            "code": code,
            "details": ({"request_id": request_id} if request_id else {}),
        }
        client_content: object = envelope
        if envelope_builder is not None:
            client_content = _render_envelope(
                envelope_builder,
                ErrorEnvelopeContext(
                    status_code=exc.status_code,
                    code=code,
                    detail=detail,
                    details=envelope["details"],
                    field=None,
                    request=request,
                    request_id=request_id,
                    exception=exc,
                ),
                fallback=envelope,
                log=log,
            )
        return JSONResponse(
            status_code=exc.status_code,
            content=client_content,
            headers=getattr(exc, "headers", None),
        )

    return _handler


def make_validation_exception_handler(
    *,
    log_level: int = logging.INFO,
    catalog: MessageCatalog | None = None,
    default_locale: str = DEFAULT_LOCALE,
    locale_resolver: LocaleResolver | None = None,
    logger: logging.Logger | None = None,
    envelope_builder: ErrorEnvelopeBuilder | None = None,
) -> ValidationExceptionHandler:
    """Build the handler for FastAPI's ``RequestValidationError``.

    The 422 is the error a client sees most often and was the only one
    outside the SDK's envelope: FastAPI intercepts
    ``RequestValidationError`` in its own default handler, so it answered
    with pydantic's raw list and no ``code``, and never passed through
    the :class:`MessageCatalog` a service configured.

    Two things this handler changes, both measured:

    * **The envelope.** The response is
      ``{"detail", "code": "VALIDATION_ERROR", "details": {"errors": [...]}}``,
      so a client parses one shape for every failure instead of two.
    * **The messages.** Each entry's message comes from the catalog,
      keyed by the pydantic error *type* rather than by field, so a new
      field on a schema is translated the day it is added. A type the
      catalog does not carry keeps pydantic's own ``msg``, which is
      already the English sentence — so English needs no table and
      cannot drift from upstream.

    It also stops echoing the submitted value. FastAPI's default 422
    includes ``input`` for every failing field: measured, a
    ``password`` field that fails ``min_length`` puts the password in the
    response body, and ``SecretStr`` does **not** prevent it, because
    validation runs before the secret wrapper is built. ``details``
    carries ``loc`` and ``type`` and never ``input``.

    Args:
        log_level (int): Level for the log line. Defaults to
            :data:`logging.INFO`, since a 422 is normal client flow.
        catalog (MessageCatalog | None): Catalog used to localize each
            entry. ``None`` keeps pydantic's own messages.
        default_locale (str): Locale used when ``Accept-Language`` is
            absent or matches nothing in the catalog.
        locale_resolver (LocaleResolver | None): Optional callable taking
            the request and returning a locale tag (or ``None`` to fall
            back to ``Accept-Language`` negotiation). See
            :func:`make_locale_resolver`.
        logger (logging.Logger | None): Where this handler logs.
            ``None`` uses the SDK's own logger.
        envelope_builder (ErrorEnvelopeBuilder | None): Builds the response
            body from an :class:`~tempest_fastapi_sdk.api.ErrorEnvelopeContext`
            whose ``details`` carries the ``errors`` list. A builder that
            raises is logged and the SDK envelope is answered instead.
            ``None`` keeps the SDK envelope.

    Returns:
        ValidationExceptionHandler: An async
        ``(request, exc) -> JSONResponse`` callable ready to pass to
        :meth:`FastAPI.add_exception_handler`.
    """
    log: logging.Logger = _DEFAULT_LOGGER if logger is None else logger

    async def _handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = (
            get_request_id()
            or request.headers.get("X-Request-ID")
            or request.headers.get("x-request-id")
        )
        locale: str = default_locale
        if catalog is not None:
            locale = _resolve_request_locale(
                request,
                catalog,
                default_locale=default_locale,
                locale_resolver=locale_resolver,
            )

        errors: list[dict[str, Any]] = []
        for error in exc.errors():
            error_type = str(error.get("type", ""))
            message = str(error.get("msg", ""))
            if catalog is not None:
                localized = _localize_error(error, error_type, catalog, locale)
                if localized is not None:
                    message = localized
            errors.append(
                {
                    "loc": list(error.get("loc", ())),
                    "type": error_type,
                    "msg": message,
                },
            )

        detail: str = "Validation error"
        if catalog is not None:
            localized_detail = catalog.resolve(VALIDATION_ERROR_CODE, locale)
            if localized_detail is not None:
                detail = localized_detail

        log.log(
            log_level,
            "Request validation failed during %s %s: %d error(s)",
            request.method,
            redact_request_url(request.url.path),
            len(errors),
            extra={
                "request_id": request_id,
                "path": redact_request_url(request.url.path),
                "status_code": 422,
                "code": VALIDATION_ERROR_CODE,
            },
        )

        details: dict[str, Any] = {"errors": errors}
        if request_id:
            details["request_id"] = request_id
        content: object = jsonable_encoder(
            {
                "detail": detail,
                "code": VALIDATION_ERROR_CODE,
                "details": details,
            },
        )
        if envelope_builder is not None:
            content = _render_envelope(
                envelope_builder,
                ErrorEnvelopeContext(
                    status_code=422,
                    code=VALIDATION_ERROR_CODE,
                    detail=detail,
                    details=details,
                    field=None,
                    request=request,
                    request_id=request_id,
                    exception=exc,
                ),
                fallback={
                    "detail": detail,
                    "code": VALIDATION_ERROR_CODE,
                    "details": details,
                },
                log=log,
            )
        return JSONResponse(status_code=422, content=content)

    return _handler


__all__: list[str] = [
    "make_http_exception_handler",
    "make_validation_exception_handler",
]
